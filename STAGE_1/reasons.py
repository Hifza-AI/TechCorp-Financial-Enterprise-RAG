"""
reasons.py  -  the library of reasons: every sentence of a 10-K in which management itself says why a result moved.

Why (30 Dec 2026). "Why did profit fall?" was the weakest kind of answer. Summaries written by a model were tried first and
invented reasons (known_limitations.md, D7): in 81 filings the management discussion explains revenue 74 times, but net
income only 13 times, so the model joined a fall with whatever stood near it. The filings do give the reasons, line by line:
"This decrease in Gross profit margin was due to significantly higher raw and packaging material costs (420 bps), partially
offset by cost savings (260 bps)". This file collects these sentences as they stand. No model takes part, so nothing can be
invented, nothing costs money, and each sentence keeps its page.

A sentence is kept when it names a result (revenue, cost, expense, operating income, interest and other, tax, net income, cash
flow), says that it moved, and says why. "The increase was due to ..." takes its result from the sentence before it or from
the heading. Left out: a comparison of two earlier years, a single quarter, and definitions. Of 60 sentences drawn at random
from 81 filings 57 were real reasons (30 Dec 2026).

STATUS: the library only. The answers do not use it yet.

Output: STAGE_1/reasons.db  (not in git; made from the passages in STAGE_1/chunks in a few minutes)

    python STAGE_1/reasons.py build                       all filings
    python STAGE_1/reasons.py report                      how many filings have a reason for each result, and which have none
    python STAGE_1/reasons.py show "Colgate" 2025         the reasons of one filing
    python STAGE_1/reasons.py show "Colgate" 2025 tax     only for one result
"""
import argparse
import collections
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import details as D                                         # noqa: E402
import summarize as SM                                      # noqa: E402

DB = HERE / "reasons.db"

_HOW = r"(?:primarily |principally |mainly |largely |mostly |partly |partially |in part |in large part |also |both )?"
CAUSE = re.compile(rf"\b(?:due {_HOW}to|driven {_HOW}by|(?:as a )?result(?:ed|ing|s)? {_HOW}(?:of|from)|attribut(?:able|ed) {_HOW}to|because of|because|"
                   rf"reflect(?:s|ed|ing)|led {_HOW}by|primarily from|owing to|caused {_HOW}by|benefit(?:t?ed|t?ing) {_HOW}from|impacted {_HOW}by|affected {_HOW}by|"
                   rf"offset {_HOW}by)\b", re.I)
UP = re.compile(r"\b(?:increas\w+|grew|growth|rose|higher|improv\w+|up|expan(?:ded|sion)|gain(?:ed|s)?)\b", re.I)
DOWN = re.compile(r"\b(?:decreas\w+|declin\w+|fell|lower|reduc\w+|down|contract(?:ed|ion)|drop\w*|loss(?:es)?)\b", re.I)
# the results; the one that a sentence names first is the one it is about
LINES = [(name, re.compile(rf"\b(?:{p})\b", re.I)) for name, p in (
    ("net income", r"net (?:income|earnings|loss)|(?:diluted |basic )?earnings per (?:diluted )?(?:common )?share|(?:diluted )?eps"),
    ("income before tax", r"(?:income|earnings|profit|loss)(?: \(loss\))?(?: from continuing operations)? before (?:provision for |benefit from )?(?:income )?tax(?:es)?|pre-?tax (?:income|earnings|profit)"),
    ("tax", r"effective (?:income )?tax rates?|(?:provision|benefit) for income taxes|income tax(?:es)?(?: expense| provision| benefit)?|tax (?:rate|expense|provision)"),
    ("interest and other", r"interest (?:expense|income|and other)|other (?:income|expense)s?(?:,? net)?|other \((?:income|expense)\)|non-?operating (?:income|expense)"),
    ("cash flow", r"(?:net )?cash (?:provided|used|generated|flows?)[\w ()]{0,20} operat\w+(?: activities)?|operating cash flows?|free cash flow"),
    ("operating income", r"operating (?:income|profit|earnings|loss|margins?|ratio)|income from operations|(?:segment|business) (?:operating )?(?:profit|income|earnings)|(?:adjusted )?ebit(?:da)?|(?<!gross )profit(?![- ]sharing)"),
    ("cost", r"costs? of (?:goods sold|net sales|sales|net revenues?|revenues?|products?|services|products and services)|gross (?:profit|margins?)"),
    ("expense", r"selling,? (?:general|marketing|and)|sg&a|research(?:,)? (?:and )?(?:product )?development|r&d|(?:[\w-]+,? ){0,3}(?:expenses?|charges)|(?:labor|fuel|depreciation|operating|restructuring) costs?"),
    ("revenue", r"net sales|(?:net |total |organic |operating |passenger |freight )?revenues?|(?:comparable[\w -]{0,20}|same-(?:store|restaurant) )?sales(?!,? (?:price|force|personnel|team|represent\w+|office|commission|tax|(?:and|&) marketing|marketing)\w*\b)"))]
_ASIDE = re.compile(r"^(?:Excluding|Including|Adjusted for|Except for|As a percentage of|Despite)\b[^,]*(?:, (?:as applicable|in (?:both|all) \w+))*,\s", re.I)
# what may stand before the name of a result that is the whole company's: "The increase in total net sales", "Our consolidated ..."
_PLAIN = set("the our this these such in of on for total consolidated net worldwide company company's overall reported gaap a an and increase increases decrease decreases increased "
             "decreased decline declines growth improvement change changes reduction higher lower fiscal year years ended compared to with as percentage percent results from continuing "
             "operations also both diluted basic annual full-year dollars millions million billion was were by".split())
_REFERS = re.compile(r"^(?:The|This|These|Such|Our)\s+(?:\w+\s+)?(?:increases?|decreases?|declines?|improvements?|growth|changes?|reductions?|gains?|loss(?:es)?|results?)\b"
                     r"(?!\s+in\b)", re.I)
_QUARTER = re.compile(r"\b(?:first|second|third|fourth)[- ]quarter\b|\bthree months ended\b|\bquarter ended\b", re.I)
_DEFINES = re.compile(r"\b(?:is defined as|are defined as|we define|is calculated|are calculated|non-gaap (?:financial )?measures?|could|"
                      r"we (?:expect|anticipate|believe|estimate)|is expected|are expected|would (?:have|be|result|increase|decrease)|hypothetical|if|can|(?-i:may)|exposed to|is directly impacted|is based (?:up)?on|is the same as|are included in|our policy|capitaliz\w+|major products|deferred (?:income )?tax (?:assets?|liabilit\w+)|carry-?(?:overs|forwards))\b", re.I)
_YEAR = re.compile(r"\b(20[0-3]\d)\b")
_GENERAL = re.compile(r"\b(?:results? of operations|consolidated|overview|executive summary|summary|highlights|financial (?:performance|results|condition)|management.s discussion|"
                      r"comparison|compared|versus|vs|fiscal|year ended|operating results|income statement|statements? of (?:income|operations|earnings))\b", re.I)


_NOTES = re.compile(r"\bnotes? to (?:the )?(?:consolidated )?financial|\bnotes to consolidated|\bnote\s*\d+\b|significant accounting policies|report of independent", re.I)


def heading(section):
    return str(section).split(" > ")[-1].strip()


def named(text):
    """(the result a text is about, where its name starts): the first one it names, after an opening like "Excluding these items,"."""
    skip = _ASIDE.match(text)
    start = skip.end() if skip else 0
    hits = [(m.end(), i, m.start(), name) for i, (name, rx) in enumerate(LINES) if (m := rx.search(text, start))]
    return (min(hits)[3], min(hits)[2]) if hits else (None, 0)            # by its end: in "income tax expense", tax and expense end together


def line_of(text):
    return named(text)[0]


def is_whole(text):
    """Is it the result of the whole company, not of a segment, a region or a product? "BCA revenues", "In EAME, sales" are not."""
    line, at = named(text)
    skip = _ASIDE.match(text)
    words = re.findall(r"[A-Za-z&'\u2019-]+", text[skip.end() if skip else 0:at].replace("\u2019", "'").lower())
    after = text[at:at + 80]
    return bool(line) and set(words) <= _PLAIN and not re.search(r"\b(?:for|in|at|of) (?:the |our )?(?!20)(?:[A-Z]\w+|[\w ]{1,40}(?:segments?|programs?|business(?:es)?)\b)", after)


def own_year(found, year):
    """The year the filing itself calls "this year": the latest one that they name at least half as
    often as any other (Dollar General 2021 says "2020" 23 times and "2021", its outlook, 9 times)."""
    named = collections.Counter(max(ys) for ys in found if ys)
    near = {y: n for y, n in named.items() if abs(y - year) <= 1}
    return max((y for y, n in near.items() if n >= 0.5 * max(near.values())), default=year)


def direction(head):
    a, b = UP.search(head), DOWN.search(head)
    return "" if not a and not b else "up" if a and (not b or a.start() < b.start()) else "down"


def reasons_of(passages, year):
    """[{line, scope, whole, direction, sentence, before, pages, section}] from [(pages, section, text)] of one management discussion."""
    rows = [(pages, sec, D.sentences(text)) for pages, sec, text in passages]
    this = own_year([[int(y) for y in _YEAR.findall(s)] for _, _, xs in rows for s in xs if CAUSE.search(s)], int(year))
    out, seen = [], set()
    for pages, sec, xs in rows:
        notes = bool(_NOTES.search(sec))
        head_years = [int(y) for y in _YEAR.findall(heading(sec))]
        told, subject, before = max(head_years, default=None), None, ""
        for s in xs:
            ys = [int(y) for y in _YEAR.findall(s)]
            told = max(ys) if ys else told                                    # "2017 compared with 2016 ... The decrease was due to"
            m = CAUSE.search(s)
            said = s[:m.start()] if m else s
            refers = bool(_REFERS.match(s))
            line = (subject if refers and not line_of(said) else line_of(said)) or (line_of(heading(sec)) if m else None)
            moved = direction(said) or (direction(before) if refers else "")
            # Under the notes most hits were accounting rules (7 of 60). But in 10-Ks of PepsiCo, FedEx, RTX and Estee Lauder the whole
            # discussion hangs under "Report of Independent Registered Public Accounting Firm": there a sentence needs a percentage or a year.
            if notes and not re.search(r"\d\s?%|\bpercent\b|\bbasis points\b|\b(?:in|for|during|to|from) (?:fiscal )?20\d\d\b", s + (before if refers else "")):
                m = None
            if m and line and moved and not (told and told < this) and not _QUARTER.search(s) and not _DEFINES.search(said):
                key = re.sub(r"\W+", "", s.lower())
                if key not in seen:
                    seen.add(key)
                    general = bool(_GENERAL.search(heading(sec)) or line_of(heading(sec)))
                    about = said if line_of(said) else before if refers else ""
                    out.append({"line": line, "scope": "" if general else heading(sec), "direction": moved, "sentence": s, "before": before if refers else "",
                                "whole": int(general and (is_whole(about) if about else True)), "pages": pages, "section": str(sec)})
            if not refers:                                       # "The decrease" is about the sentence before it, or a chain of such sentences
                subject = line_of(s) if direction(s) or re.search(r"\bcompared (?:to|with)\b", s) else None
            before = s
    return out


def discussion(path):
    """([(pages, section, text)] of a filing, its company and year). All text is read, not only what stands under "Management's
    Discussion": in 11 of 81 filings that heading was not recognised (Nike 2025: 12 of its passages). Left out are the risk factors, which
    say what could happen and not what did. For the notes to the statements see reasons_of()."""
    chunks = json.loads(Path(path).read_text(encoding="utf-8"))
    out = []
    for c in chunks:
        sec = SM.section_of(c)
        if c.get("chunk_type") == "text" and not SM.QUARTER.search(sec) and not re.search(r"\bitem\s*1a\b", sec, re.I):
            out.append(([int(p) for p in (c.get("page_numbers") or []) if str(p).isdigit()], sec, " \n".join(str(c.get("text", "")).splitlines())))
    return out, {"company": chunks[0].get("company") if chunks else "", "year": chunks[0].get("year") if chunks else 0}


def build(db=DB, files=None, log=print):
    files = files if files is not None else SM.chunk_files()
    if not files:
        raise SystemExit(f"No *_chunks.json under {SM.CHUNKS}")
    t0, half, total = time.time(), Path(str(db) + ".part"), 0
    half.unlink(missing_ok=True)
    con = sqlite3.connect(half)
    con.execute("CREATE TABLE filings (file TEXT PRIMARY KEY, company TEXT, year INTEGER, passages INTEGER, reasons INTEGER)")
    con.execute("CREATE TABLE reasons (company TEXT, year INTEGER, file TEXT, line TEXT, scope TEXT, whole INTEGER, direction TEXT, sentence TEXT, before TEXT, "
                "page INTEGER, pages TEXT, section TEXT)")
    for i, f in enumerate(files, 1):
        text, meta = discussion(f)
        company, year, name = str(meta["company"]), int(meta["year"]), SM.filing_id(f)
        rows = reasons_of(text, year)
        con.executemany("INSERT INTO reasons VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [
            (company, year, name, r["line"], r["scope"], r["whole"], r["direction"], r["sentence"], r["before"], min(r["pages"], default=None),
             ",".join(map(str, r["pages"])), r["section"]) for r in rows])
        con.execute("INSERT OR REPLACE INTO filings VALUES (?,?,?,?,?)", (name, company, year, len(text), len(rows)))
        total += len(rows)
        if i % 100 == 0 or i == len(files):
            log(f"{i}/{len(files)} filings, {total:,} reasons, {time.time() - t0:.0f} s")
    con.execute("CREATE INDEX ix_reasons ON reasons(company, year, line)")
    con.commit()
    con.close()
    half.replace(db)
    return total


def report(db=DB, log=print):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    n, total = con.execute("SELECT COUNT(*), SUM(reasons) FROM filings").fetchone()
    log(f"{n:,} filings, {total:,} reasons, about {total / max(n, 1):.0f} in each")
    for name, _ in LINES:
        rows, files = con.execute("SELECT COUNT(*), COUNT(DISTINCT file) FROM reasons WHERE line = ?", (name,)).fetchone()
        log(f"   {name:<20} {rows:7,} reasons in {files:5,} filings ({files / max(n, 1):.0%})")
    few = con.execute("SELECT file, passages, reasons FROM filings WHERE reasons < 5 ORDER BY reasons, file").fetchall()
    log(f"filings with fewer than 5 reasons: {len(few)}")
    for f, p, r in few[:40]:
        log(f"   {f:<50} {r} reasons from {p} passages")
    con.close()


def find(con, company, year, line=None):
    want = re.sub(r"[^a-z0-9]", "", company.lower())
    names = [c for (c,) in con.execute("SELECT DISTINCT company FROM reasons") if want in re.sub(r"[^a-z0-9]", "", c.lower())]
    if not names:
        return []
    cur = con.execute("SELECT * FROM reasons WHERE company = ? AND year = ?" + (" AND line = ?" if line else "") + " ORDER BY whole DESC, rowid",
                      [min(names, key=len), year] + ([line] if line else []))
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def show(company, year, line=None, db=DB, log=print):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = find(con, company, year, line)
    con.close()
    log(f"{rows[0]['company'] if rows else company} {year}: {len(rows)} reasons")
    for name, _ in LINES:
        mine = [r for r in rows if r["line"] == name]
        if mine:
            log(f"\n{name.upper()}")
        for r in mine:
            log(f"  - p. {r['page']} {r['direction']:<4} {'[' + r['scope'] + '] ' if r['scope'] else ''}{r['before'] + ' ' if r['before'] else ''}{r['sentence']}")


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="Management's own reasons, sentence by sentence")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build")
    sub.add_parser("report")
    p = sub.add_parser("show")
    p.add_argument("company")
    p.add_argument("year", type=int)
    p.add_argument("line", nargs="?")
    a = ap.parse_args()
    if a.cmd == "build":
        build()
        report()
    elif not DB.exists():
        raise SystemExit("First:  python STAGE_1/reasons.py build")
    elif a.cmd == "report":
        report()
    else:
        show(a.company, a.year, a.line)


if __name__ == "__main__":
    main()
