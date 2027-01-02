"""The check on what the stories leave out reads the years out of the saved answers of three tools. No network."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "STAGE_1"))
import agent as AG  # noqa: E402
import check_main as CM  # noqa: E402
import test_company_report as TC  # noqa: E402

agent = TC.agent
COMPANY = {"id": "company: Boeing", "tool": "company", "companies": ["Boeing"], "sources": [{"tag": "S1", "year": 2024, "text": "Revenue fell due to a strike."}],
           "answer": "Lead.\n\n## Year by year\n- **2025: A sale.** The sale lifted it.\n- **2024: A strike.** Workers went on strike, so sales fell [S1]. \n- **2022: Tax.** The tax bill rose to $397.0 million from a benefit."}
PAIR = {"id": "pair: a", "tool": "pair", "companies": ["Boeing", "Lockheed Martin"], "sources": [],
        "answer": "## What happened each year\n**2025**\n- **Boeing, A sale:** The sale lifted it.\n- **Lockheed Martin, Missiles:** More missiles.\n\n**2022**\n- **Boeing:** Airplanes cost more.\n\n## Where they parted\n- **Boeing:** no year here"}
ADVICE = {"id": "advice: Boeing", "tool": "advice", "companies": ["Boeing"], "sources": [], "answer": "**Wait**\nThe tax bill rose."}


def test_the_years_of_three_tools():
    assert [(c, y) for c, y, _ in CM.stories(COMPANY)] == [("Boeing", 2025), ("Boeing", 2024), ("Boeing", 2022)] and CM.stories(COMPANY)[1][2].startswith("Workers went on strike")
    assert [(c, y, t) for c, y, t in CM.stories(PAIR)] == [("Boeing", 2025, "The sale lifted it."), ("Lockheed Martin", 2025, "More missiles."), ("Boeing", 2022, "Airplanes cost more.")]
    assert CM.stories(ADVICE) == [("Boeing", None, "**Wait**\nThe tax bill rose.")]


def test_the_whole_run(agent, tmp_path, monkeypatch, capsys):
    (tmp_path / "a.json").write_text(json.dumps([COMPANY, PAIR, ADVICE, {"tool": "number", "answer": "x"}]), encoding="utf-8")
    monkeypatch.setattr(CM, "ANSWERS", tmp_path / "a.json")
    monkeypatch.setattr(CM, "OUT", tmp_path / "o.json")
    monkeypatch.setattr(CM, "AFTER", tmp_path / "after.json")
    monkeypatch.setattr(AG, "Agent", lambda db: agent)
    monkeypatch.setattr(sys, "argv", ["check_main.py"])
    CM.main()
    rows, said = json.loads((tmp_path / "o.json").read_text(encoding="utf-8")), capsys.readouterr().out
    at = {(x["tool"], x["company"], x["year"]): x for x in rows}
    assert "profit" not in at[("company", "Boeing", 2022)]["lacks"] and "profit" in at[("pair", "Boeing", 2022)]["lacks"] and at[("advice", "Boeing", 2025)]["lacks"] == []
    assert "Company reports: 3 years" in said and "Comparisons: 3 years" in said and "MAIN REASON: a tax benefit" in at[("company", "Boeing", 2022)]["effects"]

    (tmp_path / "a.json").write_text(json.dumps([{**PAIR, "answer": PAIR["answer"].replace("Airplanes cost more", "The tax bill rose")}]), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["check_main.py", "--only", "pair: a"])
    CM.main()                                                # the same answer once more, now with the tax: the count beside the one of the full check
    assert "not said: 1 -> 0" in capsys.readouterr().out and len(json.loads((tmp_path / "after.json").read_text(encoding="utf-8"))) == 3 and len(json.loads((tmp_path / "o.json").read_text(encoding="utf-8"))) == 7
