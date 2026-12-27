"""52/53-week fiscal years that end in the first days of January get the right fiscal year (Textron, L3Harris)."""
from metrics_db import year_remap


def test_early_january_year_ends_are_shifted():
    assert year_remap({2026, 2024, 2023}, 2025) == {2026: 2025}                 # Textron FY2025
    assert year_remap({2026, 2025, 2023}, 2025) == {2026: 2025, 2025: 2024}     # L3Harris FY2025
    assert year_remap({2025, 2024, 2023}, 2025) == {}                           # normal December year end
    assert year_remap({2026, 2025, 2024}, 2025) == {}                           # retailer named by its start year
    assert year_remap({2026, 2025}, 2026) == {}                                 # Walmart: file named by end year


def test_column_dated_in_early_january_is_the_year_before():
    from metrics_db import fiscal_col
    assert fiscal_col(2026, "January 3, 2026") == 2025            # Textron / L3Harris balance sheet
    assert fiscal_col(2025, "Jan. 3, 2025") == 2024
    assert fiscal_col(2025, "2025") == 2025                       # fiscal name in the income statement
    assert fiscal_col(2026, "January 31, 2026") == 2026           # retail year end (Walmart, Target)
    assert fiscal_col(2024, "December 28, 2024") == 2024
    assert fiscal_col(None, "January 3") is None


def test_sec_says_the_year_ended_in_early_january():
    from metrics_db import sec_jan_shift
    assert sec_jan_shift({2026, 2025, 2024, 2023}, 2025, {2021, 2026}) == {2026: 2025}   # Textron FY2025
    assert sec_jan_shift({2025, 2024, 2023}, 2024, set()) == {}                         # Target: Feb 1 year end
    assert sec_jan_shift({2023, 2022}, 2023, {2023}) == {}                              # file year = top: no shift
