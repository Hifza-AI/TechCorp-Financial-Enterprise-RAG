"""
check_table_years.py  -  does table_repair.py put the right year on the rows of stacked tables? Every table passage of
every filing is marked, and wherever a marked block has a "Net income" row, its amount is compared with the
SEC-checked net income of the year in the heading. Read-only; no model, no cost.

    python STAGE_1/check_table_years.py            -> summary, every wrong heading, stacks left without a year
    python STAGE_1/check_table_years.py --company McDonalds --show 1

right      the block's net income is the SEC net income of the heading's year
wrong      it is the net income of another year (the heading would mislead the model)
not tested the amount fits no year (for example consolidated net income while the SEC figure is the shareholders')
Headings found BY net income are right by construction, so they are counted apart and not in the percentage.
"""
import argparse
import csv
import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

import table_repair as T

HERE = Path(__file__).resolve().parent
OUT = HERE / "logs" / "table_years_check.csv"


def net_incomes(con):
    out = defaultdict(dict)
    for c, y, v in con.execute("SELECT company, fiscal_year, value FROM financials WHERE metric = 'net_income' AND "
                               "value IS NOT NULL AND status IN ('sec_verified', 'sec_only', 'pdf_verified')"):
        out[c][int(y)] = v
    return out


def income_rows(rows):
    return [r for r in T.rows_of(rows) if T.NET_INCOME.match(r[2])]


def check_passage(text, year, net_income):
    """[(heading year, how, 'right' / 'wrong' / 'not tested', year that fits)] for the blocks with net income."""
    out = []
    for y, how, rows in T.blocks(T.readable(text, year, net_income)):
        for _, last, _ in income_rows(rows)[:1]:
            fits = T.income_year(T._values(rows[last]), net_income, range(year - 4, year + 1) if year else None)
            out.append((y, how, "not tested" if fits is None else ("right" if fits == y else "wrong"), fits))
    return out


def unmarked_stack(text, year, net_income):
    """A table that repeats its net income row (one per year) and got no heading."""
    marked = T.readable(text, year, net_income)
    if T.MARK in marked or "Columns:" not in marked:
        return False
    for t in T._tables(marked.split("\n"))[1:]:
        cols = T.columns_of(t[0])
        if len(income_rows(t)) >= 2 and sum(bool(T.PLAIN_YEAR.match(c)) for c in cols) < 2 \
                and any(T.ANY_BALANCE.match(r[2]) for r in T.rows_of(t)):
            return True
    return False


def run(chunks_dir, con, company=None, show=0):
    income = net_incomes(con)
    count, files, results, stacks = Counter(), 0, [], []
    for p in sorted(Path(chunks_dir).rglob("*_chunks.json")):
        if company and company.lower() not in str(p).lower():
            continue
        chunks = json.load(open(p, encoding="utf-8"))
        if not chunks:
            continue
        files += 1
        comp, year = chunks[0].get("company", ""), int(chunks[0].get("year") or 0)
        for c in chunks:
            text = c.get("text") or ""
            if "Columns:" not in text:
                continue
            count["tables"] += 1
            pages = c.get("page_numbers") or c.get("pages") or ""
            new = T.readable(text, year, income.get(comp))
            if new != text:
                count["changed"] += 1
                if show > 0 and T.MARK in new:
                    show -= 1
                    print(f"\n--- {comp} {year} p{pages}\n" + "\n".join(x[:150] for x in new.split("\n")[:40]) + "\n")
            for y, how, verdict, fits in check_passage(text, year, income.get(comp)):
                results.append({"company": comp, "year": year, "pages": str(pages), "heading": y, "how": how,
                                "verdict": verdict, "fits": fits or ""})
            if unmarked_stack(text, year, income.get(comp)):
                stacks.append((comp, year, pages))
        if files % 200 == 0:
            print(f"  {files} filings", flush=True)
    return files, count, results, stacks


def report(files, count, results, stacks):
    dated = [r for r in results if r["how"] == "dates"]
    c = Counter(r["verdict"] for r in dated)
    tested = c["right"] + c["wrong"]
    print(f"\nfilings {files};  table passages {count['tables']};  made clearer {count['changed']}")
    print(f"\nheadings from dates, with a net income row: {len(dated)}")
    print(f"  right {c['right']}   wrong {c['wrong']}   not tested {c['not tested']}"
          + (f"      right: {100 * c['right'] / tested:.1f}% of {tested} tested" if tested else ""))
    by_income = [r for r in results if r["how"] == "net income"]
    print(f"headings found by net income (the PDF lost the date): {len(by_income)} in "
          f"{len({r['company'] for r in by_income})} companies")
    wrong = [r for r in dated if r["verdict"] == "wrong"]
    if wrong:
        print(f"\nWRONG ({len(wrong)}):")
        for r in wrong[:40]:
            print(f"  {r['company']:<28} {r['year']} p{r['pages']:<14} heading {r['heading']}, net income fits {r['fits']}")
    if stacks:
        by = Counter(s[0] for s in stacks)
        print(f"\nSTACKED TABLES LEFT WITHOUT A YEAR ({len(stacks)} passages, {len(by)} companies; the model sees them as before):")
        print("  " + ", ".join(f"{k} {n}" for k, n in by.most_common(40)))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(HERE / "facts.db"))
    ap.add_argument("--chunks", default=str(HERE / "chunks"))
    ap.add_argument("--company")
    ap.add_argument("--show", type=int, default=0, help="print this many marked passages")
    a = ap.parse_args()
    files, count, results, stacks = run(a.chunks, sqlite3.connect(a.db), a.company, a.show)
    report(files, count, results, stacks)
    if results and not a.company:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        with OUT.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, list(results[0]))
            w.writeheader()
            w.writerows(results)
        print(f"\n-> {OUT}")


if __name__ == "__main__":
    main()
