"""apply_year_rule: data gets the rule year; wrong file names are renamed newest first; duplicates are refused."""
import json

import apply_year_rule as A
import year_audit as Y


def write(d, name, company, year, end, extra=None):
    ch = [{"company": company, "year": year, "file_name": f"{name}.pdf",
           "text": f"Form 10-K For the fiscal year ended {end}"},
          {"company": company, "year": year, "text": f"The following table shows income data for {company} {year}:\n| 1 |"}]
    (d / f"{name}_chunks.json").write_text(json.dumps(ch), encoding="utf-8")


def setup(tmp_path, monkeypatch):
    d = tmp_path / "chunks"
    d.mkdir()
    monkeypatch.setattr(Y, "CHUNKS", d)
    monkeypatch.setattr(Y, "PDFS", tmp_path / "data")
    monkeypatch.setattr(A, "BACKUP", tmp_path / "backup")
    return d


def rows(d):
    return [Y.audit_file(p) for p in sorted(d.rglob("*_chunks.json"))]


def test_data_year_set_back_to_rule(tmp_path, monkeypatch):
    d = setup(tmp_path, monkeypatch)
    write(d, "Target_2021_10K", "Target", 2020, "January 30, 2021")
    rel, ren, prob = A.plan(rows(d), d)
    assert [(x["old"], x["new"]) for x in rel] == [(2020, 2021)] and not ren and not prob
    A.apply(rel, ren)
    ch = json.load(open(d / "Target_2021_10K_chunks.json"))
    assert ch[0]["year"] == 2021 and "data for Target 2021:" in ch[1]["text"]
    assert all(r["status"] == "OK" for r in rows(d))
    assert (tmp_path / "backup" / "Target_2021_10K_chunks.json").exists()


def test_renames_newest_first_without_overwriting(tmp_path, monkeypatch):
    d = setup(tmp_path, monkeypatch)
    write(d, "Workday (WDAY)_2016_10K", "Workday", 2017, "January 31, 2017")
    write(d, "Workday (WDAY)_2017_10K", "Workday", 2018, "January 31, 2018")
    rel, ren, prob = A.plan(rows(d), d)
    assert [x["new"] for x in ren] == [2018, 2017] and not prob
    A.apply(rel, ren)
    names = sorted(p.name for p in d.glob("*.json"))
    assert names == ["Workday (WDAY)_2017_10K_chunks.json", "Workday (WDAY)_2018_10K_chunks.json"]
    assert json.load(open(d / names[0]))[0]["file_name"] == "Workday (WDAY)_2017_10K.pdf"
    assert all(r["status"] == "OK" for r in rows(d))


def test_duplicate_is_refused(tmp_path, monkeypatch):
    d = setup(tmp_path, monkeypatch)
    write(d, "Southwest_2025_10K", "Southwest", 2025, "December 31, 2025")
    write(d, "Southwest_2026_10K", "Southwest", 2025, "December 31, 2025")
    rel, ren, prob = A.plan(rows(d), d)
    assert not ren and prob and "duplicate" in prob[0]
