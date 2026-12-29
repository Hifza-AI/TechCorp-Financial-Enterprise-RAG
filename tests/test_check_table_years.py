"""check_table_years: every heading is tested against the SEC-checked net income."""
import json
import sqlite3

import check_table_years as C
from test_table_repair import MCD, WMT

MCD_NI = {2020: 4730.5e6, 2021: 7545.2e6, 2022: 6177.4e6}


def test_right_wrong_and_not_tested():
    assert [r[2] for r in C.check_passage(MCD, 2022, MCD_NI)] == ["right"] * 3
    shifted = {2019: 4730.5e6, 2020: 7545.2e6, 2021: 6177.4e6}
    assert [r[2] for r in C.check_passage(MCD, 2022, shifted)] == ["wrong"] * 3
    assert [r[2] for r in C.check_passage(MCD, 2022, {2022: 1e9})] == ["not tested"] * 3


def test_run_and_report(tmp_path, capsys):
    d = tmp_path / "chunks"
    d.mkdir()
    (d / "McDonalds_2022_10K_chunks.json").write_text(json.dumps(
        [{"company": "McDonalds", "year": 2022, "text": MCD, "page_numbers": [41]},
         {"company": "McDonalds", "year": 2022, "text": "plain text"}]), encoding="utf-8")
    (d / "Walmart_2019_10K_chunks.json").write_text(json.dumps(
        [{"company": "Walmart", "year": 2019, "text": WMT.replace(" -- Shares: 3,048", "Balance -- Shares: 3,048"),
          "page_numbers": [65]}]), encoding="utf-8")
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE financials(company TEXT, fiscal_year INTEGER, metric TEXT, value REAL, status TEXT)")
    con.executemany("INSERT INTO financials VALUES ('McDonalds',?,'net_income',?,'sec_verified')", list(MCD_NI.items()))
    files, count, results, stacks = C.run(d, con)
    assert files == 2 and count["tables"] == 2 and count["changed"] == 1
    assert stacks == [("Walmart", 2019, [65])]                       # no SEC figure here, so no year was guessed
    C.report(files, count, results, stacks)
    out = capsys.readouterr().out
    assert "right 3   wrong 0" in out and "100.0% of 3 tested" in out and "Walmart 1" in out
