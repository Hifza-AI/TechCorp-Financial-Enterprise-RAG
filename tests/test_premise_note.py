"""A question that claims a loss, when [D1] shows a profit, gets that fact first (docs/ISSUES.md I19)."""
import answer as A


def d1(*rows):
    return [{"tag": "S1", "text": "passage"},
            {"tag": "D1", "text": "data", "rows": [{"company": c, "fiscal_year": y, "metric": "net_income", "value": v}
                                                   for c, y, v in rows]}]


MSFT = d1(("Microsoft", 2023, 72_361e6), ("Microsoft", 2024, 88_136e6))


def test_not_stated_is_replaced_by_the_profit():
    out = A.premise_note("Why did Microsoft post a loss in 2024?", A.NOT_STATED, MSFT)
    assert out == "Microsoft did not report a loss in fiscal 2024: its net income was $88.14 billion [D1]."


def test_the_note_comes_before_other_text():
    out = A.premise_note("Why did Microsoft post a loss in 2024?", "Cloud revenue grew [S1].", MSFT)
    assert out.startswith("Microsoft did not report a loss") and out.endswith("Cloud revenue grew [S1].")


def test_an_answer_that_already_gives_the_figure_is_unchanged():
    text = "Microsoft did not post a loss; net income was $88.14 billion [D1]."
    assert A.premise_note("Why did Microsoft post a loss in 2024?", text, MSFT) == text


def test_a_real_loss_gets_no_note():
    src = d1(("Boeing", 2020, -11_941e6))
    assert A.premise_note("Why did Boeing report a net loss in 2020?", A.NOT_STATED, src) == A.NOT_STATED


def test_roman_urdu_claim_and_latest_year_without_a_year_in_the_question():
    out = A.premise_note("mughy Costco ki net loss batao recent year ka", A.NOT_STATED,
                         d1(("Costco", 2024, 7_367e6), ("Costco", 2025, 8_099e6)))
    assert "Costco did not report a loss in fiscal 2025" in out


def test_a_question_about_possible_harm_is_not_a_loss_claim():
    q = "Agar log Facebook aur Instagram kam use karein to Meta ko kya nuqsan hoga? 2024"
    assert A.premise_note(q, A.NOT_STATED, d1(("Meta", 2024, 62_360e6))) == A.NOT_STATED


def test_no_d1_means_no_change():
    assert A.premise_note("Why did Microsoft post a loss in 2024?", A.NOT_STATED, [{"tag": "S1"}]) == A.NOT_STATED
