"""table_repair: the year of every row in a stacked table, and repaired column names. The tables are cut from real
passages of the filings named in each test."""
import table_repair as T

MCD = """The following table shows Consolidated Statement of Shareholders' Equity data for McDonalds 2022:
Columns: Retained earnings, treasury Amount, Total
Balance at December 31, 2019 -- Retained earnings: 52,930.5, Total: (8,210.3)
Net income -- Retained earnings: 4,730.5, Total: 4,730.5
Common stock cash dividends ($5.04 per share) -- Retained earnings: (3,752.9), Total: (3,752.9)
Balance at December 31, 2020 -- Retained earnings: 53,908.1, Total: (7,824.9)
Net income -- Retained earnings: 7,545.2, Total: 7,545.2
Common stock cash dividends ($5.25 per share) -- Retained earnings: (3,918.6), Total: (3,918.6)
Balance at December 31, 2021 -- Retained earnings: 57,534.7, Total: (4,601.0)
Net income -- Retained earnings: 6,177.4, Total: 6,177.4
Common stock cash dividends
($5.66 per share) -- Retained earnings: (4,168.2), Total: (4,168.2)
Balance at December 31, 2022 -- Retained earnings: 59,543.9, Total: (6,003.4)"""


def rows_of_year(text, year):
    return [r for y, _, rows in T.blocks(text) if y == year for r in rows]


def test_rows_between_balances_get_the_year_of_the_closing_balance():
    out = T.readable(MCD, 2022)
    y22 = "\n".join(rows_of_year(out, 2022))
    assert "($5.66 per share)" in y22 and "4,168.2" in y22 and "3,752.9" not in y22
    assert "($5.04 per share)" in "\n".join(rows_of_year(out, 2020))
    assert "=== YEAR ENDED December 31, 2022 (fiscal year 2022) ===" in out
    assert out.replace("=== YEAR ENDED December 31, 2020 (fiscal year 2020) ===\n", "").count("===") == 4
    # nothing but headings was added, and a second pass changes nothing
    assert "\n".join(x for x in out.split("\n") if not x.startswith("===")) == MCD
    assert T.readable(out, 2022) == out


def test_years_follow_the_one_year_rule():
    t = ("Columns: Shares, Total\nBalance at January 4, 2020 -- Shares: 1, Total: 5,518\nNet income -- Total: 309\n"
         "Dividends declared -- Total: (18)\nBalance at January 2, 2021 -- Shares: 1, Total: 5,845\n"
         "Net income -- Total: 746\nDividends declared -- Total: (18)\nBalance at January 1, 2022 -- Total: 6,815")
    out = T.readable(t, 2022)
    assert "746" in "\n".join(rows_of_year(out, 2021)) and "309" in "\n".join(rows_of_year(out, 2020))   # Textron


def test_opening_adjustments_are_not_a_year():
    t = ("Columns: Total\nBalance at December 31, 2019 -- Total: 14,629\nAdjustments to adopt credit loss guidance -- "
         "Total: (21)\nBalance at January 1, 2020 -- Total: 14,608\nProfit -- Total: 2,998\nDividends declared -- "
         "Total: (2,243)\nBalance at December 31, 2020 -- Total: 15,331")
    out = T.readable(t, 2020)
    assert "opening adjustments at January 1, 2020, not a year's activity" in out                  # Caterpillar
    assert [y for y, _, _ in T.blocks(out)] == [2020]


def test_swallowed_first_row_and_lost_heading():
    ko = """Columns: United States 6,551, International 15,248, 21,799 Total
Finished product operations -- United States 6,551: 6,459, International 15,248: 10,397, 21,799 Total: 16,856
Total -- United States 6,551: 13,010, International 15,248: 25,645, 21,799 Total: 38,655
Year Ended December 31, 2020 Concentrate operations -- United States 6,551: 5,443, International 15,248: 13,139, 21,799 Total: 18,582
Finished product operations -- United States 6,551: 5,838, International 15,248: 8,594, 21,799 Total: 14,432
Total -- United States 6,551: 11,281, International 15,248: 21,733, 21,799 Total: 33,014
Year Ended December 31, 2019 Concentrate operations -- United States 6,551: 5,252, International 15,248: 15,247, 21,799 Total: 20,499"""
    out = T.readable(ko, 2021)
    first = rows_of_year(out, 2021)[0]
    assert first.startswith("Concentrate operations") and "United States: 6,551, International: 15,248, Total: 21,799" in first
    assert "United States: 5,443" in "\n".join(rows_of_year(out, 2020))
    assert out.startswith("Columns: United States, International, Total\n")


def test_ordinary_column_names_are_left_alone():
    for head in ("Columns: 2022, 2021, 2020", "Columns: January 1, 2021 Amount, January 3, 2020 Amount",
                 "Columns: Common Stock Shares, Par Value $1, Total", "Columns: Level 1, Level 2, Level 3"):
        t = head + "\nA -- x: 1\nB -- x: 2\nC -- x: 3"
        assert T.readable(t, 2021) == t


def test_second_header_replaces_the_years():
    ea = """Columns: 2023, 2022, 2021
Domestic -- 2023: 315, 2022: 204, 2021: 299
 -- 2023: Current, 2022: Deferred, 2021: Total
Year Ended March 31, 2023 Federal -- 2023: 570, 2022: (339), 2021: 231
State -- 2023: 92, 2022: (76), 2021: 16
Year Ended March 31, 2022 Federal -- 2023: 203, 2022: (190), 2021: 13
State -- 2023: 36, 2022: (26), 2021: 10"""
    out = T.readable(ea, 2023)
    assert "Domestic -- 2023: 315, 2022: 204, 2021: 299" in out
    assert "Columns: Current, Deferred, Total" in out
    assert "Year Ended March 31, 2022 Federal -- Current: 203, Deferred: (190), Total: 13" in rows_of_year(out, 2022)
    same = "Columns: 2017, 2016\n -- 2017: Total, 2016: Total\nA -- 2017: 5, 2016: 4\nB -- 2017: 3, 2016: 2"
    assert T.readable(same, 2017) == same                                                  # "Total" only adds


WMT = """Columns: Shares, Retained Earnings, Total
 -- Shares: 3,162, Retained Earnings: 90,021, Total: 80,546
Consolidated net income -- Shares: -, Retained Earnings: 13,643, Total: 14,293
Cash dividends declared ($2.00 per share) -- Retained Earnings: (6,216), Total: (6,216)
 -- Shares: 3,048, Retained Earnings: 89,354, Total: 77,798
Consolidated net income -- Shares: -, Retained Earnings: 9,862, Total: 10,523
Cash dividends declared ($2.04 per share) -- Retained Earnings: (6,124), Total: (6,124)
 -- Shares: 2,952, Retained Earnings: 85,107, Total: 77,869
Adoption of new accounting standards on February 1, 2018 -- Retained Earnings: 2,361, Total: 1,924
Consolidated net income -- Shares: -, Retained Earnings: 6,670, Total: 7,179
Cash dividends declared ($2.08 per share) -- Retained Earnings: (6,102), Total: (6,102)
 -- Shares: 2,878, Retained Earnings: 80,785, Total: 72,496"""


def test_balances_without_dates_are_dated_by_net_income():
    out = T.readable(WMT, 2019, {2017: 13643e6, 2018: 9862e6, 2019: 6670e6, 2020: 14881e6})
    assert "($2.08 per share)" in "\n".join(rows_of_year(out, 2019))
    assert "Adoption of new accounting standards" in "\n".join(rows_of_year(out, 2019))
    assert "($2.00 per share)" in "\n".join(rows_of_year(out, 2017))
    assert T.readable(WMT, 2019) == WMT                      # no SEC figure: no guess
    assert T.readable(WMT, 2019, {2019: 5e9}) == WMT         # no match: no guess


def test_income_year_needs_one_clear_match():
    assert T.income_year("Total: 6,670", {2019: 6670e6, 2018: 9862e6}) == 2019
    assert T.income_year("Total: 3,059,798", {2019: 3059798e3}) == 2019
    assert T.income_year("Total: 6,670 and 9,862", {2019: 6670e6, 2018: 9862e6}) is None
    assert T.income_year("in 2019: 12", {2019: 12e6}) is None


def test_rows_after_the_last_balance_are_the_next_year():
    t = MCD.split("\nBalance at December 31, 2022")[0]
    out = T.readable(t, 2022)
    assert "=== FISCAL YEAR 2022 (the year after the balance at December 31, 2021) ===" in out
    assert "($5.66 per share)" in "\n".join(rows_of_year(out, 2022))


def test_several_tables_in_one_passage():
    t = "Columns: 2018, 2017\nCost -- 2018: 5, 2017: 4\nSales -- 2018: 9, 2017: 8\nTotal -- 2018: 14, 2017: 12\n" + MCD
    out = T.readable(t, 2022)
    assert out.startswith("Columns: 2018, 2017\nCost -- 2018: 5") and "4,168.2" in "\n".join(rows_of_year(out, 2022))


def test_text_and_empty_passages():
    assert T.readable("plain text", 2020) == "plain text" and T.readable("", 2020) == "" and T.readable(None) == ""
