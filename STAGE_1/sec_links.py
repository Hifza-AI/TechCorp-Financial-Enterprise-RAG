"""
sec_links.py  -  link a figure straight to the SEC statement page that shows it, with the number highlighted.

Every EDGAR filing has a FilingSummary.xml listing its rendered reports (R2.htm, R4.htm, ...). We pick the
statement that holds the metric (income statement, balance sheet or cash flow statement) and add a text
fragment (#:~:text=8%2C099) so Chrome and Edge scroll to the number and highlight it.

    statement_url(sec_url, metric, value, fetch) -> URL or None (None: fall back to the filing viewer)
`fetch(url) -> text` is passed in, so the app can cache it and tests can fake it.
"""
import re
import urllib.parse
import xml.etree.ElementTree as ET

BALANCE = {"total_assets", "total_liabilities", "equity", "cash"}
CASH_FLOW = {"operating_cash_flow", "capex"}
PATTERNS = {
    "income": r"income|operations|earnings",
    "balance": r"balance sheet|financial position|financial condition",
    "cash_flow": r"cash flow",
}
FOLDER = re.compile(r"/Archives/edgar/data/(\d+)/(\d{18})/?$")


def viewer_url(sec_url):
    """Fallback: the filing's Interactive Data viewer (statements menu) when the statement page is not found."""
    m = FOLDER.search(sec_url or "")
    if not m:
        return sec_url or ""
    cik, d = m.group(1), m.group(2)
    return (f"https://www.sec.gov/cgi-bin/viewer?action=view&cik={cik}"
            f"&accession_number={d[:10]}-{d[10:12]}-{d[12:]}&xbrl_type=v")


def statement_kind(metric):
    return "balance" if metric in BALANCE else "cash_flow" if metric in CASH_FLOW else "income"


def pick_report(summary_xml, kind):
    """The first statement in the filing whose name fits the kind; skips parenthetical and comprehensive-income
    reports when a plain one exists. Returns the HtmlFileName (e.g. 'R4.htm') or None."""
    try:
        root = ET.fromstring(summary_xml)
    except ET.ParseError:
        return None
    found = []
    for rep in root.iter("Report"):
        name = (rep.findtext("ShortName") or rep.findtext("LongName") or "").lower()
        cat = (rep.findtext("MenuCategory") or "").lower()
        html = rep.findtext("HtmlFileName")
        if not html or (cat and cat != "statements") or "parenthetical" in name:
            continue
        if re.search(PATTERNS[kind], name):
            found.append((kind == "income" and "comprehensive" in name, html))
    found.sort(key=lambda t: t[0])                       # plain income statement before comprehensive income
    return found[0][1] if found else None


def highlight_terms(value, metric):
    """How the figure is likely printed: per share as 6.11, otherwise in thousands and in millions. Thousands
    first: the browser scrolls to the first fragment that matches, and a rounded millions figure (116) is more
    likely to match something unrelated than an exact thousands one (115,679)."""
    if value is None:
        return []
    v = abs(value)
    if metric == "eps_diluted":
        return [f"{v:.2f}"]
    return [f"{round(v / 1e3):,}", f"{round(v / 1e6):,}"]


def statement_url(sec_url, metric, value, fetch):
    m = FOLDER.search(sec_url or "")
    if not m:
        return None
    folder = sec_url.rstrip("/")
    try:
        report = pick_report(fetch(f"{folder}/FilingSummary.xml"), statement_kind(metric))
    except Exception:                                    # noqa: BLE001  (no network, SEC busy: fall back)
        return None
    if not report:
        return None
    terms = highlight_terms(value, metric)
    frag = "#:~:" + "&".join("text=" + urllib.parse.quote(t, safe="") for t in terms) if terms else ""
    return f"{folder}/{report}{frag}"