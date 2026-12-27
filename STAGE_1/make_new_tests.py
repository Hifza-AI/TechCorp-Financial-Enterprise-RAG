"""
make_new_tests.py  -  writes a retrieval test set for the 60 companies added in v2 (add_companies.py), with gold
answers taken from the filings themselves, so the new companies are tested the way the first 50 were.

The rule is fixed here, before any question is run:
  * two questions per company (120 in all); the year cycles through FY2016-FY2025 by the company's place in
    NEW_COMPANIES, so every year is used and nobody picks "easy" years
  * question 1, a number: revenue, net income, total assets, operating cash flow or cash, in turn (if a company
    has no usable figure for its metric in any year, the next metric is tried). Only a figure the serving layer
    marks sec_verified (the PDF table value matched the SEC's XBRL) and that carries a PDF page.
    Gold answer = the figure as printed in the PDF (e.g. "4,980"), gold page = that page
  * question 2, text: who audited the financial statements (the auditor's signature in the filing, e.g.
    "/s/ KPMG LLP"). Employee counts were tried and dropped before any run: the first "approximately N
    employees" line is often about a subsidiary (General Dynamics "2,700"), so the gold would be wrong
  * wording styles rotate: plain English, casual lower case with no year word, Roman Urdu, ticker
  * a company/year without a usable figure moves to the next year (logged in the notes column)

Run once (repo root), then commit the CSV BEFORE running the retriever on it:
    python STAGE_1/make_new_tests.py
    python STAGE_1/retriever.py --questions STAGE_1/eval/new_company_questions.csv
"""
import csv
import json
import re
import sqlite3
from pathlib import Path

from add_companies import NEW_COMPANIES

HERE = Path(__file__).resolve().parent
DB = HERE / "facts.db"
CHUNKS = HERE / "chunks"
OUT = HERE / "eval" / "new_company_questions.csv"
YEARS = list(range(2016, 2026))
METRICS = ["revenue", "net_income", "total_assets", "operating_cash_flow", "cash"]
WORDS = {"revenue": ("total revenue", "revenue", "ki revenue kitni thi", "revenue"),
         "net_income": ("net income", "profit", "ka net income kitna tha", "net income"),
         "total_assets": ("total assets", "total assets", "ke total assets kitne the", "total assets"),
         "operating_cash_flow": ("cash from operating activities", "operating cash flow",
                                 "ka operating cash flow kitna tha", "operating cash flow"),
         "cash": ("cash and cash equivalents", "how much cash", "ke paas kitna cash tha", "cash and equivalents")}
AUDITOR = re.compile(r"/s/\s*(PricewaterhouseCoopers LLP|Ernst\s*&\s*Young LLP|Deloitte\s*&\s*Touche LLP|KPMG LLP|"
                     r"Grant Thornton LLP|BDO USA,? LLP|RSM US LLP)", re.I)
EMPLOYEES = re.compile(r"(?:approximately|about|over|more than)\s+(\d{1,3}(?:,\d{3})+)\s+(?:full[- ]time\s+)?"
                       r"(?:employees|team members|associates|people)", re.I)


def chunk_files(company):
    """{year: path} for the company's chunk files (file names: '<Company>_<year>_10K_chunks.json')."""
    out = {}
    for p in CHUNKS.rglob(f"{company}_*_chunks.json"):
        m = re.match(re.escape(company) + r"_(\d{4})_", p.name)
        if m:
            out[int(m.group(1))] = p
    return out


def first_page(chunk):
    pages = chunk.get("page_numbers") or []
    return min(pages) if pages else None


def text_fact(path, employees=False):
    """(kind, answer, page) for the auditor's signature, or None. employees=True also tries the employee count
    (not used for the test set, see the docstring)."""
    chunks = json.load(open(path, encoding="utf-8"))
    for c in chunks:
        m = AUDITOR.search(c.get("text") or "")
        if m and first_page(c):
            return "auditor", re.sub(r"\s+", " ", m.group(1)), first_page(c)
    if employees:
        for c in chunks:
            m = EMPLOYEES.search(c.get("text") or "")
            if m and first_page(c):
                return "employees", m.group(1), first_page(c)
    return None


def number_fact(con, company, year, metric):
    r = con.execute("SELECT pdf_value_text, page FROM financials WHERE company=? AND fiscal_year=? AND metric=? "
                    "AND status='sec_verified' AND page IS NOT NULL AND pdf_value_text IS NOT NULL",
                    (company, year, metric)).fetchone()
    if not r or not re.search(r"\d", r[0] or ""):
        return None
    page = re.match(r"\d+", str(r[1]))
    return (r[0].strip("() "), int(page.group(0))) if page else None


def possessive(name):
    return name + ("'" if name.endswith("s") else "'s")


def number_question(company, ticker, year, metric, style):
    w = WORDS[metric][style]
    if style == 0:
        return f"What was {possessive(company)} {w} in fiscal {year}?"
    if style == 1:
        return f"{company.lower()} {w} {year}"
    if style == 2:
        return f"{year} mein {company} {w}?"
    return f"{ticker} {w} FY{year}"


def text_question(company, ticker, year, kind, style):
    if kind == "auditor":
        return [f"Who audited {possessive(company)} financial statements for {year}?",
                f"{company.lower()} auditor {year}",
                f"{year} mein {company} ka auditor kaun tha?",
                f"Which firm audited {ticker} in {year}?"][style]
    return [f"How many employees did {company} have in {year}?",
            f"how many people work at {company.lower()} {year}",
            f"{year} mein {company} mein kitne log kaam karte thay?",
            f"{ticker} employee count {year}"][style]


def main():
    con = sqlite3.connect(DB)
    rows, n = [], 0
    for i, (company, ticker, sector) in enumerate(NEW_COMPANIES):
        files = chunk_files(company)
        style_a, style_b = i % 4, (i + 2) % 4
        start = i % len(YEARS)
        order = YEARS[start:] + YEARS[:start]
        # question 1: a verified number (its metric first, then the next ones in turn)
        found = None
        for j in range(len(METRICS)):
            metric = METRICS[(i + j) % len(METRICS)]
            for k, year in enumerate(order):
                fact = number_fact(con, company, year, metric)
                if fact:
                    found = (metric, year, fact, j, k)
                    break
            if found:
                break
        if found:
            metric, year, fact, j, k = found
            note = f"{sector}; {metric}; style {style_a}"
            if j:
                note += f"; {METRICS[i % len(METRICS)]} had no verified figure in any year"
            elif k:
                note += f"; FY{order[0]} had no verified figure"
            n += 1
            rows.append({"id": f"N{n:03d}", "question": number_question(company, ticker, year, metric, style_a),
                         "company": company, "year": year, "answer": fact[0], "type": "number", "page": fact[1],
                         "notes": note})
        else:
            print(f"  {company}: no verified figure with a PDF page -- skipped")
        # question 2: auditor or employees, from the filing text (a different year than question 1)
        order_b = order[5:] + order[:5]
        for k, year in enumerate(order_b):
            if year not in files:
                continue
            fact = text_fact(files[year])
            if fact:
                kind, answer, page = fact
                n += 1
                rows.append({"id": f"N{n:03d}", "question": text_question(company, ticker, year, kind, style_b),
                             "company": company, "year": year, "answer": answer, "type": "text", "page": page,
                             "notes": f"{sector}; {kind}; style {style_b}"
                                      + (f"; FY{order_b[0]} had no auditor signature" if k else "")})
                break
        else:
            print(f"  {company}: no auditor signature found -- skipped")
    con.close()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["id", "question", "company", "year", "answer", "type", "page", "notes"])
        w.writeheader()
        w.writerows(rows)
    by_type = {t: sum(1 for r in rows if r["type"] == t) for t in ("number", "text")}
    print(f"{len(rows)} questions ({by_type['number']} number, {by_type['text']} text) -> {OUT}")


if __name__ == "__main__":
    main()
