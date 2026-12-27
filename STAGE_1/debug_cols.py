"""
debug_cols.py  -  which column years do a filing's financial statement tables have? (to see how a fiscal year
ending in early January is labelled). Read-only.

Run (repo root):
    python STAGE_1/debug_cols.py Textron_2025_10K L3Harris_2025_10K Target_2025_10K
"""
import sqlite3
import sys

DB = "STAGE_1/facts.db"


def main(files):
    con = sqlite3.connect(DB)
    for name in files:
        print("=" * 90)
        rows = con.execute(
            "SELECT t.file_name, t.year, t.pages, t.title, GROUP_CONCAT(DISTINCT f.col_year) FROM tables t "
            "JOIN facts f ON f.table_id = t.id WHERE t.file_name LIKE ? AND t.statement = 1 "
            "AND f.col_year IS NOT NULL GROUP BY t.id ORDER BY CAST(t.pages AS INTEGER) LIMIT 25",
            (f"{name}%",)).fetchall()
        if not rows:
            print(f"{name}: no statement tables")
            continue
        print(f"{rows[0][0]}  (file year {rows[0][1]})")
        for _, _, pages, title, cols in rows:
            print(f"  p.{pages:<8} cols {cols:<22} {(title or '')[:60]}")
        got = con.execute("SELECT fiscal_year, metric, value_text FROM metrics WHERE file_name LIKE ? "
                          "AND metric IN ('revenue','total_assets') ORDER BY metric", (f"{name}%",)).fetchall()
        print("  metrics from this file:", "; ".join(f"FY{fy} {m} {v}" for fy, m, v in got) or "none")
    con.close()


if __name__ == "__main__":
    main(sys.argv[1:] or ["Textron_2025_10K", "L3Harris_2025_10K", "Target_2025_10K"])
