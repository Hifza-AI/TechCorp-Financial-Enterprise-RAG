"""eval_ragas.py: inputs, the two RAGAS scores, waiting on rate limits, and the summary. No API calls."""
import asyncio
import sys
from pathlib import Path

import pytest

pytest.importorskip("ragas")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "STAGE_1"))
import eval_ragas as R  # noqa: E402


class FakeLLM:
    """Answers each RAGAS prompt by the output model it is asked for."""

    def __init__(self, verdicts=(1, 0), noncommittal=0):
        self.verdicts, self.noncommittal, self.calls = verdicts, noncommittal, []

    async def agenerate(self, prompt, model):
        self.calls.append(model.__name__)
        name = model.__name__
        if name == "StatementGeneratorOutput":
            return model(statements=[f"statement {i}" for i in range(len(self.verdicts))])
        if name == "NLIStatementOutput":
            return model(statements=[{"statement": f"statement {i}", "reason": "r", "verdict": v}
                                     for i, v in enumerate(self.verdicts)])
        if name == "AnswerRelevanceOutput":
            return model(question="What was AMD's revenue?", noncommittal=self.noncommittal)
        if name == "Translation":
            return model(question="How many years does AMD depreciate its buildings over?")
        raise AssertionError(name)


class FakeEmbed:
    def __init__(self):
        self.seen = []

    async def aembed_text(self, text):
        self.seen.append(text)
        return [1.0, 0.0]

    async def aembed_texts(self, texts):
        return [[1.0, 0.0] for _ in texts]


ENTRY = {"id": "H01", "question": "What was AMD's revenue in 2024?", "category": "correct",
         "answer": "AMD's revenue was **$25.8 billion** in 2024 [S1, S3].",
         "sources": [{"tag": "S1", "company": "AMD", "year": 2024, "pages": [40], "section": "MD&A",
                      "text": "Net revenue was $25.8 billion."}]}


def run(coro):
    return asyncio.run(coro)


def test_citations_and_bold_are_removed():
    assert R.clean_response(ENTRY["answer"]) == "AMD's revenue was $25.8 billion in 2024."
    assert R.clean_response("A [S1][S2] and B [S4; S5].") == "A and B."


def test_context_keeps_the_source_header():
    ctx = R.contexts(ENTRY)
    assert ctx[0].startswith("[S1] AMD FY2024 | PDF page 40 | section: MD&A\n")
    assert ctx[0].endswith("Net revenue was $25.8 billion.")


def test_roman_urdu_is_detected_but_english_is_not():
    assert R.is_roman_urdu("AMD apni buildings ko kitne saal mein depreciate karti hai? (2024)")
    assert R.is_roman_urdu("Intel aur Caterpillar ke 2024 mein total assets compare karo.")
    assert not R.is_roman_urdu("Did Amazon have any issue with Iran sanctions in its 2019 filing?")


def test_entries_without_sources_are_skipped():
    assert R.skip_reason({**ENTRY, "sources": []})
    assert R.skip_reason({**ENTRY, "category": "no_model"})
    assert R.skip_reason(ENTRY) is None


def test_scores_follow_the_ragas_formulas():
    llm, emb = FakeLLM(verdicts=(1, 1, 0)), FakeEmbed()
    res = run(R.score_entry(llm, emb, R._prompts(), ENTRY))
    assert res["faithfulness"] == pytest.approx(2 / 3)
    assert [s["verdict"] for s in res["statements"]] == [1, 1, 0]
    assert res["answer_relevancy"] == pytest.approx(1.0)
    assert len(res["generated"]) == R.STRICTNESS
    assert "language" not in res


def test_evasive_answer_gets_zero_relevancy():
    res = run(R.score_entry(FakeLLM(noncommittal=1), FakeEmbed(), R._prompts(), ENTRY))
    assert res["answer_relevancy"] == 0.0


def test_roman_urdu_question_is_compared_in_english():
    emb = FakeEmbed()
    entry = {**ENTRY, "question": "AMD apni buildings ko kitne saal mein depreciate karti hai? (2024)"}
    res = run(R.score_entry(FakeLLM(), emb, R._prompts(), entry))
    assert res["language"] == "roman_urdu"
    assert emb.seen == ["How many years does AMD depreciate its buildings over?"]


def test_rate_limit_waits_twice_then_stops():
    slept, calls = [], []

    async def sleep(s):
        slept.append(s)

    async def busy():
        calls.append(1)
        raise RuntimeError("Error code: 429 - Rate limit reached")

    with pytest.raises(R.Stop):
        run(R.with_waits(busy, sleep=sleep, waits=(65, 65)))
    assert slept == [65, 65] and len(calls) == 3


def test_rate_limit_recovers_after_a_wait():
    state = {"n": 0}

    async def sleep(s):
        pass

    async def once_busy():
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("429 Too Many Requests")
        return "ok"

    assert run(R.with_waits(once_busy, sleep=sleep, waits=(1, 1))) == "ok"


def test_error_kinds():
    assert R.error_kind(RuntimeError("Error code: 401 invalid api key")) == "auth"
    assert R.error_kind(RuntimeError("RESOURCE_EXHAUSTED: quota")) == "rate"
    assert R.error_kind(RuntimeError("Error code: 503 - model is overloaded")) == "rate"
    assert R.error_kind(RuntimeError("413 request too large")) == "too_large"
    assert R.error_kind(RuntimeError("Connection reset")) == "network"
    assert R.error_kind(ValueError("bad json")) == "other"


def test_a_zero_faithfulness_answer_is_listed_as_unsupported():
    done = {"H2": {"id": "H2", "faithfulness": 0.0, "answer_relevancy": 0.9, "statements": [{"verdict": 0}]},
            "H10": {"id": "H10", "faithfulness": 1.0, "answer_relevancy": 0.8, "statements": [{"verdict": 1}]},
            "H3": {"id": "H3", "skipped": "no sources"}}
    s = R.summary(done, [{}] * 3)
    assert s["low_faithfulness"] == ["H2"]
    assert s["faithfulness"] == pytest.approx(0.5)
    assert s["supported"] == 1 and s["statements"] == 2
    assert s["skipped"] == {"H3": "no sources"}
