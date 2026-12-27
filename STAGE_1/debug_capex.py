"""
debug_capex.py  -  why is free cash flow n/a for some companies?
Shows, per company: the capex rows in the financials table (year, status, value) and the SEC XBRL concepts
from 10-Ks whose name looks like capital spending, so we can see which concept the company really uses.

Run (repo root):
    python STAGE_1/debug_capex.py "EOG Resources" ConocoPhillips "NextEra Energy" "Valero Energy" CHEVRON
"""
import sqlite3
import sys

DB = "STAGE_1/facts.db"
LIKE = ("%Payments%Acquire%", "%Capital%Expend%", "%Additions%Property%", "%Additions%Oil%",
        "%Payments%Capital%", "%Expenditures%")


def main(companies):
    con = sqlite3.connect(DB)
    for comp in companies:
        print("=" * 90)
        print(comp)
        rows = con.execute("SELECT fiscal_year, status, value FROM financials WHERE company=? AND metric='capex' "
                           "ORDER BY fiscal_year", (comp,)).fetchall()
        print("  financials capex:", ", ".join(f"{fy}:{st}" for fy, st, v in rows) or "NONE")
        ocf = con.execute("SELECT fiscal_year, status FROM financials WHERE company=? AND metric='operating_cash_flow' "
                          "ORDER BY fiscal_year", (comp,)).fetchall()
        print("  financials operating_cash_flow:", ", ".join(f"{fy}:{st}" for fy, st in ocf) or "NONE")
        cash = con.execute("SELECT fiscal_year, status FROM financials WHERE company=? AND metric='cash' "
                           "ORDER BY fiscal_year", (comp,)).fetchall()
        print("  financials cash:", ", ".join(f"{fy}:{st}" for fy, st in cash) or "NONE")
        for metric in ("capex", "cash"):
            got = con.execute("SELECT fiscal_year, status, value_text, unit, page, row_label FROM metrics "
                              "WHERE company=? AND metric=? AND fiscal_year>=2022 ORDER BY fiscal_year",
                              (comp, metric)).fetchall()
            print(f"  PDF metrics {metric} (2022+):")
            for fy, st, txt, unit, page, label in got:
                print(f"    {fy} {st:10s} {txt!s:>12} {unit or '':9s} p.{page}  '{label}'")
            if not got:
                print("    none")
        where = " OR ".join("concept LIKE ?" for _ in LIKE)
        q = (f"SELECT concept, COUNT(*), MAX(end) FROM xbrl_facts WHERE company=? AND form LIKE '10-K%' "
             f"AND unit='USD' AND ({where}) GROUP BY concept ORDER BY COUNT(*) DESC LIMIT 12")
        try:
            found = con.execute(q, [comp, *LIKE]).fetchall()
        except sqlite3.OperationalError:
            q = q.replace("AND form LIKE '10-K%' ", "")
            found = con.execute(q, [comp, *LIKE]).fetchall()
        print("  XBRL concepts that look like capex:")
        for c, n, end in found:
            print(f"    {c:70s} {n:5d} facts, latest {end}")
    con.close()


if __name__ == "__main__":
    main(sys.argv[1:] or ["EOG Resources", "ConocoPhillips", "NextEra Energy", "Valero Energy", "CHEVRON"])
