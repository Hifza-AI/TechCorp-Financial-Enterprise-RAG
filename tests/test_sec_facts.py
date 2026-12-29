"""sec_facts: a figure outside the 19 served metrics comes from the SEC data, never from a table read by the model."""
import sqlite3

import pytest

import answer as A
import sec_facts as S
import xbrl_db

LABELS = {"CommonStockDividendsPerShareDeclared": ("Common Stock, Dividends, Per Share, Declared", "USD/shares"),
          "PaymentsOfDividendsCommonStock": ("Payments of Ordinary Dividends, Common Stock", "USD"),
          "PaymentsForRepurchaseOfCommonStock": ("Payments for Repurchase of Common Stock", "USD"),
          "ContractWithCustomerLiabilityCurrent": ("Contract with Customer, Liability, Current", "USD"),
          "Revenues": ("Revenues", "USD"), "IncomeTaxExpenseBenefit": ("Income Tax Expense (Benefit)", "USD"),
          "EffectiveIncomeTaxRateContinuingOperations": ("Effective Income Tax Rate Reconciliation, Percent", "pure"),
          "StockRepurchaseProgramAuthorizedAmount1": ("Stock Repurchase Program, Authorized Amount", "USD"),
          "Goodwill": ("Goodwill", "USD")}
FLOW = {"CommonStockDividendsPerShareDeclared", "PaymentsOfDividendsCommonStock", "PaymentsForRepurchaseOfCommonStock",
        "Revenues", "IncomeTaxExpenseBenefit", "EffectiveIncomeTaxRateContinuingOperations"}
VALUES = {2021: dict(zip(LABELS, (5.25, 3918.6e6, 845.5e6, 0.7e9, 23.2e9, 1.58e9, 0.173, 15e9, 2.78e9))),
          2022: dict(zip(LABELS, (5.66, 4168.2e6, 3896e6, 0.8e9, 23.2e9, 1.65e9, 0.211, 15e9, 2.9e9)))}


def add(con, accn, year, concept, value, end_year=None, fp="FY", quarter=False):
    label, unit = LABELS.get(concept, (concept, "USD"))
    y = end_year or year
    start = None if concept not in FLOW and concept in LABELS else (f"{y}-10-01" if quarter else f"{y}-01-01")
    con.execute("INSERT INTO xbrl_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("McDonalds", "us-gaap", concept, label, unit, value, start, f"{y}-12-31", year, fp, "10-K",
                 f"{year + 1}-02-20", accn, None))


@pytest.fixture
def con():
    con = sqlite3.connect(":memory:")
    con.executescript(xbrl_db.SCHEMA)
    for year, accn, fp in ((2021, "a21", "FY"), (2022, "a22", "Q4")):        # the SEC marks some 10-Ks "Q4"
        for concept, v in VALUES[year].items():
            add(con, accn, year, concept, v, fp=fp)
            if year == 2022:
                add(con, accn, year, concept, VALUES[2021][concept], end_year=2021, fp=fp)
        for k in range(25):
            add(con, accn, year, f"Filler{k}Thing", 1000.0 + k, fp=fp)
    add(con, "a22", 2022, "PaymentsOfDividendsCommonStock", 4.2e9)               # the same figure, rounded in a sentence
    add(con, "a22", 2022, "PaymentsForRepurchaseOfCommonStock", 1.0e9, quarter=True)
    add(con, "late", 2022, "Goodwill", 9e9)                                    # an amendment with one figure
    return con


def ask(con, q, years=(2022,), metrics=(), shown=()):
    return S.source(S.Figures(con), q, ["McDonalds"], set(years), ["mcdonald's"], metrics, shown)


def test_the_question_that_the_model_answered_with_the_2020_row(con):
    s = ask(con, "How much did McDonald's pay in common stock cash dividends in 2022, and what was the dividend per share?")
    assert s["tag"] == "D2" and s["type"] == "structured" and s["year"] == 2022
    assert "Common Stock, Dividends, Per Share, Declared: FY2022: $5.66 per share; FY2021: $5.25 per share; " \
           "change +$0.41 per share (+7.8%)" in s["text"]
    assert "Payments of Ordinary Dividends, Common Stock: FY2022: $4,168.2 million; FY2021: $3,918.6 million" in s["text"]


def test_own_filing_even_when_marked_q4_and_no_quarter_amounts(con):
    f = {x["concept"]: x["now"] for x in S.Figures(con).of("McDonalds", 2022)}
    assert f["PaymentsForRepurchaseOfCommonStock"] == 3896e6 and f["Goodwill"] == 2.9e9
    assert S.Figures(con).latest_year("McDonalds") == 2022 and S.Figures(con).of("McDonalds", 2015) == []


def test_one_figure_for_a_later_year_does_not_move_the_filing(con):
    """The 2021 report already gives the tax rate of 2022: it stays the report of 2021 (Boeing 2018, P&G 2020)."""
    add(con, "a21", 2021, "EffectiveIncomeTaxRateContinuingOperations", 0.21, end_year=2022)
    f = S.Figures(con)
    assert {x[0]: x[3].year for x in f.filings("McDonalds")} == {"a21": 2021, "a22": 2022}
    assert {x["concept"]: x["now"] for x in f.of("McDonalds", 2022)}["Goodwill"] == 2.9e9
    assert {x["concept"]: x["now"] for x in f.of("McDonalds", 2021)}["Goodwill"] == 2.78e9


@pytest.mark.parametrize("written, folder", [("PayPal", "Paypal"), ("eBay", "Ebay"), ("Kimberly-Clark", "KImberly_Clark"),
                                             ("Salesforce", "SalesForce")])
def test_a_company_name_is_never_part_of_the_question(written, folder):
    its = S.items(f"What was {written}'s goodwill on the balance sheet in fiscal 2019?", [folder])
    assert [set(ws) for ws, _, telling in its if telling] == [{"goodwill"}]


def test_not_shown_twice_but_shown_when_d1_misses_the_point(con):
    assert ask(con, "What was McDonald's revenue in 2022?", metrics=["revenue"]) is None
    assert "Contract with Customer" in ask(con, "How much deferred revenue did McDonald's have in 2022?",
                                           metrics=["revenue"])["text"]
    assert ask(con, "What was McDonald's goodwill in 2022?", shown={("McDonalds", 2022, 2.9e9)}) is None


@pytest.mark.parametrize("q", [
    "Why does McDonald's buy back its shares?", "What are McDonald's main risks in 2022?",
    "How much did McDonald's US segment revenue grow in 2022, and which program drove it?",
    "How much did McDonald's spend on buybacks in the first quarter of 2022?",
    "What does McDonald's say about climate change in 2022?"])
def test_quiet_for_other_questions(con, q):
    assert ask(con, q) is None


def test_everyday_words(con):
    for q, name in (("How much of its own stock did McDonald's buy back in 2022?", "Payments for Repurchase"),
                    ("McDonald's ne 2022 mein buybacks pe kitna kharch kiya?", "Payments for Repurchase"),
                    ("What was McDonald's effective tax rate in 2022?", "Percent: FY2022: 21.1%; FY2021: 17.3%"),
                    ("What was McDonald's provision for income taxes in 2022?", "Income Tax Expense (Benefit)")):
        assert name in ask(con, q)["text"], q


def test_every_part_of_the_question_gets_its_figure(con):
    s = ask(con, "What was McDonald's effective tax rate in 2022, and how much did it spend on buybacks?")["text"]
    assert "Percent: FY2022: 21.1%" in s and "Payments for Repurchase of Common Stock: FY2022: $3,896 million" in s


def test_two_companies_get_their_difference(con):
    con.execute("INSERT INTO xbrl_facts SELECT 'Wendys', taxonomy, concept, label, unit, value / 2, start, end, fy, fp, "
                "form, filed, accn || 'w', frame FROM xbrl_facts WHERE company = 'McDonalds'")
    q = "Compare the dividends per share of McDonald's and Wendy's in 2022"
    s = S.source(S.Figures(con), q, ["McDonalds", "Wendys"], {2022}, ["mcdonald's", "wendy's"])["text"]
    assert "Difference FY2022 Common Stock, Dividends, Per Share, Declared: McDonalds is higher than Wendys by " \
           "$2.83 per share (+100.0%)" in s


def test_values_as_printed():
    assert [S.show_value(v, "USD") for v in (4168.2e6, 6.355e6, 625400, -188e6)] == \
        ["$4,168.2 million", "$6.355 million", "$625,400", "-$188 million"]
    assert [S.show_value(v, "USD/shares") for v in (5.66, 0.795, 2)] == ["$5.66 per share", "$0.795 per share", "$2.00 per share"]
    assert S.show_value(0.21, "pure") == "21.0%" and S.show_value(1660.6e6, "shares") == "1,660.6 million shares"


def test_sources_order_and_a_database_without_sec_facts(con, monkeypatch):
    class R:
        import re
        YEAR_PATTERN, aliases = re.compile(r"\b(?:19|20)\d\d\b"), {"mcdonald's": {"McDonalds"}}

        def _detect_companies(self, q):
            return {"McDonalds"}

        def search(self, q, top_k):
            return {"matched": True, "results": []}

    class Fin:
        def __init__(self, con):
            self.con = con

        def company(self, x):
            return x

        def source(self, *a):
            return {"tag": "D1", "type": "structured", "text": "x", "company": "McDonalds", "section": "", "rows": []}

    class NoCache:
        def get(self, k):
            return None
    q = "How much did McDonald's spend on buybacks in 2022?"
    monkeypatch.setattr(A, "is_comparison", lambda r, x: False)
    monkeypatch.setattr(A, "financial_data", lambda: Fin(con))
    monkeypatch.setattr(A, "_SEC", None)
    prep = A.prepare(R(), NoCache(), q)
    assert [s["tag"] for s in prep["entry"]["sources"]] == ["D1", "D2"] and "$3,896 million" in prep["prompt"]
    monkeypatch.setattr(A, "_SEC", None)
    monkeypatch.setattr(A, "financial_data", lambda: Fin(sqlite3.connect(":memory:")))
    assert A.sec_source(R(), q) is None
