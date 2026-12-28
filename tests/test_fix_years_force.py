"""fix_years --force shifts every file of a company that names its fiscal year by the year it starts."""
import json
import sys

import fix_years as FY


def test_force_shifts_all_files(tmp_path, monkeypatch):
    d = tmp_path / "chunks" / "Lowes"
    d.mkdir(parents=True)
    for y in (2024, 2025, 2026):
        (d / f"Lowes_{y}_10K_chunks.json").write_text(json.dumps(
            [{"company": "Lowes", "year": str(y), "text": f"The following table shows X data for Lowes {y}: a"}]))
    mixed = {2024: 2023, 2025: 2025, 2026: 2025}                     # noisy signals -> no automatic rule
    monkeypatch.setattr(FY, "data_year", lambda ch: (mixed[int(ch[0]["year"])], "test"))
    monkeypatch.setattr(sys, "argv", ["fix_years.py", "--old-rule", "--chunks", str(tmp_path / "chunks"), "--apply",
                                      "--backup", str(tmp_path / "bk"), "--log", str(tmp_path / "log.json"),
                                      "--force", "Lowes=-1"])
    FY.main()
    years = sorted(json.load(open(f))[0]["year"] for f in d.glob("*.json"))
    assert years == ["2023", "2024", "2025"]
    first = json.load(open(d / "Lowes_2026_10K_chunks.json"))[0]["text"]
    assert first.startswith("The following table shows X data for Lowes 2025:")


def test_retired_without_old_rule_flag(monkeypatch):
    import pytest
    monkeypatch.setattr(sys, "argv", ["fix_years.py", "--apply"])
    with pytest.raises(SystemExit, match="retired"):
        FY.main()
