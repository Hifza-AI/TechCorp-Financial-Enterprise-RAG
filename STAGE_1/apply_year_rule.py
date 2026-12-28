"""
apply_year_rule.py  -  makes every filing follow the ONE year rule of year_audit.py (file name = data inside).

    Year = the calendar year in which the fiscal year ends, from the cover; a year ending in the first 10 days of
    January belongs to the year before. The same for all 110 companies.

year_audit.py found two kinds of filings that break it (28 Dec 2026):
  DATA  40 files (Target, Lowe's, Dollar General, Home Depot): the file name follows the rule, but fix_years.py had
        relabelled the data inside with the company's own name for the year (one year less). -> the data's year
        is set back to the rule year (every chunk's "year", and the year in a table's first line).
  NAME  11 files (Workday, Southwest 2026): the data follows the rule, the file name does not.
        -> the chunks file, its "file_name" field and the PDF are renamed to the rule year.
        Renames are done from the newest year down, so Workday_2016 -> 2017 never overwrites the old 2017.
        If the new name already belongs to ANOTHER filing of the same year (a duplicate), nothing is renamed
        and it is reported.

First only look (changes nothing):   python STAGE_1/apply_year_rule.py
Then really change:                  python STAGE_1/apply_year_rule.py --apply
Every changed or renamed file is copied first to STAGE_1/chunks_backup_yearrule/ (PDFs are only renamed).
Log: STAGE_1/eval/year_rule_changes.json.

Afterwards rebuild, in this order:  build_embeddings.py, facts_db.py build, metrics_db.py build,
validate_xbrl.py, financials_db.py build -- then year_audit.py must say OK for all 1100.
"""
import argparse
import json
import re
import shutil
from pathlib import Path

import year_audit as Y

HERE = Path(__file__).resolve().parent
BACKUP = HERE / "chunks_backup_yearrule"
LOG = HERE / "eval" / "year_rule_changes.json"
FIRST_LINE = re.compile(r"^(The following table shows .*? data for .*?)\b(\d{4})\b(\s*:)")


def relabel(chunks, new):
    """Every chunk's year -> new; a table's first line "... data for Target 2020:" -> 2021."""
    for c in chunks:
        c["year"] = str(new) if isinstance(c.get("year"), str) else new
        t = c.get("text") or ""
        if t.startswith("The following table shows"):
            first, nl, rest = t.partition("\n")
            first = FIRST_LINE.sub(rf"\g<1>{new}\g<3>", first, count=1)
            c["text"] = first + nl + rest
    return chunks


def renamed(name, old, new):
    """'Workday (WDAY)_2016_10K_chunks.json' -> 'Workday (WDAY)_2017_10K_chunks.json' (only the _YYYY_10K part)."""
    return re.sub(rf"_{old}_(10-?K)", rf"_{new}_\1", name, count=1, flags=re.I)


def plan(rows, chunks_dir=Y.CHUNKS):
    """rows from year_audit -> (relabels, renames, problems)."""
    files = {p.name.replace("_chunks.json", ""): p for p in Path(chunks_dir).rglob("*_chunks.json")}
    relabels, renames, problems = [], [], []
    for r in rows:
        if "DATA" in r["status"] and "NAME" not in r["status"]:
            relabels.append({"file": str(files[r["file"]]), "old": r["data_year"], "new": r["rule_year"]})
    name_rows = sorted((r for r in rows if "NAME" in r["status"]), key=lambda r: -(r["name_year"] or 0))
    moving = {r["file"] for r in name_rows}
    blocked = set()                                   # a company with a blocked rename keeps all its names
    for r in name_rows:
        src = files[r["file"]]
        if r["name_year"] is None:
            problems.append(f"{r['file']}: no year in the file name")
            blocked.add(r["company"])
            continue
        dst = src.with_name(renamed(src.name, r["name_year"], r["rule_year"]))
        taken = dst.name.replace("_chunks.json", "")
        if taken in files and taken not in moving:
            problems.append(f"{r['file']} -> {dst.name}: that name already belongs to another filing of "
                            f"{r['rule_year']} (cover {r['cover_end']}); a duplicate? nothing renamed")
            blocked.add(r["company"])
            continue
        renames.append({"company": r["company"], "file": str(src), "to": str(dst), "old": r["name_year"],
                        "new": r["rule_year"], "data_year": r["data_year"]})
    renames = [x for x in renames if x["company"] not in blocked]
    return relabels, renames, problems


def backup(path):
    dst = BACKUP / Path(path).relative_to(Y.CHUNKS)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists():
        shutil.copy2(path, dst)


def write_json(path, data):
    tmp = Path(path).with_suffix(".tmp")
    json.dump(data, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    tmp.replace(path)


def apply(relabels, renames):
    for x in relabels:
        backup(x["file"])
        write_json(x["file"], relabel(json.load(open(x["file"], encoding="utf-8")), x["new"]))
    for x in renames:                                 # newest first, see plan()
        src, dst = Path(x["file"]), Path(x["to"])
        backup(src)
        ch = json.load(open(src, encoding="utf-8"))
        for c in ch:
            if c.get("file_name"):
                c["file_name"] = renamed(c["file_name"], x["old"], x["new"])
        write_json(dst, ch)
        src.unlink()
        pdf = Y.pdf_for(src)
        if pdf:
            pdf.rename(pdf.with_name(renamed(pdf.name, x["old"], x["new"])))
            x["pdf"] = str(pdf)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    rows = [Y.audit_file(p) for p in sorted(Y.CHUNKS.rglob("*_chunks.json"))]
    relabels, renames, problems = plan(rows)
    print(f"{len(relabels)} files get the rule year inside, {len(renames)} files are renamed\n")
    for x in relabels:
        print(f"  data   {Path(x['file']).name:<45} {x['old']} -> {x['new']}")
    for x in renames:
        print(f"  rename {Path(x['file']).name:<45} -> {Path(x['to']).name}")
    for p in problems:
        print(f"  ! {p}")
    if not a.apply:
        print("\nNothing changed yet. If this looks right:  python STAGE_1/apply_year_rule.py --apply")
        return
    apply(relabels, renames)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text(json.dumps({"relabels": relabels, "renames": renames, "problems": problems}, indent=2),
                   encoding="utf-8")
    print(f"\nDone. Backup: {BACKUP}   Log: {LOG}\nNext: rebuild (see the top of this file), then year_audit.py.")


if __name__ == "__main__":
    main()
