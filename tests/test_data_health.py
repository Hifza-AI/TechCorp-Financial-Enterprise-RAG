"""The data health audit finds gaps, stale data and impossible numbers, and stays quiet on clean data."""
import sqlite3

import analysis as AN
import data_health as H

B = 1e9


def make(tmp_path, rows):
    db = tmp_path / "facts.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE financials(company TEXT, fiscal_year INTEGER, metric TEXT, value REAL, status TEXT)")
    con.executemany("INSERT INTO financials VALUES (?,?,?,?,?)", rows)
    con.execute("CREATE TABLE company_sectors(company TEXT, sector TEXT)")
    con.executemany("INSERT INTO company_sectors VALUES (?,?)", [("Clean", "Tech"), ("Messy", "Tech")])
    con.commit()
    con.close()
    return str(db)


def year(comp, fy, **m):
    st = m.pop("status", "sec_verified")
    return [(comp, fy, k, v * B, st) for k, v in m.items()]


def run(db):
    data, sector = H.load(db)
    return H.audit(data, sector, AN.load_panel(db, list(data)))


def test_clean_company_has_no_problems(tmp_path):
    rows = []
    for i, fy in enumerate(range(2020, 2026)):
        rows += year("Clean", fy, revenue=10 + i, net_income=1, total_assets=20, equity=10, cash=2,
                     operating_cash_flow=3, capex=-1)
    found = run(make(tmp_path, rows))
    assert [f for f in found if f["kind"] in ("gap", "stale", "implausible", "fallback")] == []


def test_messy_company_is_caught(tmp_path):
    rows = []
    for i, fy in enumerate(range(2020, 2026)):
        rows += year("Messy", fy, revenue=10 + i, net_income=1, total_assets=20, equity=10, operating_cash_flow=3)
    rows += year("Messy", 2023, capex=-1)                               # capex only in one year -> gap
    rows += year("Messy", 2024, cash=50)                                # cash larger than total assets
    rows = [r for r in rows if not (r[1] == 2025 and r[2] == "revenue")]
    rows += year("Messy", 2025, revenue=16, status="pdf_unchecked")     # newest revenue not trusted -> stale
    found = run(make(tmp_path, rows))
    kinds = {(f["kind"], f["metric"]) for f in found}
    assert ("gap", "capex") in kinds and ("gap", "revenue") in kinds
    assert ("stale", "revenue") in kinds
    assert ("implausible", "cash") in kinds
    gap = next(f for f in found if f["kind"] == "gap" and f["metric"] == "revenue")
    assert gap["fiscal_year"] == "2025" and "pdf_unchecked 1" in gap["detail"]


def test_revenue_jump_is_implausible(tmp_path):
    rows = year("Clean", 2024, revenue=10, net_income=1) + year("Clean", 2025, revenue=80, net_income=1)
    found = run(make(tmp_path, rows))
    assert any(f["kind"] == "implausible" and f["metric"] == "revenue" for f in found)
