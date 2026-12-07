"""Coverage questions get the catalogue; long analyst questions that mention "you" and "year" do not (FinanceBench)."""
import pytest

pytest.importorskip("numpy", exc_type=ImportError)
import answer as A


class FakeRetriever:
    _years_by_company = {"3M": list(range(2016, 2026)), "Netflix": list(range(2016, 2026)),
                         "Dell": list(range(2017, 2027)), "Home_Depot": list(range(2016, 2026))}
    known_companies = list(_years_by_company)

    def _detect_companies(self, q):
        return {n for n in self.known_companies if n.split("_")[0].lower() in q.lower()}


@pytest.mark.parametrize("q", [
    "Which companies and years do you cover?",
    "Kitni companies hain?",
    "Do you have data for Home Depot?",
    "What is the latest year you have for Dell?",
])
def test_coverage_questions_get_the_catalogue(q):
    assert A.about_data(FakeRetriever(), q)


@pytest.mark.parametrize("q", [
    "Assume that you are a public equities analyst. Answer the following question by primarily using information "
    "that is shown in the balance sheet: what is the year end FY2018 net PPNE for 3M? Answer in USD billions.",
    "What is Netflix's year end FY2017 total current liabilities (in USD millions)? Base your judgments on the "
    "information provided primarily in the balance sheet.",
])
def test_analyst_questions_are_not_coverage_questions(q):
    assert A.about_data(FakeRetriever(), q) is None
