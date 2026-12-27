"""Data ke baare mein sawal: jawab index ki list se, model se nahi; aam sawal is raste par na jayein."""
import pytest

import answer as A


class FakeRetriever:
    known_companies = ["3M", "Apple", "Dell"]
    _years_by_company = {"3M": list(range(2016, 2026)), "Apple": list(range(2016, 2026)),
                         "Dell": list(range(2017, 2027))}

    def _detect_companies(self, q):
        return {"Dell"} if "dell" in q.lower() else set()


@pytest.mark.parametrize("q", [
    "mughy ye batao k apke paas total kitni companies ki 10K reports hen jinki apko info hen 10 saal ki",
    "Which companies do you cover?",
    "what data do you have",
    "kon kon si companies hen tumhare paas",
    "Kitni companies hain?",
    "How many companies are there?",
    "kitne saal ka data hai",
])
def test_coverage_questions_are_answered_from_the_index(q):
    entry = A.about_data(FakeRetriever(), q)
    assert entry["model"] == "index catalog" and entry["error"] is None
    assert "30 annual reports" in entry["answer"] and "3 US companies" in entry["answer"]
    assert "3M, Apple, Dell" in entry["answer"] and "fiscal 2016-2026" in entry["answer"]


def test_coverage_for_a_named_company():
    entry = A.about_data(FakeRetriever(), "which years of Dell do you have data for?")
    assert "Dell: 10 annual reports (Form 10-K), fiscal 2017-2026" in entry["answer"]


@pytest.mark.parametrize("q", [
    "In how many markets is eBay available, per its 2022 report?",
    "Which companies did Roper leave out of its 2024 internal control audit, and why?",
    "How many employees did PayPal have at the end of 2022?",
    "how many segments does graco have 2016",
    "Who does Intel compete with in the data center market?",
    "How many companies did 3M acquire in 2020?",
    "kitni companies ko Apple ne khareeda",
])
def test_ordinary_questions_are_not_caught(q):
    assert A.about_data(FakeRetriever(), q) is None


def test_answer_one_uses_the_catalog_without_calling_a_model():
    class NoChain:
        models = ["groq:x"]

        def generate(self, *a, **k):
            raise AssertionError("model must not be called")
    entry = A.answer_one(FakeRetriever(), None, None, NoChain(), "Which companies do you cover?")
    assert entry["model"] == "index catalog"


def test_company_names_are_shown_cleanly():
    pytest.importorskip("retriever", exc_type=ImportError)

    class R(FakeRetriever):
        known_companies = ["KImberly_Clark", "CHEVRON", "Ebay"]
        _years_by_company = {n: [2016] for n in known_companies}
    entry = A.about_data(R(), "Which companies do you cover?")
    assert "Companies: Chevron, eBay, Kimberly-Clark." in entry["answer"]


def test_a_company_outside_the_index_is_named_plainly():
    text = A.not_covered("tesla")
    assert text.startswith(A.NOT_STATED) and "Tesla is not one of the 110 companies covered" in text
