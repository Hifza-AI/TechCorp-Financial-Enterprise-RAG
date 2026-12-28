"""fiscal_naming: who names its fiscal years by the year they start -- from the company's own sentences."""
import json
import sqlite3
from datetime import date

import fiscal_naming as F
import year_audit as Y


def test_votes_in_sentences():
    assert F.votes_in("Fiscal 2020 ended January 30, 2021, and consisted of 52 weeks.") == [(2020, date(2021, 1, 30))]
    assert F.votes_in("fiscal 2020 includes 52 weeks and ended January 31, 2021") == [(2020, date(2021, 1, 31))]
    assert F.votes_in("The 2020 fiscal year was a 52-week accounting period that ended on January 29, 2021.") == \
        [(2020, date(2021, 1, 29))]
    assert F.votes_in('the fiscal year ended February 1, 2025 ("fiscal 2025")') == [(2025, date(2025, 2, 1))]
    # another year named in between is not paired with the date
    assert F.votes_in("fiscal 2021 compared with fiscal 2020 ended January 31, 2021") == [(2020, date(2021, 1, 31))]


def test_respectively_lists():
    assert F.votes_in("Fiscal 2019 and 2018 ended February 1, 2020, and February 2, 2019, respectively, and "
                      "consisted of 52 weeks.") == [(2019, date(2020, 2, 1)), (2018, date(2019, 2, 2))]
    lowes = ("All references herein for the years 2020, 2019 and 2018 represent the fiscal years ended January 29, "
             "2021, January 31, 2020 and February 1, 2019, respectively.")
    assert F.votes_in(lowes) == [(2020, date(2021, 1, 29)), (2019, date(2020, 1, 31)), (2018, date(2019, 2, 1))]
    dg = ("The 2018, 2017 and 2016 fiscal years were 52-week accounting periods that ended on February 1, 2019, "
          "February 2, 2018 and February 3, 2017, respectively.")
    assert F.votes_in(dg) == [(2018, date(2019, 2, 1)), (2017, date(2018, 2, 2)), (2016, date(2017, 2, 3))]
    hd = ('The Company\'s fiscal years ended February 2, 2020 ("fiscal 2019"), February 3, 2019 ("fiscal 2018") and '
          'January 28, 2018 ("fiscal 2017") include 52 weeks.')
    assert F.votes_in(hd) == [(2019, date(2020, 2, 2)), (2018, date(2019, 2, 3)), (2017, date(2018, 1, 28))]


def test_lists_that_do_not_define_years_do_not_vote():
    # balances "at" dates, not years "ended" (Best Buy, first run)
    assert F.votes_in("The reconciliation for fiscal 2017, 2016 and 2015: benefits of $346 million, $337 million and "
                      "$297 million at January 28, 2017, January 30, 2016, and January 31, 2015, respectively") == []
    # counts that do not line up are not guessed
    assert F.votes_in("Fiscal 2021 and 2020 sales were $5 and $6 as of January 29, 2022, respectively.") == []
    # years and dates running opposite ways are not paired
    assert F.votes_in("fiscal 2016 and 2017 ended September 30, 2017 and September 30, 2016, respectively") == []


def test_other_periods_in_between_do_not_vote():
    assert F.votes_in("In fiscal 2021, the first quarter ended May 1, 2021.") == []
    assert F.votes_in("Fiscal 2020 sales rose 20% compared with the year ended February 1, 2020.") == []
    assert F.votes_in("fiscal 2020 sales were higher than in the 52 weeks ended February 1, 2020") == []
    assert F.votes_in("Fiscal 2016 acquisitions and the three months ended September 30, 2017") == []
    assert F.votes_in("fiscal 2016 and the period ended September 30, 2017") == []
    assert F.votes_in("fiscal 2016 results for the 13 weeks ended September 30, 2017") == []


def test_dates_must_be_year_ends():
    assert F.near_year_end(date(2021, 1, 30), date(2020, 2, 1))
    assert not F.near_year_end(date(2021, 5, 1), date(2020, 2, 1))
    assert F.near_year_end(date(2019, 12, 28), date(2020, 1, 3))      # across the new year
    assert F.spans_two_years("01-30") and F.spans_two_years("09-30")
    assert not F.spans_two_years("12-31") and not F.spans_two_years("01-02")


def write(d, name, comp, year, texts):
    ch = [{"company": comp, "year": year, "text": t} for t in texts]
    (d / f"{name}_chunks.json").write_text(json.dumps(ch), encoding="utf-8")


def test_read_and_tables(tmp_path, monkeypatch):
    d = tmp_path / "chunks"
    d.mkdir()
    monkeypatch.setattr(Y, "CHUNKS", d)
    monkeypatch.setattr(Y, "PDFS", tmp_path / "data")
    for y in (2019, 2020, 2021):
        write(d, f"Target_{y}_10K", "Target", y, [f"For the fiscal year ended February 1, {y}",
                                                f"Fiscal {y - 1} ended February 1, {y}, and consisted of 52 weeks."])
        write(d, f"TJX_{y}_10K", "TJX", y, [f"For the fiscal year ended February 1, {y}",
                                           f"Fiscal {y} ended February 1, {y}."])
        # a December year end: a "start" sentence cannot mean anything there
        write(d, f"GPN_{y}_10K", "GPN", y, [f"For the fiscal year ended December 31, {y}",
                                           f"Fiscal {y - 1} ended December 31, {y}."])
    naming, ends = F.read(d)
    assert naming["Target"]["start_named"] == 1 and naming["Target"]["start_files"] == 3
    assert naming["TJX"]["start_named"] == 0 and naming["GPN"]["start_named"] == 0
    assert ends[("Target", 2021)] == "2021-02-01"
    assert naming["Target"]["evidence"][0]["text"].startswith("Fiscal 2018 ended February 1, 2019")
    assert [e["file"] for e in naming["Target"]["evidence"]] == ["Target_2019_10K", "Target_2020_10K", "Target_2021_10K"]
    con = sqlite3.connect(":memory:")
    F.write(con, naming, ends)
    assert F.start_named(con) == {"Target"}
    assert F.year_ends(con)[("TJX", 2020)] == "2020-02-01"
    assert F.start_named(sqlite3.connect(":memory:")) is None


def test_one_example_per_filing(tmp_path, monkeypatch):
    d = tmp_path / "chunks"
    d.mkdir()
    monkeypatch.setattr(Y, "CHUNKS", d)
    monkeypatch.setattr(Y, "PDFS", tmp_path / "data")
    for y in (2017, 2018):
        write(d, f"DG_{y}_10K", "DG", y, [f"For the fiscal year ended February 3, {y}",
                                         f"The {y - 1}, {y - 2} and {y - 3} fiscal years were 52-week accounting "
                                         f"periods that ended on February 3, {y}, January 29, {y - 1} and January 30, "
                                         f"{y - 2}, respectively."])
    naming, _ = F.read(d)
    assert naming["DG"]["start"] == 6 and naming["DG"]["start_named"] == 1
    assert [e["file"] for e in naming["DG"]["evidence"]] == ["DG_2017_10K", "DG_2018_10K"]


def test_one_filing_is_not_enough(tmp_path, monkeypatch):
    d = tmp_path / "chunks"
    d.mkdir()
    monkeypatch.setattr(Y, "CHUNKS", d)
    monkeypatch.setattr(Y, "PDFS", tmp_path / "data")
    write(d, "EA_2020_10K", "EA", 2020, ["For the fiscal year ended March 31, 2020",
                                         "Fiscal 2019 ended March 31, 2020. Fiscal 2018 ended March 30, 2019. "
                                         "Fiscal 2017 ended March 31, 2018."])
    naming, _ = F.read(d)
    assert naming["EA"]["start"] == 3 and naming["EA"]["start_named"] == 0


def test_show_lists_spanning_years(capsys):
    con = sqlite3.connect(":memory:")
    ev = [{"vote": "start", "file": "Target_2020_10K", "name": 2019, "ended": "2020-02-01",
           "text": "Fiscal 2019 ended February 1, 2020"}]
    F.write(con, {"Target": {"start": 5, "end": 0, "start_files": 3, "example": "", "start_named": 1, "evidence": ev},
                  "Walmart": {"start": 0, "end": 4, "example": "", "start_named": 0},
                  "GPN": {"start": 2, "end": 0, "example": "", "start_named": 0}},
            {("Target", 2020): "2020-02-01", ("Walmart", 2021): "2021-01-31", ("Lowes", 2021): "2021-01-29",
             ("Apple", 2024): "2024-09-28", ("Pfizer", 2024): "2024-12-31", ("Caterpillar", 2020): "2021-01-02",
             ("GPN", 2024): "2024-12-31"})
    F.show(con)
    out = capsys.readouterr().out
    assert "spans two calendar years: 4" in out and "START: 1  Target" in out
    assert "no evidence" in out and "Pfizer" not in out and "Caterpillar" not in out
    assert 'Target_2020_10K: "...Fiscal 2019 ended February 1, 2020..."' in out
    assert "start votes ignored: GPN (2)" in out


def test_table_evidence_flags_unexplained_start_names(capsys):
    con = sqlite3.connect(":memory:")
    con.executescript("CREATE TABLE tables(id INTEGER, company TEXT, year INTEGER, file_name TEXT, pages TEXT, "
                      "title TEXT, statement INTEGER); CREATE TABLE facts(table_id INTEGER, col_year INTEGER);")
    con.executemany("INSERT INTO tables VALUES (?,?,?,?,?,?,1)",
                    [(1, "Target", 2020, "Target_2020_10K", "37", "Operations"),
                     (2, "Target", 2020, "Target_2020_10K", "39", "Financial Position"),
                     (3, "Lowes", 2021, "Lowes_2021_10K", "45", "Cash Flows")])
    con.executemany("INSERT INTO facts VALUES (?,?)", [(1, 2019), (1, 2018), (2, 2020), (3, 2020), (3, 2019)])
    ev = F.table_evidence(con)
    assert ev["Target"][:2] == (1, 1) and ev["Lowes"][:2] == (1, 0)
    F.write(con, {"Target": {"start": 3, "end": 0, "start_files": 2, "example": "", "start_named": 1}},
            {("Target", 2020): "2020-02-01", ("Lowes", 2021): "2021-01-29"})
    F.show(con)
    out = capsys.readouterr().out
    assert "CHECK Lowes: tables look start-named" in out and "Lowes_2021_10K p45: Cash Flows (newest column 2020)" in out
