"""
number_cards.py  -  a report card for EVERY company: does the answer give the right number, for the right year,
in the right unit? The gold comes from the SEC, so no question has to be checked by hand.

Why: the 30 hand-written questions (28 Dec 2026) found wrong numbers that the SQL track never sees, because they
are not among its 19 metrics: Jack Henry "$6,355 million" (it is thousands), L3Harris the January 3, 2020 column
for fiscal 2020, Coca-Cola the 2020 row of a three-year table, Darden dividends paid instead of declared.
This test asks such numbers for all 110 companies and names the kind of error.

1) make: two questions per company on SEC concepts outside the 19 serving metrics (income tax expense, interest
   expense, stock-based compensation, buybacks, dividends paid, dividends per share, goodwill, SG&A, income before
   tax, long-term debt). The year is the one year rule (year_audit.py). Seeded, written once, then FROZEN:
        python STAGE_1/number_cards.py make           -> STAGE_1/eval/number_cards.csv  (commit it with git add -f)
2) run the answers (any model; OpenRouter costs about $0.1 for all 220):
        $env:LLM_MODELS="or:openai/gpt-oss-120b"
        python STAGE_1/eval_answers.py --gold STAGE_1/eval/number_cards.csv --out STAGE_1/eval/answers_cards.json --limit 300 --pause 0
3) score: per company and per kind of error
        python STAGE_1/number_cards.py score
   correct      a number in the answer equals the SEC value (within 0.5%, after reading million / billion / thousand)
   unit         the number is 1,000 or 1,000,000 times off (thousands read as millions, ...)
   year         the number is the SEC value of the year before or after (wrong column or row)
   wrong        a number of the right kind is there but none of the above
   missing      no usable number (refused, "not stated")
"""
import argparse
import csv
import json
import random
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
DB = HERE / "facts.db"
CARDS = HERE / "eval" / "number_cards.csv"
ANSWERS = HERE / "eval" / "answers_cards.json"
REPORT = HERE / "logs" / "number_cards_report.csv"
YEARS = range(2017, 2026)
PER_COMPANY = 2

# concept -> (words in the question, "flow" = for a year / "point" = at the year end, unit)
CONCEPTS = {
    "IncomeTaxExpenseBenefit": ("income tax expense (provision for income taxes)", "flow", "USD"),
    "InterestExpense": ("interest expense", "flow", "USD"),
    "ShareBasedCompensation": ("stock-based compensation expense", "flow", "USD"),
    "PaymentsForRepurchaseOfCommonStock": ("cash spent on repurchases of common stock", "flow", "USD"),
    "PaymentsOfDividends": ("cash dividends paid", "flow", "USD"),
    "PaymentsOfDividendsCommonStock": ("cash dividends paid to common shareholders", "flow", "USD"),
    "CommonStockDividendsPerShareDeclared": ("dividends declared per common share", "flow", "USD/shares"),
    "SellingGeneralAndAdministrativeExpense": ("selling, general and administrative expense", "flow", "USD"),
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest":
        ("income before income taxes", "flow", "USD"),
    "Goodwill": ("goodwill on the balance sheet", "point", "USD"),
    "LongTermDebtNoncurrent": ("long-term debt (non-current portion)", "point", "USD"),
}
DISPLAY = {"Colgate_Palmolive": "Colgate-Palmolive", "KImberly_Clark": "Kimberly-Clark", "Wendys": "Wendy's",
           "McDonalds": "McDonald's", "Lowes": "Lowe's", "Dominos Pizza": "Domino's Pizza", "Papa Johns": "Papa John's",
           "CHEVRON": "Chevron", "NORTHROP": "Northrop Grumman", "META": "Meta", "Google": "Alphabet",
           "Rockwell Auomation": "Rockwell Automation", "SalesForce": "Salesforce", "Paypal": "PayPal", "Ebay": "eBay",
           "WATTS WATER TECHNOLOGIES": "Watts Water Technologies", "KENNAMETAL": "Kennametal", "NORDSON": "Nordson"}


def rule_year(end):
    y, m, d = int(end[:4]), int(end[5:7]), int(end[8:10])
    return y - 1 if m == 1 and d <= 10 else y


def sec_values(con):
    """{(company, concept): {year: value}} from each year's OWN 10-K (the period that ends the filing)."""
    # the filing's own year end = the latest end of a ONE-YEAR us-gaap period in it. Not MAX(end) of all facts:
    # the cover's share count (dei, dated weeks after the year end) would win, and nothing would match (that
    # left 87 companies without questions in the first run, 28 Dec 2026).
    own_end = {}
    for comp, accn, end in con.execute(
            "SELECT company, accn, MAX(end) FROM xbrl_facts WHERE form = '10-K' AND fp = 'FY' "
            "AND taxonomy = 'us-gaap' AND start IS NOT NULL "
            "AND julianday(end) - julianday(start) BETWEEN 300 AND 380 GROUP BY company, accn"):
        if end:
            own_end[(comp, accn)] = end
    out = defaultdict(dict)
    marks = ",".join("?" * len(CONCEPTS))
    for comp, concept, unit, value, start, end, accn in con.execute(
            f"SELECT company, concept, unit, value, start, end, accn FROM xbrl_facts WHERE form = '10-K' "
            f"AND fp = 'FY' AND concept IN ({marks})", list(CONCEPTS)):
        kind = CONCEPTS[concept][1]
        if end != own_end.get((comp, accn)) or unit != CONCEPTS[concept][2]:
            continue
        if kind == "flow" and not start:
            continue
        if kind == "flow":
            days = (int(end[:4]) - int(start[:4])) * 365 + (int(end[5:7]) - int(start[5:7])) * 30
            if not 300 <= days <= 380:
                continue
        out[(comp, concept)][rule_year(end)] = value
    return out


def gold_text(value, unit):
    if unit == "USD/shares":
        return f"${value:.2f} per share"
    v = abs(value)
    sign = "-" if value < 0 else ""
    return f"{sign}{v / 1e9:.3f} billion" if v >= 1e9 else f"{sign}{v / 1e6:.1f} million"


def make(con, seed=2027, per_company=PER_COMPANY):
    vals = sec_values(con)
    rng = random.Random(seed)
    comps = sorted({c for c, _ in vals})
    rows, n = [], 0
    for comp in comps:
        options = []
        for (c, concept), by_year in vals.items():
            if c != comp:
                continue
            for y in YEARS:
                # the year before or after must exist and differ, so a wrong column can be told apart
                v = by_year.get(y)
                near = [by_year.get(y - 1), by_year.get(y + 1)]
                if v and any(x and abs(x - v) > 0.01 * abs(v) for x in near):
                    options.append((concept, y))
        rng.shuffle(options)
        used = set()
        for concept, y in options:
            if concept in used or len(used) >= per_company:
                continue
            used.add(concept)
            words, _, unit = CONCEPTS[concept]
            v = vals[(comp, concept)][y]
            n += 1
            rows.append({"id": f"C{n:03d}", "company": comp, "year": y, "type": "number", "concept": concept,
                         "question": f"What was {DISPLAY.get(comp, comp)}'s {words} in fiscal {y}?",
                         "answer": gold_text(v, unit), "sec_value": v, "unit": unit,
                         "sec_prev": vals[(comp, concept)].get(y - 1, ""),
                         "sec_next": vals[(comp, concept)].get(y + 1, ""), "page": "", "notes": f"seed {seed}"})
    return rows


SCALE = {"thousand": 1e3, "thousands": 1e3, "k": 1e3, "million": 1e6, "millions": 1e6, "m": 1e6, "mn": 1e6,
         "billion": 1e9, "billions": 1e9, "b": 1e9, "bn": 1e9}
NUM = re.compile(r"\(?-?\$?\s?(\d[\d,]*(?:\.\d+)?)\)?\s*(thousands?|millions?|billions?|mn|bn|[kmb])?\b", re.I)


def amounts(text, with_step=False):
    """Every amount in an answer, in dollars: '$3.26 billion' -> 3.26e9, '6,355 (in thousands)' -> 6355 and 6.355e6.
    with_step: (value, half of the last shown digit) -- "$5.5 billion" is right for 5.463 billion (rounded)."""
    t = (text or "").replace("**", "")
    note = re.search(r"in (thousands|millions|billions)", t, re.I)
    out = []
    for m in NUM.finditer(t):
        raw = m.group(1).replace(",", "")
        try:
            x = float(raw)
        except ValueError:
            continue
        if 1900 <= x <= 2100 and "." not in raw and not m.group(2):
            continue                                     # a year
        unit = (m.group(2) or "").lower()
        step = 0.5 * 10 ** -(len(raw.split(".")[1]) if "." in raw else 0)
        if unit:
            out.append((x * SCALE[unit], step * SCALE[unit]))
        else:
            out.append((x, step))
            if note:
                out.append((x * SCALE[note.group(1).lower()], step * SCALE[note.group(1).lower()]))
    return out if with_step else [v for v, _ in out]


def close(a, b, tol=0.005, step=0.0):
    """Equal within 0.5%, or within the rounding of the shown figure ("$5.5 billion" for 5.463 billion)."""
    return b != 0 and abs(abs(a) - abs(b)) <= max(tol * abs(b), step)


def classify(answer, row):
    v = float(row["sec_value"])
    xs = amounts(answer)
    steps = amounts(answer, with_step=True)
    if row["unit"] == "USD/shares":
        if any(close(x, v, 0.01) for x in xs):
            return "correct"
    else:
        if any(close(x, v, step=st) for x, st in steps):
            return "correct"
        if any(close(x * f, v) for x in xs for f in (1e3, 1e-3, 1e6, 1e-6)):
            return "unit"
    for k in ("sec_prev", "sec_next"):
        if row.get(k) not in ("", None) and any(close(x, float(row[k])) for x in xs):
            return "year"
    if re.search(r"not (stated|disclosed|available|found|provided)|no information|cannot find|unable to", answer or "", re.I):
        return "missing"
    return "wrong" if xs else "missing"


def score(cards=CARDS, answers=ANSWERS):
    rows = {r["id"]: r for r in csv.DictReader(open(cards, encoding="utf-8"))}
    done = {d["id"]: d for d in json.load(open(answers, encoding="utf-8"))}
    per = defaultdict(Counter)
    out = []
    for i, r in rows.items():
        if i not in done:
            continue
        k = classify(done[i].get("answer", ""), r)
        per[r["company"]][k] += 1
        out.append({"id": i, "company": r["company"], "year": r["year"], "concept": r["concept"], "result": k,
                    "gold": r["answer"], "answer": " ".join((done[i].get("answer") or "").split())[:300]})
    total = Counter(x["result"] for x in out)
    print(f"{len(out)} of {len(rows)} questions answered:  " + ", ".join(f"{k} {v}" for k, v in total.most_common()))
    if out:
        print(f"  correct {total['correct'] / len(out):.1%}\n")
    for kind in ("unit", "year", "wrong", "missing"):
        xs = [x for x in out if x["result"] == kind]
        if xs:
            print(f"{kind.upper()} ({len(xs)}):")
            for x in xs[:40]:
                print(f"  {x['id']} {x['company']:<28} FY{x['year']} {x['concept'][:34]:<34} gold {x['gold']}")
                print(f"       answer: {x['answer'][:150]}")
            print()
    bad = sorted(c for c, k in per.items() if k["correct"] < sum(k.values()))
    print(f"companies with at least one wrong number: {len(bad)} of {len(per)}")
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    with REPORT.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(out[0]) if out else ["id"])
        w.writeheader()
        w.writerows(out)
    print(f"-> {REPORT}")
    return total


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("--seed", type=int, default=2027)
    m.add_argument("--db", default=str(DB))
    m.add_argument("--out", default=str(CARDS), help="a second set for testing after fixes: another seed and file")
    sc = sub.add_parser("score")
    sc.add_argument("--cards", default=str(CARDS))
    sc.add_argument("--answers", default=str(ANSWERS))
    a = ap.parse_args()
    if a.cmd == "make":
        out = Path(a.out)
        if out.exists():
            raise SystemExit(f"{out} exists and is frozen; delete it only if it was never run")
        con = sqlite3.connect(a.db)
        rows = make(con, a.seed)
        for r in rows:
            r["id"] = ("T" if out != CARDS else "C") + r["id"][1:]
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"{len(rows)} questions for {len({r['company'] for r in rows})} companies -> {out}")
        print(Counter(r["concept"] for r in rows).most_common())
    else:
        score(Path(a.cards), Path(a.answers))


if __name__ == "__main__":
    main()
