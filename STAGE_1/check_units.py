"""
check_units.py  -  which unit (thousands / millions) do each company's financial statements use, and how sure are
we? Read-only, from facts.db.

facts.db notes where each table's unit was read: in the table itself ("table"), in the text just before it
("paas ka text"), or guessed from the document's most common unit ("document ka aam unit"). answer.py trusts only
the first two. On 28 Dec 2026 Target, which writes "(millions, except per share data)" with no "in", got the guess
"thousands", and an answer turned $16,233 million into "$16,233 thousand".

    python STAGE_1/check_units.py

Lists: filings whose statements have only a guessed unit (their sources get no unit note), and filings where the
guess and the unit read from the tables disagree (the guess would have been wrong there).
"""
import argparse
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SURE = ("table", "paas ka text")


def read(con):
    """{(company, year): {"sure": Counter(unit), "guess": Counter(unit)}} for statement tables."""
    out = defaultdict(lambda: {"sure": Counter(), "guess": Counter()})
    for comp, year, unit, src, n in con.execute(
            "SELECT company, year, unit, unit_src, COUNT(*) FROM tables WHERE statement = 1 "
            "AND unit IN ('thousands', 'millions', 'billions') GROUP BY company, year, unit, unit_src"):
        out[(comp, year)]["sure" if src in SURE else "guess"][unit] += n
    return out


def report(rows):
    guess_only, disagree = [], []
    for (comp, year), v in sorted(rows.items()):
        sure = v["sure"].most_common(1)[0][0] if v["sure"] else None
        guess = v["guess"].most_common(1)[0][0] if v["guess"] else None
        if sure is None and guess:
            guess_only.append((comp, year, guess, sum(v["guess"].values())))
        elif sure and guess and guess != sure:
            disagree.append((comp, year, sure, guess))
    return guess_only, disagree


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(HERE / "facts.db"))
    a = ap.parse_args()
    rows = read(sqlite3.connect(a.db))
    guess_only, disagree = report(rows)
    sure = sum(1 for v in rows.values() if v["sure"])
    print(f"filings with statement tables: {len(rows)};  unit read from the tables: {sure};  "
          f"only a guess: {len(guess_only)}\n")
    by_comp = defaultdict(list)
    for comp, year, guess, n in guess_only:
        by_comp[comp].append(f"{year}:{guess}")
    print(f"ONLY A GUESS ({len(guess_only)} filings, {len(by_comp)} companies) -- these sources get no unit note now:")
    for comp, ys in sorted(by_comp.items()):
        print(f"  {comp:<30} {', '.join(ys)}")
    print(f"\nGUESS DISAGREES WITH THE TABLES ({len(disagree)} filings) -- the guess would have been wrong:")
    for comp, year, s, g in disagree:
        print(f"  {comp:<30} {year}  tables say {s}, guess {g}")


if __name__ == "__main__":
    main()
