"""Cash & equivalents when a company tags only "cash + restricted cash" (Chevron 2024+): total minus restricted."""
import sqlite3

import financials_db as F

COLS = "company, taxonomy, concept, label, unit, value, start, end, fy, fp, form, filed, accn, frame"


def db_with(rows):
    con = sqlite3.connect(":memory:")
    con.execute(f"CREATE TABLE xbrl_facts({COLS})")
    for concept, value, end, accn, filed in rows:
        con.execute(f"INSERT INTO xbrl_facts({COLS}) VALUES ('CHEVRON','us-gaap',?,'', 'USD',?,NULL,?,0,'FY',"
                    f"'10-K',?,?,NULL)", (concept, value, end, filed, accn))
    return con


def test_total_minus_restricted_parts():
    con = db_with([(F.TOTAL_CASH, 7.0e9, "2024-12-31", "A24", "2025-02-20"),
                   ("RestrictedCashCurrent", 0.5e9, "2024-12-31", "A24", "2025-02-20"),
                   ("RestrictedCashNoncurrent", 1.0e9, "2024-12-31", "A24", "2025-02-20"),
                   # the next 10-K repeats FY2024 as its prior year: the first report wins
                   (F.TOTAL_CASH, 7.1e9, "2024-12-31", "A25", "2026-02-20"),
                   ("RestrictedCashCurrent", 0.5e9, "2024-12-31", "A25", "2026-02-20")])
    v, accn, end, parts = F.derived_cash(con, "CHEVRON", 2024)
    assert v == 5.5e9 and accn == "A24" and end.year == 2024 and parts


def test_total_alone_is_used_and_marked():
    # no restricted cash tagged (most companies with none): the total is the cash, and the result says so
    con = db_with([(F.TOTAL_CASH, 7.0e9, "2024-12-31", "A24", "2025-02-20")])
    v, accn, end, parts = F.derived_cash(con, "CHEVRON", 2024)
    assert v == 7.0e9 and not parts


def test_other_years_are_not_used():
    con = db_with([(F.TOTAL_CASH, 7.0e9, "2023-12-31", "A23", "2024-02-20"),
                   ("RestrictedCashCurrent", 0.5e9, "2023-12-31", "A23", "2024-02-20")])
    assert F.derived_cash(con, "CHEVRON", 2024) is None


def test_unit_fix_only_for_an_exact_thousand_factor():
    assert F.unit_fix(6.72e6, 7.0e9) == 6.72e9            # Clorox FY2026 net sales read as thousands
    assert F.unit_fix(7.1e12, 7.0e9) == 7.1e9             # the other way round
    assert F.unit_fix(4.455e9, 1.3e11) is None            # Boeing segment assets: 30x off, not a unit error
    assert F.unit_fix(7.0e9, 7.0e9) is None
