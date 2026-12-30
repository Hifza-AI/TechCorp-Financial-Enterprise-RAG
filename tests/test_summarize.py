"""Summaries: the right parts of a 10-K are read, long parts are split, every point gets its page numbers, broken
model replies are retried, amounts go but the event stays, and the SEC table decides rose or fell. No network: a fake model replies."""
import json
import threading

import pytest

import summarize as SM


def chunk(sec, text, pages, kind="text"):
    return {"company": "Woodward Inc", "year": 2025, "section_path": sec, "page_numbers": pages,
            "chunk_type": kind, "text": text}


@pytest.fixture
def filing(tmp_path):
    chunks = [
        chunk("PART I > Item 1. Business > Overview", "Woodward designs fuel systems for aircraft.", [4]),
        chunk("PART I > Item 1. Business > Segments", "Two segments: Aerospace and Industrial.", [5]),
        chunk("PART I > Item 1A. Risk Factors", "Supply chain disruption could hurt deliveries.", [15]),
        chunk("PART I > Item 3. Legal Proceedings", "No material legal proceedings.", [30]),
        chunk("PART II > Item 7. Management's Discussion and Analysis", "Sales rose on aftermarket demand.", [45]),
        chunk("PART II > Item 7. Management's Discussion and Analysis", "| 2025 | 3,567 |", [46], kind="table"),
        chunk("PART II > Item 8 > Note 3 Business Combinations", "Acquired a small company.", [80]),
    ]
    d = tmp_path / "chunks" / "Woodward"
    d.mkdir(parents=True)
    path = d / "Woodward Inc_2025_10K_chunks.json"
    path.write_text(json.dumps(chunks), encoding="utf-8")
    return path


def test_parts_are_found(filing):
    parts, meta = SM.passages(filing)
    assert [t for _, _, t in parts["business"]] == ["Woodward designs fuel systems for aircraft.",
                                                    "Two segments: Aerospace and Industrial."]
    assert len(parts["risks"]) == 1 and len(parts["legal"]) == 1
    assert [t for _, _, t in parts["mdna"]] == ["Sales rose on aftermarket demand."]     # tables left out
    assert meta == {"company": "Woodward Inc", "year": 2025}


def test_note_business_combinations_is_not_business():
    assert SM.part_of(chunk("PART II > Item 8 > Note 3 Business Combinations", "x", [1])) is None
    assert SM.part_of(chunk("Business > Overview", "x", [1])) == "business"
    assert SM.part_of(chunk("Item 1A. Risk Factors > Business risks", "x", [1])) == "risks"


def test_pieces_respect_budget_and_size():
    items = [(i, [i], "x" * 100) for i in range(10)]
    ps = SM.pieces(items, budget=650, piece=250)
    assert sum(len(p) for p in ps) == 6 and all(len(p) <= 2 for p in ps)


def fake_llm(replies):
    calls = []

    def llm(prompt, system):
        calls.append(prompt)
        return "fake", replies[min(len(calls) - 1, len(replies) - 1)]
    llm.calls = calls
    return llm


GOOD = json.dumps({"business": [{"text": "Makes fuel systems for aircraft.", "c": [1, 2]}],
                   "segments": [{"name": "Aerospace", "note": "Grew.", "c": [2]}],
                   "year_story": [{"text": "Sales rose on aftermarket demand.", "c": [5]}],
                   "risks": [{"text": "Supply chain disruption.", "c": [3]}]})


def test_summary_carries_pages(filing, tmp_path):
    out, s = SM.summarize_filing(filing, fake_llm([GOOD]), out_dir=tmp_path / "summaries")
    assert out.exists() and s["fiscal_year"] == 2025
    assert s["business"][0]["pages"] == [4, 5]
    assert s["segments"][0] == {"name": "Aerospace", "note": "Grew.", "pages": [5]}
    assert s["year_story"][0]["pages"] == [45]
    assert "c" not in s["risks"][0]


def test_broken_reply_is_retried(filing, tmp_path):
    llm = fake_llm(["sorry, no json", GOOD])
    SM.summarize_filing(filing, llm, out_dir=tmp_path / "summaries")
    assert len(llm.calls) >= 2


def test_reply_never_valid_raises(filing, tmp_path):
    with pytest.raises(RuntimeError):
        SM.summarize_filing(filing, fake_llm(["no json"]), out_dir=tmp_path / "summaries")


def test_load_summary(filing, tmp_path):
    SM.summarize_filing(filing, fake_llm([GOOD]), out_dir=tmp_path / "summaries")
    assert SM.load_summary("Woodward", 2025, out_dir=tmp_path / "summaries")["company"] == "Woodward Inc"
    assert SM.load_summary("Woodward", 2019, out_dir=tmp_path / "summaries") is None


def test_curly_apostrophe_mdna():
    assert SM.part_of(chunk("Management\u2019s Discussion and Analysis", "x", [1])) == "mdna"


def test_badly_labelled_filing_gets_parts_from_lower_headings(tmp_path):
    # McDonald's-style: the heading detector put the whole report under RISK FACTORS
    chunks = ([chunk("RISK FACTORS > Competition", "x", [3])] * 3 +
              [chunk("RISK FACTORS > Human capital management", "x", [4])] * 3 +
              [chunk("RISK FACTORS > STRATEGY AND BRAND", "x", [10])] * 6 +
              [chunk("RISK FACTORS > Results of operations", "x", [20])] * 4 +
              [chunk("RISK FACTORS > Liquidity and capital resources", "x", [22])] * 3 +
              [chunk("RISK FACTORS > Notes to Consolidated Financial Statements", "x", [40])] * 9)
    p = tmp_path / "McDonalds_2020_10K_chunks.json"
    p.write_text(json.dumps(chunks), encoding="utf-8")
    parts, _ = SM.passages(p)
    assert len(parts["business"]) == 6 and len(parts["mdna"]) == 7
    assert all(pg != [40] for _, pg, _ in parts["business"] + parts["mdna"])     # notes never become MD&A


def test_ids_written_as_strings_are_read():
    s = SM.parse('{"business": [{"text": "Makes valves.", "c": ["C12", "14"]}], '
                 '"segments": [{"name": "Aero", "note": "Grew.", "c": "C3"}]}')
    assert s.business[0].c == [12, 14] and s.segments[0].c == [3]


def test_small_shape_slips_are_accepted():
    s = SM.parse('```json\n{"business": "Makes valves.", "risks": ["Supply chain.", {"text": "Debt.", "c": [2]}], '
                 '"segments": ["Aerospace"]}\n```')
    assert s.business[0].text == "Makes valves." and s.business[0].c == []
    assert [r.text for r in s.risks] == ["Supply chain.", "Debt."]
    assert s.segments[0].name == "Aerospace"


def test_failure_says_what_came_back_and_saves_it(filing, tmp_path, monkeypatch):
    monkeypatch.setattr(SM, "LOGS", tmp_path / "logs")
    with pytest.raises(RuntimeError) as e:
        SM.summarize_filing(filing, fake_llm(["I cannot help with that."]), out_dir=tmp_path / "summaries")
    msg = str(e.value)
    assert "model: fake" in msg and "reply length: 24" in msg
    saved = list((tmp_path / "logs").glob("summary_fail_*.txt"))
    assert saved and "I cannot help" in saved[0].read_text(encoding="utf-8")


def test_empty_reply_is_named(filing, tmp_path, monkeypatch):
    monkeypatch.setattr(SM, "LOGS", tmp_path / "logs")
    with pytest.raises(RuntimeError, match="EMPTY reply"):
        SM.summarize_filing(filing, fake_llm([""]), out_dir=tmp_path / "summaries")


def test_what_still_has_an_amount_is_removed():
    res = {"capital": [{"text": "Repurchased $172,857 of common stock.", "pages": [54]},
                       {"text": "Notes were repaid early; total debt was $702 M.", "pages": [53]},
                       {"text": "Raised \u20ac250 million; no borrowings were outstanding.", "pages": [53]},
                       {"text": "Declared a 6% higher dividend.", "pages": [53]}],
           "segments": [{"name": "Aero", "note": "Makes valves in the U.S. for jets. Capex was $12.5 million.", "pages": [5]}],
           "year_story": [{"text": "Sales rose on repairs; prices added 14%.", "pages": [9]}]}
    gone = SM.remove_amounts(res)
    # the second half of a sentence whose first half is gone cannot be placed by a reader: all of it goes
    assert [p["text"] for p in res["capital"]] == ["Notes were repaid early.", "Declared a 6% higher dividend."]
    assert res["segments"][0]["note"] == "Makes valves in the U.S. for jets."
    assert [p["text"] for p in res["year_story"]] == ["Sales rose on repairs."]
    assert len(gone) == 6 and any("$702 M" in g for g in gone)


def test_an_event_stays_without_its_amount():
    res = {"events": [{"text": "Entered a definitive agreement to acquire Figma for roughly $20 billion, half cash and half stock.", "pages": [66]},
                      {"text": "Acquired Workfront for about $1.52 billion.", "pages": [61]}, {"text": "Launched a new app.", "pages": [8]}],
           "capital": [{"text": "Repurchased $3.3 billion of common stock.", "pages": [70]}],
           "year_story": [{"text": "Net income fell 8% as a tax benefit ended.", "pages": [54]}]}
    reply = ("1. Net income fell as a tax benefit ended.\n2. Entered a definitive agreement to acquire Figma, half cash and half stock.\n"
             "3. Acquired Workfront in December 2021 for growth.\n4. Repurchased billions of dollars of $3 stock.")
    llm = fake_llm([reply])
    SM.rewrite_amounts(res, llm, SM.Usage())
    assert "Launched a new app" not in llm.calls[0] and llm.calls[0].count("\n") == 3
    gone = SM.remove_amounts(res)
    # a year that the old sentence did not have, or an amount that is still there: the new sentence is not taken
    assert [p["text"] for p in res["events"]] == ["Entered a definitive agreement to acquire Figma, half cash and half stock.", "Launched a new app."]
    assert res["year_story"][0]["text"] == "Net income fell as a tax benefit ended." and res["capital"] == []
    assert gone == ["events: Acquired Workfront for about $1.52 billion.", "capital: Repurchased $3.3 billion of common stock."]


def test_the_sec_table_decides_rose_or_fell():
    # 3M 2019 and Amazon 2019, as the first summaries told them
    down, up = {"revenue": (32136, 32765), "net_income": (4570, 5349)}, {"operating_income": (14541, 12421), "revenue": (280522, 232887)}
    assert SM.contradicts("Net sales grew modestly 0.6% YoY, driven mainly by selling-price increases.", down) == "revenue"
    assert SM.contradicts("Operating cash flow improved thanks to higher net income.", down) == "net_income"
    assert SM.contradicts("Operating income fell in North America and overall.", up) == "operating_income"
    for fine in ("Net sales grew on Prime.", "Operating income rose on AWS.", "Sales of respirators fell.", "International operating income fell.",
                 "AWS sales fell.", "Higher shipping costs were offset by growth."):
        assert SM.contradicts(fine, up) is None, fine
    res = {"year_story": [{"text": "Net sales grew on higher prices.", "pages": [41]}, {"text": "Raw materials cost more.", "pages": [11]}]}
    gone = SM.against_sec(res, down)
    assert len(res["year_story"]) == 1 and gone[0].endswith("<< the SEC table: sales / revenue fell")


def test_changes_come_from_two_years_of_the_same_company():
    sec = {"woodwardinc": {2024: {"revenue": 3324, "net_income": 373}, 2025: {"revenue": 3567}}}
    assert SM.changes(sec, "Woodward Inc", 2025) == {"revenue": (3567, 3324)}
    assert SM.changes(sec, "Woodward Inc", 2024) == {} and SM.changes({}, "Boeing", 2025) == {}
    said = SM.facts_text({"revenue": (3567, 3324)})
    assert "sales / revenue rose" in said and "3567" not in said and SM.facts_text({}) == ""


def test_a_part_of_the_company_is_described_not_judged(filing, tmp_path):
    seg = [SM.Segment(name="Industrial", note="Serves automotive customers with tapes and adhesives; total sales fell slightly and operating margin improved."),
           SM.Segment(name="Solventum", note="Health care business; 3M kept 15% of its shares.")]
    gone = SM.describe_only(seg)
    assert seg[0].note == "Serves automotive customers with tapes and adhesives." and "15%" in seg[1].note
    assert len(gone) == 1 and gone[0].startswith("segments: Industrial: total sales fell")
    # a wrong figure in the judging half must not take the describing half with it
    said = json.dumps({"segments": [{"name": "Aerospace", "note": "Designs fuel systems for aircraft; sales rose 44%.", "c": [1]}]})
    _, s = SM.summarize_filing(filing, fake_llm([said]), out_dir=tmp_path / "summaries")
    assert s["segments"] == [{"name": "Aerospace", "note": "Designs fuel systems for aircraft.", "pages": [4]}]


def test_results_of_the_fourth_quarter_are_not_the_years(tmp_path):
    part = "PART II > Item 7. Management's Discussion and Analysis > "
    chunks = [chunk(part + h, h, [30]) for h in ("Fourth quarter of 2018 results", "Year 2018 results", "Liquidity", "Costs", "Taxes", "Prices")]
    p = tmp_path / "3M_2018_10K_chunks.json"
    p.write_text(json.dumps(chunks), encoding="utf-8")
    parts, _ = SM.passages(p)
    assert [t for _, _, t in parts["mdna"]] == ["Year 2018 results", "Liquidity", "Costs", "Taxes", "Prices"]


def with_text(filing, text):
    chunks = json.loads(filing.read_text(encoding="utf-8"))
    chunks[4]["text"] = text
    filing.write_text(json.dumps(chunks), encoding="utf-8")


def test_summary_records_removed_amounts(filing, tmp_path):
    with_text(filing, "We repurchased $172,857 of stock. Dividends rose 10%.")
    bad = json.dumps({"capital": [{"text": "Repurchased $172,857 of stock.", "c": [5]},
                                  {"text": "Dividends rose 10%.", "c": [5]}]})
    _, s = SM.summarize_filing(filing, fake_llm([bad]), out_dir=tmp_path / "summaries")
    assert [p["text"] for p in s["capital"]] == ["Dividends rose 10%."]
    assert "$172,857" in s["removed_amounts"][0] and s["removed_points"] == []


def test_points_need_the_passage_they_cite(filing, tmp_path):
    with_text(filing, "Aircraft engines sold 14% better on aftermarket demand, and 60% of customers are abroad.")
    said = json.dumps({"business": [{"text": "About 60% of customers are abroad.", "c": [5]}, {"text": "About 61% of customers are abroad.", "c": [5]},
                                    {"text": "Many customers are abroad.", "c": []}, {"text": "Workers celebrated generous Christmas bonuses.", "c": [5]}],
                       "risks": [{"text": "NEW: Supply chain disruption could hurt deliveries.", "c": [3]}]})
    _, s = SM.summarize_filing(filing, fake_llm([said]), out_dir=tmp_path / "summaries")
    assert [p["text"] for p in s["business"]] == ["About 60% of customers are abroad."]
    assert s["risks"][0]["text"] == "Supply chain disruption could hurt deliveries."                  # "NEW:" was wrong in 9 of 11 cases
    assert len(s["removed_points"]) == 3 and s["removed_points"][0].startswith("business: About 61%")


def test_page_shows_points_with_their_pages(filing, tmp_path):
    _, s = SM.summarize_filing(filing, fake_llm([GOOD]), out_dir=tmp_path / "summaries")
    s["removed_points"] = ["risks: <b>x</b>"]
    SM.make_page([s], tmp_path / "p.html")
    page = (tmp_path / "p.html").read_text(encoding="utf-8")
    assert "Woodward Inc, 10-K 2025" in page and "Sales rose on aftermarket demand. <span>p. 45</span>" in page
    assert "Taken out by Python (1)" in page and "&lt;b&gt;x" in page


def test_prompt_forbids_dollar_amounts():
    assert "Never write a dollar amount" in SM.SYSTEM and "thousands" in SM.SYSTEM


def test_page_shows_the_sec_table(tmp_path):
    s = {"company": "3M", "fiscal_year": 2019, "sec": {"revenue": [32136, 32765], "net_income": [-10, 5]}, "business": [{"text": "Makes tapes.", "pages": [5]}]}
    SM.make_page([s], tmp_path / "p.html")
    assert "sales / revenue fell 1.9%; net income fell</p>" in (tmp_path / "p.html").read_text(encoding="utf-8")


@pytest.fixture
def many(filing, tmp_path, monkeypatch):
    """Four filings, a model that answers from memory, and a chain that says whether a model is left."""
    import answer as A
    for y in (2016, 2017, 2018):
        (filing.parent / f"Woodward Inc_{y}_10K_chunks.json").write_text(filing.read_text(encoding="utf-8"), encoding="utf-8")

    class Chain:
        models, alive, says = ["or:x"], True, [GOOD]

        def current(self):
            return "or:x" if self.alive else None

        def generate(self, clients, prompt, system, log):
            r = self.says.pop(0) if len(self.says) > 1 else self.says[0]
            if isinstance(r, Exception):
                raise r
            return "or:x", r
    chain = Chain()
    chain.says = [GOOD]
    monkeypatch.setattr(SM, "CHUNKS", tmp_path / "chunks")
    monkeypatch.setattr(SM, "OUT", tmp_path / "summaries")
    monkeypatch.setattr(SM, "default_chain", lambda: (None, chain))
    monkeypatch.setattr(SM, "load_sec", dict)
    monkeypatch.setattr(threading.Event, "wait", lambda self, timeout=None, _w=threading.Event.wait: self.is_set() if timeout == 60 else _w(self, timeout))
    return A, chain


def test_run_makes_what_is_missing_or_old(many, capsys):
    SM.make_all(SM.chunk_files(), 2, 5)
    assert len(list(SM.OUT.rglob("*.json"))) == 4 and not list(SM.OUT.rglob("*.part")) and all(SM.saved(f) for f in SM.chunk_files())
    old = next(SM.OUT.rglob("*2016*.json"))
    old.write_text(old.read_text(encoding="utf-8").replace(f'"schema": {SM.SCHEMA_VERSION}', '"schema": 1'), encoding="utf-8")
    assert [SM.filing_id(f) for f in SM.chunk_files() if not SM.saved(f)] == ["Woodward Inc_2016_10K"]


def test_run_waits_when_the_model_is_away_for_a_moment(many, capsys):
    A, chain = many
    chain.says = [A.DailyQuota("sab"), A.NetworkDown("no net"), GOOD]
    SM.make_all(SM.chunk_files(), 1, 5)
    assert "failed: none" in capsys.readouterr().out and len(list(SM.OUT.rglob("*.json"))) == 4


def test_run_stops_without_credits_and_at_the_limit(many, capsys):
    A, chain = many
    chain.says, chain.alive = [A.DailyQuota("sab")], False
    SM.make_all(SM.chunk_files(), 1, 5)
    assert "out of credits" in capsys.readouterr().out and not list(SM.OUT.rglob("*.json"))
    chain.says, chain.alive = [GOOD], True
    SM.make_all(SM.chunk_files(), 1, 0)
    assert "The limit of $0 is reached" in capsys.readouterr().out
