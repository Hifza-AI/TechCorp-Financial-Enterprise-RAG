"""Prompt v5 (docs/ISSUES.md I1-I3, I8): rules and the unit line on table passages. Off unless PROMPT_VERSION=5."""
import importlib
import os

import answer as A


def test_table_unit_is_read_from_the_heading():
    assert A.table_unit("(In thousands, except per share data) | Cash and cash equivalents | 717,259") == "thousands"
    assert A.table_unit("(Dollars in millions) Net sales 24,948") == "millions"
    assert A.table_unit("Net sales increased 5% in 2024") is None


def test_v5_is_off_by_default_and_adds_rules_and_units_when_on(monkeypatch):
    src = [{"tag": "S1", "company": "Ametek", "year": 2016, "type": "table", "pages": [60],
            "section": "Balance sheet", "text": "(In thousands) Cash and cash equivalents 717,259"}]
    # The shell may still have PROMPT_VERSION set from a manual run, so the default is checked with it removed.
    monkeypatch.delenv("PROMPT_VERSION", raising=False)
    try:
        default = importlib.reload(A)
        assert "figures in thousands" not in default.build_prompt("Ametek cash 2016", src)
        monkeypatch.setenv("PROMPT_VERSION", "5")
        v5 = importlib.reload(A)
        assert "figures in thousands of USD" in v5.build_prompt("Ametek cash 2016", src)
        assert "net loss" in v5.SYSTEM_PROMPT and "rule 11 does not apply" in v5.SYSTEM_PROMPT
    finally:
        monkeypatch.undo()
        importlib.reload(A)


def test_answers_from_another_prompt_version_are_cached_apart(monkeypatch):
    monkeypatch.delenv("PROMPT_VERSION", raising=False)
    try:
        assert importlib.reload(A).cache_tag() == ""          # v3: old cache keys stay valid
        monkeypatch.setenv("PROMPT_VERSION", "5")
        assert importlib.reload(A).cache_tag() == "|prompt-v5"
    finally:
        monkeypatch.undo()
        importlib.reload(A)
