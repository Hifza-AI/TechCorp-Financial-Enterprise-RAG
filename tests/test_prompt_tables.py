"""What the model is given: year headings, year-end dates, the effort setting, and inventory from the SEC data."""
import answer as A
import financials_db as F
from test_table_repair import MCD, WMT


def src(comp, year, text, typ="table"):
    return {"tag": "S1", "company": comp, "company_key": comp, "year": year, "section": "Item 8", "pages": [41],
            "type": typ, "text": text}


def setup(monkeypatch, income=None):
    monkeypatch.setattr(A, "_FILING_UNITS", {})
    monkeypatch.setattr(A, "_NAMING", (set(), {("L3Harris", 2020): "2021-01-01"}))
    monkeypatch.setattr(A, "_NET_INCOME", income or {"McDonalds": {}})


def test_prompt_has_the_year_of_each_row(monkeypatch):
    setup(monkeypatch)
    s = src("McDonalds", 2022, MCD)
    p = A.build_prompt("What dividends did McDonald's pay in 2022?", [s])
    assert "=== YEAR ENDED December 31, 2022 (fiscal year 2022) ===\nNet income -- Retained earnings: 6,177.4" in p
    assert s["text"] == MCD                                             # the passage shown to the user is unchanged
    assert "17. In a table, a line such as" in A.SYSTEM_PROMPT


def test_undated_table_uses_the_company_net_income(monkeypatch):
    setup(monkeypatch, {"Walmart": {2017: 13643e6, 2018: 9862e6, 2019: 6670e6}})
    assert "=== FISCAL YEAR 2019 (found by its net income" in A.build_prompt("q", [src("Walmart", 2019, WMT)])


def test_source_line_gives_the_year_end(monkeypatch):
    setup(monkeypatch)
    p = A.build_prompt("q", [src("L3Harris", 2020, "Debt was 6,916.", "text")])
    assert "| fiscal year 2020 (year ended January 1, 2021) | text" in p


def test_effort_is_in_the_request_and_the_cache_key(monkeypatch):
    import json
    monkeypatch.delenv("ANSWER_EFFORT", raising=False)
    monkeypatch.delenv("OPENROUTER_PROVIDER", raising=False)
    usual = A.cache_tag()
    body = json.loads(A._groq_request("k", "openai/gpt-oss-120b", "p", "s", False, A.OPENROUTER_URL).data)
    assert body["reasoning"]["effort"] == "medium" and "provider" not in body and body["max_tokens"] == 6000
    body = json.loads(A._groq_request("k", "openai/gpt-oss-120b", "p", "s", False).data)     # Groq's free tier: low
    assert body["reasoning_effort"] == "low" and body["max_completion_tokens"] == 2048
    monkeypatch.setenv("ANSWER_EFFORT", "low")
    monkeypatch.setenv("OPENROUTER_PROVIDER", "groq")
    body = json.loads(A._groq_request("k", "openai/gpt-oss-120b", "p", "s", False, A.OPENROUTER_URL).data)
    assert body["reasoning"]["effort"] == "low" and body["max_tokens"] == 2048
    assert body["provider"] == {"order": ["groq"], "allow_fallbacks": True}
    assert A.cache_tag() != usual


def test_inventory_amounts_come_from_the_sec_data():
    assert F.detect_metrics("In the fiscal year that ended in early February 2018, whose merchandise inventory grew "
                            "more, Lowe's or Best Buy?") == ["inventory"]
    assert F.detect_metrics("What was Nike's inventory in fiscal 2022?") == ["inventory"]
    for q in ("How does Graco manage its inventory?", "What inventory method does Target use?",
              "What was Kimberly-Clark's inventory turnover in 2021?", "How much did inventory write-downs cost Target?"):
        assert "inventory" not in F.detect_metrics(q)
