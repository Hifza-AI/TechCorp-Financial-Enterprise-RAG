"""SEC statement links: sahi statement chunna aur number highlight (koi asli network nahi)."""
from sec_links import highlight_terms, pick_report, statement_kind, statement_url

SUMMARY = """<FilingSummary><MyReports>
<Report><ShortName>Cover Page</ShortName><MenuCategory>Cover</MenuCategory><HtmlFileName>R1.htm</HtmlFileName></Report>
<Report><ShortName>CONSOLIDATED STATEMENTS OF INCOME</ShortName><MenuCategory>Statements</MenuCategory>
  <HtmlFileName>R2.htm</HtmlFileName></Report>
<Report><ShortName>CONSOLIDATED STATEMENTS OF COMPREHENSIVE INCOME</ShortName><MenuCategory>Statements</MenuCategory>
  <HtmlFileName>R3.htm</HtmlFileName></Report>
<Report><ShortName>CONSOLIDATED BALANCE SHEETS</ShortName><MenuCategory>Statements</MenuCategory>
  <HtmlFileName>R4.htm</HtmlFileName></Report>
<Report><ShortName>CONSOLIDATED BALANCE SHEETS (Parenthetical)</ShortName><MenuCategory>Statements</MenuCategory>
  <HtmlFileName>R5.htm</HtmlFileName></Report>
<Report><ShortName>CONSOLIDATED STATEMENTS OF CASH FLOWS</ShortName><MenuCategory>Statements</MenuCategory>
  <HtmlFileName>R7.htm</HtmlFileName></Report>
<Report><ShortName>Net Income Per Share (Details)</ShortName><MenuCategory>Details</MenuCategory>
  <HtmlFileName>R40.htm</HtmlFileName></Report>
</MyReports></FilingSummary>"""
FOLDER = "https://www.sec.gov/Archives/edgar/data/909832/000090983225000101/"


def test_each_metric_goes_to_its_statement():
    assert pick_report(SUMMARY, statement_kind("net_income")) == "R2.htm"      # not comprehensive income
    assert pick_report(SUMMARY, statement_kind("total_assets")) == "R4.htm"    # not parenthetical
    assert pick_report(SUMMARY, statement_kind("capex")) == "R7.htm"
    assert pick_report("not xml", "income") is None


def test_calculation_inputs_go_to_their_statement():
    # Graco and Woodward current assets opened the income statement before these lines were listed
    for metric in ("current_assets", "current_liabilities", "inventory", "receivables", "payables"):
        assert pick_report(SUMMARY, statement_kind(metric)) == "R4.htm", metric
    assert pick_report(SUMMARY, statement_kind("depreciation")) == "R7.htm"
    assert pick_report(SUMMARY, statement_kind("cost_of_revenue")) == "R2.htm"


def test_highlight_terms():
    assert highlight_terms(8_099_000_000, "net_income") == ["8,099,000", "8,099.0", "8,099"]
    assert highlight_terms(-695_400_000, "capex") == ["695,400", "695.4", "695"]
    assert highlight_terms(6.11, "eps_diluted") == ["6.11"]


def test_millions_with_a_decimal_are_highlighted():
    # Starbucks prints net income as 928.3 (in millions); "928" alone is not matched inside "928.3"
    assert "928.3" in highlight_terms(928_300_000, "net_income")


def test_statement_url_highlights_the_number():
    url = statement_url(FOLDER, "net_income", 8_099_000_000, lambda u: SUMMARY)
    assert url == FOLDER + "R2.htm#:~:text=8%2C099%2C000&text=8%2C099.0&text=8%2C099"


def test_statement_url_falls_back_when_sec_is_unreachable():
    def down(url):
        raise OSError("no network")
    assert statement_url(FOLDER, "net_income", 1.0, down) is None
    assert statement_url("not a sec url", "net_income", 1.0, lambda u: SUMMARY) is None
