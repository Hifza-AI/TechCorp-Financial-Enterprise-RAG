"""
agent.py  -  the "manager": reads the query plan (query_understanding.py), picks a tool, runs it and returns the
facts the answer will be written from. All numbers come from Python (analysis.py on the SEC-checked financials
table); the LLM only writes the final answer from these facts (next step).

    plan.intent        tool                what it returns
    sector_rank   ->   sector_rank         ranking of a sector (or of all companies), focused on what was asked
                                           (overall score, revenue growth, or who is losing money)
    company_analysis   company_analysis    one company's 5-year picture + red flags + rank among its peers
    compare       ->   compare             the named companies side by side (when no single number is asked)
    advice        ->   advice              analysis + score + red flags + a rule-based signal per company
    lookup, why, trend, about, out_of_scope, or a compare of one number
                  ->   rag                 the existing pipeline (answer.answer_one), unchanged

Small sectors are handled honestly: a sector with fewer than MIN_PEERS companies says so, shows each company's
own picture and its rank among all companies instead of a ranking that means nothing.

Try it (repo root):
    python STAGE_1/agent.py "tech mein top 5 companies kaun si hain"
    python STAGE_1/agent.py "energy sector ki top companies" --rules-only
"""
import argparse
import re
import sys
from dataclasses import dataclass, field
from typing import List, Optional

import analysis as AN
import query_understanding as Q
import sectors as S

MIN_PEERS = 3
NUMBER_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "das": 10}
TOP_N = re.compile(r"\b(?:top|any|best|worst|kaun ?si|konsi|kon si|which)\s+(\d+|" + "|".join(NUMBER_WORDS) + r")\b",
                   re.I)
GROWTH = re.compile(r"\b(?:grow\w*|growth|increas\w*|barh|badh|rising|fastest|tez)\b", re.I)


@dataclass
class ToolResult:
    tool: str                                        # sector_rank | company_analysis | compare | advice | rag
    title: str = ""
    lines: List[str] = field(default_factory=list)   # facts in plain sentences, each one computed
    table: List[dict] = field(default_factory=list)  # rows for a table / chart
    companies: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)   # honest limits: small sector, missing data, out of range
    question: str = ""                               # the question to send to the RAG pipeline (tool = rag)


# ---------- routing ----------

def route(plan):
    if plan.companies and plan.metrics == ["dividends"] and plan.intent != "advice":
        return "rag"                                 # the analyst has no dividends; the filings and SEC figures do
    if plan.intent == "sector_rank":
        return "sector_rank"
    if plan.intent == "advice":
        return "advice" if (plan.companies or plan.sectors or plan.unknown_sectors) else "sector_rank"
    if plan.intent == "company_analysis" and plan.companies:
        return "company_analysis"
    # a compare of one number in one year ("net income in 2025") is a lookup the existing pipeline does well
    if plan.intent == "compare" and len(plan.companies) >= 2 and not (plan.metrics and plan.years):
        return "compare"
    return "rag"


def top_n(question, default=5):
    m = TOP_N.search(question)
    if not m:
        return default
    v = m.group(1).lower()
    return int(v) if v.isdigit() else NUMBER_WORDS.get(v, default)


# ---------- text helpers ----------

def pct(v):
    return AN.pct(v)


def money(v):
    return AN.money(v)


def yoy(p):
    """Revenue growth in the latest year (vs the year before), or None."""
    rows, last = p["rows"], p["last_year"]
    prev = rows.get(last - 1, {}).get("revenue")
    cur = rows[last]["revenue"]
    return (cur - prev) / prev if prev and cur is not None and prev > 0 else None


def profile_line(p):
    L = p["latest"]
    lev = "negative equity" if L["negative_equity"] else (f"{L['leverage']:.1f}x" if L["leverage"] else "n/a")
    return (f"{p['company']} (FY{p['last_year']}): revenue {money(L['revenue'])}, growth per year "
            f"{pct(p['revenue_cagr'])} over FY{p.get('growth_base', p['first_year'])}-FY{p['last_year']}, last-year growth {pct(yoy(p))}, "
            f"net income {money(L['net_income'])} (margin {pct(L['net_margin'])}), free cash flow {money(L['fcf'])}, "
            f"liabilities/equity {lev}. Red flags: {'; '.join(p['red_flags']) or 'none'}."
            + "".join(f" Note: {n}." for n in p.get("notes", [])))


def row(p, extra=None):
    L = p["latest"]
    r = {"company": p["company"], "fiscal_year": p["last_year"], "revenue": L["revenue"],
         "revenue_cagr": p["revenue_cagr"], "last_year_growth": yoy(p), "net_income": L["net_income"],
         "net_margin": L["net_margin"], "fcf": L["fcf"], "red_flags": len(p["red_flags"])}
    r.update(extra or {})
    return r


def signal(p, score=None):
    """A plain, rule-based reading for advice questions; the LLM explains it, it does not invent one."""
    flags = len(p["red_flags"])
    loss = (p["latest"]["net_income"] or 0) < 0
    if loss or flags >= 3:
        return "weak: avoid for now"
    if score is not None and score >= 65 and flags == 0:
        return "strong: among the best in its group"
    if flags >= 1 or (score is not None and score < 35):
        return "mixed: be careful"
    return "steady"


# ---------- tools ----------

class Agent:
    def __init__(self, db="STAGE_1/facts.db"):
        self.db = db
        self._panel = None
        self._all = None

    def panel(self):
        if self._panel is None:
            self._all = sorted({c for s in S.all_sectors() for c in S.companies_in(s, self.db)})
            self._panel = AN.load_panel(self.db, self._all)
        return self._panel

    def all_companies(self):
        self.panel()
        return self._all

    def years(self, plan):
        return plan.period_years if plan.period_years and plan.period_years > 1 else 5

    def rank_in_all(self, company, years):
        """Rank of one company among all companies by the overall score -> (rank, total)."""
        card = AN.scorecard(self.panel(), self.all_companies(), years)
        names = [r["company"] for r in card["ranking"]]
        return (names.index(company) + 1, len(names)) if company in names else (None, len(names))

    # ---- sector ranking ----
    def sector_rank(self, plan, question):
        n, years = top_n(question), self.years(plan)
        res = ToolResult("sector_rank", notes=list(plan.notes))
        if plan.sectors:
            comps = sorted({c for s in plan.sectors for c in S.companies_in(s, self.db)})
            group = " and ".join(plan.sectors)
        else:
            comps = self.all_companies()
            group = f"all {len(comps)} companies"
            if plan.unknown_sectors:
                res.notes.append(f"Ranked across {group} instead of the '{plan.unknown_sectors[0]}' sector")
        if plan.sectors and len(comps) < MIN_PEERS:
            return self.small_sector(plan, comps, group, years, res)

        card = AN.scorecard(self.panel(), comps, years)
        ranking = card["ranking"]
        losers_q = Q.LOSS.search(question) is not None
        growth_q = "revenue" in plan.metrics and GROWTH.search(question) is not None
        if losers_q:
            ranking = sorted(ranking, key=lambda r: (r["profile"]["latest"]["net_income"] or 0))
            focus = "losses: lowest net income first"
        elif growth_q:
            key = (lambda r: yoy(r["profile"]) if yoy(r["profile"]) is not None else -9) if plan.period_years == 1 \
                else (lambda r: r["profile"]["revenue_cagr"] if r["profile"]["revenue_cagr"] is not None else -9)
            ranking = sorted(ranking, key=key, reverse=True)
            focus = "revenue growth in the latest year" if plan.period_years == 1 else f"revenue growth per year"
        else:
            w = card["weights"]
            focus = (f"overall score: growth {int(100 * w['growth'])}%, profitability {int(100 * w['profitability'])}%"
                     f", strength {int(100 * w['strength'])}%")
        res.title = f"{group}: top {min(n, len(ranking))} by {focus} (last {years} years)"
        if losers_q:
            shown = [r for r in ranking if (r["profile"]["latest"]["net_income"] or 0) < 0] or ranking[:n]
            if not any((r["profile"]["latest"]["net_income"] or 0) < 0 for r in ranking):
                res.notes.append(f"No company in {group} had a net loss in its latest year; lowest profits shown")
            shown = shown[:n]
        else:
            shown = ranking[:n]
        for i, r in enumerate(shown, 1):
            p = r["profile"]
            res.lines.append(f"{i}. score {r['score']}/100 -- " + profile_line(p))
            res.table.append(row(p, {"rank": i, "score": r["score"]}))
            res.companies.append(p["company"])
        res.lines.append(f"Companies in the group: {len(ranking)}.")
        if card["missing"]:
            res.notes.append(f"No trusted revenue data: {', '.join(card['missing'])}")
        return res

    def small_sector(self, plan, comps, group, years, res):
        res.title = f"{group}: only {len(comps)} compan{'y' if len(comps) == 1 else 'ies'} in our data"
        total = len(self.all_companies())
        res.notes.append(f"{group} has only {len(comps)} of our {total} companies, so a sector ranking is not "
                         f"meaningful; each company is shown with its rank among all {total} companies instead")
        for c in comps:
            p = AN.profile(self.panel(), c, years)
            if not p:
                continue
            rank, total = self.rank_in_all(c, years)
            res.lines.append(profile_line(p) + (f" Rank among all {total} companies: {rank}." if rank else ""))
            res.table.append(row(p, {"rank_in_all": rank}))
            res.companies.append(c)
        return res

    # ---- one company ----
    def company_analysis(self, plan, question):
        years = self.years(plan)
        res = ToolResult("company_analysis", notes=list(plan.notes))
        for c in plan.companies:
            p = AN.profile(self.panel(), c, years)
            if not p:
                res.notes.append(f"No trusted numbers for {c}")
                continue
            sector = next((s for s in S.all_sectors() if c in S.companies_in(s, self.db)), None)
            peers = S.companies_in(sector, self.db) if sector else []
            line = profile_line(p)
            if len(peers) >= MIN_PEERS:
                card = AN.scorecard(self.panel(), peers, years)
                names = [r["company"] for r in card["ranking"]]
                if c in names:
                    line += f" Rank in {sector}: {names.index(c) + 1} of {len(names)}."
            rank, total = self.rank_in_all(c, years)
            if rank:
                line += f" Rank among all {total} companies: {rank}."
            res.lines.append(line)
            res.table.append(row(p, {"sector": sector}))
            res.companies.append(c)
        res.title = f"{', '.join(res.companies)}: last {years} years"
        return res

    # ---- several companies ----
    def compare(self, plan, question):
        years = self.years(plan)
        res = ToolResult("compare", notes=list(plan.notes))
        card = AN.scorecard(self.panel(), plan.companies, years)
        for r in card["ranking"]:
            p = r["profile"]
            res.lines.append(profile_line(p))
            res.table.append(row(p, {"score_in_pair": r["score"]}))
            res.companies.append(p["company"])
        if len(card["ranking"]) >= 2:
            a, b = card["ranking"][0], card["ranking"][-1]
            res.lines.append(f"On growth, profitability and strength together, {a['company']} scores higher "
                             f"({a['score']} vs {b['score']} within this comparison).")
        res.title = f"{' vs '.join(plan.companies)}: last {years} years"
        if card["missing"]:
            res.notes.append(f"No trusted numbers: {', '.join(card['missing'])}")
        return res

    # ---- advice ----
    def advice(self, plan, question):
        years = self.years(plan)
        if not plan.companies:                       # "which tech company should I invest in" -> ranking + signals
            res = self.sector_rank(plan, question)
            res.tool = "advice"
            card = {r["company"]: r for r in AN.scorecard(self.panel(), res.companies or [], years)["ranking"]}
            for i, c in enumerate(res.companies):
                p = AN.profile(self.panel(), c, years)
                res.table[i]["signal"] = signal(p, card.get(c, {}).get("score"))
                res.lines[i] += f" Signal: {res.table[i]['signal']}."
        else:
            res = self.company_analysis(plan, question)
            res.tool = "advice"
            for i, c in enumerate(res.companies):
                p = AN.profile(self.panel(), c, years)
                sector = res.table[i].get("sector")
                peers = S.companies_in(sector, self.db) if sector else []
                score = None
                if len(peers) >= MIN_PEERS:
                    score = next((r["score"] for r in AN.scorecard(self.panel(), peers, years)["ranking"]
                                  if r["company"] == c), None)
                res.table[i]["signal"] = signal(p, score)
                res.lines[i] += f" Signal: {res.table[i]['signal']}."
        res.notes.append("Based only on the 10-K numbers in our data (no share price or valuation)")
        return res

    # ---- entry ----
    def run(self, question, plan=None, llm=None):
        plan = plan or Q.understand(question, llm=llm)
        tool = route(plan)
        if tool == "rag":
            return plan, ToolResult("rag", question=plan.rewritten or question, notes=list(plan.notes))
        return plan, getattr(self, tool)(plan, question)


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="Question -> plan -> tool -> facts")
    ap.add_argument("question")
    ap.add_argument("--rules-only", action="store_true", help="no LLM call for understanding the question")
    ap.add_argument("--db", default="STAGE_1/facts.db")
    a = ap.parse_args()
    llm = None if a.rules_only else Q.default_llm()
    plan, res = Agent(a.db).run(a.question, llm=llm)
    print(f"plan: intent={plan.intent} companies={plan.companies} sectors={plan.sectors} metrics={plan.metrics} "
          f"years={plan.years} period={plan.period_years} ({plan.source})")
    print(f"tool: {res.tool}")
    if res.tool == "rag":
        print(f"-> the existing RAG pipeline answers: {res.question}")
    else:
        print(f"\n{res.title}")
        for line in res.lines:
            print("  " + line)
    for n in res.notes:
        print(f"  note: {n}")


if __name__ == "__main__":
    main()
