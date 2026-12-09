"""calc_check.py: a calculation answer is scored by its number, in the gold's unit."""
import calc_check as C


def test_same_figure_in_another_form_counts():
    assert C.has("working capital was $805.70 million [D1]", "$805.7 million")
    assert C.has("about $0.81 billion", "$805.7 million")
    assert C.has("a negative $57.91 million", "-$57.9 million")
    assert C.has("EBITDA margin was **14.8 %**", "14.8%")
    assert C.has("current ratio of 0.82 ×", "0.82")


def test_a_different_figure_does_not_count():
    assert not C.has("Not stated in the provided filings.", "54.0 days")
    assert not C.has("≈ 158.5 %", "158.4%")
    assert not C.has("fell by 3.3 percentage points", "-3.4 percentage points")
    assert not C.has("EBITDA of $11,843 million", "$11.55 billion")


def test_years_are_not_read_as_figures():
    assert not C.has("in fiscal 2023", "2.38")


def test_a_comparison_needs_both_figures():
    gold = [{"id": "C16", "answer": "2.26|2.87"}]
    assert C.score({"C16": {"answer": "Graco 2.26 times, Nordson 2.87 times"}}, gold) == {"C16": True}
    assert C.score({"C16": {"answer": "Graco 2.2 times"}}, gold) == {"C16": False}
