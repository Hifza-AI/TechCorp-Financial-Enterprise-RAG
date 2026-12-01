"""Streamlit app: nakli backend ke saath (koi model, index ya API key nahi)."""
import pytest

pytest.importorskip("streamlit", exc_type=ImportError)
from streamlit.testing.v1 import AppTest  # noqa: E402

import api  # noqa: E402

APP = str(__import__("pathlib").Path(__file__).resolve().parent.parent / "STAGE_1" / "app.py")

D1 = {"tag": "D1", "company": "Apple", "year": 2021, "type": "structured", "section": "Financial data",
      "pages": [], "text": "...", "rows": [{"company": "Apple", "fiscal_year": 2021, "metric": "revenue",
      "value": 365_817_000_000, "status": "sec_verified", "page": "21",
      "sec_url": "https://www.sec.gov/Archives/edgar/data/320193/000032019321000105/"}]}
S1 = {"tag": "S1", "company": "Apple", "year": 2021, "type": "table", "section": "Item 7 > Net sales",
      "pages": [21], "text": "Total net sales 365,817"}


class FakeBackend:
    def __init__(self, entry):
        self.entry, self.calls = entry, []

    def ask(self, q, k=5):
        self.calls.append(q)
        return dict(self.entry, question=q)


def run(monkeypatch, entry, question="What was Apple's total revenue in fiscal 2021?"):
    import streamlit as st
    st.cache_resource.clear()                    # har test ka apna nakli backend
    fake = FakeBackend(entry)
    monkeypatch.setattr(api.Backend, "from_env", classmethod(lambda cls: fake))
    import sec_links
    monkeypatch.setattr(sec_links, "statement_url", lambda *a: None)   # no SEC calls in tests: viewer fallback
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    if question:
        at.chat_input[0].set_value(question).run()
    return at, fake


def test_answer_shows_with_dollar_signs_escaped_and_sources(monkeypatch):
    at, fake = run(monkeypatch, {"answer": "Revenue was $365.82 billion [D1][S1].", "model": "groq:fake",
                                 "citations": [{"tag": "D1"}, {"tag": "S1"}], "sources": [D1, S1],
                                 "seconds": 1.2})
    assert fake.calls == ["What was Apple's total revenue in fiscal 2021?"]
    text = " ".join(m.value for m in at.markdown)
    assert "\\$365.82 billion" in text and "**[D1]**" in text
    labels = [e.label for e in at.expander]
    assert any(lab.startswith("[D1] Apple") and "cited" in lab for lab in labels)
    assert any("PDF page 21" in lab for lab in labels)
    table = at.dataframe[0].value
    assert table["Value"][0] == "$365.82 billion" and table["Item"][0] == "Revenue"
    assert table["SEC filing"][0] == ("https://www.sec.gov/cgi-bin/viewer?action=view&cik=320193"
                                      "&accession_number=0000320193-21-000105&xbrl_type=v")
    assert not at.exception


def test_rate_limit_shows_a_friendly_warning(monkeypatch):
    at, _ = run(monkeypatch, {"error": "no_model", "answer": ""})
    assert "rate limit" in at.warning[0].value
    assert not at.exception


def test_example_button_asks_the_question(monkeypatch):
    at, fake = run(monkeypatch, {"answer": "ok", "sources": []}, question=None)
    at.sidebar.button[1].click().run()
    assert fake.calls == ["What was Apple's total revenue in fiscal 2021?"]
    assert not at.exception


def test_empty_page_shows_help_and_no_call(monkeypatch):
    at, fake = run(monkeypatch, {"answer": "ok"}, question=None)
    assert fake.calls == [] and at.info
    assert not at.exception
