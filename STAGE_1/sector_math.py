"""
sector_math.py  -  questions about whole sectors: which one grows fastest, what is normal in a sector, where a company
stands against it, and whose growth is the most stable. Every number and every place is worked out here in Python; the
model only explains them with management's own sentences (reasons.py). Without a model the numbers still come.

    "Which sector grows fastest?"                    all sectors side by side
    "Compare the technology and energy sectors"      only the sectors named
    "Average net margin of the technology sector"    average, median and every company
    "Is Apple's margin above the sector average?"    company, average, median, difference in points, place
    "Kis company ki growth sab se stable hai?"       the steadiest growth, of one sector or of all

How it measures:
  - Median next to the average. Nvidia alone lifts the average of 14 technology companies; the median is the company in the
    middle, so it says what is normal.
  - A difference of two shares is in percentage points: 27% against 20% is 7 points, not 7%.
  - Growth is like for like: each year is compared with the year before as the SAME 10-K shows it. 3M "fell 25%" in 2024
    only because its health care business had left.
  - Stable: growth per year at least the median of its own sector (no growth at all is steady, too), at most one year with
    falling revenue, and a swing (standard deviation of the yearly growth) of at most 10 points; the smallest swing first.
    So a sector can have one stable company or none: Delta fell 64% in 2020 and is not on the list to fill it up.
  - Growth that was bought is marked: Warner Bros Discovery's 28% a year is the merger of 2022.

    python STAGE_1/sector_math.py report             all sectors, for checking; no model, no cost
    python STAGE_1/sector_math.py "Which sector grows fastest?"
"""
import argparse
import re
import statistics
import sys
import time
from pathlib import Path

import agent as AG
import analysis as AN
import analyst as AY
import answer as A
import query_understanding as Q
import retriever as R
import sectors as S
import why as WY

YEARS = 5
FLAT = 0.005                 # a change below half a percent is no fall (Take-Two -0.01%, Duke -0.03%)
MAX_FALLS, MAX_SWING = 1, 0.10
MIN_GROWTHS = 4              # "stable" needs at least four yearly changes
SECTOR = re.compile(r"\b(?:sectors?|industr(?:y|ies)|shob[ae]y?|peers?|competitors?)\b", re.I)
STABLE = re.compile(r"\b(?:thor[ai] thor[ai]|little by little|a little every year|drama|smooth\w*|gradual\w*|utaa?r charh?aa?[ow]|stable|stability|stead(?:y|ily|iest)|consistent\w*|mustaqil|mustahkam|musalsal|lagatar)\b", re.I)
NORMAL = re.compile(r"\b(?:average|avg|median|ausat|typical|normal)\b", re.I)
PEERS = re.compile(r"\b(?:baa?qi|doo?sr[iey]|other|rest of the|similar|same kind of)\b[^.?]{0,40}\bcompan\w+", re.I)          # "baqi financial companies se compare karo"
AGAINST = re.compile(r"\b(?:above|below|against|versus|vs|than|compar\w+|muqabl[ae]|rank\w*|position|stand|se (?:behtar|zyada|ziada|kam|upar|neeche|ooper))\b", re.I)
COMPANIES = re.compile(r"\bcompan(?:y|ies|yan|iyan|iyon)\b|\btop\s+\w+\b|\bfirms?\b", re.I)
LOWEST = re.compile(r"\b(?:slowest|lowest|worst|weakest|least|declin\w+|fall\w*|sab ?se (?:kam|bura|buri|kamzor|peeche|slow)|gir)\b", re.I)
GROWS = re.compile(r"\b(?:grow\w*|growth|increas\w*|barh\w*|badh\w*|rising|fast\w*|tez|upar ja)\b", re.I)

# key: (words, how it is shown, high is good, sentences of the library that explain it)
MEASURES = {
    "growth": ("revenue growth per year", "share", True, "revenue"),
    "last": ("revenue growth in the latest year", "share", True, "revenue"),
    "margin": ("net margin", "share", True, "net_income"),
    "operating": ("operating margin", "share", True, "net_income"),
    "cash": ("free cash flow as a share of revenue", "share", True, "net_income"),
    "debt": ("liabilities/equity", "times", False, "net_income"),
}


# sizes in dollars: only to rank by, never in the tables of averages
SIZES = {"sales": ("sales", "dollars", True, "revenue"), "profit": ("net income", "dollars", True, "net_income")}


def measure_of(key):
    return MEASURES.get(key) or SIZES[key]


def show(key, v):
    if v is None:
        return "n/a"
    if key in SIZES:
        return ("-" if v < 0 else "") + AY.spell(AN.money(abs(v)))
    return AY.share(v) if MEASURES[key][1] == "share" else f"{v:.1f}x"


def gap(key, a, b):
    """The distance of two values as they are shown: "+7.2 points", never "+7.2%"."""
    if None in (a, b):
        return "n/a"
    return f"{AY.points(b, a):+.1f} points" if MEASURES[key][1] == "share" else f"{round(a, 1) - round(b, 1):+.1f}x"


# ---------- the numbers of one company ----------

def yearly(agent, company, base, last):
    """{year: revenue growth}, each year against the year before as the same 10-K shows it."""
    rows, out = agent.panel().get(company, {}), {}
    for y in range(base + 1, last + 1):
        if not (rows.get(y) or {}).get("revenue") or not (rows.get(y - 1) or {}).get("revenue"):
            continue
        before = WY.like_for_like(agent.db, company, rows, y)["revenue"]
        if before > 0:
            out[y] = rows[y]["revenue"] / before - 1
    return out


def numbers(agent, company, years=YEARS, year=None):
    """All measures of a company, up to its latest year or up to `year`; None without trusted revenue."""
    panel = agent.panel()
    if year:
        panel = {company: {y: r for y, r in panel.get(company, {}).items() if y <= year}}
        if (panel[company].get(year) or {}).get("revenue") is None:
            return None
    p = AN.profile(panel, company, years)
    if not p:
        return None
    last, base = p["last_year"], p["growth_base"]
    by_year = yearly(agent, company, base, last)
    n, growth = last - base, None
    if n > 0 and len(by_year) == n:                          # every year is there: chained, so a sold business is no fall
        whole = 1.0
        for g in by_year.values():
            whole *= 1 + g
        growth = whole ** (1 / n) - 1 if whole > 0 else None
    row = p["rows"][last]
    now = row["revenue"]
    return {"company": company, "name": R.display_name(company), "year": last, "base": base, "yearly": by_year,
            "growth": growth, "last": by_year.get(last), "margin": row["net_margin"], "operating": row["operating_margin"],
            "cash": row["fcf_margin"], "debt": row["leverage"], "loss": (row["net_income"] or 0) < 0,
            "falls": [y for y, g in by_year.items() if g < -FLAT],
            "bought": [y for y, _, _, g0, g1 in AY.jumps(agent, company, p) if g0 is not None],
            "swing": statistics.pstdev(by_year.values()) if len(by_year) >= MIN_GROWTHS else None,
            "revenue": now, "before": now / (1 + by_year[last]) if last in by_year else None}


def group(agent, companies, years=YEARS, year=None):
    """(numbers of every company, names without usable numbers). A company whose data ends two years before the others is out."""
    AY.complete(agent)
    found = {c: numbers(agent, c, years, year) for c in companies}
    rows = [r for r in found.values() if r]
    newest = max((r["year"] for r in rows), default=0)
    old = {r["company"] for r in rows if r["year"] < newest - 1}
    return [r for r in rows if r["company"] not in old], sorted(R.display_name(c) for c in companies if not found[c] or c in old)


def middle(rows, key):
    """(average, median, how many companies) of one measure; (None, None, 0) when nobody has it."""
    vals = [r[key] for r in rows if r[key] is not None]
    return (statistics.fmean(vals), statistics.median(vals), len(vals)) if vals else (None, None, 0)


def ranked(rows, key, low=False):
    """Companies that have the measure, the best first (or the highest first / lowest first for a sector question)."""
    return sorted((r for r in rows if r[key] is not None), key=lambda r: r[key], reverse=MEASURES[key][2] != low)


def place(rows, key, company):
    """(place, how many); equal figures, as they are shown, share a place."""
    order = ranked(rows, key)
    me = next((r for r in order if r["company"] == company), None)
    return (1 + next(i for i, r in enumerate(order) if show(key, r[key]) == show(key, me[key])), len(order)) if me else (None, len(order))


def bought(rows, key):
    """"Warner Bros Discovery's growth includes ..." for growth that a large acquisition explains."""
    names = [f"{r['name']} (FY{', FY'.join(map(str, r['bought']))})" for r in rows if r["bought"]] if key in ("growth", "last") else []
    return f"Part of this growth was bought: a large acquisition lifted the revenue of {', '.join(names)}." if names else ""


def pulled(rows, key):
    """Which company pulls the average away from the median by the most, as a sentence; "" when the two are close."""
    avg, med, n = middle(rows, key)
    if n < 4 or abs(avg - med) < (0.02 if MEASURES[key][1] == "share" else 0.3):
        return ""
    side = 1 if avg > med else -1
    far = max((r for r in rows if r[key] is not None), key=lambda r: (r[key] - med) * side)
    return (f"The average is {'above' if side > 0 else 'below'} the median mainly because of {far['name']} ({show(key, far[key])}), "
            f"so the median describes a normal company better.")


def sector_row(agent, sector, years=YEARS, year=None):
    rows, missing = group(agent, S.companies_in(sector, agent.db), years, year)
    if not rows:
        return None
    pairs = [(r["before"], r["revenue"]) for r in rows if r["before"]]
    out = {"sector": sector, "rows": rows, "missing": missing, "losses": [r["name"] for r in rows if r["loss"]],
           "together": sum(b for _, b in pairs) / sum(a for a, _ in pairs) - 1 if pairs else None}
    out.update({k: middle(rows, k)[1] for k in MEASURES})
    return out


def stable(rows, medians):
    """Companies with a stable growth, the smallest swing first (the rule stands at the top of this file)."""
    ok = [r for r in rows if r["swing"] is not None and r["growth"] is not None and r["growth"] > 0
          and r["growth"] >= medians[r["company"]] and len(r["falls"]) <= MAX_FALLS and r["swing"] <= MAX_SWING]
    return sorted(ok, key=lambda r: r["swing"])


# ---------- which question ----------

def asked_measure(question, plan):
    """The measure that a question is about; growth when it says none."""
    if re.search(r"\boperating margin\b", question, re.I):
        return "operating"
    if "free_cash_flow" in plan.metrics or "operating_cash_flow" in plan.metrics:
        return "cash"
    if "debt" in plan.metrics or re.search(r"\bleverage\b|\bliabilities\b", question, re.I):
        return "debt"
    if "margin" in plan.metrics or ("net_income" in plan.metrics and "revenue" not in plan.metrics):
        return "margin"
    return "last" if plan.period_years == 1 or (len(plan.years) == 1 and GROWS.search(question)) else "growth"


def question_kind(question, plan):
    """"sectors" | "company" | "average" | "stable", or None: another part of the system answers it."""
    sector_word = SECTOR.search(question)
    if plan.group or (plan.unknown_sectors and not plan.companies):
        return None
    if len(plan.companies) == 1 and PEERS.search(question) and plan.intent != "advice":
        return "company"
    if len(plan.companies) == 1:
        return "company" if sector_word and (NORMAL.search(question) or AGAINST.search(question)) and plan.intent != "advice" else None
    if plan.companies:
        return None
    if STABLE.search(question) and (sector_word or plan.sectors or COMPANIES.search(question)):
        return "stable" if COMPANIES.search(question) or plan.sectors else "sectors"
    if NORMAL.search(question) and len(plan.sectors) == 1:
        return "average"
    if COMPANIES.search(question):                           # "top 5 companies of the technology sector" is a ranking
        return None
    if len(plan.sectors) >= 2 or (sector_word and not plan.sectors):
        return "sectors"
    return None


# ---------- the answers, numbers first ----------

def table(head, rows):
    return "\n".join([f"| {' | '.join(head)} |", "|" + "---|" * len(head)] + [f"| {' | '.join(map(str, r))} |" for r in rows])


def period(rows):
    a, b = {r["year"] for r in rows}, {r["base"] for r in rows}
    span = lambda s: f"FY{min(s)}" if len(s) == 1 else f"FY{min(s)}-FY{max(s)}"
    return f"latest year of each company ({span(a)}), growth measured from {span(b)}"


def grew(name, v):
    return f"{name} {'grew' if v >= 0 else 'shrank'} {AY.share(abs(v))}"


def about_sectors(agent, question, plan, year):
    names = plan.sectors or S.all_sectors()
    key = asked_measure(question, plan)
    found = [x for x in (sector_row(agent, s, year=year) for s in names) if x and x[key] is not None]
    if len(found) < 2:
        return None
    if STABLE.search(question):                              # the sector whose companies swing least
        for x in found:
            swings = [r["swing"] for r in x["rows"] if r["swing"] is not None]
            x["swing"] = statistics.median(swings) if swings else None
        found = sorted((x for x in found if x["swing"] is not None), key=lambda x: x["swing"])
        if len(found) < 2:
            return None
    else:
        found.sort(key=lambda x: x[key], reverse=MEASURES[key][2])
    low = bool(LOWEST.search(question)) and not STABLE.search(question)
    best, worst = (found[-1], found[0]) if low else (found[0], found[-1])
    words = MEASURES[key][0]
    if STABLE.search(question):
        lead = (f"**{best['sector']}** has the steadiest growth: in its typical company the yearly growth swings by {AY.points(0, best['swing'])} points around "
                f"its average, against {AY.points(0, worst['swing'])} points in {worst['sector']}, the least steady one.")
    else:
        good = MEASURES[key][2] != low
        lead = (f"**{best['sector']}** has the {'highest' if good else 'lowest'} {words} of the {len(found)} sectors: {show(key, best[key])} for its typical company (the median). "
                f"{worst['sector']} is at the other end with {show(key, worst[key])}, a gap of {gap(key, max(best[key], worst[key]), min(best[key], worst[key])).lstrip('+')}.")
    facts = [lead.replace("*", "")]
    tops = []
    for x in found:
        order = ranked(x["rows"], key)
        facts.append(f"{x['sector']}: median {words} {show(key, x[key])}, average {show(key, middle(x['rows'], key)[0])}; ahead {order[0]['name']} {show(key, order[0][key])}, "
                     f"behind {order[-1]['name']} {show(key, order[-1][key])}" + (f"; with a loss: {', '.join(x['losses'])}" if x["losses"] else ""))
        tops.append([x["sector"], len(x["rows"]), show("growth", x["growth"]), show("last", x["last"]), "n/a" if x["together"] is None else AY.share(x["together"]),
                     show("margin", x["margin"])] + ([f"{AY.points(0, x['swing'])} points"] if "swing" in x else []) + [f"{order[0]['name']} ({show(key, order[0][key])})", f"{order[-1]['name']} ({show(key, order[-1][key])})"])
    head = ["Sector", "Companies", "Growth per year", "Growth last year", "All together, last year", "Net margin"] + (["Swing of growth"] if "swing" in found[0] else []) + ["Ahead", "Behind"]
    more = [] if STABLE.search(question) else [grew(f"All {len(best['rows'])} companies of {best['sector']} together", best["together"]) + " in their latest year, counting every dollar the same; "
            f"the median counts every company the same."] if best["together"] is not None and key in ("growth", "last") else []
    more += [t for t in (pulled(best["rows"], key), bought([r for x in found for r in ranked(x["rows"], key)[:1]], key)) if t and not STABLE.search(question)]
    order, back = ranked(best["rows"], key), ranked(worst["rows"], key)
    speak = ([order[-1], order[-2]] if low and len(order) > 2 else order[:3]) + [back[0] if low else back[-1]]
    return lead, more, table(head, tops), facts, speak, key, [r for x in found for r in x["rows"]], sorted({m for x in found for m in x["missing"]})


def about_average(agent, question, plan, year):
    sector, key = plan.sectors[0], asked_measure(question, plan)
    rows, missing = group(agent, S.companies_in(sector, agent.db), year=year)
    avg, med, n = middle(rows, key)
    if n < 3:
        return None
    words, order = MEASURES[key][0], ranked(rows, key)
    lead = (f"In **{sector}** the average {words} is **{show(key, avg)}** and the median is **{show(key, med)}** ({n} companies). "
            f"{order[0]['name']} stands best with {show(key, order[0][key])}, {order[-1]['name']} last with {show(key, order[-1][key])}.")
    body = [[i, r["name"], f"FY{r['year']}", show(key, r[key]), gap(key, r[key], med)] for i, r in enumerate(order, 1)]
    more = [t for t in (pulled(rows, key), bought(order, key)) if t]
    facts = [lead.replace("*", "")] + more + [f"{r['name']} (FY{r['year']}): {words} {show(key, r[key])}, {gap(key, r[key], med)} against the median" for r in order]
    return lead, more, table(["#", "Company", "Year", words[0].upper() + words[1:], "Against the median"], body), facts, order[:2] + order[-2:], key, rows, missing


def about_company(agent, question, plan, year):
    company, key = plan.companies[0], asked_measure(question, plan)
    sector = next((s for s in S.all_sectors() if company in S.companies_in(s, agent.db)), None)
    rows, missing = group(agent, S.companies_in(sector, agent.db), year=year) if sector else ([], [])
    me = next((r for r in rows if r["company"] == company), None)
    if not me or len(rows) < 3:
        return None
    if me[key] is None:
        key = next((k for k in ("growth", "margin") if me[k] is not None), None)
        if key is None:
            return None
    body, facts = [], []
    for k in MEASURES:
        avg, med, n = middle(rows, k)
        at, of = place(rows, k, company)
        if me[k] is None or n < 3:
            continue
        words = MEASURES[k][0]
        body.append([words[0].upper() + words[1:], show(k, me[k]), show(k, avg), show(k, med), gap(k, me[k], med), f"{at} of {of}"])
        facts.append(f"{me['name']}, {words}: {show(k, me[k])}; sector average {show(k, avg)}, median {show(k, med)}, difference to the median {gap(k, me[k], med)}, place {at} of {of}")
    avg, med, _ = middle(rows, key)
    at, of = place(rows, key, company)
    side = lambda other: "equal to" if show(key, me[key]) == show(key, other) else "above" if me[key] > other else "below"
    lead = (f"**{me['name']}**'s {MEASURES[key][0]} (FY{me['year']}) is **{show(key, me[key])}**: {side(avg)} the {sector} average of {show(key, avg)} and {side(med)} the median of "
            f"{show(key, med)}. It is number {at} of {of}" + (", where the lowest figure is number 1." if not MEASURES[key][2] else "."))
    more = [t for t in (pulled(rows, key), bought([me], key)) if t]
    head = ["Measure", me["name"], "Sector average", "Sector median", "Against the median", "Place"]
    return lead, more, table(head, body), [lead.replace("*", "")] + facts + more, [me], key, rows, missing


def about_stable(agent, question, plan, year):
    names = plan.sectors or S.all_sectors()
    rows, missing, medians = [], [], {}
    for s in names:
        mine, gone = group(agent, S.companies_in(s, agent.db), year=year)
        med = middle(mine, "growth")[1]
        medians.update({r["company"]: med if med is not None else 0 for r in mine})
        rows, missing = rows + mine, missing + gone
    order, asked = stable(rows, medians), AG.top_n(question)
    few, order = len(order) < asked, order[:asked]
    if not order:
        return None
    where, first = " and ".join(names) if plan.sectors else f"all {len(rows)} companies", order[0]
    falls = lambda r: "in no year" if not r["falls"] else "in " + ", ".join(f"FY{y}" for y in r["falls"])
    g = first["yearly"].values()
    lead = (f"**{first['name']}** has the most stable growth of {where}: revenue grew {AY.share(first['growth'])} per year since FY{first['base']} and fell {falls(first)}. "
            f"Its yearly growth stayed between {AY.share(min(g))} and {AY.share(max(g))}.")
    body = [[i, r["name"], AY.share(r["growth"]), f"{len(r['falls'])} of {len(r['yearly'])}", f"{AY.points(0, r['swing'])} points", ", ".join(AY.share(v) for v in r["yearly"].values())]
            for i, r in enumerate(order, 1)]
    wild = max((r for r in rows if r["swing"] is not None), key=lambda r: r["swing"])
    more = ["How it is chosen: growth per year at least the median of its own sector, at most one year with falling revenue, and a swing (standard deviation of the yearly growth) of at most 10 points; "
            "the smallest swing first." + (f" Only {len(order)} of {len(rows)} companies pass." if few else ""),
            f"The opposite is {wild['name']}: its yearly growth ran from {AY.share(min(wild['yearly'].values()))} to {AY.share(max(wild['yearly'].values()))}."]
    facts = [lead.replace("*", "")] + [f"{r['name']}: growth per year {AY.share(r['growth'])}, revenue fell {falls(r)}, in a usual year its growth is {AY.points(0, r['swing'])} points away from its own average (NOT the distance between its best and worst year), yearly growth "
                                       + ", ".join(f"FY{y} {AY.share(v)}" for y, v in r["yearly"].items()) for r in order] + more[1:]
    return lead, more, table(["#", "Company", "Growth per year", "Years with a fall", "Swing", "Yearly growth, oldest first"], body), facts, order[:3], "growth", rows, missing


RANKING = re.compile(r"\bby (growth|last|margin|operating|cash|debt|sales|profit), (highest|lowest) first$")


def about_order(agent, question, plan, year):
    """Companies in the order of one measure, as question_reader.py asks for it: "companies of the Energy sector by debt, lowest first". "Energy companies mein kis par karza sab se kam hai?"
    got the strongest companies instead (2 Jan 2027)."""
    m = RANKING.search(question)
    names = plan.sectors or S.all_sectors()
    rows, missing = [], []
    for s in names:
        mine, gone = group(agent, S.companies_in(s, agent.db), year=year)
        rows, missing = rows + mine, missing + gone
    key, low = m[1], m[2] == "lowest"
    rows = [{**r, "sales": r["revenue"], "profit": None if r["margin"] is None or r["revenue"] is None else r["margin"] * r["revenue"]} for r in rows]
    order = sorted((r for r in rows if r[key] is not None), key=lambda r: r[key], reverse=not low)
    if len(order) < 2:
        return None
    where, words, first = f"the {' and '.join(names)} sector" if plan.sectors else f"all {len(rows)} companies", measure_of(key)[0], order[0]
    equal = [r["name"] for r in order[1:] if show(key, r[key]) == show(key, first[key])]
    lead = (f"**{first['name']}** has the {'lowest' if low else 'highest'} {words} of {where}: {show(key, first[key])} (FY{first['year']})" + (f", practically level with {' and '.join(equal)}" if equal else "")
            + f". Next come {', '.join(r['name'] + ' (' + show(key, r[key]) + ')' for r in order[1:4])}. At the other end stands {order[-1]['name']} with {show(key, order[-1][key])}.")
    none = [r["name"] for r in rows if r[key] is None]
    more = [f"Without a figure: {', '.join(none)}" + (", because what they owe is more than what they own (negative equity), so they carry MORE debt than any in the list." if key == "debt" else ".")] if none else []
    if key == "debt":
        more.append("Liabilities/equity counts all liabilities, not only loans: 0.7x means 70 cents owed for every dollar that belongs to the owners.")
    shown = order if plan.sectors else order[:10]
    body = [[i, r["name"], show(key, r[key]), f"FY{r['year']}", show("growth", r["growth"]), show("margin", r["margin"])] for i, r in enumerate(shown, 1)]
    facts = [lead.replace("*", "")] + [f"{i}. {r['name']}: {words} {show(key, r[key])} (FY{r['year']})" for i, r in enumerate(shown, 1)] + more
    return lead, more, table(["#", "Company", words[0].upper() + words[1:], "Year", "Growth per year", "Net margin"], body), facts, order[:3], key, rows, missing


ABOUT = {"order": about_order, "sectors": about_sectors, "average": about_average, "company": about_company, "stable": about_stable}


# ---------- the explanation ----------

SYSTEM = """You are a senior equity analyst who explains sectors and companies to a reader without a finance background. You get FACTS [D1],
computed in Python from SEC data, and SOURCES [S1], [S2] ..., management's own sentences from the 10-K filings about why a result moved.
The reader has already seen the answer and a table with all figures. Write exactly these two parts, with these headings:

**Reasons**
One point for each of these companies: {names}. Each starts with "- **name of the company:** ", two or three sentences: what in its business
explains its place, taken from ITS OWN sources, ending with their tags. Leave a company out if its sources explain nothing.

**What it means**
Three to five sentences of your own reading: what the leaders have in common, whether the difference looks lasting or one-off, and what an
investor should watch. Say plainly what you conclude; bring in no new event.

Rules:
1. Plain words, no quotations. A cause needs a source that states it. Never use a source of one company for another.
2. FACTS decide what is high, low, rising or falling. Name the year of a cause (FY2025).
3. A reason for one segment or region is a reason for that part: name it.
4. Copy every figure exactly, with its unit, and calculate nothing. The difference of two percentages is in points.
5. Tags only like this: [S1][S4].
6. Write in the language of the question, Latin alphabet only. Roman Urdu is the everyday Urdu of Pakistan: wajah, asar, zyada, kam hona,
   umeed, aham; not Hindi words such as mukhya, sambhavna, anya. No investment disclaimer."""


def sources(speak, key):
    """Management's sentences on the last two years of each company, the newest first."""
    out = []
    for r in dict((r["company"], r) for r in speak).values():
        for y, want in ((r["year"], 5), (r["year"] - 1, 2)):
            out += WY.as_sources(WY.library(r["company"], y, None, measure_of(key)[3], want), r["company"])
    return out


def own_sources_only(text, srcs):
    """A point about one company may cite only that company's filings. (text, what was taken out)"""
    owner, kept, gone = {s["tag"]: s["company"] for s in srcs}, [], []
    for line in text.split("\n"):
        m = re.match(r"\s*[-*\u2022]\s+\*\*([^*]+?):?\*\*", line)
        tags = {owner[t] for t in re.findall(r"\[(S\d+)\]", line) if t in owner}
        if m and tags and any(o.lower() not in m[1].lower() and m[1].strip(": ").lower() not in o.lower() for o in tags):
            gone.append(line.strip() + "  << source of another company")
        else:
            kept.append(line)
    return "\n".join(kept), gone


def answer(question, client, chain, cache, agent, plan=None, log=print):
    """An entry like the other parts of the system give, or None when the question is not about a sector as a whole."""
    t0 = time.time()
    plan = plan or Q.rules_plan(question)
    kind = question_kind(question, plan)
    if not kind:
        return None
    year = plan.years[0] if len(plan.years) == 1 and plan.years[0] in Q.COVERED_YEARS else None
    found = ABOUT[kind](agent, question, plan, year)
    if not found:
        return None
    lead, more, tab, facts, speak, key, rows, missing = found
    basis = f"Basis: {period(rows)}; SEC-checked figures. [D1]"
    if missing:
        basis += f" Left out, no complete recent figures: {', '.join(missing)}."
    srcs = sources(speak, key)
    for i, s in enumerate(srcs, 1):
        s["tag"] = f"S{i}"
    facts = "\n".join(f"- {x}" for x in facts)
    entry = {"question": question, "kind": f"sector_{kind}", "structured": True, "comparison": kind != "company", "retrieval_matched": True, "not_stated": False,
             "sources": [{"tag": "D1", "company": ", ".join(plan.sectors) or "All sectors", "year": f"FY{max(r['year'] for r in rows)}", "section": "SEC-checked figures, computed in Python",
                          "pages": [], "type": "structured", "text": facts}] + srcs}
    said, used, cached, gone = "", None, False, []
    if srcs:
        blocks = "\n\n".join(f"[{s['tag']}] {s['company']} | FY{s['year']} | {s['section']}\n{s['text']}" for s in srcs)
        prompt = f"FACTS [D1]:\n{facts}\n\nSOURCES:\n\n{blocks}\n\nQUESTION: {question}"
        system = SYSTEM.format(names=", ".join(dict.fromkeys(r["name"] for r in speak)))
        k = A.Cache.key("sector-v1|" + system, prompt)
        hit = cache.get(k)
        if isinstance(hit, dict) and hit.get("text"):
            said, used, cached = hit["text"], hit.get("model"), True
        else:
            budget, wait = getattr(chain, "max_tokens", None), getattr(chain, "timeout", None)
            chain.max_tokens, chain.timeout = 6000, 150
            try:
                used, said = chain.generate(client, prompt, system=system, log=lambda m: log(f"    ({m})"))
                if said and not said.endswith(A.TRUNCATED):
                    cache.put(k, {"text": said, "model": used})
            except (A.DailyQuota, A.NetworkDown):            # the numbers need no model
                said = ""
                entry["notice"] = "no model for the reasons"
            finally:
                chain.max_tokens, chain.timeout = budget, wait
        said, other = own_sources_only(WY.tidy(said), srcs)
        said, gone = WY.checked(said, prompt, {s["tag"] for s in entry["sources"]}, {}, facts)
        gone += other
    text = "\n\n".join(x for x in (f"{lead} [D1]", " ".join(more), tab, said, basis) if x)
    cited = set(re.findall(r"\[([SD]\d+)\]", text))
    entry.update(answer=re.sub(r"\n{3,}", "\n\n", text), model=used, cached=cached, removed=gone, seconds=round(time.time() - t0, 2),
                 citations=[{"tag": s["tag"], "company": s["company"], "year": s["year"], "type": s["type"], "page": A.page_str(s["pages"]), "section": s["section"]}
                            for s in entry["sources"] if s["tag"] in cited])
    return entry


# ---------- the report for checking ----------

REPORT = ("Which sector grows fastest?", "Which sector is the most profitable?", "Which company has the most stable growth?")


def report(agent):
    out = []
    ask = [*REPORT, *(f"{q} {s} sector" for s in S.all_sectors() for q in ("Average revenue growth of the", "Average net margin of the", "Most stable growth companies in the"))]
    for q in ask:
        plan = Q.rules_plan(q)
        kind = question_kind(q, plan)
        found = ABOUT[kind](agent, q, plan, None) if kind else None
        out.append(f"### {q}   ({kind})\n" + ("NO ANSWER\n" if not found else "\n".join([found[0], *found[1], found[2]] + ([f"left out: {', '.join(found[7])}"] if found[7] else [])) + "\n"))
    return "\n".join(out)


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("question", help='a question, or the word "report"')
    ap.add_argument("--db", default=str(here / "facts.db"))
    a = ap.parse_args()
    agent = AG.Agent(a.db)
    if a.question == "report":
        text, path = report(agent), here / "eval" / "sector_report.md"
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(text.split("### Average")[0] + f"\n{text.count('### ')} questions, {text.count('NO ANSWER')} without an answer -> {path}")
        return
    A.load_env()
    client = A.make_client()
    entry = answer(a.question, client, A.build_chain(client), A.Cache(str(here / "answer_cache.json")), agent)
    if entry is None:
        print("-> not a question about a whole sector: another part of the system answers it")
        return
    print(f"\n{entry['answer']}\n\nmodel: {entry['model']}   cached: {entry['cached']}   {entry['seconds']} s\n\nSOURCES")
    for c in entry["citations"]:
        print(f"  [{c['tag']}] {c['company']} {c['year']}  p. {c['page']}  {str(c['section'])[-70:]}")
    for x in entry["removed"]:
        print(f"  TAKEN OUT: {x}")


if __name__ == "__main__":
    main()
