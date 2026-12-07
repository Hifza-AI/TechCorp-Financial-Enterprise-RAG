"""The reranker is off unless RERANK is set, and it ranks a matching passage first (when the model is present)."""
from pathlib import Path

import pytest

ort = pytest.importorskip("onnxruntime", exc_type=ImportError)
import reranker


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("RERANK", raising=False)
    assert reranker.mode() == "off"
    monkeypatch.setenv("RERANK", "text")
    assert reranker.mode() == "text"


@pytest.mark.skipif(not (reranker.DEFAULT_DIR / "onnx" / "model.onnx").exists(), reason="reranker model not downloaded")
def test_matching_passage_scores_higher():
    s = reranker.get_reranker().score("Who audited Amazon's financial statements?",
                                      ["Ernst & Young LLP has audited the consolidated financial statements of Amazon.",
                                       "Amazon operates fulfillment centers in North America and Europe."])
    assert s[0] > s[1]
