"""
summarize.py  -  reads each 10-K ONCE (offline) and writes a structured summary of it: what the company does, what
happened that year and why, big events, where the money went, the main risks (and which are new), what management
expects, and the competition. This is the system's "understanding" of every filing; the agent uses it to explain
WHY numbers moved, and to describe a company in its own words.

Rules the summaries follow:
  * Only from the filing's own text (Item 1 Business, Item 1A Risk Factors, Item 3 Legal, Item 7 MD&A).
  * No financial totals: revenue / profit / cash come from the SEC-checked financials table, never from a summary.
    Percentages or amounts appear only when they explain a cause ("sales rose 12% on data-center demand").
  * Every point cites the passages it came from, so each point carries its PAGE numbers.
  * Python compares every point with the passages it cites: a point without a passage, with a figure that they do not have, or
    mostly in words that they do not use is taken out and kept in "removed_points" (30 Dec 2026).
  * Validated with Pydantic; a broken reply is retried once, then the filing is skipped (and reported).

Output: STAGE_1/summaries/<company>/<file>.json  (one per filing; existing ones are skipped, so a run can resume)

Commands (repo root):
    python STAGE_1/summarize.py plan                         how many filings, tokens and dollars (no model call)
    python STAGE_1/summarize.py one Woodward 2025            one filing, printed (a test before the big run)
    python STAGE_1/summarize.py run --limit 5                the next 5 filings without a summary
    python STAGE_1/summarize.py run --company Boeing         all years of one company, oldest first
    python STAGE_1/summarize.py show Woodward 2025           print a saved summary
    python STAGE_1/summarize.py page                         all saved summaries (at most 30) as one page in the browser

Models: SUMMARY_MODELS in .env, e.g.  SUMMARY_MODELS=or:openai/gpt-oss-120b,groq:openai/gpt-oss-120b
(default: OpenRouter first if OPENROUTER_API_KEY is set, then the free Groq / Gemini models).
"""
import argparse
import html
import json
import os
import re
import sys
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
SCHEMA_VERSION = 1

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
    for cid, part, _, pages, text, _ in rows:
        if part:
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
copied amount can be 1,000 times off. Dollar figures come from the SEC-checked table instead. Explain with
percentages ("sales rose 14%") or words (rose, fell, doubled, halved). Write short, plain English sentences. Reply with JSON only."""

FIELDS = """  "business": what the company does, main products / services, customers, markets (3-6 points)
  "segments": [{"name": ..., "note": what it does and how it did this year, "c": [...]}]
  "year_story": what happened this year and WHY: drivers of sales, costs and profit (3-8 points)
  "events": acquisitions, divestitures, layoffs, restructuring, big lawsuits, new products (0-6 points)
  "capital": buybacks, dividends, debt raised or repaid, big investments (0-5 points)
  "risks": the most important risks, most important first (3-8 points)
  "outlook": what management expects or plans (0-5 points)
  "competition": who it competes with and on what (0-3 points)
Each point: {"text": "...", "c": [passage ids]}. Leave a list empty if the passages say nothing about it."""


def piece_prompt(company, year, part, text):
    return f"""Company: {company}, 10-K for fiscal year {year}. Part of the report: {part}.

Passages:
{text}

Summarise these passages into JSON with any of these keys that the passages cover:
{FIELDS}"""


def merge_prompt(company, year, partial, prior_risks):
    prior = ("\nLast year's risks were:\n" + "\n".join(f"- {r}" for r in prior_risks) +
             "\nStart a risk's text with \"NEW: \" if it is not in last year's list.") if prior_risks else ""
    return f"""Company: {company}, 10-K for fiscal year {year}.

Below are partial summaries of different parts of this report (JSON). Merge them into ONE summary: remove
repeats, keep the most important points, keep every point's passage ids.{prior}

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
    chain.max_tokens, chain.timeout = 4000, 120
    return clients, chain


class Usage:
    def __init__(self):
        self.calls, self.chars_in, self.chars_out, self.models = 0, 0, 0, set()
        self.last = ("", "")                         # (model, text) of the last reply, to explain a failure

    def add(self, model, prompt, text):
        self.calls += 1
        self.chars_in += len(prompt) + len(SYSTEM)
        self.chars_out += len(text or "")
        self.models.add(model)
        self.last = (model, text or "")

    def dollars(self):
        return (self.chars_in / 4 / 1e6) * USD_PER_M["input"] + (self.chars_out / 4 / 1e6) * USD_PER_M["output"]


def ask(llm, prompt, usage, tries=2):
    """llm(prompt, system) -> (model, text). A reply that is not valid JSON is retried once."""
    for _ in range(tries):
        model, text = llm(prompt, SYSTEM)
        usage.add(model, prompt, text)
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
DOLLAR = re.compile(r"\$\s?\d")
CLAUSE = re.compile(r"(?<=[.;])\s+")


def strip_amounts(text):
    """(text without the sentences / clauses that carry a dollar amount, removed parts)."""
    keep, gone = [], []
    for part in CLAUSE.split(text or ""):
        (gone if DOLLAR.search(part) else keep).append(part)
    out = " ".join(keep).strip()
    if out and out[-1] == ";":
        out = out[:-1] + "."
    if gone and out:
        out = out[0].upper() + out[1:]
    return out, gone


def remove_amounts(result):
    """Takes every dollar amount out of a summary; returns what was removed (kept in the file for review)."""
    removed = []
    for key in Summary.model_fields:
        kept = []
        for p in result.get(key) or []:
            field = "note" if key == "segments" else "text"
            text, gone = strip_amounts(p.get(field, ""))
            removed += [f"{key}: {g}" for g in gone]
            if text or key == "segments":
                p[field] = text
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


def prior_risks(company_dir, year):
    prev = sorted(company_dir.glob(f"*_{int(year) - 1}_*.json")) if str(year).isdigit() else []
    if not prev:
        return []
    try:
        return [r["text"].replace("NEW: ", "") for r in json.load(open(prev[0], encoding="utf-8"))["risks"]][:10]
    except (KeyError, json.JSONDecodeError, OSError):
        return []


def supported(point, text_map):
    """Do the passages a point cites carry it? Same test as for the second part of an answer (details.py)."""
    text = "\n".join(text_map.get(c, "") for c in point.c)
    if not text:
        return False
    said = f"{point.name}. {point.note}" if isinstance(point, Segment) else point.text
    said = re.sub(r"^NEW:\s*", "", said)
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


def summarize_filing(path, llm, usage=None, out_dir=OUT):
    usage = usage or Usage()
    parts, meta = passages(path)
    company, year = meta["company"] or filing_id(path), meta["year"]
    page_map = {cid: pages for items in parts.values() for cid, pages, _ in items}
    text_map = {cid: text for items in parts.values() for cid, _, text in items}
    partial, models = [], set()
    for part, items in parts.items():
        for piece in pieces(items, BUDGET[part]):
            model, s = ask(llm, piece_prompt(company, year, part, render(piece)), usage)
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
        model, final = ask(llm, merge_prompt(company, year, partial, prior_risks(company_dir, year)), usage)
        if final is None:
            raise RuntimeError(f"no valid JSON when merging {filing_id(path)}" + failed_reply(usage, path, "merge"))
        models.add(model)
    removed = remove_unsupported(final, text_map)
    result = {"schema": SCHEMA_VERSION, "company": company, "fiscal_year": year, "file": filing_id(path),
              "models": sorted(models), "created": time.strftime("%Y-%m-%d %H:%M"),
              "passages": {p: len(v) for p, v in parts.items()}}
    for key in Summary.model_fields:
        result[key] = pages_of(getattr(final, key), page_map)
    result["removed_amounts"] = remove_amounts(result)
    result["removed_points"] = removed
    company_dir.mkdir(parents=True, exist_ok=True)
    out = company_dir / f"{filing_id(path)}.json"
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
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
            points = "".join(f"<li>{('<b>' + e(p['name']) + '</b>: ' + e(p.get('note'))) if 'name' in p else e(p['text'])} "
                             f"<span>p. {', '.join(map(str, p['pages'])) or '?'}</span></li>" for p in s.get(key) or [])
            parts.append(f"<h3>{title}</h3><ul>{points}</ul>" if points else "")
        gone = [*(s.get("removed_points") or []), *(f"amount: {x}" for x in s.get("removed_amounts") or [])]
        more = f"<details><summary>Taken out by Python ({len(gone)})</summary><ul>{''.join(f'<li>{e(x)}</li>' for x in gone)}</ul></details>" if gone else ""
        body.append(f"<section><h2>{e(s['company'])}, 10-K {e(s['fiscal_year'])}</h2>{''.join(parts)}{more}</section>")
    Path(out).write_text(
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Summaries</title>"
        "<style>:root{--bg:#fbfcfd;--ink:#17222d;--soft:#5a6876;--line:#d5dde4;--a:#0b5cad}@media(prefers-color-scheme:dark){:root{--bg:#12181e;--ink:#e4eaf0;"
        "--soft:#9ba9b6;--line:#2f3b46;--a:#86bdf5}}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.6 'Segoe UI',system-ui,sans-serif}"
        "main{max-width:820px;margin:auto;padding:32px 20px 80px}section{border-top:1px solid var(--line);margin-top:36px;padding-top:12px}h2{font-size:24px;margin:8px 0}"
        "h3{font-size:16px;margin:22px 0 4px;color:var(--a)}ul{margin:0;padding-left:20px}li{margin:6px 0;overflow-wrap:anywhere}span,details{color:var(--soft);font-size:14px}"
        "summary{cursor:pointer;margin-top:18px}</style></head><body><main><h1>Summaries of the filings</h1>"
        f"{''.join(body)}</main></body></html>", encoding="utf-8")


def cmd_page(_):
    files = sorted(OUT.rglob("*.json"))
    if not files:
        raise SystemExit("No summary yet. First:  python STAGE_1/summarize.py one \"Darden Restaurants\" 2017")
    out = OUT / "summaries.html"
    make_page([json.loads(f.read_text(encoding="utf-8")) for f in files[:30]], out)
    print(f"Page: {out}")
    webbrowser.open(out.as_uri())


def make_llm(clients, chain, log=lambda *a: None):
    def llm(prompt, system):
        return chain.generate(clients, prompt, system=system, log=log)
    return llm


def cmd_plan(_):
    files = chunk_files()
    if not files:
        raise SystemExit(f"No *_chunks.json under {CHUNKS}")
    done = sum(1 for f in files if any(OUT.rglob(f"{filing_id(f)}.json")))
    chars, calls = 0, 0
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
    print(f"{len(files)} filings ({done} already summarised), about {calls:,} model calls")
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
    out, result = summarize_filing(path, make_llm(clients, chain, log=print), usage)
    print_summary(result)
    if result.get("removed_points"):
        print("\n  REMOVED (not carried by the cited passages):")
        for w in result["removed_points"]:
            print(f"    - {w}")
    if result.get("removed_amounts"):
        print("\n  REMOVED (dollar amounts; the unit cannot be trusted):")
        for w in result["removed_amounts"]:
            print(f"    - {w}")
    print(f"\n-> {out}\n{usage.calls} calls, {time.time() - t0:.0f} s, about ${usage.dollars():.3f} "
          f"if paid ({', '.join(sorted(usage.models))})")


def cmd_run(a):
    files = chunk_files()
    if a.company:
        want = re.sub(r"[^a-z0-9]", "", a.company.lower())
        files = [f for f in files if want in re.sub(r"[^a-z0-9]", "", filing_id(f).lower())]
    files.sort(key=lambda f: (re.sub(r"_\d{4}_.*", "", filing_id(f)), filing_id(f)))   # company, then year
    todo = [f for f in files if not any(OUT.rglob(f"{filing_id(f)}.json"))]
    if a.limit:
        todo = todo[:a.limit]
    print(f"{len(todo)} filings to summarise")
    clients, chain = default_chain()
    llm, usage, failed = make_llm(clients, chain), Usage(), []
    import answer as A
    for i, f in enumerate(todo, 1):
        t0 = time.time()
        try:
            _, res = summarize_filing(f, llm, usage)
            warn = f"   {len(res['removed_amounts'])} amount(s) removed" if res.get("removed_amounts") else ""
            print(f"[{i}/{len(todo)}] {filing_id(f):<45} {time.time() - t0:5.0f} s   total about ${usage.dollars():.2f}{warn}")
        except A.DailyQuota:
            print("All models are at their limit (or out of credits) -- stopping; run again later to continue.")
            break
        except Exception as e:                                    # noqa: BLE001  one bad filing must not stop the run
            failed.append(filing_id(f))
            print(f"[{i}/{len(todo)}] {filing_id(f):<45} FAILED: {str(e)[:120]}")
    print(f"\n{usage.calls} calls, about ${usage.dollars():.2f} if paid; failed: {', '.join(failed) or 'none'}")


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
    p = sub.add_parser("run")
    p.add_argument("--limit", type=int)
    p.add_argument("--company")
    a = ap.parse_args()
    {"plan": cmd_plan, "page": cmd_page, "one": cmd_one, "run": cmd_run, "show": cmd_show}[a.cmd](a)


if __name__ == "__main__":
    main()
