"""
data_health.py  -  an automatic audit of the serving data (financials table) for every company at once, so
problems are found by a report instead of by opening one company at a time. Read-only.

    gaps         a filing year whose core number is missing or not trusted (n/a in answers)
    stale        a company whose latest trusted revenue is older than its latest filing
    implausible  numbers that cannot be right: margin above 100%, revenue jumping 5x in a year, equity
                 larger than total assets, cash larger than total assets, capex larger than revenue
    fallback     free cash flow / cash taken from an older year in the analysis layer
    growth base  growth measured from the year before a one-off dip (FY2020) -- not a problem, listed to know

Run (repo root):
    python STAGE_1/data_health.py                 summary per sector + the problem list
    python STAGE_1/data_health.py --company Boeing
    python STAGE_1/data_health.py --csv STAGE_1/data_health.csv
"""
import argparse
import csv
import sqlite3
import sys
from collections import Counter, defaultdict

import analysis as AN
import sectors as S

DB = "STAGE_1/facts.db"
CORE = ("revenue", "net_income", "total_assets", "equity", "cash", "operating_cash_flow", "capex")
TRUSTED = set(AN.TRUSTED)


def load(db):
    """{company: {fy: {metric: (value, status)}}} for every status, and {company: sector}."""
    con = sqlite3.connect(db)
    data = defaultdict(lambda: defaultdict(dict))
    for comp, fy, m, v, st in con.execute("SELECT company, fiscal_year, metric, value, status FROM financials"):
        data[comp][int(fy)][m] = (v, st)
    try:
        sector = dict(con.execute("SELECT company, sector FROM company_sectors"))
    except sqlite3.OperationalError:
        sector = {}
    con.close()
    return data, sector


def trusted(cell):
    return cell is not None and cell[0] is not None and cell[1] in TRUSTED


def audit(data, sector, panel):
    """-> list of findings: {company, sector, kind, fiscal_year, metric, detail}."""
    out = []

    def add(comp, kind, fy, metric, detail):
        out.append({"company": comp, "sector": sector.get(comp, "?"), "kind": kind, "fiscal_year": fy,
                    "metric": metric, "detail": detail})

    for comp in sorted(data):
        years = sorted(data[comp])
        filing_years = [fy for fy in years if any(m in data[comp][fy] for m in ("revenue", "net_income",
                                                                                "total_assets"))]
        # gaps: per metric, the filing years without a trusted number
        for m in CORE:
            missing = [fy for fy in filing_years if not trusted(data[comp][fy].get(m))]
            if missing:
                why = Counter((data[comp][fy].get(m) or (None, "no row"))[1] for fy in missing)
                add(comp, "gap", ",".join(map(str, missing)), m,
                    f"{len(missing)} of {len(filing_years)} years ({', '.join(f'{k} {v}' for k, v in why.items())})")
        # stale: latest trusted revenue older than the latest filing year
        rev_years = [fy for fy in filing_years if trusted(data[comp][fy].get("revenue"))]
        if rev_years and filing_years and rev_years[-1] < filing_years[-1]:
            add(comp, "stale", rev_years[-1], "revenue",
                f"latest trusted revenue FY{rev_years[-1]}, latest filing FY{filing_years[-1]}")
        # implausible numbers (trusted ones only: these reach answers)
        prev_rev = None
        for fy in filing_years:
            y = {m: c[0] for m, c in data[comp][fy].items() if trusted(c)}
            rev, ni, ta, eq, cash, capex = (y.get(k) for k in ("revenue", "net_income", "total_assets", "equity",
                                                                "cash", "capex"))
            if rev and ni is not None and rev > 0 and abs(ni) > rev:
                add(comp, "implausible", fy, "net_income", f"net income {ni / 1e9:.2f}B is larger than revenue "
                                                           f"{rev / 1e9:.2f}B")
            if rev and prev_rev and prev_rev > 0 and rev > 0 and not (0.2 <= rev / prev_rev <= 5):
                add(comp, "implausible", fy, "revenue", f"revenue {prev_rev / 1e9:.2f}B -> {rev / 1e9:.2f}B in a year")
            if ta and eq and eq > ta:
                add(comp, "implausible", fy, "equity", f"equity {eq / 1e9:.2f}B larger than total assets "
                                                       f"{ta / 1e9:.2f}B")
            if ta and cash and cash > ta:
                add(comp, "implausible", fy, "cash", f"cash {cash / 1e9:.2f}B larger than total assets "
                                                     f"{ta / 1e9:.2f}B")
            if rev and capex and rev > 0 and abs(capex) > rev:
                add(comp, "implausible", fy, "capex", f"capex {abs(capex) / 1e9:.2f}B larger than revenue "
                                                      f"{rev / 1e9:.2f}B")
            prev_rev = rev if rev else prev_rev
        # what the analysis layer had to do (5-year profile)
        p = AN.profile(panel, comp, 5)
        if p:
            for key, name in (("fcf_year", "free cash flow"), ("cash_year", "cash")):
                if p.get(key) is None:
                    add(comp, "fallback", p["last_year"], name, f"no trusted {name} in the last 5 years")
                elif p[key] != p["last_year"]:
                    add(comp, "fallback", p[key], name,
                        f"{name} from FY{p[key]} ({p['last_year'] - p[key]} year(s) older than FY{p['last_year']})")
            if p["growth_base"] != p["first_year"]:
                add(comp, "growth base", p["growth_base"], "revenue",
                    f"growth from FY{p['growth_base']}: FY{p['first_year']} was a one-off dip")
    return out


KINDS = ("implausible", "stale", "gap", "fallback", "growth base")


def print_report(findings, companies, sector):
    by_kind = Counter(f["kind"] for f in findings)
    hit = {k: {f["company"] for f in findings if f["kind"] == k} for k in KINDS}
    print(f"\nDATA HEALTH -- {len(companies)} companies")
    print("  " + "   ".join(f"{k}: {by_kind.get(k, 0)} ({len(hit[k])} companies)" for k in KINDS))

    print(f"\n  {'sector':<24}{'companies':>10}{'clean':>7}{'implaus.':>10}{'stale':>7}{'gaps':>6}{'fallback':>10}")
    per = defaultdict(list)
    for c in companies:
        per[sector.get(c, "?")].append(c)
    for sec in sorted(per):
        comps = per[sec]
        bad = {f["company"] for f in findings if f["kind"] in ("implausible", "stale", "gap", "fallback")
               and f["company"] in comps}
        cnt = lambda k: sum(1 for f in findings if f["kind"] == k and f["company"] in comps)
        print(f"  {sec:<24}{len(comps):>10}{len(comps) - len(bad):>7}{cnt('implausible'):>10}{cnt('stale'):>7}"
              f"{cnt('gap'):>6}{cnt('fallback'):>10}")

    gaps_by_metric = Counter(f["metric"] for f in findings if f["kind"] == "gap")
    if gaps_by_metric:
        print("\n  Gaps by metric (companies with at least one missing year): "
              + ", ".join(f"{m} {n}" for m, n in gaps_by_metric.most_common()))

    for kind in KINDS:
        rows = [f for f in findings if f["kind"] == kind]
        if not rows:
            continue
        print(f"\n{kind.upper()} ({len(rows)})")
        for f in sorted(rows, key=lambda r: (r["sector"], r["company"], str(r["fiscal_year"]))):
            print(f"  {f['company']:<28} {f['metric']:<20} FY{f['fiscal_year']:<14} {f['detail']}")


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="Automatic audit of the financials table")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--company", default=None)
    ap.add_argument("--csv", default=None, help="also write the findings to this CSV file")
    a = ap.parse_args()
    data, sector = load(a.db)
    if a.company:
        data = {c: v for c, v in data.items() if c.lower() == a.company.lower()} or \
               {c: v for c, v in data.items() if a.company.lower() in c.lower()}
    panel = AN.load_panel(a.db, list(data))
    findings = audit(data, sector, panel)
    print_report(findings, sorted(data), sector)
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["sector", "company", "kind", "metric", "fiscal_year", "detail"])
            w.writeheader()
            w.writerows(sorted(findings, key=lambda r: (r["sector"], r["company"], r["kind"])))
        print(f"\nCSV: {a.csv}")


if __name__ == "__main__":
    main()
