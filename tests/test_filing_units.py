"""Amounts that lost the filing's unit (number_cards.py, 28 Dec 2026): sources get the filing's unit, and bare
thousands are repaired."""
import answer as A


def src(comp="Ametek", year=2021, text="| Goodwill | 5,238,726 |", typ="table"):
    return {"tag": "S1", "company": comp, "company_key": comp, "year": year, "section": "Notes", "pages": [60],
            "type": typ, "text": text}


def setup(monkeypatch, units):
    monkeypatch.setattr(A, "_FILING_UNITS", units)


def test_prompt_names_the_filing_unit(monkeypatch):
    setup(monkeypatch, {("Ametek", 2021): "thousands"})
    p = A.build_prompt("What was Ametek's goodwill?", [src()])
    assert "this filing reports amounts in thousands of USD" in p and "$6,355 thousand" in p


def test_heading_unit_wins_over_filing(monkeypatch):
    setup(monkeypatch, {("Ametek", 2021): "thousands"})
    p = A.build_prompt("q", [src(text="(in millions) | Goodwill | 5,239 |")])
    assert "figures in millions of USD" in p and "this filing reports" not in p


def test_bare_thousands_repaired(monkeypatch):
    setup(monkeypatch, {("Ametek", 2021): "thousands"})
    out = A.fix_filing_units("Goodwill was **$5,238,726** in fiscal 2021[S1].", [src()])
    assert "$5,238,726 thousand ($5.24 billion)" in out


def test_big_million_from_thousands_filing(monkeypatch):
    setup(monkeypatch, {("Cracker Barrel", 2022): "thousands"})
    out = A.fix_filing_units("debt was $423,249 million [S1]", [src("Cracker Barrel", 2022)])
    assert "$423,249 thousand ($423.25 million)" in out


def test_small_thousand_from_millions_filing(monkeypatch):
    setup(monkeypatch, {("Carlisle", 2018): "millions"})
    out = A.fix_filing_units("SG&A was $625.4 thousand [S4]", [src("Carlisle", 2018)])
    assert out == "SG&A was $625.4 million [S4]"


def test_left_alone_when_units_mix_or_unknown(monkeypatch):
    setup(monkeypatch, {("Ametek", 2021): "thousands", ("Apple", 2021): "millions"})
    t = "Goodwill was $5,238,726 [S1]."
    assert A.fix_filing_units(t, [src(), src("Apple")]) == t
    assert A.fix_filing_units(t, [src("Nobody")]) == t
    assert A.fix_filing_units("$1.55 per share and $12,000 shares", [src()]) == "$1.55 per share and $12,000 shares"


def test_already_marked_amounts_untouched(monkeypatch):
    setup(monkeypatch, {("Ametek", 2021): "thousands"})
    t = "Goodwill was $5,238,726 thousand ($5.24 billion) [S1]."
    assert A.fix_filing_units(t, [src()]) == t


def test_rules_ask_for_annual_per_share():
    assert "add the quarters" in A.SYSTEM_PROMPT
