"""
query_understanding.py  -  turns a user's question (plain English or Roman Urdu) into a structured QUERY PLAN:
what kind of question it is, which companies / sectors / metrics / years it is about, and the question rewritten
in financial terms. The agent (next step) uses the plan to pick the right tool.

    "tech mein kis ki kamai sab se zyada barh rahi hai?"
      -> intent=sector_rank, sectors=[Technology], metrics=[revenue], rewritten="Which Technology companies have
         the fastest revenue growth?"

Two layers, so it never fails:
  1. rules      word lists (English + Roman Urdu), our sector aliases, company names and metric patterns.
                Free, instant, and always available.
  2. LLM        reads the question with the allowed values (companies, sectors, metrics, intents) and returns JSON,
                validated with Pydantic. Anything outside the allowed values is dropped. If no model answers or the
                JSON is broken, the rules plan is used.
  The final plan = the LLM plan, plus any company / sector / year the rules found that the LLM missed.

Try it (repo root):
    python STAGE_1/query_understanding.py "tech mein top 5 companies kaun si hain"
    python STAGE_1/query_understanding.py "Boeing mein invest karun ya nahi?" --rules-only
"""
import argparse
import csv
import difflib
import json
import re
import sys
from pathlib import Path
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, ValidationError

import sectors as S
import xbrl_db as X
import company_names as CN

HERE = Path(__file__).resolve().parent

INTENTS = ("lookup", "trend", "compare", "sector_rank", "company_analysis", "why", "advice", "about", "out_of_scope")
INTENT_HELP = {
    "lookup": "one fact or number from a filing (what was X's revenue in 2023)",
    "trend": "how one metric of one company moved over several years",
    "compare": "two or more named companies side by side",
    "sector_rank": "rank or screen companies, of one sector or of all of them (top 5 tech, any five companies whose "
                   "revenue grew, who is losing money in transport)",
    "company_analysis": "overall picture of one company: how it is doing, what is going on",
    "why": "the reasons behind a change (why did revenue fall)",
    "advice": "should I invest / which company is better to invest in",
    "about": "about this assistant itself: who are you, who built you, where do your answers come from",
    "out_of_scope": "not about our companies' filings (weather, other companies like Tesla, general chat)",
}
# Our metric keys (financials_db.METRIC_LABELS) and the words people use for them.
METRICS = ("revenue", "net_income", "operating_income", "gross_profit", "eps_diluted", "rnd", "total_assets",
           "total_liabilities", "equity", "cash", "operating_cash_flow", "capex", "free_cash_flow", "debt",
           "margin", "dividends")

# ---------- Roman Urdu / plain words ----------
WORDS = {
    "revenue": r"kamai|kamaai|aamdani|amdani|bikri|sales\b",
    "net_income": r"munaa?f[ae]|profit|faida|faaida|nuq?s(?:a|aa)n|nuksaan|nuksan|loss|ghata|ghaata|khasara",
    "debt": r"qarz|qarza|karz|karza|debt|borrow|loan",
    "cash": r"naqdi|cash",
    "margin": r"margin",
    "free_cash_flow": r"free cash flow|fcf",
    "dividends": r"dividends?|munafa taqseem",
}
COVERED_YEARS = range(2016, 2027)                # FY2016-FY2026 in our filings
RANK = re.compile(r"\b(?:top|best|worst|leading|rank\w*|sab ?se (?:acha|achi|ache|behtar|zyada|ziada|kam|bura|buri|"
                  r"tez)|behtareen|number one|no\.? ?1|kaun ?si|kon ?si|kaunsi|konsi|kin companies|which companies|"
                  r"strongest|weakest|fastest|slowest|highest|lowest)\b", re.I)
COMPARE = re.compile(r"\b(?:vs\.?|versus|compare\w*|comparison|muqabla|muqabila|farq|difference|better than|"
                     r"behtar hai ya)\b", re.I)
WHY = re.compile(r"\b(?:why|kyun|kyon|kiyon|kyoon|wajah|waja|reason\w*|cause\w*|kis wajah)\b", re.I)
BEST_BUY = re.compile(r"\bbest\s?buy\b", re.I)
BOUGHT = re.compile(r"\b(?:what|whom|which \w+|why) (?:did|does|has)\b[^?.]*\bbuy\b|\bbuy ?backs?\b|\bshare buying\b", re.I)          # "What did Home Depot buy in 2024?" asks for no advice
ADVICE = re.compile(r"\b(?:invest\w*|kharid\w*|khareed\w*|buy|paisa lagana|paise lagaun|paisa lagaun|paisa lagau|"
                    r"portfolio|recommend\w*|mashwara)\b", re.I)
TREND = re.compile(r"\b(?:trend|over time|history|growth|grow\w*|barh|badh|gir|girawat|decline\w*|fall\w*|"
                   r"(?:last|past|pichh?le|pichhle) \d+ (?:years|saal)|saalon|har saal|over the years)\b", re.I)
STATUS = re.compile(r"\b(?:how is|how's|kaisa|kaisi|kya chal raha|kya ho raha|haal|halat|doing|performance|"
                    r"perform\w*|overview|picture|aajkal|aaj kal|recently)\b", re.I)
ABOUT = re.compile(r"\b(?:who are you|who (?:built|made|created|developed) you|wh?o (?:built|made) you|"
                   r"(?:from )?where do (?:you|yu) (?:get|g[iu]ve|answer|take)|your (?:sources?|data)|"
                   r"aap kaun|ap kon|tum kaun|kis ne banaya|kahan se jawab)\b", re.I)
SCREEN = re.compile(r"\b(?:any|top|which|kaun ?si|konsi|kon si) (?:\d+|two|three|four|five|ten|paanch|panch|das) "
                    r"companies\b|\bcompanies (?:whose|that|which|with|jin ki|jinki)\b|\ball (?:the )?companies\b",
                    re.I)
DETAILS = re.compile(r"\b(?:details?|tell me about|batao|bataen|bataiye|profile|overview|introduction|summary)\b", re.I)
SECTOR_WORD = re.compile(r"\b([a-z][a-z&-]+) (?:sector|industry|companies)\b", re.I)
LOSS = re.compile(r"\b(?:nuq?s(?:a|aa)n|nuksaan|nuksan|loss\w*|ghata|ghaata|khasara|losing money)\b", re.I)
LAST_N = re.compile(r"\b(?:last|past|pichh?le|pichhle|previous) (\d+) (?:fiscal )?(?:years|saal)\b", re.I)
RECENT = re.compile(r"\b(?:recent|latest|last|most recent|pichh?le|pichhle|is) (?:fiscal )?(?:year|saal)\b", re.I)
YEAR = re.compile(r"\b(?:fy ?)?((?:19|20)\d{2})\b", re.I)
SINCE = re.compile(r"\bsince (?:fy ?)?(20\d\d)\b|\b(20\d\d) (?:se (?:ab|aaj|le ?kar)\b|ke ba+d\b|onwards?\b)|\bafter (20\d\d)\b", re.I)
# a question on the line through the years, not on one year: "kabhi upar kabhi neeche", "har saal loss loss, kab se chal raha hai"
LONG = re.compile(r"\bkabhi (?:\w+ ){1,3}kabhi\b|\bups? and downs?\b|\bfluctuat\w*|\butaa?r charh?aa?[ow]\b|\bkab se\b|\bsince when\b|\bhar saal (?:nuq?s\w+|loss|ghata|gir\w*)|\bevery year\b.*\bloss\w*|\bbetween 20\d\d and 20\d\d\b"
                  r"|\bfrom 20\d\d to 20\d\d\b", re.I)
LAST_YEAR = 2025                                 # the newest year that nearly all companies have


class QueryPlan(BaseModel):
    intent: Literal[INTENTS] = "lookup"
    companies: List[str] = Field(default_factory=list)
    sectors: List[str] = Field(default_factory=list)
    metrics: List[str] = Field(default_factory=list)
    years: List[int] = Field(default_factory=list)
    period_years: Optional[int] = None          # "last 5 years" -> 5
    rewritten: str = ""                          # the question in plain financial English
    unknown_sectors: List[str] = Field(default_factory=list)   # "power sector": a sector we do not cover
    notes: List[str] = Field(default_factory=list)              # e.g. a year outside FY2016-FY2026
    group: str = ""                              # "Beverages": a part of a sector; companies holds its members
    source: str = "rules"                        # rules | llm | llm+rules


# ---------- company names ----------

def company_aliases(csv_path=S.CSV_PATH):
    """{lower-case alias: company name in our data} from sectors.csv plus the names in xbrl_db.TICKERS."""
    out = {}
    if not Path(csv_path).exists():
        return out
    with open(csv_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    by_ticker = {r["ticker"]: r["company"] for r in rows}
    for r in rows:
        clean = re.sub(r"[_]+", " ", r["company"]).strip()
        out[clean.lower()] = r["company"]
        short = re.sub(r"\b(?:inc|plc|corp|corporation|company|networks|technologies|automation|electric)\b\.?", "",
                       clean, flags=re.I).strip()
        if len(short) > 2:
            out[short.lower()] = r["company"]
    for alias, tickers in X.TICKERS.items():
        for t in tickers:
            if t in by_ticker:
                out.setdefault(alias.lower(), by_ticker[t])
    known = set(by_ticker.values())
    for alias, company in CN.ALIASES.items():          # everyday names: Wendy's, ExxonMobil, P&G, Take-Two
        if company in known:
            out.setdefault(alias, company)
    return out


def company_caps(csv_path=S.CSV_PATH):
    """{name in capitals: company}: every ticker (LOW, UPS, MA) plus NYT, FIS ... -- counted only in capitals."""
    out = {}
    if Path(csv_path).exists():
        with open(csv_path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("ticker"):
                    out[r["ticker"].upper()] = r["company"]
    known = set(out.values())
    out.update({c: n for c, n in CN.CAPS.items() if n in known})
    if "Fiserv" in known:
        out.setdefault("FI", "Fiserv")
    return out


_CAPS = None


def find_companies(question, aliases, caps=None):
    """Company names in the question: aliases as whole words (longest first) in both normalized forms of the
    question (apostrophes dropped: Wendy's -> wendys; possessive dropped: Nike's -> nike), tickers only in capitals."""
    global _CAPS
    if caps is None:
        if _CAPS is None:
            _CAPS = company_caps()
        caps = _CAPS
    found = {}
    for low in CN.normalize(question):
        for alias in sorted(aliases, key=len, reverse=True):
            m = re.search(rf"(?<![a-z0-9&]){re.escape(alias)}(?![a-z0-9&])", low)
            if m and aliases[alias] not in found:
                found[aliases[alias]] = m.start()
                low = low[:m.start()] + " " * (m.end() - m.start()) + low[m.end():]   # 'palo alto networks' != 'alto'
    for c, company in caps.items():
        m = re.search(rf"(?<![A-Za-z0-9&]){re.escape(c)}(?![A-Za-z0-9&])", question)
        if m and company not in found:
            found[company] = m.start()
    return sorted(found, key=found.get)                                           # in the order they were named


def find_metrics(question):
    try:
        from financials_db import detect_metrics
        found = list(detect_metrics(question))
    except Exception:                                             # noqa: BLE001  (facts tables not needed here)
        found = []
    for m, rx in WORDS.items():
        if re.search(rf"\b(?:{rx})", question, re.I) and m not in found:
            found.append(m)
    return [m for m in found if m in METRICS]


PLAIN_WORDS = {"block", "target", "visa", "delta", "watts", "roper", "amex"}          # a near miss of these is more often a word than a company


def spelled(question, aliases=None):
    """The question with the names of companies as they are written: "amzon ka profit" -> "Amazon ka profit". Only when no company and no sector was understood, and only for a word that
    is very close to one single name. Before that "microsft 2024" found nothing at all (2 Jan 2027)."""
    aliases = company_aliases() if aliases is None else aliases
    if find_companies(question, aliases) or S.find_sectors(question):
        return question
    names = [a for a in aliases if len(a) >= 5 and " " not in a and a not in PLAIN_WORDS]

    def right(m):
        word = m[0].lower()
        near = [a for a in difflib.get_close_matches(word, names, 3, 0.83) if a[0] == word[0]]
        return shown_name(aliases[near[0]]) if near and len({aliases[a] for a in near}) == 1 and word not in WORDS_HERE else m[0]
    return re.sub(r"[A-Za-z]{4,}", right, question)


# everyday words that look like a name
WORDS_HERE = {"intent", "internal", "inter", "apply", "applied", "costs", "cost", "starts", "start", "service", "services", "visible", "general", "market", "paper", "master", "united", "union", "block", "target", "walk"}


def over_years(question, plan):
    """Does the question ask for the line through many years of one company?"""
    return len(plan.companies) == 1 and bool(LONG.search(question) or (SINCE.search(question) and (plan.period_years or 0) > 2))


def shown_name(company):
    from retriever import display_name
    return display_name(company)


def with_names(question):
    """"dividends of computers" -> "dividends of computers (Apple, Dell)": the ordinary pipeline searches by company names."""
    plan = rules_plan(question)
    return f"{question} ({', '.join(shown_name(c) for c in plan.companies)})" if plan.group else question


# ---------- layer 1: rules ----------

def rules_plan(question, aliases=None):
    aliases = company_aliases() if aliases is None else aliases
    comps = find_companies(question, aliases)
    secs = S.find_sectors(question)
    narrow = S.find_group(question) if not comps else None      # "beverages": Coca-Cola and PepsiCo, not all of Consumer Goods
    if narrow:
        by_ticker = company_caps()
        comps = [by_ticker[t] for t in narrow[1] if t in by_ticker]
        secs, narrow = ([], narrow[0]) if comps else (secs, None)
    mets = find_metrics(question)
    years = sorted({int(y) for y in YEAR.findall(question)})
    m = LAST_N.search(question)
    period = int(m.group(1)) if m else (1 if RECENT.search(question) else None)

    since = SINCE.search(question)
    if since and not period and len(years) == 1 and years[0] < LAST_YEAR:
        period = LAST_YEAR - years[0]                        # "2020 ke baad", "2016 se ab tak"

    known_words = {w for words in S.ALIASES.values() for w in words}
    unknown = [w.lower() for w in SECTOR_WORD.findall(question)
               if w.lower() not in known_words and w.lower() not in ("the", "these", "those", "all", "any", "other",
                                                                        "which", "top", "five", "best", "our", "this", "us", "american",
                                                                        "big", "large", "small", "public", "listed",
                                                                        "good", "major", "many", "some", "such",
                                                                        "different", "same", "of", "in", "your", "sa", "si", "se",
                                                                        "ka", "ki", "ke", "kis", "kaunsa", "konsa", "har", "sab", "is", "us", "apne",
                                                                        "its", "their", "whole", "entire", "each", "every", "between", "what", "tez",
                                                                        "two", "ten", "and", "aur", "growing", "margin", "margins", "growth",
                                                                        "revenue", "profit", "debt", "average", "median", "strongest", "weakest", "fastest")
               and not secs and not find_companies(w, aliases)]

    if ABOUT.search(question) and not comps:
        intent = "about"
    elif ADVICE.search(BEST_BUY.sub(" ", BOUGHT.sub(" ", question))):         # "Compare Target and Best Buy" asks for no advice
        intent = "advice"
    elif (secs or unknown or SCREEN.search(question)) and not comps:
        intent = "sector_rank"
    elif len(comps) >= 2 or (comps and COMPARE.search(question)):
        intent = "compare"
    elif WHY.search(question):
        intent = "why"
    elif narrow and not mets:                                # "tell me about coffee"
        intent = "company_analysis"
    elif comps and (STATUS.search(question) or (DETAILS.search(question) and not mets and not years)):
        intent = "company_analysis"
    elif comps and (TREND.search(question) or period):
        intent = "trend"
    elif not comps and not secs and not mets:
        intent = "out_of_scope"
    else:
        intent = "lookup"
    if intent in ("sector_rank", "advice") and LOSS.search(question) and "net_income" not in mets:
        mets.append("net_income")
    notes = [f"FY{y} is outside the filings we have (FY2016-FY2026)" for y in years if y not in COVERED_YEARS]
    if narrow:
        notes.append(f"{narrow} in our data: {', '.join(shown_name(c) for c in comps)}")
    if unknown:
        notes.append(f"No '{unknown[0]}' sector in our {S.N_COMPANIES} companies; sectors covered: {', '.join(S.all_sectors())}")
    return QueryPlan(intent=intent, companies=comps, sectors=secs, metrics=mets, years=years, period_years=period,
                     rewritten=question.strip(), unknown_sectors=unknown, notes=notes,
                     group=narrow or "", source="rules")


# ---------- layer 2: LLM ----------

SYSTEM = """You turn a user's question about US company annual reports (10-K filings) into a JSON query plan.
The user may write in English or Roman Urdu (Urdu in Latin letters), often in plain everyday words.
Reply with ONE JSON object and nothing else."""


def llm_prompt(question, companies, sectors):
    intents = "\n".join(f'  "{k}": {v}' for k, v in INTENT_HELP.items())
    return f"""Question: {question}

Allowed values (use ONLY these, spelled exactly):
companies: {json.dumps(companies)}
sectors: {json.dumps(sectors)}
metrics: {json.dumps(list(METRICS))}
intents:
{intents}

Roman Urdu hints: kamai/aamdani = revenue (or profit if they mean what is left), munafa = profit (net_income),
nuqsan/ghata/loss = net loss (net_income), qarz = debt, kyun/wajah = why, muqabla/farq = compare,
invest/khareedna/paisa lagana = advice, sab se acha/top/behtareen = rank, pichhle 5 saal = last 5 years.

Return JSON with keys:
  "intent": one intent,
  "companies": companies named (empty if none; a company not in the list means out_of_scope),
  "sectors": sectors meant (empty if none),
  "metrics": metrics needed to answer (empty if none),
  "years": specific fiscal years named, as numbers,
  "period_years": N for "last N years", else null,
  "rewritten": the question rewritten in clear financial English with exact company / sector names."""


def parse_llm(text, companies, sectors):
    """LLM text -> QueryPlan with only allowed values, or None."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        raw = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(raw, dict):
        return None
    lower = {c.lower(): c for c in companies}
    raw["companies"] = [lower[c.lower()] for c in raw.get("companies") or [] if isinstance(c, str) and c.lower() in lower]
    raw["sectors"] = [s for s in raw.get("sectors") or [] if s in sectors]
    raw["metrics"] = [x for x in raw.get("metrics") or [] if x in METRICS]
    raw["years"] = [int(y) for y in raw.get("years") or [] if str(y).isdigit() and 1990 < int(y) < 2100]
    if raw.get("intent") not in INTENTS:
        raw["intent"] = "lookup"
    p = raw.get("period_years")
    raw["period_years"] = int(p) if isinstance(p, (int, float)) or (isinstance(p, str) and p.isdigit()) else None
    raw["rewritten"] = str(raw.get("rewritten") or "")
    try:
        return QueryPlan(**{k: raw[k] for k in QueryPlan.model_fields if k in raw}, source="llm")
    except ValidationError:
        return None


def merge(llm, rules):
    """LLM plan + what the rules found and the LLM missed (names in the question are facts, not guesses)."""
    if llm is None:
        return rules
    if rules.group:                                          # the group is exact; the model would widen it to the sector
        return rules.model_copy(update={"metrics": list(dict.fromkeys(rules.metrics + llm.metrics)), "source": "llm+rules"})
    out = llm.model_copy(deep=True)
    added = False
    for field in ("companies", "sectors", "years"):
        for v in getattr(rules, field):
            if v not in getattr(out, field):
                getattr(out, field).append(v)
                added = True
    if out.period_years is None and rules.period_years:
        out.period_years, added = rules.period_years, True
    if not out.rewritten:
        out.rewritten = rules.rewritten
    out.unknown_sectors = list(dict.fromkeys(out.unknown_sectors + rules.unknown_sectors))
    if rules.notes and any(n not in out.notes for n in rules.notes):
        out.notes, added = list(dict.fromkeys(out.notes + rules.notes)), True
    # "power sector": we have no such sector; if the LLM picked one anyway, say it is only the closest match
    if rules.unknown_sectors and not rules.sectors and out.sectors:
        out.notes.append(f"Closest sector we have: {', '.join(out.sectors)} "
                         f"(the question asked about '{rules.unknown_sectors[0]}')")
        added = True
    # a company we cover was named, so it is not out of scope
    if out.intent == "out_of_scope" and (out.companies or out.sectors):
        out.intent, added = rules.intent if rules.intent != "out_of_scope" else "lookup", True
    out.source = "llm+rules" if added else "llm"
    return out


def understand(question, llm=None, aliases=None):
    """The query plan. `llm(prompt, system) -> text` is optional; without it (or if it fails) the rules plan is used."""
    aliases = company_aliases() if aliases is None else aliases
    rules = rules_plan(question, aliases)
    if llm is None:
        return rules
    companies = sorted(set(aliases.values()))
    try:
        text = llm(llm_prompt(question, companies, S.all_sectors()), SYSTEM)
    except Exception:                                             # noqa: BLE001  (no model / network -> rules)
        return rules
    return merge(parse_llm(text, companies, S.all_sectors()), rules)


def default_llm():
    """The project's model chain (Gemini, then Groq; or QUERY_MODELS in .env) as llm(prompt, system) -> text."""
    import answer as A
    A.load_env()
    clients = A.make_client()
    chain = A.build_chain(clients, env_name="QUERY_MODELS")

    def call(prompt, system):
        _, text = chain.generate(clients, prompt, system=system, log=lambda *a: None)
        return text
    return call


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="Question -> query plan")
    ap.add_argument("question")
    ap.add_argument("--rules-only", action="store_true", help="no LLM call")
    a = ap.parse_args()
    plan = understand(a.question, llm=None if a.rules_only else default_llm())
    print(json.dumps(plan.model_dump(), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
