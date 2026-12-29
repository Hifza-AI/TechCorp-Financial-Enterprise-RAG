"""retriever.announced_tables: "... is as follows:" brings the table that the paragraph announces (Textron, M011)."""
import re

import answer as A

retriever = __import__("pytest").importorskip("retriever")

Q = "What were the Level 1 fair values of Textron's domestic equity securities, international equity securities and mutual funds in 2025?"
CHUNKS = {
    10: ("text", [79, 80], "The fair value of our pension plan assets by major category and valuation method is as follows:"),
    11: ("text", [80], "Debt securities are valued based on same day actual trading prices."),
    12: ("table", [80], "Non-U.S. Plan Assets\nColumns: Level 1, Level 2\nEquity securities:\nDomestic -- Level 1: 2,969\n"
                        "International -- Level 1: 1,317\nMutual funds -- Level 1: 184"),
    13: ("table", [80], "Columns: 2025, 2024\nBalance at beginning of year -- 2025: 479, 2024: 508"),
    14: ("table", [95], "Columns: Level 1\nDomestic equity securities, international, mutual funds, level"),
    15: ("table", [80], "Level Domestic International equity mutual funds of another filing")}


def fake():
    r = object.__new__(retriever.Retriever)
    r._chunk_meta = lambda g: None if g not in CHUNKS else {
        "company": "Textron", "year": 2025, "section_path": "Note 14", "chunk_type": CHUNKS[g][0],
        "page_numbers": CHUNKS[g][1], "text": CHUNKS[g][2], "file": "other" if g == 15 else "Textron_2025"}
    return r


def result(g, **kw):
    m = fake()._chunk_meta(g)
    return dict(m, company_display="Textron", gids=[g], score=0.5, **kw)


def test_the_announced_table_comes_along():
    got = fake().announced_tables(Q, [result(10)])
    assert [x["gids"] for x in got] == [[12]] and "2,969" in got[0]["text"] and got[0]["chunk_type"] == "table"


def test_nothing_when_not_announced_already_there_or_off_topic():
    assert fake().announced_tables(Q, [result(11)]) == []
    assert fake().announced_tables(Q, [result(10), result(12)]) == []
    assert fake().announced_tables("Why did Textron buy back shares in 2025?", [result(10)]) == []


def test_it_is_the_last_source_and_the_results_stay_as_they_are(monkeypatch):
    r = fake()
    r.YEAR_PATTERN, r.aliases = re.compile(r"\b(?:19|20)\d\d\b"), {}
    r.search = lambda q, top_k: {"matched": True, "results": [result(10), result(11)]}
    monkeypatch.setattr(A, "is_comparison", lambda *a: False)
    monkeypatch.setattr(A, "structured_source", lambda *a: None)
    monkeypatch.setattr(A, "sec_source", lambda *a: None)

    class NoCache:
        def get(self, k):
            return None
    prep = A.prepare(r, NoCache(), Q)
    assert [(s["tag"], s["type"]) for s in prep["entry"]["sources"]] == [("S1", "text"), ("S2", "text"), ("S3", "table")]
    assert "Domestic -- Level 1: 2,969" in prep["prompt"]
