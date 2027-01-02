"""
reports.py  -  the other questions as full reports in the style of company_report.py, each with a picture of its own:

    compare   "Boeing aur Apple ka 5 saal ka muqabla"           two companies face to face, year by year, what made the difference
    why       "2025 mein Boeing ka munafa kyun barha?"          the step from last year's profit to this year's, cause by cause
    sector    "Top 5 technology companies"                      all companies on a map, the top five and the lowest five with their reasons
    measure   "Average net margin of the technology sector"     all companies on one line with average and median
    invest    "Boeing mein invest karun ya nahi?"               a pair of scales: what speaks for it, what against it

The work is split as in company_report.py: Python computes, ranks and decides the view by a fixed rule; reasons.py and the retriever give
management's reasons with their pages; the model writes; Python takes out what nothing supports.

    python STAGE_1/reports.py ask "Top 5 technology companies" "Why did Dell's profit rise?"      writes STAGE_1/eval/reports/*.html, opens them
    python STAGE_1/reports.py facts "Top 5 technology companies"                                  what the model would get; free
"""
import argparse
import csv
import json
import re
import sys
import time
import webbrowser

import agent as AG
import analysis as AN
import analyst as AY
import answer as A
import company_report as C
import main_points as MP
import query_understanding as Q
import report_page as P
import retriever as R
import sector_math as X
import sectors as S
import summarize as SM
import why as W

money, result, blocks, style, clean = C.money, C.result, C.blocks, C.style, C.clean
MAX_SIDES = 3                                             # companies in one comparison
EARNS = re.compile(r"\b(?:earnings?|profits?|munaf[ae]|income)\b", re.I)


class Job:
    """What every report needs; `ask` is one call of the model."""

    def __init__(self, question, retriever, client, chain, cache, agent, log):
        self.question, self.retriever, self.client, self.chain, self.cache, self.agent, self.log = question, retriever, client, chain, cache, agent, log
        self.asked, self.assumes = question, None            # the question in the fixed words of question_reader.py, and what the user takes for a fact
        self.urdu, self.used, self.cached, self.gone = C.in_urdu(question), None, True, []
        self.w = P.WORDS[self.urdu]
        self.t = P.TEXT[self.urdu]

    def ask(self, system, prompt, task, check, srcs, facts):
        """`task` is the question in fixed words, so any wording of it finds the saved report."""
        got, used, hit, gone = C.write(self.client, self.chain, self.cache, system.format(style=style(False)), f"{prompt}\n\nQUESTION: {task}", self.log, False, check, srcs, facts)
        self.used, self.cached, self.gone = used or self.used, self.cached and hit, self.gone + gone
        return got or {}


def tag(srcs):
    for i, s in enumerate(srcs, 1):
        s["tag"] = f"S{i}"
    return srcs


def pct(v):
    return "n/a" if v is None else AY.share(v)


def bullets(lines):
    return "\n".join(f"- {x}" for x in lines)


def industry(company):
    """The SEC's own words for what a company does (sectors.csv)."""
    global _INDUSTRY
    if _INDUSTRY is None:
        try:
            with open(S.CSV_PATH, newline="", encoding="utf-8") as f:
                _INDUSTRY = {r["company"]: r["industry"] for r in csv.DictReader(f)}
        except OSError:
            _INDUSTRY = {}
    return _INDUSTRY.get(company, "")


_INDUSTRY = None


def shown_checks(checks, w):
    return [[s, P.check_text((k, s, v), w)] for k, s, v in checks]


def view_block(job, verdicts, view, change, title=None):
    return {"id": "view", "type": "view", "title": title or job.w["verdict"][verdicts], "lead": view, "change": change}


# ---------- comparison ----------

SIDES = """You are a senior equity analyst. Several companies are compared; first you tell the years of one of them. You get FACTS (figures checked against the SEC) and
SOURCES (sentences of the companies' own 10-K filings).
{style}
JSON: {{"companies": [{{"company": "name as in FACTS", "business": "two sentences: what it does and how it earns its money",
 "years": [{{"year": 2025, "title": "three to six words", "text": "two to four sentences, 35 to 70 words: what happened and why"}}]}}]}}
- one entry for the company of FACTS, with every year of FACTS, the newest first
- the figures stand beside your text, so open with the event that decided the year
- for a company use only its own sources, for a year only sources of that year
- if FACTS name a ONE-OFF item in a year, say plainly what it was and that it will not repeat"""
DIFFERENCE = """You are a senior equity analyst who compares companies for someone who thinks about investing. You get FACTS, the story of the years that is already written,
and the VIEW on each company.
{style}
JSON: {{
 "headline": "at most ten words: the one thing that separates them; no figure",
 "lead": "two sentences: who stands better and the most important reason",
 "summary": "five to seven sentences that hang together: how the two went through these years and why they ended where they are",
 "points": [{{"title": "Sales", "text": "three or four sentences: who is ahead, what is behind it, and whether it lasts"}}, {{"title": "Profit", "text": "..."}},
   {{"title": "Cash", "text": "..."}}, {{"title": "Debt and safety", "text": "..."}}],
 "turning": "three to five sentences: the moment or the cause that made the two go different ways",
 "learn": "two or three sentences: what the weaker one would have to do, and what could endanger the stronger one",
 "view": "four to six sentences that explain the VIEW on each company",
 "change": "two sentences: what would have to happen for this view to change"
}}
- translate the four titles into the language of the answer
- repeat the tags of the story for causes; bring in no new event
- the VIEW is decided by a fixed rule; explain it and never contradict it"""
MEASURED = (("growth", "growth", True), ("margin", "margin", True), ("cash", "cash_share", True), ("debt", "debt", False))


def compare(job, companies, years):
    figs = [f for f in (C.figures(job.agent, c) for c in companies[:MAX_SIDES]) if f]
    if len(figs) < 2:
        return None
    span = max(3, min(years, 5 if len(figs) == 2 else 3))
    # the years of a company are told once, in its own report, and every tool tells the same story: no second version that differs, and one call of the model instead of three
    srcs, facts, views, stories = [], [], [], {f["company"]: MP.saved_years(job.cache, f) for f in figs}
    for f in figs:
        all_rows = f["rows"]
        f["rows"] = all_rows[-span:]
        f["earlier"] = all_rows[-span - 1] if len(all_rows) > span else f["earlier"]
        a, b = C.fact_lines(f)
        facts.append(f"{f['name']} ({f['sector']}):\n" + bullets(list(reversed(a)) + b + [MP.effects(r) for r in reversed(f["rows"]) if MP.deciding(r)]))
        views.append(f"{f['name']}: {C.view_lines(f)}")
        ready = stories[f["company"]]
        if ready:
            ready["years"] = [y for y in ready["years"] if y["year"] in {r["year"] for r in f["rows"]}]
            used = set(re.findall(r"\[(S\d+)\]", ready["business"] + " ".join(y["text"] for y in ready["years"])))
            srcs += [{**s, "was": s["tag"], "company_key": f["company"]} for s in ready["sources"] if s["tag"] in used]
            continue
        mine = C.year_sources(f, 3) + C.event_sources(job.retriever, f, 1)
        srcs += mine + C.thin_years(job.retriever, f, mine)
        srcs += C.asked(job.retriever, f"{f['name']} {f['last']} Item 1 Business overview segments products", f["company"], f["last"], 1, re.compile(r"\bbusiness\b", re.I))
    tag(srcs)
    for c, ready in stories.items():                         # the tags of two reports as one row of numbers
        new = {s.pop("was"): s["tag"] for s in srcs if s["company_key"] == c and "was" in s}
        again = lambda x: re.sub(r"\[(S\d+)\]", lambda m: f"[{new[m[1]]}]" if m[1] in new else "", x)
        if ready:
            ready.update(business=again(ready["business"]), years=[{**y, "text": again(y["text"])} for y in ready["years"]])
    val = lambda f, k: f["me"] and f["me"][k]
    rows, side = [], []
    for k, name, high in MEASURED:
        vals = [val(f, k) for f in figs]
        known = [v for v in vals if v is not None]
        best = (max if high else min)(known) if len(known) == len(vals) else None
        rows.append([{"t": job.t["measure"][name]}] + [{"t": X.show(k, v) if v is not None else job.t["negative"] if k == "debt" and f["rows"][-1]["negative_equity"] else "n/a", "c": "up" if v == best and best is not None else ""}
                                                       for f, v in zip(figs, vals)])
        side.append(f"{X.MEASURES[k][0]}: " + ", ".join(f"{f['name']} {r['t']}" for f, r in zip(figs, rows[-1][1:])))
    text = "FACTS\n\n" + "\n\n".join(facts) + "\n\nSIDE BY SIDE:\n" + bullets(side)
    if job.client is None and job.chain is None:
        return text + "\n\n" + "\n\n".join(views) + "\n\n" + blocks(srcs)
    middle = {k: [next(((n["a"], n["b"]) for key, _, n in f["checks"] if key == k), (None, None)) for f in figs] for k in ("debt", "margin", "growth")}

    def fresh():
        c = C.Check(text + "\n".join(views) + blocks(srcs) + " ".join(y["text"] for s in stories.values() if s for y in s["years"]), text, srcs, {f["company"]: f["rows"] for f in figs})
        c.against_middle = middle
        return c
    check, task = fresh(), f"Compare {' and '.join(f['name'] for f in figs)} over {span} years"
    told = []
    for f, own in zip(figs, facts):
        if stories[f["company"]]:
            told.append({**stories[f["company"]], "company": f["name"]})
            continue
        mine = [s for s in srcs if s.get("company_key") == f["company"]]
        one = job.ask(SIDES, f"FACTS\n\n{own}\n\nSOURCES:\n\n{blocks(mine)}", f"The years of {f['name']}", fresh, mine, own)
        told += [{**x, "company": f["name"]} for x in one.get("companies") or [] if isinstance(x, dict)][:1] if isinstance(one.get("companies"), list) else []
    sides, story = [], []
    for f in figs:
        mine = next((x for x in told if isinstance(x, dict) and _same(x.get("company"), f)), {})
        by_year = {str(x.get("year", "")).replace("FY", ""): x for x in mine.get("years") or [] if isinstance(x, dict)}
        by = {r["year"]: r for r in f["rows"]}
        out = {}
        for r in f["rows"]:
            x, old = by_year.get(str(r["year"]), {}), by.get(r["year"] - 1)
            change = {m: (r[m], old[m]) for m in ("revenue", "net_income")} if old else None
            if stories[f["company"]] and x.get("text"):      # checked when its own report was written
                text_ = C.Said(x["text"])
            else:
                text_ = C.without_opening(check(x.get("text"), year=r["year"], change=change, company=f["company"]))
                text_ = C.Said(MP.finished(text_, r, C.sentences)) if text_ else C.Said(MP.sentence(r)) or C.bare(r, job.urdu)
            out[r["year"]] = {"title": clean(x.get("title")), "text": text_, "net_income": r["net_income"], "revenue": r["revenue"]}
        sides.append({"name": f["name"], "business": C.Said(mine["business"]) if stories[f["company"]] else check(mine.get("business"), own=True, company=f["company"]), "years": out})
        story.append(f"{f['name']}: " + " ".join(f"FY{y}: {o['title']}. {o['text'] if isinstance(o['text'], C.Said) else C.bare(o, False)}" for y, o in sorted(out.items(), reverse=True)))
    two = job.ask(DIFFERENCE, f"{text}\n\n" + "\n\n".join(views) + "\n\nTHE YEARS, ALREADY WRITTEN (repeat their tags):\n" + "\n".join(story), task, fresh, srcs, text)
    every = sorted({y for s in sides for y in s["years"]}, reverse=True)
    verdicts = [C.verdict(f["checks"]) for f in figs]
    page = [{"id": "summary", "type": "text", "title": job.w["summary"], "lead": check(two.get("lead"), own=True), "text": [check(two.get("summary"), own=True)]},
            {"id": "who", "type": "cards", "title": job.t["who"], "items": [{"title": s["name"], "text": s["business"]} for s in sides]},
            {"id": "numbers", "type": "pair", "title": job.t["side"], "charts": [[job.w["sales"], "revenue"], [job.w["profit"], "net_income"]],
             "sides": [{"name": f["name"], "rows": [[r["year"], r["revenue"], r["net_income"]] for r in f["rows"]]} for f in figs],
             "table": {"head": [""] + [f["name"] for f in figs], "rows": rows}, "note": job.t["side_note"]},
            {"id": "points", "type": "items", "title": job.t["points"], "items": check.items(two.get("points"), own=True)},
            {"id": "years", "type": "faces", "title": job.w["years"], "names": [s["name"] for s in sides], "years": [{"year": y, "sides": [s["years"].get(y) for s in sides]} for y in every]},
            {"id": "turning", "type": "text", "title": job.t["turning"], "text": [check(two.get("turning"), own=True), check(two.get("learn"), own=True)]},
            {"id": "scales", "type": "scales", "title": job.w["checks"], "sides": [{"name": f["name"], "verdict": job.w["verdict"][v], "checks": shown_checks(f["checks"], job.w)} for f, v in zip(figs, verdicts)]},
            view_block(job, None, check(two.get("view"), own=True), check(two.get("change"), own=True), " ".join(f"{f['name']}: {job.w['verdict'][v]}." for f, v in zip(figs, verdicts)))]
    hero = {"kind": "faces", "sides": [{"name": f["name"], "company": f["company"], "sector": f["sector"], "rows": [[r["year"], r["margin"]] for r in f["rows"]]} for f in figs]}
    names = " / ".join(f["name"] for f in figs)
    return done(job, "compare", names, ", ".join(dict.fromkeys(f["sector"] for f in figs)), two, page, hero, check, srcs, text, companies=[f["company"] for f in figs],
                trail=job.t["t_years"].format(n=len(every)), tape=figs[0]["peers"], tape_name=figs[0]["sector"],
                daily={f["name"]: {r["year"]: r.get("operating_income") or 0 for r in f["rows"]} for f in figs})


def _same(written, f):
    a = re.sub(r"\W", "", str(written or "")).lower()
    return bool(a) and any(a in b or b in a for b in (re.sub(r"\W", "", f["name"]).lower(), re.sub(r"\W", "", f["company"]).lower()))


# ---------- why ----------

WHY = """You are a senior equity analyst who explains why a company's result moved. You get FACTS (figures checked against the SEC; they decide what rose, what fell and what weighed most)
and SOURCES (sentences of the company's own 10-K filings).
{style}
JSON: {{
 "headline": "at most nine words: the real reason; no figure",
 "lead": "two or three sentences: the direct answer, the biggest cause first. If the question assumes the opposite of FACTS, say so first",
 "before": "two to four sentences: where the company stood the year before, so the reader understands the starting point",
 "causes": [{{"title": "name of the cause", "text": "three to five sentences: what happened, how it reached the profit, and how much it weighed"}}],
 "once": "two to four sentences: which causes come only once and which will last",
 "meaning": "three to five sentences: how the causes hang together and what they say about the business",
 "watch": [{{"title": "...", "text": "one or two sentences: what to look at in the next report, and why"}}]
}}
- four to six causes, the biggest effect on profit first, those that worked against it at the end; two or three points to watch
- a ONE-OFF item in FACTS is a cause of its own, the first one when it is large; name the business that was sold when a source gives it, and say that it will not repeat
- write fully: the causes together are 250 to 450 words
- follow the DECISIVE line of FACTS for the first cause
- sales and costs belong together: more sales are no gain when costs rose more
- a cause must be stated in a source for this year; a reason for one segment is a reason for that segment, so name it
- "once", "meaning" and "watch" are your own reading, but no new event"""


def assumes_other(question, old, new):
    """The question says "fell" and the figure rose, or the other way round."""
    if re.search(r"\b(?:nahi|nahin|nai|not|isn't|doesn't|didn't|hardly)\b(?: \w+){0,3} (?:barh|badh|gir|grow|rise|rising|fall|increas|improv)\w*", question, re.I):
        return ""                                            # "profit kyun nahi barh raha"
    down, up = (re.search(rx, question, re.I) for rx in (r"\b(?:fall|fell|drop\w*|declin\w*|decreas\w*|lower|gir\w*|ghat\w*|kam)\b", r"\b(?:rise|rose|grow|grew|increas\w*|higher|barh\w*|zyada)\b"))
    return " The user believes that it fell; it rose. Say so first." if down and not up and new > old else " The user believes that it rose; it fell. Say so first." if up and not down and new < old else ""


def why(job, plan):
    kind = W.question_kind(plan)
    if not kind or kind[0] != "why":
        return None
    _, company, metric = kind
    f = C.figures(job.agent, company)
    if not f:
        return None
    rows = job.agent.panel()[company]
    years = sorted(y for y, r in rows.items() if r.get("revenue") and r.get("net_income") is not None)
    asked = [y for y in plan.years if y in years]
    if plan.years and not asked:
        return None
    y = max(asked) if asked else years[-1]
    if y - 1 not in years or len(set(asked)) > 1:
        return None
    if metric == "operating_income" and None in (rows[y].get(metric), rows[y - 1].get(metric)):
        metric = "net_income"
    old, new, name = W.like_for_like(job.agent.db, company, rows, y), rows[y], f["name"]
    parts = W.parts_of(old, new, W.income_tax(job.agent.db, company, y), W.sold_business(job.agent.db, company, y))
    C.check_signs(f, job.retriever)
    now, before = (C.one_offs(job.agent.db, company, k, rows) for k in (y, y - 1))
    if metric != "revenue" and not any(o["amount"] > 0 for o in now):
        tax = W.income_tax(job.agent.db, company, y)
        found = W.searched(job.retriever, f"{name} fiscal {y} earnings increased due to gain on the sale or divestiture of a business", company, {str(y)}, [], 8)
        now = (C.said_one_off(found, {"year": y, **new}, tax[1]) if tax else []) + now
    for k, items in ((y, now), (y - 1, before)):
        if any(o["amount"] > 0 for o in items):
            items[:] = C.signed(items, C.evidence(job.retriever, f, k, items), k, k == f["last"])
    steps = C.split_gain([(p, d) for p, _, _, d in parts], now, new["net_income"] - old["net_income"])
    change = {m: (new[m], old[m]) for m in SM.SUBJECTS if None not in (new.get(m), old.get(m))}
    shown = W.METRICS[metric]
    lines = [f"{name}, FY{y} against FY{y - 1}: " + (C.profit_moved(old[metric], new[metric]) if metric == "net_income" else AY.moved(shown, old[metric], new[metric], money))]
    lines += [AY.moved(W.METRICS[m], b, a, money) for m, (a, b) in change.items() if m in W.METRICS and m != metric]
    for k, items in ((y, now), (y - 1, before)):
        for o in items if metric != "revenue" else ():
            lines.append(f"ONE-OFF in FY{k}: a {o['what']} of {money(abs(o['amount']))} is inside the result. The result before tax was {result(o['before_tax'])}; without the item roughly {result(o['without'])}")
    if metric != "revenue":
        lines.append("Effect on net income, biggest first: " + "; ".join(f"{p} {'added' if d > 0 else 'took'} {money(abs(d))}" for p, d in sorted(steps, key=lambda s: -abs(s[1]))))
        eff = dict(steps)
        gain, business = eff.get("gain on selling a business or assets", 0), eff.get("sales", 0) + eff.get("operating costs", 0)
        if gain > 0 and "sales" in eff and "operating costs" in eff:
            lines.append(f"DECISIVE: sales and operating costs belong together; both together {'added' if business > 0 else 'took'} {money(abs(business))}, the sale of a business or assets added {money(gain)}. "
                         + ("So the one-off sale is the MAIN cause and comes first." if gain > business else "So the business itself is the main cause."))
        if eff.get("income tax", 0):
            lines.append(f"Income tax {'added to' if eff['income tax'] > 0 else 'took from'} net income compared with the year before, so tax {'helped' if eff['income tax'] > 0 else 'is NO reason for a higher profit, whatever the tax rate did'}")
        if not now and W.decisive(parts, change):
            lines.append("DECISIVE: " + W.decisive(parts, change))
    if old.get("restated"):
        lines.append(W.RESTATED.format(y=y, b=y - 1))
    mine = [r for r in f["rows"] if r["year"] <= y][-4:]
    lines += C.fact_lines({**f, "rows": mine, "steps": [], "place": {}, "earlier": None, "last": mine[-1]["year"]})[0] if mine else []
    srcs = W.as_sources(W.library(company, y, parts, metric, W.MAX_REASONS), company)
    srcs += W.searched(job.retriever, f"Why did {name}'s {shown} change in {y}?", company, {str(y)}, srcs)
    srcs += W.searched(job.retriever, W.EVENTS.format(name=name, y=y, result="loss" if new["net_income"] < 0 else "income"), company, {str(y)}, srcs, 4)
    for o in now[:1]:
        srcs += C.one_off_sources(job.retriever, f, y, o, srcs)
    srcs += W.as_sources(W.library(company, y - 1, None, metric, 4), company)[:2]
    tag(srcs)
    text = f"FACTS, {name}:\n{bullets(lines)}"
    if job.client is None and job.chain is None:
        return text + "\n\n" + blocks(srcs)
    tax_way = dict(steps).get("income tax", 0) if metric != "revenue" else 0
    fresh = lambda: C.Check(text + blocks(srcs), text, srcs, {company: f["rows"]}, tax=(tax_way > 0) - (tax_way < 0))
    def checked():
        c = fresh()
        c.prior = y - 1
        return c
    check, up = checked(), AY.moved(shown, old[metric], new[metric], money)
    asks = f"Why did {name}'s {shown} move in FY{y}? ({up})"
    said = {"rose": "Why did it rise?", "fell": "Why did it fall?"}.get(job.assumes, job.question)
    wrong_way = assumes_other(said, old[metric], new[metric])
    got = job.ask(WHY, f"{text}\n\nSOURCES:\n\n{blocks(srcs)}", asks + wrong_way, checked, srcs, text)
    causes = check.items(got.get("causes"), change=change)
    way, check.tax = check.tax, 0                            # "before" speaks of the year before: "that result was lifted by a $9.1 billion tax benefit" (Charter)
    earlier = check(got.get("before"), own=True)
    check.tax = way
    one = next(iter(now), None) if metric != "revenue" else None
    lead = check(got.get("lead"), change=change, own=True)
    if wrong_way and got:                                    # said by Python, so that it never depends on the model: "Meta ka profit 2022 mein itna kyun barh gaya?" (it fell)
        lead = C.Said(f"The question has it the wrong way round: in FY{y} {name}'s {up} [D1]. {lead}".strip())
    page = [{"id": "summary", "type": "text", "title": job.t["short"], "lead": lead, "text": [earlier]}]
    if metric != "revenue" and steps:
        page.append({"id": "steps", "type": "steps", "title": job.w["steps_title"].format(year=y), "text": job.w["steps_text"], "last": y, "before": old["net_income"], "now": new["net_income"], "steps": [list(s) for s in steps],
                     "once": P.one_off_text(one, job.w) if one else "", "note": job.w["restated"] if old.get("restated") else ""})
    page += [{"id": "causes", "type": "items", "title": job.t["causes"], "items": causes, "numbered": True},
             {"id": "once", "type": "text", "title": job.t["once"], "text": [check(got.get("once"), own=True)]},
             {"id": "years", "type": "cols", "title": job.t["around"].format(year=y), "charts": [[job.w["sales"], [[r["year"], r["revenue"]] for r in f["rows"] if r["year"] <= y]], [job.w["profit"], [[r["year"], r["net_income"]] for r in f["rows"] if r["year"] <= y]]]},
             {"id": "meaning", "type": "view", "title": job.t["meaning"], "lead": check(got.get("meaning"), own=True), "items": check.items(got.get("watch"), own=True), "cap": job.t["watch"], "plain": True}]
    hero = {"kind": "steps", "last": y, "before": old["net_income"], "now": new["net_income"], "steps": [list(s) for s in steps]} if metric != "revenue" and steps else \
        {"kind": "area", "rows": [[r["year"], r["revenue"]] for r in f["rows"] if r["year"] <= y]}
    return done(job, "why", name, f["sector"], got, page, hero, check, srcs, text, companies=[company], trail=job.t["t_why"].format(a=y - 1, b=y), tape=f["peers"], tape_name=f["sector"])


# ---------- sector: top and lowest ----------

SECTOR = """You are a senior equity analyst who explains a ranking of companies to someone without a finance background. You get FACTS (computed and ranked in Python from SEC figures)
and SOURCES (sentences of the companies' own 10-K filings).
{style}
JSON: {{
 "headline": "at most ten words: what the ranking shows; no figure",
 "lead": "two sentences: who leads and what the leaders have in common",
 "summary": "five to seven sentences: what divides the strong from the weak ones in this group, and what is behind it",
 "top": [{{"company": "name as in FACTS", "text": "three to five sentences, 45 to 85 words: what it sells, why it stands there, what drove its last year, and how solid that is"}}],
 "low": [{{"company": "...", "text": "three to five sentences, 45 to 85 words: what it sells, what holds it back, whether that looks passing or lasting, and what would turn it"}}],
 "average": "two to four sentences on the typical company of the group: what the median says, and why the average differs from it",
 "view": "four to six sentences: what this means for someone who thinks about investing in this group",
 "watch": [{{"title": "...", "text": "one or two sentences"}}]
}}
- "top" and "low" hold every company that FACTS list under TOP and LOWEST, in that order
- every company has sources of its own: each text of "top" and "low" names at least one cause from them, with its tag
- for a company use only its own sources; what a company sells needs no tag, a cause of its result does
- the VIEWS on the companies are decided by a fixed rule; never contradict them. Two or three points to watch"""


def focus_of(question, plan):
    """What the companies are ranked by: "invest" | "loss" | "profit" | "last" | "growth" | "score"."""
    if plan.intent == "advice":
        return "invest"
    if Q.LOSS.search(question) and not AG.GROWTH.search(question):
        return "loss"
    if AG.GROWTH.search(question) or "revenue" in plan.metrics:
        if EARNS.search(question) and "revenue" not in plan.metrics:
            return "profit"
        return "last" if plan.period_years == 1 or not plan.sectors else "growth"
    return "score"


def listed(names):
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def ranking_answer(focus, group, order, top, lost):
    """(headline, first sentence) of a ranking, by Python: "Restaurant profits split between scale and cost pressure" is no answer to "which ones are losing money?" (31 Dec 2026)."""
    n = len(order)
    if focus == "loss":
        if lost:
            names = [r["name"] for r in lost]
            head = f"{names[0]} is the only one losing money" if len(names) == 1 else f"{listed(names)} are losing money" if len(names) < 4 else f"{len(names)} of {n} companies are losing money"
            return head, f"{listed(names)} had a loss in the latest year; the other {n - len(names)} of {n} companies made a profit."
        return "None of these companies is losing money", f"None of the {n} companies in {group} had a loss in its latest year. {top[0]['name']} made the smallest profit, {result(top[0]['net_income']).replace('a profit of ', '')}."
    names = [r["name"] for r in top]
    what = {"growth": "grow fastest", "last": "grew fastest last year", "profit": "raised their profit the most", "invest": "have the best figures for investing"}.get(focus, "stand strongest")
    return f"{listed(names[:3])} {what}", f"The first {len(names)} of {n} companies in {group} are {listed(names)}."


def place_answer(question, r, rows, key, sector):
    """"Yes, ..." or "No, ...": the first sentence of "Is Boeing's net margin above the sector average?", by Python; some drafts compared with the median only."""
    avg, med, _ = X.middle(rows, key)
    words = X.MEASURES[key][0]
    side = lambda other: "equal to" if X.show(key, r[key]) == X.show(key, other) else "above" if r[key] > other else "below"
    said = side(avg)
    above, below = re.search(r"\b(?:above|higher|better|more than|beats?|zyada|upar|behtar)\b", question, re.I), re.search(r"\b(?:below|lower|worse|less than|kam|neeche)\b", question, re.I)
    start = ""
    if re.match(r"\s*(?:is|are|does|do|has|was|kya)\b", question, re.I) and bool(above) != bool(below):
        start = "Yes. " if said == ("above" if above else "below") else "No. "
    at, of = X.place(rows, key, r["company"])
    return (f"{start}{r['name']}'s {words} is {X.show(key, r[key])}, {said} the {sector} average of {X.show(key, avg)}. The company in the middle of the sector has {X.show(key, med)}, "
            f"and {r['name']} is number {at} of {of}.")


def below_the_line(raw, years):
    """A net margin that moved, or stands, without the daily business: a tax item, a business sold, a gain on shares. Carlisle's fall from 26.2% to 14.8% was explained with lower volumes, Palo Alto's from
    32.1% to 12.3% with higher staff costs, and Comcast's rise was not explained at all (found while reading all answers, 1 Jan 2027)."""
    if len(years) != 2 or any(raw[y].get("operating_income") is None for y in years):
        return []
    (na, oa), (nb, ob) = ((raw[y]["net_income"] / raw[y]["revenue"], raw[y]["operating_income"] / raw[y]["revenue"]) for y in years)
    moved = abs((nb - na) - 0.8 * (ob - oa)) > 0.04
    if not moved and not (ob > 0 and nb > 0.95 * ob):
        return []
    what = (f"The net margin moved from {pct(na)} to {pct(nb)}, but the operating margin only from {pct(oa)} to {pct(ob)}" if moved else
            f"The net margin of {pct(nb)} is about as high as the operating margin of {pct(ob)}, although interest and taxes normally take a part")
    return [f"BELOW THE DAILY BUSINESS: {what}. So an item outside the daily business decides here: a tax item, a business sold or a gain or loss on investments. Say this first in the reasons, name the item "
            "only if a source of this company names it, and never explain this change with sales, volumes or running costs"]


def table_rows(job, companies, years):
    """(one dict per company with figures, checks and score; names left out)."""
    rows, missing = X.group(job.agent, companies, years)
    panel = job.agent.panel()
    med, sectors = {}, {}
    for s in S.all_sectors():
        inside = [r for r in rows if r["company"] in set(S.companies_in(s, job.agent.db))]
        if not inside:
            continue
        whole = inside if len(inside) >= len(S.companies_in(s, job.agent.db)) - 2 else X.group(job.agent, S.companies_in(s, job.agent.db), years)[0]
        med[s] = {k: X.middle(whole, k)[1] for k in ("margin", "growth", "debt")}
        sectors.update({r["company"]: s for r in inside})
    score = {r["company"]: r["score"] for r in AN.scorecard(panel, [r["company"] for r in rows], years)["ranking"]}
    for r in rows:
        raw = panel[r["company"]]
        have = sorted(y for y in raw if raw[y].get("revenue") and raw[y].get("net_income") is not None)[-5:]
        five = []
        for y in have:
            v = AN.year_row(raw[y])
            five.append({"year": y, "revenue": v["revenue"], "net_income": v["net_income"], "fcf": v["fcf"], "margin": v["net_margin"], "leverage": v["leverage"], "negative_equity": v["negative_equity"]})
        r["sector"], r["score"], r["rows"] = sectors.get(r["company"]), score.get(r["company"], 0), five
        r["one_off"] = C.one_offs(job.agent.db, r["company"], have[-1], raw) if have else []
        r["checks"] = C.weigh(five, r["one_off"], r, med.get(r["sector"], {})) if five else []
        r["view"] = C.verdict(r["checks"])
        r["net_income"], r["ni_before"] = (five[-1]["net_income"], five[-2]["net_income"]) if len(five) > 1 else (five[-1]["net_income"] if five else None, None)
        r["profit_step"] = (r["net_income"] - r["ni_before"]) / r["revenue"] if None not in (r["net_income"], r["ni_before"]) and r["revenue"] else None
    return rows, missing


def order_by(rows, focus):
    if focus == "loss":
        return sorted((r for r in rows if r["net_income"] is not None), key=lambda r: r["net_income"])
    if focus == "invest":
        rank = {"yes": 2, "wait": 1, "no": 0}
        return sorted(rows, key=lambda r: (-rank[r["view"]], -sum(s for _, s, _ in r["checks"]), -r["score"]))
    key = {"profit": "profit_step", "last": "last", "growth": "growth", "score": "score"}[focus]
    return sorted((r for r in rows if r[key] is not None), key=lambda r: -r[key])


def reason_shown(r, focus):
    if focus in ("loss", "profit"):
        return f"net income {result(r['net_income'])}" + (f", {result(r['ni_before'])} the year before" if r["ni_before"] is not None else "")
    if focus == "last":
        return f"sales growth of the last year {pct(r['last'])}"
    if focus == "growth":
        return f"sales growth per year {pct(r['growth'])}"
    return f"score {r['score']:.0f} of 100" if focus == "score" else "view: " + P.WORDS[False]["verdict"][r["view"]]


def _no_false_loss(text, r, check):
    """"Workday posted a loss after a restructuring charge" with a net margin of 7.3% (31 Dec 2026)."""
    kept = []
    for s in C.sentences(str(text or "")):
        if (r["net_income"] or 0) > 0 and C.FALSE_LOSS.search(s) and not re.search(r"\b20\d\d\b", s):
            check.gone.append(f"{s}  << it made a profit")
        else:
            kept.append(s)
    return " ".join(kept)


def sector(job, plan):
    years = plan.period_years if plan.period_years and plan.period_years > 1 else 5
    companies = sorted({c for s in plan.sectors for c in S.companies_in(s, job.agent.db)}) if plan.sectors else job.agent.all_companies()
    if not plan.sectors and plan.unknown_sectors:
        return None
    rows, missing = table_rows(job, companies, years)
    focus = focus_of(job.asked, plan)
    order = order_by(rows, focus)
    if len(order) < 4:
        return None
    n = max(1, min(AG.top_n(job.asked), 10, len(order) // 2))
    if focus == "loss":                                      # who loses money: those with a loss, or the smallest profits when nobody has one
        lost = [r for r in order if r["net_income"] < 0]
        top, low = (lost or order)[:max(n, 5)], [r for r in reversed(order) if r["net_income"] >= 0][:n]
    else:
        lost, top, low = [], order[:n], order[-n:]
    group = " + ".join(plan.sectors) or job.t["all"].format(n=len(rows))
    med = {k: X.middle(rows, k) for k in ("growth", "last", "margin", "cash", "debt")}
    say = lambda r: (f"{r['name']} ({industry(r['company']) or r['sector']}), FY{r['year']}: {reason_shown(r, focus)}; sales growth per year {pct(r['growth'])}, last year {pct(r['last'])}; net margin {pct(r['margin'])}; "
                     f"free cash flow {pct(r['cash'])} of sales" + (f"; loss in {', '.join('FY%d' % x['year'] for x in r['rows'] if x['net_income'] < 0)}" if any(x["net_income"] < 0 for x in r["rows"]) else "")
                     + "".join(f"; ONE-OFF: a {o['what']} of {money(abs(o['amount']))} is inside the last result" for o in r["one_off"][:1])
                     + (f"; a large acquisition lifted sales in FY{r['bought'][-1]}" if r["bought"] else "") + f". VIEW: {P.WORDS[False]['verdict'][r['view']]}")
    how = P.TEXT[False]["focus"][focus]
    names = {"TOP": top, "LOWEST": low} if focus != "loss" else {"TOP (they lose money)" if lost else "TOP (nobody had a loss; these earned the least)": top, "LOWEST (the biggest profits, for contrast)": low}
    facts = [f"{group if plan.sectors else 'All companies'}: {len(rows)} companies, ranked by {how}"] + [
        f"{X.MEASURES[k][0]}: median {X.show(k, med[k][1])}, average {X.show(k, med[k][0])}" + (f". {X.pulled(rows, k)}" if X.pulled(rows, k) else "") for k in ("growth", "margin") if med[k][2]]
    facts += [f"With a loss in the latest year: {', '.join(r['name'] for r in rows if (r['net_income'] or 0) < 0) or 'none'}"]
    text = "FACTS\n" + bullets(facts) + "".join(f"\n\n{k}:\n" + "\n".join(f"{i}. {say(r)}" for i, r in enumerate(v, 1)) for k, v in names.items())
    srcs = []
    for r in dict((r["company"], r) for r in top + low).values():
        srcs += W.as_sources(W.library(r["company"], r["year"], None, "revenue" if focus in ("last", "growth") else "net_income", 5), r["company"])[:3 if len(top) <= 5 else 2]
        if focus in ("last", "growth"):
            srcs += [s for s in W.as_sources(W.library(r["company"], r["year"], None, "net_income", 3), r["company"])[:1] if s["text"] not in {x["text"] for x in srcs}]
        elif (r["net_income"] or 0) < 0 or r["one_off"]:
            srcs += W.searched(job.retriever, W.EVENTS.format(name=r["name"], y=r["year"], result="loss" if (r["net_income"] or 0) < 0 else "income"), r["company"], {str(r["year"])}, srcs, 3)[:1]
    tag(srcs)
    if job.client is None and job.chain is None:
        return text + "\n\n" + blocks(srcs)
    def fresh():
        c = C.Check(text + blocks(srcs), text, srcs)
        c.table = rows
        c.rows = {r["company"]: {str(y["year"]): y for y in r["rows"]} for r in rows}      # Texas Roadhouse: "profit fell to $405.6 million" beside $414.3 million everywhere else
        return c
    check = fresh()
    got = job.ask(SECTOR, f"{text}\n\nSOURCES:\n\n{blocks(srcs)}", f"Rank the companies of {group if plan.sectors else 'all sectors'} by {how}: top {n} and lowest {n}", fresh, srcs, text)

    def said(part, chosen):
        out, told = [], [x for x in got.get(part) or [] if isinstance(x, dict)] if isinstance(got.get(part), list) else []
        for r in chosen:
            x = next((x for x in told if _same(x.get("company"), r)), {})
            told_text = _no_false_loss(x.get("text"), r, check)
            out.append({"title": r["name"], "line": [[y["year"], y["net_income"]] for y in r["rows"]], "figures": [[job.t["measure"]["growth"], pct(r["growth"])], [job.t["measure"]["last"], pct(r["last"])], [job.t["measure"]["margin"], pct(r["margin"])]]
                        + ([[job.w["profit"], money(r["net_income"])]] if focus in ("loss", "profit") else []), "verdict": job.w["verdict_short"][r["view"]], "side": r["view"],
                        "text": check(told_text, company=r["company"], change={"revenue": (r["revenue"], r["before"])} if r["before"] else None) or C.bare({"net_income": r["net_income"] or 0, "revenue": r["revenue"]}, job.urdu)})
        return out
    cell = lambda k, v: {"t": X.show(k, v), "v": v, "c": "down" if v is not None and v < 0 else ""}
    table = {"head": [job.t["company"]] + [job.t["measure"][k] for k in ("growth", "last", "margin", "cash_share", "debt")] + [job.w["view"]], "sort": True,
             "rows": [[{"t": r["name"]}, cell("growth", r["growth"]), cell("last", r["last"]), cell("margin", r["margin"]), cell("cash", r["cash"]), {**cell("debt", r["debt"]), "c": ""},
                       {"t": job.w["verdict_short"][r["view"]], "v": {"yes": 2, "wait": 1, "no": 0}[r["view"]], "c": {"yes": "up", "no": "down"}.get(r["view"], "")}] for r in order]}
    points = [{"n": r["name"], "x": r["growth"], "y": r["margin"], "g": 1 if r in top else -1 if r in low else 0} for r in rows if None not in (r["growth"], r["margin"])]
    chart = {"points": points, "mx": med["growth"][1], "my": med["margin"][1]}
    tops, lows = (job.t["losers"] if lost else job.t["smallest"], job.t["winners"]) if focus == "loss" else (job.t["top"].format(n=len(top)), job.t["low"].format(n=len(low)))
    if got:
        got["headline"], first = ranking_answer(focus, group, order, top, lost)
    page = [{"id": "summary", "type": "text", "title": job.w["summary"], "lead": C.Said(f"{first} {check(got.get('lead'), own=True)}".strip()) if got else "", "text": [check(got.get("summary"), own=True)]},
            {"id": "map", "type": "map", "title": job.t["map"], "text": job.t["map_text"], **chart},
            {"id": "top", "type": "ranked", "title": tops, "items": said("top", top), "note": job.t["ranked"].format(how=job.t["focus"][focus])},
            {"id": "low", "type": "ranked", "title": lows, "items": said("low", low), "low": focus != "loss"},
            {"id": "average", "type": "strip", "title": job.t["average"], "text": job.t["average_text"], "said": check(got.get("average"), own=True),
             "lines": [{"cap": job.t["measure"][k], "avg": med[k][0], "med": med[k][1], "points": [{"n": r["name"], "v": r[k]} for r in rows if r[k] is not None]} for k in ("margin", "growth") if med[k][2]]},
            {"id": "all", "type": "table", "title": job.t["everyone"].format(n=len(rows)), **table, "note": job.t["missing"].format(names=", ".join(missing)) if missing else ""},
            {"id": "view", "type": "view", "title": job.t["for_you"], "lead": check(got.get("view"), own=True), "items": check.items(got.get("watch"), own=True), "cap": job.t["watch"]}]
    return done(job, "sector", group, job.t["n_companies"].format(n=len(rows)), got, page, {"kind": "map", **chart}, check, srcs, text, companies=[r["company"] for r in top], sector=plan.sectors[0] if len(plan.sectors) == 1 else None,
                trail=job.t["t_companies"].format(n=len(rows)), tape=[[r["name"], r["margin"]] for r in X.ranked(rows, "margin")][:30], tape_name=group)


# ---------- average, place, stable, sectors side by side ----------

MEASURE = """You are a senior equity analyst who explains one figure across a group to someone without a finance background. You get FACTS (computed in Python from SEC figures; the first
line is the answer) and SOURCES (sentences of the companies' own 10-K filings).
{style}
JSON: {{
 "headline": "at most ten words: the answer; no figure",
 "lead": "two or three sentences: the answer to the question with its figures from the first line of FACTS",
 "explain": "three to five sentences: what this figure means in everyday words, and why average and median differ or what the comparison really says",
 "companies": [{{"company": "name", "text": "three or four sentences: what in its business explains its place"}}],
 "meaning": "four to six sentences: what the leaders have in common, whether the distance looks lasting, and what an investor learns from it",
 "watch": [{{"title": "...", "text": "one or two sentences"}}]
}}
- "companies" holds exactly these: {{names}}
- every company has sources of its own: each text of "companies" names at least one cause from them, with its tag, and never repeats only the figures
- for a company use only its own sources, never those of another; what it sells needs no tag; two or three points to watch
- the difference of two percentages is in points"""


# "The question was about sectors: every sector belongs into the answer, with one company of each, and then the comparison" (Hifza, 31 Dec 2026).
SECTORS = """You are a senior equity analyst who compares whole sectors for someone without a finance background. You get FACTS (computed in Python from SEC figures; the first line is
the answer) and SOURCES (sentences of the 10-K filings of one company of each sector: the one that is ahead in it).
{style}
JSON: {{
 "lead": "two or three sentences: the direct answer to the question, which sector comes first, which comes next and which is last, with two figures at most",
 "explain": "four to six sentences: what divides the sectors at the top from those in the middle and at the end; name sectors, not companies",
 "companies": [{{"company": "name", "text": "three or four sentences about its SECTOR: what the companies of this sector sell and why such a business moves at this pace; then this company as the example, with what drove it; then how the sector stands against the others"}}],
 "meaning": "four to six sentences: what the comparison of all sectors teaches an investor, and whether the order looks lasting",
 "watch": [{{"title": "...", "text": "one or two sentences: about a sector"}}]
}}
- "companies" holds exactly these, one for each sector, in this order: {{names}}
- begin each text with the name of the sector. One company is an example of its sector, never the proof for all of it; say when it is far ahead of the typical company
- each text names at least one cause from the company's own SOURCES, with its tag; how a kind of business works in general needs no tag; two or three points to watch
- the difference of two percentages is in points"""


def sector_headline(key, first, last, n, steady, low):
    """The answer to the question itself, by Python: "Technology grows far faster than consumer goods" left the reader asking why consumer goods."""
    if steady:
        return f"{first} has the steadiest growth"
    if n == 2:
        return f"{first} {'grows faster' if key in ('growth', 'last') else 'has less debt' if key == 'debt' else 'keeps more of each sale'} than {last}"
    if key in ("growth", "last"):
        return f"{first} is the {'slowest' if low else 'fastest'}-growing sector"
    return f"{first} {'has the least debt' if key == 'debt' and not low else 'has the most debt' if key == 'debt' else 'keeps the least of each sale' if low else 'keeps the most of each sale'}"


def cells(markdown):
    """A table of sector_math.py as rows of cells."""
    rows = [[re.sub(r"\*\*", "", c).strip() for c in line.strip().strip("|").split("|")] for line in markdown.split("\n") if line.startswith("|") and not line.startswith("|---")]
    return rows[0], rows[1:]


def number(t):
    m = re.fullmatch(r"([+-]?)\$?([\d.,]+)(%|x| points)?", t)
    return float(m[1] + m[2].replace(",", "")) if m else None


def measure(job, plan, kind):
    year = plan.years[0] if len(plan.years) == 1 and plan.years[0] in Q.COVERED_YEARS else None
    found = X.ABOUT[kind](job.agent, job.asked, plan, year)
    if not found:
        return None
    lead, more, tab, facts, speak, key, rows, missing = found
    head, body = cells(tab)
    sectors = []                                              # [(sector, its figures, the company ahead in it)], in the order of the answer
    if kind == "sectors":
        low = bool(X.LOWEST.search(job.asked)) and not X.STABLE.search(job.asked)
        for name in ([b[0] for b in body][::-1] if low else [b[0] for b in body]):
            x = X.sector_row(job.agent, name, year=year)
            sectors.append((name, x, X.ranked(x["rows"], key)[0]))
        speak = [r for _, _, r in sectors]
        facts = facts + ["Order of the sectors: " + "; ".join(f"{i}. {n} ({X.show(key, x[key])}), example {r['name']} ({X.show(key, r[key])})" for i, (n, x, r) in enumerate(sectors, 1))]
    speak = list(dict((r["company"], r) for r in speak).values())
    srcs = X.sources(speak, key)
    if len(speak) > 5:                                        # three sentences for each of ten companies are enough
        srcs = [s for r in speak for s in [s for s in srcs if s["company_key"] == r["company"]][:3]]
    tag(srcs)
    if kind == "company":                                     # Boeing's margin of 2.5% exists only through a sale
        c = plan.companies[0]
        raw = job.agent.panel()[c]
        have = sorted(y for y, v in raw.items() if v.get("revenue") and v.get("net_income") is not None)[-2:]
        if len(have) == 2:
            a, b = (raw[y]["net_income"] / raw[y]["revenue"] for y in have)
            facts = facts + [f"The net margin itself {'rose' if b > a else 'fell'} from {pct(a)} in FY{have[0]} to {pct(b)} in FY{have[1]}"]
        facts = facts + below_the_line(raw, have)
        facts = facts + [f"ONE-OFF in FY{y}: a {o['what']} of {money(abs(o['amount']))} is inside the result of {R.display_name(c)}; without it the result before tax would have been roughly {result(o['without'])}. Say so"
                         for y in [max(k for k, v in raw.items() if v.get("revenue") and v.get("net_income") is not None)] for o in C.one_offs(job.agent.db, c, y, raw)[:1]]
    text = "FACTS:\n" + bullets(facts + [m for m in more if m not in facts])
    if job.client is None and job.chain is None:
        return text + "\n\n" + blocks(srcs)
    fresh = lambda: C.Check(text + blocks(srcs), text, srcs)
    check = fresh()
    got = job.ask((SECTORS if sectors else MEASURE).replace("{{names}}", ", ".join(r["name"] for r in speak)), f"{text}\n\nSOURCES:\n\n{blocks(srcs)}", facts[0], fresh, srcs, text)
    told, items = [x for x in got.get("companies") or [] if isinstance(x, dict)] if isinstance(got.get("companies"), list) else [], []
    if sectors and got:
        got["headline"] = sector_headline(key, sectors[0][0], sectors[-1][0], len(sectors), bool(X.STABLE.search(job.asked)), low)
    of = {r["company"]: (n, x) for n, x, r in sectors}
    for r in speak:
        x = next((x for x in told if _same(x.get("company"), r)), {})
        t = check(_no_false_loss(x.get("text"), {"net_income": 1 if (r["margin"] or 0) > 0 else -1}, check), company=r["company"])
        if sectors:
            n, s = of[r["company"]]
            items.append({"title": n, "figures": [[job.t["measure"][X_NAME[key]], X.show(key, s[key])], [r["name"], X.show(key, r[key])]], "text": t or C.Said(f"The typical company of this sector stands at {X.show(key, s[key])}; {r['name']} is ahead with {X.show(key, r[key])}.")})
        elif t:
            items.append({"title": r["name"], "figures": [[job.t["measure"][X_NAME[key]], X.show(key, r[key])]], "text": t})
    me = R.display_name(plan.companies[0]) if kind == "company" else None
    if kind == "sectors":
        names = plan.sectors or S.all_sectors()
        line = [(s, X.sector_row(job.agent, s, year=year)) for s in names]
        points = [{"n": s, "v": x[key]} for s, x in line if x and x[key] is not None]
    else:
        points = [{"n": r["name"], "v": r[key]} for r in rows if r[key] is not None]
    vals = {"rows": [{"v": p["v"]} for p in points]}
    avg, med, _ = X.middle(vals["rows"], "v")
    strip = {"cap": job.t["measure"][X_NAME[key]], "avg": avg, "med": med, "points": points, "me": me or (speak[0]["name"] if kind in ("stable", "order") else None), "times": X.measure_of(key)[1] == "times", "dollars": X.measure_of(key)[1] == "dollars"}
    title = ", ".join(plan.sectors) or (me if me else job.t["ten"])
    begin = check(got.get("lead"), own=True) or C.Said(re.sub(r"\*\*", "", lead))
    if kind == "company" and speak and speak[0][key] is not None:
        own = next((s for s in S.all_sectors() if plan.companies[0] in S.companies_in(s, job.agent.db)), "sector")
        begin = C.Said(" ".join([place_answer(job.asked, speak[0], rows, key, own)] + [s for s in C.sentences(begin) if not C.AMOUNT.search(s) and not re.search(r"\brank|\bnumber \w+ of\b|\b(?:puts?|places?|placing) (?:it|the company)\b|\bIt (?:is|sits|sat) (?:second|third|fourth|fifth|last|near|in the (?:middle|lower|upper))\b", s)]))
    if kind == "average" and got:
        got["headline"] = f"{plan.sectors[0]}: average {X.measure_of(key)[0]} {X.show(key, avg)}, median {X.show(key, med)}"
    page = [{"id": "summary", "type": "text", "title": job.t["short"], "lead": begin, "text": [check(got.get("explain"), own=True)]},
            {"id": "average", "type": "strip", "title": job.t["line"], "text": job.t["average_text"], "lines": [strip]},
            {"id": "top", "type": "ranked", "title": job.t["reason_one" if kind == "company" else "reasons"], "items": items, "plain": True},
            {"id": "all", "type": "table", "title": job.t["figures"], "head": [job.t["heads"].get(h, h) for h in head], "sort": True, "rows": [[{"t": c, "v": number(c), "c": "down" if (number(c) or 0) < 0 else ""} for c in r] for r in body],
             "note": job.t["missing"].format(names=", ".join(missing)) if missing else ""},
            {"id": "view", "type": "view", "title": job.t["meaning"], "lead": check(got.get("meaning"), own=True), "items": check.items(got.get("watch"), own=True), "cap": job.t["watch"], "plain": True}]
    if sectors:                                               # first the table of all sectors, then sector after sector
        page = [page[0], page[1], {**page[3], "title": job.t["all_sectors"]}, {**page[2], "title": job.t["by_sector"], "note": job.t["one_each"], "plain": False}, page[4]]
    company = plan.companies[0] if plan.companies else None
    out = done(job, "measure", title, job.t["measure"][X_NAME[key]], got, [b for b in page if b["type"] != "ranked" or b["items"]], {"kind": "strip", **strip}, check, srcs, text, companies=[r["company"] for r in speak],
                sector=plan.sectors[0] if len(plan.sectors) == 1 else next((s for s in S.all_sectors() if company and company in S.companies_in(s, job.agent.db)), None), sign_of=company,
                trail=job.t["t_companies"].format(n=len(rows)), tape=[[p["n"], p["v"]] for p in sorted(points, key=lambda p: -p["v"])][:30] if X.measure_of(key)[1] == "share" else [], tape_name=title)
    if kind in ("stable", "order") and not out.get("error"):
        out["first"] = (steadiest if kind == "stable" else first_of)(job, plan, rows, key, speak[0])
    return out


def steadiest(job, plan, rows, key, best):
    """The direct answer to "one name that never stumbles", by Python: the name first, and honestly also the years in which its profit fell."""
    g, name, n = best["yearly"], best["name"], len(rows)
    raw = {y: v["net_income"] for y, v in job.agent.panel()[best["company"]].items() if v.get("net_income") is not None}
    down = [f"FY{y}" for y in sorted(g) if y in raw and y - 1 in raw and raw[y] < raw[y - 1]]
    low, high, per = AY.share(min(g.values())), AY.share(max(g.values())), AY.share(best["growth"])
    where = " / ".join(plan.sectors)
    if job.urdu:
        return (f"{name}. {'Is sector' if where else 'In'} ki {n} companies mein is ki sales sab se hamwar barhi hain: FY{best['base']} se har saal ausatan {per}, aur " + ("kisi saal nahi giri" if min(g.values()) >= 0 else "kisi saal khaas nahi giri" if not best["falls"] else f"sirf {', '.join(f'FY{y}' for y in best['falls'])} mein giri")
                + f" [D1]. Sab se kamzor saal mein bhi growth {low} thi, sab se ache mein {high} [D1]. " + (f"Magar munafa har saal nahi barha: {', '.join(down)} mein pichle saal se kam tha [D1]." if down else "Munafa bhi in saalon mein kabhi pichle saal se kam nahi hua [D1]."))
    return (f"{name}. Of {'the' if where else 'all'} {n} companies{' of ' + where if where else ''} its sales grew most evenly: {per} a year on average since FY{best['base']}, and they fell " + ("in no year" if min(g.values()) >= 0 else "in no year by more than a trifle" if not best["falls"] else f"only in {', '.join(f'FY{y}' for y in best['falls'])}")
            + f" [D1]. Its weakest year still brought {low}, its best {high} [D1]. " + (f"Its profit was less even: it was lower than the year before in {', '.join(down)} [D1]." if down else "Its profit, too, never fell below the year before [D1]."))


WHAT = {"growth": ("sales growth per year", "sales ki salana growth"), "last": ("sales growth in the last year", "pichle saal ki sales growth"), "margin": ("net margin", "net margin (har $100 ki sales mein se bacha munafa)"),
        "operating": ("operating margin", "operating margin (rozmarra ke karobar ka munafa, sales ke hisab se)"), "cash": ("free cash flow as a share of sales", "kharchon ke baad bacha cash, sales ke hisab se"),
        "debt": ("debt compared with the owners' money", "malikon ke paise ke muqable qarz"), "sales": ("sales", "sales"), "profit": ("net income", "munafa")}


def first_of(job, plan, rows, key, best):
    """The direct answer to "who has the least debt?", by Python."""
    low = job.asked.endswith("lowest first")
    size = lambda r: {"sales": r.get("revenue"), "profit": None if r["margin"] is None or r.get("revenue") is None else r["margin"] * r["revenue"]}[key] if key in X.SIZES else r[key]
    order = sorted((r for r in rows if size(r) is not None), key=size, reverse=not low)
    show = lambda r: X.show(key, size(r))
    level = [r["name"] for r in order[1:] if show(r) == show(order[0])]
    rest, last, top, where = [r for r in order[1:] if r["name"] not in level][:3], order[-1], order[0], " / ".join(plan.sectors)
    en, ur = WHAT[key]
    if job.urdu:
        cents = f" {show(top)} ka matlab hai: malikon ke har dollar ke muqable company par {float(show(top).rstrip('x')):.2f} dollar ki zimmedariyan hain." if key == "debt" else ""
        both = f"{top['name']}, {' aur '.join(level)} (barabar)" if 0 < len(level) < 4 else top["name"]
        return (f"{both}. {where + ' ki' if where else 'Hamari'} {len(order)} companies mein {ur} {'in' if 0 < len(level) < 4 else 'is'} {'ka' if key in ('debt', 'profit', 'cash') else 'ki' if key in ('growth', 'last', 'sales') else 'ka'} sab se {'kam' if low else 'zyada'} hai: {show(top)} (FY{top['year']}) [D1].{cents} "
                f"Is ke baad {', '.join(f'{r['name']} ({show(r)})' for r in rest)} [D1]. Doosre sire par {last['name']} hai: {show(last)} [D1].")
    both = f"{top['name']}, level with {' and '.join(level)}" if 0 < len(level) < 4 else top["name"]
    return (f"{both}. Of the {len(order)} companies{' of ' + where if where else ''} it has the {'lowest' if low else 'highest'} {en}: {show(top)} (FY{top['year']}) [D1]. "
            f"Next come {', '.join(f'{r['name']} ({show(r)})' for r in rest)} [D1]. At the other end stands {last['name']} with {show(last)} [D1].")


X_NAME = {"growth": "growth", "last": "last", "margin": "margin", "operating": "operating", "cash": "cash_share", "debt": "debt", "sales": "sales_size", "profit": "profit_size"}


# ---------- invest in one company ----------

INVEST = """You are a senior equity analyst. Someone asks whether to invest in one company. A fixed rule on the SEC figures has already decided the VIEW; you explain it so that the reader
understands the decision. You get FACTS, the VIEW with its checks, and SOURCES (sentences of the company's own 10-K filings).
{style}
JSON: {{
 "headline": "at most ten words: the answer and its main reason; no figure",
 "lead": "two or three sentences: the direct answer to the question, with the reason that weighs most",
 "engine": "four to six sentences: how the company earns its money today, what drove the last year, and whether that can go on",
 "for": [{{"title": "...", "text": "two to four sentences: the point, what is behind it, and why it matters for an investor"}}],
 "against": [{{"title": "...", "text": "two to four sentences: what can go wrong or already does, and what it does to the profit"}}],
 "record": "four to six sentences: the last five years as a story, with the turning points and their causes",
 "view": "five to seven sentences: weigh the two sides against each other and say what decides",
 "change": "two or three sentences: which events would change this view",
 "watch": [{{"title": "...", "text": "one or two sentences: a figure or an event to look at in the next report"}}]
}}
- three or four points for it and three or four against it, each special to this company; start with those of the VIEW, then add what SOURCES give
- three points to watch; "view", "change" and "watch" are your own judgement and need no tags, but no new facts either
- never contradict the VIEW; the share price is not part of it, so say nothing about cheap or expensive"""


START = {"yes": "Yes, the figures speak for investing.", "no": "No, do not invest now.", "wait": "Not yet: wait for clearer signs."}


def invest(job, company):
    f = C.figures(job.agent, company)
    if not f:
        return None
    tax = W.income_tax(job.agent.db, company, f["last"])
    last = f["rows"][-1]
    C.check_signs(f, job.retriever)
    if tax and not any(o["amount"] > 0 for o in last["one_off"]):
        found = W.searched(job.retriever, f"{f['name']} fiscal {f['last']} earnings increased due to gain on the sale or divestiture of a business", company, {str(f["last"])}, [], 8)
        said = C.said_one_off(found, last, tax[1])
        if said:
            last["one_off"] = said + last["one_off"]
            f["checks"] = C.weigh(f["rows"], last["one_off"], f["me"], f["median"])
    srcs = [s for s in C.year_sources(f, 2) if s["year"] >= f["last"] - 4]
    _, rest = C.sources(job.retriever, f, only_rest=True)
    events = [s for s in C.event_sources(job.retriever, f, 1) if int(s["year"]) >= f["last"] - 4]
    tag(srcs + events + rest)
    srcs = srcs + events + rest
    text = C.prompt_facts(f)
    view = C.view_lines(f)
    if job.client is None and job.chain is None:
        return f"{text}\n\n{view}\n\n{blocks(srcs)}"
    fresh = lambda: C.Check(text + view + blocks(srcs), text, srcs, {company: f["rows"]}, growth=C.growth_pair(f))
    check = fresh()
    got = job.ask(INVEST, f"{text}\n\n{view}\n\nSOURCES:\n\n{blocks(srcs)}", f"Should I invest in {f['name']}?", fresh, srcs, text)
    v = C.verdict(f["checks"])
    five = f["rows"][-5:]
    begin, engine = check(got.get("lead"), own=True), check(got.get("engine"), own=True)
    sides = check.items(got.get("for"), own=True), check.items(got.get("against"), own=True)
    if got and not MP.mentions(last, " ".join([begin, engine] + [x["text"] for side in sides for x in side])):
        engine = C.Said(f"{engine} {MP.sentence(last)}".strip())                     # Live Nation: the tax bill took most of the profit of 2025, and the advice never said it
    if got and not re.match(r"(?:Yes|No|Not yet|Wait|I would(?: not|n't)? (?:invest|wait))\b", begin):
        begin = C.Said(f"{START[v]} {begin}".strip())
    page = [{"id": "summary", "type": "text", "title": job.t["short"], "lead": begin, "text": [engine]},
            {"id": "scales", "type": "two", "title": job.t["both"], "left": [job.w["for"], sides[0]], "right": [job.w["against"], sides[1]],
             "checks": shown_checks(f["checks"], job.w), "note": job.t["rule"]},
            {"id": "numbers", "type": "cols", "title": job.t["record"], "text": check(got.get("record"), own=True), "charts": [[job.w["profit"], [[r["year"], r["net_income"]] for r in five]], [job.w["cash"], [[r["year"], r["fcf"]] for r in five if r["fcf"] is not None]]]},
            {**view_block(job, v, check(got.get("view"), own=True), check(got.get("change"), own=True)), "items": check.items(got.get("watch"), own=True), "cap": job.t["watch"]}]
    return done(job, "invest", f["name"], f["sector"], got, page, {"kind": "scales", "checks": [[s, P.check_short(k, job.w)] for k, s, _ in f["checks"]], "verdict": job.w["verdict"][v]}, check, srcs, bullets([MP.effects(r) for r in reversed(f["rows"]) if MP.effects(r)]) + "\n" + text + "\n\n" + view, companies=[company],
                trail=job.t["t_checks"].format(n=len(f["checks"])), tape=f["peers"], tape_name=f["sector"])


# ---------- the entry ----------

def done(job, kind, name, under, got, page, hero, check, srcs, facts, companies, trail, tape, tape_name, sector=None, sign_of=None, daily=None):
    if not got:
        return {"error": "no_model"}
    rep = {"kind": kind, "urdu": job.urdu, "question": job.question, "name": name, "under": under, "headline": clean(got.get("headline")), "blocks": [b for b in page if filled(b)], "hero": hero,
           "trail": trail, "peers": [p for p in tape if p[1] is not None], "tape_name": tape_name, "company": sign_of or (companies[0] if kind in ("why", "invest") else ""), "sector": sector or (under if kind in ("why", "invest") else "")}
    left = 0
    if job.urdu:
        rep, left = C.in_roman_urdu(rep, job.client, job.chain, job.cache, job.log)
        for b in rep["blocks"] if daily else ():             # the daily business of a year with an operating profit made no loss, whatever the translation says
            for y in b["years"] if b["type"] == "faces" else ():
                for n, s in zip(b["names"], y["sides"]):
                    if s and (daily.get(n) or {}).get(y["year"], 0) > 0:
                        s["text"] = MP.LOST_URDU.sub(lambda m: f"{m[1]}oz ke karobar ne{m['too'] or ''} pichle saal se kam kamaya", str(s["text"]))
    else:
        rep = C.no_repeats(C.smoothed(rep, False))
    text = P.as_text(rep, job.w)
    cited = set(re.findall(r"\[([SD]\d+)\]", text))
    d1 = {"tag": "D1", "company": name, "year": "", "section": "SEC-checked figures, computed in Python", "pages": [], "type": "structured", "text": facts}
    return {"kind": f"{kind}_report", "answer": text, "report": rep, "stayed_english": left, "companies": companies, "model": job.used, "cached": job.cached, "removed": check.gone + job.gone, "sources": [d1] + srcs,
            "citations": [{"tag": s["tag"], "company": s["company"], "year": s["year"], "type": s["type"], "page": A.page_str(s["pages"]), "section": s["section"]} for s in [d1] + srcs if s["tag"] in cited]}


def filled(b):
    """A part of the page without any text is left out."""
    if b["type"] == "text":
        return bool(b.get("lead") or any(b["text"]))
    return bool(b["items"]) if b["type"] in ("items", "ranked", "cards") else True


def kind_of(question, plan=None):
    """"company" | "compare" | "why" | "sector" | "measure" | "invest", or "": the ordinary pipeline answers it. Rules only, free."""
    plan = plan or Q.rules_plan(question)
    if Q.over_years(question, plan) and not X.question_kind(question, plan):
        return ""                                            # the line through many years: the agents (filing_agent.py)
    if len(plan.companies) == 1 and Q.BOUGHT.search(question) and not plan.metrics:
        return ""                                            # "What did Home Depot buy in 2024 and why?" is no question on its profit
    if C.whole_company(plan):
        return "company"
    if X.question_kind(question, plan):
        return "measure"
    if plan.intent == "why" and (W.question_kind(plan) or ("", ""))[0] == "why":
        return "why"
    if plan.intent == "advice" and len(plan.companies) == 1:
        return "invest"
    if len(plan.companies) >= 2 and "dividends" not in plan.metrics and (plan.intent == "advice" or AG.route(plan) == "compare"):
        return "compare"
    return "sector" if not plan.companies and not (plan.unknown_sectors and not plan.sectors) and AG.route(plan) in ("sector_rank", "advice") else ""


def make(job, plan, kind):
    if kind == "measure":
        return measure(job, plan, X.question_kind(job.question, plan))
    if kind in ("stable", "order", "sectors", "place"):      # chosen by question_reader.py
        return measure(job, plan, "company" if kind == "place" else kind)
    return why(job, plan) if kind == "why" else invest(job, plan.companies[0]) if kind == "invest" else compare(job, plan.companies, plan.period_years or 5) if kind == "compare" else sector(job, plan)


def answer(question, retriever, client, chain, cache, agent, plan=None, log=print, kind=None, asked=None, assumes=None):
    """An entry with a "report" for every question that asks for an analysis; None for all others. `kind`, `asked`, `assumes`: what question_reader.py understood; without them the rules decide."""
    t0 = time.time()
    plan = plan or Q.rules_plan(question)
    kind = {"whole": "company", "company": "place"}.get(kind, kind) if kind else kind_of(question, plan)
    if kind == "company":
        return C.answer(question, retriever, client, chain, cache, agent, plan, log)
    job = Job(question, retriever, client, chain, cache, agent, log)
    job.asked, job.assumes = asked or question, assumes
    AY.complete(agent)
    if not kind:
        return None
    try:
        out = make(job, plan, kind)
    except (A.DailyQuota, A.NetworkDown) as e:
        out = {"error": "network" if isinstance(e, A.NetworkDown) else "no_model"}
    if out is None or isinstance(out, str):
        return out
    if out.get("error"):
        out.update(answer=A.NO_NET if out["error"] == "network" else A.NO_MODEL, model=None, cached=False, citations=[], sources=[], removed=[], kind=f"{kind}_report")
    return {"question": question, "tool": "measure" if kind in ("stable", "order", "sectors", "place") else kind, "structured": True, "comparison": kind in ("compare", "sector"), "retrieval_matched": True, "not_stated": False, **out, "seconds": round(time.time() - t0, 2)}


def file_name(question):
    return re.sub(r"[^A-Za-z0-9]+", "_", question).strip("_")[:60]


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["facts", "ask"])
    ap.add_argument("questions", nargs="+")
    a = ap.parse_args()
    agent = AG.Agent(str(C.HERE / "facts.db"))
    A.load_env()
    retr = R.Retriever(str(C.HERE / "vector_store"))
    if a.cmd == "facts":
        for q in a.questions:
            out = None if C.whole_company(Q.rules_plan(q)) else answer(q, retr, None, None, None, agent)
            print(f"\n##### {q}\n{out if isinstance(out, str) else 'use company_report.py facts, or not a question for a report'}")
        return
    client = A.make_client()
    chain, cache = C.writers(client) or A.build_chain(client), A.Cache(str(C.HERE / "answer_cache.json"))
    C.OUT.mkdir(parents=True, exist_ok=True)
    for q in a.questions:
        e = answer(q, retr, client, chain, cache, agent)
        if e is None or e.get("error"):
            print(f"{q}\n  -> {'no report for this question: the ordinary pipeline answers it' if e is None else e['answer']}")
            continue
        path = C.OUT / f"{file_name(q)}.html"
        path.with_suffix(".json").write_text(json.dumps(e, ensure_ascii=False, indent=1), encoding="utf-8")
        path.write_text(P.page(e), encoding="utf-8")
        print(f"{q}\n  -> {e['kind']}: {len(e['answer'].split())} words, {len(e['citations'])} sources, {len(e['removed'])} sentences taken out, {e['seconds']} s, {e['model']}\n     {path}")
        for x in e["removed"]:
            print(f"     TAKEN OUT: {x[:230]}")
        webbrowser.open(path.as_uri())


if __name__ == "__main__":
    main()
