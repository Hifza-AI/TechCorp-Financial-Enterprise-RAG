"""OpenRouter is a third provider: used only where a chain names it ("or:"), with its own request shape."""
import json

import answer as A


def test_or_models_need_the_key(monkeypatch):
    monkeypatch.setenv("SUMMARY_MODELS", "or:openai/gpt-oss-120b,groq:openai/gpt-oss-120b")
    with_key = A.build_chain(A.Clients(groq_key="g", openrouter_key="o"), env_name="SUMMARY_MODELS")
    assert with_key.models == ["or:openai/gpt-oss-120b", "groq:openai/gpt-oss-120b"]
    without = A.build_chain(A.Clients(groq_key="g"), env_name="SUMMARY_MODELS")
    assert without.models == ["groq:openai/gpt-oss-120b"]


def test_default_chain_never_adds_openrouter(monkeypatch):
    monkeypatch.delenv("LLM_MODELS", raising=False)
    chain = A.build_chain(A.Clients(groq_key="g", openrouter_key="o"))
    assert not any(m.startswith("or:") for m in chain.models)


def test_request_shapes(monkeypatch):
    monkeypatch.delenv("ANSWER_EFFORT", raising=False)
    r = A._groq_request("k", "openai/gpt-oss-120b", "q", "s", False, A.OPENROUTER_URL, 4000)
    body = json.loads(r.data)
    assert r.full_url == "https://openrouter.ai/api/v1/chat/completions"
    assert body["max_tokens"] == 4000 and body["reasoning"]["effort"] == "medium"
    g = json.loads(A._groq_request("k", "openai/gpt-oss-120b", "q", "s", False).data)
    assert g["max_completion_tokens"] == 2048 and g["reasoning_effort"] == "low"
