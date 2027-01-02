"""
check_sources.py  -  does every source of the saved answers really stand in the filing, on the page that we name? No model, no cost.

1. Every passage behind an answer is looked up in the PDF of its 10-K: the page that the answer names must hold its words and figures.
2. Every sentence that says why the net income moved is held against the SEC figures: when the daily business moved the other way, the reason
   cannot be one of the daily business (Delta 2025, found by reading on 2 Jan 2027).

Run (repo root):
    python STAGE_1/check_sources.py            -> STAGE_1/eval/sources_report.txt
"""
import collections
import json
import re
import sqlite3
import sys
from pathlib import Path

try:
    import pymupdf as fitz
except ImportError:
    import fitz

import company_report as C
import pages as P
import retriever as R

HERE = Path(__file__).resolve().parent
DB, ANSWERS, OUT = HERE / "facts.db", HERE / "eval" / "all_answers.json", HERE / "eval" / "sources_report.txt"
OURS = re.compile(r"^(?:The following table shows .*|Columns?: .*|\.\.\.)$")        # lines that our table reader wrote, not the filing
GOOD, PART = 0.85, 0.6


squeeze = P.squeeze


def pieces(text):
    """What must stand on the page: runs of four words of the sentences, and every figure and row name of a table."""
    out = []
    for line in text.split("\n"):
        line = re.sub(r"^\s*\.\.\.|\.\.\.\s*$", "", line).strip()
        if not line or OURS.match(line):
            continue
        if " -- " in line:                                   # "Revenues -- 2025: $89,463, 2024: $66,517"
            name, values = line.split(" -- ", 1)
            out += [squeeze(name)] + [squeeze(v) for v in re.findall(r"\d[\d,]*(?:\.\d+)?", re.sub(r"(?:^|, )[^:,]{1,60}: ", " ", values))]
        else:
            words = line.split()
            out += [squeeze(" ".join(words[i:i + 4])) for i in range(0, max(1, len(words) - 3), 2)]
    return [x for x in out if len(x) > 1]


def share(parts, page):
    return sum(x in page for x in parts) / len(parts) if parts else 1.0


PAGES = {}                                                   # the pages of the filing that is open


def text_of(doc, n):
    if n not in PAGES:
        PAGES[n] = squeeze(doc[n - 1].get_text()) if 1 <= n <= doc.page_count else ""
    return PAGES[n]


def look_up(doc, passage, named):
    """(share on the named pages, best other page, its share). A passage may run on to the next page."""
    parts = pieces(passage)
    here = share(parts, "".join(text_of(doc, n) for n in sorted({m for n in named for m in (n, n + 1)})))
    if here >= GOOD:
        return here, None, 0
    whole = share(parts, "".join(text_of(doc, n) for n in range(1, doc.page_count + 1)))
    if whole >= GOOD and here >= PART:                       # joined from two pages: every piece is in the filing
        return whole, None, 0
    best = max(((share(parts, text_of(doc, n) + text_of(doc, n + 1)), -n) for n in range(1, doc.page_count + 1)), default=(0, 0))
    return here, -best[1], best[0]


def passages(answers):
    """{(company, year, pages, text): [question ids]}, without the lines of our own database ([D1])."""
    out = {}
    for a in answers:
        for s in a.get("sources") or []:
            if str(s["tag"]).startswith("S"):
                out.setdefault((s["company"], int(s["year"]), tuple(s.get("pages") or ()), s["text"]), []).append(a["id"])
    return out


def on_the_page(answers, con, library):
    keys = {R.display_name(c): c for c, in con.execute("SELECT DISTINCT company FROM financials")}
    files = {(c, int(y)): f for c, y, f in con.execute("SELECT company, fiscal_year, MAX(file_name) FROM financials WHERE file_name IS NOT NULL GROUP BY company, fiscal_year")}
    todo, count, bad = collections.defaultdict(list), collections.Counter(), []
    for (name, year, named, text), ids in passages(answers).items():
        key = keys.get(name, name)
        todo[library.path(files.get((key, year))) or library.find(key, year) or library.find(name, year)].append((name, year, named, text, ids))
    for i, (pdf, items) in enumerate(sorted(todo.items(), key=lambda t: str(t[0])), 1):
        if i % 50 == 0:
            print(f"  {i} of {len(todo)} filings", flush=True)
        if pdf is None:
            count["no PDF"] += len(items)
            bad += [(0, f"no PDF: {n} {y} | {ids[0]}") for n, y, _, _, ids in items]
            continue
        PAGES.clear()
        with fitz.open(pdf) as doc:
            for name, year, named, text, ids in items:
                named = tuple(P.true_pages(text, named, str(pdf)))   # the page that the program names now
                here, other, there = look_up(doc, text, named) if named else (0, *look_up(doc, text, ())[1:])
                state = "on its page" if here >= GOOD else "on another page" if there >= GOOD else "most of it on its page" if here >= PART else "most of it on another page" if there >= PART else "not found"
                count[state] += 1
                if here < GOOD:
                    bad.append((here, f"{state}: {name} {year} pages {list(named)} {here:.0%}, page {other} {there:.0%} | {', '.join(ids[:3])}\n     {text[:420]!r}"))
    return count, [b for _, b in sorted(bad, key=lambda t: t[0])]


def reasons(answers, con):
    """Sentences whose reason is one of the daily business in a year in which that moved the other way."""
    rows = collections.defaultdict(lambda: collections.defaultdict(dict))
    for c, y, m, v in con.execute("SELECT company, fiscal_year, metric, value FROM financials WHERE metric IN ('net_income', 'operating_income') AND value IS NOT NULL"):
        rows[c][str(y)][m] = v
    keys, out, seen = {R.display_name(c): c for c in rows}, [], set()
    for a in answers:
        src = {s["tag"]: s for s in a.get("sources") or []}
        for line in (a.get("answer") or "").split("\n"):
            for sent in C.sentences(line):
                tags = [t for t in re.findall(r"\[(S\d+)\]", sent) if t in src]
                plain = re.sub(r"\[[SD]\d+\]|\*\*", "", sent).strip()
                at = {keys.get(src[t]["company"], src[t]["company"]) for t in tags} or set(a["companies"])
                low = re.sub(r"\W", "", plain).lower()
                said = {c for c in a["companies"] if re.sub(r"\W", "", R.display_name(c)).lower() in low}
                at = said if len(said) == 1 else at
                years = {str(src[t]["year"]) for t in tags}
                if len(at) != 1 or plain in seen:
                    continue
                c = next(iter(at))
                y = next(iter(years)) if len(years) == 1 else None
                wrong = C.other_line(plain, rows[c], y, [re.sub(r"\W", "", R.display_name(c)).lower()])
                if wrong:
                    y = wrong
                else:
                    wrong = tags and C.dollar_helped(plain, " ".join(src[t]["text"] for t in tags))
                if wrong:
                    seen.add(plain)
                    b, n = (rows[c].get(str(int(y) - 1), {}), rows[c].get(y, {})) if y else ({}, {})
                    show = lambda k: f"{(b.get(k) or 0) / 1e6:,.0f} -> {(n.get(k) or 0) / 1e6:,.0f}"
                    out.append(f"{a['id']} | {c} {y} | operating income {show('operating_income')}, net income {show('net_income')}\n     {sent.strip()}")
    moved = [f"{c} {y}: operating income {r[str(int(y) - 1)]['operating_income'] / 1e6:,.0f} -> {v['operating_income'] / 1e6:,.0f}, net income {r[str(int(y) - 1)]['net_income'] / 1e6:,.0f} -> {v['net_income'] / 1e6:,.0f}"
             for c, r in sorted(rows.items()) for y, v in sorted(r.items()) if int(y) >= 2017 and len(v) == 2 and len(r.get(str(int(y) - 1), {})) == 2
             and (v["operating_income"] - r[str(int(y) - 1)]["operating_income"]) * (v["net_income"] - r[str(int(y) - 1)]["net_income"]) < 0]
    return out, moved


def main():
    answers, con = json.loads(ANSWERS.read_text(encoding="utf-8")), sqlite3.connect(DB)
    print(f"{len(answers)} answers, {len(passages(answers))} passages")
    count, bad = on_the_page(answers, con, P.PdfLibrary())
    wrong, moved = reasons(answers, con)
    con.close()
    head = ["PASSAGES IN THE PDF", *(f"  {n:5d}  {k}" for k, n in count.most_common()), f"REASONS AGAINST THE SEC FIGURES: {len(wrong)}"]
    OUT.write_text("\n".join([*head, "", "== reasons", *wrong, "", "== passages to look at", *bad, "", "== years in which the two moved apart", *moved]), encoding="utf-8")
    print("\n".join(head), f"\nWritten: {OUT}")


if __name__ == "__main__":
    sys.exit(main())
