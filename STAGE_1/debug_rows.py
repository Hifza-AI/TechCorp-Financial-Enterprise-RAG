"""
debug_rows.py  -  where is a number hiding? Shows the PDF table rows whose label starts with some words, with the
table title / section (the metric layer only uses rows from the right statement), and the SEC XBRL facts of a
concept. Read-only.

Run (repo root):
    python STAGE_1/debug_rows.py ConocoPhillips "capital expenditures"
    python STAGE_1/debug_rows.py CHEVRON "cash and cash equivalents" --concept CashAndCashEquivalentsAtCarryingValue
    python STAGE_1/debug_rows.py CHEVRON "balance sheet" --find Cash
"""
import argparse
import re
import sqlite3

DB = "STAGE_1/facts.db"


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9%&]+", " ", (s or "").lower())).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("company")
    ap.add_argument("words")
    ap.add_argument("--concept", default=None)
    ap.add_argument("--since", type=int, default=2022)
    ap.add_argument("--find", default=None, help="list SEC concepts (10-K, latest years) whose name contains this")
    a = ap.parse_args()
    con = sqlite3.connect(DB)
    w = norm(a.words)
    rows = con.execute(
        "SELECT t.year, t.pages, t.statement, t.title, t.section, f.row_label, f.col_year, f.value_text "
        "FROM facts f JOIN tables t ON t.id = f.table_id WHERE t.company = ? AND t.year >= ? "
        "AND (f.row_norm = ? OR f.row_norm LIKE ?) AND f.value_num IS NOT NULL ORDER BY t.year, t.pages LIMIT 60",
        (a.company, a.since, w, w + " %")).fetchall()
    print(f"PDF rows of {a.company} starting with '{w}' (filings {a.since}+):")
    for fy, pages, stmt, title, sec, label, cy, txt in rows:
        print(f"  filing {fy} p.{pages} stmt={stmt} col {cy}: {txt!s:>10}  '{label}'")
        print(f"      title: {(title or '')[:90]!r}")
        print(f"      section: {(sec or '')[-90:]!r}")
    if not rows:
        print("  none")
    if a.find:
        print(f"\nSEC concepts of {a.company} containing '{a.find}' (10-K, end >= {a.since + 1}):")
        got = con.execute("SELECT concept, MAX(end), COUNT(*) FROM xbrl_facts WHERE company=? AND form LIKE '10-K%' "
                          "AND unit='USD' AND end >= ? AND concept LIKE ? GROUP BY concept ORDER BY concept",
                          (a.company, f"{a.since + 1}", f"%{a.find}%")).fetchall()
        for c, end, n in got:
            print(f"  {c:80s} latest {end}  ({n})")
        if not got:
            print("  none")
    if a.concept:
        print(f"\nSEC XBRL {a.concept} for {a.company} (end >= {a.since - 1}):")
        got = con.execute("SELECT end, value, form, fy, fp, accn FROM xbrl_facts WHERE company=? AND concept=? "
                          "AND end >= ? ORDER BY end, filed", (a.company, a.concept, f"{a.since - 1}")).fetchall()
        for end, v, form, fy, fp, accn in got:
            print(f"  end {end}  {v:>18,.0f}  {form} fy={fy} {fp} {accn}")
        if not got:
            print("  none")
    con.close()


if __name__ == "__main__":
    main()
