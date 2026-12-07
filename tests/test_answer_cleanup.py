"""Answer clean-up and the retry with fewer passages when a prompt is over the model's limit."""
import pytest

import answer as A


def test_spaced_tags_and_bracketed_not_stated_are_cleaned():
    text = A.clean_answer("Apple FY2024 [ D1 ] and [S2 ]; CEO 【Not stated in the provided filings】.")
    assert "[D1]" in text and "[S2]" in text and "【" not in text
    assert "(Not stated in the provided filings)" in text


def test_too_large_prompt_is_retried_with_fewer_passages(monkeypatch):
    seen = []

    def fake_prepare(retriever, cache, question, k=5, only_model=None, max_k=None):
        seen.append(max_k)
        return {"prompt": f"prompt-{max_k}", "cached_text": None, "entry": None}

    def fake_finish(prep, cache, text, model, cached, error=None):
        return {"prompt": prep["prompt"], "answer": text, "error": error}

    class Chain:
        models = ["groq:openai/gpt-oss-120b"]

        def generate(self, client, prompt, log=None):
            if prompt == "prompt-None":
                raise A.TooLarge("groq:openai/gpt-oss-120b")
            return self.models[0], "ok [D1]"

    class R:
        def _detect_companies(self, q):
            return {"PayPal", "Block"}

    monkeypatch.setattr(A, "prepare", fake_prepare)
    monkeypatch.setattr(A, "finish", fake_finish)
    monkeypatch.setattr(A, "about_data", lambda r, q: None)
    out = A.answer_one(R(), None, None, Chain(), "Compare PayPal and Block total assets in 2022.")
    assert seen == [None, 5] and out["answer"] == "ok [D1]" and out["error"] is None


def d1(*values):
    return [{"tag": "D1", "rows": [{"metric": "revenue", "value": v} for v in values]}]


@pytest.mark.parametrize("text, values, expected", [
    # B34: table in thousands restated as millions; D1 confirms the first figure
    ("net income of $1.23 billion ( $1,228,737 million) for 2023 [D1]", [1_228_737_000],
     "net income of $1.23 billion for 2023 [D1]"),
    # T60 (v3 run): the wrong figure comes first; D1 confirms the bracketed one, so that one is kept
    ("revenue was $45,183,036 million (≈ $45.18 billion) for fiscal 2025[S4][D1]", [45_183_036_000],
     "revenue was $45.18 billion for fiscal 2025[S4][D1]"),
    # T60 (v5 run): no bracket, 1000 times the D1 value
    ("revenue was $45,183,036 million for fiscal 2025[S4][D1]", [45_183_036_000],
     "revenue was $45.18 billion for fiscal 2025[S4][D1]"),
    # restatements that match stay
    ("revenue was $9.87 billion (approximately $9,871.6 million)[D1]", [9_871_600_000],
     "revenue was $9.87 billion (approximately $9,871.6 million)[D1]"),
    ("net income $72.88 billion (= 72,880,000,000 USD)[D1]", [72_880_000_000],
     "net income $72.88 billion (= 72,880,000,000 USD)[D1]"),
    # no D1: the code cannot tell which figure is wrong, so nothing changes
    ("net income of $1.23 billion ( $1,228,737 million)", [], "net income of $1.23 billion ( $1,228,737 million)"),
])
def test_unit_slips_are_fixed_against_d1(text, values, expected):
    assert A.clean_answer(text, d1(*values) if values else None) == expected


def test_a_reply_that_times_out_mid_read_is_retried_as_busy(monkeypatch):
    class Slow:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): raise TimeoutError("The read operation timed out")
    monkeypatch.setattr(A, "_groq_open", lambda *a, **k: Slow())
    with pytest.raises(A.Busy):
        A.call_groq("key", "openai/gpt-oss-120b", "prompt")
