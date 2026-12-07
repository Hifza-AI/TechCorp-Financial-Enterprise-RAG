"""A figure stated for one fiscal year but taken from another year in [D1] is corrected (docs/ISSUES.md I12)."""
import answer as A

D1_TEXT = """Structured financial data from the project database.
Parker Hannifin -- Capital expenditures
  FY2017: $203.75 million (= 203,748,000 USD) -- matches SEC XBRL
  FY2018: $247.67 million (= 247,667,000 USD) -- matches SEC XBRL
ServiceNow -- Capital expenditures
  FY2017: $150.51 million (= 150,510,000 USD) -- matches SEC XBRL
  FY2018: $224.46 million (= 224,462,000 USD) -- matches SEC XBRL
Difference FY2017 Capital expenditures: Parker Hannifin is higher than ServiceNow by $53.24 million (+35.4%)
Difference FY2018 Capital expenditures: Parker Hannifin is higher than ServiceNow by $23.20 million (+10.3%)"""


def row(company, year, value, metric="capex"):
    return {"company": company, "fiscal_year": year, "metric": metric, "value": value}


def d1(*rows, text=D1_TEXT):
    return [{"tag": "S1", "text": "passage"}, {"tag": "D1", "text": text, "rows": list(rows)}]


PH_SN = d1(row("Parker Hannifin", 2017, 203_748_000), row("Parker Hannifin", 2018, 247_667_000),
           row("ServiceNow", 2017, 150_510_000), row("ServiceNow", 2018, 224_462_000))

# Held-out H59, as the model wrote it.
H59 = """**ServiceNow - FY2018 Capital expenditures**: $224.46 million (= 224,462,000 USD)[D1]
**Parker Hannifin - FY2018 Capital expenditures**: $203.67 million (= 203,748,000 USD)[D1]

| Company | FY2018 Capital expenditures |
|---------|-----------------------------|
| Parker Hannifin | $203.67 million |
| ServiceNow | $224.46 million |

**Difference** - Parker Hannifin's FY2018 capital expenditures were $23.20 million lower than ServiceNow's[D1]."""


def test_h59_comparison_is_rebuilt_from_d1():
    out = A.clean_answer(H59, PH_SN)
    assert "$203.67 million" not in out and "lower" not in out
    assert "**Parker Hannifin** - FY2018" in out and "$247.67 million [D1]" in out
    assert "$224.46 million [D1]" in out
    assert "Parker Hannifin is higher than ServiceNow by $23.20 million (+10.3%) in FY2018 [D1]." in out
    assert out.index("Parker Hannifin**") < out.index("ServiceNow**")         # larger value first
    assert "wrong fiscal year was corrected" in out


def test_a_correct_comparison_is_left_alone():
    good = H59.replace("$203.67 million", "$247.67 million").replace("lower", "higher")
    assert A.clean_answer(good, PH_SN) == good


def test_single_company_figure_is_replaced_in_its_line_only():
    srcs = d1(row("Parker Hannifin", 2017, 203_748_000), row("Parker Hannifin", 2018, 247_667_000))
    text = ("Parker Hannifin's FY2018 capital expenditures were $203.75 million [D1].\n"
            "Parker Hannifin's FY2017 capital expenditures were $203.75 million [D1].")
    out = A.clean_answer(text, srcs)
    first, second = out.split("\n")[:2]
    assert "$247.67 million" in first and "$203.75 million" in second
    assert out.endswith("_Checked against [D1]: a figure given for the wrong fiscal year was corrected._")


def test_a_line_about_the_prior_year_is_not_touched():
    srcs = d1(row("Parker Hannifin", 2017, 203_748_000), row("Parker Hannifin", 2018, 247_667_000))
    for text in ("Parker Hannifin's FY2018 capital expenditures rose from $203.75 million [D1].",
                 "Parker Hannifin's FY2018 capital expenditures compared with $203.75 million a year earlier [D1].",
                 "Parker Hannifin spent $203.75 million in FY2018, up 21.6% [D1]."):
        assert A.clean_answer(text, srcs) == text


def test_lines_with_two_years_or_two_companies_are_not_judged():
    text = ("Parker Hannifin: $203.75 million in FY2017 and $247.67 million in FY2018 [D1].\n"
            "In FY2018 ServiceNow spent $224.46 million and Parker Hannifin $203.75 million [D1].")
    assert A.clean_answer(text, PH_SN) == text


def test_a_value_of_another_metric_in_the_same_year_is_not_a_slip():
    srcs = d1(row("Parker Hannifin", 2018, 247_667_000), row("Parker Hannifin", 2017, 1_000_000_000),
              row("Parker Hannifin", 2018, 1_000_000_000, metric="cash"))
    text = "Parker Hannifin held $1.00 billion of cash in FY2018 [D1]."
    assert A.clean_answer(text, srcs) == text


def test_no_d1_means_no_change():
    assert A.clean_answer(H59, [{"tag": "S1", "text": "passage"}]) == H59
