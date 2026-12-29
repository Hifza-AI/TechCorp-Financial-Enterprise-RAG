"""A question for a year's dividend per share gets a task line: add the quarters (number_cards.py, 28 Dec 2026)."""
import answer as A


def src():
    return {"tag": "S1", "company": "Dell", "company_key": "Dell", "year": 2025, "section": "Item 5", "pages": [30],
            "type": "text", "text": "We paid a quarterly dividend of $0.445 per share."}


def test_detects_annual_per_share_questions():
    assert A.annual_per_share("What was Dell's dividends declared per common share in fiscal 2025?")
    assert A.annual_per_share("Apple per-share dividend 2020")
    assert not A.annual_per_share("What was Dell's dividend per share in the fourth quarter of fiscal 2025?")
    assert not A.annual_per_share("What were Dell's cash dividends paid in fiscal 2025?")
    assert not A.annual_per_share("What was Dell's earnings per share in fiscal 2025?")


def test_task_line_sits_next_to_the_question(monkeypatch):
    monkeypatch.setattr(A, "_FILING_UNITS", {})
    monkeypatch.setattr(A, "_NAMING", (set(), {}))
    p = A.build_prompt("What was Dell's dividends declared per common share in fiscal 2025?", [src()])
    assert "TASK: The question asks for the dividend per share of the WHOLE fiscal year" in p
    assert "only one or two of its quarters" in p                       # TJX fiscal 2021: $0.26, one quarter
    assert p.index("TASK:") < p.index("QUESTION:")
    p2 = A.build_prompt("What were Dell's cash dividends paid in fiscal 2025?", [src()])
    assert "TASK:" not in p2
