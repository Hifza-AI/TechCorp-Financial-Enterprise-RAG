"""The analysis layer: growth, margins and red flags come out right, untrusted numbers are left out, and the sector
scorecard ranks by the stated weights."""
import sqlite3

import pytest

import analysis as A

B = 1e9


def make_db(tmp_path, rows):
    db = tmp_path / "facts.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE financials(company TEXT, fiscal_year INTEGER, metric TEXT, value REAL, status TEXT)")
    con.executemany("INSERT INTO financials VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return str(db)


def company(name, revenue, net_income, cash=None, ocf=None, capex=None, liab=None, equity=None,
            start=2020, status="sec_verified"):
    rows = []
    for i, rev in enumerate(revenue):
        fy = start + i
        for m, series in (("revenue", revenue), ("net_income", net_income), ("cash", cash),
                          ("operating_cash_flow", ocf), ("capex", capex), ("total_liabilities", liab),
                          ("equity", equity)):
            if series is not None and series[i] is not None:
                rows.append((name, fy, m, series[i] * B, status))
    return rows


@pytest.fixture
def db(tmp_path):
    rows = []
    # grows fast, high margin, strong cash flow, low leverage
    rows += company("Strong", [10, 12, 14, 17, 20, 24], [2, 2.5, 3, 3.5, 4, 5], cash=[5, 6, 7, 8, 9, 10],
                    ocf=[3, 3, 4, 4, 5, 6], capex=[-1, -1, -1, -1, -1, -1], liab=[5] * 6, equity=[10] * 6)
    # shrinking, loss-making, cash falling, negative free cash flow, negative equity
    rows += company("Weak", [30, 29, 27, 25, 24, 22], [1, 0.5, -0.5, -1, -2, -3], cash=[9, 8, 7, 6, 5, 4],
                    ocf=[2, 1, 0.5, 0, -1, -1], capex=[-2, -2, -2, -2, -2, -2], liab=[20] * 6,
                    equity=[5, 3, 1, 0, -1, -2])
    # middle of the pack
    rows += company("Middle", [50, 51, 52, 53, 54, 55], [4, 4, 4, 4, 4, 4], cash=[3, 3, 3, 3, 3, 3],
                    ocf=[6, 6, 6, 6, 6, 6], capex=[-3, -3, -3, -3, -3, -3], liab=[40] * 6, equity=[20] * 6)
    # a number the serving layer does not trust must never be used
    rows.append(("Strong", 2026, "revenue", 999 * B, "pdf_suspect"))
    return make_db(tmp_path, rows)


def test_cagr_and_not_meaningful_cases():
    assert A.cagr(100, 200, 5) == pytest.approx(0.1487, abs=1e-4)
    assert A.cagr(-5, 10, 3) is None
    assert A.cagr(10, None, 3) is None


def test_untrusted_numbers_are_left_out(db):
    panel = A.load_panel(db)
    assert 2026 not in panel["Strong"]


def test_profile_of_a_strong_company(db):
    p = A.profile(A.load_panel(db), "Strong", years=5)
    assert (p["first_year"], p["last_year"]) == (2020, 2025)
    assert p["revenue_cagr"] == pytest.approx((24 / 10) ** (1 / 5) - 1)
    assert p["latest"]["net_margin"] == pytest.approx(5 / 24)
    assert p["latest"]["fcf"] == pytest.approx(5 * B)
    assert p["latest"]["leverage"] == pytest.approx(0.5)
    assert p["red_flags"] == []


def test_red_flags_of_a_weak_company(db):
    flags = A.profile(A.load_panel(db), "Weak", years=5)["red_flags"]
    text = " | ".join(flags)
    assert "Net loss in FY2025" in text
    assert "Revenue fell 5 years in a row" in text
    assert "Cash fell 5 years in a row" in text
    assert "Negative free cash flow" in text
    assert "equity is negative" in text


def test_scorecard_ranks_and_shows_weights(db):
    comps = ["Strong", "Weak", "Middle", "NoData"]
    card = A.scorecard(A.load_panel(db), comps, years=5)
    assert [r["company"] for r in card["ranking"]] == ["Strong", "Middle", "Weak"]
    assert card["weights"] == A.DEFAULT_WEIGHTS
    assert card["missing"] == ["NoData"]
    top = card["ranking"][0]
    assert top["growth"] == 100 and top["profitability"] == 100


def test_weights_change_the_ranking(db):
    comps = ["Weak", "Middle"]
    by_size = A.scorecard(A.load_panel(db), comps, weights={"growth": 0, "profitability": 0, "strength": 1})
    assert by_size["ranking"][0]["company"] == "Middle"


def test_percentiles_handle_ties_and_missing():
    p = A.percentiles({"a": 1, "b": 1, "c": 3, "d": None})
    assert p["c"] == 100 and p["a"] == p["b"] == 25 and p["d"] == 0
    assert A.percentiles({"x": 0.2})["x"] == 100
    assert A.percentiles({"lo": 1, "hi": 5}, higher_is_better=False)["lo"] == 100


def test_liabilities_from_assets_minus_equity(tmp_path):
    rows = company("NoLiabLine", [10, 11], [1, 1], equity=[4, 5])
    rows += [("NoLiabLine", 2020, "total_assets", 12 * B, "sec_verified"),
             ("NoLiabLine", 2021, "total_assets", 15 * B, "sec_verified")]
    p = A.profile(A.load_panel(make_db(tmp_path, rows)), "NoLiabLine", years=5)
    assert p["latest"]["leverage"] == pytest.approx((15 - 5) / 5)


def test_old_data_is_flagged_in_a_scorecard(tmp_path):
    rows = company("Fresh", [10, 11, 12, 13, 14, 15], [1] * 6)
    rows += company("Old", [10, 11, 12], [1] * 3)                   # stops at FY2022
    card = A.scorecard(A.load_panel(make_db(tmp_path, rows)), ["Fresh", "Old"])
    old = next(r for r in card["ranking"] if r["company"] == "Old")
    assert old["profile"].get("stale") and "FY2022" in old["profile"]["red_flags"][0]
    fresh = next(r for r in card["ranking"] if r["company"] == "Fresh")
    assert not fresh["profile"].get("stale")
