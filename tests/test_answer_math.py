"""answer_math: sums and formulas a model writes are recomputed; a right one is never touched."""
import answer as A
import answer_math as M


def test_wrong_sum_is_corrected_everywhere():
    t = ("the dividend amounted to **$6.08 per share** (the quarterly dividends were $1.38, $1.38, $1.38 and $1.52, "
         "which sum to $6.08)[S2]")
    out, fixes = M.check(t)
    assert out == t.replace("6.08", "5.66") and fixes == ["6.08 -> 5.66"]


def test_formulas():
    assert M.check("(46,710 - 44,538) / 44,538 = 5.9%")[0].endswith("= 4.9%")
    assert M.check("4 × $0.445 = $1.68 per share")[0] == "4 × $0.445 = $1.78 per share"
    assert M.check("four quarters of $0.445 = $1.68")[0].endswith("$1.78")


def test_right_or_unclear_arithmetic_is_left_alone():
    for t in ("(46,710 - 44,538) / 44,538 = 4.9%", "$0.10, $0.10, $0.15 and $0.15, which total $0.50",
              "$1,010 million - $960 million = $50 million", "(-$1.42 / $2.52) × 100 = -56.3 %",
              "894 - 616 = 278 wells", "$3.9 billion / 15.8 million shares = $247 per share",
              "revenue in 2020 and 2021, which total $5", "= $65.40 billion ÷ (($47.53 billion + $50.71 billion) / 2)\n"
              "= $65.40 billion ÷ $49.12 billion ≈ **1.33**", "A = B", ""):
        assert M.check(t) == (t, [])


def test_clean_answer_uses_it():
    assert "$5.66 per share" in A.clean_answer("It paid $6.08 per share ($1.38, $1.38, $1.38 and $1.52, which sum to "
                                               "$6.08) [[S2]].")
    assert A.clean_answer("Pacific fell 8.8% [[S5]].") == "Pacific fell 8.8% [S5]."
