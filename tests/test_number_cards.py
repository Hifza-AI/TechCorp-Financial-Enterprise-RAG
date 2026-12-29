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


def test_make_leaves_out_pairs_asked_before():
    rows = N.make(db(), seed=1, exclude={("Jack Henry", "InterestExpense")})
    assert not [r for r in rows if r["company"] == "Jack Henry"]
    assert [r for r in rows if r["company"] == "L3Harris"]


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


def test_found_in_sources():
    row = {"sec_value": "16233000000.0", "unit": "USD"}
    assert N.found_in("Selling, general and administrative expenses -- 2019: 16,233, 2018: 15,723", row)
    assert not N.found_in("Selling, general and administrative expenses -- 2018: 15,723", row)
    assert N.found_in("repurchases of $16.2 billion", {"sec_value": "16233000000.0", "unit": "USD"})
    # a two-digit number must be exact: "72" for $72 million, not "73"
    assert N.found_in("Interest expense 72 80", {"sec_value": "72000000.0", "unit": "USD"})
    assert not N.found_in("Interest expense 73 80", {"sec_value": "72000000.0", "unit": "USD"})
    assert not N.found_in("in fiscal 2019 and 2018", {"sec_value": "2019000.0", "unit": "USD"})
    assert N.found_in("Dividends declared per share $ 2.54", {"sec_value": "2.54", "unit": "USD/shares"})
    assert not N.found_in("Dividends declared per share 2 54", {"sec_value": "2.54", "unit": "USD/shares"})


def test_new_statement_triggers():
    import retriever as R
    assert R.line_item_types("What was Dollar General's stock-based compensation expense in fiscal 2019?") == {3}
    assert R.line_item_types("What was Home Depot's cash spent on repurchases of common stock in fiscal 2022?") == {3}
    assert R.line_item_types("What was Walmart's income before income taxes in fiscal 2023?") == {2}
    assert R.line_item_types("How does Apple recognize stock-based compensation?") == set()


def test_retrieval_check_and_compare(tmp_path, monkeypatch, capsys):
    import csv
    import answer as A
    import retriever as R
    cards = tmp_path / "cards.csv"
    with cards.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, ["id", "company", "year", "concept", "question", "sec_value", "unit"])
        w.writeheader()
        w.writerow({"id": "C001", "company": "Target", "year": "2020", "concept": "SG&A", "question": "q1",
                    "sec_value": "16233000000.0", "unit": "USD"})
        w.writerow({"id": "C002", "company": "Home Depot", "year": "2022", "concept": "Buybacks", "question": "q2",
                    "sec_value": "14809000000.0", "unit": "USD"})
    texts = {"q1": "SG&A -- 2019: 16,233", "q2": "11,601,545 shares at $388.17"}
    monkeypatch.setattr(R, "Retriever", lambda store: object())
    monkeypatch.setattr(A, "Cache", lambda path: None)
    monkeypatch.setattr(A, "prepare", lambda retr, cache, q: {"entry": {"sources": [
        {"tag": "S1", "pages": [37], "text": texts[q]}]}})
    before = tmp_path / "before.csv"
    res = N.retrieval(cards, before)
    assert [x["found"] for x in res] == [1, 0] and res[0]["where"] == "S1 p37"
    texts["q1"] = "nothing"
    texts["q2"] = "Repurchases of common stock -- 2021: (14,809)"
    N.retrieval(cards, tmp_path / "after.csv", before=before)
    out = capsys.readouterr().out
    assert "gained (1): C002" in out and "lost   (1): C001" in out
