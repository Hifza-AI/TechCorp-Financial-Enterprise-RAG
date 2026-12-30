"""
printed_tables.py  -  finds every table number of the PDFs that the parser lost, and gives the model those tables again,
exactly as they are printed on the page.

Why (30 Dec 2026): Domino's 2021, page 36. The parsed table had "2021: 539.9" but not the 2020 column and no total,
because each year has two columns ($ and %). In all 1,100 filings 126,818 of 1,935,733 table numbers (6.6%) were missing
from the passages. In 98% of these rows the row itself is there, so the search finds the table and only its numbers are
incomplete. So nothing is parsed, embedded or indexed again:

  build    reads every PDF page once more, independently of the parser (words and their positions), compares each table
           number with the passages of that page and stores the tables with a missing number in printed_tables.db
  answer   when a passage of such a page is given to the model, the printed table stands below it (answer.build_prompt)

    python STAGE_1/printed_tables.py build                 all filings (reads the PDFs, no model, no cost)
    python STAGE_1/printed_tables.py report                how many numbers were missing, by company
    python STAGE_1/printed_tables.py show --company "Dominos Pizza" --year 2021 --page 36
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "printed_tables.db"
NUM = re.compile(r"^\(?[-\u2013]?\$?\(?(?:\d{1,3}(?:,\d{3})+|\d+)?(?:\.\d+)?\)?%?\)?$")
SIGN = re.compile(r"^(?:[$%()\u2014\u2013\-*\u20ac\u00a3]+|\)%|\(\w\)|N/?[AM]|NM|pts?\.?|bps|x)$", re.I)
IN_TEXT = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+")
CONTENTS = re.compile(r"^\(?(?:item\s+\d|part\s+[iv]+\b|exhibit\b)", re.I)
MAX_LINES, MAX_TABLES = 70, 2


def is_number(t):
    return bool(NUM.match(t) and re.search(r"\d", t))


def digits(t):
    """"$(1,498.4)" -> "1498.4": how a number is compared."""
    return re.sub(r"[^\d.]", "", t).rstrip(".")


def letters(s):
    return re.sub(r"[^a-z]", "", s.lower())


def visual_lines(words, tol=3.0):
    """[(y, [(text, x0, x1), ...])] of a page's words (x0, y0, x1, y1, text, ...), top to bottom and left to right."""
    rows = []
    words = [w for w in words if w[4].strip("\u200b\u200c\u200d\ufeff")]
    for w in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        y = (w[1] + w[3]) / 2
        if rows and abs(rows[-1][0] - y) <= tol:
            rows[-1][1].append((w[4], w[0], w[2]))
        else:
            rows.append((y, [(w[4], w[0], w[2])]))
    return [(y, sorted(r, key=lambda t: t[1])) for y, r in rows]


def row_of(line):
    """(label, [numbers]) when a line is a table row: words, a gap, then only numbers and signs. Else None."""
    i = len(line)
    while i and (is_number(line[i - 1][0]) or SIGN.match(line[i - 1][0])):
        i -= 1
    nums = [t for t in line[i:] if is_number(t[0])]
    label = " ".join(t[0] for t in line[:i])
    if not nums or not i or not re.search(r"[A-Za-z]{3}", label) or line[i][1] - line[i - 1][2] < 6:
        return None                                              # prose that ends in a number has no gap
    if len(nums) == 1 and line[i][1] - line[i - 1][2] < 25:
        return None
    return label, [digits(t[0]) for t in nums]


def is_prose(line):
    return len(line) >= 12 and row_of(line) is None and not any(b[1] - a[2] > 14 for a, b in zip(line, line[1:]))


def tables_on(lines):
    """[(first line, last line)] of the tables of a page: rows that follow each other, with the headings above them."""
    rows = [i for i, (_, l) in enumerate(lines) if row_of(l)]
    groups = []
    for i in rows:
        if groups and not sum(is_prose(l) for _, l in lines[groups[-1][-1] + 1:i]) and lines[i][0] - lines[groups[-1][-1]][0] < 75:
            groups[-1].append(i)
        else:
            groups.append([i])
    out = []
    for g in groups:
        if len(g) < 2:
            continue
        a = g[0]
        while a and g[0] - a < 9 and not is_prose(lines[a - 1][1]) and lines[a][0] - lines[a - 1][0] < 30 \
                and (not out or a - 1 > out[-1][1]):
            a -= 1
        out.append((a, g[-1]))
    return out


def printed(lines):
    """The lines as text with the columns where they stand on the page. Numbers are placed by their right edge."""
    chars = [(x1 - x0) / len(t) for _, l in lines for t, x0, x1 in l if len(t) > 2]
    unit = max(2.5, sorted(chars)[len(chars) // 2] if chars else 4.5)
    left = min(x0 for _, l in lines for _, x0, _ in l)
    rows = []
    for _, l in lines:
        s, end = "", None
        for t, x0, x1 in l:
            at = round((x1 - left) / unit) - len(t) if is_number(t) else round((x0 - left) / unit)
            near = end is not None and x0 - end <= 1.6 * unit                      # the next word of the same phrase
            s += (" " if near else " " * max(0 if end is None else 2, at - len(s))) + t
            end = x1
        rows.append(s)
    width = max(map(len, rows))
    rows = [r.ljust(width) for r in rows]
    empty = [all(r[k] == " " for r in rows) for k in range(width)]                 # wide gaps cost tokens and say nothing
    keep = [k for k in range(width) if not (empty[k] and k > 2 and all(empty[k - 3:k]))]
    return "\n".join("".join(r[k] for k in keep).rstrip() for r in rows)


def incomplete_tables(words, passages):
    """(tables with a number that no passage of the page has, numbers on the page, missing numbers)."""
    lines = visual_lines(words)
    have = {digits(x) for t in passages for x in IN_TEXT.findall(t)}
    out, total, lost = [], 0, 0
    for a, b in tables_on(lines):
        rows = [r for r in (row_of(l) for _, l in lines[a:b + 1]) if r]
        nums = [n for _, ns in rows for n in ns]
        miss = [n for n in nums if n not in have]
        if sum(bool(CONTENTS.match(r[0])) for r in rows) >= 0.4 * len(rows):          # the table of contents
            continue
        total, lost = total + len(nums), lost + len(miss)
        if miss:
            out.append({"text": printed(lines[a:b + 1][:MAX_LINES]), "labels": [letters(r[0]) for r in rows], "missing": len(miss),
                        "lost": [(letters(l), [n for n in ns if n not in have]) for l, ns in rows if set(ns) - have]})
    return out, total, lost


# ---------- build ----------

def one_filing(job):
    pdf, chunk_file = job
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf
    chunks = json.loads(Path(chunk_file).read_text(encoding="utf-8"))
    by_page = defaultdict(list)
    for c in chunks:
        for p in c.get("page_numbers") or []:
            by_page[int(p)].append(c.get("text") or "")
    company, year = (chunks[0].get("company"), int(chunks[0].get("year") or 0)) if chunks else (None, 0)
    tables, total, lost, gaps = [], 0, 0, []
    with pymupdf.open(pdf) as doc:
        for n, page in enumerate(doc, 1):
            if n not in by_page:                                  # left out on purpose: cover, exhibits
                continue
            found, t, m = incomplete_tables(page.get_text("words"), by_page[n])
            total, lost = total + t, lost + m
            tables += [(company, year, n, x["text"], json.dumps(x["labels"]), x["missing"]) for x in found]
            gaps += [(n, label, nums) for x in found for label, nums in x["lost"]]
    return company, year, total, lost, given_back(gaps, tables, chunks), tables


def given_back(gaps, tables, chunks):
    """How many of the lost numbers the model now gets: for each lost number of a row, the passages of that page with
    that row are looked at together with the printed tables that would stand below them in the prompt."""
    by_page, passages = defaultdict(list), defaultdict(list)
    for _, _, p, text, labels, _ in tables:
        by_page[p].append((p, text, labels))
    for c in chunks:
        for p in {int(p) for p in c.get("page_numbers") or []} if tables else ():
            passages[p].append(c)
    read, back = {}, 0
    for p, label, nums in gaps:
        best = 0
        for c in passages[p]:
            if label[:40] not in letters(c.get("text") or ""):
                continue
            if id(c) not in read:
                text = c.get("text") or ""
                extra = pick(text, [t for q in dict.fromkeys(int(q) for q in c["page_numbers"]) for t in by_page[q]])
                read[id(c)] = {digits(x) for t in (text, *(t for _, t in extra)) for x in IN_TEXT.findall(t)}
            best = max(best, sum(n in read[id(c)] for n in nums))
        back += best
    return back


def jobs(chunks_dir, pdf_dir):
    out, without = [], []
    for c in sorted(Path(chunks_dir).rglob("*_chunks.json")):
        name = c.name.replace("_chunks.json", ".pdf")
        pdf = Path(pdf_dir) / c.parent.name / name
        (out if pdf.exists() else without).append((str(pdf), str(c)))
    return out, without


def build(chunks_dir, pdf_dir, db, workers):
    todo, without = jobs(chunks_dir, pdf_dir)
    if not todo:
        raise SystemExit(f"No PDFs found in {pdf_dir} for the files in {chunks_dir}")
    print(f"{len(todo)} filings, {workers} at a time" + (f"; {len(without)} without a PDF are left out" if without else ""), flush=True)
    new, t0 = Path(str(db) + ".new"), time.time()
    new.unlink(missing_ok=True)
    con = sqlite3.connect(new)
    con.executescript("CREATE TABLE tables (company TEXT, year INT, page INT, text TEXT, labels TEXT, missing INT);"
                      "CREATE TABLE filings (company TEXT, year INT, numbers INT, missing INT, given INT);")
    with ProcessPoolExecutor(workers) as pool:
        for i, (company, year, total, lost, back, tables) in enumerate(pool.map(one_filing, todo, chunksize=2), 1):
            con.execute("INSERT INTO filings VALUES (?,?,?,?,?)", (company, year, total, lost, back))
            con.executemany("INSERT INTO tables VALUES (?,?,?,?,?,?)", tables)
            if i % 50 == 0 or i == len(todo):
                print(f"  {i}/{len(todo)}   {time.time() - t0:.0f} s", flush=True)
    con.execute("CREATE INDEX at ON tables (company, year, page)")
    con.commit()
    con.close()
    os.replace(new, db)


def report(db):
    con = sqlite3.connect(db)
    if "given" not in [r[1] for r in con.execute("PRAGMA table_info(filings)")]:
        raise SystemExit("printed_tables.db is from an older version. Run:  python STAGE_1/printed_tables.py build")
    n, numbers, lost, back = con.execute("SELECT COUNT(*), SUM(numbers), SUM(missing), SUM(given) FROM filings").fetchone()
    tables, pages = con.execute("SELECT COUNT(*), COUNT(DISTINCT company || year || '-' || page) FROM tables").fetchone()
    print(f"\n{n} filings, {numbers:,} numbers in table rows of the PDFs")
    print(f"  in the parsed passages      {numbers - lost:>10,}   {100 * (numbers - lost) / numbers:.1f}%")
    print(f"  missing there               {lost:>10,}   {100 * lost / numbers:.1f}%")
    print(f"\n{tables:,} tables on {pages:,} pages are now given to the model as printed:")
    print(f"  given back                  {back:>10,}   {100 * back / max(1, lost):.1f}% of the missing numbers")
    print(f"  STILL MISSING               {lost - back:>10,}   {100 * (lost - back) / numbers:.2f}% of all numbers")
    print("\nCompanies with the most numbers still missing     before      now")
    for c, a, b, g in con.execute("SELECT company, SUM(numbers), SUM(missing), SUM(given) FROM filings GROUP BY company "
                                  "ORDER BY 1.0 * SUM(missing - given) / SUM(numbers) DESC LIMIT 15"):
        print(f"  {c:<46}{100 * b / a:>6.1f}%  {100 * (b - g) / a:>6.2f}%")
    con.close()


# ---------- for the answer ----------

_CON = {}


def _open(db):
    if str(db) not in _CON:
        _CON[str(db)] = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True, check_same_thread=False) if Path(db).exists() else None
    return _CON[str(db)]


def for_passage(company, year, pages, text, db=None):
    """The printed tables that belong to a passage and hold a number the passage lacks: [(page, table)], at most two."""
    con = _open(db or DB)
    if con is None or not str(year).isdigit():
        return []
    return pick(text, [(int(p), *row) for p in dict.fromkeys(pages or []) for row in con.execute(
        "SELECT text, labels FROM tables WHERE company = ? AND year = ? AND page = ?", (company, int(year), int(p)))])


def pick(text, tables):
    """Of the tables [(page, table, labels)] those that this passage is part of and that hold a number it lacks."""
    mine, have, out = letters(text), {digits(x) for x in IN_TEXT.findall(text)}, []
    for p, table, labels in tables:
        known = [x for x in json.loads(labels) if len(x) >= 5]
        same = sum(x in mine for x in known)
        if same and same >= min(3, 0.3 * len(known)) and any(digits(x) not in have for x in IN_TEXT.findall(table)):
            out.append((same, p, table))
    out.sort(key=lambda x: -x[0])
    return [(p, t) for _, p, t in out[:MAX_TABLES]]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["build", "report", "show"])
    ap.add_argument("--chunks", default=str(HERE / "chunks"))
    ap.add_argument("--pdfs", default=str(HERE / "data" / "pdfs"))
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--workers", type=int, default=max(1, min(8, (os.cpu_count() or 2) - 2)))
    ap.add_argument("--company")
    ap.add_argument("--year", type=int)
    ap.add_argument("--page", type=int)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if a.command == "build":
        build(a.chunks, a.pdfs, a.db, a.workers)
    if a.command in ("build", "report"):
        report(a.db)
    if a.command == "show":
        for page, table in sqlite3.connect(a.db).execute(
                "SELECT page, text FROM tables WHERE company = ? AND year = ? AND (? IS NULL OR page = ?)", (a.company, a.year, a.page, a.page)):
            print(f"\n--- page {page}\n{table}")


if __name__ == "__main__":
    main()
