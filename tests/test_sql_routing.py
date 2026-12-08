"""Sawal -> metric aur saal. Dev aur test sets mein pakri gayi ghaltiyan yahan pakki ho jati hain."""
import re

import pytest

from financials_db import DESCRIPTIVE, detect_metrics, fmt, question_years


@pytest.mark.parametrize("question, metric", [
    ("What was Apple's total revenue in 2021?", "revenue"),
    ("walmart net sales 2020", "revenue"),
    ("How much profit did Southwest make in 2018?", "net_income"),
    ("Intel total assets 2019", "total_assets"),
    ("how much were Boeing's assets in 2018", "total_assets"),
    ("Microsoft liabilities 2022", "total_liabilities"),
    ("Nike cash from operations 2017", "operating_cash_flow"),
    ("Chevron capital spending 2016", "capex"),
    ("Apple diluted EPS 2021", "eps_diluted"),
    ("How much cash did Adobe have in 2017?", "cash"),
    ("Intel R&D 2018", "rnd"),
    ("intuit ma kis yera ma profir sabse zyada hua", "net_income"),
    ("kis saal ma income sabse zyada tha", "net_income"),
    ("Intuit ko kis saal loss hua", "net_income"),
    ("Nike ka munafa 2020", "net_income"),
    ("Google ko kitna proft hua recent year", "net_income"),
])
def test_detects_metric(question, metric):
    assert metric in detect_metrics(question)


@pytest.mark.parametrize("question, not_metric", [
    ("Apple gross profit 2021", "net_income"),
    ("Apple operating profit 2021", "net_income"),
    ("Intel current assets 2019", "total_assets"),
    ("Microsoft lease liabilities 2022", "total_liabilities"),
    ("Nike free cash flow 2017", "cash"),
    ("PayPal cash dividends 2022", "cash"),
    ("Apple operating income 2021", "net_income"),
    ("Apple income tax expense 2021", "net_income"),
    ("Apple income before taxes 2021", "net_income"),
    ("Intel interest income 2019", "net_income"),
])
def test_does_not_confuse_related_metrics(question, not_metric):
    assert not_metric not in detect_metrics(question)


def test_non_number_question_has_no_metric():
    assert detect_metrics("Who is the CEO of Meta in 2024?") == []


def test_descriptive_questions_are_excluded():
    assert DESCRIPTIVE.search("What risks did Chevron describe in 2016?")
    assert DESCRIPTIVE.search("Explain Apple's revenue recognition policy")
    assert not DESCRIPTIVE.search("What was Apple's revenue in 2021?")


def test_range_expands_to_every_year():
    assert question_years("Intel revenue 2019-2022", {2019, 2022}) == {2019, 2020, 2021, 2022}
    assert question_years("cash from 2018 through 2021", set()) == {2018, 2019, 2020, 2021}


def test_span_keeps_only_the_ends_unless_each_year_is_asked():
    assert question_years("change in revenue from 2019 to 2022", {2019, 2022}) == {2019, 2022}
    assert question_years("revenue each year from 2019 to 2022", {2019, 2022}) == {2019, 2020, 2021, 2022}


def test_backwards_or_very_long_range_is_ignored():
    assert question_years("2022-2019", set()) == set()
    assert question_years("1990-2020", set()) == set()


@pytest.mark.parametrize("value, metric, text", [
    (394_328_000_000, "revenue", "$394.33 billion"),
    (812_400_000, "revenue", "$812.40 million"),
    (-1_200_000, "net_income", "-$1.20 million"),
    (6.11, "eps_diluted", "$6.11 per share"),
    (-0.5, "eps_diluted", "-$0.50 per share"),
    (None, "revenue", "n/a"),
])
def test_money_formatting(value, metric, text):
    assert fmt(value, metric) == text


def test_retriever_year_pattern_handles_commas():
    # R23: "2019," pehle ignore ho jata tha; "12,020" ya "$2,019" saal nahi
    retriever = pytest.importorskip("retriever", exc_type=ImportError)
    yp = retriever.Retriever.YEAR_PATTERN
    assert {int(y) for y in yp.findall("Apple revenue in 2019, and 2020")} == {2019, 2020}
    assert yp.findall("it had 12,020 employees") == []
    assert yp.findall("costs of $2,019 million") == []
    assert not re.search(yp, "20190")


@pytest.mark.parametrize("question", [
    "intuit ma kis saal profit sabse zyada hua",
    "Which year had Intel's highest revenue?",
    "Intuit ka 10 saal ka comparison karo",
])
def test_which_year_questions_ask_for_every_year(question):
    from financials_db import TREND
    assert TREND.search(question)


@pytest.mark.parametrize("question, metric", [
    ("Which was more profitable in 2023: Home Depot or Walmart?", "net_income"),
    ("Did Boeing make a loss in any year between 2019 and 2023?", "net_income"),
    ("microsft revnue 2023", "revenue"),
    ("Apple FY2024 top line", "revenue"),
])
def test_real_user_wording_finds_the_metric(question, metric):
    assert metric in detect_metrics(question)


def test_any_year_between_two_years_means_every_year():
    assert question_years("Did Boeing make a loss in any year between 2019 and 2023?", {2019, 2023}) == set(range(2019, 2024))


def test_last_n_years():
    from financials_db import LAST_N
    assert LAST_N.search("Show Microsoft's revenue for the last five fiscal years").group(1) == "five"


@pytest.mark.parametrize("question, metrics", [
    ("What was Apple's net profit margin in 2023?", ["net_income", "revenue"]),
    ("What is Intel's debt to equity ratio in 2024?", ["total_liabilities", "equity"]),
    ("Microsoft operating margin 2022", ["operating_income", "revenue"]),
    ("Apple revenue 2023", []),
])
def test_ratio_questions_ask_for_both_inputs(question, metrics):
    from financials_db import ratio_metrics
    assert ratio_metrics(question) == metrics


@pytest.mark.parametrize("question, premise", [
    ("Why did Costco report a net loss in 2024?", True),
    ("Nvidia ka 2025 mein kitna nuqsan hua?", True),
    ("Why did Intel's revenue fall in 2024?", False),
    ("What are Boeing's main risks?", False),
])
def test_loss_claims_keep_the_figure(question, premise):
    from financials_db import PREMISE
    assert bool(PREMISE.search(question)) == premise


def test_gross_margin_is_a_dollar_amount_unless_a_percentage_is_asked():
    from financials_db import ratio_metrics
    assert ratio_metrics("Microsoft gross margin 2024") == []
    assert ratio_metrics("Microsoft gross margin percentage 2024") == ["gross_profit", "revenue", "cost_of_revenue"]
    assert ratio_metrics("What was Intel's gross margin % in 2022?") == ["gross_profit", "revenue", "cost_of_revenue"]
