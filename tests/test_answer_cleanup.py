"""Answer clean-up and the retry with fewer passages when a prompt is over the model's limit."""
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
