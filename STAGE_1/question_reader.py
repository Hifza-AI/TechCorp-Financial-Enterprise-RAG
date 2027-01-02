"""
question_reader.py  -  the first step of every question: a model reads what is MEANT, Python checks it and chooses the tool.

The rules of query_understanding.py look for words. 20 questions of a user (2 Jan 2027) showed where that ends: "lambi race ka ghora ho, beech mein girta na ho" found nothing, "kis par karza sab se
kam hai?" got a ranking by growth, "Adobee mein invest karna chahiye?" a list of all companies, "ruk ruk ke kyun chalti hai?" one single year: 6 of the 7 bad answers were misunderstandings, not wrong
figures. So a small model puts the question into one fixed form, and the words do not matter any more. The form holds only choices that exist: names, sectors, tools and measures are checked here, and when
the model is silent or says nonsense, the rules decide as before.

    python STAGE_1/question_reader.py "Koi ek naam dedo jo lambi race ka ghora ho"         shows how a question is understood; one small call
    python STAGE_1/question_reader.py --check STAGE_1/understanding.txt         are these questions understood? About a cent; lines "the tools that are right | question"
"""
import argparse
import difflib
import json
import re
import sys
from pathlib import Path

import answer as A
import company_report as C
import query_understanding as Q
import reports as RP
import retriever as R
import sectors as S

TOOLS = ("number", "company", "compare", "rank", "steady", "sectors", "place", "invest", "why", "story", "open", "outside")
RANKS = ("growth", "last", "margin", "operating", "cash", "debt", "sales", "profit", "overall", "loss")
METRICS = {"sales": "revenue", "profit": "net_income", "operating": "operating_income", "debt": "debt", "margin": "margin", "cash": "free_cash_flow"}

SYSTEM = """You read a question to a system that knows the annual reports (10-K) of 110 US companies, fiscal years 2016 to 2026. Users write in English or Roman Urdu, often half sentences, with idioms
and wrong spelling. Understand what the person WANTS TO KNOW, not the single words. Reply with ONE JSON object and nothing else.

{{"meaning": "the question in one plain English sentence, idioms explained",
 "tool": one of the tools below,
 "companies": [only the companies that the user NAMES, spelled exactly as in the list, also when he misspelled them; [] when he names none: never an answer or an example of your own],
 "unknown": [companies that are named but not in the list],
 "sectors": [sectors that are meant, spelled exactly as in the list],
 "about": "sales" | "profit" | "margin" | "operating" | "cash" | "debt" | "growth" | "last" | "overall" | "loss",
 "order": "highest" | "lowest",
 "span": "one" when the question is about ONE year, one moment or only the latest year; "many" when it needs several years: always, every year, again and again, for years, since or after a year, over time, up and
         down, first bad and then better, or a fall that went on,
 "years": [fiscal years that are named],
 "since": first year of a span ("since 2019", "from 2016 until today"), else null,
 "assumes": "rose" | "fell" | null (what the user takes for a fact about the result he asks about)}}

TOOLS
- number: one or a few figures of a named company: how much, how many, did it make a loss in these years, do its sales fall. Also facts like the chief executive or the number of employees
- company: how ONE company is doing as a whole, no special point
- compare: two or three named companies against each other, on anything
- rank: which companies are first or last in something, in a sector or among all; "about" says in what (growth = per year over five years, last = growth of the last year, sales and profit = size in dollars,
  debt = debt against owners' money, overall = best or strongest in general, loss = who loses money), "order" says highest or lowest. "The least debt" is about debt, order lowest
- steady: a company that grows a little every year, reliably, without falls or surprises; no company is named
- sectors: sectors against each other
- place: ONE named company against its sector, its competitors or the other companies
- invest: should I invest in, buy or hold a named company, or which ones are worth it
- why: why ONE result of ONE company moved in ONE year, or in the last year
- story: anything about ONE company that takes several years to tell: what happened over the last years, ups and downs, got worse and recovered, since when, why it does not grow steadily, why it kept falling
- open: any other question on named companies: what happened in one year, strategy, risks, products, law suits, what they bought, how they make money
- outside: share prices, forecasts, news, or nothing that annual reports hold; also a question only on companies that are not in the list

COMPANIES: {companies}
SECTORS: {sectors}

EXAMPLES
"Which bank-like firms owe the most?" -> rank, sectors ["Payments & Fintech"], about debt, order highest
"woh kaunsi company hai jis par aankh band kar ke bharosa ho, barhti rahe bas" -> steady
"GM dynamics kharidun?" -> invest, companies ["General Dynamics"]
"Hershey used to be fine, then cocoa happened, where is it now" -> story, companies ["Hershey"]
"Why did Textron earn less in 2020?" -> why, companies ["Textron"], about profit, years [2020], assumes "fell" """


def read(question, client, cache, log=lambda m: None):
    """The question in its fixed form, checked; None when no model gives a usable one."""
    import filing_agent as FA
    aliases = Q.company_aliases()
    names = sorted(set(aliases.values()))
    system = SYSTEM.format(companies=", ".join(names), sectors=", ".join(S.all_sectors()))
    key = A.Cache.key("read-v2|" + system, question)
    hit = cache.get(key)
    if isinstance(hit, dict) and hit.get("tool"):
        return hit
    try:
        talk = FA.Talk(client)
    except SystemExit:                                       # no key
        return None
    for n in range(3):
        said = talk([{"role": "system", "content": system}, {"role": "user", "content": question}], None, budget=6000)
        if said is None:
            log(f"no model read the question: {'; '.join(getattr(talk, 'errors', []))[:300]}")
            break
        got = checked(form(said.get("content")), question, aliases)
        if got:
            cache.put(key, got)
            return got
        log(f"reading {n + 1} cannot be used ({talk.name()}, {said.get('finish')}): {str(said.get('content'))[:200]!r}")
        if n == 1:                                           # twice nothing from this model ("3M ke paas 2023 ke end par cash kitna tha?", 2 Jan 2027): the next one
            talk.next()
    return None


def form(text):
    """The JSON object with the "tool" in a reply, also when something else with brackets stands before it."""
    text = text or ""
    for m in re.finditer(r"\{", text):
        try:
            got, _ = json.JSONDecoder().raw_decode(text[m.start():])
        except json.JSONDecodeError:
            continue
        if isinstance(got, dict) and got.get("tool"):
            return got
    return C.parse(text)


def named(company, question, aliases):
    """Does the question name this company, spelled rightly or nearly? The model read "Koi ek naam dedo jo lambi race ka ghora ho" well and then put Microsoft in as an answer of its own, and for "baqi financial
    companies" it wrote six names (2 Jan 2027)."""
    words = re.findall(r"[a-z0-9&]+", re.sub(r"['\u2019]s?\b", "", question.lower()))
    for a in [k for k, c in aliases.items() if c == company] + [company.lower(), R.display_name(company).lower()]:
        n = len(a.split())
        for i in range(len(words) - n + 1):
            w = " ".join(words[i:i + n])
            if w == a or (len(a) >= 4 and w[0] == a[0] and difflib.SequenceMatcher(None, w, a).ratio() >= 0.75):
                return True
        first = a.split()[0]                                 # "southwest" for Southwest Airlines
        if len(first) >= 5 and first not in ("american", "united", "general", "marathon", "global", "first", "union", "western") and first in words:
            return True
    return False


def checked(got, question, aliases):
    """Only what exists: a tool, companies and sectors of ours, years of ours."""
    if not isinstance(got, dict) or got.get("tool") not in TOOLS:
        return None
    known, listed = set(aliases.values()), lambda k: [x for x in got.get(k) or [] if isinstance(x, str)] if isinstance(got.get(k), list) else []
    comps = []
    for x in listed("companies"):
        c = x if x in known else next(iter(Q.find_companies(Q.spelled(x, aliases), aliases)), None)
        if c and c not in comps:
            comps.append(c)
    here = [c for c in comps if named(c, question, aliases)]
    if here or got["tool"] in ("steady", "rank", "sectors", "outside", "invest"):        # these need no company; for the others a nickname may stand in the question ("the maker of the iPhone")
        comps = here
    for c in Q.find_companies(question, aliases):            # a name that stands in the question is a fact; "price target" is no company
        if c not in comps and c.lower() not in Q.PLAIN_WORDS:
            comps.append(c)
    year = lambda y: int(y) if str(y).isdigit() and int(y) in Q.COVERED_YEARS else None
    out = {"tool": got["tool"], "meaning": str(got.get("meaning") or question)[:400], "companies": comps, "unknown": listed("unknown"), "sectors": [s for s in listed("sectors") if s in S.all_sectors()],
           "about": got.get("about") if got.get("about") in RANKS else "", "order": "lowest" if got.get("order") == "lowest" else "highest",
           "years": sorted({year(y) for y in got.get("years") or [] if year(y)}) if isinstance(got.get("years"), list) else [], "since": year(got.get("since")),
           "span": "many" if got.get("span") == "many" else "one", "assumes": got.get("assumes") if got.get("assumes") in ("rose", "fell") else None}
    if Q.over_years(question, Q.rules_plan(question, aliases)) and len(out["years"]) < 2:             # "2022 ke baad", "har saal": the words are clear enough
        out["span"] = "many"
    if out["unknown"] and comps:
        out["meaning"] += f" (Not in the data, say so: {', '.join(out['unknown'])}.)"
    if out["tool"] in ("number", "company", "place", "why", "story", "open") and not comps and not out["unknown"]:
        return None                                          # these need a company: the rules may know better
    return out


def last_moves(agent, company, metric):
    """[(year, before, now)] of the last years, the newest first."""
    rows = agent.panel().get(company, {})
    key = metric if metric in ("revenue", "operating_income") else "net_income"
    have = {y: r.get(key) for y, r in rows.items() if r.get("revenue") and r.get(key) is not None}
    return [(y, have[y - 1], have[y]) for y in sorted(have, reverse=True) if y - 1 in have]


def choose(r, agent):
    """{"way": "report" | "agents" | "ordinary" | "outside", "kind", "plan", "asked"}: the tool for a question that was read, and its orders in fixed words."""
    tool, comps, sectors, about = r["tool"], r["companies"], r["sectors"], r["about"]
    metric = METRICS.get(about, "net_income")
    span = Q.LAST_YEAR - r["since"] if r["since"] and r["since"] < Q.LAST_YEAR else None
    plan = lambda intent, **k: Q.QueryPlan(**{"intent": intent, "companies": comps, "sectors": sectors, "metrics": [metric] if about else [], "years": r["years"], "period_years": span, "rewritten": r["meaning"], **k})
    group = f"companies of the {' and '.join(sectors)} sector" if sectors else "companies"
    report = lambda kind, p, asked: {"way": "report", "kind": kind, "plan": p, "asked": asked}
    agents = lambda p, many: {"way": "agents", "kind": "story" if many else "open", "plan": p, "asked": r["meaning"]}
    if r["unknown"] and not comps:
        return {"way": "ordinary", "kind": "", "plan": plan("out_of_scope"), "asked": ""}
    if tool == "outside":
        return {"way": "outside", "kind": "", "plan": plan("out_of_scope"), "asked": ""}
    if len(comps) >= 2 and tool in ("company", "compare", "rank", "steady", "invest", "why", "story", "place"):
        return report("compare", plan("compare", companies=comps[:3], years=[], metrics=[]), r["meaning"])
    if tool == "compare":                                    # only one name: against the others
        tool = "place" if comps else "rank"
    if tool == "invest":
        return report("invest", plan("advice"), r["meaning"]) if comps else report("sector", plan("advice", metrics=[]), f"In which {group} should I invest?")
    if tool == "steady" and not comps:
        return report("stable", plan("sector_rank", metrics=[]), f"Which {group} have the most stable growth?")
    if tool == "sectors" and not comps:
        return report("sectors", plan("sector_rank"), f"Which sector is {'lowest' if r['order'] == 'lowest' else 'best'}?")
    if tool == "rank" and not comps:
        if about in ("overall", "loss", ""):
            return report("sector", plan("sector_rank", metrics=["net_income"] if about == "loss" else []), f"Which {group} lose money?" if about == "loss" else f"Top 5 {group}")
        return report("order", plan("sector_rank"), f"{group} by {about}, {r['order']} first")
    if tool in ("place", "rank", "steady"):
        return report("company", plan("compare"), r["meaning"])
    if tool == "company":
        return report("whole", plan("company_analysis", metrics=[]), r["meaning"])
    if tool == "why" and metric not in ("revenue", "net_income", "operating_income"):
        return agents(plan("lookup", metrics=[]), False)
    if tool == "why":
        moves = last_moves(agent, comps[0], metric)
        if len(r["years"]) == 1 and r["span"] == "one":
            if any(y == r["years"][0] for y, _, _ in moves):
                return report("why", plan("why", metrics=[metric]), r["meaning"])
        elif not r["years"] and not span and r["span"] == "one" and moves:          # "Why did its profit fall so much recently?": the last year rose, the two before it fell
            _, old, new = moves[0]
            if not r["assumes"] or (new > old) == (r["assumes"] == "rose"):
                return report("why", plan("why", metrics=[metric]), r["meaning"])
        return agents(plan("why", years=r["years"] if len(r["years"]) == 1 else [], metrics=[metric]), True)
    if tool == "story":
        return agents(plan("trend", years=[] if len(r["years"]) < 2 else r["years"], metrics=[metric] if about else []), True)
    if tool == "open":
        return agents(plan("lookup", metrics=[]), False)
    return {"way": "ordinary", "kind": "", "plan": plan("lookup"), "asked": ""}


NO_PRICE = {False: "I cannot tell you that: I only know what the companies wrote in their annual reports (10-K) up to now. Share prices, news and forecasts are not in them. I can tell you how {who} has done so far, "
                   "what moved its results, and what it names as its risks.",
            True: "Yeh main nahi bata sakta. Mere paas sirf companies ki salana reports (10-K) hain, aur un mein share ki qeemat, khabrein ya aane wale kal ka andaza nahi hota. Main yeh bata sakta hoon ke {who} ne ab tak "
                  "kaisa kiya, us ke nataij kis wajah se badle, aur woh khud kin khatron ka zikr karti hai."}


def outside(question, r):
    who = R.display_name(r["companies"][0]) if r["companies"] else ("koi company" if C.in_urdu(question) else "a company")
    return {"question": question, "answer": NO_PRICE[C.in_urdu(question)].format(who=who), "model": "front door", "cached": False, "structured": False, "comparison": False, "retrieval_matched": False,
            "not_stated": True, "sources": [], "citations": [], "seconds": 0.0, "kind": "outside"}


def no_net(question):
    return {"question": question, "answer": A.NO_NET, "error": "network", "model": None, "cached": False, "structured": False, "comparison": False, "retrieval_matched": False, "not_stated": False,
            "sources": [], "citations": [], "seconds": 0.0}


def answer(question, backend, log=lambda m: None, note=lambda m: None):
    """(entry or None, the reading or None, what was chosen or None). Without an entry the caller goes on with the ordinary pipeline or with the rules."""
    try:
        r = read(question, backend.client, backend.cache, note)
        if not r:
            return None, None, None
        import filing_agent as FA
        to = choose(r, backend.agent)
        if to["way"] == "outside":
            return outside(question, r), r, to
        if to["way"] == "agents":
            return FA.answer(question, backend.retriever, backend.client, backend.cache, backend.agent, plan=to["plan"], log=log, many=to["kind"] == "story", meaning=r["meaning"], chosen=True, assumes=r["assumes"]), r, to
        if to["way"] == "report":
            return RP.answer(question, backend.retriever, backend.client, backend.writers, backend.cache, backend.agent, plan=to["plan"], log=log, kind=to["kind"], asked=to["asked"], assumes=r["assumes"]), r, to
        return None, r, to
    except A.NetworkDown:                                    # the older parts would only guess at the question ("Disney ki halat kharab nahi thi", 2 Jan 2027)
        return no_net(question), None, None


def check(path, client, agent):
    """The share of the questions of a file that reach a tool that is right for them."""
    rows, good = [x.split("|", 1) for x in Path(path).read_text(encoding="utf-8").splitlines() if "|" in x and not x.startswith("#")], 0
    for want, q in rows:
        why = []
        r = read(q.strip(), client, _Nothing(), why.append)
        to = choose(r, agent) if r else {"way": "nothing", "kind": "", "asked": ""}
        got = f"{to['way']} {to['kind']}".strip()
        ok = got in [w.strip() for w in want.split("/")]
        good += ok
        print(f"{'ok   ' if ok else 'WRONG'} {got:<18} {', '.join(r['companies']) if r else '':<28.28} {q.strip()[:80]}" + ("" if ok else f"\n      wanted: {want.strip()} | read as: {json.dumps(r, ensure_ascii=False) if r else ' '.join(why)}"), flush=True)
    print(f"\n{good} of {len(rows)} understood, ${A.SPENT['dollars']:.4f}")
    return good / max(len(rows), 1)


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("questions", nargs="*")
    ap.add_argument("--check", metavar="FILE")
    a = ap.parse_args()
    import api
    A.load_env()
    client, agent = A.make_client(), api.make_agent()
    if a.check:
        sys.exit(0 if check(a.check, client, agent) >= 0.85 else 1)
    for q in a.questions:
        r = read(q, client, _Nothing(), print)
        print(f"\n{q}\n{json.dumps(r, ensure_ascii=False, indent=1)}")
        if r:
            to = choose(r, agent)
            print("->", to["way"], to["kind"], "|", to["asked"])


class _Nothing(dict):
    def put(self, k, v):
        pass


if __name__ == "__main__":
    main()
