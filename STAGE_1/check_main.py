"""
check_main.py  -  does the story of every year name the MAIN reason, not just a true one? No model, no cost.

check_sources.py asks whether a sentence agrees with its source. This one asks what is missing: for every year that a saved answer tells, main_points.py works out from the SEC
figures what decided the net income, takes the filing's own reasons for the sales, and holds the story against both.

Run (repo root):
    python STAGE_1/check_main.py              -> the counts, and STAGE_1/eval/main_reasons.json with every gap
    python STAGE_1/check_main.py --passages   the same, with the passages that the writer would get for each gap
    python STAGE_1/check_main.py --only "company: amazon,company: block"     only these answers, beside the counts of the last full check: what has become better?
"""
import argparse
import collections
import json
import re
from pathlib import Path

import company_report as C
import main_points as MP

HERE = Path(__file__).resolve().parent
ANSWERS, OUT, AFTER = HERE / "eval" / "all_answers.json", HERE / "eval" / "main_reasons.json", HERE / "eval" / "main_after.json"
NAMES = {"company": "Company reports", "pair": "Comparisons", "advice": "Advice (its last year)"}


def stories(entry):
    """[(company, year, text)]: the years that a saved answer tells one by one; of an advice the whole text, as the story of the last year."""
    text, out, year = entry["answer"], [], None
    if entry["tool"] == "company":
        return [(entry["companies"][0], int(m[1]), m[2]) for m in re.finditer(r"(?m)^\s*- \*\*(20\d\d): .*?\*\* (.*)$", text)]
    if entry["tool"] == "advice":
        return [(entry["companies"][0], None, "\n".join(x for x in text.split("\n") if not x.startswith(("|", "- Income tax"))))]
    for line in text.split("\n"):
        m = re.match(r"\*\*(?:FY)?(20\d\d)\*\*\s*$", line.strip())
        year = int(m[1]) if m else None if line.startswith("## ") else year
        c = next((c for c in entry["companies"] if line.startswith(f"- **{C.R.display_name(c)}")), None)
        if c and year:
            out.append((c, year, re.sub(r"^- \*\*.*?:\*\*\s*", "", line)))
    return out


def gaps_of(entry, figures):
    """[{company, year, lacks, effects, text, reasons}] for every year of an answer; `lacks` is empty when the story says what it has to."""
    source, out = {s["tag"]: s["text"] for s in entry.get("sources") or []}, []
    for company, year, text in stories(entry):
        f = figures(company)
        r = next((r for r in f["rows"] if r["year"] == (year or f["last"])), None) if f else None
        if not r or not r.get("parts"):
            continue
        lacks = set() if (MP.mentions if year is None else lambda r, t: MP.says(r, t, C.sentences))(r, text) else {"profit"}
        if year:
            lacks |= {k for k in MP.gaps({**f, "rows": [r]}, {year: text}, source, C.sentences).get(year, ()) if k == "sales"}
        out.append({"id": entry["id"], "tool": entry["tool"], "company": company, "year": r["year"], "lacks": sorted(lacks), "outside": "main" if MP.deciding(r) else "second" if MP.outside_part(r) else "", "sales_step": round(MP.sales_step(r), 4),
                    "effects": MP.effects(r), "sentence": MP.sentence(r), "item": (r.get("item") or {}).get("words"), "text": text if year else "",
                    "sales": [{"size": x["size"], "amount": x["amount"], "page": x["page"], "text": MP.said_in(x)[:500]} for x in MP.sales_reasons(company, r)[:3]] if abs(MP.sales_step(r)) >= MP.LEAST else []})
    return out


def counts(rows):
    """{tool: (years, years with a large part outside the daily business, of them not said, years with sales that moved, of them perhaps not said)}"""
    out = {}
    for tool in NAMES:
        mine = [x for x in rows if x["tool"] == tool]
        if mine:
            lacks = collections.Counter(k for x in mine for k in x["lacks"])
            out[tool] = (len(mine), sum(bool(x["outside"]) for x in mine), lacks["profit"], sum(abs(x["sales_step"]) >= MP.LEAST for x in mine) if tool != "advice" else 0, lacks["sales"])
    return out


def show(rows, before=()):
    """The counts on the screen; with `before`, the rows of the last full check, as "41 -> 0"."""
    old, step = counts(before), lambda tool, i, now: f"{old[tool][i]} -> {now}" if tool in old else str(now)
    for tool, (n, outside, a, moved, b) in counts(rows).items():
        print(f"{NAMES[tool]}: {n} years\n  tax, investments or a sale moved the profit much: {outside} years, not said: {step(tool, 2, a)}"
              + (f"\n  sales moved by 5% or more: {moved} years, the main reason perhaps not said: {step(tool, 4, b)}" if moved else ""))


def main():
    import agent as AG
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--passages", action="store_true")
    ap.add_argument("--only", default="", help="parts of the names of answers, with commas")
    a = ap.parse_args()
    agent, known = AG.Agent(str(HERE / "facts.db")), {}
    retriever = C.R.Retriever(str(HERE / "vector_store")) if a.passages else None

    def figures(company):
        if company not in known:
            known[company] = C.figures(agent, company)
        return known[company]
    only = [x.strip().lower() for x in a.only.split(",") if x.strip()]
    saved = [e for e in json.loads(ANSWERS.read_text(encoding="utf-8")) if e["tool"] in NAMES and e.get("answer") and (not only or any(x in e["id"].lower() for x in only))]
    rows = []
    for n, e in enumerate(saved, 1):
        mine = gaps_of(e, figures)
        for x in mine:
            if a.passages and x["lacks"] and e["tool"] == "company":
                f = figures(x["company"])
                r = next(r for r in f["rows"] if r["year"] == x["year"])
                _, on = MP.passages(f, r, set(x["lacks"]), retriever, [s for s in e["sources"] if str(s["tag"]).startswith("S")])
                x["passages"] = {k: [{"section": str(s["section"])[-60:], "pages": s.get("pages"), "text": s["text"][:900]} for s in ss] for k, ss in on.items()}
        rows += mine
        print(f"\r{n}/{len(saved)}", end="", flush=True)
    (AFTER if only else OUT).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    ids = {x["id"] for x in rows}
    show(rows, [x for x in json.loads(OUT.read_text(encoding="utf-8")) if x.get("id") in ids] if only and OUT.exists() else ())


if __name__ == "__main__":
    main()
