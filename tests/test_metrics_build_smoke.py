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
