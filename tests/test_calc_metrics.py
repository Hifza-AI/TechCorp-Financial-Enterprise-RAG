"""Calculations over several SEC lines in [D1]: liquidity, turnover, days, EBITDA, averages and CAGR (I14, I16)."""
import sqlite3

import pytest

import financials_db as F


def make_db(tmp_path, rows):
    """rows: (company, fiscal_year, metric, value, prior_value)."""
    path = tmp_path / "facts.db"
    con = sqlite3.connect(path)
    con.executescript(F.SCHEMA)
    con.executemany("INSERT INTO financials (company, fiscal_year, metric, value, status, source, prior_value) "
                    "VALUES (?,?,?,?,'sec_only','sec',?)", rows)
    con.commit()
    con.close()
    return F.FinancialData(path)


def text(fd, question, companies, years):
    src = fd.source(question, companies, years)
    return src["text"] if src else ""


GRACO = [("Graco", 2022, "current_assets", 1_205_620_000, 1_000_000_000),
         ("Graco", 2022, "current_liabilities", 399_917_000, 300_000_000),
         ("Graco", 2023, "cost_of_revenue", 1_034_585_000, None),
         ("Graco", 2023, "inventory", 438_349_000, 476_790_000),
         ("Graco", 2023, "revenue", 2_195_606_000, None)]


def test_working_capital_and_current_ratio(tmp_path):
    fd = make_db(tmp_path, GRACO)
    assert "Working capital (current assets minus current liabilities), FY2022: $805.70 million" in \
        text(fd, "What was Graco's working capital at the end of 2022?", {"Graco"}, {2022})
    assert "Current ratio (current assets / current liabilities), FY2022: 3.01x" in \
        text(fd, "How liquid was Graco at the end of 2022?", {"Graco"}, {2022})


def test_inventory_turnover_uses_the_average_inventory(tmp_path):
    fd = make_db(tmp_path, GRACO)
    t = text(fd, "What was Graco's inventory turnover in 2023?", {"Graco"}, {2023})
    assert "Inventory turnover (cost of revenue / average inventory), FY2023: 2.26 times" in t


def test_days_payable_and_days_sales(tmp_path):
    fd = make_db(tmp_path, [("Donaldson", 2024, "payables", 379_400_000, 304_900_000),
                            ("Donaldson", 2024, "cost_of_revenue", 2_311_900_000, None),
                            ("Franklin Electric", 2023, "receivables", 222_418_000, 230_404_000),
                            ("Franklin Electric", 2023, "revenue", 2_065_133_000, None)])
    assert "FY2024: 54.0 days" in text(
        fd, "How many days did Donaldson take to pay its suppliers in fiscal 2024?", {"Donaldson"}, {2024})
    assert "FY2023: 40.0 days" in text(
        fd, "What were Franklin Electric's days sales outstanding in 2023?", {"Franklin Electric"}, {2023})


def test_quick_ratio_ebitda_and_fcf_conversion(tmp_path, monkeypatch):
    import analyst                                            # Intuit prints its software spending in a second line: 191 + 59
    monkeypatch.setattr(analyst, "whole_capex", lambda db, company: {2024: 250e6} if company == "Intuit" else {})
    fd = make_db(tmp_path, [
        ("Nordson", 2021, "current_assets", 1_164_838_000, None), ("Nordson", 2021, "inventory", 327_195_000, None),
        ("Nordson", 2021, "current_liabilities", 445_394_000, None),
        ("Xylem", 2023, "operating_income", 652e6, None), ("Xylem", 2023, "depreciation", 436e6, None),
        ("Xylem", 2023, "revenue", 7_364e6, None),
        ("Intuit", 2024, "operating_cash_flow", 4_884e6, None), ("Intuit", 2024, "capex", 191e6, None),
        ("Intuit", 2024, "net_income", 2_963e6, None)])
    assert "FY2021: 1.88x" in text(fd, "What was Nordson's quick ratio at the end of fiscal 2021?", {"Nordson"}, {2021})
    t = text(fd, "What was Xylem's EBITDA margin in 2023?", {"Xylem"}, {2023})
    assert "EBITDA margin" in t and "FY2023: 14.8%" in t
    assert "EBITDA (operating income + depreciation and amortization), FY2023: $1.09 billion" in \
        text(fd, "How much EBITDA did Xylem generate in 2023?", {"Xylem"}, {2023})
    assert "Free cash flow conversion" in (t := text(
        fd, "What share of its net income did Intuit convert into free cash flow in fiscal 2024?", {"Intuit"}, {2024}))
    assert "FY2024: 156.4%" in t


def test_gross_margin_without_a_gross_profit_line(tmp_path):
    fd = make_db(tmp_path, [("Caterpillar", 2023, "revenue", 67_060e6, None),
                            ("Caterpillar", 2023, "cost_of_revenue", 42_767e6, None)])
    t = text(fd, "What was Caterpillar's gross margin percentage in 2023?", {"Caterpillar"}, {2023})
    assert "Gross margin (gross profit / revenue), FY2023: 36.2%" in t and "cannot be computed" not in t


def test_average_and_cagr_over_a_range(tmp_path):
    fd = make_db(tmp_path, [("Emerson", 2022, "revenue", 19_629e6, None), ("Emerson", 2023, "revenue", 15_165e6, None),
                            ("Emerson", 2024, "revenue", 17_492e6, None),
                            ("Starbucks", 2019, "revenue", 26_508.6e6, None),
                            ("Starbucks", 2023, "revenue", 35_975.6e6, None)])
    t = text(fd, "What was Emerson's average annual revenue over fiscal 2022 to 2024?", {"Emerson"}, {2022, 2024})
    assert "Average revenue, FY2022 to FY2024 (3 years): $17.43 billion" in t
    t = text(fd, "What was Starbucks' revenue CAGR from fiscal 2019 to fiscal 2023?", {"Starbucks"}, {2019, 2023})
    assert "Compound annual growth rate (CAGR), FY2019 to FY2023 (4 years): 7.9% per year" in t


def test_average_margin_and_change_in_points(tmp_path):
    rows = []
    for y, oi, rev in ((2022, 2975.0, 15861.6), (2023, 3404.2, 19065.2), (2024, 4068.8, 19929.6)):
        rows += [("Parker Hannifin", y, "operating_income", oi * 1e6, None), ("Parker Hannifin", y, "revenue", rev * 1e6, None)]
    fd = make_db(tmp_path, rows)
    t = text(fd, "What was Parker Hannifin's average operating margin over fiscal 2022 to 2024?",
             {"Parker Hannifin"}, {2022, 2024})
    assert "average of FY2022 to FY2024 (3 years): 19.0%" in t
    t = text(fd, "By how many percentage points did Parker Hannifin's operating margin change from 2022 to 2023?",
             {"Parker Hannifin"}, {2022, 2023})
    assert "change FY2022 to FY2023: -0.9 percentage points" in t


def test_turnover_without_an_opening_balance_says_so(tmp_path):
    fd = make_db(tmp_path, [("Pentair", 2022, "cost_of_revenue", 2_757.2e6, None),
                            ("Pentair", 2022, "inventory", 790e6, None)])
    t = text(fd, "What was Pentair's inventory turnover in 2022?", {"Pentair"}, {2022})
    assert "opening balance is not in the database" in t


def test_a_ratio_question_with_why_still_gets_d1(tmp_path):
    fd = make_db(tmp_path, [("AMD", 2022, "operating_income", 1_264e6, None), ("AMD", 2022, "revenue", 23_601e6, None)])
    t = text(fd, "What was AMD's operating margin in 2022, and explain why it changed?", {"AMD"}, {2022})
    assert "Operating margin (operating income / revenue), FY2022: 5.4%" in t


@pytest.mark.parametrize("question", [
    "How does Graco manage its inventory?",
    "What are Graco's accounts payable terms with suppliers?",
    "Why did Graco's working capital policy change?",
])
def test_descriptive_questions_about_the_new_lines_get_no_d1(tmp_path, question):
    fd = make_db(tmp_path, GRACO)
    if "working capital" in question:      # a calculation word: D1 is sent, by design (I16)
        assert text(fd, question, {"Graco"}, set())
    else:
        assert text(fd, question, {"Graco"}, set()) == ""
