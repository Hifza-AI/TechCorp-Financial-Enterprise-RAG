"""The new-company runner works in its own folder, copies only the new outputs back, and flags weak filings."""
import json

import pytest

import run_new_pipeline as RP


def chunk(sec, kind="text", pages=(1,)):
    return {"section_path": sec, "chunk_type": kind, "page_numbers": list(pages), "text": "x"}


def write(path, chunks):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(chunks), encoding="utf-8")


def test_good_filing_passes(tmp_path):
    chunks = ([chunk("Item 1. Business")] * 40 + [chunk("Item 1A. Risk Factors")] * 40 +
              [chunk("Item 7. Management's Discussion")] * 40 + [chunk("Item 8. Financial Statements", "table")] * 40)
    write(tmp_path / "T_2025_10K_chunks.json", chunks)
    r = RP.check_file(tmp_path / "T_2025_10K_chunks.json")
    assert r["problems"] == [] and r["tables"] == 40 and all(r["found"].values())


def test_weak_filing_is_flagged(tmp_path):
    write(tmp_path / "W_2025_10K_chunks.json", [chunk("Item 1. Business")] * 10)
    r = RP.check_file(tmp_path / "W_2025_10K_chunks.json")
    assert "only 10 chunks" in r["problems"] and "no risks" in r["problems"] and "no mdna" in r["problems"]


def test_parse_runs_in_work_folder_and_copies_back(tmp_path, monkeypatch):
    here = tmp_path / "STAGE_1"
    (here / "data" / "pdfs" / "Target").mkdir(parents=True)
    (here / "data" / "pdfs" / "Target" / "Target_2025_10K.pdf").write_bytes(b"%PDF")
    (here / "chunks" / "Apple").mkdir(parents=True)                       # an old company stays untouched
    (here / "chunks" / "Apple" / "Apple_2025_10K_chunks.json").write_text("[]")
    stage = tmp_path / "fake_stage.py"
    stage.write_text("from pathlib import Path\n"
                     "for c in Path('STAGE_1/data/pdfs').iterdir():\n"
                     "    d = Path('STAGE_1/chunks') / c.name; d.mkdir(parents=True, exist_ok=True)\n"
                     "    (d / (c.name + '_2025_10K_chunks.json')).write_text('[]')\n")
    monkeypatch.setattr(RP, "HERE", here)
    monkeypatch.setattr(RP, "WORK", here / "_work")
    monkeypatch.setattr(RP, "STAGES", [str(stage)])
    RP.parse(["Target"])
    assert (here / "chunks" / "Target" / "Target_2025_10K_chunks.json").exists()
    assert (here / "chunks" / "Apple" / "Apple_2025_10K_chunks.json").exists()
    assert not (here / "_work").exists()


def test_missing_pdfs_stop_early(tmp_path, monkeypatch):
    monkeypatch.setattr(RP, "HERE", tmp_path)
    with pytest.raises(SystemExit):
        RP.parse(["Nobody"])


def test_heading_that_only_points_elsewhere_is_not_found(tmp_path):
    chunks = ([chunk("Item 1. Business")] * 80 + [chunk("Item 1A. Risk Factors")] * 80 +
              [chunk("Item 7. Management's Discussion")] * 2 + [chunk("Item 8. Financial Statements")] * 2 +
              [chunk("Exhibits", "table")] * 25)
    write(tmp_path / "R_2017_10K_chunks.json", chunks)
    r = RP.check_file(tmp_path / "R_2017_10K_chunks.json")
    assert "no mdna" in r["problems"] and "no statements" in r["problems"]


def test_curly_apostrophe_in_mdna_heading(tmp_path):
    chunks = ([chunk("Item 1. Business")] * 40 + [chunk("Item 1A. Risk Factors")] * 40 +
              [chunk("Management\u2019s Discussion and Analysis of Financial Condition")] * 40 +
              [chunk("Item 8. Financial Statements", "table")] * 40)
    write(tmp_path / "U_2017_10K_chunks.json", chunks)
    assert RP.check_file(tmp_path / "U_2017_10K_chunks.json")["found"]["mdna"]


def test_statement_tables_known_by_their_title(tmp_path):
    t = {"section_path": "Notes > Segment information", "chunk_type": "table", "page_numbers": [50],
         "text": "Table: Consolidated Statements of Income (in thousands) | 2025 | 2024"}
    chunks = ([chunk("Item 1. Business")] * 50 + [chunk("Item 1A. Risk Factors")] * 50 +
              [chunk("Item 7. Management's Discussion")] * 50 + [t] * 25)
    write(tmp_path / "TJX_2025_10K_chunks.json", chunks)
    assert RP.check_file(tmp_path / "TJX_2025_10K_chunks.json")["found"]["statements"]


def test_mdna_inside_an_exhibit(tmp_path):
    chunks = ([chunk("Item 1. Business")] * 50 + [chunk("Item 1A. Risk Factors")] * 50 +
              [chunk("PART IV > Item 15. Exhibits > Results of Operations")] * 30 +
              [chunk("PART IV > Item 15. Exhibits > Liquidity and Financial Condition")] * 10 +
              [chunk("Item 8. Financial Statements", "table")] * 30)
    write(tmp_path / "RTX_2017_10K_chunks.json", chunks)
    assert RP.check_file(tmp_path / "RTX_2017_10K_chunks.json")["found"]["mdna"]
