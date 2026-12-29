"""eval_analyst: three questions per sector, routed to the right tool, saved with everything needed to read them."""
import eval_analyst as E
import sectors as S


def test_three_questions_per_sector_and_no_company_twice(monkeypatch):
    monkeypatch.setattr(S, "all_sectors", lambda: ["Energy", "Technology"])
    monkeypatch.setattr(S, "companies_in", lambda s, db=None: [f"{s[:2]}{i}" for i in range(6)])
    rows = E.make("db")
    assert [r["kind"] for r in rows] == ["rank", "pair", "advice"] * 2 and rows == E.make("db") != E.make("db", seed=1)
    used = [c for r in rows for c in r["companies"].split("|") if c]
    assert len(used) == len(set(used)) == 6
    assert rows[0]["question"] == "What are the top 5 energy companies?" and "mein top 5" in rows[3]["question"]
    ok = {"tool": "compare", "companies": list(reversed(rows[1]["companies"].split("|")))}
    assert E.routed(rows[1], ok, "db") and not E.routed(rows[1], dict(ok, tool="advice"), "db")
    assert not E.routed(rows[1], None, "db")
    assert E.routed(rows[0], {"tool": "sector_rank", "companies": [f"En{i}" for i in range(5)]}, "db")


def test_report_counts_what_is_left(capsys):
    row = {"id": "A01", "kind": "pair", "sector": "Energy", "question": "Compare A and B", "companies": "A|B"}
    entry = {"tool": "compare", "companies": ["A", "B"], "answer": "word " * 10, "seconds": 40,
             "check": {"tested": 9, "found": ["x"], "left": []}, "sources": [{"tag": "F", "cited": True, "text": "t"}]}
    good = E.keep(row, entry, True)
    bad = dict(E.keep(dict(row, id="A02"), dict(entry, check={"found": ["x"], "left": ["still wrong"]}), True))
    assert "✓  corrected 1, left 0, 10 words, 1 sources, 40 s" in E.line(good)
    assert E.line(E.keep(row, {"error": "network"}, False)).endswith("no answer (network)")
    E.report([good, bad])
    out = capsys.readouterr().out
    assert "2 answers;  understood 2;  nothing wrong left in 1" in out and "left: still wrong" in out
