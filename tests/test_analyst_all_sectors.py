"""The analyst's checks on all ten sectors and 110 companies, with made-up figures and no model: a correct answer passes
without a single remark, and every planted mistake is found. (29 Dec 2026: the checks had been written from three real
answers; this test showed that "fell from 27.2% to 29.5%" was never caught and that "3M" was not seen as a name.)"""
import csv
import random
import sqlite3
from collections import Counter

import pytest

import agent as AG
import analysis as AN
import analyst as AY
import eval_analyst as E
import query_understanding as Q
import sectors as S
import xbrl_db

R = AY.R
KEYS = ("revenue", "net_income", "operating_income", "operating_cash_flow", "capex", "total_liabilities", "equity", "cash")
REASON = {"operations": "a different operating margin", "income tax": "income tax",
          "interest, investments and other items": "gains on investments"}


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    db, rng = tmp_path_factory.mktemp("w") / "all.db", random.Random(5)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE financials(company TEXT, fiscal_year INTEGER, metric TEXT, value REAL, status TEXT)")
    con.executescript(xbrl_db.SCHEMA)
    con.execute("CREATE TABLE company_sectors(company TEXT, ticker TEXT, cik INTEGER, sector TEXT, sic TEXT, industry TEXT)")
    for r in csv.DictReader(open(S.CSV_PATH, encoding="utf-8")):
        con.execute("INSERT INTO company_sectors VALUES (?,?,0,?,'','')", (r["company"], r["ticker"], r["sector"]))
        rev, m = 10 ** rng.uniform(9, 11.5), rng.uniform(.03, .35)
        eq = rev * rng.uniform(.15, 1.2)
        for y in range(2019, 2027):
            rev, m = rev * (1 + rng.uniform(-.05, .3)), max(-.05, min(.5, m + rng.uniform(-.05, .05)))
            tax, other = rng.uniform(0, .09), rng.uniform(-.03, .03)
            values = (rev, rev * m, rev * (m + tax - other), rev * (m + .06), -rev * .04, eq * rng.uniform(.4, 4), eq, rev * .1)
            facts = [("IncomeTaxExpenseBenefit", rev * tax)] + [(f"Filler{k}", k + 1.0) for k in range(20)]
            con.executemany("INSERT INTO xbrl_facts VALUES (?,'us-gaap',?,?,'USD',?,?,?,?,'FY','10-K',?,?,NULL)",
                            [(r["company"], c, c, v, f"{y}-01-01", f"{y}-12-31", y, f"{y + 1}-02-01", f"{r['company']}{y}")
                             for c, v in facts])
            con.executemany("INSERT INTO financials VALUES (?,?,?,?,'sec_verified')",
                            [(r["company"], y, k, round(v, -5)) for k, v in zip(KEYS, values)])
    con.commit()
    con.close()
    names = Q.company_aliases()
    rows = E.make(str(db), 2031, R.display_name, lambda q: Q.find_companies(q, names))
    old, AY.A._NAMING = AY.A._NAMING, (set(), {})
    yield str(db), AG.Agent(str(db)), rows, names
    AY.A._NAMING = old


def money(v):
    return AY.spell(AN.money(v))


def correct_answer(names, res, trend, places, st):
    """An answer written by code from the computed figures only."""
    out = ["## Verdict", "The figures decide it [F].", "## Analysis"]
    for n in names:
        by = {r["fiscal_year"]: r for r in trend if r["company"] == n}
        y = max(by)
        a, p, x = by[y], by[y - 1], by[y]["revenue"] / by[min(by)]["revenue"]
        s = [f"**{n}** - FY{y} revenue was {money(a['revenue'])} and net income {money(a['net_income'])} [F]. The net margin "
             f"{'rose' if a['net_margin'] > p['net_margin'] else 'fell'} from {AY.share(p['net_margin'])} in FY{y - 1} to "
             f"{AY.share(a['net_margin'])} in FY{y}, mainly because of {REASON[a['why'][0][0]] if a.get('why') else 'nothing'} [F]."]
        rest = [o for o in names if o != n]
        ahead = places.get("latest net margin", [])
        if len(names) == 2 and ahead[0][0] == n and ahead[0][1] != ahead[1][1]:          # the other name stands in brackets
            low = places["lowest liabilities/equity"]
            s.append(f"{n} leads on latest net margin ({ahead[0][1]} vs. {rest[0]}'s {ahead[1][1]}) and has the "
                     + (f"lowest leverage ({low[0][1]} vs. {low[1][1]}) [F]." if low[0][0] == n else "larger sales team."))
        for q, vals in places.items():
            if n in dict(vals) and "liabilities" not in q:
                k = [i for i, (_, v) in enumerate(vals, 1) if v == dict(vals)[n]][0]
                s.append(f"It is {AY.nth(k)} on {q} ({dict(vals)[n]}) [F].")
        s.append(("Revenue more than doubled" if x > 2 else f"Revenue moved by {100 * (x - 1):+.0f}%") + " over the period [F].")
        out.append(" ".join(s) + " A rise in inventory used cash, and competition remains the main risk.")
    out += ["## How we reached this", "The score uses growth, margins and strength [F].", "## Red flags", "See above.",
            "## Recommendation"]
    return "\n".join(out + [f"- **{n} - {st[c][0]}:** the figures support it." for n, c in zip(names, res.companies)])


def mistakes(text, names, trend, places, stances):
    """[(kind, text with one planted mistake)]"""
    out = []

    def plant(kind, old, new):
        if old in text and old != new:
            out.append((kind, text.replace(old, new, 1)))
    for i, n in enumerate(names):
        by = {r["fiscal_year"]: r for r in trend if r["company"] == n}
        y = max(by)
        a, p = by[y], by[y - 1]
        rev, was, now = f"FY{y} revenue was {money(a['revenue'])}", AY.share(p["net_margin"]), AY.share(a["net_margin"])
        plant("wrong year", rev, f"FY{y} revenue was {money(p['revenue'])}")
        if was != now:
            up = a["net_margin"] > p["net_margin"]
            plant("wrong direction", f"{'rose' if up else 'fell'} from {was} in FY{y - 1} to {now}",
                  f"{'fell' if up else 'rose'} from {was} in FY{y - 1} to {now}")
        other = next((r for r in trend if r["company"] == names[i - 1] and r["fiscal_year"] == y), None)
        if len(names) > 1 and other:
            plant("wrong company", rev, f"FY{y} revenue was {money(other['revenue'])}")
        for q in ("revenue growth per year", "latest net margin"):
            vals = places.get(q, [])
            if n in dict(vals) and len({v for _, v in vals}) == len(vals) > 1:
                k = [x for x, _ in vals].index(n) + 1
                plant("wrong place", f"It is {AY.nth(k)} on {q}", f"It is {AY.nth(k % len(vals) + 1)} on {q}")
        if a["revenue"] < 1.9 * by[min(by)]["revenue"]:
            plant("growth word", f"Revenue moved by {100 * (a['revenue'] / by[min(by)]['revenue'] - 1):+.0f}%",
                  "Revenue more than doubled")
        plant("invented number", f"net income {money(a['net_income'])}", "net income $7.77 billion")
        plant("changed stance", f"**{n} - {stances[n]}:**", f"**{n} - {'Buy' if stances[n] == 'Avoid' else 'Avoid'}:**")
    return out


def test_every_sector(world):
    db, agent, rows, names = world
    assert len(rows) == 30 and len({r["sector"] for r in rows}) == 10
    planted, missed = Counter(), []
    for row in rows:
        plan, res = agent.run(row["question"], plan=Q.rules_plan(row["question"], names))
        assert E.routed(row, {"tool": res.tool, "companies": res.companies}, db), row["question"]
        st, extra, trend, places = AY.enrich(agent, res, agent.years(plan))
        basis = AY.facts_text(res, plan, 5, st, extra) + "\n\nSOURCES:\n\n(none found)"
        shown = [R.display_name(c) for c in res.companies]
        stances = {R.display_name(c): s for c, (s, _) in st.items()}
        text = correct_answer(shown, res, trend, places, st)
        assert AY.rule_checks(text, basis, places, trend, stances) == [], row["question"]
        for kind, wrong in mistakes(text, shown, trend, places, stances):
            planted[kind] += 1
            if not AY.rule_checks(wrong, basis, places, trend, stances):
                missed.append((row["id"], kind))
    assert missed == [] and sum(planted.values()) > 500 and len(planted) == 7, planted


# How people and models write the names that the data spells differently.
NATURAL = {"Lowes": "Lowe's", "McDonalds": "McDonald\u2019s", "Wendys": "Wendy's", "Dominos Pizza": "Domino's",
           "Papa Johns": "Papa John's", "JB Hunt": "J.B. Hunt", "Yum Brands": "Yum! Brands", "Estee Lauder": "Est\u00e9e Lauder",
           "Warner Bros Discovery": "Warner Bros. Discovery", "Walt Disney": "Disney", "Exxon Mobil": "ExxonMobil",
           "Procter & Gamble": "P&G", "United Airlines": "United", "Alphabet (Google)": "Alphabet", "American Express": "Amex",
           "Old Dominion Freight Line": "Old Dominion", "Meta Platforms": "Meta", "Chipotle Mexican Grill": "Chipotle",
           "Coca-Cola": "Coca Cola", "United Parcel Service": "UPS", "Church & Dwight": "Church and Dwight",
           "Fidelity National Information Services": "FIS", "Occidental Petroleum": "Occidental", "RTX": "Raytheon"}


def test_every_company_in_its_everyday_spelling(world):
    """29 Dec 2026, first run on all sectors: the answers said "Lowe's", "McDonald's" and "J.B. Hunt", the check knew
    only "Lowes", "McDonalds" and "JB Hunt", took their right figures for another company's and removed the sentences."""
    db, agent, _, names = world
    seen, planted, missed = set(), 0, []
    for sector in S.all_sectors():
        pool = list(S.companies_in(sector, db))
        for a, b in zip(pool, pool[1:] + pool[:1]):
            q = f"Compare {R.display_name(a)} and {R.display_name(b)}"
            plan = Q.rules_plan(q, names)
            plan.intent, plan.companies = "compare", [a, b]
            res = agent.run(q, plan=plan)[1]
            if sorted(res.companies) != sorted([a, b]):
                continue
            st, extra, trend, places = AY.enrich(agent, res, agent.years(plan))
            basis = AY.facts_text(res, plan, 5, st, extra) + "\n\nSOURCES:\n\n(none found)"
            shown = [R.display_name(c) for c in res.companies]
            stances = {R.display_name(c): s for c, (s, _) in st.items()}
            text = correct_answer(shown, res, trend, places, st)
            n, m = shown                                    # one more true sentence about the first inside the second's part
            last = max((r for r in trend if r["company"] == n), key=lambda r: r["fiscal_year"])
            text = text.replace("\n## How we", f" {n} earned {money(last['net_income'])} on revenue of {money(last['revenue'])} [F].\n## How we")
            for d, w in NATURAL.items():
                text = text.replace(d, w)
            assert AY.rule_checks(text, basis, places, trend, stances) == [], q
            seen |= {a, b}
            for r in (x for x in trend if x["company"] == m and x["fiscal_year"] == last["fiscal_year"]):
                wrong = text.replace(f"revenue was {money(r['revenue'])}", f"revenue was {money(last['revenue'])}", 1)
                if wrong != text:
                    planted += 1
                    missed += [] if AY.rule_checks(wrong, basis, places, trend, stances) else [q]
    assert len(seen) == 110 and planted > 90 and missed == [], (len(seen), planted, missed)


def test_ordinary_words_are_not_companies():
    rx, who = AY.name_rx([R.display_name(r["company"]) for r in csv.DictReader(open(S.CSV_PATH, encoding="utf-8"))])
    for t in ("the United States and American consumers", "a blockchain target", "Old plants and New stores", "in blocks",
              "United Kingdom", "Home improvement", "Dollar amounts"):
        assert not rx.search(t), t
    assert who[rx.search("so J.B. Hunt grew").group(0)] == "JB Hunt" and who[rx.search("Lowe\u2019s 8.9%").group(0)] == "Lowes"
    assert [u[2] for u in AY.units("## Analysis\nJ.B. Hunt grew. Yum! Brands fell. Warner Bros. Discovery rose.")] == \
        ["J.B. Hunt grew.", "Yum! Brands fell.", "Warner Bros. Discovery rose."]
