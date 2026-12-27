"""The v2 test-set writer: gold facts are found in the filing text, and the wording styles rotate."""
import json

import make_new_tests as M


def test_auditor_found_before_employees(tmp_path):
    p = tmp_path / "X_2020_10K_chunks.json"
    p.write_text(json.dumps([
        {"text": "We had approximately 12,500 employees worldwide.", "page_numbers": [8]},
        {"text": "/s/ Ernst & Young LLP  We have served as the Company's auditor since 1990.", "page_numbers": [61]},
    ]), encoding="utf-8")
    assert M.text_fact(p) == ("auditor", "Ernst & Young LLP", 61)


def test_employee_count_only_when_asked(tmp_path):
    p = tmp_path / "X_2020_10K_chunks.json"
    p.write_text(json.dumps([{"text": "As of year end we employed approximately 12,500 employees.",
                              "page_numbers": [9, 10]}]), encoding="utf-8")
    assert M.text_fact(p) is None                                  # not used for the test set (subsidiary counts)
    assert M.text_fact(p, employees=True) == ("employees", "12,500", 9)


def test_question_styles_rotate():
    qs = [M.number_question("Coca-Cola", "KO", 2021, "revenue", s) for s in range(4)]
    assert qs[0] == "What was Coca-Cola's total revenue in fiscal 2021?"
    assert qs[1].startswith("coca-cola ") and "2021" in qs[1]
    assert "mein" in qs[2] and qs[3].startswith("KO ")
    assert M.text_question("Visa", "V", 2019, "auditor", 3) == "Which firm audited V in 2019?"
    assert M.text_question("McDonalds", "MCD", 2020, "auditor", 0) == \
        "Who audited McDonalds' financial statements for 2020?"
    assert M.number_question("TJX Companies", "TJX", 2018, "net_income", 0).startswith("What was TJX Companies' ")
