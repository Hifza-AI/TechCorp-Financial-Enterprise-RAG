"""
financials_db.py  -  the SERVING (gold) layer of the SQL track: ONE final number per company, fiscal year and
metric, used directly by the answer layer.

Layers (medallion):
    raw       facts.db -> tables / facts       every PDF table cell (~1M rows)
    curated   facts.db -> metrics / checks     12 metrics from the PDFs + own checks     (metrics_db.py)
    external  facts.db -> xbrl_facts           the SEC's official XBRL (~1.3M facts)     (xbrl_db.py)
    check     facts.db -> validation           PDF vs SEC comparison                    (validate_xbrl.py)
    serving   facts.db -> financials           THIS FILE: reconciled to one final number

Build:   python STAGE_1/financials_db.py build
Show:    python STAGE_1/financials_db.py show Nike revenue
         python STAGE_1/financials_db.py show Apple net_income 2023
Report:  python STAGE_1/financials_db.py report

Reconciliation rule (choosing the "source of truth"):
    PDF = SEC (match)      -> the SEC number, with the PDF page as citation       status sec_verified
    PDF != SEC (mismatch)  -> the SEC number (the PDF parser picked a wrong row)   status sec_only
    SEC only (PDF missed)  -> the SEC number                                       status sec_only
    not in that filing's XBRL -> the SEC's other 10-K (next year's comparative column), same rule as above
    PDF only (not in SEC)  -> the PDF number, with its curated status             status pdf_verified /
                                                                                    pdf_unchecked / pdf_conflict
    PDF only, but 5x away from the company's SEC numbers -> pdf_suspect (never used in answers)
Every number is "as originally reported": what that year's 10-K printed (not restated).
value: in USD (EPS: USD per share).
"""
import argparse
import csv
import re
import sqlite3
import time
from pathlib import Path

from validate_xbrl import CONCEPTS, INSTANT, accession_map, d, fy_of, load_offsets, matches, pick_accn, xbrl_values

# Lines served from SEC XBRL only (the PDF curated layer has the 12 metrics above). They are not detected in
# questions on their own; they feed the calculations in RATIOS (liquidity, turnover, days, EBITDA), so a
# descriptive question about inventory or payables does not get structured data.
SEC_ONLY_CONCEPTS = {
    "cost_of_revenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"],
    "inventory": ["InventoryNet", "InventoryFinishedGoodsNetOfReserves", "InventoryFinishedGoods"],   # Nike: finished goods
    "receivables": ["AccountsReceivableNetCurrent", "ReceivablesNetCurrent"],
    "payables": ["AccountsPayableCurrent", "AccountsPayableTradeCurrent"],
    "current_assets": ["AssetsCurrent"],
    "current_liabilities": ["LiabilitiesCurrent"],
    "depreciation": ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization",
                     "DepreciationAmortizationAndAccretionNet", "Depreciation"],
}
ALL_CONCEPTS = {**CONCEPTS, **SEC_ONLY_CONCEPTS}
ALL_INSTANT = set(INSTANT) | {"inventory", "receivables", "payables", "current_assets", "current_liabilities"}

METRIC_LABELS = {
    "revenue": "Revenue", "gross_profit": "Gross profit", "operating_income": "Operating income",
    "net_income": "Net income", "eps_diluted": "Diluted EPS", "rnd": "Research and development expense",
    "total_assets": "Total assets", "total_liabilities": "Total liabilities", "equity": "Shareholders' equity",
    "cash": "Cash and cash equivalents", "operating_cash_flow": "Net cash from operating activities",
    "capex": "Capital expenditures",
    "cost_of_revenue": "Cost of revenue", "inventory": "Inventory", "receivables": "Accounts receivable",
    "payables": "Accounts payable", "current_assets": "Total current assets",
    "current_liabilities": "Total current liabilities", "depreciation": "Depreciation and amortization",
}
ALIASES = {
    "sales": "revenue", "revenues": "revenue", "net sales": "revenue", "total revenue": "revenue",
    "gross margin": "gross_profit", "operating profit": "operating_income", "net income": "net_income",
    "net earnings": "net_income", "profit": "net_income", "eps": "eps_diluted", "earnings per share": "eps_diluted",
    "r&d": "rnd", "research and development": "rnd", "assets": "total_assets", "liabilities": "total_liabilities",
    "shareholders equity": "equity", "stockholders equity": "equity", "cash and cash equivalents": "cash",
    "operating cash flow": "operating_cash_flow", "cash from operations": "operating_cash_flow",
    "capital expenditures": "capex", "capital expenditure": "capex",
}
SCALE = {"thousands": 1e3, "millions": 1e6, "billions": 1e9}
SEC_FILING = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/"
SEC_STATUSES = ("sec_verified", "sec_only")

SCHEMA = """
DROP TABLE IF EXISTS financials;
CREATE TABLE financials(
    company TEXT, fiscal_year INTEGER, metric TEXT,
    value REAL,              -- USD (EPS: USD per share)
    status TEXT,             -- sec_verified | sec_only | pdf_verified | pdf_unchecked | pdf_conflict | pdf_suspect
    source TEXT,             -- pdf+sec | sec | pdf
    file_name TEXT, page TEXT, row_label TEXT,       -- PDF citation (when the PDF number is right)
    pdf_value_text TEXT, pdf_unit TEXT,
    xbrl_concept TEXT, sec_url TEXT, note TEXT,
    accn TEXT,               -- SEC filing (accession) the number came from
    prior_value REAL,        -- prior year's number in THIS filing (restated if so) -> % change uses it
    PRIMARY KEY(company, fiscal_year, metric));
CREATE INDEX ix_fin ON financials(company, metric);
"""


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9%&]+", " ", (s or "").lower())).strip()


def sec_url(cik, accn):
    return SEC_FILING.format(cik=cik, accn=accn.replace("-", "")) if cik and accn else None


def sec_fallback(con, comp, fy, metric, off=0):
    """When validation finds no number in this year's filing: this fiscal year's number from ANY SEC 10-K
    (usually the "prior year" column of the next filing). -> (concept, value, accn) or None.
    Year rule as in validate_xbrl.pick_accn: period year = fy + off (each company's own rule)."""
    cs = ALL_CONCEPTS[metric]
    unit = "USD/shares" if metric == "eps_diluted" else "USD"
    rows = con.execute(
        f"SELECT concept, value, start, end, filed, accn FROM xbrl_facts WHERE company=? AND unit=? "
        f"AND form LIKE '10-K%' AND concept IN ({','.join('?' * len(cs))}) "
        f"AND substr(end, 1, 4) IN (?, ?)", (comp, unit, *cs, str(fy + off), str(fy + off + 1))).fetchall()
    good = []
    for concept, value, start, e, filed, accn in rows:
        e = d(e)
        if not e or fy_of(e) != fy + off:
            continue
        if metric in ALL_INSTANT:
            if start:
                continue
        else:
            st = d(start)
            if not st or not (300 <= (e - st).days <= 380):
                continue
        good.append((concept, value, e, filed or "", accn))
    if good:
        # concept preference, then the year end (period end), then the earliest filed (as reported)
        good.sort(key=lambda g: (cs.index(g[0]), -g[2].toordinal(), g[3]))
        return good[0][0], good[0][1], good[0][4], good[0][2]
    return None


TOTAL_CASH = "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"
RESTRICTED = ("RestrictedCashCurrent", "RestrictedCashNoncurrent", "RestrictedCashAndCashEquivalentsAtCarryingValue")
DERIVED_CASH = f"{TOTAL_CASH} minus restricted cash"


def derived_cash(con, comp, fy, off=0):
    """Cash & equivalents when a company does not tag it on its own. From the same 10-K and the same year-end:
        total cash incl. restricted cash  minus  the restricted parts        (Chevron 2024+)
        total cash incl. restricted cash, when no restricted part is tagged  (most companies with none)
    -> (value, accn, end, restricted_tagged) or None. The first-reported 10-K wins."""
    got = {}
    for concept, value, e, filed, accn in con.execute(
            f"SELECT concept, value, end, filed, accn FROM xbrl_facts WHERE company=? AND unit='USD' "
            f"AND form LIKE '10-K%' AND start IS NULL AND concept IN ({','.join('?' * (1 + len(RESTRICTED)))}) "
            f"AND substr(end, 1, 4) IN (?, ?)", (comp, TOTAL_CASH, *RESTRICTED, str(fy + off), str(fy + off + 1))):
        e = d(e)
        if e and fy_of(e) == fy + off:
            got.setdefault((accn, e), {}).setdefault(concept, (value, filed or ""))
    best = None
    for (accn, e), cs in got.items():
        if TOTAL_CASH not in cs:
            continue
        filed = cs[TOTAL_CASH][1]
        if best is None or filed < best[0]:
            parts = [cs[r][0] for r in RESTRICTED if r in cs]
            best = (filed, cs[TOTAL_CASH][0] - sum(parts), accn, e, bool(parts))
    return best[1:] if best and best[1] >= 0 else None


def unit_fix(value, median):
    """A PDF-only figure exactly 1,000 times off the company's own SEC figures for the same metric, so that x1000
    (or /1000) puts it within half to twice their median, was read in the wrong unit (thousands vs millions).
    -> the corrected value, or None when no such correction fits."""
    if not value or not median:
        return None
    for f in (1000.0, 0.001):
        v = value * f
        if median / 2 <= abs(v) <= median * 2:
            return v
    return None


def prior_in_filing(con, comp, accn, concept, metric, end=None):
    """The prior year's number in this same filing (accn): same concept, period ending ~1 year earlier. If the
    company changed its accounting (e.g. ASC 606) this is the restated number, so year-on-year change is right."""
    unit = "USD/shares" if metric == "eps_diluted" else "USD"
    by_end = {}
    for value, start, e in con.execute("SELECT value, start, end FROM xbrl_facts WHERE company=? AND concept=? "
                                       "AND accn=? AND unit=?", (comp, concept, accn, unit)):
        e = d(e)
        if not e:
            continue
        if metric in ALL_INSTANT:
            if start:
                continue
        else:
            st = d(start)
            if not st or not (300 <= (e - st).days <= 380):
                continue
        by_end.setdefault(e, value)
    ends = sorted(by_end, reverse=True)
    ref = end or (ends[0] if ends else None)       # end: the fallback number's own period
    for e in ends:
        if ref and 330 <= (ref - e).days <= 400:
            return by_end[e]
    return None


def filings_without_metrics(con):
    """{(company, fiscal_year): file_name} for filings whose tables were parsed but gave the curated layer no
    metric at all (Palo Alto 2023-2025). Without this, such a year had no row in financials, not even the SEC
    number. The fiscal year follows the company's own rule seen in its other files (fiscal year minus the year
    in the file name, the most common difference); a company with no curated file at all is skipped."""
    have = set(r[0] for r in con.execute("SELECT DISTINCT file_name FROM metrics"))
    shift = {}
    for comp, fy, year in con.execute(
            "SELECT DISTINCT m.company, m.fiscal_year, t.year FROM metrics m JOIN tables t "
            "ON t.file_name = m.file_name AND t.company = m.company"):
        shift.setdefault(comp, []).append(fy - year)
    out = {}
    for comp, year, fname in con.execute(
            "SELECT company, year, MIN(file_name) FROM tables GROUP BY company, file_name"):
        if fname in have or comp not in shift or year is None:
            continue
        diffs = shift[comp]
        out.setdefault((comp, year + max(set(diffs), key=diffs.count)), fname)
    return out


def build(db):
    t0 = time.time()
    con = sqlite3.connect(db)
    need = [t for t in ("metrics", "validation", "validation_missed", "xbrl_companies", "xbrl_facts")
            if not con.execute("SELECT name FROM sqlite_master WHERE name=?", (t,)).fetchone()]
    if need:
        raise SystemExit(f"Table not found: {need}. Run metrics_db.py build, xbrl_db.py load, validate_xbrl.py run.")
    con.executescript(SCHEMA)
    cik = dict(con.execute("SELECT company, cik FROM xbrl_companies"))
    # for SEC rows: that year's PDF file (document citation)
    files = {(c, fy): f for c, fy, f in con.execute(
        "SELECT company, fiscal_year, MIN(file_name) FROM metrics GROUP BY company, fiscal_year")}
    for key, fname in filings_without_metrics(con).items():     # these years get their numbers from the SEC fallback
        files.setdefault(key, fname)

    rows = {}
    own_accn = {}          # key -> the accn the number came from (prior_value comes from the same filing)
    any_accn = {}
    fb_end = {}            # fallback rows: the number's period end (in the next filing it is not the "current" period)
    fallback_n = 0
    standard_differs = 0
    acc = accession_map(con)
    offs = load_offsets(con)
    for (comp, fy, metric, our_text, our_unit, result, xv, xc, accn, status,
         fname, page, label, our_val) in con.execute(
            "SELECT v.company, v.fiscal_year, v.metric, v.our_text, v.our_unit, v.result, v.xbrl_value, "
            "v.xbrl_concept, v.xbrl_accn, v.curated_status, m.file_name, m.page, m.row_label, m.value "
            "FROM validation v JOIN metrics m USING(company, fiscal_year, metric)"):
        key = (comp, fy, metric)
        url = sec_url(cik.get(comp), accn)
        if result in ("match", "mismatch") and accn:
            own_accn[key] = any_accn[key] = accn
            # One metric = one definition: always the first (standard) concept, e.g. net income = NetIncomeLoss
            # (attributable to the company's shareholders), revenue = Revenues (total). If the PDF picked another
            # line (net sales, or net income incl. noncontrolling interest) the standard number is still served;
            # the PDF page is cited only when it matches that number.
            a = pick_accn(acc.get(comp, []), fy, offs.get(comp, 0))
            vals = xbrl_values(con, comp, a[0], a[3], metric) if a and a[0] == accn else []
            pc, pv = vals[0] if vals else (xc, xv)
            if matches(our_val, pv, metric):
                rows[key] = (pv, "sec_verified", "pdf+sec", fname, page, label, our_text, our_unit, pc, url, None)
            elif result == "match":
                standard_differs += 1
                rows[key] = (pv, "sec_only", "sec", fname, None, None, our_text, our_unit, pc, url,
                             f"PDF row was another line item ({xc}); standard {pc} used")
            else:
                rows[key] = (pv, "sec_only", "sec", fname, None, None, our_text, our_unit, pc, url,
                             "PDF parser number did not match SEC -- SEC number used")
            continue
        # no_xbrl: first look in the SEC's other filings
        fb = sec_fallback(con, comp, fy, metric, offs.get(comp, 0))
        if fb:
            fallback_n += 1
            c, v, a, e = fb
            any_accn[key] = a
            own_accn[key], fb_end[key] = a, e
            if matches(our_val, v, metric):
                rows[key] = (v, "sec_verified", "pdf+sec", fname, page, label, our_text, our_unit, c,
                             sec_url(cik.get(comp), a), "SEC number from a later filing")
            else:
                rows[key] = (v, "sec_only", "sec", fname, None, None, our_text, our_unit, c, sec_url(cik.get(comp), a),
                             "SEC number from a later filing; no PDF parser number")
            continue
        if metric == "eps_diluted":
            v = our_val
        elif our_unit in SCALE and our_val is not None:
            v = our_val * SCALE[our_unit]
        else:
            v = None
        st = {"verified": "pdf_verified", "conflict": "pdf_conflict"}.get(status, "pdf_unchecked")
        rows[key] = (v, st, "pdf", fname, page, label, our_text, our_unit, None, None,
                     None if v is not None else "unit unknown -- number not converted to dollars")

    # in the SEC data, missed by the PDF curated layer
    accn_of = {(c, fy): a for c, fy, a in con.execute(
        "SELECT company, fiscal_year, MIN(xbrl_accn) FROM validation WHERE xbrl_accn IS NOT NULL "
        "GROUP BY company, fiscal_year")}
    for comp, fy, metric, xv, xc in con.execute(
            "SELECT company, fiscal_year, metric, xbrl_value, xbrl_concept FROM validation_missed"):
        if (comp, fy, metric) not in rows and accn_of.get((comp, fy)):
            own_accn[(comp, fy, metric)] = any_accn[(comp, fy, metric)] = accn_of[(comp, fy)]
        rows.setdefault((comp, fy, metric), (xv, "sec_only", "sec", files.get((comp, fy)), None, None, None, None,
                                             xc, sec_url(cik.get(comp), accn_of.get((comp, fy))),
                                             "no row in the PDF curated layer"))
    # for each of our filing years: any metric still empty comes from the SEC's other filings
    for comp, fy in files:
        for metric in METRIC_LABELS:
            if (comp, fy, metric) in rows:
                continue
            fb = sec_fallback(con, comp, fy, metric, offs.get(comp, 0))
            if fb:
                fallback_n += 1
                c, v, a, e = fb
                any_accn[(comp, fy, metric)] = a
                own_accn[(comp, fy, metric)], fb_end[(comp, fy, metric)] = a, e
                own = pick_accn(acc.get(comp, []), fy, offs.get(comp, 0))
                where = "this year's own 10-K" if own and own[0] == a else "a later 10-K"
                rows[(comp, fy, metric)] = (v, "sec_only", "sec", files[(comp, fy)], None, None, None, None, c,
                                            sec_url(cik.get(comp), a), f"no PDF row; SEC value from {where}")

    # cash & equivalents missing or only from the PDF without an SEC check: computed from the SEC's cash total
    for comp, fy in files:
        cur = rows.get((comp, fy, "cash"))
        if cur is not None and cur[1] in ("sec_verified", "sec_only"):
            continue
        dc = derived_cash(con, comp, fy, offs.get(comp, 0))
        if not dc:
            continue
        v, a, e, parts = dc
        if (not parts and cur is not None and cur[1] == "pdf_verified" and cur[0] and v
                and not matches(cur[0], v, "cash") and 0.8 <= abs(cur[0]) / v <= 1.0):
            continue    # a little below the total = cash without the restricted part: the self-checked PDF number
            #             is kept. Far away (Hershey: thousands read as millions) -> the SEC total is used.
        fallback_n += 1
        concept = DERIVED_CASH if parts else TOTAL_CASH
        how = ("cash + restricted cash, minus restricted cash" if parts else
               "the SEC tags only cash incl. restricted cash (no restricted cash tagged)")
        if cur is not None and cur[0] is not None and matches(cur[0], v, "cash"):
            rows[(comp, fy, "cash")] = (v, "sec_verified", "pdf+sec") + cur[3:8] + (
                concept, sec_url(cik.get(comp), a), f"PDF matches the SEC: {how}")
        else:
            rows[(comp, fy, "cash")] = (v, "sec_only", "sec", files[(comp, fy)], None, None, None, None,
                                        concept, sec_url(cik.get(comp), a), f"computed from the SEC: {how}")

    for key, (value, page) in hand_checked().items():
        r = rows.get(key)
        if r and r[2] == "pdf" and r[0] and matches(r[0], value, key[2]):
            rows[key] = (r[0], "pdf_verified") + r[2:10] + (f"read by a person in the PDF, page {page}",)

    # sanity guard: a PDF-only number more than 5x away from the company's SEC numbers (same metric) -> pdf_suspect
    # (e.g. Boeing "total assets" taken from a small segment balance sheet, which passes its own checks)
    suspect = unit_fixed = 0
    sec_vals = {}
    for (comp, fy, metric), r in rows.items():
        if r[2] != "pdf" and r[0]:
            sec_vals.setdefault((comp, metric), []).append(abs(r[0]))
    for key, r in list(rows.items()):
        comp, fy, metric = key
        ref = sorted(sec_vals.get((comp, metric), []))
        if r[2] != "pdf" or not r[0] or not ref or metric == "eps_diluted":
            continue
        med = ref[len(ref) // 2]
        fixed = unit_fix(r[0], med)
        if fixed is not None:            # the PDF unit was misread (Clorox FY2026: "6,720" read as thousands)
            unit_fixed += 1
            rows[key] = (fixed, "pdf_unchecked") + r[2:10] + (
                f"unit corrected: the PDF figure was read in the wrong unit (x{fixed / r[0]:g}); "
                f"no SEC figure for this year to check it",)
            continue
        if not (med / 5 <= abs(r[0]) <= med * 5):
            suspect += 1
            rows[key] = (r[0], "pdf_suspect") + r[2:10] + (
                f"far from the company's other SEC years (around {fmt(med, metric)}) -- not used in answers",)

    # the prior year's number from the same filing's comparative column (after restatement, "same basis")
    priors = 0
    out = []
    for k, v in rows.items():
        pv = (prior_in_filing(con, k[0], own_accn[k], v[8], k[2], fb_end.get(k))
              if k in own_accn and v[8] and v[2] != "pdf" else None)
        priors += pv is not None
        out.append(k + v + (any_accn.get(k), pv))
    con.executemany("INSERT INTO financials VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", out)
    con.commit()
    con.close()
    print(f"Serving layer built ({time.time() - t0:.0f} sec): {len(rows):,} rows "
          f"(SEC fallback {fallback_n}, pdf_suspect {suspect}, unit corrected {unit_fixed}, "
          f"prior-year comparatives {priors}, "
          f"PDF row differs from the standard concept {standard_differs})")
    report(db)


# ---------------------------------------------------------------- figures checked by hand, and what a rebuild changed

HAND = Path(__file__).resolve().parent / "hand_checked.csv"
_LIKE_REVENUE = re.compile(r"^RevenueFromContract")


def hand_checked():
    """{(company, year, metric): (value, page)}: figures that a person has read in the PDF, because the SEC data lack them."""
    if not HAND.exists():
        return {}
    with open(HAND, newline="", encoding="utf-8") as f:
        return {(r["company"], int(r["fiscal_year"]), r["metric"]): (float(r["value"]), r["page"]) for r in csv.DictReader(f)}


def confirm(db, company, year, metric, printed, page):
    """A person has read `printed` (as it stands in the PDF, "21,865") on `page`. Counts only when our number from the PDF is the same."""
    con = sqlite3.connect(db)
    comp, metric = resolve_company(con, company), resolve_metric(metric)
    row = con.execute("SELECT value, status, pdf_value_text FROM financials WHERE company=? AND fiscal_year=? AND metric=?", (comp, year, metric)).fetchone()
    if not row or row[0] is None:
        raise SystemExit(f"No number for {comp} FY{year} {metric}")
    if row[1] in SEC_STATUSES:
        raise SystemExit(f"{comp} FY{year} {metric} is checked against the SEC already: {fmt(row[0], metric)}")
    if not matches(float(printed.replace(",", "").strip("$ ")), row[0], metric):
        raise SystemExit(f"Not the same: you read {printed}, our number is {fmt(row[0], metric)} (\"{row[2]}\"). Nothing was changed.")
    new = not HAND.exists()
    with open(HAND, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["company", "fiscal_year", "metric", "value", "page"])
        w.writerow([comp, year, metric, row[0], page])
    con.execute("UPDATE financials SET status='pdf_verified', note=? WHERE company=? AND fiscal_year=? AND metric=?", (f"read by a person in the PDF, page {page}", comp, year, metric))
    con.commit()
    con.close()
    print(f"{comp} FY{year} {metric}: {fmt(row[0], metric)} is confirmed (PDF page {page}) and is used in the analysis now.")


def doubts(db, since=2019):
    """Years in which we serve the SEC's "contracts with customers" although the filing prints a larger total: rent, interest or other
    revenue may be missing, as with American Express."""
    con = sqlite3.connect(db)
    out = []
    for c, y, v, concept, ours in con.execute("SELECT f.company, f.fiscal_year, f.value, f.xbrl_concept, v.our_value FROM financials f JOIN validation v USING(company, fiscal_year, metric) "
                                              "WHERE metric = 'revenue' AND fiscal_year >= ? AND f.value > 0 AND v.our_value IS NOT NULL", (since,)):
        x = next((abs(ours) * k / v for k in (1, 1e3, 1e6, 1e9) if 0.2 < abs(ours) * k / v < 5), None)
        if _LIKE_REVENUE.match(concept or "") and x and 1.02 < x:
            out.append((c, y, v, x * v))
    con.close()
    print(f"\n{len(out)} years where the filing prints a larger revenue than the SEC number we serve:")
    for c, y, v, x in sorted(out):
        print(f"  {c} FY{y}: we serve {fmt(v, 'revenue')}, the PDF row says {fmt(x, 'revenue')}")
    return out


def rebuild(db):
    """validate_xbrl run + build, and then every number that is different from before. The old table stays as financials_old
    ("undo" brings it back)."""
    import validate_xbrl as V
    con = sqlite3.connect(db)
    if con.execute("SELECT COUNT(*) FROM financials").fetchone()[0]:       # empty after a stopped build: the older copy is the good one
        con.executescript("DROP TABLE IF EXISTS financials_old; CREATE TABLE financials_old AS SELECT * FROM financials;")
    con.close()
    V.run(db)
    build(db)
    differences(db)
    doubts(db)


def differences(db):
    con = sqlite3.connect(db)
    old, new = ({(c, y, m): (v, s) for c, y, m, v, s in con.execute(f"SELECT company, fiscal_year, metric, value, status FROM {t}")}
                for t in ("financials_old", "financials"))
    con.close()
    same = lambda a, b: a == b or (a and b and None not in (a[0], b[0]) and abs(a[0] - b[0]) <= 1e-6 * max(abs(a[0]), 1) and a[1] == b[1])
    changed = [k for k in sorted(old.keys() | new.keys()) if not same(old.get(k), new.get(k))]
    print(f"\n{len(changed)} numbers are different from before (of {len(new):,}):")
    show_ = lambda r, m: "nothing" if r is None else f"{fmt(r[0], m)} [{r[1]}]"
    for k in changed[:80]:
        print(f"  {k[0]} FY{k[1]} {k[2]}: {show_(old.get(k), k[2])} -> {show_(new.get(k), k[2])}")
    return changed


def undo(db):
    con = sqlite3.connect(db)
    con.execute("DELETE FROM financials")
    con.execute("INSERT INTO financials SELECT * FROM financials_old")
    con.commit()
    con.close()
    print("The table is as it was before the last rebuild.")


def look(db, company, year, words="revenue|sales|InterestIncome|NoninterestIncome"):
    """What the SEC data and our table hold for one company and year: for a number that is missing or looks wrong."""
    con = sqlite3.connect(db)
    comp = resolve_company(con, company)
    print(f"\n{comp} FY{year}, our table:")
    for m, v, s, c, n, t, u, p, f in con.execute("SELECT metric, value, status, xbrl_concept, note, pdf_value_text, pdf_unit, page, file_name FROM financials WHERE company=? AND fiscal_year=? AND metric IN "
                                     "('revenue','net_income','total_assets')", (comp, year)):
        print(f"  {m}: {fmt(v, m)} [{s}] {c or ''} {n or ''}" + (f"  PDF: \"{t}\" {u or ''}, page {p}, {f}" if t else ""))
    print("  the SEC's yearly figures:")
    rows = con.execute("SELECT DISTINCT concept, value, start, end, accn FROM xbrl_facts WHERE company=? AND unit='USD' AND start IS NOT NULL AND substr(end,1,4) IN (?,?) "
                       "AND julianday(end) - julianday(start) BETWEEN 300 AND 380", (comp, str(year), str(year + 1))).fetchall()
    rows = [r for r in rows if re.search(words, r[0], re.I) and abs(r[1] or 0) > 1e9]
    for c, v, s, e, a in sorted(rows, key=lambda r: (r[3], -abs(r[1])))[:14]:
        print(f"  {s}..{e}  {fmt(v, 'revenue'):>18}  {c}  ({a})")
    if not rows:
        print("  none")
    con.close()


# ---------------------------------------------------------------- for the answer layer (import these)

def resolve_company(con, name):
    comps = [r[0] for r in con.execute("SELECT DISTINCT company FROM financials")]
    n = norm(name)
    hit = [c for c in comps if n == norm(c)] or [c for c in comps if n and (n in norm(c) or norm(c) in n)]
    return hit[0] if hit else None


def resolve_metric(name):
    n = norm(name)
    if n.replace(" ", "_") in METRIC_LABELS:
        return n.replace(" ", "_")
    return ALIASES.get(n)


def lookup(con, company, metric, years=None):
    """[{company, fiscal_year, metric, label, value, status, source, file_name, page, sec_url, ...}] in year
    order. Resolve company / metric first with resolve_company / resolve_metric."""
    q = "SELECT * FROM financials WHERE company=? AND metric=?"
    args = [company, metric]
    if years:
        q += f" AND fiscal_year IN ({','.join('?' * len(years))})"
        args += list(years)
    cur = con.execute(q + " ORDER BY fiscal_year", args)
    cols = [c[0] for c in cur.description]
    out = []
    for r in cur.fetchall():
        d = dict(zip(cols, r))
        d["label"] = METRIC_LABELS[metric]
        d["display"] = fmt(d["value"], metric)
        out.append(d)
    return out


def pct_text(new, base):
    """' (+7.6%)', only when both values are positive. From a loss to a profit (or back) a percent misleads
    (Watts 2016: -90.1 -> 145.0 as "+260.9%"), so there it gives a plain statement instead."""
    if base is None or base <= 0 or new < 0:
        return " (percent not meaningful: one value is negative)"
    return f" ({100 * (new - base) / base:+.1f}%)"


def fmt(v, metric):
    """USD -> parhne layak: $394.33 billion / $812.4 million / $6.13 per share."""
    if v is None:
        return "n/a"
    if metric == "eps_diluted":
        return f"${v:,.2f} per share" if v >= 0 else f"-${-v:,.2f} per share"
    sign, a = ("-" if v < 0 else ""), abs(v)
    for div, word in ((1e9, "billion"), (1e6, "million"), (1e3, "thousand")):
        if a >= div:
            return f"{sign}${a / div:,.2f} {word}"
    return f"{sign}${a:,.0f}"


# ---------------------------------------------------------------- answer layer: question -> structured source

# Metric words in a question (specific first, then general). Only for number questions ("how much", "kitna").
METRIC_PATTERNS = [
    ("eps_diluted", r"\b(?:diluted )?(?:eps|earnings per (?:diluted )?share)\b"),
    ("gross_profit", r"\bgross (?:profit|margin)\b"),
    ("operating_income", r"\b(?:operating (?:income|profit|loss)|income from operations)\b"),
    # "profit" alone = net income (not "gross profit" / "operating profit")
    # Roman Urdu (munafa / nuqsan, "loss hua") and a bare "income" that is not another income line also count.
    ("net_income", r"\b(?:net (?:income|earnings|profit|loss)|(?<!gross )(?<!operating )prof(?:its?|ir|et|ts?)|"
                   r"(?<!gross )(?<!operating )profitab\w*|bottom line|lost money|"
                   r"(?:make|makes|made|post|posts|posted|report|reports|reported|record|recorded|incur|incurred) "
                   r"an? (?:net )?loss)\b|"
                   r"\b(?:munaa?f[ae]|nuq?s(?:a|aa)n|nuksaan|nuksan)\b|\blosse?s? (?:hua|hui|huwa|tha|thi)\b|"
                   r"(?<!operating )(?<!other )(?<!interest )(?<!investment )(?<!comprehensive )(?<!before )"
                   r"(?<!pretax )(?<!pre-tax )(?<!taxable )\bincome\b(?! tax| before| from| statements?| taxes)"),
    ("rnd", r"\b(?:r ?& ?d|r and d|research and development)\b"),
    # "assets" / "liabilities" alone = total (not current, intangible, lease ...)
    ("total_assets", r"\b(?:total assets|(?<!current )(?<!intangible )(?<!net )(?<!other )(?<!tax )assets)\b"),
    ("total_liabilities", r"\b(?:total liabilities|(?<!current )(?<!contingent )(?<!lease )(?<!other )(?<!tax )"
                          r"liabilities)\b"),
    ("equity", r"\b(?:shareholders'?|stockholders'?|total|shareowners'?) equity\b|"
               r"\b(?:shareholders'?|stockholders'?|shareowners'?) deficit\b"),
    ("operating_cash_flow", r"\b(?:operating cash flows?|cash flows? (?:from|provided by) operati\w*|"
                            r"cash (?:provided|generated|from|flow from) (?:by |from )?operati\w*|"
                            r"net cash from operati\w*)\b"),
    # "cash" alone = cash and cash equivalents (not cash flow, free cash or cash dividends)
    ("cash", r"\b(?:cash and cash equivalents|cash on hand|cash balance|"
             r"(?<!free )(?<!net )cash(?! (?:flows?|from|provided|generated|used|dividends?|paid|taxes|"
             r"conversion|returned|and equivalents)))\b|\bcash and equivalents\b"),
    ("capex", r"\b(?:capital expenditures?|capex|capital spending|capital investments?|purchases? of property)\b"),
    ("revenue", r"\b(?:revenues?|revnues?|revenu|reveune|net sales|total sales|sales|top ?line|"
                r"(?<!inventory )(?<!asset )turnover)\b"),
]
# Descriptive questions (policy / why / how) need no structured number
DESCRIPTIVE = re.compile(r"\b(?:recogni[sz]\w*|polic\w*|why|strategy|risks?|describe|explain|segment\w*|"
                         r"drivers?|factors?|guidance|outlook)\b", re.I)
# "which year was it highest", "10 saal" (10 years), "sabse zyada" (the most) -> every year on record
TREND = re.compile(r"\b(?:trend|over the (?:years|past|last)|history|historical|since|each year|every year|"
                   r"saalon|har saal|\d+ (?:saal|years)|ten years|highest|lowest|best year|worst year|"
                   r"which year|what year|kis saal|kon(?:se|si)? saal|sabse (?:zyada|ziada|kam)|record|"
                   r"(?:last|past|previous) \w+ (?:fiscal )?years)\b", re.I)
# "last five fiscal years" -> exactly that many of the latest years
WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
LAST_N = re.compile(r"\b(?:last|past|previous) (\d+|two|three|four|five|six|seven|eight|nine|ten) (?:fiscal )?years\b", re.I)
SERVE = ("sec_verified", "sec_only", "pdf_verified", "pdf_unchecked", "pdf_conflict")
STATUS_TEXT = {
    "sec_verified": "matches SEC XBRL and the filing's own table",
    "sec_only": "from SEC XBRL",
    "pdf_verified": "from the filing's table (internally consistent; SEC has no value)",
    "pdf_unchecked": "from the filing's table (not cross-checked)",
    "pdf_conflict": "from the filing's table (a later filing reports a different value)",
}


# The balance-sheet inventory is served when the question asks for an amount or compares amounts ("whose merchandise
# inventory grew more, Lowe's or Best Buy?", M015, 29 Dec 2026), not for a policy, a part of it or a ratio.
INVENTORY = re.compile(r"\binventor(?:y|ies)\b", re.I)
INVENTORY_AMOUNT = re.compile(r"\b(?:how much|how big|total|value|amount|balance|worth|grew|grow|growth|rose|fell|"
                              r"increase[ds]?|decrease[ds]?|changed?|higher|lower|larger|smaller|more|less|"
                              r"compare[ds]?|kitn[aei])\b|^\s*what (?:was|were|is)\b", re.I)
INVENTORY_OTHER = re.compile(r"\b(?:turnover|turns|days|method|lifo|fifo|weighted|average cost|write[- ]?(?:down|off)s?|"
                             r"reserves?|obsol\w*|raw materials?|work[- ]in[- ]pro\w*|finished goods|shrink\w*|"
                             r"manage[sd]?|control\w*|risk\w*|supplier\w*)\b", re.I)


def detect_metrics(question):
    q = " " + norm(question.replace("'", "")) + " "
    found = [m for m, rx in METRIC_PATTERNS if re.search(rx, q)]
    if INVENTORY.search(question) and INVENTORY_AMOUNT.search(question) and not INVENTORY_OTHER.search(question):
        found.insert(0, "inventory")
    return found[:3]


# Year ranges: "2019-2022", "2019 through 2022", "from 2019 until 2022", or "har saal / each year ... 2019 to 2022"
# -> the years in between too. "change from 2019 to 2022" / "2019 vs 2022" -> only the two ends.
RANGE = re.compile(r"((?:19|20)\d{2})\s*(?:-|–|—|through|thru|until|till)\s*(?:fy\s*)?((?:19|20)\d{2})", re.I)
SPAN = re.compile(r"((?:19|20)\d{2})\s*(?:to|and|se)\s*(?:fy\s*)?(?:fiscal\s*)?((?:19|20)\d{2})", re.I)
EVERY = re.compile(r"\b(?:each|every|per|any) year\b|\bin which years?\b|\bannual(?:ly)?\b|\byearly\b|\byear by year\b|\bhar saal\b|"
                   r"\bsaal ba saal\b|\blist\b|\bbreakdown\b", re.I)


# "average revenue over 2022 to 2024" needs the middle year; "CAGR from 2019 to 2023" needs only the two ends.
AVERAGE = re.compile(r"\b(?:average|avg|mean|ausat)\b", re.I)
CAGR = re.compile(r"\bcagr\b|\bcompound(?:ed)? annual growth\b|\bannual(?:ized)? growth rate\b|"
                  r"\bsaalana\b.*\bgrowth\b|\bgrowth\b.*\bsaalana\b", re.I)


def question_years(question, years):
    years = set(years or ())
    for rx, ok in ((RANGE, True), (SPAN, bool(EVERY.search(question) or AVERAGE.search(question)))):
        if not ok:
            continue
        for a, b in rx.findall(question):
            a, b = int(a), int(b)
            if a < b and b - a <= 15:
                years |= set(range(a, b + 1))
    return years


# A question that claims a loss or profit ("Why did Costco report a net loss?") still needs the figure, so the
# answer can say what the filing shows (docs/ISSUES.md I2). Only for profit/loss words, not every "why".
PREMISE = re.compile(r"\b(?:net loss|lost money|loss (?:hua|hui)|nuq?s(?:a|aa)n|nuksaan|bankrupt\w*|"
                     r"(?:report|reported|post|posted|make|made) an? (?:net )?loss)\b", re.I)
# Ratio questions need both inputs (docs/ISSUES.md I8): margin -> net income and revenue, and so on.
# The ratio itself is computed here, like every other change and difference, so the model does no arithmetic.
# Each entry: pattern, the two inputs, the name shown in the answer, and how to combine them.
RATIOS = [
    (re.compile(r"\b(?:net )?profit margin|net margin|net income margin\b", re.I),
     ["net_income", "revenue"], "Net profit margin (net income / revenue)", "pct"),
    (re.compile(r"\boperating margin\b", re.I),
     ["operating_income", "revenue"], "Operating margin (operating income / revenue)", "pct"),
    # Many 10-Ks (Microsoft, Intel, Roper) report "gross margin" as a dollar amount, so revenue is added
    # only when the question asks for it as a percentage. Without a gross profit line (Caterpillar), revenue
    # minus cost of revenue is used.
    (re.compile(r"\bgross margin\b.*(?:%|percent|ratio)|(?:%|percent|ratio).*\bgross margin\b", re.I),
     ["gross_profit", "revenue", "cost_of_revenue"], "Gross margin (gross profit / revenue)", "gross_pct"),
    (re.compile(r"\bdebt[- ]to[- ]equity|liabilities[- ]to[- ]equity|leverage ratio\b", re.I),
     ["total_liabilities", "equity"], "Total liabilities to shareholders' equity (often called debt to equity)", "x"),
    (re.compile(r"\breturn on (?:assets|roa)\b|\broa\b", re.I),
     ["net_income", "total_assets"], "Return on assets (net income / year-end total assets)", "pct"),
    (re.compile(r"\breturn on equity\b|\broe\b", re.I),
     ["net_income", "equity"], "Return on equity (net income / year-end shareholders' equity)", "pct"),
    (re.compile(r"\bfree cash flow\b", re.I),
     ["operating_cash_flow", "capex"], "Free cash flow (operating cash flow minus capital expenditures)", "minus"),
    # Calculations over several lines (docs/ISSUES.md I14). "Average" balances are the mean of the opening and
    # closing balance in the same 10-K.
    (re.compile(r"\bworking capital\b", re.I),
     ["current_assets", "current_liabilities"], "Working capital (current assets minus current liabilities)",
     "minus"),
    (re.compile(r"\bcurrent ratio\b|\bhow liquid\b", re.I),
     ["current_assets", "current_liabilities"], "Current ratio (current assets / current liabilities)", "x"),
    (re.compile(r"\bquick ratio\b|\bacid[- ]test\b", re.I),
     ["current_assets", "inventory", "current_liabilities"],
     "Quick ratio ((current assets minus inventory) / current liabilities)", "quick"),
    (re.compile(r"\binventory turnover\b|\binventory turns\b", re.I),
     ["cost_of_revenue", "inventory"], "Inventory turnover (cost of revenue / average inventory)", "turnover"),
    (re.compile(r"\bdays? (?:of |in )?inventory\b|\bdio\b", re.I),
     ["inventory", "cost_of_revenue"], "Days inventory outstanding (365 x average inventory / cost of revenue)",
     "days"),
    (re.compile(r"\bdays? payables? outstanding\b|\bdpo\b|\bpay(?:ing)? (?:its |their )?suppliers\b", re.I),
     ["payables", "cost_of_revenue"],
     "Days payable outstanding (365 x average accounts payable / cost of revenue)", "days"),
    (re.compile(r"\bdays? sales outstanding\b|\bdso\b|\bcollection period\b", re.I),
     ["receivables", "revenue"], "Days sales outstanding (365 x average accounts receivable / revenue)", "days"),
    (re.compile(r"\bebitda margin\b", re.I),
     ["operating_income", "depreciation", "revenue"],
     "EBITDA margin ((operating income + depreciation and amortization) / revenue)", "plus_pct"),
    (re.compile(r"\bebitda\b(?! margin)", re.I),
     ["operating_income", "depreciation"], "EBITDA (operating income + depreciation and amortization)", "plus"),
    (re.compile(r"\bconver\w*\b.*\bfree cash flow\b|\bfree cash flow conversion\b|\bfcf conversion\b", re.I),
     ["operating_cash_flow", "capex", "net_income"],
     "Free cash flow conversion ((operating cash flow minus capital expenditures) / net income)", "fcf_conv"),
    (re.compile(r"\bcapital[- ]intensi\w*|\bcap(?:ital )?ex(?:penditures?)? (?:as a )?(?:share|percent\w*|%|ratio) "
                r"(?:of|to) (?:revenue|sales)\b", re.I),
     ["capex", "revenue"], "Capital expenditures as a share of revenue", "abs_pct"),
]
PCT_KINDS = {"pct", "gross_pct", "plus_pct", "fcf_conv", "abs_pct"}
MONEY_KINDS = {"minus", "plus"}


def ratio_specs(question):
    """(inputs, name, kind) for each ratio the question asks for."""
    return [(ms, name, kind) for rx, ms, name, kind in RATIOS if rx.search(question)]


def ratio_metrics(question):
    """Metrics a ratio question needs, in order; [] if it is not a ratio question."""
    out = []
    for ms, _, _ in ratio_specs(question):
        out += [m for m in ms if m not in out]
    return out


def ratio_value(kind, v, opening):
    """One year's value. v / opening: the spec's inputs for that year and their opening balances (None if
    missing). -> number, or None when an input it needs is missing."""
    def avg(i):
        return (v[i] + opening[i]) / 2 if v[i] is not None and opening[i] is not None else None

    if kind == "gross_pct":
        gross = v[0] if v[0] is not None else (v[1] - abs(v[2]) if v[1] is not None and v[2] is not None else None)
        return gross / v[1] if gross is not None and v[1] else None
    if kind == "turnover":
        a = avg(1)
        return abs(v[0]) / a if v[0] is not None and a else None
    if kind == "days":
        a = avg(0)
        return 365 * a / abs(v[1]) if a is not None and v[1] else None
    if any(x is None for x in v):
        return None
    if kind in ("pct", "x"):
        return v[0] / v[1] if v[1] else None
    if kind == "abs_pct":
        return abs(v[0]) / v[1] if v[1] else None
    if kind == "minus":
        return v[0] - abs(v[1])
    if kind == "plus":
        return v[0] + abs(v[1])
    if kind == "plus_pct":
        return (v[0] + abs(v[1])) / v[2] if v[2] else None
    if kind == "quick":
        return (v[0] - v[1]) / v[2] if v[2] else None
    if kind == "fcf_conv":
        return (v[0] - abs(v[1])) / v[2] if v[2] else None
    return None


def ratio_text(kind, r):
    if kind in PCT_KINDS:
        return f"{100 * r:.1f}%"
    if kind in MONEY_KINDS:
        return fmt(r, "revenue")
    if kind == "days":
        return f"{r:.1f} days"
    if kind == "turnover":
        return f"{r:.2f} times"
    return f"{r:.2f}x"


def ratio_lines(comp, specs, values, opening=None, years=None, average=False):
    """Lines for the D1 text. values / opening: {(metric, year): value} for one company (opening = the prior
    year-end balance in the same 10-K). years: the years the question asks for; with two or more, a percentage
    is also given as a change in percentage points, and with average=True the mean of the yearly values."""
    opening = opening or {}
    out = []
    for ms, name, kind in specs:
        got = {}
        for y in sorted({y for (m, y) in values if m in ms}):
            r = ratio_value(kind, [values.get((m, y)) for m in ms], [opening.get((m, y)) for m in ms])
            if r is not None:
                got[y] = r
                out.append(f"{comp} -- {name}, FY{y}: {ratio_text(kind, r)}")
        asked = sorted(y for y in (years or ()) if y in got)
        if len(asked) >= 2 and kind in PCT_KINDS and not average:
            a, b = asked[0], asked[-1]
            out.append(f"{comp} -- {name}, change FY{a} to FY{b}: {100 * (got[b] - got[a]):+.1f} percentage points")
        if average and len(asked) >= 2:
            mean = sum(got[y] for y in asked) / len(asked)
            out.append(f"{comp} -- {name}, average of FY{asked[0]} to FY{asked[-1]} ({len(asked)} years): "
                       f"{ratio_text(kind, mean)}")
        if not got:
            missing = [METRIC_LABELS[m] for m in ms if not any(k[0] == m for k in values)]
            if kind == "gross_pct" and any(k[0] == "revenue" for k in values) and \
                    any(k[0] in ("gross_profit", "cost_of_revenue") for k in values):
                missing = []
            if missing:
                out.append(f"{comp} -- {name}: cannot be computed from the database because "
                           f"{' and '.join(missing)} is not reported as a single line for this company. "
                           f"Say this and give the figure that is available.")
            elif kind in ("turnover", "days"):
                out.append(f"{comp} -- {name}: cannot be computed because the opening balance is not in the "
                           f"database. Say this and give the figures that are available.")
    return out


def series_lines(comp, m, by_year, years, question):
    """Multi-year figures computed here: the average of every requested year, and the compound annual growth
    rate between the first and last requested year."""
    out = []
    asked = sorted(y for y in (years or ()) if y in by_year and by_year[y]["value"] is not None)
    if len(asked) < 2 or m == "eps_diluted":
        return out
    label = METRIC_LABELS[m].lower()
    if AVERAGE.search(question):
        mean = sum(by_year[y]["value"] for y in asked) / len(asked)
        out.append(f"  Average {label}, FY{asked[0]} to FY{asked[-1]} ({len(asked)} years): {fmt(mean, m)}")
    if CAGR.search(question):
        a, b, n = by_year[asked[0]]["value"], by_year[asked[-1]]["value"], asked[-1] - asked[0]
        if a > 0 and b > 0:
            out.append(f"  Compound annual growth rate (CAGR), FY{asked[0]} to FY{asked[-1]} ({n} years): "
                       f"{100 * ((b / a) ** (1 / n) - 1):.1f}% per year")
        else:
            out.append(f"  CAGR FY{asked[0]} to FY{asked[-1]}: not meaningful, one value is negative or zero")
    return out


class FinancialData:
    """For the answer layer: question -> serving-layer numbers as one 'source' ([D1]).
    Without the database, available=False and everything runs as before."""

    def __init__(self, path):
        self.path = Path(path)
        self.available = False
        try:
            if self.path.exists():
                self.con = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)
                self.available = bool(self.con.execute(
                    "SELECT name FROM sqlite_master WHERE name='financials'").fetchone())
        except sqlite3.Error:
            self.available = False

    def company(self, name):
        return resolve_company(self.con, name) if self.available else None

    def whole_spending(self, comp, vals):
        """Free cash flow needs all capital spending. NextEra prints it in four lines and the SEC figure is the first one: $3.8 billion of free
        cash flow instead of -$12.1 billion (1 Jan 2027). Changes `vals` in place -> the lines that say so."""
        import analyst                                       # it imports this module
        whole, out = analyst.whole_capex(str(self.path), comp), []
        for y in sorted({y for m, y in vals if m in ("operating_cash_flow", "capex")}):
            had = vals.get(("capex", y))
            if y in whole:
                vals[("capex", y)] = whole[y]
            elif comp in analyst.MORE_CAPEX or comp in analyst.PARTIAL_CAPEX:
                vals.pop(("capex", y), None)                 # one line of several: no free cash flow rather than a wrong one
            if y in whole and (had is None or abs(abs(had) - whole[y]) > 0.005 * whole[y]):
                out.append(f"{comp} -- All capital spending, FY{y}: {fmt(whole[y], 'revenue')}, every line of it in the printed cash flow statement"
                           + (f" (the single line above holds only {fmt(abs(had), 'revenue')})" if had is not None else "") + ". Use this figure for capital spending and free cash flow")
        return out

    def source(self, question, companies, years, tag="D1"):
        """-> a source dict (like build_sources) or None."""
        # "explain the trend" / "last five years and explain": still a number question
        wants_series = bool(LAST_N.search(question) or re.search(r"\btrend\b", question, re.I))
        premise = bool(PREMISE.search(question))
        # A ratio or calculation keeps D1 even when the question also asks why (docs/ISSUES.md I16, FinanceBench F08).
        calc = bool(ratio_specs(question))
        if not self.available or not companies or (DESCRIPTIVE.search(question)
                                                   and not (wants_series or premise or calc)):
            return None
        years = question_years(question, years)
        ratio = ratio_metrics(question)
        metrics = (ratio + [m for m in detect_metrics(question) if m not in ratio])[:4] if ratio else detect_metrics(question)
        if not metrics:
            return None
        comps = [c for c in dict.fromkeys(self.company(x) for x in sorted(companies)) if c][:4]
        if not comps:
            return None
        lines, rows_used, first = [], [], None
        for comp in comps:
            for m in metrics:
                rows = [r for r in lookup(self.con, comp, m) if r["status"] in SERVE and r["value"] is not None]
                if not rows:
                    continue
                by_year = {r["fiscal_year"]: r for r in rows}
                if years:
                    want = set(years) | {y - 1 for y in years if len(years) == 1}   # one year -> the prior year too
                    pick = [r for r in rows if r["fiscal_year"] in want]
                elif LAST_N.search(question):
                    n = LAST_N.search(question).group(1).lower()
                    pick = rows[-int(WORDS.get(n, n)):]
                elif TREND.search(question):
                    pick = rows
                else:
                    pick = rows[-3:]                                               # no year given -> the last 3
                if not pick:
                    continue
                lines.append(f"{comp} -- {METRIC_LABELS[m]}" + (" (USD per share)" if m == "eps_diluted" else ""))
                ends = sorted(years) if years else []
                lines += series_lines(comp, m, by_year, years, question)
                if (len(ends) >= 2 and ends[-1] - ends[0] > 1 and ends[0] in by_year and ends[-1] in by_year
                        and m != "eps_diluted"):
                    a_, b_ = by_year[ends[0]]["value"], by_year[ends[-1]]["value"]
                    if a_ is not None and b_ is not None:
                        lines.append(f"  Change FY{ends[0]} to FY{ends[-1]}: {fmt(b_ - a_, m)}{pct_text(b_, a_)}")
                for r in pick:
                    y = r["fiscal_year"]
                    prev = by_year.get(y - 1)
                    base = r.get("prior_value")
                    chg = ""
                    if base is None and prev:
                        base = prev["value"]
                    if base:
                        if m == "eps_diluted":
                            chg = f"; vs FY{y - 1} ({fmt(base, m)}): {r['value'] - base:+.2f} per share"
                        else:
                            chg = (f"; change vs FY{y - 1}: {fmt(r['value'] - base, m)}{pct_text(r['value'], base)}"
                                   + (" on the same basis as the FY%d 10-K" % y if r.get("prior_value") else ""))
                        if (r.get("prior_value") is not None and prev and prev["value"]
                                and abs(prev["value"] - r["prior_value"]) > 0.005 * abs(prev["value"])):
                            chg += (f". NOTE: FY{y - 1} was restated in the FY{y} 10-K to "
                                    f"{fmt(r['prior_value'], m)} (originally reported {fmt(prev['value'], m)})")
                    cite = f"; filing table on PDF page {r['page']}" if r["page"] else ""
                    exact = "" if m == "eps_diluted" else f" (= {r['value']:,.0f} USD)"
                    lines.append(f"  FY{r['fiscal_year']}: {r['display']}{exact} -- {STATUS_TEXT[r['status']]}"
                                 f"{cite}{chg}")
                    rows_used.append(r)
                    first = first or r
        if len(comps) >= 2:                      # the difference between companies, also in Python
            for m in metrics:
                got = {}
                for r in rows_used:
                    if r["metric"] == m:
                        got.setdefault(r["fiscal_year"], {})[r["company"]] = r["value"]
                common = [y for y, cv in sorted(got.items()) if len(cv) >= 2]
                for y in (common if years else common[-1:]):
                    (ca, va), (cb, vb) = sorted(got[y].items(), key=lambda t: -t[1])[:2]
                    if vb:
                        diff = (f"{va - vb:+.2f} per share" if m == "eps_diluted"
                                else f"{fmt(va - vb, m)}{pct_text(va, vb)}")
                        lines.append(f"Difference FY{y} {METRIC_LABELS[m]}: {ca} is higher than {cb} by {diff}")
        specs = ratio_specs(question)
        if specs or "capex" in metrics:
            for comp in comps:
                own = [r for r in rows_used if r["company"] == comp]
                vals = {(r["metric"], r["fiscal_year"]): r["value"] for r in own}
                if "capex" in metrics:
                    lines += self.whole_spending(comp, vals)
                opening = {(r["metric"], r["fiscal_year"]): r.get("prior_value") for r in own}
                lines += ratio_lines(comp, specs, vals, opening, years, bool(AVERAGE.search(question)))
        if not rows_used:
            return None
        years_used = sorted({r["fiscal_year"] for r in rows_used})
        pages = sorted({int(p) for r in rows_used for p in re.findall(r"\d+", str(r["page"] or ""))[:1]})
        text = ("Structured financial data from the project database: values in US dollars as originally reported "
                "in each year's 10-K, checked against the SEC's XBRL data. Prefer these figures over numbers in the "
                "passages. If a passage shows a different value for the same year, it is usually a restatement in a "
                "later filing: say so instead of mixing the two. All changes, differences and ratios are already computed "
                "below; use them and do not do your own arithmetic or write formulas.\n" + "\n".join(lines))
        return {
            "tag": tag, "company": ", ".join(comps), "company_key": first["company"],
            "year": years_used[-1], "section": "Financial data (SEC XBRL verified)", "pages": [],
            "pdf_pages": pages,
            "type": "structured", "text": text,
            "rows": [{k: r[k] for k in ("company", "fiscal_year", "metric", "value", "status", "page", "file_name",
                                        "sec_url")} for r in rows_used],
        }


# ---------------------------------------------------------------- CLI

def show(db, company, metric, year=None):
    con = sqlite3.connect(db)
    comp, m = resolve_company(con, company), resolve_metric(metric)
    if not comp or not m:
        print(f"Not found: company={company!r} ({comp}) metric={metric!r} ({m}). Metrics: {', '.join(METRIC_LABELS)}")
        return
    rows = lookup(con, comp, m, [year] if year else None)
    if not rows:
        print(f"{comp} {METRIC_LABELS[m]}: no rows")
        return
    print(f"{comp} -- {METRIC_LABELS[m]}")
    for r in rows:
        mark = {"sec_verified": "✓✓", "sec_only": "S ", "pdf_verified": "✓ ", "pdf_suspect": "✗ "}.get(r["status"], "? ")
        cite = f"p{r['page']}" if r["page"] else "-"
        print(f"  FY{r['fiscal_year']}  {r['display']:>22}  {mark} {r['status']:<13} {cite:<6} "
              f"{(r['file_name'] or '')[:40]}" + (f"  [{r['note']}]" if r["note"] else ""))


def report(db):
    con = sqlite3.connect(db)
    total, comps = con.execute("SELECT COUNT(*), COUNT(DISTINCT company) FROM financials").fetchone()
    print(f"\nSERVING LAYER -- {total:,} numbers, {comps} companies\n")
    print(f"  {'metric':<22}{'rows':>6}{'sec_verified':>14}{'sec_only':>10}{'pdf_verified':>14}{'pdf_other':>11}")
    for m in METRIC_LABELS:
        r = con.execute("SELECT COUNT(*), SUM(status='sec_verified'), SUM(status='sec_only'), "
                        "SUM(status='pdf_verified'), SUM(status IN ('pdf_unchecked','pdf_conflict','pdf_suspect')) "
                        "FROM financials WHERE metric=?", (m,)).fetchone()
        print(f"  {m:<22}{r[0]:>6}{r[1] or 0:>14}{r[2] or 0:>10}{r[3] or 0:>14}{r[4] or 0:>11}")
    st = dict(con.execute("SELECT status, COUNT(*) FROM financials GROUP BY status"))
    sec = sum(st.get(s, 0) for s in SEC_STATUSES)
    print(f"\n  Backed by SEC (sec_verified + sec_only):       {sec:,}/{total:,} = {100 * sec / total:.1f}%")
    print(f"  With a PDF page citation:                     {st.get('sec_verified', 0) + st.get('pdf_verified', 0):,}")
    print(f"  Weak (pdf_unchecked / pdf_conflict):          "
          f"{st.get('pdf_unchecked', 0)} / {st.get('pdf_conflict', 0)}  (answers add a caution note)")
    print(f"  pdf_suspect (never used in answers):          {st.get('pdf_suspect', 0)}\n")


def main():
    ap = argparse.ArgumentParser(description="Serving layer: reconcile PDF and SEC into one final number")
    ap.add_argument("--db", default="STAGE_1/facts.db")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build")
    sub.add_parser("report")
    s = sub.add_parser("show")
    s.add_argument("company")
    s.add_argument("metric")
    s.add_argument("year", nargs="?", type=int)
    sub.add_parser("rebuild", help="validate and build again, then list every number that changed")
    sub.add_parser("undo", help="back to the table before the last rebuild")
    s = sub.add_parser("look", help="what the SEC data hold for one company and year")
    s.add_argument("company")
    s.add_argument("year", type=int)
    sub.add_parser("doubts", help="revenue that may be only a part of the total")
    s = sub.add_parser("confirm", help='a figure you have read in the PDF:  confirm L3Harris 2025 revenue "21,865" 45')
    s.add_argument("company")
    s.add_argument("year", type=int)
    s.add_argument("metric")
    s.add_argument("printed")
    s.add_argument("page")
    a = ap.parse_args()
    if not Path(a.db).exists():
        raise SystemExit(f"Database not found: {a.db}")
    {"build": lambda: build(a.db), "report": lambda: report(a.db), "rebuild": lambda: rebuild(a.db),
     "undo": lambda: undo(a.db), "doubts": lambda: doubts(a.db),
     "confirm": lambda: confirm(a.db, a.company, a.year, a.metric, a.printed, a.page), "look": lambda: look(a.db, a.company, a.year),
     "show": lambda: show(a.db, a.company, a.metric, a.year)}[a.cmd]()


if __name__ == "__main__":
    main()