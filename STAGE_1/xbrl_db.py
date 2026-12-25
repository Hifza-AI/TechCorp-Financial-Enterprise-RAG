"""
xbrl_db.py  -  the SEC's official structured data (XBRL "companyfacts") for our 50 companies, in facts.db.

Why: to check numbers extracted from the PDFs against the SEC's official numbers (validation), and as a second,
reliable source for number questions. XBRL has no text (risk factors, MD&A...) and no page numbers -- those come
from the PDF pipeline. The two sources complement each other; neither replaces the other.

First, in .env (the SEC requires a name + email with every request, otherwise it blocks the request):
    SEC_USER_AGENT=Your Name your.email@example.com

Download:   python STAGE_1/xbrl_db.py download         (50 files -> STAGE_1/xbrl/, files already present are skipped)
Database:   python STAGE_1/xbrl_db.py load             (STAGE_1/xbrl/*.json -> facts.db table xbrl_facts)
Inspect:    python STAGE_1/xbrl_db.py companies        (which company matched which ticker / CIK)

SEC rule: fewer than 10 requests/second -- here 0.3 sec between requests.
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

# Our folder names -> ticker. (The CIK stays the same after a rename: Square -> Block, Facebook -> Meta.)
# Some companies have several tickers: the first one found in the SEC list is used.
TICKERS = {
    "3m": ["MMM"], "adobe": ["ADBE"], "amazon": ["AMZN"], "amd": ["AMD"], "advanced micro devices": ["AMD"],
    "ametek": ["AME"], "apple": ["AAPL"], "block": ["XYZ", "SQ"], "square": ["XYZ", "SQ"], "boeing": ["BA"],
    "carlisle": ["CSL"], "caterpillar": ["CAT"], "chevron": ["CVX"], "chipotle": ["CMG"],
    "colgate": ["CL"], "costco": ["COST"], "dell": ["DELL"], "donaldson": ["DCI"], "ebay": ["EBAY"],
    "emerson": ["EMR"], "franklin electric": ["FELE"], "google": ["GOOGL", "GOOG"], "alphabet": ["GOOGL", "GOOG"],
    "graco": ["GGG"], "home depot": ["HD"], "intel": ["INTC"], "intuit": ["INTU"], "kennametal": ["KMT"],
    "kimberly": ["KMB"], "lockheed": ["LMT"], "meta": ["META"], "facebook": ["META"], "microsoft": ["MSFT"],
    "netflix": ["NFLX"], "nike": ["NKE"], "nordson": ["NDSN"], "northrop": ["NOC"], "nvidia": ["NVDA"],
    "palo alto": ["PANW"], "parker": ["PH"], "paypal": ["PYPL"], "pentair": ["PNR"], "rockwell": ["ROK"],
    "roper": ["ROP"], "salesforce": ["CRM"], "servicenow": ["NOW"], "southwest": ["LUV"], "starbucks": ["SBUX"],
    "union pacific": ["UNP"], "walmart": ["WMT"], "watts": ["WTS"], "woodward": ["WWD"], "workday": ["WDAY"],
    "xylem": ["XYL"],
    # added to bring every sector to 10 companies (add_companies.py)
    "target": ["TGT"], "lowes": ["LOW"], "tjx": ["TJX"], "best buy": ["BBY"], "dollar general": ["DG"],
    "general dynamics": ["GD"], "rtx": ["RTX"], "raytheon": ["RTX"], "l3harris": ["LHX"], "textron": ["TXT"],
    "huntington ingalls": ["HII"], "transdigm": ["TDG"],
    "procter": ["PG"], "coca cola": ["KO"], "pepsico": ["PEP"], "pepsi": ["PEP"], "clorox": ["CLX"],
    "church & dwight": ["CHD"], "estee lauder": ["EL"], "hershey": ["HSY"],
    "visa": ["V"], "mastercard": ["MA"], "american express": ["AXP"], "amex": ["AXP"], "fiserv": ["FISV", "FI"],
    "fidelity national": ["FIS"], "global payments": ["GPN"], "jack henry": ["JKHY"], "western union": ["WU"],
    "mcdonalds": ["MCD"], "yum": ["YUM"], "darden": ["DRI"], "dominos": ["DPZ"], "wendys": ["WEN"],
    "texas roadhouse": ["TXRH"], "papa johns": ["PZZA"], "cracker barrel": ["CBRL"],
    "delta": ["DAL"], "united airlines": ["UAL"], "fedex": ["FDX"], "united parcel": ["UPS"], "csx": ["CSX"],
    "norfolk southern": ["NSC"], "jb hunt": ["JBHT"], "old dominion": ["ODFL"],
    "exxon": ["XOM"], "conocophillips": ["COP"], "eog": ["EOG"], "schlumberger": ["SLB"], "slb": ["SLB"],
    "occidental": ["OXY"], "marathon petroleum": ["MPC"], "valero": ["VLO"], "nextera": ["NEE"],
    "duke energy": ["DUK"],
    "walt disney": ["DIS"], "disney": ["DIS"], "comcast": ["CMCSA"], "warner bros": ["WBD"],
    "charter communications": ["CHTR"], "electronic arts": ["EA"], "take two": ["TTWO"], "live nation": ["LYV"],
    "omnicom": ["OMC"], "new york times": ["NYT"],
}

# Tickers whose companyfacts must come from a fixed CIK: no longer in the SEC ticker list (taken private / bought),
# or a new parent company whose CIK holds only recent years (ExxonMobil: the old CIK has the history).
CIK_OVERRIDE = {"EA": (712515, "ELECTRONIC ARTS INC."), "WBD": (1437107, "Warner Bros. Discovery, Inc."),
                "XOM": (34088, "EXXON MOBIL CORP")}

SCHEMA = """
DROP TABLE IF EXISTS xbrl_facts;
DROP TABLE IF EXISTS xbrl_companies;
CREATE TABLE xbrl_companies(company TEXT PRIMARY KEY, ticker TEXT, cik INTEGER, sec_name TEXT);
CREATE TABLE xbrl_facts(
    company TEXT, taxonomy TEXT, concept TEXT, label TEXT, unit TEXT, value REAL,
    start TEXT, end TEXT, fy INTEGER, fp TEXT, form TEXT, filed TEXT, accn TEXT, frame TEXT);
CREATE INDEX ix_x ON xbrl_facts(company, concept);
CREATE INDEX ix_xf ON xbrl_facts(company, form, fy);
"""


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9&]+", " ", (s or "").lower())).strip()


def load_env():
    for p in (HERE.parent / ".env", HERE / ".env"):
        if p.exists():
            for line in p.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def user_agent():
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not ua or "@" not in ua:
        raise SystemExit("The SEC requires a name + email. Add to .env:  SEC_USER_AGENT=Your Name your.email@example.com")
    return ua


def get(url, ua, tries=3):
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code in (403, 429) and k + 1 < tries:
                time.sleep(5 * (k + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if k + 1 < tries:
                time.sleep(3)
                continue
            raise
    return None


def our_companies(db):
    con = sqlite3.connect(db)
    names = [r[0] for r in con.execute("SELECT DISTINCT company FROM tables ORDER BY company")]
    con.close()
    return names


def ticker_for(name):
    n = norm(name)
    for key in sorted(TICKERS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(key)}\b", n):
            return TICKERS[key]
    return None


def resolve(db, ua, xdir):
    """Our companies -> (ticker, cik, SEC name). The SEC ticker list is downloaded once."""
    path = Path(xdir) / "company_tickers.json"
    if not path.exists():
        data = get(TICKERS_URL, ua)
        if not data:
            raise SystemExit("SEC ticker list not found.")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    sec = {v["ticker"].upper(): (int(v["cik_str"]), v["title"]) for v in json.loads(path.read_text()).values()}
    for t, (cik, title) in CIK_OVERRIDE.items():
        sec[t] = (cik, title)
    out, missing = {}, []
    for name in our_companies(db):
        hit = next(((t, *sec[t]) for t in (ticker_for(name) or []) if t in sec), None)
        if hit:
            out[name] = hit
        else:
            missing.append(name)
    return out, missing


def cmd_companies(db, ua, xdir):
    found, missing = resolve(db, ua, xdir)
    for name, (t, cik, title) in sorted(found.items()):
        print(f"  {name:<32} {t:<6} CIK {cik:<10} {title}")
    print(f"\n{len(found)} found" + (f", {len(missing)} not found: {', '.join(missing)}" if missing else ""))


def cmd_download(db, ua, xdir):
    found, missing = resolve(db, ua, xdir)
    Path(xdir).mkdir(parents=True, exist_ok=True)
    t0, n_new = time.time(), 0
    for i, (name, (t, cik, title)) in enumerate(sorted(found.items()), 1):
        out = Path(xdir) / f"{t}.json"
        if out.exists() and out.stat().st_size > 1000:
            print(f"[{i:>2}/{len(found)}] {name:<30} already present")
            continue
        data = get(FACTS_URL.format(cik=cik), ua)
        if not data:
            print(f"[{i:>2}/{len(found)}] {name:<30} no companyfacts on SEC (CIK {cik})")
            continue
        out.write_bytes(data)
        n_new += 1
        print(f"[{i:>2}/{len(found)}] {name:<30} {t:<6} {len(data) / 1e6:5.1f} MB")
        time.sleep(0.3)
    print(f"\n{n_new} nayi files ({time.time() - t0:.0f} sec) -> {Path(xdir).resolve()}")
    if missing:
        print(f"Ticker not found: {', '.join(missing)}  (add the name to TICKERS)")


def cmd_load(db, ua, xdir):
    found, missing = resolve(db, ua, xdir)
    con = sqlite3.connect(db)
    con.executescript(SCHEMA)
    t0, total, tenk = time.time(), 0, 0
    for name, (t, cik, title) in sorted(found.items()):
        path = Path(xdir) / f"{t}.json"
        if not path.exists():
            print(f"  {name}: no file (download first)")
            continue
        con.execute("INSERT INTO xbrl_companies VALUES (?,?,?,?)", (name, t, cik, title))
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = []
        for tax, concepts in (data.get("facts") or {}).items():
            for concept, body in concepts.items():
                label = body.get("label")
                for unit, items in (body.get("units") or {}).items():
                    for it in items:
                        v = it.get("val")
                        try:                                  # REAL: also very large numbers (SQLite INTEGER is only 64-bit)
                            v = float(v) if v is not None else None
                        except (TypeError, ValueError):
                            v = None
                        rows.append((name, tax, concept, label, unit, v, it.get("start"), it.get("end"),
                                     it.get("fy"), it.get("fp"), it.get("form"), it.get("filed"), it.get("accn"),
                                     it.get("frame")))
        con.executemany("INSERT INTO xbrl_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        n10 = sum(1 for r in rows if (r[10] or "").startswith("10-K"))
        total += len(rows)
        tenk += n10
        print(f"  {name:<30} {len(rows):>9,} facts  (10-K: {n10:,})")
    con.commit()
    con.close()
    print(f"\nXBRL load ({time.time() - t0:.0f} sec): {total:,} facts, from 10-Ks: {tenk:,}")


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="SEC XBRL companyfacts -> facts.db")
    ap.add_argument("cmd", choices=["companies", "download", "load"])
    ap.add_argument("--db", default="STAGE_1/facts.db")
    ap.add_argument("--dir", default="STAGE_1/xbrl")
    a = ap.parse_args()
    load_env()
    if not Path(a.db).exists():
        raise SystemExit(f"Database not found: {a.db}. First run:  python STAGE_1/facts_db.py build")
    ua = user_agent()
    {"companies": cmd_companies, "download": cmd_download, "load": cmd_load}[a.cmd](a.db, ua, a.dir)


if __name__ == "__main__":
    main()