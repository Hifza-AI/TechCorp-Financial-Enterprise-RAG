"""
answer.py  -  the "G" of RAG: an LLM (Gemini / Groq) writes the answer from the retrieved chunks, with citations.

Interactive:                 python STAGE_1/answer.py
    The model loads once; then type questions at the "Sawal>" prompt.
    #2   -> show the full source [S2] of the last answer
    exit -> quit

One question:                python STAGE_1/answer.py "What was Nike's net income in fiscal 2021?"

Every answer is saved with the chunks the model was given (answers_<date>_<time>.json), so a wrong answer can be
diagnosed: the fact was not in the chunks -> a retrieval error; it was there but the answer is wrong -> a model
error.

API keys: a .env file in the repo root ->  GEMINI_API_KEY=...   and/or  GROQ_API_KEY=...
Models: Gemini first (GEMINI_MODEL, GEMINI_FALLBACK_MODELS), then Groq (GROQ_MODELS). Or set the whole order:
LLM_MODELS=groq:openai/gpt-oss-120b,gemini-2.5-flash,...    First model:  --model ...   List:  --list-models

Cache: same question + same chunks + same model -> not sent to the model again (answer_cache.json).
When the retriever finds nothing (a company not in the index, such as Tesla) nothing is sent to the model.

Number questions (revenue, net income, EPS ... + a company): SEC-verified numbers from the SQL serving layer
(facts.db -> financials, built by financials_db.py build) go to the model as an extra source [D1], with changes
computed in Python. Without facts.db, or with STRUCTURED_DATA=0 -> PDF chunks only, as before.
"""
import argparse
import hashlib
import json
import os
import re
import ssl
import sqlite3
import sys
import threading
import time
from pathlib import Path

import answer_math
import company_names
import details
import printed_tables
import sec_facts
import table_repair

N_COMPANIES = 110        # companies covered (sectors.N_COMPANIES; kept here so answer.py stays light)

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
try:
    from financials_db import FinancialData, detect_metrics, question_years, METRIC_LABELS, fmt   # SQL serving layer
except Exception:                               # noqa: BLE001  -- without it RAG runs alone
    FinancialData = detect_metrics = question_years = fmt = None
    METRIC_LABELS = {}
sys.path.insert(0, str(HERE))

DEFAULT_MODEL = "gemini-2.5-flash"
# The free tier has a separate daily limit PER MODEL. One model's daily limit used up -> try the next model.
# change in .env:  GEMINI_FALLBACK_MODELS=gemini-2.5-flash-lite,gemini-2.0-flash
FALLBACK_MODELS = ["gemini-2.5-flash-lite", "gemini-2.0-flash", "gemini-2.0-flash-lite"]
# Groq (second provider: free, no card, very fast). Marked with "groq:" in the chain.
# .env:  GROQ_API_KEY=...   and optionally  GROQ_MODELS=openai/gpt-oss-120b,llama-3.3-70b-versatile
GROQ_URL = "https://api.groq.com/openai/v1"
GROQ_MODELS = ["openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"]
# OpenRouter (third provider: paid per token, same OpenAI-style API). Marked with "or:" in the chain; it is used
# only where a chain names it (LLM_MODELS / SUMMARY_MODELS / QUERY_MODELS), never added on its own.
# .env:  OPENROUTER_API_KEY=...
OPENROUTER_URL = "https://openrouter.ai/api/v1"
# Poori tarteeb khud tay karni ho:  LLM_MODELS=groq:openai/gpt-oss-120b,gemini-2.5-flash,...
NOT_STATED = "Not stated in the provided filings."
TRUNCATED = "[answer was too long and was cut here]"
STOP = {"exit", "quit", "q", "band", "bas"}
REQUEST_TIMEOUT_MS = 45_000   # at most 45 s per model, then the next
COMPARE_K = 8          # more chunks for comparisons (room for both sides)
COMPARE_WORDS = re.compile(
    r"\b(compare[sd]?|comparison|comparing|vs\.?|versus|difference|differ(?:ent|s)?|"
    r"change[sd]? (?:from|between)|grew|growth (?:from|between)|increase[sd]? from|decrease[sd]? from|"
    r"higher|lower|more than|less than|muqabla|farq)\b", re.I)

COMPARE_PROMPT = """This is a COMPARISON question. In addition to the rules:
- State each side separately: company, fiscal year, value or point, with its citation.
- If numbers are compared, add a small markdown table (rows = items, columns = companies or years), then the
  difference: absolute and percent, computed only from the cited numbers. Show the arithmetic in one line,
  e.g. (46,710 - 44,538) / 44,538 = 4.9%. Both numbers must be in the same unit before you subtract.
- If one side is missing from the sources, say exactly which one and do not guess it.
"""
# With a [D#] database source, differences and changes are already computed in Python; the model must not compute.
COMPARE_PROMPT_DATA = """This is a COMPARISON question. In addition to the rules:
- State each side separately: company, fiscal year, value or point, with its citation.
- If numbers are compared, add a small markdown table (rows = items, columns = companies or years).
- For differences and changes, use the values already computed in the [D#] source and cite it. Do not do your
  own arithmetic and do not write formulas.
- If one side is missing from the sources, say exactly which one and do not guess it.
"""

SYSTEM_PROMPT = f"""You are a financial analyst assistant answering questions about SEC 10-K annual reports.

Rules:
1. Answer ONLY from the numbered sources provided. Never use outside knowledge, even if you know the answer.
2. Cite every factual sentence with its source tag, e.g. [S1] or [S2][S4].
3. Copy numbers exactly as they appear in the source, with their units (millions, thousands, %, $).
   If a table says "(in millions)" or the figure is clearly in millions, say so.
4. Year labels are FISCAL years as used in the filing. Do not convert them to calendar years.
5. If the sources do not contain the answer, reply exactly: "{NOT_STATED}"
   If they contain only part of it, answer that part and say what is missing.
6. If sources disagree (for example, different fiscal years), say so and cite both.
7. Be concise: 1-4 sentences for a factual question, a short paragraph or bullet list for a "tell me about" question.
8. Use only names, definitions and expansions that appear in the sources. If a source uses an abbreviation
   (for example "CWT") without spelling it out, keep the abbreviation; never guess what it stands for.
9. Keep each number's exact meaning from its source. A total is not a change and a change is not a total:
   "profit was $8,884 million" must never become "profit decreased by $8,884 million".
10. Write in the Latin alphabet only. Answer in English; if the question is in Roman Urdu, you may answer in
    Roman Urdu (Urdu written with English letters). Never use Devanagari, Arabic or any other script.
"""
# v4 (after the judge calibration): the human review found small invented additions in 8/95 answers ("reputation",
# "supply chain", "partners could become competitors") and a segment presented as the whole company (Walmart
# International). PROMPT_VERSION=4 selects it; it was rejected on the dev set (see known_limitations.md).
RULES_V4 = """11. Add nothing the cited source does not say: no extra effects, reasons, examples or conclusions, even
    obvious ones (for example "this could hurt its reputation"). Each tag goes on the source that actually
    contains that sentence. Use quotation marks only for wording copied exactly from a source.
12. Keep each fact's scope as the source states it. If a source describes one segment, region, program or
    year (for example "Walmart International"), say so; do not present it as the whole company. A risk
    factor's "may" or "could" describes a risk, not the company's plan or strategy.
"""
# v5 (real-user tests, docs/ISSUES.md I1-I3, I8): wrong premises, unstated causes, ratios and table units.
# Default since the dev run (90 vs 88 of 100 correct) and the held-out run (55/60 for both v3 and v5) showed it
# keeps accuracy while answering wrong-premise questions with the actual figure. PROMPT_VERSION=3 for the old prompt.
RULES_V5 = """11. If the question assumes something the sources contradict (for example a "net loss" when a source shows
    positive net income, or an event no source mentions), do not reply only "Not stated". Say plainly what the
    sources show instead and give that figure with its citation, e.g. "The company did not report a net loss
    in that fiscal year; net income was <figure> [D1]."
12. For "why" or "what drove" questions, name a cause only if a source states it as one (for example "due to",
    "driven by", "primarily as a result of"). Never call a factor the main cause unless a source says so. If no
    source gives the reason, say that the provided sources do not state it, then give what they do show.
13. If the question asks for a simple ratio (margin, growth rate, debt to equity) and both inputs are in the
    sources, compute it, cite both inputs and show the formula in one line, e.g. 120 / 480 = 25.0%.
14. A table's figures are in the unit its heading gives. If a source is marked "figures in thousands" or
    "figures in millions", write the unit with every number from it, e.g. "$12,345 thousand ($12.3 million)".
    If a source line says "this filing reports amounts in thousands", a bare amount in it ($6,355) is
    $6,355 thousand: write "$6,355 thousand ($6.4 million)", never "$6,355" or "$6,355 million".
15. A per-share amount for a fiscal year (dividends per share, earnings per share) is for the whole year. If a
    source gives it by quarter, add the quarters and give the annual total first, then the quarterly amounts.
16. A fiscal year in the question and in your answer is this system's year: the calendar year in which that
    fiscal year ends. Some companies name a fiscal year by the year it starts; their source lines say so and
    give the mapping (for example "Target's fiscal 2019 = this system's fiscal year 2020"). Use that line to
    pick the right column or sentence, and name both years in the answer, e.g. "In fiscal 2020 (the year ended
    February 1, 2020, which Target calls fiscal 2019), SG&A was $16,233 million [S1]."
    A source line also gives the date its fiscal year ended. An event after that date (a dividend declared, shares
    bought, a company acquired) belongs to the NEXT fiscal year, even though this filing mentions it.
17. In a table, a line such as "=== YEAR ENDED December 31, 2022 (fiscal year 2022) ===" gives the year of the
    rows below it, until the next === line. A statement of equity repeats the same rows for every year: use only
    the rows under the year the question asks about, never the first ones you see.
18. Read every source before you answer. A sentence that answers the question directly is better evidence than a
    table row that only shares some of its words; say "Not stated" only after checking all of them.
    Do not fill in the details of an event from a table that does not mention it: a list of all outstanding notes
    does not say which of them were issued this year.
"""
PROMPT_VERSION = os.environ.get("PROMPT_VERSION", "5")   # v4 tested and rejected; v3 kept for comparison
if PROMPT_VERSION == "4":
    SYSTEM_PROMPT = SYSTEM_PROMPT + RULES_V4
elif PROMPT_VERSION == "5":
    SYSTEM_PROMPT = SYSTEM_PROMPT.replace(
        '5. If the sources do not contain the answer, reply exactly:',
        '5. If the sources do not contain the answer (and rule 11 does not apply), reply exactly:').replace(
        'Do not convert them to calendar years.',
        'Do not convert them to calendar years. If a source line says how a company names its years, see rule 16.'
    ) + RULES_V5


# ----------------------------------------------------------------------
# setup
# ----------------------------------------------------------------------
def load_env():
    """KEY=VALUE lines from the .env file in the repo root (or STAGE_1) -> os.environ (variables already set are kept)."""
    for p in (HERE.parent / ".env", HERE / ".env"):
        if p.exists():
            for line in p.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


class Clients:
    """Each provider's client / key. A provider without a key is None (its models are left out of the chain)."""

    def __init__(self, gemini=None, groq_key=None, openrouter_key=None):
        self.gemini, self.groq_key, self.openrouter_key = gemini, groq_key, openrouter_key


def _gemini_client(key):
    try:
        from google import genai
    except ImportError:
        print("    (google-genai not installed: python -m pip install google-genai -- Gemini models skipped)")
        return None
    # A time limit per request, and the library's own retries off: we try the next model ourselves.
    # (Without this, one stuck request blocked the program for good.)
    try:
        from google.genai import types
        opts = types.HttpOptions(timeout=REQUEST_TIMEOUT_MS, retry_options=types.HttpRetryOptions(attempts=1))
        return genai.Client(api_key=key, http_options=opts)
    except (AttributeError, TypeError):
        try:
            return genai.Client(api_key=key, http_options=types.HttpOptions(timeout=REQUEST_TIMEOUT_MS))
        except (AttributeError, TypeError):
            return genai.Client(api_key=key)


def make_client():
    gkey = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    qkey = os.environ.get("GROQ_API_KEY")
    okey = os.environ.get("OPENROUTER_API_KEY")
    if not gkey and not qkey and not okey:
        raise SystemExit("No API key found. Add  GEMINI_API_KEY=...,  GROQ_API_KEY=...  and/or  OPENROUTER_API_KEY=...  "
                         "to the .env file in the repo root (and keep .env in .gitignore).")
    return Clients(gemini=_gemini_client(gkey) if gkey else None, groq_key=qkey or None, openrouter_key=okey or None)


def _env_list(name):
    v = os.environ.get(name)
    return [x.strip() for x in v.split(",") if x.strip()] if v else None


def build_chain(clients, first=None, env_name="LLM_MODELS"):
    """Model order: LLM_MODELS (the full list), or Gemini (GEMINI_MODEL + GEMINI_FALLBACK_MODELS) then Groq."""
    models = _env_list(env_name)
    if models is None:
        models = []
        if clients.gemini is not None:
            models += [first or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL]
            models += _env_list("GEMINI_FALLBACK_MODELS") or FALLBACK_MODELS
        if clients.groq_key:
            models += ["groq:" + m for m in (_env_list("GROQ_MODELS") or GROQ_MODELS)]
    elif first:
        models = [first] + models
    models = [m for m in models if (m.startswith("groq:") and clients.groq_key)
              or (m.startswith("or:") and getattr(clients, "openrouter_key", None))
              or (not m.startswith(("groq:", "or:")) and clients.gemini is not None)]
    if not models:
        raise SystemExit("No model in the chain (check the keys).")
    return ModelChain(models)


# ----------------------------------------------------------------------
# prompt
# ----------------------------------------------------------------------
def page_str(pages):
    pages = pages or []
    if not pages:
        return "?"
    return f"{min(pages)}-{max(pages)}" if min(pages) != max(pages) else str(pages[0])


def build_sources(results):
    """Retriever results -> [{tag, company, year, section, pages, type, text}]"""
    out = []
    for i, r in enumerate(results, 1):
        out.append({
            "tag": f"S{i}",
            "company": r["company_display"],
            "company_key": r["company"],
            "year": r["year"],
            "section": r["section_path"],
            "pages": r.get("page_numbers") or [],
            "type": r["chunk_type"],
            "text": r["text"],
            # for the web viewer (not in the prompt): the PDF of chunk file "X_chunks.json" is "X.pdf"
            "file_name": (r.get("_m") or {}).get("file_name") or (r.get("_m") or {}).get("file"),
        })
    return out


UNIT_HEADING = re.compile(r"\b(?:dollars |amounts |\$ ?)?in (thousands|millions|billions)\b"
                          r"|\(\s*(?:\$\s*|dollars\s+|amounts\s+)?(thousands|millions|billions)\b(?!\s*(?:of\s+)?shares)",
                          re.I)                                     # "(millions, except per share data)", not shares


def table_unit(text):
    """'thousands' / 'millions' / 'billions' if the passage states its unit ("in thousands, except per share"),
    else None. Used to put the unit on the source line so the model does not drop it (docs/ISSUES.md I1)."""
    m = UNIT_HEADING.search(text or "")
    return (m.group(1) or m.group(2)).lower() if m else None


_FILING_UNITS = None


def filing_units():
    """{(company, year): 'thousands' / 'millions' / 'billions'}: the unit of each filing's financial statements.
    A chunk often lacks the "(in thousands)" heading, which stands above the table or once at the top of the notes,
    so the model read "$6,355" as dollars or as millions (number_cards.py, 28 Dec 2026: 22 of 214).
    1. The unit the SEC confirms (validate_xbrl.py: the scale at which a statement number equals the SEC's
       dollars), counted for the filing the number was taken from.
    2. Else a unit read in the table or the text just before it.
    Never facts.db's guess from the document's most common unit ("document ka aam unit"): Target writes "(millions,
    except per share data)", the guess said thousands, and "$16,233 million" became "$16,233 thousand"; check_units.py
    found such a guess in 605 of 1,091 filings (28 Dec 2026)."""
    global _FILING_UNITS
    if _FILING_UNITS is None:
        fin = financial_data()
        con = getattr(fin, "con", None) if fin else None
        _FILING_UNITS = units_from(con) if con is not None else {}
    return _FILING_UNITS


# A 10-K's statements are in thousands or millions. "billions" came only from a summary table: check_units.py,
# 28 Dec 2026, Duke Energy 2018 (tables millions, SEC match at billions) -- a note "a bare $6,355 means $6,355
# billion" would be wrong, so billions is never a filing's unit.
UNITS = ("thousands", "millions")


def _majority(rows):
    best = {}
    for comp, year, unit, n in rows:
        if unit in UNITS and n > best.get((comp, year), ("", 0))[1]:
            best[(comp, year)] = (unit, n)
    return {k: u for k, (u, _) in best.items()}


def units_from(con):
    """filing_units() from an open facts.db: SEC-confirmed first, then read from the tables."""
    def rows(sql):
        try:
            return con.execute(sql).fetchall()
        except sqlite3.Error:                       # validation / metrics not built
            return []
    sec = _majority(rows(
        "SELECT m.company, m.filing_year, v.scale_unit, COUNT(*) FROM validation v JOIN metrics m "
        "ON m.company = v.company AND m.fiscal_year = v.fiscal_year AND m.metric = v.metric "
        "WHERE v.result = 'match' AND v.metric != 'eps_diluted' AND m.filing_year IS NOT NULL "
        "GROUP BY m.company, m.filing_year, v.scale_unit"))
    read = _majority(rows(
        "SELECT company, year, unit, COUNT(*) FROM tables WHERE statement = 1 "
        "AND unit_src IN ('table', 'paas ka text') GROUP BY company, year, unit"))
    return {**read, **sec}


_ONE_DECIMAL = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+\.\d(?![\d%])")
_NO_DECIMAL = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d,]|\.\d)")


def in_millions_with_decimals(text):
    """Does the passage print amounts like 1,498.4? A filing in thousands never does that in its statements: such a table of
    its MD&A is in millions, and says so only above the first one (Domino's 2021, pages 36-37)."""
    return len(_ONE_DECIMAL.findall(text or "")) > len(_NO_DECIMAL.findall(text or ""))


def source_unit(s):
    """(unit, how): the passage's own heading first, else the filing's statement unit. "counts": the filing is in millions
    and the passage says "(in thousands)". That is the number of shares, never dollars (41 of 41 passages of 44 real 10-Ks,
    30 Dec 2026); Clorox' $15 of unrecognized cost was called $15 thousand because of it."""
    f = filing_units().get((s.get("company_key"), int(s["year"]) if str(s.get("year", "")).isdigit() else s.get("year")))
    u = table_unit(s.get("text")) or table_unit("\n".join(t for _, t in s.get("printed") or []))
    if u == "thousands" and f == "millions":
        return "millions", "counts"
    if u:
        return u, "heading"
    u = f
    if u == "thousands" and in_millions_with_decimals(all_text(s)):
        return "millions", "decimals"
    return (u, "filing") if u else (None, None)


_SHARE_COUNT = re.compile(r"\b(?:shares|options|units|awards|RSUs|PSUs)(?: outstanding)?: \(?(\d[\d,]*(?:\.\d+)?)", re.I)


def shares_in_thousands(s, unit):
    """Does a passage of a filing in thousands count its shares in thousands too? Yes when a table's share column has three or
    more numbers and all are below 1,000: no company of this size has 12 options (Jack Henry 2022, 30 Dec 2026)."""
    n = [float(x.replace(",", "")) for x in _SHARE_COUNT.findall(s.get("text") or "")]
    return unit == "thousands" and len(n) >= 3 and 0 < max(n) < 1000


_NAMING = None
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December"]


def fiscal_naming_info():
    """(companies that name a fiscal year by the year it starts, {(company, year): 'YYYY-MM-DD' year end}), read
    from facts.db (fiscal_naming.py build). Not built -> (set(), {}), and no source gets a note."""
    global _NAMING
    if _NAMING is None:
        _NAMING = (set(), {})
        fin = financial_data()
        con = getattr(fin, "con", None) if fin else None
        try:
            if con is not None and con.execute("SELECT name FROM sqlite_master WHERE name='fiscal_naming'").fetchone():
                names = {c for (c,) in con.execute("SELECT company FROM fiscal_naming WHERE start_named = 1")}
                ends = {(c, y): d for c, y, d in con.execute("SELECT company, year, end_date FROM fiscal_year_end")}
                _NAMING = (names, ends)
        except sqlite3.Error:
            pass
    return _NAMING


def long_date(iso):
    """'2020-02-01' -> 'February 1, 2020'"""
    y, m, d = (int(x) for x in iso.split("-"))
    return f"{MONTH_NAMES[m - 1]} {d}, {y}"


def table_years(text):
    """The plain years a table passage uses as column labels ("Columns: 2019, 2018, 2017" or "-- 2019: 16,233")."""
    m = re.search(r"Columns:\s*((?:(?:19|20)\d\d\b[\s,]*)+)", text or "")
    if m:
        return [int(y) for y in re.findall(r"(?:19|20)\d\d", m.group(1))]
    return sorted({int(y) for y in re.findall(r"(?:--|,)\s*((?:19|20)\d\d):", text or "")}, reverse=True)


def year_note(s):
    """For a company that names its fiscal years by the year they start (Target calls the year ended February 1,
    2020 "fiscal 2019", the one year rule labels it 2020): how this passage's years map to this system's years.
    number_cards.py, 28 Dec 2026: four "Not stated" answers for Target, Home Depot and Dollar General came from
    passages that say "2019" in a filing labelled 2020. Tables whose years come from dates need no change."""
    names, ends = fiscal_naming_info()
    comp, year = s.get("company_key"), s.get("year")
    if comp not in names or not str(year).isdigit():
        return ""
    y, who = int(year), s.get("company") or comp
    end = ends.get((comp, y))
    ended = f" (the year ended {long_date(end)})" if end else ""
    note = f" | {who} names its fiscal years by the year they start: {who}'s fiscal {y - 1}{ended} = this system's " \
           f"fiscal year {y}"
    cols = table_years(s.get("text")) if s.get("type") == "table" else []
    if cols and max(cols) == y - 1:
        return note + (f"; this table's years are {who}'s names: column {y - 1} = this system's {y}, column {y - 2} "
                       f"= this system's {y - 1}")
    if cols and max(cols) == y:
        return note + f"; this table's years come from dates and already are this system's years (column {y}{ended})"
    return note + (f"; in this passage a plain year such as {y - 1} or fiscal {y - 1} is {who}'s name (= this "
                   f"system's {y}); dates are as written")


_NET_INCOME = {}


def net_income_by_year(company):
    """{fiscal year: SEC-checked net income} of a company, to date the blocks of a table that lost its years."""
    if company not in _NET_INCOME:
        fin, rows = financial_data(), []
        con = getattr(fin, "con", None) if fin else None
        try:
            if con is not None:
                rows = con.execute("SELECT fiscal_year, value FROM financials WHERE company = ? AND metric = "
                                   "'net_income' AND value IS NOT NULL AND status IN ('sec_verified', 'sec_only', "
                                   "'pdf_verified')", (company,)).fetchall()
        except sqlite3.Error:
            pass
        _NET_INCOME[company] = {int(y): v for y, v in rows}
    return _NET_INCOME[company]


def write_thousand(text):
    """"Number of Shares: 12" and "10 options exercised" of a passage that counts shares in thousands, with the word thousand."""
    text = re.sub(r"(\b(?:shares|options|units|awards|RSUs|PSUs)(?: outstanding)?: )(\(?\d+(?:,\d{3})*\)?)(?![\d.]|,\d)", r"\1\2 thousand", text, flags=re.I)
    return re.sub(r"(?<![\d.,$])(\d{1,3}(?:,\d{3})*) ((?:stock |common )?(?:shares|options|units|RSUs|PSUs)\b)", r"\1 thousand \2", text, flags=re.I)


def name_cells(text):
    """A small table that the parser left as "+1% | (1)%" over "Discount rate | 0.1 | $ | -": every value gets the name of its
    column, and a dash says what it means. The model read that dash as another 0.1 (Donaldson 2026, 30 Dec 2026). Only when
    every row has exactly one value for each column."""
    def cells(line):
        return [c.strip() for c in line.split("|") if c.strip() not in ("", "$", "%", ")", ")%")]

    def one(m):
        head, *rows = m[2].strip("\n").split("\n")
        head, rows = [re.sub(r"^\((\d[\d.]*)\)\s*%$", r"-\1%", c) for c in cells(head)], [cells(r) for r in rows]
        if len(head) < 2 or max(map(len, head)) > 40 or any(len(r) != len(head) + 1 or not re.search("[A-Za-z]", r[0]) for r in rows):
            return m[0]
        value = lambda v: "none (a dash in the table)" if re.fullmatch(r"[-\u2013\u2014]+", v) else v
        return m[1] + "\n".join(r[0] + " -- " + ", ".join(f"{h}: {value(v)}" for h, v in zip(head, r[1:])) for r in rows) + "\n"
    return re.sub(r"(The following table shows [^\n]* data for [^\n]*:\n)((?:[^\n|]*\|[^\n]*(?:\n|$)){2,})", one, text).rstrip("\n")


def passage_text(s):
    """A passage as the model reads it: tables with the year of every row and repaired column names."""
    text = s.get("text") or ""
    if PROMPT_VERSION == "5" and " | " in text:
        text = name_cells(text)
    if PROMPT_VERSION == "5" and shares_in_thousands(s, source_unit(s)[0]):
        text = write_thousand(text)
    if PROMPT_VERSION != "5" or "Columns:" not in text:
        return text
    y = int(s["year"]) if str(s.get("year", "")).isdigit() else None
    return table_repair.readable(text, y, net_income_by_year(s.get("company_key") or s.get("company")))


def year_text(s):
    """"fiscal year 2020 (year ended January 1, 2021)": without the date the model took L3Harris' January 3, 2020
    column for the end of fiscal 2020 (M024, 29 Dec 2026)."""
    end = None
    if PROMPT_VERSION == "5" and str(s.get("year", "")).isdigit():
        end = fiscal_naming_info()[1].get((s.get("company_key"), int(s["year"])))
    return f"fiscal year {s['year']}" + (f" (year ended {long_date(end)})" if end else "")


def add_printed(sources):
    """s["printed"]: the tables of a passage as the PDF prints them, when the parser lost numbers of them (printed_tables.py)."""
    for s in sources:
        if s.get("type") != "structured" and "printed" not in s:
            s["printed"] = printed_tables.for_passage(s.get("company_key"), s.get("year"), s.get("pages"), s.get("text") or "")
    return sources


def printed_text(s):
    return "".join(f"\n\nTHE SAME TABLE AS PRINTED ON PDF PAGE {p} (complete; read each column under its heading; use it where a "
                   f"number above is missing or differs):\n{t}" for p, t in s.get("printed") or [])


def all_text(s):
    """Everything a passage says to the model: its text and its printed tables."""
    return (s.get("text") or "") + "".join("\n" + t for _, t in s.get("printed") or [])


def source_head(s):
    """The line above a passage: company, year, page, section and how its amounts are to be read."""
    unit, how = source_unit(s) if PROMPT_VERSION == "5" else (None, None)
    note = ""
    if how == "heading":
        note = f" | figures in {unit} of USD unless marked otherwise"
    elif how == "decimals":
        note = " | amounts with one decimal in this passage are in millions of USD: 1,498.4 means $1,498.4 million"
    elif how == "counts":
        note = (" | dollar amounts in this passage are in millions of USD: $15 means $15 million; \"in thousands\" stands only "
                "for the number of shares or another count")
    elif how == "filing":
        note = (f" | this filing reports amounts in {unit} of USD: a bare amount such as $6,355 means "
                f"$6,355 {unit[:-1]}, unless the passage says otherwise")
    if PROMPT_VERSION == "5":
        note += year_note(s)
    return (f"[{s['tag']}] {s['company']} | {year_text(s)} | {s['type']} | PDF page {page_str(s['pages'])} | "
            f"section: {s['section']}" + note)


def build_prompt(question, sources, compare=False):
    blocks = []
    if PROMPT_VERSION == "5":
        add_printed(sources)
    for s in sources:
        if s["type"] == "structured":
            blocks.append(f"[{s['tag']}] {s['company']} | {s['section']}\n{s['text']}")
            continue
        blocks.append(f"{source_head(s)}\n{passage_text(s)}{printed_text(s)}")
    has_data = any(s["type"] == "structured" for s in sources)
    head = (COMPARE_PROMPT_DATA if has_data else COMPARE_PROMPT) + "\n" if compare else ""
    task = f"\n\nTASK: {ANNUAL_PER_SHARE_TASK}" if PROMPT_VERSION == "5" and annual_per_share(question) else ""
    if PROMPT_VERSION == "5" and BOTH_WAYS.match(question or ""):
        task += f"\n\nTASK: {BOTH_WAYS_TASK}"
    return head + "SOURCES:\n\n" + "\n\n---\n\n".join(blocks) + task + f"\n\nQUESTION: {question}\n\nANSWER:"


# number_cards.py, 28 Dec 2026: dividends per share was the weakest concept (14 of 23). Nine answers gave one
# quarter's dividend (Dell $0.445 for $1.78) or said "not stated" when the sources listed the four quarters. Rule 15
# says to add them; a task line next to the question is followed far more often than a rule among sixteen.
PER_SHARE_DIVIDEND = re.compile(r"\bdividends?\b[^?]*\bper (?:common )?share\b|\bper[- ]share dividends?\b", re.I)
ANNUAL_PER_SHARE_TASK = (
    "The question asks for the dividend per share of the WHOLE fiscal year. First look for a full-year amount: a "
    "sentence that gives it, or a row such as 'Dividends declared ($5.66 per share)' under that year's === line in "
    "the statement of equity. Only if there is none, add the quarterly dividends declared in that fiscal year; if "
    "dividends were declared in only one or two of its quarters, their total is the year's amount. An annualised "
    "rate ('equates to $6.08 a year') is not the year's amount. Answer 'Not stated' only if no source gives any "
    "dividend per share for that year.")
# Lesson of 29 Dec 2026: the first wording only said "for the whole year, add the quarters". TJX declared a dividend
# in one quarter of fiscal 2021 ($0.26, stated in two sources) and the model answered "Not stated" (M004).


# Donaldson 2026 (30 Dec 2026): the table has a column for +1% and one for (1)%, and the answer said "± 1 point: $4.0 million
# change", without saying that the cost falls in the first case and rises in the second.
BOTH_WAYS = re.compile(r"(?=.*\b(?:if|were|would|assum\w+|hypothetical\w*|sensitiv\w+)\b)(?=.*(?:\b(?:higher or (?:a )?lower|lower or (?:a )?higher"
                       r"|increase[sd]? or (?:a )?decrease|decrease[sd]? or (?:an )?increase|sensitiv\w+)\b|\b(?:one|1|10|ten|100|50)[- ]?"
                       r"(?:percentage[- ]point|basis[- ]points?|percent|%)\s*(?:change|increase|decrease|rise|fall|move)))", re.I | re.S)
BOTH_WAYS_TASK = (
    "The question asks what happens when something changes. Give each direction on its own line and say in words whether the "
    "result increases or decreases, with its amount: a number in brackets such as (4.0) is a decrease of 4.0, a number without "
    "brackets is an increase, and a dash means no effect. Never merge two directions into '±'.")


def annual_per_share(question):
    """A question for a year's dividend per share, not for one quarter's."""
    return bool(PER_SHARE_DIVIDEND.search(question or "")) and not re.search(r"\bquarter", question or "", re.I)


def is_comparison(retriever, question):
    """Two companies, two years, or words such as 'compare / vs / difference' -> a comparison."""
    try:
        comps = retriever._detect_companies(question)
    except Exception:
        comps = set()
    years = {int(y) for y in retriever.YEAR_PATTERN.findall(company_names.no_standard_numbers(question))}
    return len(comps) >= 2 or len(years) >= 2 or bool(COMPARE_WORDS.search(question))


# ----------------------------------------------------------------------
# cache
# ----------------------------------------------------------------------
class Cache:
    def __init__(self, path):
        self.path = Path(path)
        self.data = {}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                self.data = {}

    @staticmethod
    def key(model, prompt):
        return hashlib.sha256(f"{model}\x00{SYSTEM_PROMPT}\x00{prompt}".encode("utf-8")).hexdigest()

    def get(self, k):
        return self.data.get(k)

    def put(self, k, v):
        self.data[k] = v
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")


# ----------------------------------------------------------------------
# Gemini call (retry on rate limit)
# ----------------------------------------------------------------------
class DailyQuota(Exception):
    """This model's free daily limit is used up (retrying does not help; it resets tomorrow)."""


class NetworkDown(Exception):
    """No internet / DNS: every model would fail the same way, so trying the next model does not help."""


class TooLarge(DailyQuota):
    """The prompt exceeds every model's per-minute limit: waiting never helps (for this prompt only)."""


class Busy(Exception):
    """This model's per-MINUTE limit / server busy. args[1] = seconds until a retry (estimate)."""


_NO_THINKING = {"ok": True}     # remember once if thinking_budget cannot be turned off (older API version)


def _config():
    from google.genai import types
    # 2.5+ models "think" before answering and the thinking counts towards max_output_tokens, so long
    # answers were cut off. Answering from sources needs no thinking: off (faster too).
    kw = dict(temperature=0.1, max_output_tokens=2048 if _NO_THINKING["ok"] else 8192)
    if _NO_THINKING["ok"]:
        kw["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
    return types.GenerateContentConfig(**kw)


def _classify(e, model):
    """Gemini error -> our error type. 'retry' = try again without thinking_config; otherwise raise."""
    msg = str(e)
    if any(x in msg for x in ("getaddrinfo", "ConnectError", "Name or service not known", "nodename nor servname",
                              "Network is unreachable", "No route to host")) or type(e).__name__ == "ConnectError":
        raise NetworkDown(msg[:120])
    if _NO_THINKING["ok"] and "thinking" in msg.lower() and ("400" in msg or "INVALID" in msg):
        _NO_THINKING["ok"] = False
        return "retry"
    is_429 = "429" in msg or "RESOURCE_EXHAUSTED" in msg
    if is_429 and ("PerDay" in msg or "per day" in msg or re.search(r"limit:\s*0\b", msg)):
        raise DailyQuota(model)                 # today's limit used up, or this model has no free quota
    busy = any(x in msg for x in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE", "overloaded",
                                  "timed out", "Timeout", "timeout", "504", "DEADLINE"))
    if busy:                                     # minute limit / server busy -> no wait, next model
        m = re.search(r"retry in (\d+(?:\.\d+)?)s", msg) or re.search(r"retryDelay['\"]?:\s*['\"]?(\d+)", msg)
        raise Busy(model, int(float(m.group(1))) + 1 if m else 20)
    if "404" in msg or "NOT_FOUND" in msg:
        raise LookupError(model)
    raise e


def _finish_reason(resp):
    try:
        return str(resp.candidates[0].finish_reason or "")
    except (AttributeError, IndexError, TypeError):
        return ""


def call_gemini(client, model, prompt, system=SYSTEM_PROMPT):
    """The whole answer at once (terminal / evaluation)."""
    # The instructions (system) are sent with the question, not as a separate "system_instruction":
    # some API versions (v1) reject system_instruction -> 400 INVALID_ARGUMENT.
    full = (system + "\n\n" + prompt) if system else prompt
    while True:
        try:
            resp = client.models.generate_content(model=model, contents=full, config=_config())
        except Exception as e:
            if _classify(e, model) == "retry":
                continue
        text = (resp.text or "").strip()
        if "MAX_TOKENS" in _finish_reason(resp):
            text += "\n" + TRUNCATED
        return text


def stream_gemini(client, model, prompt, system=SYSTEM_PROMPT):
    """The answer in pieces (for the app: word by word on screen). Errors before the first piece are caught here,
    so ModelChain can try the next model; after that the generator yields the remaining pieces."""
    full = (system + "\n\n" + prompt) if system else prompt
    while True:
        try:
            it = iter(client.models.generate_content_stream(model=model, contents=full, config=_config()))
            first = next(it)
            break
        except StopIteration:
            return iter(())
        except Exception as e:
            if _classify(e, model) == "retry":
                continue

    def gen():
        last = first
        yield first.text or ""
        for part in it:
            last = part
            yield part.text or ""
        if "MAX_TOKENS" in _finish_reason(last):
            yield "\n" + TRUNCATED
    return gen()


# ---------------------------- Groq (OpenAI-style API; Python's own urllib only, no extra package) ----------
# The Groq free tier counts the prompt plus max_completion_tokens against the per-minute limit (TPM). A long
# prompt (20 chunks) plus 2048 exceeds it ("Request too large") and never runs, however long one waits.
# For such a prompt the answer budget is lowered only as far as needed, remembered per (model, prompt).
_GROQ_MAX = {}
_GROQ_MIN_ANSWER = 500       # with less room the answer would be cut off: no point lowering further


def _shrink_on_too_large(model, prompt, msg):
    """'Limit 8000, Requested 8958' -> lower max_completion_tokens for this prompt. True if it was lowered."""
    m = re.search(r"Limit\s+(\d+),\s*Requested\s+(\d+)", msg)
    if not m:
        return False
    limit, req = int(m.group(1)), int(m.group(2))
    cur = _GROQ_MAX.get((model, hash(prompt)), 2048)
    new = cur - (req - limit) - 150          # a small margin: the token count is an estimate
    if "output tokens per minute" in msg.lower() or "(otpm)" in msg.lower():
        new = min(new, limit - 100)          # OTPM: the limit is on the answer only; keep the budget under it
    if new < _GROQ_MIN_ANSWER:
        return False
    _GROQ_MAX[(model, hash(prompt))] = new
    return True


EFFORT = None         # set for a moment by analyst.py; otherwise ANSWER_EFFORT from the environment
LAST_CALL = {}        # who served the last OpenRouter request, and its token counts (saved with eval answers)


def effort(base=None):
    """How long gpt-oss thinks before it answers: low / medium / high. Medium is the default since 29 Dec 2026: on the
    30 hand-written questions, with the same sources, 23 were right against 20 with low, for half a second and a
    fraction of a cent more each. Groq's free tier counts the longer thinking against its limit per minute, so the
    fallback there stays on low. The old prompt versions keep the setting they were tested with."""
    default = "low" if base == GROQ_URL or PROMPT_VERSION != "5" else "medium"
    return EFFORT or os.environ.get("ANSWER_EFFORT") or default


SPENT = {"dollars": 0.0, "calls": 0}                       # what OpenRouter says that the calls of this process cost
LIGHT = threading.local()                                  # LIGHT.on: this thread asks for little thinking (translating, mending)


def _groq_request(key, model, prompt, system, stream, base=GROQ_URL, max_tokens=None, extra=None):
    """One chat request to an OpenAI-style API: Groq (default) or OpenRouter (base=OPENROUTER_URL). `extra`: fields that replace those of the request (the messages and tools of an agent)."""
    import urllib.request
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    # the thinking counts towards the budget, so more thinking needs more room or the answer is cut off
    budget = max_tokens or _GROQ_MAX.get((model, hash(prompt)), 2048 if effort(base) == "low" else 6000)
    body = {"model": model, "messages": msgs, "temperature": 0.1, "stream": stream}
    if base == OPENROUTER_URL:
        body["max_tokens"] = budget
        if model.startswith("openai/gpt-oss"):
            body["reasoning"] = {"effort": effort(base), "exclude": True}
        elif getattr(LIGHT, "on", False) == "none" and "deepseek" in model:
            body["reasoning"] = {"effort": "none"}   # with "low" it still thought until 12,000 tokens were gone, and no answer came (2 Jan 2027)
        elif getattr(LIGHT, "on", False) and "deepseek" in model:
            body["reasoning"] = {"effort": "low", "exclude": True}
        body["usage"] = {"include": True}
        order = [x.strip() for x in os.environ.get("OPENROUTER_PROVIDER", "").split(",") if x.strip()]
        if order:                                # the same model answers differently from host to host
            body["provider"] = {"order": order, "allow_fallbacks": True}
    else:
        body["max_completion_tokens"] = budget
        if model.startswith("openai/gpt-oss"):
            body["reasoning_effort"] = effort(base)
        elif "qwen" in model:
            body["reasoning_format"] = "hidden"  # keep <think> reasoning out of the answer
    body.update(extra or {})
    return urllib.request.Request(
        base + "/chat/completions", data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "User-Agent": "techcorp-rag/1.0"})


def _groq_msg(body):
    """The useful sentence of a Groq error (for the log): which limit and how long to wait."""
    try:
        msg = json.loads(body)["error"]["message"]
    except Exception:                               # noqa: BLE001
        msg = body
    return " ".join(str(msg).split())[:220]


def _groq_open(key, model, prompt, system, stream, base=GROQ_URL, max_tokens=None, timeout=None, extra=None):
    """Send the request; on an error raise our type (DailyQuota / Busy / LookupError / NetworkDown)."""
    import http.client
    import socket
    import urllib.error
    import urllib.request
    tag = "or:" if base == OPENROUTER_URL else "groq:"
    try:
        return urllib.request.urlopen(_groq_request(key, model, prompt, system, stream, base, max_tokens, extra),
                                      timeout=timeout or REQUEST_TIMEOUT_MS / 1000)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        code, low = e.code, body.lower()
        if code == 402 or code == 403 and "limit" in low:      # OpenRouter: no credits left, or the limit of the key is reached -> next model
            raise DailyQuota(tag + model)
        if code == 429:
            if "per day" in low or "(tpd)" in low or "(rpd)" in low:
                raise DailyQuota(tag + model)
            ra = e.headers.get("retry-after")
            raise Busy(tag + model, int(float(ra)) + 1 if ra and ra.replace(".", "").isdigit() else 10,
                       _groq_msg(body))
        if code == 413 or "request too large" in low:        # prompt + answer budget exceed the minute limit
            if _shrink_on_too_large(model, prompt, _groq_msg(body)):
                return _groq_open(key, model, prompt, system, stream, base, max_tokens, timeout, extra)   # retry at once with a smaller budget
            raise Busy(tag + model, 60, _groq_msg(body))
        if code == 404 or "model_not_found" in low or "decommissioned" in low or "does not exist" in low:
            raise LookupError(tag + model)
        if code == 401:
            raise SystemExit(("OPENROUTER_API_KEY" if tag == "or:" else "GROQ_API_KEY") + " is wrong (401). Check .env.")
        if code >= 500:
            raise Busy(tag + model, 10)
        raise RuntimeError(f"{tag[:-1]} {code}: {body[:200]}")
    except (socket.timeout, TimeoutError):
        raise Busy(tag + model, 10)
    except urllib.error.URLError as e:
        reason = str(e.reason)
        if isinstance(e.reason, ssl.SSLError):               # a damaged packet, not a missing connection: ask again
            raise Busy(tag + model, 5)
        if "timed out" in reason:
            raise Busy(tag + model, 10)
        if isinstance(e.reason, ConnectionError):            # cut off by the other side, and the internet is there: Disney's four agents were lost to one of these (2 Jan 2027)
            raise Busy(tag + model, 5)
        raise NetworkDown(reason[:120])
    except (http.client.HTTPException, ConnectionError, ssl.SSLError):  # the server dropped the connection mid-way: a transient fault
        raise Busy(tag + model, 5)


def call_groq(key, model, prompt, system=SYSTEM_PROMPT, base=GROQ_URL, max_tokens=None, timeout=None):
    import http.client
    try:
        with _groq_open(key, model, prompt, system, False, base, max_tokens, timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except (http.client.HTTPException, ConnectionError, ssl.SSLError, json.JSONDecodeError, TimeoutError):  # SSL: 9 of 110 with 6 at a time
        # TimeoutError: the connection opened but the reply stopped mid-way (slow network); retry like a busy model
        raise Busy(("or:" if base == OPENROUTER_URL else "groq:") + model, 5)
    SPENT["dollars"] += float((data.get("usage") or {}).get("cost") or 0)
    SPENT["calls"] += 1
    LAST_CALL.clear()
    LAST_CALL.update(provider=data.get("provider") or ("Groq" if base == GROQ_URL else None),
                     tokens=(data.get("usage") or {}).get("completion_tokens"))
    ch = (data.get("choices") or [{}])[0]
    text = re.sub(r"<think>.*?</think>", "", (ch.get("message") or {}).get("content") or "", flags=re.S).strip()
    if ch.get("finish_reason") == "length":
        text += "\n" + TRUNCATED
    return text


def call_tools(key, model, messages, tools, base=GROQ_URL, max_tokens=6000, timeout=None, choice="auto"):
    """One turn of an agent: the message of the model, {"content": ..., "tool_calls": [...]}. call_groq() reads the text only, and a model that calls a tool sends no text."""
    import http.client
    extra = {"messages": messages, **({"tools": tools, "tool_choice": choice} if tools else {})}
    try:
        with _groq_open(key, model, str(len(messages)), None, False, base, max_tokens, timeout, extra) as r:
            data = json.loads(r.read().decode("utf-8"))
    except (http.client.HTTPException, ConnectionError, ssl.SSLError, json.JSONDecodeError, TimeoutError):
        raise Busy(("or:" if base == OPENROUTER_URL else "groq:") + model, 5)
    SPENT["dollars"] += float((data.get("usage") or {}).get("cost") or 0)
    SPENT["calls"] += 1
    ch = (data.get("choices") or [{}])[0]
    return {**(ch.get("message") or {}), "finish": ch.get("finish_reason")}            # "length": the reply was cut off


def stream_groq(key, model, prompt, system=SYSTEM_PROMPT):
    r = _groq_open(key, model, prompt, system, stream=True)

    def gen():
        reason, thinking = None, False
        try:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                ch = (json.loads(payload).get("choices") or [{}])[0]
                reason = ch.get("finish_reason") or reason
                piece = (ch.get("delta") or {}).get("content")
                if piece and "<think>" in piece:
                    thinking, piece = True, piece.split("<think>")[0]
                if thinking and piece and "</think>" in piece:
                    thinking, piece = False, piece.split("</think>", 1)[1]
                elif thinking:
                    piece = ""
                if piece:
                    yield piece
        finally:
            r.close()
        if reason == "length":
            yield "\n" + TRUNCATED
    return gen()


class ModelChain:
    """The first model; if its daily limit is used up or it does not exist -> the next. Remembers models used up."""

    def __init__(self, models):
        self.models = [m for i, m in enumerate(models) if m and m not in models[:i]]
        self.dead = set()
        self.max_tokens = None      # answer budget for Groq / OpenRouter (None = default); summaries need more
        self.patient = 0            # how often the first model is asked again when it is busy, before a dearer one steps in
        self.timeout = None         # seconds per request (None = REQUEST_TIMEOUT_MS); long summary prompts need more

    def current(self):
        for m in self.models:
            if m not in self.dead:
                return m
        return None

    def generate(self, client, prompt, stream=False, rounds=2, log=print, system=SYSTEM_PROMPT):
        """Models one by one. A model at its minute limit (Busy) is skipped for this question only; one at its daily
        limit for good. If all are busy, wait the shortest time and try the whole line once more.
        Returns (model, text), or with stream=True (model, generator)."""
        def fn(m):
            if m.startswith("or:"):                        # OpenRouter: no streaming here, the whole text at once
                text = call_groq(client.openrouter_key, m[3:], prompt, system, OPENROUTER_URL, self.max_tokens,
                                 self.timeout)
                return iter([text]) if stream else text
            if m.startswith("groq:"):
                if not stream and (self.max_tokens or self.timeout):
                    return call_groq(client.groq_key, m[5:], prompt, system, GROQ_URL, self.max_tokens, self.timeout)
                return (stream_groq if stream else call_groq)(client.groq_key, m[5:], prompt, system)
            return (stream_gemini if stream else call_gemini)(client.gemini, m, prompt, system)
        for rnd in range(rounds):
            waits, too_large = [], []
            for m in self.models:
                if m in self.dead:
                    continue
                try:
                    for again in range(self.patient if m == self.models[0] else 0):
                        try:
                            return m, fn(m)
                        except Busy as b:
                            log(f"{m}: busy -- asked again")
                            time.sleep(min(b.args[1], 20))
                    return m, fn(m)
                except DailyQuota:
                    log(f"{m}: free daily limit used up -- next model")
                    self.dead.add(m)
                except LookupError:
                    log(f"{m}: not available for this key -- next")
                    self.dead.add(m)
                except Busy as b:
                    why = f" [{b.args[2]}]" if len(b.args) > 2 and b.args[2] else ""
                    if "too large" in why.lower():       # waiting does not help
                        log(f"{m}: prompt exceeds this model's limit -- next model{why}")
                        too_large.append(m)
                        continue
                    log(f"{m}: busy / minute limit -- next model{why}")
                    waits.append(b.args[1])
            if not waits:
                if too_large:
                    raise TooLarge(", ".join(too_large))
                break
            if rnd + 1 < rounds:
                sec = min(min(waits), 60)
                log(f"all models busy -- retrying in {sec} s")
                time.sleep(sec)
        raise DailyQuota("sab")


# ----------------------------------------------------------------------
# one question:  prepare() -> (LLM) -> finish()      used by both the terminal and the app
# ----------------------------------------------------------------------
NO_MODEL = "[No model is available right now (rate limits) -- please ask again in a moment]"
NO_NET = "[No internet connection (could not reach the model) -- check the connection and ask again]"


_UNI = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-",
                      "\u00a0": " ", "\u202f": " ", "\u2009": " ", "\u2007": " ",
                      "\u200b": "", "\u200c": "", "\u200d": "", "\ufeff": ""})


def clean_answer(text, sources=None):
    """Different models' citation / unicode styles made uniform: 【S3】 / 【S1†L1-L9】 -> [S3], [S1, S2] -> [S1][S2], dashes/spaces.
    sources given: figures are also checked against the SEC values in D1 (fix_units)."""
    text = text.translate(_UNI)
    # "$2,215,543,000 thousand ($2,215.54 billion)": whole dollars of D1 with the unit of the table beside it (Jack Henry, Domino's, 1 Jan 2027)
    text = re.sub(r"(\$\d{1,3}(?:,\d{3}){3,}) \(?(?:in )?thousands?\)?(?: \(\$[\d,.]+ (?:billion|million)\))?", r"\1", text)
    text = re.sub(r"[【〔［]\s*([SD]\d+)(?:\s*†[^】〕］]*)?\s*[】〕］]", r"[\1]", text)   # 【S1†L1-L9】 too
    text = re.sub(r"\(\s*([SD]\d+)\s*\)", r"[\1]", text)                 # (S3) -> [S3]
    text = re.sub(r"\[\[\s*([SD]\d+)\s*\]\]", r"[\1]", text)             # [[S5]] -> [S5]
    text = re.sub(r"\[\s*\*\*\s*([SD]\d+)\s*\*\*\s*\]", r"[\1]", text)    # [**D1**] -> [D1]
    text = re.sub(r"\[\s+([SD]\d+)\s*\]|\[([SD]\d+)\s+\]", lambda m: f"[{m.group(1) or m.group(2)}]", text)  # [ D1 ]
    text = re.sub(r"[【〔［]\s*(Not stated[^】〕］]*?)\.?\s*[】〕］]", r"(\1)", text)   # 【Not stated ...】
    text = re.sub(r"\[([SD]\d+(?:\s*[,;]\s*[SD]\d+)+)\]",
                  lambda m: "".join(f"[{t}]" for t in re.findall(r"[SD]\d+", m.group(1))), text)
    text = re.sub(r" ?\[(?:\(?\d[\d.,]*\)?|[-\u2013\u2014])\]", "", text)            # "$4.0 million [(4.0)] [S1]": no citation
    text, _ = answer_math.check(text)                                       # sums and formulas the model wrote
    text = fix_doubled(text)
    return fix_d1_years(fix_filing_units(fix_decimal_units(fix_units(text, known_values(sources or [])), sources or []), sources or []),
                        sources or [])



# Unit slips (docs/ISSUES.md I1): a table in thousands read as millions, e.g. "$45,183,036 million" for Netflix's
# $45.18 billion revenue. The SEC values in D1 decide which figure is right; without them nothing is changed,
# because the code cannot tell which of two figures the model got wrong.
_SCALE = {"thousand": 1e3, "million": 1e6, "billion": 1e9, None: 1}
_FIG = r"\$\s?([\d,]+(?:\.\d+)?)\s*(thousand|million|billion)\b"
_RESTATED = re.compile(
    r"(" + _FIG + r")(\s*\(\s*(?:=|≈|~|i\.e\.,?|approximately|approx\.?|"
    r"about|reported as|shown as)?\s*(\$?\s?([\d,]+(?:\.\d+)?)\s*(thousand|million|billion)?(?:\s*USD)?)\s*\))", re.I)


def _filing_unit_of(sources):
    """The one statement unit of the PDF sources (None if they disagree or are unknown)."""
    found = [source_unit(s) for s in sources if s.get("type") != "structured"]
    units = {u for u, how in found if how != "decimals"} - {None}           # those figures are repaired by fix_decimal_units
    return units.pop() if len(units) == 1 else None


_BARE = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})+)(?:\s*\((?:in )?thousands?\))?(?!\d|,\d|\.\d|\s*(?:thousand|million|billion|per\b|a share|shares|[kmb]\b|%))", re.I)
_BIG_MILLION = re.compile(r"\$\s?(\d{1,3}(?:,\d{3}){1,})\s*million\b", re.I)
_SMALL_THOUSAND = re.compile(r"\$\s?(\d{1,3}(?:\.\d+)?)\s*thousand\b", re.I)


_AMOUNT = r"\$\s?(\d[\d,]*(?:\.\d+)?)\s*(thousand|million|billion)?"
_TIMES = {"doubled": 2, "tripled": 3, "quadrupled": 4}
_DOUBLED = re.compile(r"\b(?:(more than|over|nearly|almost|roughly|about|approximately)\s+)?(doubled|tripled|quadrupled)\b"
                      r"(?=([^.\n]|\.\d){0,120}?\bfrom\b([^$\n]{0,40})" + _AMOUNT + r"([^$\n]{0,60}?)\bto\b([^$\n]{0,40})" + _AMOUNT + ")", re.I)


def fix_doubled(text):
    """"more than doubled, rising from $580 million to $1.11 billion" is +91%, not double (Norfolk Southern, 30 Dec 2026).
    The two amounts of the sentence decide the word."""
    def one(m):
        a, b = (float(n.replace(",", "")) * _SCALE[u.lower() if u else None] for n, u in ((m[5], m[6]), (m[9], m[10])))
        if not a:
            return m[0]
        want, ratio, how = _TIMES[m[2].lower()], b / a, (m[1] or "").lower()
        above, near = how in ("more than", "over"), 0.93 * want <= ratio < want
        if ratio >= want and (above or not how) or (how and not above and 0.93 * want <= ratio <= 1.07 * want):
            return m[0]
        if near:
            return f"nearly {m[2].lower()}"
        return f"rose by {100 * (ratio - 1):.0f}%" if ratio > 1 else m[0]
    return _DOUBLED.sub(one, text)


_DECIMAL_THOUSAND = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})*\.\d)\s*thousand\b(?:\s*\([^()]*\$[^()]*\))?", re.I)


def fix_decimal_units(text, sources):
    """"$539.9 thousand" for a 539.9 in a table in millions (Domino's 2021, 29 Dec 2026). A filing prints dollars in thousands
    without decimals, so such a figure that stands in a passage is in millions, whatever unit the passage was given. It
    stays when a passage itself writes "539.9 thousand"."""
    passages = " ".join(all_text(s) for s in sources if s.get("type") != "structured")

    def one(m):
        figure = r"(?<![\d.,])" + re.escape(m.group(1)) + r"(?!\d)"
        if not re.search(figure, passages) or re.search(figure + r"\s*thousand", passages, re.I):
            return m.group(0)
        return f"${m.group(1)} million"
    return _DECIMAL_THOUSAND.sub(one, text)


def fix_filing_units(text, sources):
    """Amounts that lost the filing's unit (number_cards.py found 22 in 214 answers, 28 Dec 2026), when all PDF
    sources come from filings in one unit:
      thousands:  "$5,238,726" -> "$5,238,726 thousand ($5.24 billion)";  "$423,249 million" (an amount of at
                  least 100,000 million from a thousands filing) -> "$423,249 thousand ($423.25 million)"
      millions:   "$625.4 thousand" -> "$625.4 million"
    Nothing changes when the sources mix units, and a D1 value (SEC) is never touched (fix_units runs first)."""
    unit = _filing_unit_of(sources)
    if unit == "thousands":
        def bare(m):
            v = float(m.group(1).replace(",", "")) * 1e3
            if v >= 1e12:                                    # "$2,215,543,000" are whole dollars of D1, not two trillion (Jack Henry and Domino's, 1 Jan 2027)
                return m.group(0)
            return f"${m.group(1)} thousand ({_usd(v)})"
        text = _BARE.sub(bare, text)

        def big(m):
            n = float(m.group(1).replace(",", ""))
            return f"${m.group(1)} thousand ({_usd(n * 1e3)})" if n >= 100_000 else m.group(0)
        text = _BIG_MILLION.sub(big, text)
    elif unit == "millions":
        text = _SMALL_THOUSAND.sub(lambda m: f"${m.group(1)} million", text)
    return text


def _num(digits, unit):
    return float(digits.replace(",", "")) * _SCALE[unit.lower() if unit else None]


def known_values(sources):
    """SEC-checked values (USD) from the D1 source rows."""
    return [r["value"] for s in sources for r in (s.get("rows") or []) if r.get("value")
            and r.get("metric") != "eps_diluted"]


def _usd(v):
    sign, a = ("-" if v < 0 else ""), abs(v)
    for div, word in ((1e9, "billion"), (1e6, "million"), (1e3, "thousand")):
        if a >= div:
            return f"{sign}${a / div:,.2f} {word}"
    return f"{sign}${a:,.0f}"


def _near(x, known, tol=0.005):
    return any(abs(x - k) <= tol * abs(k) for k in known)


def fix_units(text, known):
    if not known:
        return text

    def restated(m):                     # "$A unit ($B unit)": keep the one that matches D1
        a, b = _num(m.group(2), m.group(3)), _num(m.group(6), m.group(7))
        if abs(a - b) <= 0.02 * abs(a):
            return m.group(0)
        ka, kb = _near(a, known), _near(b, known)
        if ka and not kb:
            return m.group(1)
        if kb and not ka:
            return _usd(b)
        return m.group(0)
    text = _RESTATED.sub(restated, text)

    def single(m):                       # "$45,183,036 million": 1000 times a D1 value -> the D1 value
        v = _num(m.group(1), m.group(2))
        if _near(v, known):
            return m.group(0)
        for k in known:
            if _near(v, [k * 1e3]) or _near(v, [k / 1e3]):
                return _usd(k)
        return m.group(0)
    return re.sub(_FIG, single, text, flags=re.I)


# Year slips (docs/ISSUES.md I12): a figure stated for one fiscal year that is D1's value for another year of the same
# company and metric. Held-out H59 gave Parker Hannifin's FY2017 capital expenditure ($203.75M) as FY2018 ($247.67M),
# which reversed a comparison. Only a line that names one D1 company and one year is checked, and a line that speaks
# of another period ("up from", "prior year", "compared with") is left alone, because there the older figure is right.
_YEAR = re.compile(r"\b(?:FY\s?|fiscal(?:\s+year)?\s+)?((?:19|20)\d\d)\b", re.I)
_OTHER_PERIOD = re.compile(r"\b(?:prior|previous|preceding|earlier|ago|last year|year before|compared|versus|vs\.?|"
                           r"from|since|change[sd]?|grew|growth|increase[sd]?|decrease[sd]?|rose|fell|declined?|up|down)\b",
                           re.I)
D1_FIXED = "_Checked against [{tag}]: a figure given for the wrong fiscal year was corrected._"


def _d1_rows(sources):
    return [(s["tag"], r) for s in sources for r in (s.get("rows") or [])
            if r.get("value") is not None and r.get("metric") != "eps_diluted" and r.get("company")
            and r.get("fiscal_year")]


def _named(company, low):
    name = company.lower()
    first = re.split(r"[\s\-]", name)[0]
    return any(re.search(r"\b" + re.escape(n) + r"\b", low) for n in {name} | ({first} if len(first) >= 4 else set()))


def year_slips(text, sources):
    """-> [(line, figure text, company, metric, stated year, right value)] for figures that belong to another year."""
    rows = [r for _, r in _d1_rows(sources)]
    comps = sorted({r["company"] for r in rows})
    out = []
    for line in text.split("\n"):
        low = line.lower()
        named = [c for c in comps if _named(c, low)]
        years = {int(y) for y in _YEAR.findall(line)}
        if len(named) != 1 or len(years) != 1 or _OTHER_PERIOD.search(line):
            continue
        comp, year = named[0], years.pop()
        own = [r for r in rows if r["company"] == comp]
        for m in re.finditer(_FIG, line, re.I):
            v = _num(m.group(1), m.group(2))
            if any(r["fiscal_year"] == year and _near(v, [r["value"]]) for r in own):
                continue
            other = next((r for r in own if r["fiscal_year"] != year and _near(v, [r["value"]])), None)
            right = other and next((r for r in own if r["metric"] == other["metric"] and r["fiscal_year"] == year), None)
            if right:
                out.append((line, m.group(0), comp, right["metric"], year, right["value"]))
    return out


def d1_comparison(sources, slips):
    """The comparison rebuilt from D1 for the slipped years: each company's value and D1's computed difference."""
    tag, _ = _d1_rows(sources)[0]
    d1 = next(s for s in sources if s["tag"] == tag)
    rows = [r for _, r in _d1_rows(sources)]
    lines = []
    for year in sorted({s[4] for s in slips}):
        for metric in dict.fromkeys(s[3] for s in slips if s[4] == year):
            label = METRIC_LABELS.get(metric, metric.replace("_", " ").capitalize())
            for r in sorted((r for r in rows if r["metric"] == metric and r["fiscal_year"] == year),
                            key=lambda r: -r["value"]):
                lines.append(f"**{r['company']}** - FY{year} {label}: {_usd(r['value'])} [{tag}]")
            diff = re.search(rf"^Difference FY{year} {re.escape(label)}: (.+)$", d1["text"], re.M)
            if diff:
                lines.append(f"{diff.group(1)} in FY{year} [{tag}].")
    return "\n\n".join(lines + [D1_FIXED.format(tag=tag)])


def fix_d1_years(text, sources):
    slips = year_slips(text, sources)
    if not slips:
        return text
    if len({r["company"] for _, r in _d1_rows(sources)}) >= 2:
        # A comparison built on a wrong-year figure is wrong as a whole (H59: "lower" instead of "higher"), so the
        # answer is rebuilt from D1, whose values and differences are computed in Python.
        return d1_comparison(sources, slips)
    for line, fig, *_, right in slips:
        text = text.replace(line, line.replace(fig, _usd(right)), 1)
    return text + "\n\n" + D1_FIXED.format(tag=_d1_rows(sources)[0][0])


# Wrong premise (docs/ISSUES.md I19): "Why did Microsoft post a loss in 2024?" got [D1] with net income
# $88.14 billion, yet the model answered "Not stated", following the rule for unstated causes instead of the rule
# for wrong premises. When the question claims a loss and D1 shows a profit for that year, the answer opens with
# that fact, in code, so it does not depend on which rule the model follows.
_PREMISE_YEAR = re.compile(r"\b((?:19|20)\d\d)\b")
# Only a claim that a loss happened, not every loss word: "Meta ko kya nuqsan hoga?" (what harm would it suffer,
# dev T55) asks about a risk and must not get this note.
LOSS_CLAIM = re.compile(r"\b(?:net loss|lost money|(?:report|reported|post|posted|make|made|incur|incurred|had|have) "
                        r"an? (?:net )?loss|loss (?:hua|hui|huwa|tha|thi)|"
                        r"nuq?s(?:a|aa)n (?:hua|hui|huwa|hoa|tha|thi|uthaya)|nuksaan (?:hua|hui|huwa|tha|thi))\b", re.I)


PLAIN_NUMBER = re.compile(r"\s*(?:what (?:was|is) .+?(?:'s|’s|s'|’) (?:total )?(?:revenue|net income|sales) (?:in|for) (?:fiscal |FY ?)?(20\d\d)|.+? ki (?:total )?(?:revenue|sales|net income) (20\d\d) mein kitni thi)\s*\??\s*", re.I)


def known_number(question, text, sources):
    """"Not stated" to "What was Home Depot's revenue in fiscal 2024?" while D1 holds the figure: the figure is the answer (1 Jan 2027)."""
    m = PLAIN_NUMBER.fullmatch(question or "")
    if not m or not text.strip().startswith(NOT_STATED[:20]) or len(text) > 200:
        return text
    want = "net_income" if re.search(r"net income", question, re.I) else "revenue"
    hits = [(r, s["tag"]) for s in sources or [] for r in (s.get("rows") or []) if r.get("metric") == want and r.get("fiscal_year") == int(m[1] or m[2]) and r.get("value") is not None]
    if len({(r.get("company"), r["value"]) for r, _ in hits}) != 1:
        return text
    r, tag = hits[0]
    return f"{r['company']}: {want.replace('_', ' ')} in fiscal {r['fiscal_year']} was **{fmt(r['value'], want) if fmt else format(r['value'], ',.0f')}** [{tag}]."


def premise_note(question, text, sources):
    text = known_number(question, text, sources)
    if not LOSS_CLAIM.search(question or ""):
        return text
    rows = [r for s in sources or [] for r in (s.get("rows") or [])
            if r.get("metric") == "net_income" and r.get("value") is not None and r.get("company")]
    if not rows:
        return text
    asked = {int(y) for y in _PREMISE_YEAR.findall(question)}
    years = sorted({r["fiscal_year"] for r in rows if not asked or r["fiscal_year"] in asked})
    if not years:
        return text
    y = years[-1]
    tag = next(s["tag"] for s in sources if any(r in rows for r in (s.get("rows") or [])))
    lines = []
    for r in rows:
        if r["fiscal_year"] != y or r["value"] <= 0:
            continue                                    # an actual loss: the premise is right, nothing to add
        shown = fmt(r["value"], "net_income") if fmt else f"${r['value']:,.0f}"
        if shown in text:
            continue                                    # the answer already gives the figure
        lines.append(f"{r['company']} did not report a loss in fiscal {y}: its net income was {shown} [{tag}].")
    if not lines:
        return text
    if text.strip().startswith(NOT_STATED[:20]):
        return "\n".join(lines)
    return "\n".join(lines) + "\n\n" + text


def cited_sources(answer, sources):
    tags = set(re.findall(r"\[([SD]\d+)\]", answer))
    return [s for s in sources if s["tag"] in tags]


_FIN = None


def financial_data():
    """Opens the serving layer (facts.db -> financials) once. STRUCTURED_DATA=0 -> off (for ablation / tests)."""
    global _FIN
    if _FIN is None:
        if os.environ.get("STRUCTURED_DATA", "1") == "0" or FinancialData is None:
            _FIN = False
        else:
            fin = FinancialData(os.environ.get("FIN_DB") or HERE / "facts.db")
            _FIN = fin if fin.available else False
    return _FIN or None


_SEC = None


def sec_figures():
    """All SEC figures of facts.db (sec_facts.py), opened once; None without the table xbrl_facts."""
    global _SEC
    if _SEC is None:
        fin = financial_data()
        con = getattr(fin, "con", None) if fin else None
        try:
            ok = con is not None and con.execute("SELECT name FROM sqlite_master WHERE name = 'xbrl_facts'").fetchone()
        except sqlite3.Error:
            ok = False
        _SEC = sec_facts.Figures(con) if ok else False
    return _SEC or None


def asked_years(retriever, question):
    years = {int(y) for y in retriever.YEAR_PATTERN.findall(company_names.no_standard_numbers(question))}
    return years | {2000 + int(y) for y in re.findall(r"\bFY\s?'?(\d{2})\b", question, re.I)}      # "FY24" -> 2024


def sec_source(retriever, question, data=None):
    """Figures outside [D1]'s 19 metrics (dividends per share, tax, leases, buybacks ...) -> a [D2] source, or None.
    data: the [D1] source of this question, so nothing is given twice."""
    if PROMPT_VERSION != "5" or not sec_facts.wants_figures(question):
        return None
    fig, fin = sec_figures(), financial_data()
    if not fig or not fin:
        return None
    try:
        keys = set(retriever._detect_companies(question)) or _loose_companies(retriever, question)
        names = [a for a, ns in retriever.aliases.items() if a and set(ns) & keys]
        rows = (data or {}).get("rows") or []
        return sec_facts.source(
            fig, question, [c for c in dict.fromkeys(fin.company(k) for k in sorted(keys)) if c],
            question_years(question, asked_years(retriever, question)), names, sorted({r["metric"] for r in rows}),
            {(r["company"], r["fiscal_year"], r["value"]) for r in rows})
    except (sqlite3.Error, AttributeError, KeyError, TypeError, ValueError):   # it must never stop an answer
        return None


def structured_source(retriever, question):
    """Number questions -> a [D1] source (SEC-verified numbers), otherwise None."""
    fin = financial_data()
    if not fin:
        return None
    try:
        comps = set(retriever._detect_companies(question))
        if detect_metrics(question):
            # In a number question "apple revenue" / "intel vs Amazon" (lower case) is still a company; if none is
            # found, a misspelling ("Microsft"). Tickers (NOW, COST) only in capitals; the retriever handles those.
            comps |= _loose_companies(retriever, question)
            if not comps:
                comps = retriever._fuzzy_companies(question)[0]
    except Exception:                               # noqa: BLE001
        return None
    return fin.source(question, comps, asked_years(retriever, question))


def _loose_companies(retriever, question):
    q = " " + re.sub(r"[^a-z0-9&]+", " ", question.lower()) + " "
    skip = getattr(retriever, "_upper_only", set())
    found = set()
    for a, ns in retriever.aliases.items():
        if a and a not in skip and re.search(r"\b" + re.escape(a) + r"\b", q):
            found |= ns
    return found


def cache_tag():
    """The system prompt is not part of the cached prompt, so answers made with another prompt version are kept
    apart. v3 keeps the old keys, so the existing cache stays valid."""
    e = "" if effort() == "low" else f"|effort-{effort()}"
    return e if PROMPT_VERSION == "3" else f"|prompt-v{PROMPT_VERSION}{e}"


def prepare(retriever, cache, question, k=5, only_model=None, max_k=None):
    """Retrieval + prompt + cache. Returns dict(entry, prompt, key, cached_text, cached_model).
    If entry["answer"] is already filled (the retriever found nothing), no model is needed."""
    t0 = time.time()
    compare = is_comparison(retriever, question)
    top_k = max(k, COMPARE_K) if compare else k
    resp = retriever.search(question, top_k=min(top_k, max_k) if max_k else top_k)
    entry = {"question": question, "model": None, "retrieval_matched": resp["matched"],
             "heading": resp.get("heading"), "comparison": compare, "_t0": t0}
    data = structured_source(retriever, question)
    more = sec_source(retriever, question, data)
    entry["structured"] = bool(data or more)
    if not resp["matched"] and not data and not more:
        unknown = re.match(r"No indexed data for '(.+)'", str(resp.get("reason") or ""))
        text = (not_covered(unknown.group(1)) if unknown
                else out_of_range_text(resp.get("reason")) or f"{NOT_STATED} ({resp['reason']})")
        entry.update(answer=text, not_stated=True, cached=False,
                     sources=[], citations=[], seconds=round(time.time() - t0, 2))
        entry.pop("_t0")
        return {"entry": entry, "prompt": None, "key": None, "cached_text": None, "cached_model": None}
    found = resp["results"] if resp["matched"] else []
    # "... is as follows:" -> the table that follows, too (not when max_k asks for a shorter prompt)
    if found and not max_k and hasattr(retriever, "announced_tables"):
        found = found + retriever.announced_tables(question, found)
    sources = build_sources(found)
    sources = [x for x in (data, more) if x] + sources        # first: the model gives them more weight
    entry["sources"] = sources
    prompt = build_prompt(question, sources, compare)
    # Cache: an answer from "any model" (for the app / fallback) and from "this model" (for model comparisons).
    ck = Cache.key("gemini" + cache_tag(), prompt)
    if only_model:                            # one fixed model -> only its own cache, or a comparison would be wrong
        hit = cache.get(Cache.key("ans|" + only_model + cache_tag(), prompt))
    else:
        hit = cache.get(ck)
    text = hit.get("text") if isinstance(hit, dict) else hit
    if text and text.endswith(TRUNCATED):     # an old, cut-off answer -> generate again
        text = None
    return {"entry": entry, "prompt": prompt, "key": ck, "prompt_raw": prompt, "cached_text": text,
            "cached_model": hit.get("model") if isinstance(hit, dict) and text else None}


def finish(prep, cache, text, used, cached, error="no_model"):
    """The model's answer (or the cache) -> a complete entry; a new, complete answer goes into the cache."""
    entry = prep["entry"]
    if text is None:
        entry.update(answer=NO_NET if error == "network" else NO_MODEL, not_stated=False, cached=False,
                     citations=[], error=error)
    else:
        text = premise_note(entry.get("question"), clean_answer(text, entry.get("sources")).strip(),
                            entry.get("sources"))
        if not cached and not text.endswith(TRUNCATED):
            cache.put(prep["key"], {"text": text, "model": used})
            if used:
                cache.put(Cache.key("ans|" + used + cache_tag(), prep["prompt_raw"]), {"text": text, "model": used})
        cites = cited_sources(text, entry["sources"])
        if not cached and LAST_CALL:
            entry.update(provider=LAST_CALL.get("provider"), out_tokens=LAST_CALL.get("tokens"))
        entry.update(
            answer=text, model=used, cached=cached,
            not_stated=text.startswith(NOT_STATED[:20]),
            citations=[{"tag": s["tag"], "company": s["company"], "year": s["year"], "type": s["type"],
                        "page": page_str(s["pages"]), "section": s["section"]} for s in cites],
        )
    entry["seconds"] = round(time.time() - entry.pop("_t0"), 2)
    return entry


# Questions about the data ("kitni companies hain?", "which years do you cover?"): retrieval brings only 5 chunks,
# so the model counted those 4-5 companies and gave a misleading answer. These are answered from the index list.
ABOUT_DATA = re.compile(
    r"\b(how many|which|what|list|kitni|kitne|kaun|kon|kis|konsi|kaunsi)\b.{0,60}?"
    r"\b(compan(?:y|ies)|firms?|filings?|reports?|10-?k|years?|saal|data)\b", re.I)
ABOUT_YOU = re.compile(
    r"\b(you|your|apke|aapke|apki|aapki|ap|aap|tumhare|tumhari|tum|this system|the system|database|dataset"
    r"|this index|ke paas|k paas)\b", re.I)


# A short count question needs no "you": "Kitni companies hain?", "How many companies are there?"
SHORT_COUNT = re.compile(
    r"^\s*(how many|kitni|kitne)\s+(compan(?:y|ies)|firms?|filings?|reports?|10-?k|years?|saal)"
    r"(?:\s+(?:are|there|is|hain|hen|hai|ha|ki|ka|ke|ko|data|do|you|have|covered|total|in|the|index|reports?))*[?.!]*\s*$",
    re.I)


# ---------------------------------------------------------------- front door: questions the filings cannot answer
# These get a short, plain reply without retrieval or a model call, so "hello" never pulls in an acquisition
# called Hello and "what is 2+2" is not answered with "Not stated in the provided filings".
GREETING = re.compile(r"^\s*(?:hi+|hello+|hey+|salaam?|salam|(?:as)?salam\w*(?:\s+o)?(?:\s+a?l[ae]?[iy]?kum)?|aoa|"
                      r"good (?:morning|afternoon|evening))"
                      r"(?:\s+(?:there|dost|friend|sir))?\s*[!.?]*\s*$", re.I)
ABOUT_SYSTEM = re.compile(
    r"\b(?:who (?:built|made|created|developed) (?:you|this)|who are you|what are you|what can you do|"
    r"how (?:accurate|reliable|good) (?:are|is) (?:you|your|this)|tum kaun|ap kaun|aap kaun|kis ne banaya|kisne banaya|"
    r"tumhe kis ne|kitne accurate|kitna accurate|what is this (?:system|app|tool))\b", re.I)
MARKET = re.compile(r"\b(?:market cap\w*|market value|stock price|share price|current price|price target|"
                    r"p\s*/\s*e|pe ratio|price[- ]to[- ]earnings|dividend yield|stock (?:go|going) up|share ki qeemat)\b", re.I)
ADVICE = re.compile(r"\b(?:best (?:investment|stock|company to (?:buy|invest))|should i (?:buy|sell|invest)|"
                    r"which (?:stock|company) (?:should|to) (?:i )?(?:buy|invest)|kis mein invest|invest karun|invest karoon)\b", re.I)
CREATIVE = re.compile(r"\b(?:write|compose|tell|sunao|likho)\b.{0,30}\b(?:poem|nazm|joke|lateefa|song|story|"
                      r"essay|rap)\b", re.I)
OFF_TOPIC = re.compile(r"\b(?:weather|mausam|temperature|recipe|cricket|football|world cup|olympics|match score|"
                       r"movie|film|actor|actress|singer|celebrity|prime minister|president of|capital of|"
                       r"translate|homework)\b|"
                       r"^\s*(?:what is |whats |kitna |kya hai )?\d+(?:\s*[-+*/x]\s*\d+)+\s*[?=]*\s*(?:kya hai|hota hai)?\s*\??\s*$",
                       re.I)
FOLLOW_UP = re.compile(r"^\s*(?:and|also|what about|how about|aur|uska|uski|iska|iski|its|their|same for)\b", re.I)
ACROSS = re.compile(r"\b(?:which compan(?:y|ies)|kaun ?si company|kaunsi company|konsi company|sab se (?:bari|bara|zyada)"
                    r"|sabse (?:bari|bara)|all (?:the )?companies|across (?:all )?companies|among (?:all|the) companies)\b", re.I)

ABOUT_TEXT = (f"I answer questions about the annual reports (Form 10-K) of {N_COMPANIES} US public companies, fiscal 2016-2026. "
              "Answers come from the filings themselves: every claim cites a passage or a figure checked against the "
              "SEC's XBRL data, and the cited page opens next to the answer. On a held-out test set of 60 questions about the "
              "first 50 companies, written before the run, 88.3% of answers were correct, and RAGAS rated their "
              "faithfulness to the sources at 97.9%. Built as a "
              "final year project (BS IT, Emerson University Multan). Try: "
              "\"What was Apple's revenue in 2024?\" or \"Compare Nike and Costco net income in 2024.\"")


def _reply(question, text, kind):
    return {"question": question, "answer": text, "model": kind, "cached": False, "not_stated": False,
            "structured": False, "sources": [], "citations": [], "error": None, "seconds": 0.0,
            "retrieval_matched": False}


def front_door(retriever, question):
    """Greeting, questions about the system, market data, advice, off-topic and across-all-companies questions
    -> a short plain reply (no retrieval, no model). None for everything else."""
    try:
        comps = set(retriever._detect_companies(question) or [])
    except Exception:                                   # noqa: BLE001
        comps = set()
    q = question.strip()
    if GREETING.search(q):
        return _reply(question, "Hello! " + ABOUT_TEXT, "front door")
    if ABOUT_SYSTEM.search(q):
        return _reply(question, ABOUT_TEXT, "front door")
    if MARKET.search(q):
        return _reply(question, "Market data such as share price, market capitalisation or the P/E ratio is not part "
                      "of a 10-K annual report, so I cannot give it. I can give the reported figures behind it, for "
                      "example diluted EPS, net income or shares outstanding for a fiscal year.", "front door")
    if ADVICE.search(q):
        return _reply(question, "I do not give investment advice. I can show what the filings report, for example: "
                      "\"Compare Apple and Microsoft net income in 2024\" or \"Which year had Nike's highest revenue?\"",
                      "front door")
    if CREATIVE.search(q) or (not comps and OFF_TOPIC.search(q)):
        return _reply(question, f"I only answer questions about the 10-K filings of the {N_COMPANIES} companies covered. "
                      "Try: \"What was Apple's revenue in 2024?\"", "front door")
    if not comps and FOLLOW_UP.search(q):
        return _reply(question, "Each question is answered on its own, so please name the company and the year, "
                      "for example: \"What was Apple's net income in 2024?\"", "front door")
    if not comps and ACROSS.search(q):
        return _reply(question, f"I compare named companies, up to four at a time, rather than ranking all {N_COMPANIES} at once. "
                      "Name the companies and the year, for example: \"Compare Walmart, Amazon and Costco revenue in "
                      "2024.\" Open Filings to see the companies covered.", "front door")
    return None


def out_of_range_text(reason):
    """'No data found for year(s) [2030]. Available years: {...}' -> a plain sentence, or None."""
    m = re.match(r"No data found for year\(s\) \[([\d, ]+)\]\.(?: Available years: (\{.*\}))?", str(reason or ""))
    if not m:
        return None
    asked = [int(y) for y in re.findall(r"\d{4}", m.group(1))]
    spans = []
    if m.group(2):
        try:
            import ast
            from retriever import display_name
            for comp, ys in ast.literal_eval(m.group(2)).items():
                if ys:
                    spans.append(f"{display_name(comp)}: fiscal {min(ys)}-{max(ys)}")
        except Exception:                               # noqa: BLE001
            spans = []
    years = ", ".join(str(y) for y in asked)
    future = any(y > 2026 for y in asked)
    text = (f"{NOT_STATED} Fiscal {years} is outside the filings I have"
            + (" (I report what companies filed; I do not forecast)" if future else "") + ".")
    if spans:
        text += " Covered: " + "; ".join(spans) + "."
    return text


COVER_ASK = re.compile(r"\b(?:do|does) (?:you|u|this system|the system) (?:have|cover|include) (?:any )?"
                       r"(?:data|filings?|reports?|10-?ks?|information|info|coverage) (?:for|on|about|of)\b|"
                       r"\b(?:do|does) (?:you|u) cover\b", re.I)


COVER_MAX_LEN = 120


def not_covered(name):
    """Answer for a company that is not in the index, e.g. Tesla."""
    return (f"{NOT_STATED} {name.strip().title()} is not one of the {N_COMPANIES} companies covered, so there is no filing "
            f"to answer from. Open Filings to see the companies and years that are covered.")


def about_data(retriever, question):
    """Coverage question -> answer from the index itself (no model); None for ordinary questions."""
    # A coverage question is short and names no metric. Long analyst questions ("Assume that you are an analyst ...
    # what is the year end FY2018 net PPNE", "Base your judgments on ...") matched "what ... year" plus "you/your"
    # and got the catalogue instead of an answer (FinanceBench F02, F36, F37).
    if len(question) > COVER_MAX_LEN or (detect_metrics and detect_metrics(question)):
        return None
    if not ((ABOUT_DATA.search(question) and (ABOUT_YOU.search(question) or SHORT_COUNT.search(question)))
            or COVER_ASK.search(question)):
        return None
    years = getattr(retriever, "_years_by_company", {}) or {}
    names = list(getattr(retriever, "known_companies", []) or years)
    if not names:
        return None
    try:
        from retriever import display_name          # "KImberly_Clark" -> "Kimberly-Clark", "CHEVRON" -> "Chevron"
    except Exception:                               # noqa: BLE001
        display_name = str
    show = lambda n: display_name(n)                                                  # noqa: E731
    names = sorted(names, key=lambda n: show(n).lower())
    try:
        asked = sorted(retriever._detect_companies(question) or [])
    except Exception:                                   # noqa: BLE001
        asked = []
    span = lambda ys: f"fiscal {min(ys)}-{max(ys)}" if ys else "no years"          # noqa: E731
    if asked:
        text = "\n".join(f"- {show(n)}: {len(years.get(n, []))} annual reports (Form 10-K), {span(years.get(n, []))}"
                         for n in asked)
        text = "Coverage for the companies you named:\n" + text
    else:
        all_years = sorted({y for ys in years.values() for y in ys})
        total = sum(len(ys) for ys in years.values())
        text = (f"I answer from {total} annual reports (Form 10-K) filed by {len(names)} US companies, "
                f"{span(all_years)} (the latest fiscal year depends on when each company's year ends; "
                f"usually ten consecutive reports per company).\n\nCompanies: {', '.join(show(n) for n in names)}.")
    return {"question": question, "answer": text, "model": "index catalog", "cached": False,
            "not_stated": False, "structured": False, "sources": [], "citations": [], "error": None,
            "seconds": 0.0, "retrieval_matched": True}


def answer_free(retriever, cache, question, k=5, only_model=None):
    """The answer if it needs no model call (catalogue, front door, retrieval miss or a cached answer),
    else None. Used when a visitor is over the demo's rate limit."""
    for quick in (about_data(retriever, question), front_door(retriever, question)):
        if quick is not None:
            return quick
    prep = prepare(retriever, cache, question, k, only_model=only_model)
    if prep["prompt"] is None:
        return prep["entry"]
    if prep["cached_text"] is not None:
        return with_details(finish(prep, cache, prep["cached_text"], prep["cached_model"], True), None, cache, None)
    return None


def with_details(entry, client, cache, chain):
    """details.py: what the cited passages also say about the question. Without a chain only a saved second part is added."""
    def generate(prompt):
        try:
            return chain.generate(client, prompt, system=details.SYSTEM, log=lambda m: print(f"    ({m})"))[1] if chain else None
        except (DailyQuota, TooLarge, NetworkDown):
            return None
    if entry.get("model") in ("front door", None) or not any(s["tag"][0] == "S" for s in entry.get("sources") or []):
        return entry
    t0, first = time.time(), dict(LAST_CALL)
    key = lambda p: hashlib.sha256(f"details\x00{entry['model']}\x00{details.SYSTEM}\x00{p}".encode("utf-8")).hexdigest()
    details.add(entry, generate, lambda p: (cache.get(key(p)) or {}).get("text"), lambda p, t: cache.put(key(p), {"text": t}),
                passage_text, source_head, lambda t: clean_answer(t, entry["sources"]))
    LAST_CALL.clear()
    LAST_CALL.update(first)
    entry["citations"] = [{"tag": s["tag"], "company": s["company"], "year": s["year"], "type": s["type"], "page": page_str(s["pages"]),
                           "section": s["section"]} for s in cited_sources(entry["answer"], entry["sources"])]
    entry["seconds"] = round((entry.get("seconds") or 0) + time.time() - t0, 2)
    return entry


def answer_one(retriever, client, cache, chain, question, k=5):
    """The direct answer, then its second part (details.py)."""
    return with_details(direct_answer(retriever, client, cache, chain, question, k), client, cache, chain)


def direct_answer(retriever, client, cache, chain, question, k=5):
    about = about_data(retriever, question)           # coverage first: "which companies do you cover?"
    if about is not None:
        return about
    door = front_door(retriever, question)
    if door is not None:
        return door
    only = chain.models[0] if len(chain.models) == 1 else None
    prep = prepare(retriever, cache, question, k, only_model=only)
    if prep["prompt"] is None:
        return prep["entry"]
    if prep["cached_text"] is not None:
        return finish(prep, cache, prep["cached_text"], prep["cached_model"], True)
    try:
        used, text = chain.generate(client, prep["prompt"], log=lambda m: print(f"    ({m})"))
    except TooLarge:
        # The prompt is over the model's per-request limit (a comparison reads 8 passages): try again with fewer.
        for fewer in (5, 3):
            small = prepare(retriever, cache, question, k, only_model=only, max_k=fewer)
            if small["prompt"] is None:
                return small["entry"]
            if small["cached_text"] is not None:
                return finish(small, cache, small["cached_text"], small["cached_model"], True)
            try:
                used, text = chain.generate(client, small["prompt"], log=lambda m: print(f"    ({m})"))
                return finish(small, cache, text, used, False)
            except TooLarge:
                continue
            except DailyQuota:
                return finish(small, cache, None, None, False)
            except NetworkDown:
                return finish(small, cache, None, None, False, error="network")
        return finish(prep, cache, None, None, False, error="too_large")
    except DailyQuota:
        return finish(prep, cache, None, None, False)
    except NetworkDown:
        return finish(prep, cache, None, None, False, error="network")
    return finish(prep, cache, text, used, False)


def show(entry, n):
    print("\n" + "=" * 74)
    print(f"Q{n:02d}: {entry['question']}")
    print("=" * 74)
    if entry.get("heading"):
        print(f"(Section recognised: {entry['heading']})")
    if entry.get("comparison"):
        print(f"(Comparison question -- {len(entry['sources'])} sources)")
    print("\n" + entry["answer"] + "\n")
    if entry.get("error"):
        return
    if entry["citations"]:
        print("Sources:")
        for c in entry["citations"]:
            if c.get("type") == "structured":
                print(f"  [{c['tag']}] {c['company']} | {c['section']} (database)")
                continue
            print(f"  [{c['tag']}] {c['company']} FY{c['year']} | PDF page {c['page']} | {c['section'][-80:]}")
        for s in entry["sources"]:
            if s["type"] == "structured" and s["tag"] in {c["tag"] for c in entry["citations"]}:
                urls = sorted({r["sec_url"] for r in s.get("rows", []) if r.get("sec_url")})
                if urls:
                    print("  SEC filings: " + "  ".join(urls[:4]))
    elif entry["sources"] and not entry["not_stated"]:
        print("  (No [S#] citation in the answer -- trust it less)")
    if entry["sources"]:
        others = [s for s in entry["sources"] if s["tag"] not in {c["tag"] for c in entry["citations"]}]
        if others:
            print("Given but not used: " + ", ".join(
                f"[{s['tag']}] {s['company']} " + ("(database)" if s["type"] == "structured" else
                                                   f"FY{s['year']} p{page_str(s['pages'])}") for s in others))
    tail = f"  |  full source: #1 ... #{len(entry['sources'])}" if entry["sources"] else "  |  not sent to the model"
    if entry.get("model"):
        tail = f"  |  {entry['model']}" + tail
    print(f"\n({entry['seconds']} sec{', from cache' if entry['cached'] else ''}{tail})")


def show_source(entry, i):
    if not entry or not entry.get("sources"):
        print("    The last answer has no sources.")
        return
    if not 1 <= i <= len(entry["sources"]):
        print(f"    Only #1 to #{len(entry['sources'])} exist.")
        return
    s = entry["sources"][i - 1]
    print("\n" + "-" * 74)
    print(f"[{s['tag']}] {s['company']} FY{s['year']} | {s['type']} | PDF page {page_str(s['pages'])}")
    print("Section:", s["section"])
    print("-" * 74)
    print(s["text"])
    for p, t in s.get("printed") or []:
        print(f"\n(as printed on page {p}, given to the model too)\n{t}")
    print("-" * 74)


def list_models(client):
    if client.gemini is not None:
        print("Model:")
        for m in client.gemini.models.list():
            acts = getattr(m, "supported_actions", None) or []
            if not acts or "generateContent" in acts:
                print("  " + m.name.replace("models/", ""))
    if client.groq_key:
        import urllib.request
        req = urllib.request.Request(GROQ_URL + "/models", headers={
            "Authorization": f"Bearer {client.groq_key}", "User-Agent": "techcorp-rag/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf-8"))
        print("Groq (prefix with 'groq:' in the chain):")
        for m in sorted(x["id"] for x in data.get("data", [])):
            print("  groq:" + m)


# ----------------------------------------------------------------------
def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="RAG: retriever + LLM answer, with citations")
    ap.add_argument("question", nargs="?", help="one question; without it, ask interactively")
    ap.add_argument("-k", type=int, default=5, help="chunks given to the model (default 5)")
    ap.add_argument("--model", default=None, help="first model (e.g. gemini-2.5-flash or groq:openai/gpt-oss-120b)")
    ap.add_argument("--store", default="STAGE_1/vector_store")
    ap.add_argument("--cache", default="STAGE_1/answer_cache.json")
    ap.add_argument("--out", default=None, help="default: answers_<date>_<time>.json")
    ap.add_argument("--list-models", action="store_true", help="list the models available for your keys")
    a = ap.parse_args()

    load_env()
    client = make_client()
    if a.list_models:
        list_models(client)
        return
    chain = build_chain(client, a.model)
    out = a.out or time.strftime("answers_%Y%m%d_%H%M.json")

    from retriever import Retriever
    retriever = Retriever(a.store)
    cache = Cache(a.cache)
    log = []

    def run(q):
        e = answer_one(retriever, client, cache, chain, q, a.k)
        log.append(e)
        show(e, len(log))
        Path(out).write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
        return e

    if a.question:
        run(a.question)
        return

    print(f"\nReady. Model: {chain.models[0]} (fallbacks: {', '.join(chain.models[1:])}).  Type a question;  "
          f"#2 = full source [S2];  exit = quit")
    last = None
    while True:
        try:
            line = input("\nSawal> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line or line.lower() in STOP:
            break
        m = re.fullmatch(r"#\s*(\d{1,2})", line)
        if m:
            show_source(last, int(m.group(1)))
            continue
        last = run(line)
    if log:
        print(f"\n{len(log)} answers saved: {out}")


if __name__ == "__main__":
    main()