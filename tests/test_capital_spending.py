"""Capital spending that stands in several lines of the printed cash flow statement, or under a new name (analyst.complete, 1 Jan 2027)."""
import sqlite3

import analyst as AY
import metrics_db as M


def agent(tmp_path, company, panel, filings):
    """`filings`: {year: {row label: {year: amount in the unit of the table}}}"""
    db = str(tmp_path / "facts.db")
    con = sqlite3.connect(db)
    con.executescript("CREATE TABLE tables(id INTEGER PRIMARY KEY, company TEXT, year INTEGER, title TEXT, section TEXT, unit TEXT);"
                      "CREATE TABLE facts(table_id INTEGER, row_label TEXT, row_norm TEXT, col_year INTEGER, value_num REAL, pct INTEGER);"
                      "CREATE TABLE financials(company TEXT, fiscal_year INTEGER, metric TEXT, value REAL, status TEXT);")
    for y, row in panel.items():
        row.setdefault("revenue", 1e9)
        con.execute("INSERT INTO financials VALUES (?,?,'operating_cash_flow',?,'sec_verified')", (company, y, row["operating_cash_flow"]))
    for n, (y, rows) in enumerate(filings.items(), 1):
        con.execute("INSERT INTO tables VALUES (?,?,?,'Consolidated Statements of Cash Flows','','thousands')", (n, company, y))
        for label, cells in rows.items():
            con.executemany("INSERT INTO facts VALUES (?,?,?,?,?,0)", [(n, label, M.norm(label), c, v) for c, v in cells.items()])
    con.commit()
    con.close()
    me = type("Agent", (), {"db": db, "panel": lambda self: {company: panel}})()
    AY.complete(me)
    return panel


def test_a_year_without_a_figure_is_read_from_the_printed_line(tmp_path):
    panel = agent(tmp_path, "ConocoPhillips", {2022: {"operating_cash_flow": 28314e6, "capex": 10159e6}, 2023: {"operating_cash_flow": 19965e6}, 2024: {"operating_cash_flow": 20124e6}}, {
        2023: {"Net Cash Provided by Operating Activities": {2023: 19965, 2022: 28314}, "Cash Flows From Investing Activities Capital expenditures and investments": {2023: -11248, 2022: -10159}},
        2024: {"Net Cash Provided by Operating Activities": {2024: 20124, 2023: 19965}, "Cash Flows From Investing Activities Capital expenditures and investments": {2024: -12118, 2023: -11248}}})
    assert [panel[y]["capex"] for y in (2022, 2023, 2024)] == [10159e6, 11248e6, 12118e6]       # and the wrong unit of the table does no harm


def test_a_year_that_only_the_next_filing_settles(tmp_path):
    panel = agent(tmp_path, "Nvidia", {2021: {"operating_cash_flow": 5822e6}, 2022: {"operating_cash_flow": 9108e6, "capex": 976e6}}, {
        2022: {"Net cash provided by operating activities": {2022: 9108, 2021: 5822}, "Purchases related to property and equipment and intangible assets": {2022: -976, 2021: -1128}}})
    assert panel[2021]["capex"] == 1128e6


def test_all_lines_of_the_spending_count(tmp_path):
    panel = agent(tmp_path, "Fidelity National Information Services", {2025: {"operating_cash_flow": 2608e6, "capex": -154e6}}, {
        2025: {"Net cash provided by operating activities": {2025: 2608}, "Additions to property and equipment": {2025: -154}, "Additions to software": {2025: -835}}})
    assert panel[2025]["capex"] == 989e6


def test_nextera_has_the_printed_total_or_nothing(tmp_path):
    name = "Capital expenditures, independent power and other investments and nuclear fuel purchases"
    panel = agent(tmp_path, "NextEra Energy", {2024: {"operating_cash_flow": 13260e6, "capex": 7992e6}, 2025: {"operating_cash_flow": 12485e6, "capex": 8719e6}}, {
        2025: {"Cash flows from operating activities": {2025: 12485}, name: {2025: -24606}}})
    assert panel[2025]["capex"] == 24606e6 and "capex" not in panel[2024]


def test_another_line_with_another_past_is_not_taken(tmp_path):
    panel = agent(tmp_path, "Roper Technologies X", {2020: {"operating_cash_flow": 1525e6, "capex": 31e6}, 2021: {"operating_cash_flow": 2012e6}}, {
        2021: {"Cash provided by operating activities": {2021: 2012}, "Capital expenditures of a part": {2021: -900, 2020: -800}}})
    assert panel[2021].get("capex") is None


def test_the_number_tool_uses_the_same_spending(monkeypatch):
    import financials_db as F
    monkeypatch.setattr(AY, "whole_capex", lambda db, c: {2025: 24606e6})
    vals = {("operating_cash_flow", 2025): 12485e6, ("capex", 2025): 8719e6, ("operating_cash_flow", 2024): 13260e6, ("capex", 2024): 7992e6}
    me = type("Data", (), {"path": "x"})()
    said = F.FinancialData.whole_spending(me, "NextEra Energy", vals)
    lines = F.ratio_lines("NextEra Energy", F.ratio_specs("free cash flow"), vals)
    assert len(said) == 1 and "only $8.72 billion" in said[0]
    assert len(lines) == 1 and "FY2025" in lines[0] and "-$12.12 billion" in lines[0].replace("$-", "-$")
