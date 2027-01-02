"""
analyst.py  -  Step 6: the analyst-style answer (Sir's requirement: generation and analysis, not only retrieval).

agent.py computes every number in Python from the SEC-checked financials (growth, margins, free cash flow,
leverage, red flags, sector scores). This module adds each company's own words from its 10-K (why the numbers
moved, what the risks are) and has the LLM write a long, structured answer from those facts only:

    ## Verdict             the answer to the question in three or four sentences                        (LLM)
    ## Analysis            each company: growth, profitability, cash, balance sheet, risks -- numbers from
                           FACTS [F], reasons from the filings [S1], [S2] ...                           (LLM)
                           and a table of the companies side by side                                    (Python)
    ## How we reached this years, measures, weights, scores and how each stance follows                 (Python)
    ## Red flags           the computed warnings, explained                                             (LLM)
    ## Recommendation      one stance per company (Buy / Hold / Hold, watch closely / Avoid) from a fixed rule on
                           the numbers: the reason (LLM) and what would change it (Python)

What follows from a fixed rule is written by Python: the model called weights of 40, 30 and 30 percent "equally
weighted" and said that only three red flags would end a Buy (29 Dec 2026). Python also works out WHY a net margin moved
(operations, income tax, or interest and investments), because the model blamed costs for a fall that came from tax.

Before the answer is returned it is checked sentence by sentence. Python tests what it can compute: numbers that are in
neither FACTS nor SOURCES, places ("lowest leverage"), "more than doubled", the direction of a margin, inventory that
"helped" a profit, a big margin move that is not mentioned, the stance. A second model call tests causes and
comparisons. Only the wrong sentences are written again (asking for the whole answer again left "more than doubling"
for +90% standing, 29 Dec 2026), Python tests the result, and a sentence that stays wrong is taken out.

The LLM should write no number that is not in FACTS or the passages, and adds no "not financial advice" line
(Sir: advice without a disclaimer; the method section states the basis). The table and the sources are returned
as data for the web app.

    python STAGE_1/analyst.py "tech mein top 5 companies kaun si hain"
    python STAGE_1/analyst.py "Should I invest in Apple?"
    python STAGE_1/analyst.py "Compare Visa and Mastercard" --rules-only

answer(question, retriever, client, chain, cache, agent, plan=None) -> entry dict, or None when the question is
for the ordinary pipeline (a single figure, a reason, a definition): the caller then uses answer.answer_one.
"""
import argparse
import hashlib
import re
import sqlite3
import sys
import time
from collections import namedtuple

import agent as AG
import analysis as AN
import answer as A
import company_names as CN
import query_understanding as Q
import retriever as R
import sec_facts as SF
import sectors as S

VERSION = "analyst-v11"
TOOLS = ("sector_rank", "company_analysis", "compare", "advice")
MAX_COMPANIES = 5          # passages are fetched for the first five companies of a ranking
ANSWER_TOKENS = 9000       # a long answer plus the model's own thinking; the pipeline's default (2048) cuts it off
THINKING = "medium"        # on "low" it wrote "Meta ranks second on growth" with AMD's higher figure in the same list
SECONDS = 150              # per model call: more thinking takes longer than a one-line answer
MARGIN_MOVE = 0.03         # a net margin that moved 3 points in a year needs an explanation from the filing
STANCES = {"strong": "Buy", "steady": "Hold", "mixed": "Hold, watch closely", "weak": "Avoid"}

SYSTEM = """You are a senior equity research analyst writing for an investor. You get FACTS, computed in Python
from SEC-checked 10-K figures, and SOURCES, passages from the companies' own 10-K filings.

The report already contains, written by Python: the verdict, and for every company its growth, net margin and cash flow with
their reasons, quoted word for word from the 10-K, its liabilities/equity, red flags and score. You write only two things: the
risks the company names, and what the whole picture means for an investor.

Rules:
1. Write in clear, professional English, whatever the language of the question. Specific sentences, no filler.
2. Take every reason, event and risk from a passage of that same company and cite it: [S1], [S2]. Never use a passage of one
   company for another, and never guess: if no passage explains something, leave it out.
3. Do not repeat the figures of FACTS (revenue, margins, cash flow, ratios, scores): they stand right above your text. A
   number may appear only when it comes from the passage you cite, exactly as it stands there. If it belongs to a segment, a
   region or a product, say so ("in the Merchant segment"), never as if it were the whole company's.
4. Do not explain why revenue, margins or cash flow moved: that is already in the report. A risk factor says what could happen,
   never why a figure moved. Never write that a passage or an explanation is missing: leave the sentence out.
5. Your text must agree with FACTS: which way revenue, margin and cash flow went. Liabilities/equity up to 1x is low, up to 3x
   moderate, above 3x high. "Red flags" are only those listed in FACTS.
6. "Cash on hand" is the money in the bank; "free cash flow" is what a year brings in. Do not mix them up.
7. Keep the STANCE given for each company; never change it and never suggest what would change it.
8. No share prices, valuations, forecasts or disclaimers. Never write "industry-leading", "market leader" or "best-in-class".
9. Use quotation marks only for one unbroken piece of a passage, copied exactly, without "..." inside. Your own words are better.
10. FACTS, SOURCES, STANCE and the names of their lines are your notes. The reader never sees them: never write these words,
   "the data shows", "flagged in the data" or "the note"."""

SECTIONS = """Write exactly this and nothing else:
## Analysis
### Company            (one block for every company, in the order of FACTS, with its name as heading)
Risks: {risks}
Investor: {investor}
## Recommendation
- **Company - STANCE:** the main reason in one sentence, without figures       (one line for every company)"""
LONG = {"risks": "three to five sentences: the main risks the company names and what they would do to sales, margins or cash",
        "investor": "three or four sentences without figures: what speaks for the company, what speaks against it, and what an investor "
                    "should watch"}
BRIEF = {"risks": "two sentences: the main risks the company names and what they would do",
         "investor": "one or two sentences without figures: what this means for someone thinking of investing"}


def stance(signal):
    """'strong: among the best in its group' -> 'Buy'"""
    return STANCES.get((signal or "steady").split(":")[0].strip(), "Hold")


NTH = ["", "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"]


def nth(n):
    """1 -> "first"; from 11 on "11th"."""
    return NTH[n] if n < len(NTH) else f"{n}{'th' if 10 < n % 100 < 14 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


MEASURED = (("growth", lambda p: p["revenue_cagr"], True), ("margin", lambda p: p["avg_net_margin"], True),
            ("cash", lambda p: p["latest"]["fcf_margin"], True),
            ("debt", lambda p: float("inf") if p["latest"]["negative_equity"] else p["latest"]["leverage"], False))


def measure_ranks(profiles, company):
    """{"growth": (place, how many), ...} of a company inside its sector."""
    out = {}
    for key, get, high in MEASURED:
        vals = {p["company"]: get(p) for p in profiles if get(p) is not None}
        if company in vals and len(vals) >= 5:
            mine = vals[company]
            out[key] = (1 + sum((v > mine) if high else (v < mine) for v in vals.values()), len(vals))
    return out


def sector_view(agent, company, years):
    """(profile, sector, score, places) of a company inside its own sector; places = {"overall": (2, 10), ...}.
    The stance always uses this score, so a company gets the same stance whatever it is compared with (a score
    inside a pair only says who is ahead)."""
    sector = next((x for x in S.all_sectors() if company in S.companies_in(x, agent.db)), None)
    peers = S.companies_in(sector, agent.db) if sector else []
    if len(peers) >= AG.MIN_PEERS:
        ranking = AN.scorecard(agent.panel(), peers, years)["ranking"]
        for i, r in enumerate(ranking, 1):
            if r["company"] == company:
                places = {"overall": (i, len(ranking))}
                for key, words in (("growth", "revenue growth per year"), ("profitability", "average net margin"),
                                   ("strength", "strength")):
                    places[words] = (1 + sum(x[key] > r[key] for x in ranking), len(ranking))
                r["profile"]["ranks"] = measure_ranks([x["profile"] for x in ranking], company)
                return r["profile"], sector, r["score"], places
    return AN.profile(agent.panel(), company, years), sector, None, {}


def share(v):
    return "n/a" if v is None else f"{round(100 * v, 1) + 0.0:.1f}%"       # + 0.0: never "-0.0%"


def points(old, new):
    """The change of a share in points, from the two figures as they are shown: 19.8% to 7.6% is -12.2, not -12.3, or a
    reader (and the reviewing model) finds a mistake that is none (Hershey, 29 Dec 2026)."""
    return round(round(100 * new, 1) - round(100 * old, 1), 1) + 0.0


def moved(words, old, new, show, in_points=False):
    """"revenue rose from $24.11B to $45.90B (+90%)": the direction and the size, so the model works out neither."""
    x, y = show(old), show(new)
    if x == y:
        return f"{words} stayed at {x}"
    if in_points:
        return f"{words} {'rose' if new > old else 'fell'} from {x} to {y} ({points(old, new):+.1f} points)"
    pct = 100 * (new - old) / old if old > 0 < new else None
    if pct is not None and abs(pct) < 0.5:
        return f"{words} was flat at {y} (after {x})"
    return f"{words} {'rose' if new > old else 'fell'} from {x} to {y}" + (f" ({pct:+.0f}%)" if pct is not None else "")


TAX = "IncomeTaxExpenseBenefit"
PARTS = {"operations": re.compile(r"\boperat|\bcosts?\b|\bexpenses?\b|\bgross margin", re.I),
         "income tax": re.compile(r"\btax", re.I),
         "interest, investments and other items": re.compile(r"\binterest\b|\binvestments?\b|\bother (?:income|items|expense)|"
                                                            r"\bgains?\b|\bone-(?:off|time)\b|\bequity securities\b", re.I)}
BEFORE_TAX = "profit before tax"
_FIGURES = {}


def figures(db):
    """The SEC figures of every 10-K (sec_facts.py), opened once; None when the data is not there."""
    if db not in _FIGURES:
        try:
            _FIGURES[db] = SF.Figures(sqlite3.connect(f"file:{db}?mode=ro", uri=True, check_same_thread=False))
        except sqlite3.Error:
            _FIGURES[db] = None
    return _FIGURES[db]


def own_figures(db, company, year):
    """The figures of the 10-K of one year, each with the year before as the SAME filing shows it; [] when missing."""
    try:
        return [f for f in figures(db).of(company, year) if f["unit"] == "USD"]
    except (sqlite3.Error, AttributeError):
        return []


def close(a, b, by=0.005):
    return a is not None and b not in (None, 0) and abs(abs(a) - abs(b)) <= by * abs(b)


# Cash flow lines that may continue a missing capital spending or operating cash flow figure.
CONTINUES = {"capex": re.compile(r"^(?:Payments(?:To|For)(?:Acquire|Explore|Develop|Purchase|Capital|Construct|Productive|Additions|Property)|SegmentExpenditureAdditionToLongLivedAssets$)", re.I),
             "operating_cash_flow": re.compile(r"^NetCashProvidedByUsedInOperatingActivities", re.I)}
# NextEra's cash flow statement splits capital spending into Florida Power & Light and the rest of the group. The figure
# in the data is the first part only (about $8 billion of some $25 billion), so its free cash flow looked like +$5.27
# billion and helped it to a Buy (answers A07 and A08, 29 Dec 2026). No free cash flow is better than a wrong one: without
# the printed total (below) it has none.
PARTIAL_CAPEX = {"NextEra Energy": "its cash flow statement splits capital spending into several lines, and our data holds "
                                   "only one of them"}
TOTAL_CAPEX = {"NextEra Energy": re.compile(r"^(?:total )?capital expenditures (?:acquisitions )?independent power and other investments and nuclear fuel purchases$")}
# Spending that a company prints in a line of its own beside "capital expenditures". Found on 1 Jan 2027 by laying the figure of all
# 110 companies beside the printed statement: FIS spent $154 million on equipment and $835 million on software, Fiserv prints both in one
# line. "Cash left after all investments" has to count both, or the two are not comparable.
MORE_CAPEX = {
    "Caterpillar": (r"^expenditures for equipment leased to others",), "EOG Resources": (r"^additions to other property plant and equipment",),
    "Fidelity National Information Services": (r"^additions to software",), "Mastercard": (r"^capitalized software",),
    "Jack Henry": (r"^computer software developed", r"^purchased software"), "Roper Technologies": (r"^capitalized software expenditures",),
    "Intuit": (r"^capitalization of internal use software",), "Western Union": (r"^payments for internal use software", r"^payments for capitalized contract costs"),
    "Schlumberger": (r"^(?:exploration data|multiclient seismic data)(?: costs)? capitalized", r"^aps investments"), "Darden Restaurants": (r"^purchases of capitalized software",),
    "Comcast": (r"^cash paid for intangible assets",)}
SPENDING = re.compile(r"^(?:cash flows? )?(?:from )?(?:investing activities )?(?:capital expenditures|purchases (?:of|related to) property|additions to property)")


def printed_cash_flow(db, company):
    """{filing year: [(row, {year: dollars})]}: the lines of a company's printed cash flow statements (facts_db.py). The unit of a table is
    sometimes wrong in the data (Clorox: "(220) thousands"), so the scale is the one at which the filing's operating cash flow is the SEC's."""
    out = {}
    try:
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as con:
            known = {int(y): abs(v) for y, v in con.execute("SELECT fiscal_year, value FROM financials WHERE company=? AND metric='operating_cash_flow' "
                                                            "AND value IS NOT NULL", (company,)) if v}
            tables = {}
            for tid, year, title, section, row, col, v in con.execute(
                    "SELECT t.id, t.year, t.title, t.section, f.row_norm, f.col_year, f.value_num FROM facts f JOIN tables t ON t.id = f.table_id "
                    "WHERE t.company=? AND f.pct=0 AND f.col_year IS NOT NULL AND f.value_num IS NOT NULL ORDER BY t.id, f.rowid", (company,)):
                if re.search(r"cash ?flow", f"{title} {section}", re.I):
                    tables.setdefault((year, tid), {}).setdefault(row or "", {}).setdefault(int(col), abs(v))
    except sqlite3.Error:
        return {}
    for year in {y for y, _ in tables}:
        mine = [(row, cells) for (y, _), rows in tables.items() if y == year for row, cells in rows.items()]
        scale = next((k for row, cells in mine if "operating activities" in row for k in (1e6, 1e3, 1.0)
                      for y, v in cells.items() if close(v * k, known.get(y), 0.0006)), None)
        if scale:
            out[year] = [(row, {y: v * scale for y, v in cells.items()}) for row, cells in mine]
    return out


def printed(rows, rx, year):
    """The amount of a line for a year: from the filing of that year, else from a later one, which shows it again."""
    for filed in sorted(y for y in rows if year <= y <= year + 2):
        for row, cells in rows[filed]:
            if re.search(rx, row) and year in cells:
                return cells[year]
    return None


def complete(agent):
    """Fills missing capital spending and operating cash flow of recent years. A company sometimes changes the name of
    the line (ConocoPhillips after FY2022), and then our data stops. The next 10-K shows last year's figure next to the
    new one: a line whose last-year figure is the one we know is the same line under another name."""
    if getattr(agent, "completed", False) or not hasattr(agent, "panel"):
        return
    agent.completed = True
    for c, by_year in agent.panel().items():
        complete_one(agent.db, c, by_year)


def complete_one(db, c, by_year):
    """complete() for one company: {year: {metric: value}} is filled in place."""
    years = sorted(y for y, r in by_year.items() if r.get("revenue") is not None)[-8:]
    if c in PARTIAL_CAPEX:
        rows = printed_cash_flow(db, c)
        for y, row in by_year.items():
            row.pop("capex", None)
            total = printed(rows, TOTAL_CAPEX[c], y) if y in years else None
            if total:
                row["capex"] = total
        return
    for y in years[1:]:
        for metric, rx in CONTINUES.items():
            old = by_year.get(y - 1, {}).get(metric)
            if by_year[y].get(metric) is None and old:
                same = {round(f["now"]) for f in own_figures(db, c, y)
                        if rx.search(f["concept"]) and close(f["before"], old)}
                if len(same) == 1:
                    by_year[y][metric] = float(same.pop())
    if c in MORE_CAPEX or any(by_year[y].get("capex") is None for y in years):
        fill_printed(by_year, years, printed_cash_flow(db, c), MORE_CAPEX.get(c, ()))


def whole_capex(db, company):
    """{year: capital spending in all its lines}, for the tool that answers a single number (financials_db.py)."""
    by_year = AN.load_panel(db, [company]).get(company, {})
    complete_one(db, company, by_year)
    recent = sorted(y for y, r in by_year.items() if r.get("revenue") is not None)[-8:]      # older years hold one line only
    return {y: abs(r["capex"]) for y, r in by_year.items() if r.get("capex") is not None and (company not in MORE_CAPEX or y in recent)}


def fill_printed(by_year, years, rows, more):
    """What the SEC data lacks, from the printed statement: first the years without a figure, then the lines beside it."""
    line = {}                                                # {year: the name of the line that holds the figure we know}
    for y in years:
        v, own = by_year[y].get("capex"), [r for r in rows.get(y, []) if SPENDING.search(r[0]) and y in r[1]]
        if v is None:
            old = by_year.get(y - 1, {}).get("capex")
            found = {c[y] for row, c in own if old and (close(c.get(y - 1), old) or row == line.get(y - 1))}
            if len(found) == 1:
                v = by_year[y]["capex"] = found.pop()
        line[y] = next((row for row, c in own if v and close(c[y], v)), None)
    for y in reversed(years[:-1]):                           # Nvidia FY2021: the filing of FY2022 shows it again
        new = by_year.get(y + 1, {}).get("capex")
        if by_year[y].get("capex") is None and new:
            found = {c[y] for row, c in rows.get(y + 1, []) if SPENDING.search(row) and y in c and close(c.get(y + 1), new)}
            if len(found) == 1:
                by_year[y]["capex"] = found.pop()
    for y in years if more else ():
        extra = [printed(rows, rx, y) for rx in more]
        if by_year[y].get("capex") is not None and any(extra):
            by_year[y]["capex"] = abs(by_year[y]["capex"]) + sum(x for x in extra if x)


def tax_shares(db, company, rows):
    """{fiscal year: income tax as a share of revenue} for the first year and the last two, from each year's own 10-K."""
    out, ys = {}, sorted(rows)
    for y in dict.fromkeys(ys[:1] + ys[-2:]):
        tax = next((f["now"] for f in own_figures(db, company, y) if f["concept"] == TAX), None)
        if tax is not None and rows[y]["revenue"]:
            out[y] = tax / rows[y]["revenue"]
    return out


def restated(agent, company, p):
    """[(year, old figure, new figure)]: years whose revenue the next 10-K shows again, 5% or more away. A business was
    sold, split off or moved to discontinued operations, so the two 10-Ks are not like for like: Kimberly-Clark's
    revenue "fell 18%" in FY2025 only because FY2024 still counted the part it is selling (answer A05)."""
    out = []
    for y in sorted(p["rows"])[1:]:
        now, was = p["rows"][y]["revenue"], p["rows"].get(y - 1, {}).get("revenue")
        if not now or not was:
            continue
        again = [f["before"] for f in own_figures(agent.db, company, y)
                 if close(f["now"], now) and f["before"] and re.search(r"revenue|sales", f["concept"], re.I)]
        if again and not any(close(x, was, 0.05) for x in again) and 0.3 < again[0] / was < 3:
            out.append((y - 1, was, again[0]))
    return out


def jumps(agent, company, p):
    """[(year, revenue before, revenue, goodwill before, goodwill)]: a year whose revenue rose by more than half. When
    goodwill grew by 30% of that rise or more, a merger is behind it (Warner Bros Discovery). A small rise says little:
    Nvidia bought companies in FY2026, but most of its $85 billion more revenue is its own."""
    out, rows = [], p["rows"]
    for y in sorted(rows)[1:]:
        a, b = rows.get(y - 1, {}).get("revenue"), rows[y]["revenue"]
        if a and b and a > 0 and b > 1.5 * a and y - 1 >= (p.get("growth_base") or min(rows)):
            good = next(((f["before"], f["now"]) for f in own_figures(agent.db, company, y)
                         if f["concept"] == "Goodwill" and f["before"]), None)
            out.append((y, a, b) + (good if good and good[1] - good[0] > 0.3 * (b - a) else (None, None)))
    return out


def margin_bridge(rows, tax, base=None):
    """Why the net margin moved in the latest year (or since the year `base`), in points of revenue: [(part, points, share
    before, share now)], the biggest push in the direction of the move first. Net margin = operating margin - tax share +
    everything else (interest, investments, one-off gains, businesses sold). None when a figure is missing. Alphabet
    2017: tax -7.9 of -10.2 points; 2022: investments -5.9, operations -4.1."""
    y = max(rows)
    base = y - 1 if base is None else base
    a, b = rows[y], rows.get(base) or {}
    if None in (a.get("net_margin"), b.get("net_margin")) or y not in tax or base not in tax:
        return None
    way = 1 if a["net_margin"] >= b["net_margin"] else -1
    if None in (a.get("operating_margin"), b.get("operating_margin")):       # Chevron, ConocoPhillips, Nike print no operating income
        old, new = b["net_margin"] + tax[base], a["net_margin"] + tax[y]
        return sorted([(BEFORE_TAX, new - old, old, new), (list(PARTS)[1], tax[base] - tax[y], tax[base], tax[y])], key=lambda t: -way * t[1])
    rest = [r["net_margin"] - r["operating_margin"] + tax[k] for r, k in ((b, base), (a, y))]
    names = list(PARTS)
    parts = [(names[0], a["operating_margin"] - b["operating_margin"], b["operating_margin"], a["operating_margin"]),
             (names[1], tax[base] - tax[y], tax[base], tax[y]), (names[2], rest[1] - rest[0], rest[0], rest[1])]
    return sorted(parts, key=lambda t: -way * t[1])


def part_words(part, old, new):
    if part == "operations":
        return f"operating margin {share(new)} after {share(old)}"
    if part == BEFORE_TAX:
        return f"about {share(new)} of revenue after {share(old)}"
    if part == "income tax":
        if old < 0 <= new:
            return f"tax took {share(new)} of revenue; in the year compared with it was a benefit of {share(-old)} of revenue"
        if new < 0 <= old:
            return f"tax was a benefit of {share(-new)} of revenue after taking {share(old)}"
        return f"tax took {share(new)} of revenue after {share(old)}"
    sold = ", which can also be profit from a business that was sold" if max(abs(old), abs(new)) > 0.2 else ""
    return f"{share(new)} of revenue after {share(old)}{sold}"


def bridge_line(name, rows, parts, base=None):
    y = max(rows)
    over = "" if base is None else f" over the whole period since FY{base}"
    return (f"Reason for the net margin change, {name} FY{y}{over}: net margin "
            f"{points(rows[y - 1 if base is None else base]['net_margin'], rows[y]['net_margin']):+.1f} points = "
            + ", ".join(f"{part} {100 * d:+.1f} points ({part_words(part, old, new)})" for part, d, old, new in parts)
            + f". Main reason: {parts[0][0]}")


def company_facts(p, bridge=None, period=None, again=(), leaps=()):
    """Year-by-year figures and the direction of each change, so the model never has to work them out."""
    name, rows, last = R.display_name(p["company"]), p["rows"], p["last_year"]
    out, first = [], min(rows)
    for y in sorted(rows):
        r = rows[y]
        lev = "negative equity" if r["negative_equity"] else (f"{r['leverage']:.1f}x" if r["leverage"] else "n/a")
        out.append(f"{name} FY{y}: revenue {AN.money(r['revenue'])}, net income {AN.money(r['net_income'])}, net margin "
                   f"{share(r['net_margin'])}, free cash flow {AN.money(r['fcf'])} (margin {share(r['fcf_margin'])}), "
                   f"liabilities/equity {lev}")
    for label, base in (("last year", last - 1), (f"FY{first}", first)):
        old, new, parts = rows.get(base), rows[last], []
        if not old or base == last:
            continue
        for key, words, show in (("revenue", "revenue", AN.money), ("net_income", "net income", AN.money),
                                 ("net_margin", "net margin", share), ("fcf", "free cash flow", AN.money)):
            if old[key] is not None and new[key] is not None:
                parts.append(moved(words, old[key], new[key], show, key == "net_margin"))
        if old.get("leverage") and new.get("leverage"):
            parts.append(moved("liabilities/equity", old["leverage"], new["leverage"], lambda v: f"{v:.1f}x").split(" (")[0])
        out.append(f"Change, {name} FY{last} against {label}: " + ", ".join(parts))
    now, was, start = (rows.get(y, {}).get("net_margin") for y in (last, last - 1, first))
    if None not in (now, was) and abs(now - was) >= MARGIN_MOVE:
        out.append(f"Large change, {name}: " + moved("net margin", was, now, share, True) + f" between FY{last - 1} and FY{last}")
    if bridge and share(now) != share(was):
        out.append(bridge_line(name, rows, bridge))
    if period:
        out.append(bridge_line(name, rows, period, first))
    if None not in (now, was, start) and len({share(now), share(was), share(start)}) == 3 and (now - was) * (now - start) < 0:
        out.append(f"Two directions, {name}: the FY{last} net margin of {share(now)} is {'above' if now > was else 'below'} "
                   f"last year's {share(was)} but {'above' if now > start else 'below'} FY{first}'s {share(start)}")
    for y, old, new in again:
        line = (f"Not like for like, {name}: the FY{y} 10-K showed revenue of {AN.money(old)}, but the FY{y + 1} 10-K shows "
                f"{AN.money(new)} for the same year, usually because a business was sold, split off or is held for sale")
        if y == last - 1:
            line += f"; on the same basis {moved('revenue', new, rows[last]['revenue'], AN.money)} in FY{last}: use this change"
        out.append(line)
    for y, old, new, g0, g1 in leaps:
        out.append(f"One big step, {name}: revenue rose {100 * (new - old) / old:.0f}% in FY{y} alone, from {AN.money(old)} to "
                   f"{AN.money(new)}" + (f", and goodwill from {AN.money(g0)} to {AN.money(g1)}, so part of it was bought in a "
                                         f"merger or acquisition" if g1 else "") + "; it lifts the growth per year")
    if p.get("fcf_year") == last and cash_parts(p, last):
        out.append(f"Behind the free cash flow, {name} FY{last}: {cash_parts(p, last)}")
    if p["avg_net_margin"] is not None:
        out.append(f"{name} average net margin FY{first}-FY{last}: {share(p['avg_net_margin'])}")
    if p.get("fcf_year") is None:
        why = PARTIAL_CAPEX.get(p["company"], "the data has no trusted figure")
        out.append(f"No free cash flow, {name}: {why}. Say in one sentence that it is not known; do not call its cash flow strong or weak")
    elif p["fcf_year"] != last:
        out.append(f"Old figure, {name}: the free cash flow is FY{p['fcf_year']}'s, not FY{last}'s; name that year whenever you use it")
    return out


def own_year_names(company, year):
    """Lowe's calls the year that ended in January 2026 "fiscal 2025": the answer said "no commentary is given for FY2026"
    next to the passage that explains it."""
    if company not in A.fiscal_naming_info()[0]:
        return []
    name = R.display_name(company)
    return [f"Year names, {name}: in its passages \"fiscal {year - 1}\" is our FY{year}; always write FY{year} for it"]


def last_year_growth(p):
    """Revenue growth in the latest year, like for like when the company restated the year before."""
    was, now = p.get("restated_last"), p["rows"][p["last_year"]]["revenue"]
    return (now - was) / was if was and now else AG.yoy(p)


MEASURES = (("revenue growth per year", lambda p: p["revenue_cagr"], share, True),
            ("last-year revenue growth", last_year_growth, share, True),
            ("latest net margin", lambda p: p["latest"]["net_margin"], share, True),
            ("latest free-cash-flow margin", lambda p: p["latest"]["fcf_margin"], share, True),
            ("lowest liabilities/equity", lambda p: p["latest"]["leverage"],
             lambda v: "n/a" if v is None else f"{v:.1f}x", False))


def places_in(profiles):
    """{measure: [(company, shown value)]}, best first, over the companies of this answer."""
    out = {}
    for words, get, show, high in MEASURES:
        vals = sorted(((get(p), R.display_name(p["company"])) for p in profiles if get(p) is not None), reverse=high)
        if len(vals) >= 2:
            out[words] = [(n, show(v)) for v, n in vals]
    return out


def leaders(places):
    """'Who leads' lines with every place spelled out, so the model copies a place instead of working it out."""
    return [f"Who leads, {words}: " + ", ".join(f"{nth(i)} {n} {v}" for i, (n, v) in enumerate(vals, 1))
            for words, vals in places.items()]


# ---------- the figures in words ----------
# Reading 60 answers showed where the model slips: it explains five years with the reason of one, calls -7.9 points "$7.9
# million", takes cash on hand for cash flow. These sentences follow from the figures, so Python writes them.

def money(v):
    return spell(AN.money(v))


def change(old, new):
    """"(+16%)" between two positive amounts, else ""."""
    if old and old > 0 and new >= 10 * old:
        return f" ({new / old:.0f} times as much)"
    return f" ({100 * (new - old) / old:+.0f}%)" if old and old > 0 < new and abs(100 * (new - old) / old) >= 0.5 else ""


def because(part, d, old, new, base):
    """One part of a margin change in plain words. `base` names the year compared with."""
    if part == "operations":
        return f"the operating margin {'rose' if d > 0 else 'fell'} from {share(old)} to {share(new)}"
    if part == BEFORE_TAX:
        return f"the profit before tax {'rose' if d > 0 else 'fell'} from about {share(old)} to {share(new)} of revenue"
    if part == "income tax":
        if old < 0 <= new:
            return f"the tax benefit of {base} ({share(-old)} of revenue) was gone and tax took {share(new)}"
        if new < 0 <= old:
            return f"tax turned into a benefit of {share(-new)} of revenue after taking {share(old)} in {base}"
        if new < 0:
            return f"the tax benefit was {'larger' if d > 0 else 'smaller'} ({share(-new)} of revenue after {share(-old)})"
        return f"income tax took a {'smaller' if d > 0 else 'larger'} part of revenue ({share(new)} after {share(old)})"
    sold = " (this includes the profit of a business that was sold)" if max(abs(old), abs(new)) > 0.2 else ""
    return f"interest, investments and other items {'added' if d > 0 else 'cost'} {abs(100 * d):.1f} points compared with {base}{sold}"


def growth_text(p, again, leaps):
    rows, last, first = p["rows"], p["last_year"], min(p["rows"])
    now, was, start = rows[last]["revenue"], rows.get(last - 1, {}).get("revenue"), rows[first]["revenue"]
    out = []
    if was:
        same = AN.money(now) == AN.money(was) or abs(now - was) < 0.005 * was
        out.append(f"Revenue was flat at {money(now)} in FY{last} after {money(was)} in FY{last - 1} [F]." if same else
                   f"Revenue {'rose' if now > was else 'fell'} from {money(was)} in FY{last - 1} to {money(now)} in FY{last}{change(was, now)} [F].")
        near = next((x for x in again if x[0] == last - 1), None)
        if near:
            out.append(f"The two years are not like for like: the FY{last} 10-K shows only {money(near[2])} for FY{last - 1}, usually because a "
                       f"business was sold, split off or is held for sale. On the same basis {moved('revenue', near[2], now, money)} [F]."
                       if near[2] < was else
                       f"The FY{last} 10-K shows {money(near[2])} for FY{last - 1}; on the same basis {moved('revenue', near[2], now, money)} [F].")
    if start and first < last - 1:
        place = p.get("ranks", {}).get("growth")
        out.append(f"Since FY{first} it went from {money(start)} to {money(now)}{change(start, now)}"
                   + (f", or {100 * p['revenue_cagr']:+.1f}% per year" if p["revenue_cagr"] is not None else "")
                   + (f", {nth(place[0])} of {place[1]} in its sector" if place else "") + " [F].")
    far = [x for x in again if x[0] != last - 1]
    if far:
        out.append("Older years are not fully comparable: " + "; ".join(
            f"the FY{y} 10-K showed {money(a)} and the next one {money(b)} for the same year" for y, a, b in far)
            + (", usually because a business was sold or split off, or because revenue is counted differently" if all(b < a for _, a, b in far) else
               ", after a merger or a change of what is counted") + " [F].")
    if leaps and len(leaps) <= (last - first) / 2:                      # four fast years of five are no exception (Nvidia)
        years = ", ".join(f"FY{y} ({100 * (b - a) / a:+.0f}%)" for y, a, b, _, _ in leaps)
        bought = [f"FY{y}" for y, _, _, _, g in leaps if g]
        out.append(f"{'One year stands' if len(leaps) == 1 else 'Some years stand'} out and lift{'s' if len(leaps) == 1 else ''} the growth per year: "
                   f"{years}" + (f"; goodwill jumped in {', '.join(bought)}, so part of that growth came with a merger or acquisition" if bought else "") + " [F].")
    return " ".join(out)


def profit_text(p, bridge, period):
    rows, last, first = p["rows"], p["last_year"], min(p["rows"])
    now, was, start = (rows.get(y, {}).get("net_margin") for y in (last, last - 1, first))
    if now is None:
        return f"There is no trusted net margin for FY{last}."
    out, year = [], f"FY{last - 1}"
    pushes = [(part, d, because(part, d, old, new, year)) for part, d, old, new in bridge or []]
    if was is None:
        out.append(f"The net margin was {share(now)} in FY{last} [F].")
    elif abs(points(was, now)) < 0.3:
        big = [x for x in pushes if abs(x[1]) >= 0.005]
        out.append(f"The net margin was {share(now)} in FY{last}, the same as in {year} [F]." if share(now) == share(was) else
                   f"The net margin was almost unchanged at {share(now)} in FY{last} after {share(was)} in {year} [F].")
        if len(big) >= 2 and min(x[1] for x in big) < 0 < max(x[1] for x in big):
            out.append(f"Below the surface two things balanced each other: {max(big, key=lambda x: x[1])[2]}, while {min(big, key=lambda x: x[1])[2]} [F].")
    else:
        up = now > was
        out.append(f"The net margin {'rose' if up else 'fell'} from {share(was)} in {year} to {share(now)} in FY{last} ({points(was, now):+.1f} points)"
                   + (f", mainly because {pushes[0][2]}" if pushes and (pushes[0][1] > 0) == up else "") + " [F].")
        rest = [x for x in pushes[1:] if abs(x[1]) >= 0.005]
        with_, against = [x[2] for x in rest if (x[1] > 0) == up], [x[2] for x in rest if (x[1] > 0) != up]
        if with_:
            out.append(f"It also {'helped' if up else 'hurt'} that {' and that '.join(with_)} [F].")
        if against:
            out.append(f"Working the other way, {' and '.join(against)} [F].")
    if start is not None and first < last - 1:
        if abs(points(start, now)) < 0.3:
            out.append(f"That is about the level of FY{first} ({share(start)}) [F].")
        else:
            why = [because(part, d, old, new, f"FY{first}") for part, d, old, new in (period or [])[:1] if (d > 0) == (now > start)]
            out.append(f"Over the whole period since FY{first} it {'rose' if now > start else 'fell'} by {abs(points(start, now)):.1f} points, from "
                       f"{share(start)}" + (f", mainly because {why[0]}" if why else "") + " [F].")
    place = p.get("ranks", {}).get("margin")
    if p["avg_net_margin"] is not None and place:
        out.append(f"The average of these years is {share(p['avg_net_margin'])}, {nth(place[0])} of {place[1]} in its sector [F].")
    return " ".join(out)


def cash_parts(p, y):
    """What moved the free cash flow: "Cash from operations fell from ... to ..., and capital spending rose from ... to ..."."""
    (o0, c0), (o1, c1) = (p.get("spent", {}).get(k, (None, None)) for k in (y - 1, y))
    if None in (o0, c0, o1, c1):
        return ""

    def went(words, a, b):
        return f"{words} stayed at {money(b)}" if money(a) == money(b) else f"{words} {'rose' if b > a else 'fell'} from {money(a)} to {money(b)}"
    short = f"; the spending of FY{y} was higher than the cash that came in" if 0 < o1 < c1 else ""
    return f"{went('Cash from operations', o0, o1)}, and {went('capital spending', c0, c1)}{short}"


def cash_text(p):
    rows, last, first, y = p["rows"], p["last_year"], min(p["rows"]), p.get("fcf_year")
    out = []
    if y is None:
        out.append(f"Free cash flow is not shown: {PARTIAL_CAPEX.get(p['company'], 'our data has no trusted figure')}.")
    else:
        now, was, start = rows[y]["fcf"], rows.get(y - 1, {}).get("fcf"), rows[first].get("fcf")
        size = f", {share(rows[y]['fcf_margin'])} of revenue" if rows[y].get("fcf_margin") is not None else ""
        if y != last:
            out.append(f"The latest trusted free cash flow is that of FY{y}: {money(now)}{size}. Newer years are missing in our data, so the "
                       f"cash flow of FY{last} is not judged here [F].")
        elif was is None:
            out.append(f"Free cash flow was {money(now)} in FY{y}{size} [F].")
        elif now < 0 or was < 0:
            how = "stayed negative" if now < 0 and was < 0 else "turned negative" if now < 0 else "turned positive"
            more = "" if now >= 0 or was >= 0 else f", so {'less' if now > was else 'more'} cash flowed out than the year before"
            out.append(f"Free cash flow {how}: {money(now)} in FY{y}{size} after {money(was)} in FY{y - 1}{more} [F].")
        elif money(now) == money(was):
            out.append(f"Free cash flow stayed at {money(now)} in FY{y}{size} [F].")
        else:
            out.append(f"Free cash flow {'rose' if now > was else 'fell'} from {money(was)} in FY{y - 1} to {money(now)} in FY{y}{change(was, now)}{size} [F].")
        why = cash_parts(p, y) if y == last else ""
        if why:
            out.append(why + " [F].")
        if y == last and start is not None and first < last - 1:
            out.append(f"Free cash flow of FY{first} was {money(start)} [F].")
    L = rows[last]
    if L["negative_equity"]:
        out.append("Shareholders' equity is negative: liabilities exceed assets [F].")
    elif L.get("leverage") is not None:
        lev = f"{L['leverage']:.1f}x"
        before = [(z, f"{rows[z]['leverage']:.1f}x") for z in (last - 1, first) if z != last and rows.get(z, {}).get("leverage")]
        level = "low" if L["leverage"] <= 1 else "moderate" if L["leverage"] <= 3 else "high"
        if before and all(v == lev for _, v in before):
            tail = f", unchanged from {' and '.join(f'FY{z}' for z, _ in dict(before).items())}"
        else:
            tail = f", after {' and '.join(f'{v} in FY{z}' for z, v in dict(before).items())}" if before else ""
        out.append(f"Liabilities are {lev} equity{tail}, a {level} level [F].")
    return " ".join(out)


SHORT_FLAG = (("Shareholders' equity", "negative shareholders' equity"), ("Cash fell", "less cash on hand"), ("Latest trusted", "older figures than its peers"))


def short_flag(f):
    if f.startswith("Cash fell"):
        return "cash on hand fell" + f[len("Cash fell"):]
    return next((w for start, w in SHORT_FLAG if f.startswith(start)), f[:1].lower() + f[1:])


def for_and_against(p):
    """([what speaks for it], [what speaks against it]): the top and the bottom third of its sector, red flags first."""
    L, ranks = p["latest"], p.get("ranks", {})
    said = {"growth": lambda: f"revenue growth of {100 * p['revenue_cagr']:+.1f}% per year", "margin": lambda: f"an average net margin of {share(p['avg_net_margin'])}",
            "cash": lambda: f"a free-cash-flow margin of {share(L['fcf_margin'])}" + (f" (FY{p['fcf_year']})" if p.get("fcf_year") != p["last_year"] else ""),
            "debt": lambda: f"liabilities of {L['leverage']:.1f}x equity"}
    pros, cons, good = [], [short_flag(f) for f in p["red_flags"]], set()
    rows, last = p["rows"], p["last_year"]
    a, b = rows.get(last - 1, {}).get("net_margin"), rows[last]["net_margin"]
    if None not in (a, b) and b - a <= -MARGIN_MOVE and not any(f.startswith("Net margin") for f in p["red_flags"]):
        cons.append(f"a net margin that fell {abs(points(a, b)):.1f} points in FY{last}")
    a, b = rows.get(last - 1, {}).get("fcf"), rows[last].get("fcf")
    if None not in (a, b) and a > 0 and 0 <= b <= 0.6 * a:                               # Amazon FY2025: a Buy, but -77%
        cons.append(f"free cash flow that fell {100 * (a - b) / a:.0f}% in FY{last}")
    order = sorted(ranks.items(), key=lambda kv: kv[1][0] / kv[1][1])

    def place(key, k, n):
        if key != "debt":
            return f"{nth(k)} of {n}"
        return f"{'' if k == 1 else nth(k) + ' '}lowest of {n}" if k <= (n + 1) / 2 else f"{'' if k == n else nth(n + 1 - k) + ' '}highest of {n}"
    for key, (k, n) in order:
        if k <= -(-n // 3) and not (key == "debt" and L["negative_equity"]) and not (key == "cash" and p.get("fcf_year") != last):
            good.add(key)
            pros.append(f"{said[key]()} ({place(key, k, n)})")
    for key, (k, n) in reversed(order):
        flagged = (key == "debt" and (L["negative_equity"] or any(f.startswith("High leverage") for f in p["red_flags"]))) or \
                  (key == "cash" and any(f.startswith("Negative free") for f in p["red_flags"]))
        if k > n - n // 3 and not flagged:
            cons.append(f"{said[key]()} ({place(key, k, n)})")
    rest = [x for x in order if x[0] not in good and not (x[0] == "cash" and p.get("fcf_year") != last)]
    if not cons and not rest:
        cons.append("no red flag" + (" and no weak place in its sector" if order else ""))
    elif not cons:
        key, (k, n) = rest[-1]
        cons.append(f"no red flag; its weakest point is {said[key]()} ({place(key, k, n)})")
    return pros[:3], cons[:4]


ORDER = {"Buy": 0, "Hold": 1, "Hold, watch closely": 2, "Avoid": 3}


def verdict_text(table):
    rows = [r for r in table if r.get("name")]

    def case(r):
        pros, cons = r.get("pros") or [], r.get("cons") or []
        nothing = "Nothing puts it in the top third of its sector." if r.get("place") else ""
        return ((f"For it: {'; '.join(pros)}." if pros else nothing) + (f" Against it: {'; '.join(cons)}." if cons else "") + " [F]").strip()

    def score(r):
        return f"{r['sector_score']:g} of 100, {nth(r['place'][0])} of {r['place'][1]} in {r['sector']}" if r.get("sector_score") is not None and \
            r.get("place") else "no sector score"
    if len(rows) == 1:
        r = rows[0]
        return f"**{r['name']}: {r['stance']}.** Its score is {score(r)}. {case(r)}"
    if len(rows) == 2:
        a, b = sorted(rows, key=lambda r: (ORDER.get(r["stance"], 1), -(r.get("sector_score") or 0)))
        same = a.get("sector") == b.get("sector")
        if a["stance"] != b["stance"]:
            first = f"**{a['name']} ({a['stance']}) has the stronger case than {b['name']} ({b['stance']}).**"
            if same and (b.get("sector_score") or 0) > (a.get("sector_score") or 0):
                flags = len(b.get("flags") or [])
                why = "its red flags count more" if flags > 1 else "its red flag counts more" if flags else "it has no current free cash flow figure"
                first += f" {b['name']} has the higher score, but {why}."
        elif same and f"{a.get('sector_score') or 0:g}" == f"{b.get('sector_score') or 0:g}":
            first = f"**Both are {a['stance']}, with the same score.**"
        elif same:
            first = f"**Both are {a['stance']}; {a['name']} has the higher score.**"
        else:
            first = f"**Both are {a['stance']}.** They belong to different sectors, so their scores are not compared."
        return first + "".join(f"\n\n**{r['name']}** (score {score(r)}). {case(r)}" for r in (a, b))
    sector = {r.get("sector") for r in rows}
    head = f"By our score, the {len(rows)} strongest companies" + (f" in {sector.pop()}" if len(sector) == 1 else "") + " are:"
    tail = "The order follows the score; the stance also looks at red flags, so a company can stand high in the list without being a Buy."
    return "\n".join([head, ""] + [f"{i}. **{r['name']} - {r['stance']}** (score {r.get('sector_score', 0):g}). {case(r)}" for i, r in enumerate(rows, 1)]
                      + ["", tail])


CURRENT = 1                # a Buy needs a free cash flow figure that is at most one year old


def with_base_year(agent, p):
    """The year growth is really measured from (FY2019 when FY2020 was a dip) joins the period. ConocoPhillips "+206%
    since FY2020" was the way out of a crash; its growth per year is measured from FY2019 (answer A09)."""
    base = p.get("growth_base")
    if base and base not in p["rows"]:
        row = AN.year_row(agent.panel()[p["company"]].get(base) or {})
        if row["revenue"]:
            p["rows"] = {base: row, **p["rows"]}
    return p


def flag_details(p, period):
    """Every red flag of the rule with its figures. Python writes this section: the model wrote "none" for EOG and
    Chevron, which each have one, and invented new ones for others (29 Dec 2026)."""
    rows, last, out = p["rows"], p["last_year"], []
    ys, L = sorted(rows), rows[p["last_year"]]
    for f in p["red_flags"]:
        if f.startswith("Net losses"):
            bad = [y for y in p["loss_years"]]
            worst = min((y for y in bad if y in rows), key=lambda y: rows[y]["net_income"], default=None)
            f += f" (FY{', FY'.join(map(str, bad))})" + (f"; the largest was {AN.money(rows[worst]['net_income'])} in FY{worst}" if worst else "")
        elif f.startswith("Net loss"):
            f += f": {AN.money(L['net_income'])} on revenue of {AN.money(L['revenue'])}"
        elif f.startswith("Revenue fell"):
            y = last - int(re.search(r"\d+", f).group(0))
            if y in rows:
                f += f": from {AN.money(rows[y]['revenue'])} in FY{y} to {AN.money(L['revenue'])} in FY{last}"
            if p.get("restated_last"):
                f += (f". Part of the last step is not like for like: on the same basis "
                      f"{moved('revenue', p['restated_last'], L['revenue'], AN.money)} in FY{last}")
        elif f.startswith("Cash fell"):
            f = "Cash on hand" + f[len("Cash"):]
            y = last - int(re.search(r"\d+", f).group(0))
            if rows.get(y, {}).get("cash") and L.get("cash"):
                f += f": from {AN.money(rows[y]['cash'])} in FY{y} to {AN.money(L['cash'])} in FY{last}"
        elif f.startswith("Negative free"):
            y = p.get("fcf_year") or last
            f += f": {AN.money(rows[y]['fcf'])}. Operations did not pay for the capital spending of the year"
        elif f.startswith("Shareholders"):
            f = "Negative shareholders' equity: liabilities exceed assets, so there is no cushion of its own against losses"
        elif f.startswith("High leverage"):
            old = [(y, rows[y]["leverage"]) for y in (last - 1, ys[0]) if y != last and rows.get(y, {}).get("leverage")]
            f += (" (" + ", ".join(f"{v:.1f}x in FY{y}" for y, v in dict(old).items()) + ")" if old else "") + \
                 ". Little room if profits fall or credit gets more expensive"
        elif f.startswith("Net margin"):
            f = f.replace(" to ", f" in FY{min(y for y in ys if y >= p['first_year'])} to ", 1) + f" in FY{last}"
            if period:
                f += f". Main reason over the period: {period[0][0]} ({100 * period[0][1]:+.1f} points)"
        out.append(spell(f) + " [F].")
    return out


def red_flag_text(table):
    rows = [r for r in table if r.get("name")]
    return "## Red flags\n" + "\n".join(
        f"- **{r['name']}:** " + (" ".join(r["flag_details"]) if r.get("flag_details") else "none.") for r in rows)


def enrich(agent, res, years):
    """Adds sector score, stance and display name to the table -> (stances, extra fact lines, trend rows, places). A
    trend row of the latest year also carries "why", the parts of its margin move, and the places in the sector."""
    st, lines, trend, profs = {}, [], [], []
    for i, c in enumerate(res.companies):
        p, sector, score, inside = sector_view(agent, c, years)
        if not p:
            continue
        sig = AG.signal(p, score)
        st[c] = (stance(sig), sig)
        own = [k for k, x in enumerate(res.lines) if re.search(rf"(?<!\w)(?:{re.escape(c)}|{re.escape(R.display_name(c))}) \(FY", x)]
        fresh = p.get("fcf_year") is not None and p["last_year"] - p["fcf_year"] <= CURRENT
        if st[c][0] == "Buy" and not fresh:
            st[c] = ("Hold", sig)
        with_base_year(agent, p)
        profs.append(p)
        name, rows, first, last = R.display_name(c), p["rows"], min(p["rows"]), p["last_year"]
        if score is not None:
            n, of = inside["overall"]
            lines.append(f"{name}: score {score}/100, {nth(n)} of {of} in our {sector} group ("
                         + ", ".join(f"{w} {nth(k)}" for w, (k, _) in inside.items() if w != "overall") + ")")
        again, leaps = restated(agent, c, p), jumps(agent, c, p)
        p["spent"] = {y: (r.get("operating_cash_flow"), None if r.get("capex") is None else abs(r["capex"])) for y, r in agent.panel().get(c, {}).items()}
        p["restated_last"] = next((new for y, _, new in again if y == last - 1), None)
        if p["restated_last"]:                             # the tool's own line still has the step between two bases
            for k in own:
                res.lines[k] = re.sub(r"last-year growth [+-]?[\d.]+%", f"last-year growth {last_year_growth(p):+.1%} like for like", res.lines[k])
        tax = tax_shares(agent.db, c, rows) if len(rows) > 1 else {}
        bridge = margin_bridge(rows, tax) if tax else None
        far = first < last - 1 and None not in (rows[first]["net_margin"], rows[last]["net_margin"]) and \
            abs(rows[last]["net_margin"] - rows[first]["net_margin"]) >= MARGIN_MOVE
        period = margin_bridge(rows, tax, first) if tax and far else None
        lines += company_facts(p, bridge, period, again, leaps) + own_year_names(c, last)
        if i < len(res.table):
            res.table[i].pop("signal", None)
            res.table[i].pop("score_in_pair", None)
            res.table[i].update(name=name, sector=sector, sector_score=score, stance=st[c][0], flags=list(p["red_flags"]),
                                flag_details=flag_details(p, period), growth_text=growth_text(p, again, leaps),
                                profit_text=profit_text(p, bridge, period), cash_text=cash_text(p), pros=for_and_against(p)[0],
                                cons=for_and_against(p)[1], place=inside.get("overall"),
                                leverage=p["latest"]["leverage"], fcf_margin=p["latest"]["fcf_margin"], fcf_year=p.get("fcf_year"),
                                last_year_growth=last_year_growth(p), restated=bool(p["restated_last"]), old_cash_flow=not fresh,
                                bought=[y for y, _, _, _, g in leaps if g], years=[first, last])
        trend += [{"company": name, "fiscal_year": y,
                   **{k: r[k] for k in ("revenue", "net_income", "net_margin", "fcf", "fcf_margin", "leverage", "operating_margin")}}
                  for y, r in sorted(rows.items())]
        if bridge and share(rows[last]["net_margin"]) != share(rows[last - 1]["net_margin"]):
            trend[-1]["why"] = [[part, round(d, 4)] for part, d, _, _ in bridge]
        if period:
            trend[-1]["why_period"] = [[part, round(d, 4)] for part, d, _, _ in period]
        trend[-1]["flags"] = len(p["red_flags"])
        trend[-1]["inside"] = {w: k for w, (k, _) in inside.items()}
        if p["restated_last"]:
            trend[-1]["like_for_like"] = p["restated_last"]
    places = places_in(profs)
    used = "Fiscal years used: " + "; ".join(
        f"{R.display_name(p['company'])} FY{min(p['rows'])}-FY{p['last_year']}" for p in profs)
    return st, [used] + leaders(places) + lines, trend, places


def facts_text(res, plan, years, st, extra=()):
    own = [re.sub(r" Signal: [^.]*\.", "", x).replace("(margin +", "(margin ") for x in res.lines if not x.startswith("On growth, profitability")]
    for c in res.companies:                              # "KImberly_Clark" in the data is "Kimberly-Clark" for a reader
        own = [re.sub(rf"(?<!\w){re.escape(c)}(?!\w)", R.display_name(c), x) for x in own]
    lines = [f"FACTS ({res.title}):"] + [f"- {x}" for x in own] + [f"- {x}" for x in extra]
    w = AN.DEFAULT_WEIGHTS
    lines.append(f"- Method: the last {years} fiscal years of each company. Score 0-100 = growth {int(100 * w['growth'])}%"
                 f" (revenue growth per year) + profitability {int(100 * w['profitability'])}% (average net margin) + "
                 f"strength {int(100 * w['strength'])}% (free-cash-flow margin and liabilities/equity), each ranked "
                 f"within the group, so a small and a large company compare fairly.")
    lines += [f"- Note: {n}" for n in res.notes]
    if st:
        lines.append("STANCE (fixed rule, first match wins: Avoid = a net loss or 3 or more red flags; Buy = sector "
                     "score 65 or more, no red flag and a current free cash flow figure; Hold, watch closely = a red flag or a sector score under 35; "
                     "Hold = the rest):")
        lines += [f"- {R.display_name(c)}: {s}" for c, (s, _) in st.items()]
    return spell("\n".join(lines))


def spell(text):
    """"$215.94B" -> "$215.94 billion": an answer for people spells the unit out."""
    t = re.sub(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s?(?:B|bn)\b", r"$\1 billion", text or "")
    return re.sub(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s?(?:M|mn)\b", r"$\1 million", t)


def margin_moved(trend, company, year, by=MARGIN_MOVE):
    """Did the net margin move by 3 points (or `by`) or more in the latest year?"""
    m = {r["fiscal_year"]: r.get("net_margin") for r in trend if r["company"] == R.display_name(company)}
    a, b = m.get(year), m.get((year or 0) - 1)
    return a is not None and b is not None and abs(a - b) >= by


# A passage that says why revenue moved: "Data Center revenue grew 68% driven by ...", "revenue increased due to ..."
WHY = re.compile(r"\b(?:revenues?|net sales|sales|earnings|net income)\b[^.]{0,160}\b(?:increas\w+|grew|growth|rose|higher|up|decreas\w+|declin\w+)\b[^.]{0,200}\b"
                 r"(?:due to|driven by|primarily|mainly|largely|because of|as a result of|reflect\w*|attributable to|led by)\b", re.I)


# What to look for when the net margin moved a lot, by the part that moved it (Hershey FY2025: operations, and the answer
# never said that cocoa had become more expensive).
LOOK_FOR = {BEFORE_TAX: "earnings net income changed due to lower higher prices, volumes, costs, impairments, compared with the year before",
            "operations": "gross margin and operating profit changed due to, cost of sales, higher input costs, impairment",
            "income tax": "provision for income taxes effective tax rate changed due to, one-time charge or benefit",
            "interest, investments and other items": "other income expense net changed due to, gains and losses on investments, "
                                                     "interest expense, discontinued operations"}


def main_reason(trend, company):
    row = max((r for r in trend if r["company"] == R.display_name(company)), key=lambda r: r["fiscal_year"], default={})
    return (row.get("why") or [["operations"]])[0][0]


def passages(retriever, res, plan, trend=()):
    """10-K passages of each company's latest year: what drove the results (MD&A) and what the risks are. Two
    searches, because one mixed query brought back only tax and litigation risks (first run, 29 Dec 2026)."""
    out, seen = [], set()
    years = {r.get("company"): r.get("fiscal_year") for r in res.table}
    drivers, risks = (3, 2) if len(res.companies) <= 2 else (2, 1)
    for c in res.companies[:MAX_COMPANIES]:
        name, y = R.display_name(c), years.get(c)
        sales = {r["fiscal_year"]: r.get("revenue") or 0 for r in trend if r["company"] == name}
        went = "decreased" if sales.get(y, 0) < sales.get((y or 0) - 1, 0) else "increased"
        searches = [(f"{name} fiscal {y} revenue {went} due to, results of operations drivers", drivers, False)]
        if margin_moved(trend, c, y, 0.01):
            # Meta 2025: the draft blamed operating costs for a margin that a one-time tax charge pushed down
            searches.append((f"{name} fiscal {y} {LOOK_FOR[main_reason(trend, c)]}", 1, False))
        searches.append((f"{name} fiscal {y} risk factors competition demand customers", risks, True))
        for q, want, risk in searches:
            try:
                resp = retriever.search(q, top_k=10 if risk else 20)
            except Exception:                              # noqa: BLE001  -- facts alone still make an answer
                continue
            if not resp.get("matched"):
                continue
            mine = [s for s in A.build_sources(resp["results"]) if s.get("company_key") == c
                    and str(s.get("year")) == str(y) and s["text"] not in seen]
            right = [s for s in mine if ("risk" in str(s["section"]).lower()) == risk]
            # text before tables; for the drivers, first the passages that say why revenue moved (Nvidia's first hit
            # explained its costs, so the answer could not say why revenue grew)
            if not risk and right and not any(WHY.search(s["text"]) for s in right):      # only statements and tables (Chevron): ask in other words
                more = retriever.search(f"{name} {y} compared with {y - 1} sales and earnings {went} mainly due to prices, volumes and costs", top_k=10)
                right += [s for s in (A.build_sources(more["results"]) if more.get("matched") else []) if s.get("company_key") == c
                          and str(s.get("year")) == str(y) and s["text"] not in seen and "risk" not in str(s["section"]).lower() and WHY.search(s["text"])]
            def use(s):
                """The best sentence to quote decides, then the number of sentences that give a reason."""
                ranks = [x[0] for found in reasons_in(name, [s], trend).values() for x in found]
                return s.get("type") == "table" and not WHY.search(s["text"]), min(ranks, default=4), -min(3, len(WHY.findall(s["text"])))
            got = (right or mine)[:want] if risk else sorted(right or mine, key=use)[:want]
            seen.update(s["text"] for s in got)
            out += got
    for i, s in enumerate(out, 1):
        s["tag"] = f"S{i}"
    return out


def prompt_for(question, facts, srcs, plan, n=1):
    blocks = [f"[{s['tag']}] {s['company']} | {A.year_text(s)} | {s['section']} | {s['type']}{A.year_note(s)}\n{A.passage_text(s)}"
              for s in srcs]
    ask = "QUESTION: " + question
    if plan is not None and plan.intent == "advice":
        ask += "\n(The reader wants a recommendation: make the Investor part the clearest.)"
    return (facts + "\n\nSOURCES:\n\n" + ("\n\n---\n\n".join(blocks) or "(none found)") + "\n\n" + ask + "\n\n"
            + SECTIONS.format(**(BRIEF if n > 2 else LONG)) + "\n\nANSWER:")


# ---------- checking the answer ----------

CITE = re.compile(r"\[(?:F|S\d+)\]")
NUMBER = re.compile(r"(?<![\w.])(?<![A-Za-z]-)(\d[\d,]*(?:\.\d+)?)")


def _numbers(text):
    return [m.group(1).rstrip(",") for m in NUMBER.finditer(text or "")]


# One finding: what is wrong, and where its sentence stands in the answer (0, 0 when it could not be found).
Problem = namedtuple("Problem", "what start end")
ASIDE = re.compile(r"\([^()]*\)")
COMPARED = re.compile(r"\b(?:vs\.?|versus|than|over|against|compared (?:to|with)|ahead of|behind|below|above|beats?|like|unlike)\s+"
                      r"(?:that of |those of )?(?:the )?$", re.I)


def subjects(text, rx):
    """The names a clause can be about, in order. In "Visa leads on net margin (51.2% vs Mastercard's 45.6%) and has the
    lowest leverage" that is Visa alone: names in brackets or after "vs" and "than" are only compared with (29 Dec 2026:
    this true sentence was taken out as a claim about Mastercard)."""
    plain = ASIDE.sub(lambda m: " " * len(m.group(0)), text)
    return [m.group(0) for m in rx.finditer(plain) if not COMPARED.search(plain[:m.start()])] if rx else []


LABEL = re.compile(r"\s*(?:[-*]\s+|\d+[.)]\s+)?(?:\*\*[^*\n]{1,70}\*\*\s*[:\-]*\s*)?"
                   r"(?:\**(?:Risks|Investor)\**\s*:\**\s*)?")
STOP = re.compile(r"(?<!\bvs)(?<!\bInc)(?<!\bCorp)(?<!\bCo)(?<!\bNo)(?<!\bBros)(?<!\bYum)(?<!\bLtd)(?<!\bJ\.B)(?<!\bJ)(?<!e\.g)(?<!i\.e)(?<!U\.S)[.!?](?:\s*\(?\[(?:F|S\d+)\]\)?|"
                  r"[\"\u201d)*])*(?=\s|$)")


FRONT = re.compile(r"^[\s#*\-]*(?:\d+[.)]\s+)?[\s#*\-]*(?:The\s+(?=[A-Z]))?")   # "- **", "1. ", "The " -- never the 3 of "3M"


def _name_key(written):
    """One key for every way to write a name: "Lowe's", "Lowes"; "J.B. Hunt", "JB Hunt"; "Yum! Brands"; "Estée"."""
    t = CN.strip_accents(written).lower().replace("&", " and ")
    return re.sub(r"[^a-z0-9]", "", t)


def _written(name):
    """Pattern for a name as people and models write it. The data says "Lowes", "McDonalds" and "JB Hunt", the model
    "Lowe's", "McDonald's" and "J.B. Hunt": 24 right figures were marked as another company's (29 Dec 2026)."""
    out = []
    for w in re.split(r"[\s-]+", name):
        if w == "&":
            out.append("(?:&|and)")
        elif re.fullmatch(r"[A-Z]{2}", w) and len(name) > 3:                     # J.B., J. B., JB
            out.append(rf"{w[0]}\.?\s?{w[1]}\.?")
        else:
            x = re.escape(w).replace("e", "[e\u00e9]")
            out.append(re.sub(r"s$", "['\u2019]?s", x) if len(w) > 4 else x)
    return r"[.!]?[\s-]+".join(out)


class _Who(dict):
    def __missing__(self, written):
        return self[_name_key(written)] if _name_key(written) != written else self._none(written)

    @staticmethod
    def _none(written):
        raise KeyError(written)


def name_rx(names):
    """(pattern of the names as they are written, {written, in any spelling: full name})"""
    names = sorted(set(names))
    if not names:
        return None, {}
    who, forms = _Who(), set()
    for n in names:
        everyday = [k for k, v in CN.ALIASES.items() if R.display_name(v) == n] + \
                   [k for k, v in CN.CAPS.items() if R.display_name(v) == n]
        for x in everyday + [_short(n, names), n]:
            who[_name_key(x)] = n
        forms |= {(len(x), _written(x)) for x in (_short(n, names), n)}
        if n in MORE_FORMS:
            who[_name_key(MORE_FORMS[n][0])] = n
            forms.add((len(MORE_FORMS[n][0]), MORE_FORMS[n][1]))
        forms |= {(len(x), re.escape(x) if x in CN.CAPS else f"(?=[A-Z])(?i:{_written(x)})") for x in everyday}
    order = [f for _, f in sorted(forms, key=lambda x: (-x[0], x[1]))]
    return re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(order) + r")(?![A-Za-z0-9])"), who


def units(text, names=()):
    """[(start, end, sentence, company)] of an answer. Headings, list marks and bold labels are left out, so they stay
    when a sentence is written again. The company is the one that opens the line or, failing that, the section."""
    rx, who = name_rx(names)
    out, current, pos = [], None, 0
    for line in (text or "").split("\n"):
        if line.startswith("## "):
            current = None
        lead = rx.match(FRONT.sub("", line)) if rx else None
        if lead:
            current = who[lead.group(0)]
        a = LABEL.match(line).end()
        while a < len(line) and not line.startswith("#"):
            m = STOP.search(line, a)
            b = m.end() if m else len(line)
            if line[a:b].strip():
                s = b - len(line[a:b].lstrip())
                out.append((pos + s, pos + b, line[s:b], current))
            a = b
        pos += len(line) + 1
    return out


def _known(basis):
    return {float(n.replace(",", "")) for n in _numbers(basis)}


def unknown_numbers(text, basis, known=None):
    """Sentences with a number that is in neither FACTS nor SOURCES, at any scale (416.16 billion = 416,161 in
    millions) or rounded. Years and whole numbers up to 12 (counts, list numbers) are left alone."""
    known, bad = _known(basis) if known is None else known, []
    for _, _, sent, _ in units(text):
        for raw in _numbers(CITE.sub("", sent)):
            x = float(raw.replace(",", ""))
            if x == int(x) and (x <= 12 or 1990 <= x <= 2100) and "." not in raw:
                continue
            half = 0.501 * 10 ** -(len(raw.split(".")[1]) if "." in raw else 0)
            if not any(abs(k * f - x) <= half for k in known for f in (1, 1e-3, 1e-6)):
                bad.append(f'the number {raw} is in neither FACTS nor SOURCES: "{sent.strip()[:200]}"')
    return bad


ORDINAL = r"(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d+(?:st|nd|rd|th))"
SUPER = r"(?:highest|best|largest|strongest|fastest|quickest)"
WHAT = r"((?:(?:five-year|annual|annualised|last-year|latest|net|revenue|free[- ]cash[- ]flow|fcf|average)[ -]+)*" \
       r"(?:growth|profitability|margins?))"
PLACE_CLAIMS = (
    (re.compile(ORDINAL + r"(?!\s+of\b)(?:[- ]" + SUPER + r")?\s+(?:on|in|for|by)\s+(?:the\s+)?" + WHAT, re.I), None),
    (re.compile(ORDINAL + r"[- ]" + SUPER + r"\s+" + WHAT, re.I), None),
    (re.compile(r"\b(?:leads?|leading|tops?)\b[^.;]{0,30}?\s(?:on|in|for|by)\s+(?:the\s+)?" + WHAT, re.I), 1),
    (re.compile(r"(?<![\w-])(?<!second[- ])(?<!third[- ])(?<!fourth[- ])(?<!fifth[- ])" + SUPER + r"\s+" + WHAT, re.I), 1),
    (re.compile(r"(?<![\w-])(?<!second[- ])(?<!third[- ])(?<!fourth[- ])lowest\s+" + WHAT, re.I), -1))
LEVERAGE = r"(liabilities[- /]+(?:to[- ]+)?equity(?: ratio)?|leverage(?: ratio)?|balance[- ]sheets?)"
PLACE_CLAIMS += (
    (re.compile(ORDINAL + r"[- ](?:lowest|strongest|best)\s+" + LEVERAGE, re.I), None),
    (re.compile(r"(?<!second[- ])(?<!third[- ])(?<!fourth[- ])\b(?:lowest|strongest|best|cleanest)\s+" + LEVERAGE, re.I), 1),
    (re.compile(r"\b(?:highest|weakest|heaviest)\s+" + LEVERAGE, re.I), -1))
BOAST = re.compile(r"\b(?:industry|market|sector|class|category)[- ]leading\b|\b(?:market|industry) leaders?\b|"
                   r"\bbest[- ]in[- ]class\b", re.I)


def _measures(words, after=""):
    """The computed measures a phrase can mean: "growth" may be per year or last year's, unless the words around say it."""
    w = words.lower()
    if re.search(r"liabilit|leverage|balance", w):
        return ["lowest liabilities/equity"]
    if "growth" in w:
        if re.search(r"last[- ]year|latest", w):
            return ["last-year revenue growth"]
        if re.search(r"annual|five-year", w) or re.match(r"\s*(?:per year|a year|\(?CAGR)", after, re.I):
            return ["revenue growth per year"]
        return ["revenue growth per year", "last-year revenue growth"]
    return ["latest free-cash-flow margin"] if "cash" in w or "fcf" in w else ["latest net margin"]


# First words that say nothing alone ("the United States", "American consumers", "home improvement"): two words are needed.
VAGUE = {"American", "Old", "New", "Home", "Live", "General", "United", "Union", "Western", "Best", "Church", "Cracker",
         "Dollar", "Electronic", "Global", "Fidelity", "Jack", "Texas", "Take-Two"}
MORE_FORMS = {"United Airlines": ("United", r"United(?!\s+(?:States|Kingdom|Nations|Parcel|Technologies|Airlines))"),
              "Alphabet (Google)": ("Google", "Google"), "Electronic Arts": ("EA", "EA")}


def _short(name, names):
    """"Meta Platforms" is often written "Meta": the first word, when no other company starts with it. A word that says
    nothing alone ("Old", "American") is taken with the next one."""
    w = name.split()
    for k in ((2,) if w[0] in VAGUE else (1, 2)):
        part = " ".join(w[:k])
        if len(part) > 2 and part[-1] != "&" and sum(x.split()[:k] == w[:k] for x in names) == 1:
            return part
    return name


def wrong_places(text, places):
    """Claims of a place ("Meta ranks second on growth", "the lowest leverage") that differ from the computed places."""
    names = sorted({n for vals in places.values() for n, _ in vals})
    if len(names) < 2:
        return []
    rx, who = name_rx(names)
    bad = []
    for _, _, sentence, current in units(text, names):
        for sent in re.split(r"(?<=;)\s+", CITE.sub("", sentence)):
            if re.search(r"\bof (?:the )?\d+|in our\b", sent):          # a place in the sector group, given in FACTS
                continue
            for claim, fixed in PLACE_CLAIMS:
                for m in claim.finditer(sent):
                    before = subjects(sent[:m.start()], rx)
                    name = who[before[-1]] if before else current
                    if name is None:
                        continue
                    options = []
                    for q in _measures(m.group(m.lastindex), sent[m.end():]):
                        vals = places.get(q, [])
                        shown = dict(vals).get(name)
                        if shown is not None:              # equal figures share a place ("0.7x" twice)
                            same = [k for k, (_, v) in enumerate(vals, 1) if v == shown]
                            options.append((same, len(vals), q, shown))
                    said = fixed if fixed else _ordinal(m.group(1))
                    if options and not any(said in same or (said == -1 and of in same) for same, of, _, _ in options):
                        same, _, q, v = options[0]
                        first = places[q][0]
                        bad.append(f'"{m.group(0).strip()}" said of {name} -> {name} is {nth(same[0])} on {q} ({v})'
                                   + (f"; first is {first[0]} ({first[1]})" if said == 1 else ""))
            bad += _wrong_than(sent, rx, who, current, places)
            f = re.search(r"followed by (.+)", sent)
            if f:
                for m in re.finditer(r"(" + rx.pattern + r")[^,;.]*?\bon\s+" + WHAT, f.group(1)):
                    name = who[m.group(1)]
                    for q in _measures(m.group(2))[:1]:
                        order = [n for n, _ in places.get(q, [])]
                        if name in order and order.index(name) != 1:
                            bad.append(f'"followed by {m.group(1)}" on {m.group(2)} -> second on {q} is {order[1]} '
                                       f"({places[q][1][1]}); {name} is {nth(order.index(name) + 1)}")
    return list(dict.fromkeys(bad))


MORE = re.compile(r"\b(stronger|higher|faster|better|greater|superior|lower|weaker|slower)\s+" + WHAT, re.I)


def _wrong_than(sent, rx, who, current, places):
    """"Visa shows stronger revenue growth, higher net margins ... than Mastercard" (first run, 29 Dec 2026)."""
    than = re.search(r"\bthan\s+(?:that of |those of )?(" + rx.pattern + r")", sent)
    if not than:
        return []
    other, bad = who[than.group(1)], []
    for m in MORE.finditer(sent[:than.start()]):
        before = [x for x in subjects(sent[:m.start()], rx) if who[x] != other]
        name = who[before[-1]] if before else current
        if name is None or name == other:
            continue
        less = m.group(1).lower() in ("lower", "weaker", "slower")
        seen = []
        for q in _measures(m.group(2)):
            order = [n for n, _ in places.get(q, [])]
            if name in order and other in order:
                seen.append(((order.index(name) < order.index(other)) != less, q))
        if seen and not any(ok for ok, _ in seen):
            q = seen[0][1]
            v = dict(places[q])
            bad.append(f'"{m.group(0)} than {than.group(1)}" said of {name} -> on {q} {name} has {v[name]} and '
                       f"{other} {v[other]}")
    return bad


def _ordinal(w):
    w = w.lower()
    return NTH.index(w) if w in NTH else int(re.sub(r"\D", "", w))


USES_CASH = re.compile(r"\b(?:inventor(?:y|ies)|receivables?)\b", re.I)
UP = re.compile(r"\b(?:increase[ds]?|build|built|rise|rose|higher|growth|grew|expansion)\b", re.I)
ADDS = re.compile(r"\b(?:boost\w*|support\w*|contribut\w*|add(?:ed|s|ing)? to|help\w*|lift\w*|driv(?:en|ing|es)|"
                  r"drove|fuel\w*|strengthen\w*)\b", re.I)
TAKES = re.compile(r"\b(?:use[sd]?|using|reduc\w*|offset\w*|consum\w*|absorb\w*|outflows?|lower(?:ed)?|"
                   r"weigh\w*|drag\w*|tied up)\b", re.I)


# "net income climbed to $4.33 billion, helped by a $2.2 billion inventory build": stock on the shelf earns nothing yet
HELPED_BY = re.compile(r"\b(?:help\w*|aided|boosted|supported|driven|lifted|fuell?ed|underpinned) by\b(?:[^.;,]|[.,]\d){0,60}?\b"
                       r"(?:inventor(?:y|ies)|receivables?)\b[^.;,]{0,25}\b(?:build\w*|increases?|rise|growth|expansion)\b", re.I)


def cash_sign(text):
    """A rise in inventory or receivables written as if it added cash or profit (AMD, all runs of 29 Dec 2026)."""
    out = []
    for _, _, sent, _ in units(text):
        sent = CITE.sub("", sent)
        if HELPED_BY.search(sent):
            out.append(f'"{HELPED_BY.search(sent).group(0)}" -> a rise in inventory or receivables is no reason for '
                       f"higher revenue or profit; it only uses cash")
        elif USES_CASH.search(sent) and UP.search(sent) and ADDS.search(sent) and re.search(r"\bcash\b", sent, re.I) \
                and not TAKES.search(sent):
            out.append(f'"{sent.strip()[:200]}" -> a rise in inventory or receivables USES cash; it lowers cash from '
                       f"operations")
    return out


KEYS = (("revenue", "revenue", re.compile(r"\brevenues?\b|\bsales\b|\btop line\b", re.I)),
        ("net_income", "net income", re.compile(r"\bnet income\b|\bearnings\b|\bprofits?\b", re.I)),
        ("fcf", "free cash flow", re.compile(r"\bfree[- ]cash[- ]flow\b(?! margin)|\bFCF\b(?! margin)", re.I)))
MULTI = re.compile(r"\b(?:(more than|over|nearly|almost|close to|roughly|about|approximately|around)\s+)?"
                   r"(doubl|tripl|quadrupl|halv)(?:ed|ing|es|e)\b", re.I)
TIMES = {"doubl": 2.0, "tripl": 3.0, "quadrupl": 4.0, "halv": 0.5}


def subject(sent, at, company, names):
    """The company a claim at position `at` is about: the last one named before it, else the one the text is on."""
    rx, who = name_rx(names)
    before = subjects(sent[:at], rx)
    return who[before[-1]] if before else company


def growth_words(sent, company, trend):
    """"revenue more than doubled" for +90% (Visa, 29 Dec 2026)."""
    out, sent, names = [], CITE.sub("", sent), {r["company"] for r in trend}
    for m in MULTI.finditer(sent):
        company = subject(sent, m.start(), company, names)
        rows = {r["fiscal_year"]: r for r in trend if r["company"] == company}
        keys = [(k.start(), key, word) for key, word, rx in KEYS for k in rx.finditer(sent[:m.start()])] or \
               [(-k.start(), key, word) for key, word, rx in KEYS for k in rx.finditer(sent)]
        if not keys or len(rows) < 2:
            continue
        _, key, word = max(keys)
        named = [int(y) for y in re.findall(r"\b(20\d\d)\b", sent) if int(y) in rows]
        a, b = (min(named), max(named)) if len(set(named)) >= 2 else (min(rows), max(rows))
        old, new = rows[a].get(key), rows[b].get(key)
        if not old or not new or old <= 0:
            continue
        x, k, how = new / old, TIMES[m.group(2).lower()], (m.group(1) or "").lower()
        if how in ("more than", "over"):
            ok = x > k if k > 1 else x < k
        elif how in ("nearly", "almost", "close to"):
            ok = 0.88 * k <= x < 1.03 * k
        else:
            ok = 0.95 * k <= x < k + 0.9 if k > 1 else x <= 1.05 * k
        if not ok:
            out.append(f'"{m.group(0)}" said of {company}\'s {word} -> it went from {spell(AN.money(old))} (FY{a}) to '
                       f"{spell(AN.money(new))} (FY{b}), {100 * (new - old) / old:+.0f}%: give the percentage")
    return out


# A figure as it stands in an answer: "$34.64 billion", "45.6%", "6.0x". Whole small numbers fit too many things.
FIGURE = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s*(million|billion)\b|(?<![\w.])(\d+\.\d+)\s?(%|x\b)", re.I)


def owners(basis, names, places=None):
    """{company: the numbers that are its own}: its lines of FACTS, its places and its passages."""
    rx, who = name_rx(names)
    facts, _, sources = (basis or "").partition("\n\nSOURCES:\n\n")
    out = {n: set() for n in names}
    for vals in (places or {}).values():
        for n, v in vals:
            out.setdefault(n, set()).update(_known(v))
    if not rx:
        return out
    parts = [x for x in facts.split("\n") if not x.startswith("- Who leads")] + sources.split("\n\n---\n\n")
    for i, x in enumerate(parts):
        head = x[:x.find("\n")] if x.startswith("[S") and "\n" in x else x
        said = {who[n] for n in rx.findall(head)}
        if len(said) == 1:
            out[said.pop()] |= _known(x)
    return out


def _has(numbers, raw):
    x = float(raw.replace(",", ""))
    half = 0.501 * 10 ** -(len(raw.split(".")[1]) if "." in raw else 0)
    return any(abs(k * f - x) <= half for k in numbers for f in (1, 1e-3, 1e-6))


def wrong_company(sent, company, own):
    """A figure of another company given to this one ("Visa's net margin of 45.6%" is Mastercard's). Only sentences
    about one company are tested: a comparison names both."""
    rx, who = name_rx(own)
    said = {who[n] for n in rx.findall(sent)} if rx else set()
    if not company or company not in own or not own[company] or said - {company}:
        return []
    out = []
    for m in FIGURE.finditer(CITE.sub("", sent)):
        raw = m.group(1) or m.group(3)
        if not _has(own[company], raw):
            other = [n for n in own if n != company and _has(own[n], raw)]
            if other:
                out.append(f'"{m.group(0)}" said of {company} -> that figure belongs to {" or ".join(other[:2])}')
    return out


PERIODS = re.compile(r"\b(?:from|since|versus|vs|against|compared|prior|previous|last year|year earlier|year before|between|"
                     r"over|to FY|average|up from|down from|per year)\b", re.I)


def wrong_year(sent, company, trend):
    """A figure of another year given to the year the sentence names ("FY2025 net income of $62.36 billion" was
    FY2024's). Only sentences that name one year and compare with none are tested."""
    sent = CITE.sub("", sent)
    years = {int(y) for y in re.findall(r"\b(?:FY\s?)?(20\d\d)\b", sent)}
    company = subject(sent, len(sent), company, {r["company"] for r in trend})
    rows = {r["fiscal_year"]: r for r in trend if r["company"] == company}
    if len(years) != 1 or PERIODS.search(sent) or not years & set(rows):
        return []
    y, out = years.pop(), []
    for m in FIGURE.finditer(sent):
        raw = m.group(1) or m.group(3)
        if m.group(1):
            vals = lambda r: [abs(r[k]) for k in ("revenue", "net_income", "fcf") if r.get(k)]          # noqa: E731
        elif m.group(4) == "%":
            vals = lambda r: [100 * r["net_margin"]] if r.get("net_margin") is not None else []          # noqa: E731
        else:
            continue
        x = float(raw.replace(",", "")) * ({"million": 1e6, "billion": 1e9}[m.group(2).lower()] if m.group(1) else 1)
        half = 0.501 * 10 ** -(len(raw.split(".")[1]) if "." in raw else 0) * (x / float(raw.replace(",", "")) if x else 1)
        fits = [z for z, r in rows.items() if any(abs(v - x) <= half for v in vals(r))]
        if fits and y not in fits and len(raw.replace(",", "").replace(".", "")) >= 3:
            out.append(f'"{m.group(0)}" given for FY{y} -> it is {company}\'s figure of FY{max(fits)}')
    return out


MARGIN_TO = re.compile(r"\bnet[- ]?margins?\b[^.;]{0,60}?\b(fell|declined|dropped|slid|slipped|compressed|contracted|narrowed|decreased|"
                       r"rose|improved|increased|expanded|widened|climbed|grew|recovered)\b[^.;]{0,25}?\bto\s+(\d+(?:\.\d+)?)\s?%", re.I)
DOWN = ("fell", "declined", "dropped", "slid", "slipped", "compressed", "contracted", "narrowed", "decreased")
BASE = re.compile(r"\b(?:last|prior|previous|preceding) (?:fiscal )?year\b|\byear (?:earlier|before|ago)\b|\bfive[- ]year\b|\bfrom\s+\d", re.I)


def margin_direction(sent, company, trend):
    """"its net margin fell to 12.5%": AMD's was above last year's 6.4% and below FY2020's 25.5%, so the year compared
    with must be named; and a direction that fits neither is wrong."""
    sent = CITE.sub("", sent)
    m = MARGIN_TO.search(sent)
    if not m:
        return []
    company = subject(sent, m.start(), company, {r["company"] for r in trend})
    rows = {r["fiscal_year"]: r["net_margin"] for r in trend if r["company"] == company and r.get("net_margin") is not None}
    y = next((y for y, v in sorted(rows.items(), reverse=True) if share(v) == f"{float(m.group(2)):.1f}%"), None)
    if y is None or y - 1 not in rows or y == min(rows):
        return []
    down, last, start = m.group(1).lower() in DOWN, rows[y] < rows[y - 1], rows[y] < rows[min(rows)]
    if down in (last, start) and (last == start or BASE.search(sent) or
                                  any(int(x) != y for x in re.findall(r"(?<!\d)(20\d\d)\b", sent))):
        return []
    return [f'"{m.group(0)}" -> say which year you compare with: the FY{y} net margin of {share(rows[y])} is '
            f"{'below' if last else 'above'} last year's {share(rows[y - 1])} and {'below' if start else 'above'} "
            f"FY{min(rows)}'s {share(rows[min(rows)])}"]


FROM_TO = re.compile(r"\b(fell|falling|declin\w+|dropped|dropping|decreas\w+|slid|slipped|shrank|contracted|compressed|narrowed|"
                     r"rose|rising|grew|growing|increas\w+|climbed|climbing|improv\w+|expanded|widened|jumped|recovered)\b[^.;]{0,30}?\b"
                     r"from\s+(?:about\s+|roughly\s+)?(\(?-?\$?\s?-?[\d,]+(?:\.\d+)?)\s?(million|billion|%|x\b)?(?:[^.;\d]|FY\s?\d{4}|\b20\d\d\b){0,40}?"
                     r"\bto\s+(?:about\s+|roughly\s+)?(\(?-?\$?\s?-?[\d,]+(?:\.\d+)?)\s?(million|billion|%|x\b)?", re.I)
FALLS = re.compile(r"fell|fall|declin|drop|decreas|slid|slip|shrank|contract|compress|narrow", re.I)


def from_to(sent):
    """"net margin fell from 27.2% to 29.5%": the two numbers contradict the word between them."""
    out = []
    for m in FROM_TO.finditer(CITE.sub("", sent)):
        unit = {"million": 1e6, "billion": 1e9}
        if (m.group(3) or "") != (m.group(5) or "") and not {(m.group(3) or "").lower(), (m.group(5) or "").lower()} <= set(unit):
            continue
        better = (m.group(3) or "").lower() == "x" and re.match(r"improv|recover", m.group(1), re.I)    # leverage: lower is better
        a, b = (float(re.sub(r"[^\d.]", "", g) or 0) * (-1 if "-" in g or "(" in g else 1) * unit.get((u or "").lower(), 1)
                for g, u in ((m.group(2), m.group(3)), (m.group(4), m.group(5))))
        if a != b and bool(better or FALLS.match(m.group(1))) != (b < a):
            out.append(f'"{m.group(0)}" -> the second number is {"higher" if b > a else "lower"} than the first')
    return out


CAUSE = re.compile(r"\b(?:due to|because|reflect\w*|driven by|caused by|as a result of|result(?:s|ed|ing)? (?:of|from)|attribut\w+|"
                   r"owing to|explain\w*|stem\w* from|amid|thanks to)\b", re.I)
WENT = re.compile(r"\b(?:rose|fell|grew|declin\w+|dropp\w+|slipp\w+|improv\w+|increase[ds]?|decrease[ds]?|drop|fall|rise|compress\w*|"
                  r"expan\w+|eased|eroded)\b", re.I)
MAYBE = re.compile(r"\b(?:could|may|might|would|can)\b", re.I)
OWN_CLAIM = re.compile(r"\b(?:is|are|was|were|remain\w*|pose\w*|warn\w*|flag\w*|cite[sd]?|note[sd]?|highlight\w*|face[sd]?|list\w*)\b", re.I)


def risk_as_cause(sent, risks):
    """"The decline reflects higher expenses [S2] and pricing pressure described in the risk factors [S4]": a risk factor
    says what could happen, it cannot explain what did."""
    at = 0
    for m in re.finditer(r"\[(S\d+)\]", sent):
        part, at = sent[at:m.start()], m.end()
        if m.group(1) not in risks or MAYBE.search(part) or not WENT.search(sent[:m.start()]):
            continue
        joined = re.match(r"\s*(?:,|and\b|as well as\b|plus\b)", part) and not OWN_CLAIM.search(part)
        if CAUSE.search(part) or (joined and CAUSE.search(sent[:m.start()])):
            return [f'"{part.strip(" ,.")[:120]}" -> [{m.group(1)}] is a risk factor: it says what could happen and is no '
                    f"reason for a past change. Leave this reason out"]
    return []


STANCE_WORD = re.compile(r"\b(hold,? watch closely|hold|buy|avoid)\b", re.I)


def wrong_stances(text, stances):
    """A recommendation line that names another stance than the fixed rule gave. -> [Problem]"""
    out, at = [], (text or "").find("## Recommendation")
    rx, who = name_rx(stances)
    if at < 0 or not rx:
        return out
    pos = at
    for line in text[at:].split("\n"):
        plain = FRONT.sub("", line)
        lead = rx.match(plain)
        m = STANCE_WORD.search(plain, lead.end()) if lead else None      # after the name: "Best Buy" is no advice
        if lead and m:
            right = stances[who[lead.group(0)]]
            if m.group(1).lower().replace(",", "") != right.lower().replace(",", ""):
                out.append(Problem(f'"{m.group(1)}" for {who[lead.group(0)]} -> the stance is "{right}"', pos, pos + len(line)))
        pos += len(line) + 1
    return out


def _flat(t):
    t = (t or "").translate(A._UNI).lower().replace("\u2019", "'").replace("\u2018", "'")
    return " ".join(re.sub(r"[^a-z0-9%$.' ]", " ", t).split())


QUOTE = re.compile(r"[\u201c\"]([^\u201c\u201d\"\n]{12,}?)[\u201d\"]")


def unknown_quotes(text, basis):
    """Quotations of four words or more that stand in no passage (basis may already be flat: it stays the same)."""
    flat = _flat(basis)
    out = []
    for m in QUOTE.finditer(text or ""):
        pieces = [_flat(x).strip(" .") for x in re.split(r"\u2026|\.\.\.|\[[^\]]*\]", m.group(1))]      # "higher rates ... and storms": every piece counts
        if len(" ".join(pieces).split()) >= 4 and any(x and x not in flat for x in pieces):
            out.append(m.group(1))
    return out


# ---------- checks added after reading all 30 answers of the first run on every sector (29 Dec 2026) ----------
MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s*(million|billion)\b", re.I)
SCALE = {"million": 1e6, "billion": 1e9}


def amounts(basis):
    """(dollar amounts written with their unit, bare numbers that can be amounts of a table). Percentages, ratios and
    points of a margin are no amounts."""
    exact = [float(m.group(1).replace(",", "")) * SCALE[m.group(2).lower()] for m in MONEY.finditer(basis or "")]
    bare = set()
    for line in MONEY.sub(" ", basis or "").split("\n"):
        if "net margin change" not in line:
            bare |= {float(m.group(1).replace(",", "")) for m in NUMBER.finditer(line)
                     if not re.match(r"\)?\s?(?:%|x\b|points?\b|percent)", line[m.end():])}
    return exact, bare


def wrong_money(sent, money):
    """"other items reduced it by $7.9 million": the -7.9 were points of the margin (A07). An amount must be an amount in
    the figures or the passages, in the right unit."""
    exact, bare = money
    out = []
    for m in MONEY.finditer(CITE.sub("", sent)):
        raw, unit = m.group(1).replace(",", ""), SCALE[m.group(2).lower()]
        x, half = float(raw) * unit, 0.501 * unit * 10 ** -(len(raw.split(".")[1]) if "." in raw else 0)
        if not any(abs(k - x) <= half for k in exact) and not any(abs(k * f - x) <= half for k in bare for f in (1, 1e3, 1e6)):
            out.append(f'"{m.group(0)}" -> there is no such dollar amount: if {m.group(1)} is a change of a margin, it is in '
                       f"points; otherwise leave it out")
    return out


def wrong_source(sent, company, rx, who, tags):
    """Northrop's revenue explained with two passages of Woodward (A01): a passage counts for its own company only."""
    said = {who[m.group(0)] for m in rx.finditer(sent)} | ({company} if company else set()) if rx else set()
    return [f'"{t}" is a passage of {tags[t][0]} and says nothing about {" or ".join(sorted(said))} -> leave out what comes '
            f"from it" for t in dict.fromkeys(re.findall(r"\[(S\d+)\]", sent)) if t in tags and said and tags[t][0] not in said]


GOES_UP = r"rose|rises|rising|increas\w+|expand\w+|widen\w+|climb\w+|grew|growing|recover\w+|jump\w+|surg\w+|edged up|ticked up"
GOES_DOWN = (r"fell|falling|declin\w+|dropp\w+|slid|slipp\w+|compress\w+|contract\w+|narrow\w+|decreas\w+|eas(?:ed|ing)|shr[aiu]nk\w*|"
             r"edged down")
BETTER = r"improv\w+|strengthen\w+"
WORSE = re.compile(r"\b(?:worsen\w*|deteriorat\w*)\b", re.I)
VALUE = r"(-?\$\s?-?\d[\d,]*(?:\.\d+)?\s(?:million|billion)|-?\d+(?:\.\d+)?\s?(?:%|x\b))"
WENT_TO = (("leverage", "liabilities/equity", r"(?:liabilities[- /]+(?:to[- ]+)?equity|leverage)(?: ratio)?"),
           ("fcf_margin", "the free-cash-flow margin", r"(?:free[- ])?cash[- ]flow margin|FCF margin"),
           ("fcf", "free cash flow", r"free[- ]cash[- ]flow(?!\s*margin|-margin)"),
           ("net_income", "net income", r"net income"), ("revenue", "revenue", r"revenues?"))
WENT_TO = tuple((k, w, re.compile(rf"\b(?:{rx})\b[^.;]{{0,45}}?\b({GOES_UP}|{GOES_DOWN}|{BETTER})\b[^.;]{{0,30}}?\bto\s+(?:about\s+)?{VALUE}", re.I))
                for k, w, rx in WENT_TO)


def shown(key, v):
    return None if v is None else spell(AN.money(v)) if key in ("fcf", "net_income", "revenue") else \
        f"{v:.1f}x" if key == "leverage" else share(v)


def went_to(sent, company, trend):
    """"Its leverage rose to 2.3x" when it was 2.4x a year earlier (CSX, A28); "worsening the free-cash-flow margin" when
    it went from -21.5% to -2.1% (Boeing, A02)."""
    sent, out, names = CITE.sub("", sent), [], {r["company"] for r in trend}
    for key, words, rx in WENT_TO:
        for m in rx.finditer(sent):
            c = subject(sent, m.start(), company, names)
            rows = {r["fiscal_year"]: r[key] for r in trend if r["company"] == c and r.get(key) is not None}
            y = max(rows, default=0)
            if y - 1 not in rows or shown(key, rows[y]).replace(" ", "") != m.group(2).replace(" ", "").replace("$-", "-$"):
                continue
            up = bool(re.match(GOES_UP, m.group(1), re.I))
            if re.match(BETTER, m.group(1), re.I):
                up = key != "leverage"
            named = {int(x) for x in re.findall(r"\b(?:FY\s?)?(20\d\d)\b", sent)} & (set(rows) - {y})
            if not named and re.search(r"\bfrom\s+[-$\d]", sent):          # "from 2.0x to 2.3x": the first number is the base
                named = {z for z, v in rows.items() if z != y and re.search(rf"\bfrom\s+(?:about\s+)?{re.escape(shown(key, v))}", sent)}
            if not any(shown(key, rows[y]) != shown(key, rows[z]) and (rows[y] > rows[z]) == up for z in named | {y - 1}):
                was = shown(key, rows[y - 1])
                now = shown(key, rows[y])
                how = "stayed at" if was == now else ("rose" if rows[y] > rows[y - 1] else "fell") + f" from {was} to"
                out.append(f'"{m.group(0)}" said of {c} -> against last year {words} {how} {now}; compare with last year or name the year')
    for m in WORSE.finditer(sent):
        near = sent[max(0, m.start() - 60):m.end() + 60]
        for key, words, rx in (("fcf", "free cash flow", r"free[- ]cash[- ]flow"), ("net_margin", "the net margin", r"net[- ]margin")):
            c = subject(sent, m.start(), company, names)
            rows = {r["fiscal_year"]: r[key] for r in trend if r["company"] == c and r.get(key) is not None}
            y = max(rows, default=0)
            if re.search(rx, near, re.I) and y - 1 in rows and rows[y] > rows[y - 1] and \
                    not any(int(x) != y for x in re.findall(r"(?<!\d)(20\d\d)\b", near)):
                out.append(f'"{m.group(0)}" said of {words} of {c} -> it got better: from {shown(key, rows[y - 1])} to {shown(key, rows[y])}')
    return list(dict.fromkeys(out))


NUM = r"(-?\$?\s?-?\d[\d,]*(?:\.\d+)?)\s?(million\b|billion\b|%|x\b)"
THAN = re.compile(NUM + r"(?:[^.;\d]|FY\s?20\d\d|\b20\d\d\b){0,45}?\b(lower than|higher than|less than|more than|up from|down from)\s+"
                  r"(?:[^.;\d]|FY\s?20\d\d|\b20\d\d\b){0,25}?" + NUM, re.I)


def than_number(sent):
    """"2.7x in FY2026, modestly lower than 2.5x in FY2021" (Target, A23)."""
    out = []
    for m in THAN.finditer(ASIDE.sub("", CITE.sub("", sent))):
        kinds = [("$" if "$" in g else "") + ("" if u.lower() in SCALE else u.lower()) for g, u in ((m.group(1), m.group(2)), (m.group(4), m.group(5)))]
        if kinds[0] != kinds[1]:
            continue
        a, b = (float(re.sub(r"[^\d.]", "", g)) * (-1 if "-" in g else 1) * SCALE.get(u.lower(), 1)
                for g, u in ((m.group(1), m.group(2)), (m.group(4), m.group(5))))
        if a != b and (m.group(3).lower() in ("lower than", "less than", "down from")) != (a < b):
            out.append(f"check the numbers in '{m.group(0)}': the first one is {'higher' if a > b else 'lower'} than the second")
    return out


COUNT = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
IN_A_ROW = re.compile(r"\b(two|three|four|five|six|\d)[- ](?:consecutive|straight)\b[^.;,]{0,40}?\b(loss\w*|declin\w*|decreas\w*|fall\w*|drop\w*|"
                      r"contraction)", re.I)


def in_a_row(sent, company, trend):
    """"four consecutive years of net losses" of a company with three in a row."""
    out = []
    for m in IN_A_ROW.finditer(CITE.sub("", sent)):
        c = subject(sent, m.start(), company, {r["company"] for r in trend})
        rows = sorted((r["fiscal_year"], r) for r in trend if r["company"] == c)
        n, loss = COUNT.get(m.group(1).lower()) or int(m.group(1)), m.group(2).lower().startswith("loss")
        if not rows or not loss and not re.search(r"revenue|sales|top[- ]line", sent, re.I):
            continue
        hits = [(r.get("net_income") or 0) < 0 for _, r in rows] if loss else \
               [bool(a.get("revenue") and b.get("revenue") and b["revenue"] < a["revenue"]) for (_, a), (_, b) in zip(rows, rows[1:])]
        run = best = 0
        for h in hits:
            run = run + 1 if h else 0
            best = max(best, run)
        if n > best:
            out.append(f'"{m.group(0)}" said of {c} -> the figures show {best} in a row at most')
    return out


CASH = re.compile(r"\b(?:free[- ]cash[- ]flow|cash[- ]flow|cash generation|liabilities[- /]+(?:to[- ]+)?equity|leverage)\b", re.I)
NOT_PAID = re.compile(r"\b(?:depreciation|amorti[sz]ation|impairments?)\b", re.I)


def cash_reason(sent):
    """A cause for a change of cash flow or leverage needs a passage; and costs that are not paid in cash are no cause
    ("the reduction in cash flow reflects depreciation, amortization and restructuring", A15)."""
    plain = CITE.sub("", sent)
    m = CAUSE.search(plain)
    if not m or not CASH.search(plain[:m.start()]) or not re.search(WENT.pattern + r"|\breduction\b|\bnegative\b", plain[:m.start()], re.I):
        return []
    after = plain[m.end():m.end() + 110]
    if NOT_PAID.search(after) and not re.search(r"net income|earnings", after[:NOT_PAID.search(after).start()], re.I):
        return [f'"{plain[m.start():].strip(" .")[:110]}" -> depreciation, amortization and impairments are not paid in cash, so they '
                f"do not lower cash flow. Leave this reason out"]
    if not re.search(r"\[S\d+\]", sent):
        return ["a cause is given for a change of cash flow or leverage, but no passage is cited for it: keep the figures and "
                "leave the cause out"]
    return []


OFFSET_BY = re.compile(r"offset (?:in part )?by (?:an? |the )?([^.;,(]{6,70}?)(?= and |[.;,(]|$)", re.I)
TURNED = re.compile(r"\boffset|\bdespite|\balthough|\bthough\b|\bbut\b|\bwhile\b|\bhowever|\bless\b|\breduc|\bnet of\b|\btemper|\bagainst\b|\bpartly", re.I)


MOVES_UP = re.compile(r"\b(?:increas\w+|grew|grow\w*|rose|rise[ns]?|rising|improv\w+|gain(?:ed|s)?|expan\w+)\b", re.I)
MOVES_DOWN = re.compile(r"\b(?:decreas\w+|declin\w+|fell|fall\w*|dropp?\w*|reduc\w+|pressur\w+|compress\w+|weak\w+|narrow\w+|loss\w*)\b", re.I)


def way_of(text):
    """+1 or -1: the first direction a text names; 0 when it names none."""
    up, down = MOVES_UP.search(text), MOVES_DOWN.search(text)
    return 0 if not up and not down else 1 if not down or (up and up.start() < down.start()) else -1


def offset_turned(sent, tags):
    """Visa's revenue "driven by ... and higher client incentives": the passage says "partially offset by" them (A16). But
    lower oil prices that held back a rise in revenue may well explain a FALL of the margin (ConocoPhillips, 29 Dec 2026)."""
    flat = _flat(sent)
    for t in re.findall(r"\[(S\d+)\]", sent):
        passage = tags.get(t, ("", ""))[1].replace("\n", " ")
        for m in OFFSET_BY.finditer(passage):
            words_ = " ".join(_flat(m.group(1)).split()[:4])
            before = passage[max(0, m.start() - 400):m.start()]
            before = way_of(re.split(r"(?<=[a-z)][.;])\s", before)[-1]) or way_of(before)
            if len(words_.split()) >= 2 and words_ in flat and CAUSE.search(sent) and not TURNED.search(sent) and way_of(sent) * before >= 0:
                return [f"the passage says that '{m.group(1)}' worked the other way ('offset by'): take it out of the reasons"]
    return []


NO_REASON = re.compile(r"\b(?:did|does|do|was|were|is|are)(?: not|n't) (?:\w+ly )?(?:driven|drive|caused?|explain\w*|due|because|the (?:main |primary )?(?:driver|cause|reason))\b", re.I)
MADE_CASH = re.compile(r"\b(?:keep(?:s|ing)?|kept|leav(?:es?|ing)|left|push(?:es|ed|ing)?|drag(?:s|ged|ging)?|mak(?:es?|ing)|made|turn(?:s|ed|ing)?)\b[^.;,]{0,20}"
                       r"\bcash[- ]flows?\b[^.;,]{0,20}\b(?:negative|positive|down|low|lower|higher|up)\b", re.I)


def small_slips(sent, company, trend):
    """"Multiple red flags" for a company with one (Target, A24), "upside risk" for a danger (AMD, A25)."""
    out = []
    if re.search(r"\bupside risks?\b", sent, re.I):
        out.append("'upside risk' means a chance, not a danger: write 'risk'")
    m = re.search(r"\b(?:multiple|several|many|two|three) red[- ]flags\b", sent, re.I)
    c = m and subject(sent, m.start(), company, {r["company"] for r in trend})
    n = next((r["flags"] for r in trend if r["company"] == c and "flags" in r), None)
    if m and n is not None and n < 2:
        out.append(f'"{m.group(0)}" said of {c} -> it has {flag_words(n)}')
    return out


def empty_reasons(sent):
    """Duke's margin rose, and a corrected sentence said "margin pressure was not driven by higher costs"; its negative free
    cash flow came from the capital spending, and the answer blamed "competition risks" (29 Dec 2026)."""
    m, c = NO_REASON.search(sent), MADE_CASH.search(sent)
    out = [f'"{m.group(0)}" says what was no reason: give only the reason the passage gives, or leave the sentence out'] if m else []
    if c and not re.search(r"\[S\d+\]", sent):
        out.append(f'"{c.group(0)}" gives a reason for the cash flow without a passage: leave the reason out')
    return out


EXCUSE = re.compile(r"\bno (?:passage|source|explanation|information|reason|details?)\b[^.]{0,60}\b(?:explain\w*|detail\w*|given|provided|available|state[sd]?|describe\w*|"
                    r"mention\w*|address\w*)\b|\btherefore omitted\b|\b(?:passages?|filing|company|sources?|10-K|management) (?:does|do|did) not (?:directly |explicitly |specifically )?"
                    r"(?:disclose|state|explain|provide|specify|detail|say|quantify|describe|mention|address)\b|^\W*(?:n/?a|none|omitted|not (?:available|stated|applicable))\W*$", re.I)


def without_excuses(text):
    """"(No passage explains the margin decline; therefore omitted.)" is a note to us, not to the reader."""
    out = []
    for line in (text or "").split("\n"):
        label = LABELLED.match(line)
        at = label.end() if label else 0
        if line.startswith("#") or not EXCUSE.search(line[at:]):
            out.append(line)
            continue
        kept, a = [], at
        while a < len(line):
            m = STOP.search(line, a)
            b = m.end() if m else len(line)
            if line[a:b].strip(" *_()") and not EXCUSE.search(line[a:b]):
                kept.append(line[a:b].strip())
            a = b
        if kept:
            out.append((line[:at] + " ".join(kept)).rstrip())
    return "\n".join(out)


NOTES = re.compile(r"[\u201c\"'](?:why it moved|big move|large change|one big step|not like for like|two directions|old figure)[\u201d\"']|"
                   r"\b(?:why it moved|big move|reason for the net margin change|who leads)\b|\bSEC-checked figures\b|\bfiling passages\b|"
                   r"\bdata ?set\b|\bscorecard\b|\b(?:in|by) the data\b|\bthe model\b (?:flags|gives|says)|\bthe notes? (?:shows?|says?|indicates?|confirms?)\b", re.I)


def old_cash_flow(sent, company, trend):
    """ConocoPhillips "free cash flow remains robust at $18.16 billion": that was FY2022's (A07)."""
    c = subject(sent, len(sent), company, {r["company"] for r in trend})
    rows = {r["fiscal_year"]: r for r in trend if r["company"] == c}
    y = max((k for k, r in rows.items() if r.get("fcf") is not None), default=None)
    if y is None or y == max(rows) or not CASH.search(sent) or re.search(rf"\b(?:FY\s?)?{y}\b", sent):
        return []
    hit = next((v for v in (shown("fcf", rows[y]["fcf"]), shown("fcf_margin", rows[y].get("fcf_margin"))) if v and v in sent), None)
    return [f"{hit} is the free cash flow figure of FY{y}, not of the latest year: name FY{y}"] if hit else []


def group_place(sent, company, trend):
    """"average net margin of 12.7%, placing it second in the Energy group": it is third (A09)."""
    c = subject(sent, len(sent), company, {r["company"] for r in trend})
    inside = next((r["inside"] for r in trend if r["company"] == c and r.get("inside")), {})
    plain = CITE.sub("", sent)
    said = re.findall(r"\b" + ORDINAL + r"\b(?![- ](?:quarter|half|largest customer))", plain, re.I)
    if len(said) != 1 or not re.search(r"\b(?:group|sector)\b|\bof (?:the )?(?:ten|\d+)\b", plain, re.I):
        return []
    key = "average net margin" if re.search(r"average net margin", plain, re.I) else \
        "overall" if re.search(r"\bscore\b|\boverall\b", plain, re.I) and not re.search(r"margin|growth|leverage", plain, re.I) else None
    if key not in inside or _ordinal(said[0]) == inside[key]:
        return []
    return [f'"{said[0]}" said of {c} -> it is {nth(inside[key])} on {"the overall score" if key == "overall" else key} in its sector group']


def not_in_passage(sent, tags, own=()):
    """A number of a sentence with citations must stand in one of the cited passages. A figure of FACTS is right but stands
    above already, so it is only asked to go."""
    cited = [t for t in dict.fromkeys(re.findall(r"\[(S\d+)\]", sent)) if t in tags]
    if not cited or "[F]" in sent:
        return []
    known, out = _known(" ".join(tags[t][1] for t in cited)), []
    for raw in _numbers(CITE.sub("", sent)):
        x = float(raw.replace(",", ""))
        if x == int(x) and (x <= 12 or 1990 <= x <= 2100) and "." not in raw:
            continue
        half = 0.501 * 10 ** -(len(raw.split(".")[1]) if "." in raw else 0)
        if not any(abs(k * f - x) <= half for k in known for f in (1, 1e-3, 1e-6)):
            where = f"stands in none of the cited passages ({', '.join(cited)})"
            out.append(f"the figure {raw} {where} and is given above already: say the same without it" if _has(own, raw) else
                       f'"{raw}" {where} -> cite the right one or leave the number out')
    return out[:2]


OP_MARGIN = re.compile(r"\boperating(?: income| profit)? margin\b[^.;]{0,60}?(\d+(?:\.\d+)?)\s?%", re.I)
PART_OF = re.compile(r"\bsegments?\b|\bdivision|\bregion|\bbrand\b|\bU\.S\.|\bAmericas?\b|\bInternational\b|\bEurope|\bAsia|\badjusted\b|\borganic\b|"
                     r"\bnon-GAAP\b|\bpoints?\b", re.I)


def segment_margin(sent, company, trend):
    """Walmart's "operating income margin of 5.2%" was that of Walmart U.S.; the company's was 4.2% (A23)."""
    c = subject(sent, len(sent), company, {r["company"] for r in trend})
    known = [r["operating_margin"] for r in trend if r["company"] == c and r.get("operating_margin") is not None]
    m = OP_MARGIN.search(CITE.sub("", sent))
    if not m or not known or PART_OF.search(sent):
        return []
    x, half = float(m.group(1)), 0.6 * 10 ** -(len(m.group(1).split(".")[1]) if "." in m.group(1) else 0)
    if any(abs(100 * v - x) <= max(half, 0.25) for v in known):
        return []
    return [f"an operating margin of {m.group(1)}% is not that of the whole company ({share(known[-1])}): name the segment it belongs to, or leave it out"]


MUCH_DEBT = re.compile(r"\b(?:high|higher|elevated|heavy|extreme|excessive|substantial|sizable)\s+(?:financial\s+)?(?:leverage|debt|indebtedness|liabilities)\b|"
                       r"\b(?:leverage|debt)\b[^.;,]{0,12}\b(?:is|remains?|stays?)\b[^.;,]{0,8}\b(?:high|elevated|heavy)\b", re.I)
LITTLE_DEBT = re.compile(r"\b(?:low|minimal|little|light|modest)\s+(?:financial\s+)?(?:leverage|debt)\b|\b(?:strong|solid|healthy|robust) balance[- ]sheet\b", re.I)


def debt_words(sent, company, trend):
    """"liabilities-to-equity remained elevated at 0.7x" (Chevron, A09)."""
    c = subject(sent, len(sent), company, {r["company"] for r in trend})
    r = max((x for x in trend if x["company"] == c), key=lambda x: x["fiscal_year"], default={})
    lev, plain = r.get("leverage"), CITE.sub("", sent)
    if "leverage" not in r or re.search(r"\[S\d+\]", sent):
        return []
    if lev is not None and lev <= 3 and MUCH_DEBT.search(plain):
        return [f'"{MUCH_DEBT.search(plain).group(0)}" said of {c} -> liabilities are {lev:.1f}x equity, a {"low" if lev <= 1 else "moderate"} level']
    if (lev is None or lev > 3) and LITTLE_DEBT.search(plain):
        return [f'"{LITTLE_DEBT.search(plain).group(0)}" said of {c} -> ' + ("its equity is negative" if lev is None else f"liabilities are {lev:.1f}x equity")]
    return []


CASH_RUN = re.compile(r"\b(?:free[- ])?cash[- ]flows?\b[^.;]{0,40}?\b(?:(two|three|four|five|six)|\d)[- ](?:consecutive |straight )?(?:year|years)\b|"
                      r"\b(two|three|four|five|six)[- ](?:consecutive[- ]|straight[- ])?years?\b[^.;]{0,30}?\bcash[- ]flow", re.I)


def cash_run(sent, company, trend):
    """"cash flow fell five years" (CSX): it was the cash in the bank that fell five years in a row."""
    m = CASH_RUN.search(CITE.sub("", sent))
    if not m or not re.search(r"\b(?:fell|fall|declin\w+|drop\w*|decreas\w+|shr[aiu]nk\w*)\b", sent, re.I):
        return []
    n = COUNT.get((m.group(1) or m.group(2) or "").lower(), 0)
    c = subject(sent, m.start(), company, {r["company"] for r in trend})
    vals = [r["fcf"] for r in sorted((x for x in trend if x["company"] == c), key=lambda x: x["fiscal_year"]) if r.get("fcf") is not None]
    run = 0
    for a, b in zip(vals[-2::-1], vals[::-1]):
        if b >= a:
            break
        run += 1
    return [f'"{m.group(0)}" said of {c} -> free cash flow fell {run} year(s) in a row at the end; cash on hand is something else'] if n > run else []


_FIG = r"(?:net |operating |profit |free[- ]cash[- ]flow )?"
WAY = (   # what is said without a figure, the figures it is about, and the direction it claims ("higher" compares two companies)
    (re.compile(rf"\b(?:expanding|improving|rising|growing|widening|increasing) {_FIG}(?:margins?|profitability)\b|"
                r"\b(?:margins?|profitability) (?:expansion|improvement|gains?|growth)\b", re.I), ("net_margin", "operating_margin"), 1),
    (re.compile(rf"\b(?:shrinking|narrowing|declining|falling|weakening|compressed|eroding|deteriorating) {_FIG}(?:margins?|profitability)\b|"
                r"\b(?:margins?|profitability) (?:pressures?|compression|contraction|erosion|squeeze|declines?|deterioration)\b", re.I),
     ("net_margin", "operating_margin"), -1),
    (re.compile(r"\b(?:growing|rising|increasing|expanding) (?:revenues?|sales|top line)\b|\b(?:revenues?|sales) (?:growth|grew|rose)\b", re.I),
     ("revenue",), 1),
    (re.compile(r"\b(?:declining|falling|shrinking|decreasing) (?:revenues?|sales|top line)\b|\b(?:revenues?|sales) (?:declines?|contraction|fell)\b", re.I),
     ("revenue",), -1),
    (re.compile(r"\b(?:growing|rising|increasing|improving) (?:free )?cash[- ](?:flows?|generation)\b", re.I), ("fcf",), 1),
    (re.compile(r"\b(?:declining|falling|shrinking|weakening|decreasing) (?:free )?cash[- ](?:flows?|generation)\b", re.I), ("fcf",), -1))
STRONG_CASH = re.compile(r"\b(?:strong|robust|solid|healthy|ample|abundant) (?:free )?cash[- ](?:flows?|generation)\b", re.I)
NOT_SAID = re.compile(r"\b(?:slow\w*|weak\w*|lack\w*|limited|without|negative|flat|stall\w*|return\w*|restor\w*|until|unless|if|when|whether|sluggish|need\w*|"
                      r"depends?|hopes?|expect\w*|risk of|threat\w*|future|gross|wait\w*|watch for|earlier|past|segment\w*)\b", re.I)
LONG_RUN = re.compile(r"\bsince\b|\bperiod\b|\byears?\b|\blong[- ](?:term|run)\b|\bannual\w*|\bhistor\w+|\bover time\b|\btrack record\b|\bconsecutive\b|\bin a row\b", re.I)
BEFORE_IT = re.compile(r"(?:^|\b(?:the|its|net|operating|overall|of|to|by|from|with|and|but|despite|while|recent|latest|company's)\s+|[.;:,]\s*)$", re.I)
NO_BEFORE = re.compile(r"\b(?:no|not|without|never)\b[^.;,]{0,25}$", re.I)


def wrong_way(sent, company, trend):
    """"the margin pressure" of a company whose margins rose (A10): a direction said without a figure. It is judged by the
    latest year; when the sentence speaks of years, both that year and the whole period must have gone the other way."""
    if re.search(r"\d\s?%|\$\s?\d|\bFY\s?\d|\b20\d\d\b", sent) or MAYBE.search(sent) or PART_OF.search(sent) or NOT_SAID.search(sent):
        return []
    out, cited, long_ = [], re.search(r"\[S\d+\]", sent), LONG_RUN.search(CITE.sub("", sent))
    for rx, keys, sign in WAY:
        m = rx.search(sent)
        if not m or NO_BEFORE.search(sent[:m.start()]):
            continue
        # with a citation the words can be about one product: only "the/its margin ..." is about the company
        if cited and (keys[0] != "net_margin" or not BEFORE_IT.search(sent[:m.start()])):
            continue
        c = subject(sent, m.start(), company, {r["company"] for r in trend})
        mine = sorted((r for r in trend if r["company"] == c), key=lambda r: r["fiscal_year"])
        if len(mine) < 2:
            continue
        new, olds = mine[-1], [mine[-2], mine[0]] if long_ else [mine[-2]]
        moves = [(new[k] - old[k]) / (abs(old[k]) if k in ("revenue", "fcf") else 0.3) for old in olds for k in keys if new.get(k) is not None and old.get(k)]
        if moves and all(sign * d <= -0.01 for d in moves):               # 1% of revenue or cash flow, 0.3 points of a margin
            words_ = {"net_margin": "its margins", "revenue": "its revenue", "fcf": "its free cash flow"}[keys[0]]
            out.append(f'"{m.group(0)}" said of {c} -> {words_} {"fell" if sign > 0 else "rose"} in the latest year'
                       + (" and over the whole period" if long_ else ""))
    m = STRONG_CASH.search(sent)
    c = m and subject(sent, m.start(), company, {r["company"] for r in trend})
    last = max((r for r in trend if r["company"] == c), key=lambda r: r["fiscal_year"], default={}) if m else {}
    if last.get("fcf") is not None and last["fcf"] < 0:
        out.append(f'"{m.group(0)}" said of {c} -> its free cash flow is negative in the latest year')
    return out


def old_year_name(sent, trend, tags):
    """Lowe's "fiscal 2025" is our FY2026 (see own_year_names)."""
    for t in re.findall(r"\[(S\d+)\]", sent):
        name = tags.get(t, ("",))[0]
        year = max((r["fiscal_year"] for r in trend if r["company"] == name), default=0)
        own = {R.display_name(c) for c in A.fiscal_naming_info()[0]}
        if name in own and re.search(rf"\b(?:FY|fiscal(?: year)?\s?){year - 1}\b", sent, re.I) and not re.search(rf"\bFY\s?{year}\b", sent):
            return [f"{name}'s own 'fiscal {year - 1}' is FY{year} in this report: write FY{year}"]
    return []


def rule_problems(text, basis, places, trend=(), stances=None, risks=(), tags=None):
    """Everything Python can check in an answer: numbers, amounts, places, directions, whose passage and whose figure it is,
    reasons, quotations, boasts, the stance. -> [Problem]"""
    names = {n for vals in places.values() for n, _ in vals} | {r["company"] for r in trend}
    us, known, flat, own, out = units(text, names), _known(basis), _flat(basis), owners(basis, names, places), []
    money, tags, (rx, who) = amounts(basis), tags or {}, name_rx(names)
    for start, end, sent, company in us:
        company = company or (next(iter(names)) if len(names) == 1 else None)
        what = unknown_numbers(sent, basis, known) + wrong_money(sent, money) + cash_sign(sent)
        what += wrong_places(f"{company}: {sent}" if company else sent, places) + group_place(sent, company, trend)
        what += growth_words(sent, company, trend) + margin_direction(sent, company, trend) + went_to(sent, company, trend)
        cited = _known(" ".join(tags[t][1] for t in re.findall(r"\[(S\d+)\]", sent) if t in tags))        # UPS: 10.6% of its sales are to Amazon
        what += [w for w in wrong_company(sent, company, own) if not any(_has(cited, m.group(1) or m.group(3)) for m in FIGURE.finditer(w[:20]))]
        what += wrong_year(sent, company, trend) + from_to(sent) + than_number(sent)
        what += in_a_row(sent, company, trend) + old_cash_flow(sent, company, trend)
        what += wrong_source(sent, company, rx, who, tags) + offset_turned(sent, tags) + not_in_passage(sent, tags, own.get(company) or ())
        what += segment_margin(sent, company, trend) + debt_words(sent, company, trend) + cash_run(sent, company, trend)
        what += old_year_name(sent, trend, tags) + wrong_way(sent, company, trend) + empty_reasons(sent) + small_slips(sent, company, trend)
        what += risk_as_cause(sent, risks) or cash_reason(sent)
        what += [f'the quotation "{q[:120]}" stands in no passage: write it without quotation marks, in your own words'
                 for q in unknown_quotes(sent, flat)]
        what += [f'"{m.group(0)}" is not in FACTS: give the place in our sector group instead'
                 for m in BOAST.finditer(QUOTE.sub("", sent)) if m.group(0).lower() not in flat]
        what += [f"the words '{m.group(0)}' name the analyst's own notes, which the reader has not seen: say the same without them"
                 for m in NOTES.finditer(sent)][:1]
        out += [Problem(w, start, end) for w in what]
    return out + wrong_stances(text, stances or {})


def rule_checks(text, basis, places, trend=(), stances=None, risks=(), tags=None):
    return [p.what for p in rule_problems(text, basis, places, trend, stances, risks, tags)]


LABELLED = re.compile(r"^[\s*#\-]*(Risks|Investor)\s*\**\s*(?::|$)\s*\**\s*", re.I)


def written(text, names):
    """{company: {"Risks": ..., "Investor": ...}} of the model's text."""
    rx, who = name_rx(names)
    a = max(0, (text or "").find("## Analysis"))
    b = next((k for k in [(text or "").find("\n## ", a + 5)] if k > 0), len(text or ""))
    out, name, part = {n: {} for n in names}, next(iter(names)) if len(names) == 1 else None, None
    for line in (text or "")[a:b].split("\n"):
        plain = FRONT.sub("", line)
        lead = rx.match(plain) if rx else None
        if lead and (line.lstrip().startswith("#") or len(plain) < len(lead.group(0)) + 8):
            name, part = who[lead.group(0)], None
            continue
        m = LABELLED.match(line)
        if m:
            part, line = m.group(1).capitalize(), line[m.end():]
        if name and part and line.strip():
            out[name][part] = (out[name].get(part, "") + " " + line.strip()).strip()
    return {n: {k: v[:1].upper() + v[1:] for k, v in p.items()} for n, p in out.items()}


def unwritten(text, names):
    """Companies without risks or a conclusion."""
    parts = written(text, names)
    return [n for n in names if not all(parts[n].get(k) for k in ("Risks", "Investor"))]


# ---------- what management says, word for word (29 Dec 2026, third run) ----------
# In the third run every figure of Python was right, and 12 of the wrong statements that were left stood in the model's
# reasons: a segment's reason given for the whole company, a cost as a reason for revenue, a tax with the wrong sign. So the
# reasons are no longer retold. Python looks for the sentence in which the filing itself gives the reason, and quotes it.
SPLIT = re.compile(r"(?<!\bU\.S\.)(?<!\bInc\.)(?<!\bNo\.)(?<!\bCo\.)(?<!\bCorp\.)(?<=[A-Za-z0-9%)\]][.])\s+(?=[A-Z\u2022])|\s*\n+\s*|\s+[-\u2022]\s+(?=[A-Z])|(?<=:)\s+(?=[A-Z])|\s\.\s+(?=[A-Z])")
SAYS_WHY = re.compile(r"\b(?:due to|driven by|because of|as a result of|resulting from|resulted from|reflect(?:s|ed|ing)|(?:primarily|mainly|largely|is|was|were) attributable to|led by|primarily from)\b", re.I)
LEAD = r"^(?:(?:In|During|For) [^,]{3,60}, )?(?:(?:Fiscal )?20\d\d )?(?:(?:The|This|Our|Total|Consolidated) )?(?:(?:increases?|decreases?|growth|declines?) in )?"
REVENUE = re.compile(LEAD + r"((?:[\w&'/().\-]+ ){0,7}?)(revenues?|net sales|sales)\b", re.I)
PROFIT = re.compile(LEAD + r"((?:[\w&'/().\-]+ ){0,4}?)(operating (?:income|profit|earnings|margin)|income from operations|gross (?:profit )?margin|gross profit|"
                    r"effective (?:income )?tax rate|provision for income taxes|income tax (?:expense|provision))\b", re.I)
NOT_ABOUT = re.compile(r"\b(?:costs?|expenses?|percent\w*|margin|difference|impact|effect|gross|marketing|profit|earnings|income|volumes?|sales of|components?|"
                       r"proceeds|charges|inventor\w+|partially|offset)\b", re.I)
WHOLE_WORDS = re.compile(r"^(?:(?:total|net|consolidated|our|company|operating|worldwide|and|other|the|gaap|reported|all|full[- ]year)\s*)*$", re.I)
WHOLE_PART = re.compile(r"consolidated|income statement|statements? of (?:income|operations|earnings)|financial (?:overview|highlights)|^results of operations$|key operating metrics|^revenue \(in thousands|^overview$|^net sales$|"
                        r"^(?:total )?(?:net )?(?:operating )?revenues?$", re.I)
NO_REASON_HERE = re.compile(r"\b(?:we (?:expect|calculated?|believe|define)|expects?|fluctuates?|could|would|may|will|included|calculated|due to foreign exchange was)\b", re.I)
AFTER = re.compile(r"\s+(?:and marketing|per\b|growth rate|by segment|volumes?\b|mix|force|representatives|as a percent)", re.I)
HEADING = re.compile(r"^.{3,70}?\s(?=(?:In|During|For) (?:fiscal )?20\d\d, )|^(?:[A-Z][\w ]{0,20}? )?((?i:net sales|gross profit margin|operating profit|operating income|revenues?)) (?:[A-Z][a-z]+ )?(?=(?i:\1)\b)")
NAMED_AFTER = re.compile(r"\s+(?:for the|of|in|at|from|for|within|by) (?:the )?[A-Z][A-Za-z]")                    # "net sales in Europe": the part is named
UNCLEAR = re.compile(r"\b(?:the|this) segment\b|^segment\b|\babove\b|\bcorporate\b|\bin addition\b|(?:due to|driven by) (?:the )?increases? in net sales\b", re.I)
GENERAL = re.compile(r"compared|\bvs\b|item \d|non-gaap|^segment|key operating|net sales|revenue|variance|earnings|income|results|in thousands|highlights|liquidity", re.I)
CHANGED = re.compile(r"\b(?:increas\w+|decreas\w+|grew|rose|fell|declin\w+|higher|lower|up|down|chang\w+|was)\b", re.I)


def part_name(section):
    """The last heading of a passage: "Item 7 > Results of Operations > Europe" -> "Europe"."""
    return re.sub(r"\s+", " ", str(section or "").split(">")[-1]).strip(" .:*")


def _fits(sent, old, new):
    """Does the change named in a sentence ("increased $921 million, or 2 percent") belong to these two figures? 2: the amount fits,
    1: only the percentage fits (another part of the company can have the same one), 0: neither, None: no change is named."""
    why = SAYS_WHY.search(sent)
    said = sent[:why.start()] if why else sent                         # what follows are the parts of the change, not the change
    at = CHANGED.search(said)
    said = said[at.start():] if at else ""
    pct = re.search(r"(\d+(?:\.\d+)?)\s?(?:%|percent)(?! of)", said)
    usd = re.search(r"\$\s?([\d,]+(?:\.\d+)?)\s?(million|billion)", said)
    if not old or not new or not (pct or usd):
        return None
    if usd:
        x = float(usd.group(1).replace(",", "")) * SCALE[usd.group(2)]
        if abs(x - abs(new - old)) <= 0.03 * abs(new - old) + 1e6 or abs(x - new) <= 0.01 * abs(new):
            return 2
    return 1 if pct and abs(float(pct.group(1)) - abs(100 * (new - old) / old)) <= 0.75 else 0


def reasons_in(company, srcs, trend):
    """{"revenue": [(rank, quotation, part of the filing or "", tag)], "profit": [...]}, the best first. A sentence is taken only when it
    is about the latest year and gives a reason. 0: about the whole company, its amount fits; 1: the whole company by its heading; 2: a part
    of the company that the sentence names itself; 3: a part that only the heading of the passage names, so it is shown with it."""
    rows = sorted((r for r in trend if r["company"] == company), key=lambda r: r["fiscal_year"])
    out, seen = {"revenue": [], "profit": []}, set()
    if len(rows) < 2:
        return out
    old, new, year = rows[-2], rows[-1], rows[-1]["fiscal_year"]
    if company in {R.display_name(c) for c in A.fiscal_naming_info()[0]}:
        year -= 1                                                          # Lowe's calls our FY2026 "fiscal 2025"
    op = [r["operating_margin"] * r["revenue"] if r.get("operating_margin") and r.get("revenue") else None for r in (old, new)]
    base = {"revenue": (new.get("like_for_like") or old.get("revenue"), new.get("revenue")), "profit": op}
    for s in srcs:
        if R.display_name(s.get("company_key") or s.get("company")) != company or "risk" in str(s.get("section")).lower() or s.get("type") == "table":
            continue
        part = part_name(s.get("section"))
        general = WHOLE_PART.search(part) or (GENERAL.search(part) and ":" not in part)
        if any(int(x) < year for x in re.findall(r"\b(20\d\d)\b", part)) and str(year) not in part:
            continue                                                       # "Full-Year 2024 Results" in the 10-K of 2025
        for sent in SPLIT.split(s["text"].translate(A._UNI)):
            sent = HEADING.sub("", re.sub(r"\s+", " ", re.sub(r"^(?:-\s?\d+\s?-|[\-\u2022\s]+)\s*", "", sent)).strip())
            sent = re.sub(r"(?<=[a-z])- (?=(?!and |or |to )[a-z])", "-", sent[:1].upper() + sent[1:])                # "digital- only": a line break
            years = [int(x) for x in re.findall(r"\b(20\d\d)\b", sent)]
            if not 8 <= len(sent.split()) <= 65 or not sent.endswith(".") or not SAYS_WHY.search(sent) or not way_of(sent) or sent in seen \
                    or NO_REASON_HERE.search(sent) or UNCLEAR.search(sent) or sent.count("(") != sent.count(")") or (years and (max(years) < year or min(years) < year - 1)):
                continue
            for kind, rx in (("revenue", REVENUE), ("profit", PROFIT)):
                m = rx.search(sent)
                if not m or SAYS_WHY.search(m.group(0)) or (kind == "revenue" and (NOT_ABOUT.search(m.group(1)) or AFTER.match(sent[m.end():]))):
                    continue
                before, now = base[kind]
                plain = bool(WHOLE_WORDS.match(m.group(1).strip())) and not NAMED_AFTER.match(sent[m.end():])
                fits, whole_ = _fits(sent, before, now), bool(WHOLE_PART.search(part))
                tax, margin = re.search(r"tax", m.group(2), re.I), re.search(r"margin|gross", m.group(2), re.I)
                if tax and main_reason(trend, company) != "income tax":
                    continue
                if margin and None not in op:                              # a margin goes its own way, whatever the amount does
                    before, now, fits = old["operating_margin"], new["operating_margin"], None
                same_way = None not in (before, now) and way_of(sent) * (now - before) > 0
                if not tax and not same_way:
                    continue
                if plain and fits == 2 or (plain and fits == 1 and whole_):
                    rank = 0
                elif plain and fits is None and (whole_ or re.search(r"consolidated|total", m.group(0), re.I)):
                    rank = 1
                elif not plain or (not general and part and part.lower() in sent.lower()):
                    rank = 2
                elif not general and part:
                    rank = 3
                else:
                    continue
                seen.add(sent)
                out[kind].append((rank, len(out[kind]), sent, part if rank == 3 else "", s.get("tag")))
                break
    return {kind: [(r, q, w, t) for r, _, q, w, t in sorted(found, key=lambda x: x[:2])] for kind, found in out.items()}


def management_says(company, srcs, trend, most=2):
    """The best sentences for the report: {"revenue": [(rank, quotation, part, tag)], "profit": [...]}."""
    out = {}
    for kind, found in reasons_in(company, srcs, trend).items():
        kept = []
        for rank, q, where, tag in found:
            mine = set(_flat(q).split())
            twice = any(len(mine & set(_flat(x[1]).split())) >= 0.6 * min(len(mine), len(_flat(x[1]).split())) for x in kept)
            if not twice and not (rank == 1 and any(x[0] == 1 for x in kept)):           # two for the whole company: one is about a part or another year
                kept.append((rank, q, where, tag))
        out[kind] = kept[:most]
    return out


def said_text(quotes):
    """The quotations as sentences of the report."""
    out = []
    for i, (rank, q, where, tag) in enumerate(quotes):
        where = where.title() if where.isupper() and len(where) > 5 else where
        lead = f"On {where} the 10-K says" if where else "The 10-K gives the reason" if rank < 2 else "On a part of the business the 10-K says"
        lead = "It adds" if i and not where else lead
        out.append(f"{lead}: \u201c{q.rstrip('.')}\u201d [{tag}].")
    return " ".join(out)


def without_own_figures(text):
    """Every figure of FACTS is written by Python. A sentence of the model that carries one without citing a passage is left
    out before anything else is checked."""
    out = []
    for line in (text or "").split("\n"):
        label = LABELLED.match(line)
        at = label.end() if label else 0
        if line.startswith("#") or not line.strip():
            out.append(line)
            continue
        kept, every, a = [], [], at
        if line.lstrip().startswith(("-", "*")) and not label:             # a line of the recommendation: label, then the reason
            a = LABEL.match(line).end()
        head = line[:a]
        while a < len(line):
            m = STOP.search(line, a)
            b = m.end() if m else len(line)
            sent = line[a:b].strip()
            a = b
            every += [sent] if sent else []
            if sent and (re.search(r"\[S\d+\]", sent) or not re.search(r"\$\s?\d|\d\s?%|\d+(?:\.\d+)?x\b|\d\.\d", CITE.sub("", sent))):
                kept.append(sent)
        out.append((head + " ".join(kept or every)).rstrip())       # nothing else there: it stays and is checked like the rest
    return "\n".join(out)


def without_repeats(text):
    """A corrected sentence sometimes says what the next one already says (TransDigm, A01): the later one goes."""
    out = []
    for line in (text or "").split("\n"):
        us, seen = units(line), []
        for a, b, sent, _ in reversed(us):
            words_ = set(_flat(CITE.sub("", sent)).split())
            others = [set(_flat(CITE.sub("", x)).split()) for c, _, x, _ in us if c < a]
            if len(words_) >= 8 and any(len(words_ & o) >= 0.8 * len(words_ | o) for o in others):
                seen.append((a, b))
        for a, b in seen:
            line = line[:a].rstrip() + line[b:]
        out.append(line)
    return "\n".join(out)


REVIEW_SYSTEM = """You check an analyst's draft against FACTS and SOURCES. Go through the draft from top to bottom
and test every claim of these kinds, one line per claim:
- comparisons and orders (higher, lower, leads, second, followed by): against the "Who leads" lines;
- directions (rose, fell, improved, boosted by, reduced by): against the "Change" lines or the cited passage;
- labels (which year, average or latest, per year or last year): against the figure in FACTS;
- causes (because, driven by, reflecting, due to): the cited passage must state that cause for that change. A risk
  factor is not a cause of a past change. A rise in inventory or receivables uses cash, it does not add cash;
- stances: against the STANCE list.
"X was not the reason", a reason that no passage gives, and "margin pressure" for a company whose margin rose are WRONG.
Write each line in one of these two forms and nothing else:
OK | the claim in a few words
WRONG | the wrong words | what FACTS or SOURCES say instead
Do not report style, omissions or rounding as WRONG."""


def read_review(reply):
    """(claims tested, ['wrong words -> correction']) from the reviewer's lines."""
    tested, wrong = 0, []
    for line in (reply or "").splitlines():
        parts = [x.strip(" *`") for x in line.strip().lstrip("-*0123456789. ").split("|")]
        head = parts[0].upper()
        if len(parts) >= 2 and head in ("OK", "WRONG"):
            tested += 1
            if head == "WRONG":
                wrong.append(" -> ".join(x for x in parts[1:] if x))
    return tested, wrong


REPAIR_SYSTEM = """You correct single sentences of an analyst's answer. For every numbered sentence you get what is wrong
with it. Write the sentence again so that it agrees with FACTS and SOURCES, in the same style and about the same length,
and keep its citations ([F], [S1]). Change nothing that is not wrong. If a finding asks for one more sentence, write the
old sentence and the new one on the same line. If nothing right is left of a sentence, write DELETE. If the sentence is
right after all, write it again unchanged. Never write the words FACTS or SOURCES in a sentence. Never write
what was not the reason: name the right reason, or write DELETE.
One line per number, for example:
1. Revenue rose 90% over the five years, from $24.11 billion to $45.90 billion [F].
Write nothing else."""


def locate(words, us):
    """The sentence that holds the words a reviewer calls wrong (all of them, or most of them in one sentence)."""
    want = _flat(words.split(" -> ")[0]).strip(" .")
    if not want:
        return 0, 0
    best = max(us, key=lambda u: (want in _flat(u[2]), sum(w in _flat(u[2]).split() for w in want.split())), default=None)
    if best and (want in _flat(best[2]) or sum(w in _flat(best[2]).split() for w in want.split()) >= 0.7 * len(want.split())):
        return best[0], best[1]
    return 0, 0


def review(text, basis, names, client, chain, log):
    """The second model call: ([Problem], claims tested). 0 tested = the review did not run or could not be read, which
    the report shows: on 29 Dec 2026 "0 problems" hid a review that had missed two wrong claims."""
    try:
        _, reply = chain.generate(client, f"{basis}\n\nDRAFT:\n{text}\n\nCLAIMS TESTED:", system=REVIEW_SYSTEM,
                                  log=lambda m: log(f"    ({m})"))
    except A.NetworkDown:                                  # an unchecked answer must not be kept (A25, 29 Dec 2026)
        raise
    except Exception as e:                                 # noqa: BLE001  -- Python's checks still count
        log(f"    (review skipped: {type(e).__name__})")
        return [], 0
    tested, wrong = read_review(reply)
    us = units(text, names)
    return [Problem(w, *locate(w, us)) for w in wrong], tested


def repair(text, problems, basis, client, chain, log):
    """Only the sentences with a finding are written again and put back in their place."""
    spans = {}
    for p in problems:
        if p.end:
            spans.setdefault((p.start, p.end), []).append(p.what)
    todo = sorted(spans)
    if not todo:
        return text
    asked = "\n".join(f"{i}. SENTENCE: {text[a:b]}\n   WRONG: " + "; ".join(spans[(a, b)]) for i, (a, b) in enumerate(todo, 1))
    try:
        _, reply = chain.generate(client, f"{basis}\n\nSENTENCES TO CORRECT:\n{asked}\n\nCORRECTED:", system=REPAIR_SYSTEM,
                                  log=lambda m: log(f"    ({m})"))
    except A.NetworkDown:
        raise
    except Exception as e:                                 # noqa: BLE001
        log(f"    (repair skipped: {type(e).__name__})")
        return text
    new = {int(m.group(1)): m.group(2).strip() for m in
           re.finditer(r"^\s*(\d+)[.)]\s*(?:SENTENCE:\s*)?(.+)$", clean(reply), re.M)}
    for i in range(len(todo), 0, -1):                      # from the last to the first, so the places stay right
        (a, b), t = todo[i - 1], new.get(i, "")
        if t.upper().strip(" .") == "DELETE":
            text = text[:a].rstrip(" ") + text[b:]
        elif t and len(t) <= 2.5 * (b - a) + 300:
            label = LABEL.match(text[a:b]).end()           # a whole line (a stance): its mark and bold label stay
            text = text[:a] + (text[a:a + label] if label and not LABEL.match(t).end() else "") + t + text[b:]
    return text


def must_go(p):
    """Python is sure of these: better no sentence than a wrong one. The others are only reported when they stay."""
    return p.end and p.what.startswith('"') and "the stance is" not in p.what


def checked(text, basis, places, client, chain, log, trend=(), stances=None, risks=(), tags=None):
    """(answer, what was found in the draft, what is left, claims the reviewer tested)."""
    names = {n for vals in places.values() for n, _ in vals} | {r["company"] for r in trend}
    said, tested = review(text, basis, names, client, chain, log)
    found = rule_problems(text, basis, places, trend, stances, risks, tags) + said
    report = [p.what for p in found]
    for _ in range(3):
        if not any(p.end for p in found):
            break
        log(f"    (check found {len(found)} problem(s), correcting {len({(p.start, p.end) for p in found if p.end})} sentence(s))")
        text = repair(text, found, basis, client, chain, log)
        found = rule_problems(text, basis, places, trend, stances, risks, tags)
    # One sentence can hold several problems. It is taken out ONCE: the first version cut again at the same place for each
    # of them and swallowed the right sentences behind it (McDonald's, Lowe's and J.B. Hunt, 29 Dec 2026).
    spans = {}
    for p in found:
        spans.setdefault((p.start, p.end), []).append(p)
    left = []
    for (start, end), ps in sorted(spans.items(), reverse=True):
        first, last = text.rfind("\n", 0, start) + 1, text.find("\n", end)
        others = [u for u in units(text, names) if first <= u[0] < (last if last > 0 else len(text)) and u[0] != start]
        if any(must_go(p) for p in ps) and others:
            text = text[:start].rstrip(" ") + (" " if text[end:end + 1] not in (" ", "\n", "") else "") + text[end:]
            left += ["sentence taken out: " + p.what for p in ps if must_go(p)]
        else:
            left += [p.what for p in ps]
    return unquote(text, basis), report, left, tested


def unquote(text, basis):
    """Quotation marks around words that stand in no passage are removed: a paraphrase must not look like a quote."""
    for q in unknown_quotes(text, basis):
        text = re.sub(r"[\u201c\"]" + re.escape(q) + r"[\u201d\"]", lambda _: q, text)
    return text


COLUMNS = (("Revenue growth per year", "revenue_cagr", share, True), ("Revenue growth, last year", "last_year_growth", share, True),
           ("Net margin", "net_margin", share, True), ("Free-cash-flow margin", "fcf_margin", share, True),
           ("Liabilities/equity (lower is better)", "leverage", lambda v: "n/a" if v is None else f"{v:.1f}x", False),
           ("Score in its sector", "sector_score", lambda v: "n/a" if v is None else f"{v:g}", True))


def side_by_side(table):
    """The companies next to each other, as a markdown table. Two companies: one row per measure and who is ahead."""
    rows = [r for r in table if r.get("name")]
    if len(rows) < 2:
        return ""
    def cell(r, key, show):
        x = show(r.get(key))
        if key == "last_year_growth" and r.get("restated"):
            return x + " (a)"
        if key == "revenue_cagr" and r.get("bought"):
            return x + " (b)"
        if key == "fcf_margin" and r.get("fcf_year") and r.get("years") and r["fcf_year"] != r["years"][1]:
            return f"{x} (FY{r['fcf_year']})"
        return x

    notes = (["(a) Like for like: the latest 10-K shows the year before without a business that was sold or split off."]
             if any(r.get("restated") for r in rows) else []) + \
            ["(b) Includes the step of a merger or acquisition: " + "; ".join(f"{r['name']} in FY{', FY'.join(map(str, r['bought']))}" for r in rows if r.get("bought"))
             + "."] * any(r.get("bought") for r in rows)
    if len(rows) > 2:
        head = ["Company", "Growth per year", "Growth, last year", "Net margin", "FCF margin", "Liabilities/equity", "Score", "Stance"]
        body = [[r["name"]] + [cell(r, k, show) for _, k, show, _ in COLUMNS] + [r.get("stance", "")] for r in rows]
    else:
        a, b = rows
        head, body = ["Measure", a["name"], b["name"], "Ahead"], []
        for words, key, show, high in COLUMNS:
            x, y = a.get(key), b.get(key)
            same = x is None or y is None or show(x) == show(y) or (key == "sector_score" and a.get("sector") != b.get("sector"))
            body.append([words, cell(a, key, show), cell(b, key, show), "" if same else (a if (x > y) == high else b)["name"]])
        body.append(["Stance", a.get("stance", ""), b.get("stance", ""), ""])
    out = ["### Side by side [F]", "", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return "\n".join(out + ["| " + " | ".join(r) + " |" for r in body] + ([""] + notes if notes else []))


def flag_words(n):
    return "no red flag" if n == 0 else "one red flag" if n == 1 else f"{NTH_COUNT.get(n, n)} red flags"


NTH_COUNT = {2: "two", 3: "three", 4: "four", 5: "five"}


NO_CASH = ", but no current free cash flow figure"


def held_back(r):
    """A Buy that the missing free cash flow figure turned into a Hold."""
    return bool(r.get("old_cash_flow") and r.get("stance") == "Hold" and not r.get("flags") and (r.get("sector_score") or 0) >= 65)


def method_text(table, years):
    """How the answer was reached: it follows from fixed rules, so Python writes it and it is always right."""
    rows, w = [r for r in table if r.get("name")], AN.DEFAULT_WEIGHTS
    span = "; ".join(f"{r['name']} FY{r['years'][0]}-FY{r['years'][1]}" for r in rows if r.get("years"))
    scores = "; ".join(f"{r['name']} {r['sector_score']:g} of 100, {nth(r['place'][0])} of {r['place'][1]} in {r['sector']}"
                       for r in rows if r.get("sector_score") is not None and r.get("place"))
    ends = " ".join(f"{r['name']}: {('a score of %g and ' % r['sector_score']) if r.get('sector_score') is not None else ''}"
                    f"{flag_words(len(r.get('flags') or []))}{NO_CASH if held_back(r) else ''}, so {r['stance']}." for r in rows)
    return "\n".join([
        "## How we reached this",
        f"1. **Years.** The last {years} fiscal years of each company ({span}). The figures come from the 10-K filings and are "
        f"checked against the SEC data [F].",
        f"2. **Measures.** Revenue growth per year is {100 * w['growth']:.0f}% of the score, average net margin "
        f"{100 * w['profitability']:.0f}%, and strength {100 * w['strength']:.0f}%: the free-cash-flow margin and liabilities/equity. "
        f"Every company is ranked against the others of its sector, so a small and a large one compare fairly.",
        f"3. **Scores.** {scores or 'Too few companies in the sector for a score'} [F].",
        f"4. **Stance.** The rule is fixed and the first match counts: Avoid with a net loss or three red flags; Buy with a "
        f"score of 65 or more, no red flag and a free cash flow figure at most one year old; Hold, watch closely with a red flag or a score under 35; otherwise Hold. {ends}"])


def what_changes(r):
    """What would change a stance, from the same fixed rule."""
    stance_, score, flags = r.get("stance"), r.get("sector_score"), r.get("flags") or []
    if stance_ == "Buy":
        return "What would change it: a red flag or a score under 65 ends the Buy, and a net loss makes it Avoid."
    if held_back(r):
        return "What would change it: a current, positive free cash flow figure makes it a Buy; its score is high enough."
    if stance_ == "Hold":
        return "What would change it: a score of 65 or more makes it a Buy, a red flag makes it Hold, watch closely."
    if stance_ == "Avoid":
        loss, many = any(f.startswith("Net loss in") for f in flags), len(flags) > 2          # CSX earns well: only its three red flags count
        return f"What would change it: {'a profit' if loss else ''}{' and ' if loss and many else ''}{'fewer than three red flags' if many or not loss else ''}."
    if flags:
        then = "a Buy" if (score or 0) >= 65 else "a Hold" if score is None or score >= 35 else "still Hold, watch closely"
        named = "; ".join(f[0].lower() + f[1:] for f in flags)
        return f"What would change it: without its red flag{'s' if len(flags) > 1 else ''} ({named}) it is {then}."
    return "What would change it: a score of 35 or more makes it a Hold."


def analysis_text(text, table, says=None):
    """For every company: the figures and the quotations Python wrote, then the risks and the conclusion of the model."""
    rows = [r for r in table if r.get("name")]
    parts, out = written(text, [r["name"] for r in rows]), []
    for r in rows:
        said = parts[r["name"]]
        why = (says or {}).get(r["name"]) or {}
        blocks = [("Growth", f"{r.get('growth_text') or ''} {said_text(why.get('revenue') or [])}"),
                  ("Profitability", f"{r.get('profit_text') or ''} {said_text(why.get('profit') or [])}"), ("Cash and balance sheet", r.get("cash_text")),
                  ("Risks", said.get("Risks")), ("For an investor", said.get("Investor"))]
        out.append(f"### {r['name']}\n" + "\n\n".join(f"**{k}.** {v.strip()}" for k, v in blocks if (v or "").strip()))
    return "\n\n".join(out)


def assemble(text, table, years, says=None):
    """The report in its final order. Python writes the verdict, the figures, the table, the method, the red flags and the
    stance; the model's risks and conclusions stand between them."""
    parts = {}
    for piece in re.split(r"(?m)^(?=## )", text or ""):
        m = re.match(r"## +([^\n]+)\n?", piece)
        if m:
            parts[m.group(1).strip().lower()] = piece[m.end():].strip()
    rows = {r["name"]: r for r in table if r.get("name")}
    rx, who = name_rx(rows)
    reasons, loose = {}, []
    for line in parts.get("recommendation", "").split("\n"):
        lead = rx.match(FRONT.sub("", line)) if rx else None
        name = who[lead.group(0)] if lead else None
        reason = re.sub(r"^\s*[-*]?\s*(?:\*\*[^*]+\*\*)?[\s:\-]*", "", line)
        if name and not re.match(r"\s*[-*]?\s*\*\*", line):       # no bold label: the name opened the sentence
            reason = line.strip(" -*")
        if name:
            reasons.setdefault(name, reason)
        elif line.strip():
            loose.append(reason)
    if len(rows) == 1 and not reasons:                       # one company: often a sentence that opens with the stance
        reasons[next(iter(rows))] = " ".join(loose)
    advice = []
    for name, r in rows.items():
        reason = only_reasons(STANCE_LEAD.sub("", reasons.get(name, "")).strip()) or \
            "; ".join(f"{k} it: {v[0]}" for k, v in (("for", r.get("pros")), ("against", r.get("cons"))) if v)      # the model left it out
        reason = reason[:1].upper() + reason[1:] + ("" if not reason or re.search(r"[.!?]\s*(?:\[(?:F|S\d+)\])*$", reason) else ".")
        advice.append(f"- **{name} - {r['stance']}:** {reason} {what_changes(r)}".replace("  ", " "))
    return "\n\n".join(x for x in (
        "## Verdict\n" + verdict_text(table), "## Analysis\n" + analysis_text(text, table, says), side_by_side(table),
        method_text(table, years), red_flag_text(table), "## Recommendation\n" + "\n".join(advice)) if x.strip())


WOULD_CHANGE = re.compile(r"\b(?:would|could|might)\b[^.;]*\b(?:shift|change|prompt|move|needed|warrant|trigger|turn|make it)\b|"
                          r"\b(?:down|up)grade", re.I)


def only_reasons(text):
    """The model's own guess of what would change a stance is left out: the rule knows it exactly."""
    kept = [x for x in re.split(r"(?<=[.;])\s+", text or "") if x and not WOULD_CHANGE.search(x)]
    return re.sub(r"\s*;$", ".", " ".join(kept)) if kept else text


STANCE_LEAD = re.compile(r"^(?:\W*(?:buy|avoid|hold,? watch closely|hold)\b\W*)+", re.I)


def whole(text):
    return bool(re.search(r"\[S\d+\]", text or "")) and all(h in text for h in ("## Analysis", "## Recommendation"))


def facts_source(res, facts):
    return {"tag": "F", "company": ", ".join(res.companies), "company_key": None, "year": None, "type": "analysis",
            "section": res.title, "pages": [], "text": facts, "file_name": None}


def cache_key(prompt):
    return hashlib.sha256(f"{VERSION}\x00{SYSTEM}\x00{prompt}".encode("utf-8")).hexdigest()


ANALYSIS_INTENTS = ("sector_rank", "advice", "company_analysis", "compare")


def route(question, agent, plan=None, llm=None):
    """(plan, ToolResult) when the question is for the analyst, else (plan, None). The rules decide first, so an
    ordinary question ("Apple's revenue in 2025") costs no extra model call; the LLM then refines the plan of an
    analysis question (query_understanding.py)."""
    if plan is None:
        rules = Q.rules_plan(question)
        if rules.intent not in ANALYSIS_INTENTS:
            return rules, None
        plan = Q.understand(question, llm=llm) if llm else rules
    complete(agent)                                         # before the ranking: it uses the free cash flow too
    plan, res = agent.run(question, plan=plan)
    if res.tool not in TOOLS or not res.companies:
        return plan, None
    return plan, res


def answer(question, retriever, client, chain, cache, agent, plan=None, llm=None, log=print):
    t0 = time.time()
    plan, res = route(question, agent, plan, llm)
    if res is None:
        return None
    years = agent.years(plan)
    st, extra, trend, places = enrich(agent, res, years)
    shown_names = [R.display_name(c) for c in res.companies]
    facts = facts_text(res, plan, years, st, extra)
    srcs = passages(retriever, res, plan, trend)
    prompt = prompt_for(question, facts, srcs, plan, len(res.companies))
    entry = {"question": question, "tool": res.tool, "title": res.title, "table": res.table, "trend": trend,
             "notes": res.notes, "companies": res.companies, "stances": {R.display_name(c): s for c, (s, _) in st.items()},
             "sources": [facts_source(res, facts)] + srcs, "structured": True, "comparison": False}
    key = cache_key(prompt)
    hit = cache.get(key)
    if isinstance(hit, dict) and hit.get("text"):
        text, used, cached = hit["text"], hit.get("model"), True
        entry["check"] = hit.get("check")
    else:
        budget, wait = getattr(chain, "max_tokens", None), getattr(chain, "timeout", None)
        chain.max_tokens, chain.timeout, A.EFFORT = ANSWER_TOKENS, SECONDS, THINKING
        try:
            used, text = chain.generate(client, prompt, system=SYSTEM, log=lambda m: log(f"    ({m})"))
            text = clean(text)
            if not whole(text) or unwritten(text, shown_names):   # a heading, a citation or a company is missing: ask once more
                _, again = chain.generate(client, prompt + "\n(Use both headings and the labels Risks and Investor, "
                                          "cite the passages, and write a block for every company: " + ", ".join(shown_names) + ".)",
                                          system=SYSTEM, log=lambda m: log(f"    ({m})"))
                again = clean(again)
                text = again if whole(again) and len(unwritten(again, shown_names)) <= len(unwritten(text, shown_names)) else text
            text = without_excuses(without_own_figures(text))
            risks = {x["tag"] for x in srcs if "risk" in str(x["section"]).lower()}
            text, found, left, tested = checked(text, prompt.split("\n\nQUESTION: ")[0], places, client, chain, log,
                                                trend, entry["stances"], risks,
                                                {x["tag"]: (R.display_name(x["company_key"]), x["text"]) for x in srcs})
            text = without_repeats(without_excuses(clean(text)))
            left += [f"no full analysis of {n}" for n in unwritten(text, shown_names)]
            text = assemble(text, res.table, years, {n: management_says(n, srcs, trend) for n in shown_names})
        except A.TooLarge:                              # a kind of DailyQuota, so it comes first
            entry.update(answer=A.NO_MODEL, model=None, cached=False, not_stated=False, error="too_large",
                         seconds=round(time.time() - t0, 2))
            return entry
        except A.DailyQuota:
            entry.update(answer=A.NO_MODEL, model=None, cached=False, not_stated=False, error="no_model",
                         seconds=round(time.time() - t0, 2))
            return entry
        except A.NetworkDown:
            entry.update(answer=A.NO_NET, model=None, cached=False, not_stated=False, error="network",
                         seconds=round(time.time() - t0, 2))
            return entry
        finally:
            chain.max_tokens, chain.timeout, A.EFFORT = budget, wait, None
        entry["check"] = {"tested": tested, "found": found, "left": left}
        cached = False
        if text and tested and not text.endswith(A.TRUNCATED):       # without a review it is not kept
            cache.put(key, {"text": text, "model": used, "check": entry["check"]})
    cited = set(re.findall(r"\[(F|S\d+)\]", text or ""))
    for s in entry["sources"]:
        s["cited"] = s["tag"] in cited
    entry.update(answer=text, model=used, cached=cached, not_stated=False,
                 citations=[{"tag": s["tag"], "company": s["company"], "year": s["year"], "type": s["type"],
                             "page": A.page_str(s["pages"]), "section": s["section"]}
                            for s in entry["sources"] if s.get("cited")],
                 seconds=round(time.time() - t0, 2))
    return entry


DISCLAIMER = re.compile(r"^.*\b(?:not (?:financial|investment) advice|consult (?:a|your) (?:financial|investment) "
                        r"(?:advisor|adviser|professional)|for informational purposes only|do your own research)\b.*$",
                        re.I | re.M)


def clean(text):
    """Unicode tidy-up, and any disclaimer line the model adds anyway is dropped (Sir: no disclaimer)."""
    t = (text or "").translate(A._UNI)
    t = re.sub(r"[【〔［]\s*(F|S\d+)(?:\s*†[^】〕］]*)?\s*[】〕］]", r"[\1]", t)            # 【F】 -> [F]
    t = re.sub(r"\[\s*(F|S\d+)\s*\]", r"[\1]", t)                                        # [ S1 ] -> [S1]
    t = re.sub(r"\[((?:F|S\d+)(?:\s*[,;]\s*(?:F|S\d+))+)\]",
               lambda m: "".join(f"[{x}]" for x in re.findall(r"F|S\d+", m.group(1))), t)   # [F, S1] -> [F][S1]
    t = re.sub(r"\(\s*((?:\[(?:F|S\d+)\][,;\s]*)+)\)", lambda m: "".join(re.findall(r"\[(?:F|S\d+)\]", m.group(1))), t)  # ([F])
    t = re.sub(r"\((S\d+(?:\s*[,;]\s*S\d+)*)\)", lambda m: "".join(f"[{x}]" for x in re.findall(r"S\d+", m.group(1))), t)   # (S3) -> [S3]
    t = re.sub(r"\s*[\[(](?:[\u201c\"'])?(?:Reason for the net margin|Why it moved|Large change|Change,|Who leads|One big step|Two directions|"
               r"Not like for like|Old figure)[^\])\n]*[\])]", "", t)                            # [Reason for the net margin change, X]
    t = re.sub(r"\[Facts?\]\s*(?:\([^()\n]*\)\s*)?", "", t)                                    # [Fact] (reason for net margin change)
    t = re.sub(r"%\s+%", "%", t)
    t = re.sub(r"(\d)\s+%", r"\1%", t)                                                    # 66.9 % -> 66.9%
    t = re.sub(r"(\d)\s*[\u00d7x](?=[\s.,;:)\[*]|$)", r"\1x", t)                           # 1.6 \u00d7 -> 1.6x
    t = re.sub(r"\b(?:the )?FACTS(?: (?:table|summary|section|list|block))?\b", "the SEC-checked figures", t)
    t = re.sub(r"\b(?:the )?SOURCES\b", "the filing passages", t)
    t = re.sub(r"\bFY\s(20\d\d)\b", r"FY\1", t)                                          # FY 2025 -> FY2025
    t = re.sub(r"\*\*([+\-]?\$?\d[\d.,]*(?:\s?(?:%|x|billion|million|points?))?)\*\*", r"\1", spell(t))   # bold figures
    t = re.sub(r"\*\*([^*\n]{2,40})\*\*[\s:\-]*\1\b", r"**\1**", t)                       # **AMD** AMD reported
    t = re.sub(r"(?m)^(\*\*[^*\n]{2,60}\*\*\s+)(Saw|Recorded|Delivered|Posted|Reported|Grew|Generated|Achieved|Increased|Revenue|Net|Free)\b",
               lambda m: m.group(1) + m.group(2).lower(), t)                             # **Block** Recorded -> recorded
    t = DISCLAIMER.sub("", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()




def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("question")
    ap.add_argument("--rules-only", action="store_true", help="understand the question by rules only (no LLM call)")
    ap.add_argument("--db", default="STAGE_1/facts.db")
    a = ap.parse_args()
    A.load_env()
    from retriever import Retriever
    client = A.make_client()
    chain = A.build_chain(client)
    llm = None if a.rules_only else Q.default_llm()
    entry = answer(a.question, Retriever("STAGE_1/vector_store"), client, chain, A.Cache("STAGE_1/answer_cache.json"),
                   AG.Agent(a.db), llm=llm)
    if entry is None:
        print("-> not an analysis question: the ordinary pipeline answers it (python STAGE_1/ask.py)")
        return
    print(f"tool: {entry['tool']}   model: {entry['model']}   cached: {entry['cached']}   {entry['seconds']} s")
    print(f"{entry['title']}\n")
    print(entry["answer"])
    c = entry.get("check") or {}
    print(f"\nCHECK: {c.get('tested', 0)} claim(s) tested, {len(c.get('found') or [])} problem(s) found in the draft, {len(c.get('left') or [])} problem(s) "
          f"left")
    for x in (c.get("found") or []) + [f"LEFT: {x}" for x in c.get("left") or []]:
        print(f"  - {x}")
    print("\nTABLE:")
    for r in entry["table"]:
        print("  " + ", ".join(f"{k}={v}" for k, v in r.items() if not k.endswith("_text") and k not in ("pros", "cons", "flag_details")))
    print("\nSOURCES:")
    for s in entry["sources"]:
        mark = "*" if s.get("cited") else " "
        print(f" {mark}[{s['tag']}] {s['company']} {s['year'] or ''} {s['section'][:70]} {'p' + A.page_str(s['pages']) if s['pages'] else ''}")


if __name__ == "__main__":
    main()
