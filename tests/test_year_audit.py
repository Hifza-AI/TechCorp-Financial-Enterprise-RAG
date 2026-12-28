"""The one year rule: year = calendar year in which the fiscal year ends; first 10 days of January -> year before."""
import json
from datetime import date

import year_audit as Y


def test_rule():
    assert Y.fiscal_label(date(2021, 1, 30)) == 2021        # Target: year ended Jan 30, 2021
    assert Y.fiscal_label(date(2021, 1, 1)) == 2020         # L3Harris: 52/53-week year ended Jan 1, 2021
    assert Y.fiscal_label(date(2020, 12, 31)) == 2020
    assert Y.fiscal_label(date(2021, 5, 30)) == 2021        # Darden


def test_cover_date_is_read():
    ch = [{"text": "FORM 10-K ANNUAL REPORT For the fiscal year ended January 30 , 2021 Commission file"}]
    assert Y.cover_end(ch) == date(2021, 1, 30)


def test_audit_flags_data_labelled_with_another_year(tmp_path):
    p = tmp_path / "Target_2021_10K_chunks.json"
    p.write_text(json.dumps([{"company": "Target", "year": 2020,
                              "text": "For the fiscal year ended January 30, 2021"}]))
    r = Y.audit_file(p, {})
    assert (r["name_year"], r["rule_year"], r["data_year"], r["status"]) == (2021, 2021, 2020, "DATA")


def test_audit_ok_and_name_problem(tmp_path):
    ok = tmp_path / "Wendys_2025_10K_chunks.json"
    ok.write_text(json.dumps([{"company": "Wendys", "year": 2025, "text": "fiscal year ended December 28, 2025"}]))
    assert Y.audit_file(ok, {})["status"] == "OK"
    bad = tmp_path / "Southwest_2026_10K_chunks.json"
    bad.write_text(json.dumps([{"company": "Southwest", "year": 2025, "text": "fiscal year ended December 31, 2025"}]))
    assert Y.audit_file(bad, {})["status"] == "NAME"
