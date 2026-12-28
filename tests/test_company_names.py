"""Every company is recognised however a user writes its name (check_company_names.py), and unknown companies
are still refused. Found by the hand-written test: "Wendy's", "McDonald's", "Lowe's" were refused as unknown."""
import pytest

pytest.importorskip("faiss", exc_type=ImportError)
import check_company_names as CC          # noqa: E402
import company_names as CN                # noqa: E402
import query_understanding as QU          # noqa: E402

R = CC.fake_retriever([c for c, _ in CC.companies()])
ALIASES = QU.company_aliases()


def who(q):
    found, unknown, plan = CC.check(R, ALIASES, None, q)
    return found, unknown, plan


@pytest.mark.parametrize("q, company", [
    ("Which of Wendy's revenue lines declined in 2025?", "Wendys"),
    ("How much did McDonald's pay in dividends in 2022?", "McDonalds"),
    ("Lowe's inventory in 2018", "Lowes"),
    ("Domino's Pizza revenue 2023", "Dominos Pizza"),
    ("Papa John's net income 2021", "Papa Johns"),
    ("ExxonMobil capex 2019", "Exxon Mobil"),
    ("P&G revenue 2020", "Procter & Gamble"),
    ("Raytheon Technologies backlog 2021", "RTX"),
    ("Estée Lauder revenue 2022", "Estee Lauder"),
    ("J.B. Hunt revenue 2022", "JB Hunt"),
    ("Take-Two revenue 2023", "Take-Two Interactive"),
    ("NYT subscribers 2020", "New York Times"),
    ("Who audited UPS in 2018?", "United Parcel Service"),
    ("Nike's revenue in 2022", "Nike"),
    ("What was McDonald's's goodwill in fiscal 2017?", "McDonalds"),
])
def test_everyday_names_are_found_by_both(q, company):
    found, unknown, plan = who(q)
    assert found == {company} and not unknown
    assert plan == [company]


@pytest.mark.parametrize("q", ["What risks does Samsung face?", "Tesla revenue 2022", "What was Toyota's net income?"])
def test_unknown_companies_still_refused(q):
    found, unknown, _ = who(q)
    assert not found and unknown


@pytest.mark.parametrize("q", ["ups and downs of revenue in 2022", "low cost carriers", "what is fair value?"])
def test_ordinary_words_are_not_companies(q):
    found, _, plan = who(q)
    assert not found and plan == []


def test_normalize_keeps_both_forms():
    assert CN.normalize("Wendy's 2022") == ("wendys 2022", "wendy 2022")
    assert CN.normalize("Estée Lauder") == ("estee lauder", "estee lauder")


def test_plan_reads_tickers_in_capitals_only():
    assert QU.find_companies("LOW revenue 2022", ALIASES) == ["Lowes"]
    assert QU.find_companies("low revenue 2022", ALIASES) == []


def test_all_110_companies_pass():
    assert CC.run(show=0) == 0
