"""
analysis.py  -  the analysis layer: trends, red flags and a sector scorecard, computed in Python from the
SEC-checked `financials` table (financials_db.py). The LLM never computes these numbers; it explains them.

    company profile   growth (CAGR), margins, cash flow, leverage over the last N years + red flags
    sector scorecard  every company of a sector (sectors.py) scored on growth, profitability and strength,
                      with the weights shown, so the ranking is never a black box

Run (repo root):
    python STAGE_1/analysis.py company Apple
    python STAGE_1/analysis.py sector Technology --years 5
    python STAGE_1/analysis.py sector Transportation --weights 0.5,0.3,0.2

Only numbers the serving layer trusts are used (TRUSTED); pdf_unchecked / pdf_conflict / pdf_suspect are left out.
Each company is measured up to its own latest fiscal year (fiscal years end in different months); the year is shown.
"""
import argparse
import sqlite3
import sys

import sectors as S

TRUSTED = ("sec_verified", "sec_only", "pdf_verified")
METRICS = ("revenue", "net_income", "operating_income", "cash", "operating_cash_flow", "capex",
           "total_liabilities", "total_assets", "equity")
DEFAULT_WEIGHTS = {"growth": 0.4, "profitability": 0.3, "strength": 0.3}


# ---------- data ----------

def load_panel(db, companies=None):
    """{company: {fiscal_year: {metric: value}}} from the financials table, trusted statuses only."""
    con = sqlite3.connect(db)
    try:
        q = (f"SELECT company, fiscal_year, metric, value FROM financials WHERE value IS NOT NULL "
             f"AND status IN ({','.join('?' * len(TRUSTED))}) AND metric IN ({','.join('?' * len(METRICS))})")
        args = list(TRUSTED) + list(METRICS)
        if companies:
            q += f" AND company IN ({','.join('?' * len(companies))})"
            args += list(companies)
        panel = {}
        for comp, fy, m, v in con.execute(q, args):
            panel.setdefault(comp, {}).setdefault(int(fy), {})[m] = v
        return panel
    finally:
        con.close()


# ---------- small calculations ----------

def ratio(a, b):
    return a / b if a is not None and b not in (None, 0) else None


def cagr(start, end, years):
    """Compound annual growth; None when a value is missing or not positive (a % from a loss misleads)."""
    if start is None or end is None or start <= 0 or end <= 0 or years <= 0:
        return None
    return (end / start) ** (1 / years) - 1


def year_row(y):
    """Derived numbers for one fiscal year."""
    rev, ni, oi = y.get("revenue"), y.get("net_income"), y.get("operating_income")
    ocf, capex = y.get("operating_cash_flow"), y.get("capex")
    liab, eq = y.get("total_liabilities"), y.get("equity")
    if liab is None and y.get("total_assets") is not None and eq is not None:
        liab = y["total_assets"] - eq                 # many balance sheets print no "Total liabilities" line
    fcf = ocf - abs(capex) if ocf is not None and capex is not None else None
    return {
        "revenue": rev, "net_income": ni, "cash": y.get("cash"), "fcf": fcf,
        "net_margin": ratio(ni, rev), "operating_margin": ratio(oi, rev), "fcf_margin": ratio(fcf, rev),
        "leverage": ratio(liab, eq) if eq is not None and eq > 0 else None,
        "negative_equity": eq is not None and eq <= 0,
    }


def _runs_down(values):
    """Longest run of consecutive declines at the END of the series (oldest -> newest)."""
    n = 0
    for a, b in zip(values[-2::-1], values[::-1]):
        if a is None or b is None or b >= a:
            break
        n += 1
    return n


# ---------- company profile ----------

DIP = 0.20          # a base year whose revenue fell 20%+ from the year before is a one-off dip (e.g. FY2020, COVID)


def growth_base(by_year, first):
    """The year growth is measured from. If the first year of the period is a one-off dip, the year before it is
    used instead, so a recovery from a crash does not look like real growth. Returns (base_year, note)."""
    cur = (by_year.get(first) or {}).get("revenue")
    prev = (by_year.get(first - 1) or {}).get("revenue")
    if cur is not None and prev and prev > 0 and cur < (1 - DIP) * prev:
        drop = 100 * (prev - cur) / prev
        return first - 1, (f"Growth is measured from FY{first - 1}, because FY{first} revenue was a one-off dip "
                           f"({drop:.0f}% below FY{first - 1}); starting from the dip would overstate growth")
    return first, None


def _latest_known(rows, span, key):
    """(year, value) of the newest year in the period that has this number, or (None, None)."""
    for fy in reversed(span):
        if rows[fy][key] is not None:
            return fy, rows[fy][key]
    return None, None


def profile(panel, company, years=5):
    """Trend summary of one company over its last `years` fiscal years (+1 base year for growth)."""
    by_year = panel.get(company) or {}
    with_rev = sorted(fy for fy, y in by_year.items() if y.get("revenue") is not None)
    if not with_rev:
        return None
    end = with_rev[-1]
    span = [fy for fy in with_rev if fy >= end - years]
    rows = {fy: year_row(by_year[fy]) for fy in span}
    first, last = span[0], end
    base, base_note = growth_base(by_year, first)
    base_rev = by_year[base]["revenue"] if base != first else rows[first]["revenue"]
    base_ni = by_year[base].get("net_income") if base != first else rows[first]["net_income"]
    n = last - first
    margins = [rows[fy]["net_margin"] for fy in span if rows[fy]["net_margin"] is not None]
    # the newest year sometimes lacks one number (e.g. capex not yet checked against the SEC): use the newest
    # year that has it, and say which year it is
    latest = dict(rows[last])
    fcf_year, _ = _latest_known(rows, span, "fcf")
    cash_year, latest["cash"] = _latest_known(rows, span, "cash")
    if fcf_year is not None:
        latest["fcf"], latest["fcf_margin"] = rows[fcf_year]["fcf"], rows[fcf_year]["fcf_margin"]
    notes = [base_note] if base_note else []
    for name, fy in (("Free cash flow", fcf_year), ("Cash", cash_year)):
        if fy is not None and fy != last:
            notes.append(f"{name} is from FY{fy}, the latest year with a trusted number")
    p = {
        "company": company, "first_year": first, "last_year": last, "years": n, "rows": rows,
        "growth_base": base, "fcf_year": fcf_year, "cash_year": cash_year, "notes": notes,
        "revenue_cagr": cagr(base_rev, rows[last]["revenue"], last - base),
        "net_income_cagr": cagr(base_ni, rows[last]["net_income"], last - base),
        "avg_net_margin": sum(margins) / len(margins) if margins else None,
        "latest": latest,
        "loss_years": [fy for fy in span if (rows[fy]["net_income"] or 0) < 0],
    }
    p["red_flags"] = red_flags(p, span)
    return p


def red_flags(p, span):
    """Plain-language warnings, each one computed from the numbers above."""
    rows, last, flags = p["rows"], p["last_year"], []
    latest = rows[last]
    if latest["net_income"] is not None and latest["net_income"] < 0:
        flags.append(f"Net loss in FY{last}")
    elif len(p["loss_years"]) >= 2:
        flags.append(f"Net losses in {len(p['loss_years'])} of the last {len(span)} years")
    down = _runs_down([rows[fy]["revenue"] for fy in span])
    if down >= 2:
        flags.append(f"Revenue fell {down} years in a row")
    cash_down = _runs_down([rows[fy]["cash"] for fy in span])
    if cash_down >= 3:
        flags.append(f"Cash fell {cash_down} years in a row")
    if latest["fcf"] is not None and latest["fcf"] < 0:
        flags.append(f"Negative free cash flow in FY{p.get('fcf_year') or last}")
    if latest["negative_equity"]:
        flags.append("Shareholders' equity is negative (liabilities exceed assets)")
    elif latest["leverage"] is not None and latest["leverage"] > 3:
        flags.append(f"High leverage: liabilities are {latest['leverage']:.1f}x equity")
    old = rows[span[0]]["net_margin"]
    if old is not None and latest["net_margin"] is not None and old - latest["net_margin"] > 0.05:
        flags.append(f"Net margin dropped from {100 * old:.1f}% to {100 * latest['net_margin']:.1f}%")
    return flags


# ---------- sector scorecard ----------

def percentiles(values, higher_is_better=True):
    """{key: 0..100} by rank inside the group; ties share the average rank; None scores 0."""
    known = {k: v for k, v in values.items() if v is not None}
    out = {k: 0.0 for k in values}
    if not known:
        return out
    if len(known) == 1:
        return {**out, **{k: 100.0 for k in known}}
    order = sorted(known, key=lambda k: known[k], reverse=not higher_is_better)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and known[order[j + 1]] == known[order[i]]:
            j += 1
        pct = 100 * ((i + j) / 2) / (len(order) - 1)
        for k in order[i:j + 1]:
            out[k] = pct
        i = j + 1
    return out


def scorecard(panel, companies, years=5, weights=None):
    """Each company of the group scored 0..100:
         growth        revenue CAGR over the period
         profitability average net margin over the period
         strength      latest free-cash-flow margin and leverage (negative equity counts as the worst leverage)
       Scores are ranks inside the group, so a 40B and a 400B company compare fairly. Sorted best first."""
    w = dict(DEFAULT_WEIGHTS, **(weights or {}))
    total_w = sum(w.values()) or 1
    profs = {c: profile(panel, c, years) for c in companies}
    profs = {c: p for c, p in profs.items() if p}
    growth = percentiles({c: p["revenue_cagr"] for c, p in profs.items()})
    profit = percentiles({c: p["avg_net_margin"] for c, p in profs.items()})
    fcf = percentiles({c: p["latest"]["fcf_margin"] for c, p in profs.items()})
    lev_raw = {c: (float("inf") if p["latest"]["negative_equity"] else p["latest"]["leverage"])
               for c, p in profs.items()}
    lev = percentiles(lev_raw, higher_is_better=False)
    newest = max((p["last_year"] for p in profs.values()), default=None)
    out = []
    for c, p in profs.items():
        if newest is not None and p["last_year"] < newest - 1:
            p["stale"] = True
            p["red_flags"].insert(0, f"Latest trusted data is FY{p['last_year']}, older than the rest of the group "
                                     f"(FY{newest}), so this comparison is out of date")
        strength = (fcf[c] + lev[c]) / 2
        score = (w["growth"] * growth[c] + w["profitability"] * profit[c] + w["strength"] * strength) / total_w
        out.append({"company": c, "score": round(score, 1), "growth": round(growth[c], 1),
                    "profitability": round(profit[c], 1), "strength": round(strength, 1), "profile": p})
    out.sort(key=lambda r: (-r["score"], r["company"]))
    return {"weights": w, "years": years, "ranking": out, "missing": sorted(set(companies) - set(profs))}


# ---------- printing ----------

def pct(v):
    return "n/a" if v is None else f"{100 * v:+.1f}%"


def money(v):
    if v is None:
        return "n/a"
    a = abs(v)
    s = f"${a / 1e9:.2f}B" if a >= 1e9 else f"${a / 1e6:.1f}M"
    return ("-" if v < 0 else "") + s


def print_profile(p):
    L = p["latest"]
    lev = ("negative equity" if L["negative_equity"]
           else f"{L['leverage']:.1f}x" if L["leverage"] is not None else "n/a")
    print(f"\n{p['company']}  FY{p['first_year']}-FY{p['last_year']}")
    since = f" since FY{p['growth_base']}" if p.get("growth_base", p["first_year"]) != p["first_year"] else ""
    print(f"  Revenue FY{p['last_year']}: {money(L['revenue'])}   growth per year (CAGR){since}: "
          f"{pct(p['revenue_cagr'])}")
    print(f"  Net income: {money(L['net_income'])}   net margin {pct(L['net_margin'])}   "
          f"average margin {pct(p['avg_net_margin'])}")
    fy_of = lambda y: f" (FY{y})" if y not in (None, p["last_year"]) else ""
    print(f"  Free cash flow{fy_of(p.get('fcf_year'))}: {money(L['fcf'])}   "
          f"cash{fy_of(p.get('cash_year'))}: {money(L['cash'])}   leverage: {lev}")
    print("  Red flags: " + ("; ".join(p["red_flags"]) if p["red_flags"] else "none"))
    for note in p.get("notes", []):
        print(f"  Note: {note}")


def print_scorecard(sector, card):
    w = card["weights"]
    print(f"\n{sector}: last {card['years']} years   weights: growth {w['growth']}, "
          f"profitability {w['profitability']}, strength {w['strength']}")
    print(f"  {'#':>2}  {'company':<28}{'score':>6}{'growth':>8}{'profit':>8}{'strength':>9}   revenue CAGR  flags")
    for i, r in enumerate(card["ranking"], 1):
        p = r["profile"]
        print(f"  {i:>2}  {r['company']:<28}{r['score']:>6}{r['growth']:>8}{r['profitability']:>8}"
              f"{r['strength']:>9}   {pct(p['revenue_cagr']):>11}   {len(p['red_flags'])}")
    if card["missing"]:
        print(f"  No trusted revenue data: {', '.join(card['missing'])}")


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="Trends, red flags and sector scorecards from the financials table")
    ap.add_argument("cmd", choices=["company", "sector"])
    ap.add_argument("name", help="company name, or a sector / sector word (tech, transport, retail...)")
    ap.add_argument("--years", type=int, default=5)
    ap.add_argument("--weights", help="growth,profitability,strength e.g. 0.4,0.3,0.3")
    ap.add_argument("--db", default="STAGE_1/facts.db")
    a = ap.parse_args()
    if a.cmd == "company":
        con = sqlite3.connect(a.db)
        names = [r[0] for r in con.execute("SELECT DISTINCT company FROM financials")]
        con.close()
        hit = [n for n in names if n.lower() == a.name.lower()] or [n for n in names if a.name.lower() in n.lower()]
        if not hit:
            raise SystemExit(f"Company not found: {a.name}")
        p = profile(load_panel(a.db, [hit[0]]), hit[0], a.years)
        if not p:
            raise SystemExit(f"No trusted revenue data for {hit[0]}")
        print_profile(p)
        return
    sector = a.name if a.name in S.all_sectors() else (S.find_sectors(a.name) or [None])[0]
    if not sector:
        raise SystemExit(f"Unknown sector: {a.name}. Sectors: {', '.join(S.all_sectors())}")
    comps = S.companies_in(sector, a.db)
    weights = None
    if a.weights:
        g, pr, st = (float(x) for x in a.weights.split(","))
        weights = {"growth": g, "profitability": pr, "strength": st}
    card = scorecard(load_panel(a.db, comps), comps, a.years, weights)
    print_scorecard(sector, card)
    for r in card["ranking"]:
        print_profile(r["profile"])


if __name__ == "__main__":
    main()
