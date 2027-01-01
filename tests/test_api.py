"""HTTP service: nakli backend ke saath (koi model, retriever ya API key nahi)."""
import json
import re

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

import answer as A  # noqa: E402
import api  # noqa: E402


class FakeRetriever:
    YEAR_PATTERN = A.re.compile(r"(?:19|20)\d{2}")

    def __init__(self, matched=True):
        self.matched = matched

    def search(self, question, top_k=5):
        if not self.matched:
            return {"matched": False, "reason": "company not found", "results": []}
        return {"matched": True, "results": [{
            "company_display": "Apple", "company": "Apple", "year": 2021, "section_path": "Item 7 > Revenue",
            "page_numbers": [21, 22], "chunk_type": "table", "text": "Total net sales 365,817"}]}

    def _detect_companies(self, question):
        return {"Apple"}


class FakeChain:
    def __init__(self, outcome):
        self.models = ["groq:fake"]
        self.outcome = outcome
        self.calls = 0

    def generate(self, client, prompt, log=print, **kw):
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return "groq:fake", self.outcome


@pytest.fixture()
def make_client(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "financial_data", lambda: None)       # no facts.db in tests

    def make(outcome="Apple's total net sales were $365,817 million [S1].", matched=True):
        backend = api.Backend(FakeRetriever(matched), None, FakeChain(outcome), A.Cache(tmp_path / "cache.json"),
                              request_log=tmp_path / "requests.jsonl")
        api.app.state.backend = backend
        return TestClient(api.app), backend, tmp_path / "requests.jsonl"
    yield make
    api.app.state.backend = None


def test_health_reports_models(make_client):
    client, _, _ = make_client()
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok" and r.json()["models"] == ["groq:fake"]


def test_ask_returns_answer_with_cited_sources(make_client):
    client, _, _ = make_client()
    r = client.post("/ask", json={"question": "What was Apple's total revenue in fiscal 2021?"})
    assert r.status_code == 200
    body = r.json()
    assert "[S1]" in body["answer"] and body["model"] == "groq:fake"
    src = body["sources"][0]
    assert src["company"] == "Apple" and src["fiscal_year"] == 2021 and src["pages"] == [21, 22] and src["cited"]


def test_second_identical_question_is_served_from_cache(make_client):
    client, backend, _ = make_client()
    q = {"question": "What was Apple's total revenue in fiscal 2021?"}
    client.post("/ask", json=q)
    r = client.post("/ask", json=q)
    assert r.json()["cached"] is True
    assert backend.chain.calls == 1


def test_unknown_company_is_not_stated_without_calling_a_model(make_client):
    client, backend, _ = make_client(matched=False)
    r = client.post("/ask", json={"question": "What was Foo Corp's revenue in 2021?"})
    assert r.status_code == 200 and r.json()["not_stated"] is True
    assert backend.chain.calls == 0


@pytest.mark.parametrize("exc, code", [(A.DailyQuota("all"), "no_model"), (A.TooLarge("m"), "too_large"),
                                       (A.NetworkDown("x"), "network")])
def test_model_problems_return_503_with_a_reason(make_client, exc, code):
    client, _, _ = make_client(outcome=exc)
    r = client.post("/ask", json={"question": "What was Apple's total revenue in fiscal 2021?"})
    assert r.status_code == 503 and r.json()["error"] == code
    assert r.headers["Retry-After"] == "60"


@pytest.mark.parametrize("payload", [{"question": ""}, {"question": "x" * 501}, {"question": "ok?", "k": 50}, {}])
def test_bad_requests_are_rejected(make_client, payload):
    client, backend, _ = make_client()
    assert client.post("/ask", json=payload).status_code == 422
    assert backend.chain.calls == 0


def test_each_question_is_logged(make_client):
    client, _, log = make_client()
    client.post("/ask", json={"question": "What was Apple's total revenue in fiscal 2021?"})
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert rec["model"] == "groq:fake" and rec["cached"] is False and rec["sources"] == 1
    assert len(rec["question_id"]) == 12 and rec["seconds"] is not None


def test_default_chain_puts_the_evaluated_model_first(monkeypatch, tmp_path):
    import sys
    import types
    monkeypatch.delenv("LLM_MODELS", raising=False)
    monkeypatch.setenv("ANSWER_CACHE", str(tmp_path / "c.json"))
    monkeypatch.setenv("REQUEST_LOG", str(tmp_path / "r.jsonl"))
    monkeypatch.setattr(A, "load_env", lambda: None)
    monkeypatch.setattr(A, "make_client", lambda: None)
    monkeypatch.setattr(A, "build_chain", lambda c, **k: A.ModelChain(["gemini-2.5-flash", api.EVALUATED_MODEL, "groq:x"]))
    monkeypatch.setitem(sys.modules, "retriever", types.SimpleNamespace(Retriever=lambda path: "R"))
    b = api.Backend.from_env()
    assert b.chain.models == [api.EVALUATED_MODEL, "gemini-2.5-flash", "groq:x"]


def test_home_page_and_static_files_are_served(make_client):
    client, _, _ = make_client()
    r = client.get("/")
    assert r.status_code == 200 and "Ask 500 annual reports" in r.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/style.css").status_code == 200


def test_new_web_files_are_never_hidden_by_the_browser_cache(make_client):
    client, _, _ = make_client()
    r = client.get("/")
    assert r.headers["cache-control"] == "no-cache"
    assert re.search(r'/static/app\.js\?v=[0-9a-f]+"', r.text) and re.search(r'/static/style\.css\?v=[0-9a-f]+"', r.text)
    assert client.get("/static/app.js").headers["cache-control"] == "no-cache"
    assert re.search(r'window.RENDER_V="[0-9a-f]+"', r.text)                 # page images change when pages.py does


def test_figure_rows_get_labels_values_and_an_sec_link(monkeypatch):
    def offline(url):
        raise OSError("no network")
    monkeypatch.setattr(api, "sec_text", offline)
    row = api.figure_row({"company": "Costco", "fiscal_year": 2025, "metric": "net_income", "value": 8_099e6,
                          "status": "sec_verified", "page": "38",
                          "sec_url": "https://www.sec.gov/Archives/edgar/data/909832/000090983225000101/"})
    assert row["label"] == "Net income" and row["display"] == "$8.10 billion" and row["pdf_page"] == "38"
    assert row["sec_link"].startswith("https://www.sec.gov/cgi-bin/viewer?") and "0000909832-25-000101" in row["sec_link"]


def test_coverage_lists_companies_with_clean_names_and_years(make_client):
    client, backend, _ = make_client()
    backend.retriever.known_companies = ["KImberly_Clark", "Apple"]
    backend.retriever._years_by_company = {"KImberly_Clark": list(range(2016, 2026)), "Apple": list(range(2016, 2026))}
    body = client.get("/coverage").json()
    names = [c["name"] for c in body["companies"]]
    assert names[0] == "Apple" and body["filings"] == 20
    assert body["companies"][0]["first_year"] == 2016 and body["companies"][0]["last_year"] == 2025


def test_limiter_counts_per_visitor_and_frees_up():
    lim = api.RateLimiter(per_minute=2, per_day=3)
    lim.record("a", now=1000)
    lim.record("a", now=1001)
    assert lim.retry_after("a", now=1002) > 0                  # two in the last minute
    assert lim.retry_after("b", now=1002) == 0                 # another visitor is not affected
    assert lim.retry_after("a", now=1070) == 0                 # a minute later
    lim.record("a", now=1070)
    assert lim.retry_after("a", now=2000) > 3600               # three today
    assert lim.retry_after("a", now=1000 + 86401) == 0         # next day


def test_over_the_limit_new_questions_get_429_but_saved_answers_still_come(make_client):
    client, backend, _ = make_client()
    api.app.state.limiter = api.RateLimiter(per_minute=1, per_day=0)
    try:
        q = {"question": "What was Apple's total revenue in fiscal 2021?"}
        assert client.post("/ask", json=q).status_code == 200             # uses the model, counted
        r = client.post("/ask", json={"question": "What was Apple's net income in fiscal 2021?"})
        assert r.status_code == 429 and r.json()["error"] == "rate_limited" and int(r.headers["Retry-After"]) > 0
        again = client.post("/ask", json=q)                               # cached: free even over the limit
        assert again.status_code == 200 and again.json()["cached"] is True
        assert client.post("/ask", json={"question": "hello"}).status_code == 200     # front door: free
        assert backend.chain.calls == 1
    finally:
        api.app.state.limiter = None


def test_visitor_behind_a_proxy_is_the_first_forwarded_address():
    class Req:
        headers = {"x-forwarded-for": "203.0.113.7, 10.0.0.1"}
        client = None
    assert api.visitor(Req()) == "203.0.113.7"


class FakeAgent:
    """Ranks Apple and Microsoft for a comparison; everything else goes to the ordinary pipeline."""
    db = "x"

    def run(self, question, plan=None, llm=None):
        import agent as AG
        if "Compare" not in question:
            return plan, AG.ToolResult("rag")
        return plan, AG.ToolResult(
            "compare", title="Apple vs Microsoft: last 5 years", lines=["Apple ...", "Microsoft ..."],
            table=[{"company": "Apple", "fiscal_year": 2021, "score_in_pair": 40.0, "signal": "steady"},
                   {"company": "Microsoft", "fiscal_year": 2021, "score_in_pair": 90.0,
                    "signal": "strong: among the best in its group"}],
            companies=["Apple", "Microsoft"])

    def years(self, plan):
        return 5


def test_analysis_question_returns_the_analyst_answer(make_client, monkeypatch):
    monkeypatch.setattr(api.AY, "enrich", lambda agent, res, years: (
        {"Apple": ("Hold", "steady"), "Microsoft": ("Buy", "strong")}, [], [{"company": "Apple", "fiscal_year": 2021}], {}))
    monkeypatch.setattr(A, "_NAMING", (set(), {}))
    client, backend, _ = make_client(outcome="## Verdict\nMicrosoft is stronger [F].\n## Recommendation\n"
                                             "**Buy** Microsoft [F]. **Hold** Apple [S1].")
    backend.agent = FakeAgent()
    body = client.post("/ask", json={"question": "Compare Apple and Microsoft"}).json()
    assert body["analysis"]["tool"] == "compare"
    assert body["analysis"]["stances"] == {"Apple": "Hold", "Microsoft": "Buy"}
    assert [s["tag"] for s in body["sources"]][:2] == ["F", "S1"] and body["sources"][0]["cited"]
    # an ordinary question still takes the ordinary path, with no analysis block
    plain = client.post("/ask", json={"question": "What was Apple's total revenue in fiscal 2021?"}).json()
    assert plain["analysis"] is None and "[S1]" in plain["answer"]


def test_sec_figures_are_shown_without_the_notes_to_the_model():
    src = {"tag": "D2", "company": "McDonalds", "year": 2022, "type": "structured", "section": "SEC", "pages": [], "rows": [],
           "text": "Notes for the model\nMcDonalds, fiscal year 2022:\n  Goodwill: ...", "shown": "McDonalds, fiscal year 2022:\n  Goodwill: ..."}
    r = api.to_response({"question": "q", "answer": "x [D2]", "sources": [src], "citations": [{"tag": "D2"}]})
    assert r.sources[0].cited and r.sources[0].text.startswith("McDonalds, fiscal year 2022:")
