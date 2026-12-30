"""
summarize.py  -  reads each 10-K ONCE (offline) and writes a structured summary of it: what the company does, what
happened that year and why, big events, where the money went, the main risks, what management expects, and the competition.

STATUS: not used in the answers (30 Dec 2026). Five summaries of version 2 were read, and what looked doubtful was checked
in the SEC data and the filings. Rose or fell was right, but not the reasons, and the reasons are what they were for: Adobe's lower net
income of 2022 was blamed on currencies (it was tax), 3M's higher one of 2018 on a charge. Olive Garden was missing from
Darden 2017, and four of its sentences had a hole where an amount had stood. See known_limitations.md, D7.

Rules the summaries follow:
  * Only from the filing's own text (Item 1 Business, Item 1A Risk Factors, Item 3 Legal, Item 7 MD&A).
  * No financial totals: revenue / profit / cash come from the SEC-checked financials table, never from a summary.
    A summary says WHAT happened and WHY; how much stands in the table.
  * Every point cites the passages it came from, so each point carries its PAGE numbers.
  * Python compares every point with the passages it cites: a point without a passage, with a figure that they do not have, or
    mostly in words that they do not use is taken out and kept in "removed_points" (30 Dec 2026).
  * Read by hand on the first 30 summaries (30 Dec 2026), and changed in version 2:
      - a sentence with a dollar amount was thrown away, and with it Adobe's Figma deal and 3M's exit from PFAS. Now the
        model writes such a sentence again without the amount, and Python checks that nothing was added;
      - the results of a quarter were told as the year's (3M 2018), a price effect as the growth of sales (3M 2019: "rose
        0.6%", really -1.9%), and Amazon's operating income of 2019 "fell" (it rose). Now results carry no figures, a part
        of the company is only described, and Python compares rose / fell with the SEC table;
      - "NEW:" before a risk was wrong in 9 of 11 cases (last year's list had the same risk): no longer written.
  * Validated with Pydantic; a broken reply is retried once, then the filing is skipped (and reported).

Output: STAGE_1/summaries/<company>/<file>.json  (one per filing; existing ones are skipped, so a run can resume)

Commands (repo root):
    python STAGE_1/summarize.py plan                         how many filings, tokens and dollars (no model call)
    python STAGE_1/summarize.py one Woodward 2025            one filing, printed (a test before the big run)
    python STAGE_1/summarize.py test                         five filings whose first summaries had mistakes, then the page
    python STAGE_1/summarize.py run --limit 5                the next 5 filings without a summary
    python STAGE_1/summarize.py run --company Boeing         all years of one company
    python STAGE_1/summarize.py run                          all filings, 6 at a time; Ctrl+C stops, the same command goes on
    python STAGE_1/summarize.py show Woodward 2025           print a saved summary
    python STAGE_1/summarize.py page                         the newest 30 summaries as one page in the browser

Models: SUMMARY_MODELS in .env, e.g.  SUMMARY_MODELS=or:openai/gpt-oss-120b,groq:openai/gpt-oss-120b
(default: OpenRouter first if OPENROUTER_API_KEY is set, then the free Groq / Gemini models).
"""
import argparse
import concurrent.futures as cf
import html
import json
import os
import re
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import List

from pydantic import BaseModel, Field, ValidationError, field_validator

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import details as D                                         # noqa: E402
CHUNKS = HERE / "chunks"
OUT = HERE / "summaries"
SCHEMA_VERSION = 2          # a summary of an older version is made again by "run"

# which part of the 10-K a chunk belongs to, from its section path
PARTS = {
    # "Business" only as the top heading (not "Business Combinations" in the notes)
    "business": re.compile(r"\bitem\s*1\b(?!\s*[ab0-9])|^\s*(?:part\s+i\s*>\s*)?business\s*(?:>|$)", re.I),
    "risks": re.compile(r"\bitem\s*1a\b|\brisk factors\b", re.I),
    "legal": re.compile(r"\bitem\s*3\b(?![0-9])|\blegal proceedings\b", re.I),
    # MD&A by its own sub-headings too: in an Exhibit 13 (RTX before 2020) it sits under "Item 15. Exhibits"
    "mdna": re.compile(r"\bitem\s*7\b(?!\s*a)|management(?:'|\u2019)?s discussion|results of operations|"
                       r"liquidity and (?:capital resources|financial condition)|critical accounting estimates", re.I),
}
# characters of text sent per part (about 4 characters per token); long parts are summarised in pieces
BUDGET = {"business": 30_000, "risks": 40_000, "legal": 8_000, "mdna": 60_000}
PIECE = 30_000
USD_PER_M = {"input": 0.04, "output": 0.17}       # OpenRouter gpt-oss-120b list price (check before a big run)


# ---------- schema ----------

def _ids(v):
    """Passage ids as the model wrote them: [12, 14], ["C12", "14"], "C12" or 12 -> [12, 14]."""
    if v is None:
        return []
    out = []
    for x in v if isinstance(v, (list, tuple)) else [v]:
        m = re.search(r"\d+", str(x))
        if m:
            out.append(int(m.group(0)))
    return out


class Point(BaseModel):
    text: str
    c: List[int] = Field(default_factory=list)     # passage ids [C#] it came from -> pages

    _fix_c = field_validator("c", mode="before")(lambda cls, v: _ids(v))


class Segment(BaseModel):
    name: str
    note: str = ""
    c: List[int] = Field(default_factory=list)

    _fix_c = field_validator("c", mode="before")(lambda cls, v: _ids(v))


class Summary(BaseModel):
    business: List[Point] = Field(default_factory=list)          # what it does, products, customers, markets
    segments: List[Segment] = Field(default_factory=list)
    year_story: List[Point] = Field(default_factory=list)        # what happened this year and WHY
    events: List[Point] = Field(default_factory=list)            # acquisitions, layoffs, restructuring, lawsuits
    capital: List[Point] = Field(default_factory=list)           # buybacks, dividends, debt, investment
    risks: List[Point] = Field(default_factory=list)             # the main risks, most important first
    outlook: List[Point] = Field(default_factory=list)           # what management expects
    competition: List[Point] = Field(default_factory=list)


# ---------- reading chunks ----------

def chunk_files():
    return sorted(CHUNKS.rglob("*_chunks.json"))


def filing_id(path):
    return Path(path).name.replace("_chunks.json", "")


def find_filing(company, year):
    want = re.sub(r"[^a-z0-9]", "", company.lower())
    for f in chunk_files():
        name = filing_id(f)
        if want in re.sub(r"[^a-z0-9]", "", name.lower()) and re.search(rf"_{year}_", name + "_"):
            return f
    return None


def section_of(c):
    s = c.get("section_path", "")
    return " > ".join(s) if isinstance(s, list) else str(s or "")


def part_of(c):
    sec = section_of(c)
    for part in ("risks", "legal", "mdna", "business"):           # 1A before 1 (Item 1A also says "Business")
        if PARTS[part].search(sec):
            return part
    return None


# When a filing's headings were not detected cleanly (the whole report under "RISK FACTORS", Business under
# "PART I", MD&A under "PART II" or "ITEM 16"), a part is filled from the words in the LOWER headings instead.
MIN_PART = 5
# 3M repeats its results for the fourth quarter alone, before those of the year: never a source for "this year"
QUARTER = re.compile(r"\bfourth[- ]quarter\b|\bquarterly (?:results|financial data)\b", re.I)
FALLBACK = {
    "business": re.compile(r"\b(?:business|products?|customers?|competition|segments?|human capital|"
                           r"employees|distribution|raw materials|seasonality|our company|narrative description)\b",
                           re.I),
    "mdna": re.compile(r"\b(?:results of operations|net (?:sales|revenues?)|revenues?|operating (?:income|results)|"
                       r"liquidity|capital resources|cash flows?|outlook|overview|critical accounting|"
                       r"segment results|consolidated results|gross margin|operating expenses|summary of \d{4} results)"
                       r"\b", re.I),
    "risks": re.compile(r"\brisks?\b", re.I),
}
NOT_TEXT = re.compile(r"notes? to (?:the )?consolidated|\bnote\s*\d+\b|report of independent|\bexhibit|"
                      r"signatures|financial statement schedules|accounting firm", re.I)


def passages(path):
    """{part: [(id, pages, text)]} from one filing's chunks: text chunks only (tables are numbers), document order.
    Parts come from the Item headings; a part with fewer than MIN_PART passages is filled by FALLBACK."""
    chunks = json.load(open(path, encoding="utf-8"))
    rows = []                                                # (id, part or None, lower headings, pages, text)
    cid = 0
    for c in chunks:
        if c.get("chunk_type") != "text":
            continue
        cid += 1
        sec = section_of(c)
        lower = " > ".join(sec.split(" > ")[1:])
        pages = [int(p) for p in (c.get("page_numbers") or []) if str(p).isdigit()]
        rows.append([cid, part_of(c), lower, pages, " ".join(str(c.get("text", "")).split()), sec])
    for part in ("business", "mdna", "risks"):
        if sum(1 for r in rows if r[1] == part) >= MIN_PART:
            continue
        for r in rows:
            if r[1] != part and not NOT_TEXT.search(r[5]) and FALLBACK[part].search(r[2] or r[5]):
                if r[1] in (None, "risks") or part == "risks":
                    r[1] = part
    out = {p: [] for p in PARTS}
    for cid, part, _, pages, text, sec in rows:
        if part and not (part == "mdna" and QUARTER.search(sec)):
            out[part].append((cid, pages, text))
    meta = {"company": chunks[0].get("company") if chunks else "", "year": chunks[0].get("year") if chunks else ""}
    return out, meta


def pieces(items, budget, piece=PIECE):
    """Passages of one part, up to `budget` characters, cut into pieces of about `piece` characters."""
    sel, total = [], 0
    for it in items:
        if total + len(it[2]) > budget:
            break
        sel.append(it)
        total += len(it[2])
    out, cur, n = [], [], 0
    for it in sel:
        if cur and n + len(it[2]) > piece:
            out.append(cur)
            cur, n = [], 0
        cur.append(it)
        n += len(it[2])
    if cur:
        out.append(cur)
    return out


def render(items):
    return "\n\n".join(f"[C{cid}] (page {', '.join(map(str, pages)) or '?'}) {text}" for cid, pages, text in items)


# ---------- prompts ----------

SYSTEM = """You are a careful financial analyst. You summarise one company's 10-K annual report from the passages
given. Use ONLY these passages. Every point must cite the passage ids it came from, e.g. "c": [12, 14].
Never write a dollar amount: 10-Ks often give amounts in thousands without saying so next to the number, so a
copied amount can be 1,000 times off. All results come from an SEC-checked table instead. Your summary tells WHAT happened and
WHY, not how much: no percentages for sales, profit, margins or cash flow, and no results of a single quarter. Still tell every
important event, just without its price: "Agreed to buy Figma for cash and stock", "Bought back its own shares".
Write short, plain English sentences. Reply with JSON only."""

FIELDS = """  "business": what the company does, main products / services, customers, markets (3-6 points)
  "segments": [{"name": ..., "note": what it makes or does and for whom, NOT how it did this year, "c": [...]}]
  "year_story": what happened this year and above all WHY: what drove sales, costs and profit up or down (3-8 points)
  "events": acquisitions, divestitures, layoffs, restructuring, big lawsuits, new products (0-6 points)
  "capital": buybacks, dividends, debt raised or repaid, big investments (0-5 points)
  "risks": the most important risks, most important first (3-8 points)
  "outlook": what management expects or plans (0-5 points)
  "competition": who it competes with and on what (0-3 points)
Each point: {"text": "...", "c": [passage ids]}. Leave a list empty if the passages say nothing about it."""


def piece_prompt(company, year, part, text, facts=""):
    return f"""Company: {company}, 10-K for fiscal year {year}. Part of the report: {part}.
{facts}
Passages:
{text}

Summarise these passages into JSON with any of these keys that the passages cover:
{FIELDS}"""


def merge_prompt(company, year, partial, facts=""):
    return f"""Company: {company}, 10-K for fiscal year {year}.
{facts}
Below are partial summaries of different parts of this report (JSON). Merge them into ONE summary: remove
repeats, keep the most important points, keep every point's passage ids.

Partial summaries:
{json.dumps(partial, ensure_ascii=False)}

Reply with ONE JSON object with exactly these keys:
{FIELDS}"""


# ---------- model ----------

def _shape(key, v):
    """Small slips in a reply's shape: one point instead of a list, a plain sentence instead of {"text": ...}."""
    if isinstance(v, (dict, str)):
        v = [v]
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        if isinstance(x, str) and x.strip():
            x = {"name": x, "note": ""} if key == "segments" else {"text": x}
        if isinstance(x, dict):
            out.append(x)
    return out


def parse(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        raw = json.loads(m.group(0))
        return Summary(**{k: _shape(k, v) for k, v in raw.items() if k in Summary.model_fields})
    except (json.JSONDecodeError, ValidationError, TypeError, AttributeError):
        return None


def default_chain():
    import answer as A
    A.load_env()
    clients = A.make_client()
    if not os.environ.get("SUMMARY_MODELS"):
        default = (["or:openai/gpt-oss-120b"] if clients.openrouter_key else []) + \
                  (["groq:openai/gpt-oss-120b"] if clients.groq_key else []) + \
                  (["gemini-2.5-flash", "gemini-2.5-flash-lite"] if clients.gemini is not None else [])
        os.environ["SUMMARY_MODELS"] = ",".join(default)
    chain = A.build_chain(clients, env_name="SUMMARY_MODELS")
    chain.max_tokens, chain.timeout = 8000, 180                  # the thinking (medium) counts as well
    return clients, chain


class Usage:
    def __init__(self):
        self.calls, self.chars_in, self.chars_out, self.models = 0, 0, 0, set()
        self.last = ("", "")                         # (model, text) of the last reply, to explain a failure
        self.lock = threading.Lock()

    def add(self, model, prompt, text, tokens=None):
        """tokens: what the provider counted; more than the text, because the model's thinking is paid too."""
        with self.lock:
            self.calls += 1
            self.chars_in += len(prompt) + len(SYSTEM)
            self.chars_out += max(len(text or ""), 4 * (tokens or 0))
            self.models.add(model)
            self.last = (model, text or "")

    def dollars(self):
        return (self.chars_in / 4 / 1e6) * USD_PER_M["input"] + (self.chars_out / 4 / 1e6) * USD_PER_M["output"]


def ask(llm, prompt, usage, tries=2):
    """llm(prompt, system) -> (model, text). A reply that is not valid JSON is retried once."""
    for _ in range(tries):
        model, text, *tokens = llm(prompt, SYSTEM)
        usage.add(model, prompt, text, *tokens)
        s = parse(text)
        if s is not None:
            return model, s
    return None, None


# ---------- one filing ----------

LOGS = HERE / "logs"


def failed_reply(usage, path, part):
    """Save the last reply that was not valid JSON (STAGE_1/logs, not in git) and say what it looked like."""
    model, text = usage.last
    note = (f"\n  model: {model or '?'}, reply length: {len(text)} characters"
            + (", CUT at the token limit" if "too long and was cut" in text else "")
            + (", EMPTY reply" if not text.strip() else ""))
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        f = LOGS / f"summary_fail_{re.sub(r'[^\w.-]', '_', filing_id(path))}_{part}.txt"
        f.write_text(f"model: {model}\n\n{text}", encoding="utf-8")
        note += f"\n  the reply is saved in {f}"
    except OSError:
        pass
    return note

# Tested on Woodward FY2025: even when told not to, the model copied "$172,857" (really $172.9 million), wrote
# "$172 K", and once "$327 billion" for $327 million. A wrong unit cannot be caught, so no dollar amount is kept.
DOLLAR = re.compile(r"[$\u20ac\u00a3\u00a5]\s?\d")
CLAUSE = re.compile(r"(?<=[.;])(?<!U\.S\.)(?<!Inc\.)(?<!Corp\.)\s+")


PERCENT = re.compile(r"\d\s?(?:%|percent\b|(?:percentage |basis )?points?\b)", re.I)


def field_of(key):
    return "note" if key == "segments" else "text"


def has_amount(text, key):
    return bool(DOLLAR.search(text) or (key == "year_story" and PERCENT.search(text)))     # results: no percentages either


REWRITE = """You get numbered lines from a summary of an annual report. Write each line again WITHOUT its dollar amounts, percentages
and percentage points. Keep everything else: names, dates, reasons, what happened, and words such as rose or fell. Add nothing.
If only the amount was the news, say what happened: "Repurchased $3.3 billion of stock" -> "Repurchased its own stock".
Reply with the same numbers, one line each, for example "1. Agreed to buy Figma for cash and stock." Nothing else."""


def rewrite_amounts(result, llm, usage):
    """The model writes the sentences with an amount again without it. Python takes a new sentence only if it has no amount left and
    neither a figure nor (nearly) a word that the old one did not have; the others are left to remove_amounts()."""
    todo = [(key, p) for key in Summary.model_fields for p in result.get(key) or [] if has_amount(p[field_of(key)], key)]
    if not todo:
        return
    lines = "\n".join(f"{i}. {p[field_of(key)]}" for i, (key, p) in enumerate(todo, 1))
    model, text, *tokens = llm(lines, REWRITE)
    usage.add(model, lines, text, *tokens)
    new = {int(n): t.strip() for n, t in re.findall(r"(?m)^\s*(\d+)[.)]\s+(.+)$", text or "")}
    for i, (key, p) in enumerate(todo, 1):
        old, said = p[field_of(key)], new.get(i, "")
        figures = set(re.findall(r"\d+", said)) <= set(re.findall(r"\d+", old))
        words = D.stems(said)
        if len(said.split()) >= 3 and not has_amount(said, key) and figures and len(words - D.stems(old)) <= 0.2 * len(words):
            p[field_of(key)] = said


def strip_amounts(text, key=""):
    """(text without the clauses that carry an amount, removed clauses). If the first clause goes, all goes: "$2 billion were raised;
    no borrowings were outstanding" would leave a sentence that nobody can place."""
    parts = CLAUSE.split(text or "")
    keep = [x for x in parts if not has_amount(x, key)]
    gone = [x for x in parts if has_amount(x, key)]
    if gone and gone[0] == parts[0]:
        return "", parts
    out = " ".join(keep).strip()
    return (out[:-1] + "." if out.endswith(";") else out), gone


def remove_amounts(result):
    """Takes every amount that is still there out of a summary; returns what was removed (kept in the file for review)."""
    removed = []
    for key in Summary.model_fields:
        kept = []
        for p in result.get(key) or []:
            p[field_of(key)], gone = strip_amounts(p.get(field_of(key), ""), key)
            removed += [f"{key}: {g}" for g in gone]
            if p[field_of(key)] or key == "segments":
                kept.append(p)
        result[key] = kept
    return removed


# A part of the company is described, not judged: which of the many figures of a segment is the year's, Python cannot check.
_JUDGED = re.compile(r"\b(?:sales|revenues?|margins?|profit|income|loss|earnings|growth|volumes?|demand)\b[^.;]*\b(?:rose|grew|increas\w+|improv\w+|fell|"
                     r"declin\w+|decreas\w+|dropped|slipped|flat|up|down|narrowed|widened|turned|jumped|surged|driven|pressured|unchanged|stayed|remained|higher|lower)\b"
                     r"|\b(?:strong|weak|higher|lower)\b[^.;]*\b(?:sales|revenues?|margins?|profit|growth)\b", re.I)


def describe_only(segments):
    removed = []
    for p in segments:
        parts = CLAUSE.split(p.note)
        removed += [f"segments: {p.name}: {x}" for x in parts if _JUDGED.search(x)]
        p.note = re.sub(r";$", ".", " ".join(x for x in parts if not _JUDGED.search(x)).strip())
    return removed


# ---------- rose or fell? the SEC table decides ----------

SUBJECTS = {"revenue": r"(?:net |total )*(?:sales|revenues?)", "operating_income": r"operating (?:income|profit)", "net_income": r"net (?:income|earnings)",
            "operating_cash_flow": r"(?:operating cash flows?|cash flows? from operations|(?:net )?cash (?:provided by|from) operating activities)"}
LABELS = {"revenue": "sales / revenue", "operating_income": "operating income", "net_income": "net income", "operating_cash_flow": "operating cash flow"}
_UP = r"rose|grew|grow(?:th|ing)|increas\w+|climbed|jumped|surged|improved|(?:more than |nearly )?doubled|up"
_DOWN = r"fell|fall(?:ing)?|declin\w+|decreas\w+|dropped|slipped|shrank|down|halved"


def load_sec():
    """{company name in plain letters: {year: {metric: value}}} from the SEC-checked table; {} without facts.db."""
    try:
        import analysis
        panel = analysis.load_panel(os.environ.get("FIN_DB") or HERE / "facts.db")
    except Exception:                                         # noqa: BLE001  no database: the summaries are made without this check
        return {}
    return {re.sub(r"[^a-z0-9]", "", c.lower()): years for c, years in panel.items()}


def changes(sec, company, year):
    """{metric: (this year, last year)} for the whole company."""
    years = sec.get(re.sub(r"[^a-z0-9]", "", str(company).lower())) or {}
    now, before = years.get(int(year), {}) if str(year).isdigit() else {}, years.get(int(year) - 1, {}) if str(year).isdigit() else {}
    return {m: (now[m], before[m]) for m in SUBJECTS if now.get(m) is not None and before.get(m) is not None}


def facts_text(change):
    if not change:
        return ""
    said = ", ".join(f"{LABELS[m]} {'rose' if a > b else 'fell' if a < b else 'did not change'}" for m, (a, b) in change.items())
    return (f"\nThe whole company this year, from the SEC table (true, never contradict it): {said}.\n")


def contradicts(text, change):
    """Does a sentence say that a total of the whole company rose when it fell, or the other way round? -> the metric, or None"""
    start = r"^(?:in (?:fiscal )?\d{4},? )?(?:the company's |company |overall |consolidated |annual |full-year |global |gaap )*"
    for m, (a, b) in change.items():
        wrong = _DOWN if a > b else _UP if a < b else None
        if wrong is None:
            continue
        verb = rf"\s+(?:\w+ly |also |slightly |again )?(?:{wrong})\b"
        if re.search(start + SUBJECTS[m] + verb, text.strip(), re.I):
            return m
        if m == "net_income" and re.search((r"\b(?:lower|decreased|reduced|declining)" if a > b else r"\b(?:higher|increased|rising|stronger)") + r" net (?:income|earnings)\b", text, re.I):
            return m
    return None


def against_sec(result, change):
    removed = []
    for key in ("year_story", "events", "capital"):
        kept = []
        for p in result.get(key) or []:
            m = contradicts(p["text"], change)
            if m:
                removed.append(f"{key}: {p['text']}  << the SEC table: {LABELS[m]} {'rose' if change[m][0] > change[m][1] else 'fell'}")
            else:
                kept.append(p)
        result[key] = kept
    return removed


def pages_of(points, page_map):
    out = []
    for p in points:
        d = p.model_dump()
        d["pages"] = sorted({pg for cid in d.pop("c", []) for pg in page_map.get(cid, [])})
        out.append(d)
    return out


def supported(point, text_map):
    """Do the passages a point cites carry it? Same test as for the second part of an answer (details.py)."""
    text = "\n".join(text_map.get(c, "") for c in point.c)
    if not text:
        return False
    said = f"{point.name}. {point.note}" if isinstance(point, Segment) else point.text
    given = {float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", text) if x.strip(",")}
    words = D.stems(said)
    return all(D.is_given(x, given) for x in D.figures(said)) and (len(words) < 4 or len(words & D.stems(text)) >= 0.5 * len(words))


def remove_unsupported(final, text_map):
    """Takes unsupported points out of a Summary; returns them as text, with the part they stood in."""
    removed = []
    for key in Summary.model_fields:
        points = getattr(final, key)
        good = [p for p in points if supported(p, text_map)]
        removed += [f"{key}: " + (f"{p.name}: {p.note}" if isinstance(p, Segment) else p.text) for p in points if p not in good]
        setattr(final, key, good)
    return removed


def summarize_filing(path, llm, usage=None, out_dir=OUT, sec=None):
    usage = usage or Usage()
    parts, meta = passages(path)
    company, year = meta["company"] or filing_id(path), meta["year"]
    change = changes(sec or {}, company, year)
    page_map = {cid: pages for items in parts.values() for cid, pages, _ in items}
    text_map = {cid: text for items in parts.values() for cid, _, text in items}
    partial, models = [], set()
    for part, items in parts.items():
        for piece in pieces(items, BUDGET[part]):
            model, s = ask(llm, piece_prompt(company, year, part, render(piece), facts_text(change) if part == "mdna" else ""), usage)
            if s is None:
                raise RuntimeError(f"no valid JSON for {part} of {filing_id(path)}" + failed_reply(usage, path, part))
            models.add(model)
            partial.append(s.model_dump(exclude_defaults=True))
    if not partial:
        raise RuntimeError(f"no Business / Risk / MD&A text found in {filing_id(path)}")
    company_dir = out_dir / re.sub(r"[^\w .&-]", "_", str(company))
    if len(partial) == 1:
        final = Summary(**partial[0])
    else:
        model, final = ask(llm, merge_prompt(company, year, partial, facts_text(change)), usage)
        if final is None:
            raise RuntimeError(f"no valid JSON when merging {filing_id(path)}" + failed_reply(usage, path, "merge"))
        models.add(model)
    removed = describe_only(final.segments) + remove_unsupported(final, text_map)
    result = {"schema": SCHEMA_VERSION, "company": company, "fiscal_year": year, "file": filing_id(path),
              "models": sorted(models), "created": time.strftime("%Y-%m-%d %H:%M"),
              "passages": {p: len(v) for p, v in parts.items()}}
    for key in Summary.model_fields:
        result[key] = pages_of(getattr(final, key), page_map)
        for p in result[key]:
            p[field_of(key)] = re.sub(r"^NEW:\s*", "", p[field_of(key)])
    removed += against_sec(result, change)
    rewrite_amounts(result, llm, usage)
    result["removed_amounts"] = remove_amounts(result)
    result["removed_points"] = removed
    result["sec"] = {m: list(v) for m, v in change.items()}
    company_dir.mkdir(parents=True, exist_ok=True)
    out = company_dir / f"{filing_id(path)}.json"
    half = out.with_suffix(".part")                            # a stop in the middle of writing must not leave half a file
    half.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    half.replace(out)
    return out, result


def load_summary(company, year, out_dir=OUT):
    want = re.sub(r"[^a-z0-9]", "", company.lower())
    for f in sorted(out_dir.rglob("*.json")):
        if want in re.sub(r"[^a-z0-9]", "", f.stem.lower()) and f"_{year}_" in f.stem + "_":
            return json.load(open(f, encoding="utf-8"))
    return None


# ---------- commands ----------

def print_summary(s):
    print(f"\n{s['company']}  FY{s['fiscal_year']}   ({', '.join(s['models'])})")
    for key in Summary.model_fields:
        items = s.get(key) or []
        if not items:
            continue
        print(f"\n  {key}")
        for p in items:
            label = f"{p['name']}: {p.get('note', '')}" if "name" in p else p["text"]
            print(f"    - {label}  (p. {', '.join(map(str, p['pages'])) or '?'})")


TITLES = {"business": "What the company does", "segments": "Its parts", "year_story": "What happened this year, and why",
          "events": "Big events", "capital": "Where the money went", "risks": "Main risks", "outlook": "What management expects",
          "competition": "Competition"}


def make_page(summaries, out):
    """Saved summaries as one page a person can check against the PDFs: every point with its PDF page."""
    e = lambda x: html.escape(str(x or ""), quote=False)
    body = []
    for s in summaries:
        parts = []
        for key, title in TITLES.items():
            points = "".join(f"<li>{('<b>' + e(p['name']) + '</b>' + (': ' if p.get('note') else '') + e(p.get('note'))) if 'name' in p else e(p['text'])} "
                             f"<span>p. {', '.join(map(str, p['pages'])) or '?'}</span></li>" for p in s.get(key) or [])
            parts.append(f"<h3>{title}</h3><ul>{points}</ul>" if points else "")
        gone = [*(s.get("removed_points") or []), *(f"amount: {x}" for x in s.get("removed_amounts") or [])]
        more = f"<details><summary>Taken out by Python ({len(gone)})</summary><ul>{''.join(f'<li>{e(x)}</li>' for x in gone)}</ul></details>" if gone else ""
        table = "; ".join(f"{LABELS[m]} {'rose' if a > b else 'fell'}" + (f" {abs(a / b - 1):.1%}" if a > 0 and b > 0 else "") for m, (a, b) in (s.get("sec") or {}).items())
        table = f"<p><b>From the SEC table (Python, not the model):</b> {e(table)}</p>" if table else ""
        body.append(f"<section><h2>{e(s['company'])}, 10-K {e(s['fiscal_year'])}</h2>{table}{''.join(parts)}{more}</section>")
    Path(out).write_text(
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Summaries</title>"
        "<style>:root{--bg:#fbfcfd;--ink:#17222d;--soft:#5a6876;--line:#d5dde4;--a:#0b5cad}@media(prefers-color-scheme:dark){:root{--bg:#12181e;--ink:#e4eaf0;"
        "--soft:#9ba9b6;--line:#2f3b46;--a:#86bdf5}}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.6 'Segoe UI',system-ui,sans-serif}"
        "main{max-width:820px;margin:auto;padding:32px 20px 80px}section{border-top:1px solid var(--line);margin-top:36px;padding-top:12px}h2{font-size:24px;margin:8px 0}"
        "h3{font-size:16px;margin:22px 0 4px;color:var(--a)}ul{margin:0;padding-left:20px}li{margin:6px 0;overflow-wrap:anywhere}span,details{color:var(--soft);font-size:14px}"
        "summary{cursor:pointer;margin-top:18px}</style></head><body><main><h1>Summaries of the filings</h1>"
        f"{''.join(body)}</main></body></html>", encoding="utf-8")


def saved(f):
    """The summary of a chunks file if it was made by this version, else None."""
    for out in OUT.rglob(f"{filing_id(f)}.json"):
        try:
            s = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return s if s.get("schema") == SCHEMA_VERSION else None
    return None


def cmd_page(_):
    found = [json.loads(f.read_text(encoding="utf-8")) for f in OUT.rglob("*.json")]
    found = sorted((s for s in found if s.get("schema") == SCHEMA_VERSION), key=lambda s: s["created"], reverse=True)[:30]
    if not found:
        raise SystemExit("No summary of this version yet. First:  python STAGE_1/summarize.py test")
    out = OUT / "summaries.html"
    make_page(sorted(found, key=lambda s: (s["company"], str(s["fiscal_year"]))), out)
    print(f"Page with the newest {len(found)}: {out}")
    webbrowser.open(out.as_uri())


def make_llm(clients, chain, log=lambda *a: None, patience=0, stop=None):
    """patience: how many minutes to wait when the internet or the only model with credits is away for a moment."""
    import answer as A
    stop = stop or threading.Event()

    def llm(prompt, system):
        for left in range(patience, -1, -1):
            try:
                model, text = chain.generate(clients, prompt, system=system, log=log)
                return model, text, A.LAST_CALL.get("tokens")
            except (A.DailyQuota, A.NetworkDown):
                if not left or chain.current() is None or stop.wait(60):
                    raise
    return llm


def cmd_plan(_):
    files = chunk_files()
    if not files:
        raise SystemExit(f"No *_chunks.json under {CHUNKS}")
    done = sum(1 for f in files if saved(f))
    chars, calls = 0, len(files)                                  # one short call per filing: the sentences without amounts
    for f in files:
        parts, _ = passages(f)
        n = 0
        for part, items in parts.items():
            for piece in pieces(items, BUDGET[part]):
                chars += sum(len(t) for _, _, t in piece) + 1500
                n += 1
        calls += n + (1 if n > 1 else 0)
        chars += 12_000 if n > 1 else 0                        # merge prompt
    tok_in, tok_out = chars / 4, calls * 900
    usd = tok_in / 1e6 * USD_PER_M["input"] + tok_out / 1e6 * USD_PER_M["output"]
    print(f"{len(files)} filings ({done} already done by this version), about {calls:,} model calls")
    print(f"about {tok_in / 1e6:.1f}M input + {tok_out / 1e6:.1f}M output tokens -> about ${usd:.2f} "
          f"at ${USD_PER_M['input']}/${USD_PER_M['output']} per million (OpenRouter gpt-oss-120b)")


def cmd_one(a):
    path = find_filing(a.company, a.year)
    if not path:
        raise SystemExit(f"No chunks file for {a.company} {a.year}")
    clients, chain = default_chain()
    usage = Usage()
    t0 = time.time()
    print(f"models in order: {', '.join(chain.models)}")
    out, result = summarize_filing(path, make_llm(clients, chain, log=print), usage, sec=load_sec())
    print_summary(result)
    for title, key in (("not carried by the cited passages, or against the SEC table", "removed_points"),
                       ("dollar amounts and percentages; the unit or the period cannot be trusted", "removed_amounts")):
        if result.get(key):
            print(f"\n  REMOVED ({title}):")
            for w in result[key]:
                print(f"    - {w}")
    print(f"\n-> {out}\n{usage.calls} calls, {time.time() - t0:.0f} s, about ${usage.dollars():.3f} "
          f"if paid ({', '.join(sorted(usage.models))})")


# the first summaries of these had the mistakes that version 2 is for; Darden is one of the ten practice filings
TEST = [("3M", 2018), ("3M", 2019), ("Adobe", 2022), ("Amazon", 2019), ("Darden", 2017)]


def cmd_test(a):
    files = [f for f in (find_filing(c, y) for c, y in TEST) if f]
    make_all(files, a.parallel, a.max_usd)
    cmd_page(a)


def cmd_run(a):
    files = chunk_files()
    if a.company:
        want = re.sub(r"[^a-z0-9]", "", a.company.lower())
        files = [f for f in files if want in re.sub(r"[^a-z0-9]", "", filing_id(f).lower())]
    todo = [f for f in files if not saved(f)]
    make_all(todo[:a.limit] if a.limit else todo, a.parallel, a.max_usd)


def make_all(todo, parallel, max_usd):
    """Several filings at a time. Stops by itself at max_usd or when every model is at its limit; what is saved stays saved."""
    print(f"{len(todo)} filings to summarise, {parallel} at a time; stops at ${max_usd:g}")
    if not todo:
        return
    clients, chain = default_chain()
    stop = threading.Event()
    llm, usage, sec = make_llm(clients, chain, patience=15, stop=stop), Usage(), load_sec()
    if not sec:
        print("facts.db was not found: rose / fell is not compared with the SEC table")
    failed, t0, n, why = [], time.time(), 0, ""
    pool = cf.ThreadPoolExecutor(parallel)
    jobs = {pool.submit(summarize_filing, f, llm, usage, OUT, sec): filing_id(f) for f in todo}
    try:
        while jobs and not why:
            done, _ = cf.wait(jobs, timeout=1, return_when=cf.FIRST_COMPLETED)     # 1 s: Windows sees Ctrl+C only between two waits
            for job in done:
                name, n = jobs.pop(job), n + 1
                try:
                    _, res = job.result()
                    left = (time.time() - t0) / n * (len(todo) - n) / 60
                    print(f"[{n}/{len(todo)}] {name:<45} {len(res['removed_points']) + len(res['removed_amounts']):2d} taken out   "
                          f"about ${usage.dollars():.2f}, {left:.0f} min left", flush=True)
                except Exception as e:                            # noqa: BLE001  one bad filing must not stop the run
                    failed.append(name)
                    print(f"[{n}/{len(todo)}] {name:<45} FAILED: {type(e).__name__} {str(e)[:120]}", flush=True)
                    if chain.current() is None:
                        why = "All models are at their limit (or out of credits)"
                    elif type(e).__name__ == "NetworkDown":
                        why = "No internet connection for 15 minutes"
            if usage.dollars() > max_usd:
                why = f"The limit of ${max_usd:g} is reached"
    except KeyboardInterrupt:
        why = "Stopped by you"
    if why:
        stop.set()
        print(f"{why}. The filings in work are finished first; the same command goes on later.", flush=True)
    pool.shutdown(wait=True, cancel_futures=True)
    print(f"\n{usage.calls} calls, {(time.time() - t0) / 60:.1f} min, about ${usage.dollars():.2f}; failed: {', '.join(failed) or 'none'}")


def cmd_show(a):
    s = load_summary(a.company, a.year)
    if not s:
        raise SystemExit(f"No summary for {a.company} {a.year}")
    print_summary(s)


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="One structured summary per 10-K")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan")
    sub.add_parser("page")
    for name in ("one", "show"):
        p = sub.add_parser(name)
        p.add_argument("company")
        p.add_argument("year", type=int)
    for name in ("run", "test"):
        p = sub.add_parser(name)
        p.add_argument("--parallel", type=int, default=6)
        p.add_argument("--max-usd", type=float, default=5)
        if name == "run":
            p.add_argument("--limit", type=int)
            p.add_argument("--company")
    a = ap.parse_args()
    {"plan": cmd_plan, "test": cmd_test, "page": cmd_page, "one": cmd_one, "run": cmd_run, "show": cmd_show}[a.cmd](a)


if __name__ == "__main__":
    main()
