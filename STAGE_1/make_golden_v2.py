"""
make_golden_v2.py  -  harder retrieval questions for the 60 companies added in v2, in the golden set's format
(golden_questions.csv), so eval_golden.py scores them the same way. Gold answers come from the filings:
numbers only where the PDF value matched the SEC's XBRL (sec_verified) and the PDF page is known.

The rule is fixed here, before any run:
  compare        two added companies of the same sector, one figure, one year (both must be in the top 5)
                 -> one pair for each sector (the first two companies with a figure in that year), 2 pairs per sector
  calc           net margin: needs net income AND revenue of one company and year (both in the top 5)
  latest         "current" / "latest" / no time word -> the company's newest fiscal year
  out_of_scope   an added company with a year that is not in the data, and companies that are not in the index
Companies, metrics, years and wording rotate by position, so nobody picks easy cases.

Run once (repo root), then commit the CSV BEFORE running eval_golden on it:
    python STAGE_1/make_golden_v2.py
    python STAGE_1/eval_golden.py --questions STAGE_1/eval/golden_v2_new.csv --out STAGE_1/eval/golden_v2_results.csv
"""
import csv
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

from add_companies import NEW_COMPANIES

HERE = Path(__file__).resolve().parent
DB = HERE / "facts.db"
OUT = HERE / "eval" / "golden_v2_new.csv"
YEARS = list(range(2017, 2026))
LABEL = {"revenue": "revenue", "net_income": "net income", "total_assets": "total assets",
         "operating_cash_flow": "operating cash flow", "cash": "cash and cash equivalents"}


def possessive(name):
    return name + ("'" if name.endswith("s") else "'s")


def fact(con, company, year, metric):
    """(value as printed in the PDF, page) for a sec_verified figure with a PDF page, else None."""
    r = con.execute("SELECT pdf_value_text, page FROM financials WHERE company=? AND fiscal_year=? AND metric=? "
                    "AND status='sec_verified' AND page IS NOT NULL AND pdf_value_text IS NOT NULL",
                    (company, year, metric)).fetchone()
    if not r or not re.search(r"\d", r[0] or ""):
        return None
    page = re.match(r"\d+", str(r[1]))
    return (r[0].strip("() $"), int(page.group(0))) if page else None


def newest(con, company, metric):
    """The company's newest fiscal year in the data (any metric, any status): "latest" means that year. If the
    metric is not verified for that year, the company is skipped rather than given an older "latest" year."""
    r = con.execute("SELECT MAX(fiscal_year) FROM financials WHERE company=?", (company,)).fetchone()
    return r[0] if r and r[0] else None


def main():
    con = sqlite3.connect(DB)
    by_sector = defaultdict(list)
    for name, ticker, sector in NEW_COMPANIES:
        by_sector[sector].append((name, ticker))
    rows = []

    def add(prefix, question, company, year, answer, typ, page, notes):
        rows.append({"id": f"{prefix}{sum(1 for r in rows if r['id'].startswith(prefix)) + 1:02d}",
                     "question": question, "company": company, "year": year, "answer": answer, "type": typ,
                     "page": page, "notes": notes})

    # compare: two pairs per sector
    metrics = ["net_income", "revenue", "total_assets", "operating_cash_flow"]
    for si, (sector, comps) in enumerate(sorted(by_sector.items())):
        for pi in range(2):
            metric = metrics[(si + pi) % len(metrics)]
            year = YEARS[(si * 2 + pi) % len(YEARS)]
            pool = comps[pi * 3:] + comps[:pi * 3]                 # the second pair starts further down the list
            got = []
            for name, _ in pool:
                f = fact(con, name, year, metric)
                if f:
                    got.append((name, f))
                if len(got) == 2:
                    break
            if len(got) < 2:
                print(f"  compare {sector} {metric} FY{year}: fewer than two verified figures -- skipped")
                continue
            (a, fa), (b, fb) = got
            q = [f"Compare {possessive(a)} and {possessive(b)} {LABEL[metric]} in {year}.",
                 f"{a} vs {b} {LABEL[metric]} {year}"][pi]
            add("V", q, f"{a}|{b}", year, f"{fa[0]}|{fb[0]}", "compare", f"{a} p{fa[1]}; {b} p{fb[1]}",
                f"{sector}; two companies, one year")

    # calc: net margin, every sixth company
    for i, (name, ticker, sector) in enumerate(NEW_COMPANIES):
        if i % 6:
            continue
        for k in range(len(YEARS)):
            year = YEARS[(i + k) % len(YEARS)]
            ni, rev = fact(con, name, year, "net_income"), fact(con, name, year, "revenue")
            if ni and rev:
                q = [f"What was {possessive(name)} net profit margin in {year}?",
                     f"{year} mein {name} ka net margin kitna tha?"][(i // 6) % 2]
                add("V", q, name, year, f"{ni[0]}|{rev[0]}", "calc", f"p{ni[1]}; p{rev[1]}",
                    f"{sector}; needs net income and revenue")
                break
        else:
            print(f"  calc {name}: no year with both figures verified -- skipped")

    # latest: every third company
    words = ["What is {c} latest {m}?", "What are {c} current {m}?", "{n} {m}"]
    for i, (name, ticker, sector) in enumerate(NEW_COMPANIES):
        if i % 3 != 1:
            continue
        metric = ["total_assets", "cash", "revenue"][(i // 3) % 3]
        year = newest(con, name, metric)
        f = fact(con, name, year, metric) if year else None
        if not f:
            print(f"  latest {name} {metric}: no verified figure for its newest year (FY{year}) -- skipped")
            continue
        w = words[(i // 3) % 3]
        add("V", w.format(c=possessive(name), n=name.lower(), m=LABEL[metric]), name, year, f[0], "latest", f[1],
            f"{sector}; newest fiscal year (FY{year})")

    # out of scope: added companies with years not in the data, and companies not in the index
    for q, note in [("What was Visa's revenue in 2031?", "added company, future year"),
                    ("Coca-Cola net income 2012", "added company, year before the data"),
                    ("What were Kroger's total assets in 2023?", "grocer, not in the index"),
                    ("ford motor revenue 2022", "car maker, not in the index, lower case"),
                    ("Who audited Tesla in 2021?", "not in the index"),
                    ("UNH net income 2024", "ticker of a company not in the index")]:
        add("V", q, "", "", "NOT_FOUND", "out_of_scope", "", note)
    con.close()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["id", "question", "company", "year", "answer", "type", "page", "notes"])
        w.writeheader()
        w.writerows(rows)
    count = defaultdict(int)
    for r in rows:
        count[r["type"]] += 1
    print(f"{len(rows)} questions ({', '.join(f'{k} {v}' for k, v in count.items())}) -> {OUT}")


if __name__ == "__main__":
    main()
