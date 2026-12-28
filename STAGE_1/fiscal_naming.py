"""
fiscal_naming.py  -  how does each company NAME its fiscal years? Read from the company's own words, not guessed.

The one year rule (year_audit.py) labels every filing with the year its fiscal year ends: Target_2021 is the year
ended January 30, 2021. A few retailers name that year by the year it STARTS ("fiscal 2020"), and their text and
income statements say "2020". Answers must translate, so the system has to know who does this.

The SEC's own year field ("fy") was tried first and was wrong for TJX (28 Dec 2026): TJX calls the year ended
February 2, 2019 "fiscal 2019", yet the SEC data said 2018. So this reads the filings, only sentences that DEFINE
a fiscal year by its end date:
    "Fiscal 2019 ended February 1, 2020"                       "The 2020 fiscal year ... ended on January 29, 2021"
    'fiscal years ended February 2, 2020 ("fiscal 2019")'      "Fiscal 2019 and 2018 ended February 1, 2020, and
                                                                February 2, 2019, respectively"
Name = rule year - 1 is a vote for "named by its start", name = rule year a vote for "named by its end".

The first run (28 Dec 2026) also marked Electronic Arts, TransDigm, Woodward and Global Payments, which name their
years by the end. Hence:
  - a vote's date must be the company's year end (within 12 days of the cover's month and day), and nothing
    between the name and "ended" may bring in another period ("fiscal 2016 ... three months ended ...");
  - in a "respectively" list the years and the year-end dates must be two lists of the same length, in the same
    order, with the dates right after "ended";
  - START needs 3 votes from 2 filings or more and 3 times as many as the other way, and only where a fiscal year
    spans two calendar years (a year that ends near 31 December starts in the same year: nothing to translate).
The report prints each START company's own sentences, so every verdict can be checked by reading them.

    python STAGE_1/fiscal_naming.py build      -> facts.db tables fiscal_naming and fiscal_year_end; prints the report
    python STAGE_1/fiscal_naming.py show       -> the report only

fiscal_naming(company, start_named, start_votes, end_votes, start_files, example, evidence)
fiscal_year_end(company, year, end_date)        the cover's "for the fiscal year ended ..." (year_audit.py)
answer.py reads these tables to tell the model how a passage names its years.
"""
import argparse
import json
import re
import sqlite3
from collections import defaultdict
from datetime import date
from pathlib import Path

import year_audit as Y

HERE = Path(__file__).resolve().parent
DB = HERE / "facts.db"
_D = Y.MONTHS + r"\.?\s+\d{1,2}\s*,?\s*\d{4}"
DATE = "(" + _D + ")"
DATE_ANY = re.compile(_D, re.I)
# words that bring in another period between a year's name and "ended"; another year there makes it a list, and
# lists are read only as RESPECTIVELY below, which checks that years and dates run in the same order
OTHER = r"fiscal|quarter|months|weeks\s+ended|compared|versus|than|through|since|from|prior|previous|preceding|" \
        r"last|respectively|(?:19|20)\d\d"
GAP = r"(?:(?!" + OTHER + r"|period)[^.;]){0,60}?"
GAP_PERIOD_OK = r"(?:(?!" + OTHER + r")[^.;]){0,60}?"   # "The 2020 fiscal year was a 52-week accounting period that"
ENDED = r"\b(?:ended|ending)\s+(?:on\s+)?"
NAME_THEN_DATE = re.compile(r"\bfiscal\s+(?:year\s+)?(20\d\d)\b" + GAP + ENDED + DATE, re.I)
YEAR_FISCAL_THEN_DATE = re.compile(r"\b(20\d\d)\s+fiscal\s+year\b" + GAP_PERIOD_OK + ENDED + DATE, re.I)
DATE_THEN_NAME = re.compile(DATE + r"\s*\(\s*[\"“”']?\s*fiscal\s+(?:year\s+)?(20\d\d)\b", re.I)
YLIST = r"20\d\d(?:\s*,\s*20\d\d)*\s*,?\s*and\s+20\d\d"
DLIST = _D + r"(?:\s*,\s*" + _D + r")*\s*,?\s*and\s+" + _D
RESPECTIVELY = re.compile(r"\b(" + YLIST + r")\b(?:(?!quarter|months|respectively)[^.;]){0,120}?" + ENDED +
                          r"(" + DLIST + r")\s*,?\s*respectively", re.I)
NEAR_DAYS = 12          # a vote counts only if its date is a year end: within 12 days of the cover's month and day
MIN_VOTES, MIN_FILES, RATIO = 3, 2, 3


def _snip(t, a, b):
    return t[max(0, a - 50):b + 30].strip()


def votes_with_context(text):
    """[(name, end date, the words)] for each sentence that names a fiscal year together with its end date."""
    t = " ".join(str(text).split())
    out = []
    for rx, name_first in ((NAME_THEN_DATE, True), (YEAR_FISCAL_THEN_DATE, True), (DATE_THEN_NAME, False)):
        for m in rx.finditer(t):
            n, d = (m.group(1), m.group(2)) if name_first else (m.group(2), m.group(1))
            out.append((int(n), Y.parse_date(d), _snip(t, m.start(), m.end())))
    for m in RESPECTIVELY.finditer(t):
        if not re.search(r"\bfiscal\b", t[max(0, m.start() - 80):m.end()], re.I):
            continue
        names = [int(n) for n in re.findall(r"20\d\d", m.group(1))]
        dates = [Y.parse_date(d) for d in DATE_ANY.findall(m.group(2))]
        if len(names) != len(dates) or None in dates:
            continue
        if sorted(names) != names and sorted(names, reverse=True) != names:
            continue
        if (names == sorted(names)) != (dates == sorted(dates)):       # the two lists run the same way
            continue
        out += [(n, d, _snip(t, m.start(), m.end())) for n, d in zip(names, dates)]
    seen, uniq = set(), []
    for n, d, s in out:
        if d and (n, d) not in seen:
            seen.add((n, d))
            uniq.append((n, d, s))
    return uniq


def votes_in(text):
    """[(name, end date)] stated together in a passage."""
    return [(n, d) for n, d, _ in votes_with_context(text)]


def near_year_end(d, cover):
    """Is date d within NEAR_DAYS of the cover's year-end month and day (any year)?"""
    a, b = date(2000, d.month, d.day), date(2000, cover.month, cover.day)
    gap = abs((a - b).days)
    return min(gap, 366 - gap) <= NEAR_DAYS


def spans_two_years(month_day):
    """'01-30' -> True; '12-31' / '01-02' -> False: a year that ends near 31 December starts in the same year."""
    return not (month_day >= "12-15" or month_day <= "01-10")


def read(chunks_dir=None):
    """-> (naming {company: dict}, ends {(company, year): 'YYYY-MM-DD'})"""
    chunks_dir = Path(chunks_dir or Y.CHUNKS)
    tally = defaultdict(lambda: {"start": 0, "end": 0, "files": set(), "evidence": []})
    ends = {}
    for p in sorted(chunks_dir.rglob("*_chunks.json")):
        chunks = json.load(open(p, encoding="utf-8"))
        if not chunks:
            continue
        comp, fname = chunks[0].get("company", ""), p.name.replace("_chunks.json", "")
        cover = Y.cover_end(chunks)                    # "for the fiscal year ended ..." (as year_audit.py reads it)
        if cover is None:
            pdf = Y.pdf_for(p)
            cover = Y.pdf_cover_end(pdf) if pdf else None
        if cover is None:
            continue
        ends[(comp, Y.fiscal_label(cover))] = cover.isoformat()
        for c in chunks:
            text = c.get("text") or ""
            if c.get("chunk_type") == "table" or "fiscal" not in text.lower():
                continue
            for name, d, words in votes_with_context(text):
                if not near_year_end(d, cover):
                    continue
                diff = Y.fiscal_label(d) - name
                if diff not in (0, 1):
                    continue
                k = "start" if diff == 1 else "end"
                r = tally[comp]
                r[k] += 1
                if k == "start":
                    r["files"].add(fname)
                same = [e for e in r["evidence"] if e["vote"] == k]
                if len(same) < 3 and all(e["file"] != fname for e in same):     # one example per filing
                    r["evidence"].append({"vote": k, "file": fname, "name": name, "ended": d.isoformat(),
                                          "text": words[:260]})
    newest = {}
    for (comp, _), end in sorted(ends.items()):
        newest[comp] = end[5:]
    naming = {}
    for comp, v in tally.items():
        spans = spans_two_years(newest.get(comp, "12-31"))
        start = (spans and v["start"] >= MIN_VOTES and len(v["files"]) >= MIN_FILES
                 and v["start"] >= RATIO * v["end"])
        ex = next((e for e in v["evidence"] if e["vote"] == ("start" if start else "end")), None)
        naming[comp] = {"start": v["start"], "end": v["end"], "start_files": len(v["files"]),
                        "start_named": int(start), "evidence": v["evidence"],
                        "example": f"fiscal {ex['name']} ended {ex['ended']}" if ex else ""}
    return naming, ends


SCHEMA = """
DROP TABLE IF EXISTS fiscal_naming;
DROP TABLE IF EXISTS fiscal_year_end;
CREATE TABLE fiscal_naming(company TEXT PRIMARY KEY, start_named INTEGER, start_votes INTEGER, end_votes INTEGER,
                           start_files INTEGER, example TEXT, evidence TEXT);
CREATE TABLE fiscal_year_end(company TEXT, year INTEGER, end_date TEXT, PRIMARY KEY (company, year));
"""


def write(con, naming, ends):
    con.executescript(SCHEMA)
    con.executemany("INSERT INTO fiscal_naming VALUES (?,?,?,?,?,?,?)",
                    [(c, v["start_named"], v["start"], v["end"], v.get("start_files", 0), v.get("example", ""),
                      json.dumps(v.get("evidence", []), ensure_ascii=False)) for c, v in sorted(naming.items())])
    con.executemany("INSERT INTO fiscal_year_end VALUES (?,?,?)",
                    [(c, y, d) for (c, y), d in sorted(ends.items())])
    con.commit()


def start_named(con):
    """Companies that name a fiscal year by the year it starts (from fiscal_naming), or None if not built."""
    if not con.execute("SELECT name FROM sqlite_master WHERE name='fiscal_naming'").fetchone():
        return None
    return {c for (c,) in con.execute("SELECT company FROM fiscal_naming WHERE start_named = 1")}


def year_ends(con):
    """{(company, year): 'YYYY-MM-DD'} or {} if not built."""
    if not con.execute("SELECT name FROM sqlite_master WHERE name='fiscal_year_end'").fetchone():
        return {}
    return {(c, y): d for c, y, d in con.execute("SELECT company, year, end_date FROM fiscal_year_end")}


def table_evidence(con):
    """{company: (n, m, [examples])}: statement tables whose newest column is the filing's year minus one (n) or
    the filing's year (m). Target's income statement in Target_2020 says "2019" (n); a dated balance sheet says 2020
    (m). Only a cross-check: Dollar General names its years by their start yet dates its tables, so its n stays 0."""
    if not con.execute("SELECT name FROM sqlite_master WHERE name='facts'").fetchone():
        return {}
    ev = defaultdict(lambda: [0, 0, []])
    for comp, year, fname, pages, title, top in con.execute(
            "SELECT t.company, t.year, t.file_name, t.pages, t.title, MAX(f.col_year) FROM facts f "
            "JOIN tables t ON t.id = f.table_id WHERE t.statement = 1 AND f.col_year BETWEEN 1990 AND 2100 "
            "AND f.col_year <= t.year + 1 GROUP BY t.id"):
        if top == year - 1:
            ev[comp][0] += 1
            if len(ev[comp][2]) < 4:
                ev[comp][2].append(f"{fname} p{pages}: {str(title)[:70]} (newest column {top})")
        elif top == year:
            ev[comp][1] += 1
    return {c: tuple(v) for c, v in ev.items()}


def show(con):
    """Every company whose fiscal year spans two calendar years (there, naming a year by its start or by its end
    gives different numbers), with its evidence; the START companies with their own sentences."""
    if start_named(con) is None:
        raise SystemExit("Not built yet:  python STAGE_1/fiscal_naming.py build")
    naming = {c: (s, vs, ve, nf, ex, json.loads(evj or "[]")) for c, s, vs, ve, nf, ex, evj in con.execute(
        "SELECT company, start_named, start_votes, end_votes, start_files, example, evidence FROM fiscal_naming")}
    month_day = {}
    for comp, _, end in con.execute("SELECT company, year, end_date FROM fiscal_year_end ORDER BY year"):
        month_day[comp] = end[5:]                                   # the newest filing's "MM-DD"
    spans = {c: md for c, md in month_day.items() if spans_two_years(md)}
    tables = table_evidence(con)
    named = sorted(c for c, v in naming.items() if v[0])
    print(f"Companies whose fiscal year spans two calendar years: {len(spans)}")
    print(f"Named by the year they START: {len(named)}  {', '.join(named) or '-'}\n")
    print("  sentences: how often the company's own text names a fiscal year together with its end date")
    print("  tables Y-1/Y: statement tables whose newest column is the filing's year minus one / the year\n")
    print(f"  {'company':<26} {'ends':<6} {'start':>5} {'files':>5} {'end':>4} {'tables Y-1/Y':>13}  verdict")
    checks, noisy = [], []
    for c in sorted(spans, key=lambda c: (not naming.get(c, (0,))[0], c)):
        s, vs, ve, nf, ex, evid = naming.get(c, (0, 0, 0, 0, "", []))
        n, m, _ = tables.get(c, (0, 0, []))
        verdict = "START" if s else ("end" if ve else "no evidence")
        if not s and vs:
            noisy.append(c)
        if not s and n > m:
            checks.append(c)
            verdict += " CHECK"
        print(f"  {c:<26} {spans[c]:<6} {vs:>5} {nf:>5} {ve:>4} {f'{n}/{m}':>13}  {verdict}")
    for c in named:
        print(f"\n{c} -- its own words:")
        for e in [e for e in naming[c][5] if e["vote"] == "start"][:2]:
            print(f"  {e['file']}: \"...{e['text']}...\"")
    for c in noisy:
        e = next((e for e in naming[c][5] if e["vote"] == "start"), None)
        if e:
            print(f"\n{c}: {naming[c][1]} sentence(s) read as start-named, not enough for START. One of them:")
            print(f"  {e['file']}: \"...{e['text']}...\"")
    for c in checks:
        print(f"\nCHECK {c}: tables look start-named but the text does not say so. Such tables:")
        for line in tables[c][2]:
            print(f"  {line}")
    skipped = sorted(c for c, v in naming.items() if v[1] and c not in spans)
    if skipped:
        print("\nyear ends near 31 December, start votes ignored:", ", ".join(f"{c} ({naming[c][1]})" for c in skipped))
    if not checks:
        print("\nno contradictions")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["build", "show"])
    ap.add_argument("--db", default=str(DB))
    a = ap.parse_args()
    con = sqlite3.connect(a.db)
    if a.cmd == "build":
        naming, ends = read()
        write(con, naming, ends)
        print(f"fiscal_year_end: {len(ends)} filings\n")
    show(con)


if __name__ == "__main__":
    main()
