"""number_cards: SEC gold per company, and the scorer names unit and year errors."""
import sqlite3

import number_cards as N


def db():
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE xbrl_facts(company TEXT, taxonomy TEXT, concept TEXT, label TEXT, unit TEXT, value REAL, "
                "start TEXT, end TEXT, fy INTEGER, fp TEXT, form TEXT, filed TEXT, accn TEXT, frame TEXT)")
    add = lambda *r: con.execute("INSERT INTO xbrl_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", r)
    for y, v in ((2019, 100e6), (2020, 120e6), (2021, 150e6)):
        acc = f"jh{y}"
        add("Jack Henry", "us-gaap", "InterestExpense", "", "USD", v, f"{y - 1}-07-01", f"{y}-06-30", y, "FY", "10-K", "", acc, "")
        add("Jack Henry", "us-gaap", "InterestExpense", "", "USD", v * 0.9, f"{y - 2}-07-01", f"{y - 1}-06-30", y, "FY", "10-K", "", acc, "")
        # the cover's share count is dated after the year end; it must not decide the filing's year end
        add("Jack Henry", "dei", "EntityCommonStockSharesOutstanding", "", "shares", 7e7, None, f"{y}-08-15", y, "FY",
            "10-K", "", acc, "")
    # L3Harris: a 52/53-week year ending January 1, 2021 is fiscal 2020
    for acc, end, start, gw in (("l1", "2021-01-01", "2020-01-04", 20e9), ("l0", "2020-01-03", "2019-01-01", 19e9)):
        add("L3Harris", "us-gaap", "Goodwill", "", "USD", gw, None, end, 0, "FY", "10-K", "", acc, "")
        add("L3Harris", "us-gaap", "Revenues", "", "USD", 1e10, start, end, 0, "FY", "10-K", "", acc, "")
    return con


def test_own_filing_values_and_rule_year():
    v = N.sec_values(db())
    assert v[("Jack Henry", "InterestExpense")] == {2019: 100e6, 2020: 120e6, 2021: 150e6}   # not the comparatives
    assert v[("L3Harris", "Goodwill")] == {2020: 20e9, 2019: 19e9}


def test_make_two_concepts_at_most_and_neighbours():
    rows = N.make(db(), seed=1)
    jh = [r for r in rows if r["company"] == "Jack Henry"]
    assert len(jh) == 1 and jh[0]["question"].startswith("What was Jack Henry's interest expense in fiscal")
    assert jh[0]["sec_prev"] != "" or jh[0]["sec_next"] != ""


def row(v=6.355e6, prev=5e6, nxt="", unit="USD"):
    return {"sec_value": v, "sec_prev": prev, "sec_next": nxt, "unit": unit}


def test_classify():
    assert N.classify("Assets held for sale were $6.4 million (6,355 in thousands).", row()) == "correct"
    assert N.classify("They totaled $6,355 million.", row()) == "unit"
    assert N.classify("It was $5.0 million.", row()) == "year"
    assert N.classify("Not stated in the provided sources.", row()) == "missing"
    assert N.classify("About $9 million.", row()) == "wrong"
    assert N.classify("$1.55 per share", row(1.55, 2.64, unit="USD/shares")) == "correct"
    assert N.classify("$2.64 per share", row(1.55, 2.64, unit="USD/shares")) == "year"


def test_amounts_reads_units_and_skips_years():
    assert N.amounts("In fiscal 2021 it was $3.26 billion") == [3.26e9]
    assert 6.355e6 in N.amounts("6,355 (in thousands)")


def test_rounded_figures_count_as_correct():
    assert N.classify("ConocoPhillips spent $5.5 billion", row(5.463e9, 4e9)) == "correct"
    assert N.classify("about $0.2 billion", row(220e6, 100e6)) == "correct"
    assert N.classify("$5.7 billion", row(5.463e9, 4e9)) == "wrong"
