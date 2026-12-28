"""metrics_db.build runs end to end on a tiny facts database: a normal filing, a start-year retailer (Target)
and a total row without a year column (the crash of 27 Dec 2026)."""
import sqlite3

import facts_db
import metrics_db


def add_table(con, tid, comp, year, fname, title, cells):
    con.execute("INSERT INTO tables VALUES (?,?,?,?,0,'50','Item 8',?,1,'millions','x')", (tid, comp, year, fname, title))
    for label, col_label, col_year, value in cells:
        con.execute("INSERT INTO facts VALUES (?,?,?,?,?,?,?,0)",
                    (tid, label, facts_db.norm(label), col_label, col_year, f"{value:,}", value))


def test_build_end_to_end(tmp_path):
    db = tmp_path / "facts.db"
    con = sqlite3.connect(db)
    con.executescript(facts_db.SCHEMA)
    add_table(con, 1, "CSX", 2025, "CSX_2025_10K", "Consolidated Balance Sheets",
              [("Total assets", "December 31, 2025", 2025, 43000), ("Total assets", "December 31, 2024", 2024, 42000),
               ("Total liabilities and shareholders' equity", "", None, 43000)])
    # Target fiscal 2024 = file Target_2025_10K with year 2024 (fix_years); balance sheet dated by the year end
    add_table(con, 2, "Target", 2024, "Target_2025_10K", "Consolidated Statements of Operations",
              [("Net earnings", "2024", 2024, 4091), ("Net earnings", "2023", 2023, 4138)])
    add_table(con, 3, "Target", 2024, "Target_2025_10K", "Consolidated Statements of Financial Position",
              [("Total assets", "February 1, 2025", 2025, 57769), ("Total assets", "February 3, 2024", 2024, 55356)])
    con.commit()
    con.close()
    metrics_db.build(str(db))
    con = sqlite3.connect(db)
    got = {(c, fy, m): v for c, fy, m, v in con.execute("SELECT company, fiscal_year, metric, value FROM metrics")}
    con.close()
    assert got[("CSX", 2025, "total_assets")] == 43000
    assert got[("Target", 2024, "net_income")] == 4091
    assert got[("Target", 2024, "total_assets")] == 57769        # the "February 1, 2025" column is fiscal 2024
    assert ("Target", 2025, "total_assets") not in got


def test_one_year_rule_moves_company_named_columns_forward(tmp_path):
    """After apply_year_rule.py: Target_2025_10K has year 2025 (the year to Feb 1, 2025). Its income statement says
    "2024" (Target's name for that year) -> fiscal 2025; the dated balance sheet is 2025 already."""
    db = tmp_path / "facts.db"
    con = sqlite3.connect(db)
    con.executescript(facts_db.SCHEMA)
    add_table(con, 1, "CSX", 2025, "CSX_2025_10K", "Consolidated Statements of Income",
              [("Net earnings", "2025", 2025, 3000), ("Net earnings", "2024", 2024, 2900)])
    add_table(con, 2, "CSX", 2025, "CSX_2025_10K", "Consolidated Balance Sheets",
              [("Total assets", "December 31, 2025", 2025, 43000), ("Total assets", "December 31, 2024", 2024, 42000)])
    add_table(con, 3, "Target", 2025, "Target_2025_10K", "Consolidated Statements of Operations",
              [("Net earnings", "2024", 2024, 4091), ("Net earnings", "2023", 2023, 4138)])
    add_table(con, 4, "Target", 2025, "Target_2025_10K", "Consolidated Statements of Financial Position",
              [("Total assets", "February 1, 2025", 2025, 57769), ("Total assets", "February 3, 2024", 2024, 55356)])
    # TJX names its years by the end: same table shapes, but its SEC "fy" equals the year-end year -> not moved
    add_table(con, 5, "TJX", 2025, "TJX_2025_10K", "Consolidated Statements of Income",
              [("Net income", "Fiscal 2024", 2024, 4474)])
    add_table(con, 6, "TJX", 2025, "TJX_2025_10K", "Consolidated Balance Sheets",
              [("Total assets", "February 1, 2025", 2025, 31749)])
    import xbrl_db
    con.executescript(xbrl_db.SCHEMA) if hasattr(xbrl_db, "SCHEMA") else None
    con.execute("CREATE TABLE IF NOT EXISTS xbrl_facts(company TEXT, taxonomy TEXT, concept TEXT, label TEXT, "
                "unit TEXT, value REAL, start TEXT, end TEXT, fy INTEGER, fp TEXT, form TEXT, filed TEXT, accn TEXT, "
                "frame TEXT)")
    for comp, fy in (("Target", 2024), ("TJX", 2025), ("CSX", 2025)):
        end = "2025-02-01" if comp != "CSX" else "2025-12-31"
        start = "2024-02-04" if comp != "CSX" else "2025-01-01"
        con.execute("INSERT INTO xbrl_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (comp, "us-gaap", "Revenues", "", "USD", 1.0, start, end, fy, "FY", "10-K", "", f"a-{comp}", ""))
    con.commit()
    con.close()
    metrics_db.build(str(db))
    con = sqlite3.connect(db)
    got = {(c, fy, m): v for c, fy, m, v in con.execute("SELECT company, fiscal_year, metric, value FROM metrics")}
    con.close()
    assert got[("Target", 2025, "net_income")] == 4091
    assert got[("Target", 2025, "total_assets")] == 57769
    assert ("Target", 2024, "net_income") not in got
    assert got[("CSX", 2025, "net_income")] == 3000            # a normal company is not moved
    assert ("TJX", 2025, "net_income") not in got              # TJX's "Fiscal 2024" stays 2024 (end-named)


def test_start_named_from_sec():
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE xbrl_facts(company TEXT, taxonomy TEXT, concept TEXT, label TEXT, unit TEXT, value REAL, "
                "start TEXT, end TEXT, fy INTEGER, fp TEXT, form TEXT, filed TEXT, accn TEXT, frame TEXT)")
    rows = [("Target", "2020-02-02", "2021-01-30", 2020, "t1"), ("TJX", "2020-02-02", "2021-01-30", 2021, "j1"),
            ("L3Harris", "2020-01-04", "2021-01-01", 2020, "l1"), ("Chevron", "2020-01-01", "2020-12-31", 2020, "c1")]
    for comp, st, en, fy, accn in rows:
        con.execute("INSERT INTO xbrl_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (comp, "us-gaap", "Revenues", "", "USD", 1.0, st, en, fy, "FY", "10-K", "", accn, ""))
    assert metrics_db.start_named_companies(con) == {"Target"}
