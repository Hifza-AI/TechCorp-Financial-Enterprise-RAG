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


@pytest.mark.parametrize("text, expected", [
    # B34: a table in thousands restated as millions -> the wrong restatement is removed
    ("net income of $1.23 billion ( $1,228,737 million) for 2023 [D1]", "net income of $1.23 billion for 2023 [D1]"),
    # restatements that match stay
    ("revenue was $9.87 billion (approximately $9,871.6 million)[D1]",
     "revenue was $9.87 billion (approximately $9,871.6 million)[D1]"),
    ("Revenue $7,039.2 million (≈ $7.04 billion)[S1]", "Revenue $7,039.2 million (≈ $7.04 billion)[S1]"),
    ("net income $72.88 billion (= 72,880,000,000 USD)[D1]", "net income $72.88 billion (= 72,880,000,000 USD)[D1]"),
])
def test_a_restated_figure_with_the_wrong_unit_is_removed(text, expected):
    assert A.clean_answer(text) == expected
