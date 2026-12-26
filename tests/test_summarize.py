"""Summaries: the right parts of a 10-K are read, long parts are split, every point gets its page numbers, broken
model replies are retried, and last year's risks mark the new ones. No network: a fake model replies."""
import json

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


def test_merge_prompt_marks_new_risks(tmp_path):
    d = tmp_path / "Woodward Inc"
    d.mkdir()
    (d / "Woodward Inc_2024_10K.json").write_text(json.dumps({"risks": [{"text": "NEW: Tariffs", "pages": []}]}))
    prior = SM.prior_risks(d, 2025)
    assert prior == ["Tariffs"]
    assert 'Start a risk\'s text with "NEW: "' in SM.merge_prompt("Woodward", 2025, [{}], prior)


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
