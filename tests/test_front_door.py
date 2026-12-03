"""Questions the filings cannot answer get a short plain reply, without retrieval or a model call."""
import pytest

import answer as A


class R:
    def _detect_companies(self, q):
        return {n for n in ("Apple", "Roper Technologies", "Netflix", "Amazon") if n.split()[0].lower() in q.lower()}


@pytest.mark.parametrize("q", [
    "hello", "Hi!", "assalam o alaikum", "Who built this system?", "tum kaun ho?", "How accurate are your answers?",
    "What is Amazon's market cap?", "What is Apple's current stock price?", "What is Netflix's P/E ratio in 2024?",
    "Which company is the best investment?", "What is the weather in London today?", "Write me a poem about Apple.",
    "What is 2+2?", "And what about its net income?", "Who won the cricket world cup?", "Sab se bari company kaunsi hai?",
    "Which company experienced the largest decline in revenue between two consecutive fiscal years?",
])
def test_front_door_answers_without_a_model(q):
    entry = A.front_door(R(), q)
    assert entry is not None and entry["model"] == "front door" and entry["error"] is None
    assert "Not stated" not in entry["answer"]


@pytest.mark.parametrize("q", [
    "What was Apple's revenue in 2023?",
    "Which companies did Roper leave out of its 2024 internal control audit, and why?",
    "How did Apple's revenue grow from 2016 to 2025?",
    "hello products acquisition by Colgate",
    "What is Apple's dividend policy?",
    "Compare Apple and Amazon revenue in 2024",
    "Who is the president of Apple's services business?",
    "What did Netflix say about film production costs in 2023?",
])
def test_ordinary_questions_pass_through(q):
    assert A.front_door(R(), q) is None


def test_years_outside_the_filings_are_explained_plainly():
    text = A.out_of_range_text("No data found for year(s) [2030]. Available years: {'Apple': [2016, 2017, 2025]}")
    assert "Fiscal 2030 is outside the filings" in text and "do not forecast" in text and "{" not in text
    text = A.out_of_range_text("No data found for year(s) [2010].")
    assert "Fiscal 2010" in text and "forecast" not in text


def test_do_you_have_data_for_a_company_is_a_coverage_question():
    assert A.COVER_ASK.search("Do you have data for Home Depot?")
    assert not A.COVER_ASK.search("Do you have Apple's revenue for 2023?")
