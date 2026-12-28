"""
check_company_names.py  -  does the system recognise EVERY company, however a user writes its name?

Found by the hand-written test (28 Dec 2026): "Wendy's", "McDonald's" and "Lowe's" were not recognised
("Wendy is not one of the 110 companies"), because the data names them Wendys, McDonalds, Lowes. The earlier tests
only ever used the data's own spelling, so this was never seen.

For each of the 110 companies the script tries the names a person would type (official name, everyday name,
possessive, lower case, ticker in capitals) inside a few question shapes, and checks the two places that find
companies, with no model and no index (a few seconds):
  1. retriever     -- which company's filings are searched, and whether the question is refused as "unknown company"
  2. query plan    -- which company the SQL / analysis track uses (query_understanding.py)

    python STAGE_1/check_company_names.py            # report; exit code 1 if anything fails
    python STAGE_1/check_company_names.py --show 20  # print up to 20 failing questions per check

Output: a table per company and STAGE_1/logs/company_names_check.csv (every question, what was found).
"""
import argparse
import csv
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# Everyday names beyond the data's own name and ticker: what people actually type.
NATURAL = {
    "3M": ["3M"], "AMD": ["Advanced Micro Devices"], "American Express": ["Amex"],
    "Best Buy": ["Best Buy"], "Block": ["Block Inc"], "CHEVRON": ["Chevron"], "Charter Communications": ["Charter"],
    "Chipotle Mexican Grill": ["Chipotle"], "Church & Dwight": ["Church and Dwight"], "Coca-Cola": ["Coca Cola"],
    "Colgate_Palmolive": ["Colgate-Palmolive", "Colgate"], "Dominos Pizza": ["Domino's", "Domino's Pizza", "Dominos"],
    "Darden Restaurants": ["Darden"], "Delta Air Lines": ["Delta"], "Duke Energy": ["Duke Energy"],
    "EOG Resources": ["EOG"], "Ebay": ["eBay"], "Electronic Arts": ["Electronic Arts"], "Emerson Electric": ["Emerson"],
    "Estee Lauder": ["Estée Lauder", "Estee Lauder"], "Exxon Mobil": ["ExxonMobil", "Exxon"],
    "Fidelity National Information Services": ["FIS", "Fidelity National"], "Google": ["Alphabet"],
    "Home Depot": ["The Home Depot"], "Huntington Ingalls": ["Huntington Ingalls Industries"],
    "JB Hunt": ["J.B. Hunt"], "KENNAMETAL": ["Kennametal"], "KImberly_Clark": ["Kimberly-Clark"],
    "Live Nation": ["Live Nation Entertainment"], "Lowes": ["Lowe's", "Lowes"], "META": ["Meta", "Meta Platforms"],
    "Marathon Petroleum": ["Marathon Petroleum"], "McDonalds": ["McDonald's", "McDonalds"], "NORDSON": ["Nordson"],
    "NORTHROP": ["Northrop Grumman", "Northrop"], "New York Times": ["The New York Times", "NYT"],
    "NextEra Energy": ["NextEra"], "Norfolk Southern": ["Norfolk Southern"], "Occidental Petroleum": ["Occidental"],
    "Old Dominion Freight Line": ["Old Dominion"], "Palo Alto Networks": ["Palo Alto Networks"],
    "Papa Johns": ["Papa John's", "Papa Johns"], "Parker Hannifin": ["Parker-Hannifin"], "Paypal": ["PayPal"],
    "Pentair plc": ["Pentair"], "Procter & Gamble": ["Procter and Gamble", "P&G"], "RTX": ["Raytheon Technologies"],
    "Rockwell Auomation": ["Rockwell Automation"], "Roper Technologies": ["Roper"], "SalesForce": ["Salesforce"],
    "Schlumberger": ["SLB"], "Southwest": ["Southwest Airlines"], "TJX Companies": ["TJX"],
    "Take-Two Interactive": ["Take-Two", "Take Two"], "Texas Roadhouse": ["Texas Roadhouse"],
    "United Parcel Service": ["UPS"], "Valero Energy": ["Valero"], "WATTS WATER TECHNOLOGIES": ["Watts Water"],
    "Walt Disney": ["Disney"], "Warner Bros Discovery": ["Warner Bros. Discovery"], "Wendys": ["Wendy's", "Wendys"],
    "Woodward Inc": ["Woodward"], "Xylem Inc": ["Xylem"], "Yum Brands": ["Yum! Brands", "Yum Brands"],
}
# Question shapes: plain, possessive, an auditor question, a short "name year metric", Roman Urdu.
SHAPES = ["What was {n} revenue in 2022?", "What was {n}'s net income in 2022?", "Who audited {n} in 2021?",
          "{n} 2023 total assets", "{n} ka 2022 mein munafa kitna tha?"]


def companies():
    import sectors as S
    with open(S.CSV_PATH, newline="", encoding="utf-8") as f:
        return [(r["company"], r["ticker"]) for r in csv.DictReader(f)]


# Lower-case forms that are also English words count only with a capital, on purpose ("apple pie", "block of
# shares"): the retriever's AMBIGUOUS list. Their lower-case form is not tested; "Apple" and "Apple's" are.
def ambiguous():
    try:
        from retriever import AMBIGUOUS
        return set(AMBIGUOUS)
    except Exception:                                # noqa: BLE001
        return set()


def names_for(company, ticker):
    low = company.lower()
    out = [company, *([low] if low not in ambiguous() and low.split()[0] not in ambiguous() else []),
           *NATURAL.get(company, [])]
    seen, uniq = set(), []
    for n in out:
        n = n.replace("_", " ")
        if n not in seen:
            seen.add(n)
            uniq.append(n)
    return uniq, ticker.upper()


def questions(company, ticker):
    names, tick = names_for(company, ticker)
    qs = [shape.format(n=n) for n in names for shape in SHAPES]
    qs += [f"Who audited {tick} in 2021?", f"{tick} 2023 total assets"]
    return [q.replace("'s's", "'s").replace("s's ", "s' ") for q in qs]


def fake_retriever(names):
    from retriever import Retriever
    r = Retriever.__new__(Retriever)                 # company detection only; no index is loaded
    r.known_companies = sorted(names)
    r.features = {"tickers": True}
    r._build_aliases()
    return r


def check(r, aliases, company, q):
    """-> (retriever finds, refused as unknown, query plan finds)."""
    import query_understanding as QU
    found = r._detect_companies(q)
    unknown = None
    if not found:                                    # the same order as Retriever.search
        unknown = r._mentions_unknown_company(q, extended=True)
        if not unknown:
            found = r._fuzzy_companies(q)[0] if hasattr(r, "vocab") else set()
        if not found and not unknown:
            unknown = r._unknown_subject(q)
    plan = QU.find_companies(q, aliases)
    return found, unknown, plan


def run(show=5):
    import query_understanding as QU
    comps = companies()
    r = fake_retriever([c for c, _ in comps])
    aliases = QU.company_aliases()
    rows, per = [], {}
    for company, ticker in comps:
        bad = []
        for q in questions(company, ticker):
            found, unknown, plan = check(r, aliases, company, q)
            ok_r = found == {company} and not unknown
            ok_p = plan[:1] == [company] and len(plan) == 1
            rows.append({"company": company, "question": q, "retriever": "|".join(sorted(found)),
                         "refused_as_unknown": unknown or "", "query_plan": "|".join(plan),
                         "retriever_ok": ok_r, "plan_ok": ok_p})
            if not (ok_r and ok_p):
                bad.append(rows[-1])
        per[company] = bad
    out = HERE / "logs" / "company_names_check.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    failing = {c: b for c, b in per.items() if b}
    total = len(rows)
    n_bad = sum(1 for x in rows if not (x["retriever_ok"] and x["plan_ok"]))
    print(f"{len(comps)} companies, {total} questions: {total - n_bad} OK, {n_bad} not OK "
          f"({len(failing)} companies with a problem)\n")
    for c, bad in sorted(failing.items()):
        print(f"{c}: {len(bad)} of {sum(1 for x in rows if x['company'] == c)} questions")
        for x in bad[:show]:
            why = []
            if not x["retriever_ok"]:
                why.append(f"retriever={x['retriever'] or '-'}" + (f", refused as '{x['refused_as_unknown']}'"
                                                                   if x["refused_as_unknown"] else ""))
            if not x["plan_ok"]:
                why.append(f"plan={x['query_plan'] or '-'}")
            print(f"    {x['question']:<55} {'; '.join(why)}")
    print(f"\n-> {out}")
    return n_bad


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--show", type=int, default=5)
    a = ap.parse_args()
    sys.exit(1 if run(a.show) else 0)


if __name__ == "__main__":
    main()
