"""
sectors.py  -  which sector each of our 110 companies belongs to.

Why: questions like "top 5 tech companies" or "who is losing money in transportation" need ALL companies of a
sector. Retrieval alone returns only the few passages that score highest, so it misses companies. With a sector
table, the analysis layer can take every company of the sector and rank them on SEC numbers.

Two levels:
  sector    our broad, user-facing group (Technology, Transportation, ...). Curated by hand in SECTORS below,
            because SEC industry codes are too fine for user questions (Apple and Dell have different codes).
  industry  the SEC's own industry text for the company (SIC code + description), downloaded from
            data.sec.gov/submissions. Official backing for the broad sector, and finer detail when needed.

Commands (run from the repo root):
    python STAGE_1/sectors.py fetch     SEC SIC code per company -> STAGE_1/sectors.csv  (needs SEC_USER_AGENT in .env)
    python STAGE_1/sectors.py load      STAGE_1/sectors.csv -> facts.db table company_sectors
    python STAGE_1/sectors.py show      companies per sector
"""
import argparse
import csv
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

import xbrl_db as X

HERE = Path(__file__).resolve().parent
CSV_PATH = HERE / "sectors.csv"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"

# ticker -> broad sector. Every ticker in xbrl_db.TICKERS must appear here (a test checks it).
SECTORS = {
    # Technology: hardware, chips, software, internet platforms
    "AAPL": "Technology", "MSFT": "Technology", "NVDA": "Technology", "AMD": "Technology",
    "INTC": "Technology", "DELL": "Technology", "ADBE": "Technology", "CRM": "Technology",
    "NOW": "Technology", "WDAY": "Technology", "INTU": "Technology", "PANW": "Technology",
    "GOOGL": "Technology", "GOOG": "Technology", "META": "Technology",
    # Payments and fintech
    "PYPL": "Payments & Fintech", "XYZ": "Payments & Fintech", "SQ": "Payments & Fintech",
    # Media and streaming
    "NFLX": "Media & Entertainment",
    # Retail and e-commerce
    "AMZN": "Retail & E-commerce", "EBAY": "Retail & E-commerce", "WMT": "Retail & E-commerce",
    "COST": "Retail & E-commerce", "HD": "Retail & E-commerce",
    # Consumer goods (household and apparel brands)
    "NKE": "Consumer Goods", "CL": "Consumer Goods", "KMB": "Consumer Goods",
    # Restaurants
    "SBUX": "Restaurants", "CMG": "Restaurants",
    # Aerospace and defense
    "BA": "Aerospace & Defense", "LMT": "Aerospace & Defense", "NOC": "Aerospace & Defense",
    "WWD": "Aerospace & Defense",
    # Transportation
    "UNP": "Transportation", "LUV": "Transportation",
    # Energy
    "CVX": "Energy",
    # Industrials: machinery, equipment, components
    "MMM": "Industrials", "CAT": "Industrials", "EMR": "Industrials", "ROK": "Industrials",
    "PH": "Industrials", "AME": "Industrials", "ROP": "Industrials", "CSL": "Industrials",
    "DCI": "Industrials", "FELE": "Industrials", "GGG": "Industrials", "KMT": "Industrials",
    "NDSN": "Industrials", "PNR": "Industrials", "WTS": "Industrials", "XYL": "Industrials",
}
# the 60 companies added to bring every sector to 10 (add_companies.py keeps the list)
try:
    from add_companies import NEW_COMPANIES as _NEW
    SECTORS.update({t: s for _, t, s in _NEW})
    SECTORS.setdefault("FISV", "Payments & Fintech")
except ImportError:                                   # pragma: no cover
    pass

N_COMPANIES = 110        # 50 original + 60 added (add_companies.py); tests check it against sectors.csv

# Words a user may type -> broad sector. Lower-case; matched as whole words. Roman Urdu comes in the query step.
ALIASES = {
    "Technology": ["tech", "technology", "software", "it", "semiconductor", "semiconductors", "chip", "chips",
                   "hardware", "internet", "cloud", "computer", "computers", "laptop", "laptops", "pc", "pcs",
                   "cybersecurity", "ai"],
    "Payments & Fintech": ["payments", "payment", "fintech", "financial technology", "credit card", "credit cards",
                           "cards"],
    "Media & Entertainment": ["media", "entertainment", "streaming", "gaming", "video games", "cable",
                              "ad agencies", "publishing"],
    "Retail & E-commerce": ["retail", "retailer", "retailers", "e-commerce", "ecommerce", "shopping", "stores"],
    "Consumer Goods": ["consumer goods", "consumer products", "household", "apparel", "beverage", "beverages",
                       "drinks", "soft drinks", "snacks", "cosmetics"],
    "Restaurants": ["restaurant", "restaurants", "food service", "coffee"],
    "Aerospace & Defense": ["aerospace", "defense", "defence", "aviation", "aircraft"],
    "Transportation": ["transport", "transportation", "railroad", "railway", "rail", "airline", "airlines",
                       "logistics", "shipping", "parcel", "trucking", "freight"],
    "Energy": ["energy", "oil", "gas", "oil and gas", "power sector", "power companies", "electric power",
               "power generation", "electricity", "utility", "utilities", "refining"],
    "Industrials": ["industrial", "industrials", "manufacturing", "machinery", "equipment", "electrical",
                    "electrical equipment", "pumps", "water technology"],
}

# A narrower group than a sector: "beverages" means Coca-Cola and PepsiCo, not Nike and Clorox (30 Dec 2026)
GROUPS = {
    "Beverages": (("beverage", "beverages", "drinks", "soft drinks", "cola"), ("KO", "PEP")),
    "Airlines": (("airline", "airlines"), ("DAL", "LUV", "UAL")),
    "Railroads": (("railroad", "railroads", "railway", "railways"), ("CSX", "NSC", "UNP")),
    "Computers": (("computer", "computers", "laptop", "laptops", "pc", "pcs"), ("AAPL", "DELL")),
    "Coffee": (("coffee",), ("SBUX",)),
}

SCHEMA = """
DROP TABLE IF EXISTS company_sectors;
CREATE TABLE company_sectors(company TEXT PRIMARY KEY, ticker TEXT, cik INTEGER, sector TEXT,
                             sic TEXT, industry TEXT);
CREATE INDEX ix_sector ON company_sectors(sector);
"""


def sector_for_ticker(ticker):
    return SECTORS.get((ticker or "").upper())


def all_sectors():
    return sorted(set(SECTORS.values()))


def find_sectors(text):
    """Every broad sector named in `text` (a question), in the order of ALIASES. Whole words only, so 'it' in
    'did it grow' does not count; 'it' and 'ai' count only in capitals (IT, AI)."""
    found = []
    low = (text or "").lower()
    for sector, words in ALIASES.items():
        for w in words:
            if w in ("it", "ai"):                         # common words in English / Roman Urdu ("revenue kam ai")
                hit = re.search(rf"\b{w.upper()}\b", text or "")
            else:
                hit = re.search(rf"\b{re.escape(w)}\b", low)
            if hit and sector not in found:
                found.append(sector)
                break
    return found


def find_group(text):
    """(name, tickers) when the question names ONE narrow group and no other sector word; else None."""
    low = (text or "").lower()
    has = lambda words: any(re.search(rf"\b{re.escape(w)}\b", low) for w in words)
    found = [(name, words, tickers) for name, (words, tickers) in GROUPS.items() if has(words)]
    if len(found) != 1:
        return None
    name, words, tickers = found[0]
    others = [w for ws in ALIASES.values() for w in ws if w not in words and w not in ("it", "ai")]
    return None if has(others) else (name, tickers)


def companies_in(sector, db="STAGE_1/facts.db"):
    """Company names (as in our data) of one broad sector, read from facts.db."""
    con = sqlite3.connect(db)
    try:
        rows = con.execute("SELECT company FROM company_sectors WHERE sector = ? ORDER BY company", (sector,))
        return [r[0] for r in rows]
    finally:
        con.close()


def cmd_fetch(db, xdir):
    ua = X.user_agent()
    found, missing = X.resolve(db, ua, xdir)
    cache = Path(xdir) / "submissions"
    cache.mkdir(parents=True, exist_ok=True)
    rows, unknown = [], []
    for i, (name, (ticker, cik, title)) in enumerate(sorted(found.items()), 1):
        path = cache / f"CIK{cik:010d}.json"
        if not path.exists():
            data = X.get(SUBMISSIONS_URL.format(cik=cik), ua)
            if not data:
                print(f"[{i:>2}/{len(found)}] {name:<30} no submissions file on SEC (CIK {cik})")
                continue
            path.write_bytes(data)
            time.sleep(0.3)                                   # SEC rule: fewer than 10 requests per second
        info = json.loads(path.read_text(encoding="utf-8"))
        sector = sector_for_ticker(ticker)
        if not sector:
            unknown.append(f"{name} ({ticker})")
        rows.append({"company": name, "ticker": ticker, "cik": cik, "sector": sector or "",
                     "sic": info.get("sic", ""), "industry": info.get("sicDescription", "")})
        print(f"[{i:>2}/{len(found)}] {name:<30} {ticker:<6} {sector or '??':<22} {info.get('sicDescription', '')}")
    with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["company", "ticker", "cik", "sector", "sic", "industry"])
        w.writeheader()
        w.writerows(rows)
    print(f"\n{len(rows)} companies -> {CSV_PATH}")
    if missing:
        print(f"No ticker found: {', '.join(missing)}")
    if unknown:
        print(f"No sector in SECTORS (add them): {', '.join(unknown)}")


def cmd_load(db, xdir=None):
    if not CSV_PATH.exists():
        raise SystemExit(f"{CSV_PATH} not found. First run:  python STAGE_1/sectors.py fetch")
    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    con = sqlite3.connect(db)
    con.executescript(SCHEMA)
    con.executemany("INSERT INTO company_sectors VALUES (?,?,?,?,?,?)",
                    [(r["company"], r["ticker"], int(r["cik"]), r["sector"], r["sic"], r["industry"]) for r in rows])
    con.commit()
    con.close()
    print(f"{len(rows)} companies -> facts.db table company_sectors")


def cmd_show(db, xdir=None):
    con = sqlite3.connect(db)
    try:
        rows = con.execute("SELECT sector, COUNT(*), GROUP_CONCAT(ticker, ', ') FROM company_sectors "
                           "GROUP BY sector ORDER BY COUNT(*) DESC, sector").fetchall()
    except sqlite3.OperationalError:
        raise SystemExit("Table company_sectors not found. First run:  python STAGE_1/sectors.py load")
    finally:
        con.close()
    for sector, n, tickers in rows:
        print(f"  {sector:<22} {n:>2}  {tickers}")
    print(f"\n{sum(r[1] for r in rows)} companies in {len(rows)} sectors")


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="Broad sector per company -> sectors.csv -> facts.db")
    ap.add_argument("cmd", choices=["fetch", "load", "show"])
    ap.add_argument("--db", default="STAGE_1/facts.db")
    ap.add_argument("--dir", default="STAGE_1/xbrl")
    a = ap.parse_args()
    X.load_env()
    if not Path(a.db).exists():
        raise SystemExit(f"Database not found: {a.db}")
    {"fetch": cmd_fetch, "load": cmd_load, "show": cmd_show}[a.cmd](a.db, a.dir)


if __name__ == "__main__":
    main()
