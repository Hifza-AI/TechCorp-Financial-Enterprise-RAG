"""
check_units.py  -  which unit (thousands / millions) do each company's financial statements use, and how sure are
we? Read-only, from facts.db.

Three sources, best first:
  SEC     validate_xbrl.py found the scale at which a statement number equals the SEC's dollars (confirmed)
  tables  facts.db read "in thousands" in the table or in the text just before it
  guess   facts.db's guess from the document's most common unit ("document ka aam unit")
answer.py uses SEC, else tables, never the guess. On 28 Dec 2026 Target, which writes "(millions, except per share
data)", got the guess "thousands", and an answer turned $16,233 million into "$16,233 thousand"; the first run of
this check found only a guess in 605 of 1,091 filings.

    python STAGE_1/check_units.py

Prints how many filings each source covers, how often the tables and the guess agree with the SEC, and the filings
left with no unit (their sources get no unit note).
"""
import argparse
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
SURE = ("table", "paas ka text")
UNITS = ("thousands", "millions", "billions")


def _top(counter):
    return counter.most_common(1)[0][0] if counter else None


def read(con):
    """{(company, year): {"sec": Counter, "sure": Counter, "guess": Counter}} for each filing."""
    out = defaultdict(lambda: {"sec": Counter(), "sure": Counter(), "guess": Counter()})
    for comp, year, unit, src, n in con.execute(
            "SELECT company, year, unit, unit_src, COUNT(*) FROM tables WHERE statement = 1 "
            "AND unit IN ('thousands', 'millions', 'billions') GROUP BY company, year, unit, unit_src"):
        out[(comp, year)]["sure" if src in SURE else "guess"][unit] += n
    try:
        for comp, year, unit, n in con.execute(
                "SELECT m.company, m.filing_year, v.scale_unit, COUNT(*) FROM validation v JOIN metrics m "
                "ON m.company = v.company AND m.fiscal_year = v.fiscal_year AND m.metric = v.metric "
                "WHERE v.result = 'match' AND v.metric != 'eps_diluted' AND m.filing_year IS NOT NULL "
                "AND v.scale_unit IN ('thousands', 'millions', 'billions') GROUP BY 1, 2, 3"):
            out[(comp, year)]["sec"][unit] += n
    except sqlite3.Error:
        pass
    return out


def report(rows):
    """-> (coverage Counter, agreement {source: [agree, disagree]}, no_unit [(company, year)], wrong [...])"""
    cover, agree, none, wrong = Counter(), {"tables": [0, 0], "guess": [0, 0]}, [], []
    for (comp, year), v in sorted(rows.items()):
        sec, sure, guess = _top(v["sec"]), _top(v["sure"]), _top(v["guess"])
        cover["SEC" if sec else "tables" if sure else "none"] += 1
        if sec:
            for name, u in (("tables", sure), ("guess", guess)):
                if u:
                    agree[name][0 if u == sec else 1] += 1
                    if u != sec:
                        wrong.append((comp, year, name, u, sec))
        elif not sure:
            none.append((comp, year))
    return cover, agree, none, wrong


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(HERE / "facts.db"))
    a = ap.parse_args()
    rows = read(sqlite3.connect(a.db))
    cover, agree, none, wrong = report(rows)
    print(f"filings: {len(rows)}")
    print(f"  unit confirmed by the SEC: {cover['SEC']}   only read from the tables: {cover['tables']}   "
          f"no unit (no note): {cover['none']}\n")
    for name in ("tables", "guess"):
        ok, bad = agree[name]
        if ok + bad:
            print(f"  {name:<7} agrees with the SEC: {ok}/{ok + bad} = {100 * ok / (ok + bad):.1f}%")
    t_wrong = [w for w in wrong if w[2] == "tables"]
    if t_wrong:
        print(f"\nTABLES DISAGREE WITH THE SEC ({len(t_wrong)} filings; the SEC unit is used):")
        for comp, year, _, u, sec in t_wrong:
            print(f"  {comp:<30} {year}  tables {u}, SEC {sec}")
    if none:
        by = defaultdict(list)
        for comp, year in none:
            by[comp].append(str(year))
        print(f"\nNO UNIT ({len(none)} filings, {len(by)} companies):")
        for comp, ys in sorted(by.items()):
            print(f"  {comp:<30} {', '.join(ys)}")


if __name__ == "__main__":
    main()
