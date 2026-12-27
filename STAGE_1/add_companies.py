"""
add_companies.py  -  brings every sector up to at least 10 companies (Sir's benchmark): 60 more companies, the
last 10 annual reports (10-K) of each, downloaded straight from the SEC and saved as PDFs in the same place and
with the same names as the first 500, so the existing pipeline reads them without any change.

How it finds the reports: SEC "submissions" API (data.sec.gov/submissions/CIK##########.json) lists every filing
of a company. We keep the original 10-K forms (not amendments), label each by the year its fiscal year ENDS (the
same rule as the first 500: Dell's year to 30 Jan 2026 is 2026), and take the 10 most recent up to FY2026.
Each report's main HTML document is rendered to PDF with a headless browser (Playwright), like sec_downloader.py.

Commands (repo root; SEC_USER_AGENT must be in .env):
    python STAGE_1/add_companies.py check                    which 10 years each company will get (no download)
    python STAGE_1/add_companies.py download --limit 2       the first 2 companies (a test)
    python STAGE_1/add_companies.py download                 all 60 (existing PDFs are skipped, so it resumes)
    python STAGE_1/add_companies.py download --company Visa  one company

PDFs go to  STAGE_1/data/pdfs/<Company>/<Company>_<year>_10K.pdf
"""
import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path

import xbrl_db as X

HERE = Path(__file__).resolve().parent
PDF_DIR = HERE / "data" / "pdfs"
CACHE = HERE / "xbrl" / "submissions"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
OLDER_URL = "https://data.sec.gov/submissions/{name}"
DOC_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/{doc}"
INDEX_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/index.json"
# Some older 10-Ks keep MD&A and the financial statements in Exhibit 13 (the annual report to shareholders) and only
# point to it from the main document (United Technologies / RTX before 2020). Exhibit 13 is added to the same PDF.
EX13 = re.compile(r"ex(?:h|hibit)?[-_ ]?13(?![0-9])", re.I)
YEARS = 10
LAST_YEAR = 2026

# (folder / company name as it will appear in answers, ticker, sector)
NEW_COMPANIES = [
    # Retail & E-commerce: 5 -> 10
    ("Target", "TGT", "Retail & E-commerce"), ("Lowes", "LOW", "Retail & E-commerce"),
    ("TJX Companies", "TJX", "Retail & E-commerce"), ("Best Buy", "BBY", "Retail & E-commerce"),
    ("Dollar General", "DG", "Retail & E-commerce"),
    # Aerospace & Defense: 4 -> 10
    ("General Dynamics", "GD", "Aerospace & Defense"), ("RTX", "RTX", "Aerospace & Defense"),
    ("L3Harris", "LHX", "Aerospace & Defense"), ("Textron", "TXT", "Aerospace & Defense"),
    ("Huntington Ingalls", "HII", "Aerospace & Defense"), ("TransDigm", "TDG", "Aerospace & Defense"),
    # Consumer Goods: 3 -> 10 (Coca-Cola and PepsiCo also cover beverage questions)
    ("Procter & Gamble", "PG", "Consumer Goods"), ("Coca-Cola", "KO", "Consumer Goods"),
    ("PepsiCo", "PEP", "Consumer Goods"), ("Clorox", "CLX", "Consumer Goods"),
    ("Church & Dwight", "CHD", "Consumer Goods"), ("Estee Lauder", "EL", "Consumer Goods"),
    ("Hershey", "HSY", "Consumer Goods"),
    # Payments & Fintech: 2 -> 10
    ("Visa", "V", "Payments & Fintech"), ("Mastercard", "MA", "Payments & Fintech"),
    ("American Express", "AXP", "Payments & Fintech"), ("Fiserv", "FISV", "Payments & Fintech"),
    ("Fidelity National Information Services", "FIS", "Payments & Fintech"),
    ("Global Payments", "GPN", "Payments & Fintech"), ("Jack Henry", "JKHY", "Payments & Fintech"),
    ("Western Union", "WU", "Payments & Fintech"),
    # Restaurants: 2 -> 10
    ("McDonalds", "MCD", "Restaurants"), ("Yum Brands", "YUM", "Restaurants"),
    ("Darden Restaurants", "DRI", "Restaurants"), ("Dominos Pizza", "DPZ", "Restaurants"),
    ("Wendys", "WEN", "Restaurants"), ("Texas Roadhouse", "TXRH", "Restaurants"),
    ("Papa Johns", "PZZA", "Restaurants"), ("Cracker Barrel", "CBRL", "Restaurants"),
    # Transportation: 2 -> 10
    ("Delta Air Lines", "DAL", "Transportation"), ("United Airlines", "UAL", "Transportation"),
    ("FedEx", "FDX", "Transportation"), ("United Parcel Service", "UPS", "Transportation"),
    ("CSX", "CSX", "Transportation"), ("Norfolk Southern", "NSC", "Transportation"),
    ("JB Hunt", "JBHT", "Transportation"), ("Old Dominion Freight Line", "ODFL", "Transportation"),
    # Energy: 1 -> 10 (oil and gas, refining, oilfield services, and electric power)
    ("Exxon Mobil", "XOM", "Energy"), ("ConocoPhillips", "COP", "Energy"), ("EOG Resources", "EOG", "Energy"),
    ("Schlumberger", "SLB", "Energy"), ("Occidental Petroleum", "OXY", "Energy"),
    ("Marathon Petroleum", "MPC", "Energy"), ("Valero Energy", "VLO", "Energy"),
    ("NextEra Energy", "NEE", "Energy"), ("Duke Energy", "DUK", "Energy"),
    # Media & Entertainment: 1 -> 10 (studios, cable, games, live events, advertising, news)
    ("Walt Disney", "DIS", "Media & Entertainment"), ("Comcast", "CMCSA", "Media & Entertainment"),
    ("Warner Bros Discovery", "WBD", "Media & Entertainment"), ("Charter Communications", "CHTR", "Media & Entertainment"),
    ("Electronic Arts", "EA", "Media & Entertainment"), ("Take-Two Interactive", "TTWO", "Media & Entertainment"),
    ("Live Nation", "LYV", "Media & Entertainment"), ("Omnicom", "OMC", "Media & Entertainment"),
    ("New York Times", "NYT", "Media & Entertainment"),
]
# Companies whose reports sit under more than one SEC number (CIK), or that left the ticker list (taken private /
# bought): their CIKs are given here, old ones first. Disney made a new parent company in 2019 (Fox deal);
# ExxonMobil has a new CIK next to the old one; EA and Warner Bros Discovery are no longer in the ticker list.
CIKS = {"DIS": [1001039, 1744489], "XOM": [34088, 2115436], "EA": [712515], "WBD": [1437107]}


# ---------- choosing the filings ----------

def ten_k_rows(sub, cik=None):
    """Every original 10-K in a submissions JSON block -> [(report_date, accession, primary_document, cik)]."""
    cols = sub or {}
    out = []
    for form, rdate, accn, doc in zip(cols.get("form", []), cols.get("reportDate", []),
                                      cols.get("accessionNumber", []), cols.get("primaryDocument", [])):
        if form == "10-K" and rdate and doc:
            out.append((rdate, accn, doc, cik))
    return out


def fiscal_label(report_date):
    """The year a fiscal year ends. A 52/53-week year that ends in the first days of January belongs to the year
    before (Domino's year to 1 Jan 2017 is 2016; otherwise 2016 and 2017 would both be labelled 2017 and one is
    lost). Late-January year ends (Dell, Walmart, Nvidia) keep their own year, as in the first 500 filings."""
    y, m, d = int(report_date[:4]), int(report_date[5:7]), int(report_date[8:10])
    return y - 1 if m == 1 and d <= 10 else y


def pick_years(rows, years=YEARS, last=LAST_YEAR):
    """{fiscal-year label: (accession, document)} for the most recent `years` labels up to `last`.
    Label = year the fiscal year ends. Two 10-Ks for one label (a changed year end): the later one wins."""
    by_year = {}
    for rdate, accn, doc, *cik in sorted(rows, key=lambda r: r[:3]):
        y = fiscal_label(rdate)
        if y <= last:
            by_year[y] = (accn, doc, cik[0] if cik else None)
    keep = sorted(by_year)[-years:]
    return {y: by_year[y] for y in keep}


def doc_url(cik, accn, doc):
    return DOC_URL.format(cik=int(cik), accn=accn.replace("-", ""), doc=doc)


# Clorox keeps MD&A and the financial statements in Exhibit 99 of its 10-K (only for the companies listed here,
# since Exhibit 99 is something else in most filings).
EX99 = re.compile(r"ex(?:h|hibit)?[-_ ]?99[-_.]?1(?![0-9])", re.I)     # 99.1, never 99.2 (Clorox's reconciliation)
EX99_COMPANIES = {"Clorox"}


def exhibit13(index_json, company=None):
    """The annual-report exhibit (Exhibit 13; Exhibit 99 for EX99_COMPANIES) in a filing's index.json, or None."""
    items = (index_json or {}).get("directory", {}).get("item", [])
    names = [i.get("name", "") for i in items if str(i.get("name", "")).lower().endswith((".htm", ".html"))]
    hits = [n for n in names if EX13.search(n)]
    if not hits and company in EX99_COMPANIES:
        hits = [n for n in names if EX99.search(n)]
    return hits[0] if hits else None


def exhibits_by_type(index_html, company=None):
    """Annual-report exhibits found by their TYPE in the filing's index page ("...-index.htm"), for filings whose
    file names do not say "ex13" / "ex99": United Technologies FY2019 files its Exhibit 13 as "utx-20191231.htm",
    Clorox FY2020+ its Exhibit 99.1 (MD&A and financial statements) as "clx-20220630_d2.htm".
    Exhibit 13 for every company; Exhibit 99.1 only for EX99_COMPANIES. -> list of file names."""
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", index_html or "", re.S | re.I):
        cells = [re.sub(r"<[^>]+>", " ", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S | re.I)]
        link = re.search(r'href="[^"]*?([^"/=]+\.html?)"', row, re.I)
        if len(cells) < 4 or not link:
            continue
        typ = re.sub(r"\s+", "", cells[3]).upper()
        if typ.startswith("EX-13") or (company in EX99_COMPANIES and typ == "EX-99.1"):
            out.append(link.group(1))
    return out


def accession_index_url(base):
    """'.../data/21076/000002107622000026' -> '.../000002107622000026/0000021076-22-000026-index.htm'"""
    acc = base.rstrip("/").rsplit("/", 1)[-1]
    return f"{base}/{acc[:10]}-{acc[10:12]}-{acc[12:]}-index.htm"


def safe(name):
    return re.sub(r"[^\w .&-]", "_", name).strip()


def pdf_path(company, year):
    return PDF_DIR / safe(company) / f"{safe(company)}_{year}_10K.pdf"


# ---------- SEC ----------

def submissions(cik, ua):
    """All 10-K rows of a company, including the older pages the API keeps in separate files."""
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"CIK{cik:010d}.json"
    if not path.exists():
        data = X.get(SUBMISSIONS_URL.format(cik=cik), ua)
        if not data:
            return []
        path.write_bytes(data)
        time.sleep(0.3)
    info = json.loads(path.read_text(encoding="utf-8"))
    rows = ten_k_rows(info.get("filings", {}).get("recent"), cik)
    for extra in info.get("filings", {}).get("files", []):
        if len(pick_years(rows)) >= YEARS:
            break
        p = CACHE / extra["name"]
        if not p.exists():
            data = X.get(OLDER_URL.format(name=extra["name"]), ua)
            if not data:
                continue
            p.write_bytes(data)
            time.sleep(0.3)
        rows += ten_k_rows(json.loads(p.read_text(encoding="utf-8")), cik)
    return rows


def ticker_ciks(ua):
    path = HERE / "xbrl" / "company_tickers.json"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(X.get(X.TICKERS_URL, ua))
    return {v["ticker"].upper(): int(v["cik_str"]) for v in json.loads(path.read_text()).values()}


def plan(ua, only=None):
    ciks = ticker_ciks(ua)
    out = []
    for name, ticker, sector in NEW_COMPANIES:
        if only and only.lower() not in name.lower():
            continue
        cik_list = CIKS.get(ticker) or ([ciks[ticker]] if ticker in ciks else [])
        if not cik_list:
            out.append((name, ticker, sector, None, {}))
            continue
        rows = [r for c in cik_list for r in submissions(c, ua)]
        out.append((name, ticker, sector, cik_list[-1], pick_years(rows)))
    return out


# ---------- PDF ----------

async def render_all(jobs, ua):
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        req = await p.request.new_context(extra_http_headers={"User-Agent": ua, "Accept-Encoding": "gzip, deflate"})
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        done = 0
        for i, (company, year, url) in enumerate(jobs, 1):
            out = pdf_path(company, year)
            try:
                r = await req.get(url, timeout=120_000)
                if r.status != 200:
                    print(f"[{i}/{len(jobs)}] {company} {year}: SEC status {r.status}")
                    continue
                html = await r.text()
                base = url.rsplit("/", 1)[0]
                ix = await req.get(base + "/index.json", timeout=60_000)
                extra = None
                if company not in EX99_COMPANIES:    # Clorox: the TYPE decides (its file names hide 99.1 vs 99.2)
                    extra = exhibit13(json.loads(await ix.text()), company) if ix.status == 200 else None
                extras = [extra] if extra else []
                if not extras:                       # names say nothing: look the exhibit up by its type
                    await asyncio.sleep(0.3)
                    page_ix = await req.get(accession_index_url(base), timeout=60_000)
                    if page_ix.status == 200:
                        main_doc = url.rsplit("/", 1)[-1]
                        extras = [e for e in exhibits_by_type(await page_ix.text(), company) if e != main_doc]
                for extra in extras:
                    await asyncio.sleep(0.3)
                    ex = await req.get(f"{base}/{extra}", timeout=120_000)
                    if ex.status == 200:
                        html += '<div style="page-break-before: always"></div>' + await ex.text()
                        print(f"    + annual report exhibit ({extra})")
                await page.set_content(html, wait_until="domcontentloaded", timeout=180_000)
                out.parent.mkdir(parents=True, exist_ok=True)
                await page.pdf(path=str(out), format="A4", print_background=True,
                               margin={"top": "0.3in", "bottom": "0.3in", "left": "0.3in", "right": "0.3in"})
                done += 1
                print(f"[{i}/{len(jobs)}] {company} {year}: {out.stat().st_size / 1e6:.1f} MB")
            except Exception as e:                                   # noqa: BLE001  one bad file must not stop the run
                print(f"[{i}/{len(jobs)}] {company} {year}: FAILED {str(e)[:100]}")
            await asyncio.sleep(0.3)                                 # SEC: fewer than 10 requests a second
        await browser.close()
        await req.dispose()
        return done


# ---------- commands ----------

def cmd_check(a):
    ua = X.user_agent()
    short = []
    for name, ticker, sector, cik, years in plan(ua, a.company):
        ys = sorted(years)
        have = sum(1 for y in ys if pdf_path(name, y).exists())
        span = f"FY{ys[0]}-FY{ys[-1]}" if ys else "-"
        print(f"  {name:<40} {ticker:<6} {sector:<22} {len(ys):>2} years {span:<14} already here: {have}")
        if len(ys) < YEARS:
            short.append(f"{name} ({len(ys)})")
    print(f"\n{len(NEW_COMPANIES)} companies" + (f"; fewer than {YEARS} years: {', '.join(short)}" if short else ""))


def cmd_download(a):
    ua = X.user_agent()
    rows = plan(ua, a.company)
    if a.limit:
        rows = rows[:a.limit]
    redo = set()
    if a.years:
        lo, _, hi = a.years.partition("-")
        redo = set(range(int(lo), int(hi or lo) + 1))
    jobs = [(name, y, doc_url(years[y][2] or cik, years[y][0], years[y][1])) for name, _, _, cik, years in rows
            if cik for y in sorted(years) if y in redo or not pdf_path(name, y).exists()]
    print(f"{len(jobs)} PDFs to download for {len(rows)} companies")
    t0 = time.time()
    done = asyncio.run(render_all(jobs, ua))
    print(f"\n{done} PDFs saved ({(time.time() - t0) / 60:.0f} min) -> {PDF_DIR}")


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="Add 60 companies: 10 years of 10-K PDFs each from the SEC")
    ap.add_argument("cmd", choices=["check", "download"])
    ap.add_argument("--company")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--years", help="download these years again, e.g. 2016-2019 (with --company)")
    a = ap.parse_args()
    X.load_env()
    {"check": cmd_check, "download": cmd_download}[a.cmd](a)


if __name__ == "__main__":
    main()
