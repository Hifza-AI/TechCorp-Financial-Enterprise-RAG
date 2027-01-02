"""
debug_capex.py  -  why is free cash flow n/a for some companies?
Shows, per company: the capex rows in the financials table (year, status, value) and the SEC XBRL concepts
from 10-Ks whose name looks like capital spending, so we can see which concept the company really uses.

Run (repo root):
    python STAGE_1/debug_capex.py "EOG Resources" ConocoPhillips "NextEra Energy" "Valero Energy" CHEVRON
"""
import re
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
        # what the company's own 10-K of each year shows: the line, this year, the year before (2 Jan 2027)
        import analyst as AN
        print("  Spending lines of its own 10-Ks (this year / the year before, in million dollars):")
        for y in range(2019, 2027):
            seen = set()
            for f in AN.own_figures(DB, comp, y):
                if re.search(r"Payments(?:To|For)|Capital|Expenditure|Additions|NetCashProvidedByUsedInOperating|NetCashProvidedByUsedInInvesting", f["concept"]) and f["now"] and f["concept"] not in seen:
                    seen.add(f["concept"])
                    print(f"    {y} {f['concept'][:84]:84s} {f['now'] / 1e6:>10,.0f} {(f['before'] or 0) / 1e6:>10,.0f}")
    con.close()


ROWS = re.compile(r"capital|propert|plant|equipment|nuclear fuel|independent power|software|satellite|rental|intangible|aps investments|contract cost|leased to others|network|vehicle|store|restaurant|operating activities|investing activities", re.I)
OUT = "STAGE_1/eval/capex_rows.txt"


def rows():
    """The printed cash flow statement beside the figure we use: of every company for its last year, and of all years where the figure is missing. Writes OUT."""
    import agent as AG
    import analyst as AN
    ag = AG.Agent(DB)
    panel = ag.panel()
    AN.complete(ag)
    con, out = sqlite3.connect(DB), []
    for c in sorted(panel):
        known = sorted(y for y, r in panel[c].items() if r.get("revenue") is not None)
        gaps = [y for y in known if y >= 2019 and panel[c][y].get("capex") is None]
        out.append(f"== {c} | last {known[-1]} | missing {gaps}")
        for y in known:
            if y >= 2019:
                v = panel[c][y]
                out.append("   ours %s capex %s, operating %s" % (y, *(f"{v[k] / 1e6:,.1f}" if v.get(k) is not None else "-" for k in ("capex", "operating_cash_flow"))))
        for y in sorted({known[-1], *gaps, *(g + 1 for g in gaps), *(y for y in known if y >= 2019 and (c in AN.MORE_CAPEX or c in AN.PARTIAL_CAPEX))}):
            lines = {}
            for page, title, section, unit, label, col, text in con.execute(
                    "SELECT t.pages, t.title, t.section, t.unit, f.row_label, f.col_year, f.value_text FROM facts f JOIN tables t ON t.id = f.table_id "
                    "WHERE t.company=? AND t.year=? AND f.pct=0 ORDER BY t.id, f.rowid", (c, y)):
                if re.search(r"cash ?flow", f"{title} {section}", re.I) and ROWS.search(label or ""):
                    lines.setdefault((page, (title or "")[:60], unit, label[:110]), []).append(f"{col}:{text}")
            out += [f"   {y} p{k[0]} [{k[1]}] {k[2]} | {k[3]} | {' '.join(v[:4])}" for k, v in lines.items()][:40]
    con.close()
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    print(f"{len(out)} lines written: {OUT}")


def number():
    """What the number tool hands the model for the free cash flow of every company with more than one spending line. No model, no cost."""
    import analyst as AN
    import financials_db as F
    data = F.FinancialData(DB)
    for c in sorted({*AN.MORE_CAPEX, *AN.PARTIAL_CAPEX}):
        s = data.source(f"What is the free cash flow of {c}?", [c], [])
        print("\n".join(x for x in (s["text"] if s else f"{c}: nothing").splitlines() if "ree cash flow" in x and "FY" in x))


if __name__ == "__main__":
    if sys.argv[1:] == ["rows"]:
        sys.exit(rows())
    if sys.argv[1:] == ["number"]:
        sys.exit(number())
    main(sys.argv[1:] or ["EOG Resources", "ConocoPhillips", "NextEra Energy", "Valero Energy", "CHEVRON"])
