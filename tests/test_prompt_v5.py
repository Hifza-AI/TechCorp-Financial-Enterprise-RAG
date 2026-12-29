"""Prompt v5 (docs/ISSUES.md I1-I3, I8): rules and the unit line on table passages. The default; PROMPT_VERSION=3 for the old prompt."""
import importlib
import os

import answer as A


def test_table_unit_is_read_from_the_heading():
    assert A.table_unit("(In thousands, except per share data) | Cash and cash equivalents | 717,259") == "thousands"
    assert A.table_unit("(Dollars in millions) Net sales 24,948") == "millions"
    assert A.table_unit("Net sales increased 5% in 2024") is None


def test_v5_is_the_default_and_v3_can_be_chosen(monkeypatch):
    src = [{"tag": "S1", "company": "Ametek", "year": 2016, "type": "table", "pages": [60],
            "section": "Balance sheet", "text": "(In thousands) Cash and cash equivalents 717,259"}]
    # The shell may still have PROMPT_VERSION set from a manual run, so the default is checked with it removed.
    monkeypatch.delenv("PROMPT_VERSION", raising=False)
    try:
        default = importlib.reload(A)
        assert default.PROMPT_VERSION == "5"
        assert "figures in thousands of USD" in default.build_prompt("Ametek cash 2016", src)
        assert "net loss" in default.SYSTEM_PROMPT and "rule 11 does not apply" in default.SYSTEM_PROMPT
        monkeypatch.setenv("PROMPT_VERSION", "3")
        v3 = importlib.reload(A)
        assert "figures in thousands" not in v3.build_prompt("Ametek cash 2016", src)
        assert "rule 11 does not apply" not in v3.SYSTEM_PROMPT
    finally:
        monkeypatch.undo()
        importlib.reload(A)


def test_answers_from_another_prompt_version_are_cached_apart(monkeypatch):
    monkeypatch.setenv("PROMPT_VERSION", "3")
    try:
        assert importlib.reload(A).cache_tag() == ""          # v3: old cache keys stay valid
        monkeypatch.setenv("PROMPT_VERSION", "5")
        assert importlib.reload(A).cache_tag() == "|prompt-v5|effort-medium"
    finally:
        monkeypatch.undo()
        importlib.reload(A)
