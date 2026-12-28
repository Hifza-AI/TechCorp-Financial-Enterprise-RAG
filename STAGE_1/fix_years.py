"""
fix_years.py  -  fixes the year of files whose 'year' label does not match the data inside them.

First only look (changes nothing):   python STAGE_1/fix_years.py
Then really change:                  python STAGE_1/fix_years.py --apply

What it does (with --apply):
  * Keeps an original copy of every file it changes in STAGE_1/chunks_backup_yearfix/ first (can be undone).
  * Changes each chunk's "year", and also the year in a table chunk's first line ("... data for Home Depot 2018:").
  * Does NOT rename the file (Home Depot_2018_10K_chunks.json may have year 2017) -- everything is logged in
    STAGE_1/eval/year_fixes.json.
  * Afterwards:  python STAGE_1/build_embeddings.py   -> only these files are embedded again.

How it decides:
  * If 70%+ of a company's files are shifted the same way (e.g. Home Depot: all 1 year ahead), the same shift is
    applied to ALL of that company's files (the company names its years differently).
  * Otherwise only the odd file is fixed (e.g. Southwest 2026 -> 2025).
  * If a fix would give one company the same year twice, nothing changes and it is reported.
"""
import argparse
import json
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path

from check_data import data_year


RETIRED = """fix_years.py is retired (28 Dec 2026). It gave some companies their OWN name for a year (Target's
"2020" for the year to Jan 30, 2021), so file names and data disagreed. One rule now holds for every company:
the year a fiscal year ends, from the cover -- see year_audit.py (check) and apply_year_rule.py (fix).
Run with --old-rule only to look at what it used to do."""


def main():
    import sys
    if "--old-rule" not in sys.argv:
        raise SystemExit(RETIRED)
    sys.argv.remove("--old-rule")
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunks", default="STAGE_1/chunks")
    ap.add_argument("--apply", action="store_true", help="really change (otherwise only shows)")
    ap.add_argument("--backup", default="STAGE_1/chunks_backup_yearfix")
    ap.add_argument("--log", default="STAGE_1/eval/year_fixes.json")
    ap.add_argument("--force", nargs="*", default=[], metavar="COMPANY=SHIFT",
                    help='shift ALL files of a company, e.g. "Lowes=-1": for a company that names its fiscal year by '
                         'the year it starts (Lowe\'s fiscal 2025 ends Jan 2026) when the data signals are mixed')
    a = ap.parse_args()

    root = Path(a.chunks)
    files = sorted(root.rglob("*_chunks.json"))
    if not files:
        raise SystemExit(f"No *_chunks.json found: {root.resolve()}")

    info = defaultdict(list)            # company -> [dict]
    for f in files:
        ch = json.load(open(f, encoding="utf-8"))
        if not ch:
            continue
        comp = str(ch[0].get("company", "")).strip()
        label = int(str(ch[0].get("year", "0")).strip() or 0)
        dy, why = data_year(ch)
        info[comp].append(dict(file=f, label=label, data=dy, why=why,
                               off=(dy - label) if dy is not None else None))

    force = {}
    for item in a.force:
        name, _, shift = item.rpartition("=")
        force[name.strip()] = int(shift)
    plan, problems = [], []
    for comp, L in sorted(info.items()):
        offs = Counter(x["off"] for x in L if x["off"] not in (0, None))
        if comp in force:
            new = {x["file"]: x["label"] + force[comp] for x in L}
            rule = f"forced: all files {force[comp]:+d}"
            offs = offs or Counter({force[comp]: len(L)})
        if not offs:
            continue
        common, k = offs.most_common(1)[0]
        if comp in force:
            pass
        elif k >= 0.7 * len(L):
            new = {x["file"]: x["label"] + common for x in L}
            rule = f"company rule: all files {common:+d}"
        else:
            new = {x["file"]: (x["label"] + x["off"] if x["off"] not in (0, None) else x["label"]) for x in L}
            rule = "only the odd file"
        years = list(new.values())
        if len(set(years)) != len(years):
            dup = sorted(y for y, n in Counter(years).items() if n > 1)
            detail = "\n".join(f"        {Path(x['file']).name}: label {x['label']} -> data {x['data']}  [{x['why']}]"
                               for x in sorted(L, key=lambda z: z["label"]))
            problems.append(f"{comp}: the fix would create a year twice ({dup}) -- nothing changed. Files:\n{detail}")
            continue
        for x in L:
            if new[x["file"]] != x["label"]:
                plan.append(dict(company=comp, file=str(x["file"]), old=x["label"], new=new[x["file"]],
                                 rule=rule, evidence=x["why"]))

    if not plan and not problems:
        print("All good -- no year needs changing.")
        return
    print(f"{len(plan)} files will get a new year:\n")
    for p in plan:
        print(f"  {Path(p['file']).name:42s} {p['old']} -> {p['new']}   [{p['rule']}]")
        print(f"      saboot: {p['evidence']}")
    for pr in problems:
        print("  ! " + pr)

    if not a.apply:
        print("\nNothing changed yet. If this looks right, run:  python STAGE_1/fix_years.py --apply")
        return

    bk = Path(a.backup)
    for p in plan:
        f = Path(p["file"])
        dst = bk / f.relative_to(root)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists():
            shutil.copy2(f, dst)
        ch = json.load(open(f, encoding="utf-8"))
        old, new = p["old"], p["new"]
        for c in ch:
            c["year"] = str(new) if isinstance(c.get("year"), str) else new
            t = c.get("text") or ""
            if t.startswith("The following table shows"):
                first, _, rest = t.partition("\n")
                first = re.sub(rf"^(The following table shows .* data for .*?)\b{old}\b(\s*:)", rf"\g<1>{new}\2", first, count=1)
                c["text"] = first + ("\n" + rest if rest else "")
        tmp = f.with_suffix(".tmp")
        json.dump(ch, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        tmp.replace(f)
    log = Path(a.log)
    log.parent.mkdir(parents=True, exist_ok=True)
    earlier = []
    if log.exists():                                   # keep the record of earlier fixes (Home Depot ...)
        try:
            earlier = json.loads(log.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            earlier = []
    log.write_text(json.dumps(earlier + plan, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nHo gaya. Backup: {bk.resolve()}\nLog: {log.resolve()}")
    print("Now run:  python STAGE_1/build_embeddings.py   (only these files are rebuilt)")


if __name__ == "__main__":
    main()