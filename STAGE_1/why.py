"""
why.py  -  "Why did profit fall in 2019?" and "What happened to 3M in the last five years?": a long answer with the reasons.

Before (30 Dec 2026) such a question got five passages and four sentences. Now the work is split:
  1. Python works out WHAT moved the result, from the SEC-checked figures: sales, operating costs, tax, the rest, biggest first.
  2. reasons.py gives management's own sentences for exactly these parts, with pages; the retriever adds passages on the question.
  3. The model writes the explanation from both.
  4. Python takes out a point without a source, with a figure that nothing gives, or that says "rose" where the SEC says "fell".

    python STAGE_1/why.py "Why did Boeing lose money in 2019?"
    python STAGE_1/why.py "3M ke sath pichhle 5 saal mein kya hua?"

answer() returns None for every other question; the caller then goes on with answer.answer_one.
"""
import argparse
import re
import sqlite3
import sys
import time

import agent as AG
import analysis as AN
import analyst as AY
import answer as A
import details as D
import query_understanding as Q
import reasons as RS
import retriever as R
import summarize as SM

RESTATED = ("Not like for like: a business left the company, so the FY{y} report shows a smaller FY{b} than the FY{b} report did. The changes above compare with "
            "FY{b} as the FY{y} report shows it; say this, and name the business if a source does")
METRICS = {"net_income": "net income", "revenue": "revenue", "operating_income": "operating income"}
# which sentences of the library explain which part of the move
LIBRARY = {"sales": ("revenue",), "operating costs": ("operating income", "cost", "expense"), "costs and other items before tax": ("income before tax", "operating income", "cost", "expense",
           "interest and other"), "income tax": ("tax",), "interest, investments and other items": ("interest and other",)}
HINDI = (("k[ei] kaa?ran", "ki wajah se"), ("kaa?ran", "wajah"), ("anya", "doosre"), ("mukhya", "aham"), ("sambhavna", "imkan"), ("badhoti", "izafa"), ("uttar-chadhav", "utaar charhao"))
MAX_REASONS, MAX_YEARS = 16, 10
MEANING = re.compile(r"(?m)^\s*(?:#+\s*)?\**\s*(short answer|reasons|year by year|what it means)\s*:?\s*\**\s*:?\s*", re.I)

SYSTEM = """You are a senior equity analyst who explains a company's results to a reader without a finance background.
You get FACTS [D1], computed in Python from SEC data, and SOURCES [S1], [S2] ... from the company's own 10-K filings, mostly
management's own sentences about why a result moved. Write exactly these three parts, with these headings:

**Short answer**
Two or three sentences: what happened, and the one or two causes that mattered most.

**{middle}**
{ask}

**What it means**
Two to four sentences of your own reading: how the causes hang together, whether they look one-off or lasting, and what to watch. Build it
only on what stands above; no new facts.

Rules:
1. Explain in your own plain words, do not copy or quote sentences. After a cause, give the tag of the source that states it.
2. FACTS decide what rose and what fell and which part weighed most. If the question assumes the opposite, say so first.
3. A cause needs a source that states it for that result and that year. If no source gives the reason for a big part, say that the filing
   passages do not explain it. Never join a result with something that merely stands near it.
4. A reason for one segment or region is a reason for that part: name it.
5. Copy every figure exactly, with its unit. Calculate nothing.
6. {years}
7. Write in the language of the question, Latin alphabet only. Roman Urdu is the everyday Urdu of Pakistan: wajah, asar, zyada, kam hona, umeed, aham;
   not Hindi words such as mukhya, sambhavna, badhoti, uttar-chadhav, anya. No investment disclaimer."""
# a year with such a move needs more than the sentences about sales: the charge, the settlement or the sale of a business behind it
BIG_MOVE = 0.05
EVENTS = "{name} fiscal {y} net {result} due to litigation settlement charge, impairment, spin-off, discontinued operations, divestiture, one-time items"
ASK_WHY = ("Reasons", "Four to seven points, the biggest effect first, each starting with \"- **name of the cause:** \", one to three sentences, ending with its source tag.")
ASK_STORY = ("Year by year", "One point for each year that mattered, oldest first, each starting with \"- **FY2020:** \", one to three sentences on what happened and why, ending with its source tag.")


def question_kind(plan):
    """("why" | "story", company, metric) or None when another part of the system answers it."""
    if len(plan.companies) != 1:
        return None
    asked = [m for m in plan.metrics if m in METRICS]
    if plan.intent == "why" and (asked or not plan.metrics):
        return "why", plan.companies[0], asked[0] if asked else "net_income"
    if plan.intent == "trend" and not plan.metrics:
        return "story", plan.companies[0], "net_income"
    return None


def money(v):
    return ("-" if v < 0 else "") + AY.spell(AN.money(abs(v)))


def income_tax(db, company, year):
    f = next((f for f in AY.own_figures(db, company, year) if f["concept"] == AY.TAX), None)
    return (f["before"], f["now"]) if f and f["before"] is not None and f["now"] is not None else None


def parts_of(old, new, tax):
    """What moved net income between two years: [(part, before, now, effect on profit)], the biggest effect first. The effects add up to
    the change of net income exactly; [] when sales or net income is missing."""
    if None in (old.get("revenue"), new.get("revenue"), old.get("net_income"), new.get("net_income")):
        return []
    out, move = [("sales", old["revenue"], new["revenue"], new["revenue"] - old["revenue"])], new["net_income"] - old["net_income"]
    if None not in (old.get("operating_income"), new.get("operating_income")):
        a, b = old["revenue"] - old["operating_income"], new["revenue"] - new["operating_income"]
        out.append(("operating costs", a, b, a - b))
    if tax:
        out.append(("income tax", tax[0], tax[1], tax[0] - tax[1]))
    left = move - sum(x[3] for x in out)
    if abs(left) > 0.005 * max(abs(move), 1):
        out.append(("interest, investments and other items" if any(x[0] == "operating costs" for x in out) else "costs and other items before tax", None, None, left))
    return sorted(out, key=lambda x: -abs(x[3]))


def table_of(parts, y, base):
    if not parts:
        return ""
    show = lambda v: "" if v is None else money(v)
    return "\n".join([f"| What moved profit | FY{base} | FY{y} | Effect on net income |", "|---|---|---|---|"]
                     + [f"| {p[0].upper() + p[1:]} | {show(a)} | {show(b)} | {'+' if d > 0 else ''}{money(d)} |" for p, a, b, d in parts])


def moved(name, metric, old, new, base, y):
    return f"{name}'s {AY.moved(METRICS[metric], old, new, money)} (FY{base} to FY{y})."


def pick(rows, lines, want):
    """The best sentences for some results: the whole company first, then those with a figure, then by their order in the filing."""
    mine = [r for r in rows if r["line"] in lines]
    return sorted(mine, key=lambda r: (-r["whole"], not re.search(r"\d\s?%|\$", r["sentence"]), lines.index(r["line"])))[:want]


def library(company, year, parts, metric, limit):
    """Management's sentences about the parts that moved the result, the biggest part first; [] without reasons.db."""
    if not RS.DB.exists():
        return []
    con = sqlite3.connect(f"file:{RS.DB}?mode=ro", uri=True)
    try:
        con.row_factory = sqlite3.Row
        rows = [dict(r) for r in con.execute("SELECT * FROM reasons WHERE company = ? AND year = ? ORDER BY rowid", (company, year))]
    finally:
        con.close()
    if metric == "revenue":
        return pick(rows, ("revenue",), limit)
    out = pick(rows, ("net income", "income before tax"), 3)
    for i, (part, *_) in enumerate(parts or [("operating costs",), ("sales",), ("income tax",)]):
        out += [r for r in pick(rows, LIBRARY[part], max(2, limit // (2 + i))) if r not in out]
    return out[:limit]


def as_sources(rows, company):
    """Sentences of one page become one source, so a tag opens the page where they stand."""
    pages = {}
    for r in rows:
        pages.setdefault((r["year"], r["page"], r["section"]), []).append(r)
    return [{"company": R.display_name(company), "company_key": company, "year": y, "section": sec, "pages": [p] if p else [], "type": "text", "file_name": rs[0]["file"],
             "text": "\n".join((r["before"] + " " if r["before"] else "") + r["sentence"] for r in rs)} for (y, p, sec), rs in pages.items()]


def searched(retriever, question, company, years, have, want=5):
    try:
        resp = retriever.search(question, top_k=want)
    except Exception:                                      # noqa: BLE001  the library alone still makes an answer
        return []
    known = "\n".join(s["text"] for s in have)
    return [s for s in (A.build_sources(resp["results"]) if resp.get("matched") else []) if s.get("company_key") == company and str(s.get("year")) in years
            and s["text"] not in known]


def checked(text, basis, tags, change):
    """(the three parts without wrong lines, what was taken out)."""
    given = {float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", basis) if x.strip(",")}
    out, gone, middle = [], [], False
    for line in text.split("\n"):
        head = MEANING.match(line)
        if head:
            middle = head[1].lower() in ("reasons", "year by year")
            out += ["", f"**{head[1][0].upper() + head[1][1:].lower()}**"]
            line = line[head.end():]
        if not line.strip():
            continue
        point = re.match(r"\s*(?:[-*\u2022]|\d+[.)])\s+", line)
        good = []
        for sent in re.split(r"(?<=[.!?\]])\s+(?=[A-Z0-9\u201c\"])", line.strip()):
            plain = re.sub(r"\[[SD]\d+\]|\*\*", "", sent)
            wrong = [x for x in D.figures(re.sub(r"\bFY(?=\d)", "", plain)) if not D.is_given(x, given)]
            bad = SM.contradicts(plain.strip(" -:"), change) if change else None
            if wrong or bad or set(re.findall(r"\[([SD]\d+)\]", sent)) - tags:
                gone.append(sent.strip() + (f"  << {', '.join(wrong)} is in no source" if wrong else "  << against the SEC figures" if bad else "  << no such source"))
            else:
                good.append(sent)
        kept = " ".join(good)
        if middle and point and kept and not re.search(r"\[[SD]\d+\]", kept):
            gone.append(kept + "  << no source")
            continue
        if re.sub(r"\*\*[^*]*\*\*|\W", "", kept):
            out.append(kept if not point or re.match(r"\s*(?:[-*\u2022]|\d+[.)])\s", kept) else "- " + kept)
    return "\n".join(out).strip(), gone


def like_for_like(db, company, rows, y):
    """Last year's figures as THIS year's filing shows them. 3M spun off its health care business in 2024: $32.68 billion of the old report
    against $24.57 billion of the new one looked like -25%, and the answer blamed weak demand; like for like sales were flat (30 Dec 2026)."""
    old, own = dict(rows.get(y - 1) or {}), AY.own_figures(db, company, y)
    for m, words in (("revenue", re.compile(r"^(?:Revenue|SalesRevenue)")), ("operating_income", re.compile(r"^OperatingIncomeLoss$"))):
        now = rows[y].get(m)
        found = {f["before"] for f in own if words.search(f["concept"]) and f["before"] and AY.close(f["now"], now, 0.0005)}
        if old.get(m) and len(found) == 1 and not AY.close(next(iter(found)), old[m], 0.02):
            old[m] = found.pop()
            old["restated"] = True
    return old


def decisive(parts, change):
    """Adobe FY2022: operating income rose and net income still fell. So the higher costs are not the reason (sales more than paid for
    them); it lies below operating income, there in the tax. The first answer named the costs (30 Dec 2026). -> a sentence, or None"""
    if not {"operating_income", "net_income"} <= set(change):
        return None
    (oi, oi0), (ni, ni0) = change["operating_income"], change["net_income"]
    below = [p for p in parts if p[0] not in ("sales", "operating costs") and p[3] * (ni - ni0) > 0]
    if (oi - oi0) * (ni - ni0) >= 0 or not below:
        return None
    up = oi > oi0
    return (f"Operating income {'rose' if up else 'fell'} from {money(oi0)} to {money(oi)}, so sales and operating costs together {'helped' if up else 'hurt'}. "
            f"What turned net income {'down' if up else 'up'} is {below[0][0]} ({'+' if below[0][3] > 0 else ''}{money(below[0][3])}).")


def facts_why(name, metric, rows, y, base, parts, change):
    lines = [moved(name, metric, rows[base][metric], rows[y][metric], base, y)]
    if metric == "net_income" and decisive(parts, change):
        lines.append("DECISIVE, start with this: " + decisive(parts, change))
    lines += [moved(name, m, a, b, base, y) for m, (b, a) in change.items() if m in METRICS and m != metric]
    for p, a, b, d in parts if metric != "revenue" else ():
        lines.append(f"{p}: {'' if a is None else f'from {money(a)} to {money(b)}, '}which {'added' if d > 0 else 'took'} {money(abs(d))} {'to' if d > 0 else 'from'} net income")
    return lines


def answer(question, retriever, client, chain, cache, agent, plan=None, log=print):
    t0 = time.time()
    plan = plan or Q.rules_plan(question)
    kind = question_kind(plan)
    if not kind:
        return None
    kind, company, metric = kind
    rows = agent.panel().get(company, {})
    years = sorted(y for y, r in rows.items() if r.get(metric) is not None and r.get("revenue") is not None)
    asked = [y for y in plan.years if y in years]
    if len(years) < 2 or (plan.years and not asked):
        return None
    name, change = R.display_name(company), {}
    if kind == "why":
        y = max(asked) if asked else years[-1]
        base = min(asked) if len(set(asked)) > 1 else y - 1
        if base not in years:
            return None
        if base == y - 1:
            rows = {**rows, base: like_for_like(agent.db, company, rows, y)}
        parts = parts_of(rows[base], rows[y], income_tax(agent.db, company, y) if base == y - 1 else None)
        change = {m: (rows[y][m], rows[base][m]) for m in SM.SUBJECTS if None not in (rows[y].get(m), rows[base].get(m))}
        facts = facts_why(name, metric, rows, y, base, parts, change) + ([RESTATED.format(y=y, b=base)] if rows[base].get("restated") else [])
        srcs = as_sources(library(company, y, parts, metric, MAX_REASONS), company)
        srcs += searched(retriever, question, company, {str(y)}, srcs)
        lead, table = facts[0] + (" " + decisive(parts, change) if metric == "net_income" and decisive(parts, change) else ""), table_of(parts, y, base) if metric != "revenue" else ""
        (middle, ask), covered, only = ASK_WHY, f"FY{y}", f"The question is about FY{y}. Name no other year as the year of these results."
    else:
        span = [y for y in years if y > years[-1] - min(plan.period_years or 5, MAX_YEARS)]
        facts, srcs, notes = [], [], []
        for y in span:
            r, b = rows[y], like_for_like(agent.db, company, rows, y)
            facts.append(f"FY{y}: " + ", ".join(AY.moved(METRICS[m], b[m], r[m], money) if b.get(m) is not None else f"{METRICS[m]} {money(r[m])}" for m in METRICS if r.get(m) is not None)
                         + (". " + RESTATED.format(y=y, b=y - 1) if b.get("restated") else ""))
            if b.get("restated"):
                notes.append(f"FY{y - 1} and FY{y} are not like for like: the FY{y} report shows FY{y - 1} revenue as {money(b['revenue'])}, not "
                             f"{money(rows[y - 1]['revenue'])}, usually because a business was sold or split off. [D1]")
            parts = parts_of(b, r, income_tax(agent.db, company, y)) if b else []
            srcs += as_sources(library(company, y, parts, metric, 5), company)
            margin = [x["net_income"] / x["revenue"] if x.get("revenue") and x.get("net_income") is not None else None for x in (b, r)]
            if b.get("restated") or (None not in margin and abs(margin[1] - margin[0]) >= BIG_MOVE):
                srcs += searched(retriever, EVENTS.format(name=name, y=y, result="loss" if r["net_income"] < 0 else "income"), company, {str(y)}, srcs, 4)
        lead = moved(name, "revenue", rows[span[0]]["revenue"], rows[span[-1]]["revenue"], span[0], span[-1])
        table = "\n".join(["| Year | Revenue | Net income | Net margin |", "|---|---|---|---|"]
                          + [f"| FY{y} | {money(rows[y]['revenue'])} | {money(rows[y]['net_income'])} | {rows[y]['net_income'] / rows[y]['revenue']:.1%} |" for y in span] + ["", *notes])
        (middle, ask), covered = ASK_STORY, f"FY{span[0]}-FY{span[-1]}"
        only = "Say for every loss year what caused the loss. Use the changes given in FACTS, not the difference between two rows of your own."
    if not srcs:
        return None
    for i, s in enumerate(srcs, 1):
        s["tag"] = f"S{i}"
    facts = "\n".join(f"- {x}" for x in facts)
    blocks = "\n\n".join(f"[{s['tag']}] {s['company']} | FY{s['year']} | {s['section']}\n{A.passage_text(s) if s.get('type') == 'table' else s['text']}" for s in srcs)
    prompt = f"FACTS [D1], {name} {covered}:\n{facts}\n\nSOURCES:\n\n{blocks}\n\nQUESTION: {question}"
    system = SYSTEM.format(middle=middle, ask=ask, years=only)
    entry = {"question": question, "kind": kind, "structured": True, "comparison": False, "retrieval_matched": True, "not_stated": False,
             "sources": [{"tag": "D1", "company": name, "year": covered, "section": "SEC-checked figures, computed in Python", "pages": [], "type": "structured", "text": facts}] + srcs}
    key = A.Cache.key("why-v3|" + system, prompt)
    hit = cache.get(key)
    if isinstance(hit, dict) and hit.get("text"):
        text, used, cached = hit["text"], hit.get("model"), True
    else:
        budget, wait = getattr(chain, "max_tokens", None), getattr(chain, "timeout", None)
        chain.max_tokens, chain.timeout = 7000, 150
        try:
            used, text = chain.generate(client, prompt, system=system, log=lambda m: log(f"    ({m})"))
        except (A.DailyQuota, A.NetworkDown) as e:
            net = isinstance(e, A.NetworkDown)
            entry.update(answer=A.NO_NET if net else A.NO_MODEL, model=None, cached=False, citations=[], error="network" if net else "no_model", seconds=round(time.time() - t0, 2))
            return entry
        finally:
            chain.max_tokens, chain.timeout = budget, wait
        cached = False
        if text and not text.endswith(A.TRUNCATED):
            cache.put(key, {"text": text, "model": used})
    text = re.sub(r"\[((?:[SD]\d+)(?:\s*[,;]\s*[SD]\d+)+)\]", lambda m: "".join(f"[{x}]" for x in re.findall(r"[SD]\d+", m[1])),
                  re.sub(r"\[(?:FACTS|F)\]", "[D1]", re.sub(r"[\u3010]\s*([SD]\d+)[^\u3011]*\u3011", r"[\1]", (text or "").translate(A._UNI))))
    for hindi, urdu in HINDI:
        text = re.sub(rf"\b{hindi}\b", urdu, text)
    late = []
    if kind == "why":                                       # "2020 ke liye Boeing ka loss" in an answer about 2019
        for x in re.split(r"(?<=[.!?])\s+|\n", text):
            if max(map(int, re.findall(r"\b(?:FY)?(20\d\d)\b", x)), default=0) > y and re.search(r"\bloss|\bprofit|\bresult|\bnuqsan|\bmunafa", x, re.I):
                text = text.replace(x, re.sub(r"\b(FY)?(20\d\d)\b", lambda m: m[0] if int(m[2]) <= y else (m[1] or "") + str(y), x))
                late.append(x + f"  << another year, written as FY{y}")
    body, gone = checked(text, prompt, {s["tag"] for s in entry["sources"]}, change)
    first, mark, rest = body.partition(f"\n**{middle}**")
    text = f"{lead} [D1]\n\n{first.strip()}" + (f"\n\n{table}" if table else "") + (f"\n\n{mark.strip()}\n{rest.strip()}" if mark else "")
    cited = set(re.findall(r"\[([SD]\d+)\]", text))
    entry.update(answer=re.sub(r"\n{3,}", "\n\n", text), model=used, cached=cached, removed=late + gone, seconds=round(time.time() - t0, 2),
                 citations=[{"tag": s["tag"], "company": s["company"], "year": s["year"], "type": s["type"], "page": A.page_str(s["pages"]), "section": s["section"]}
                            for s in entry["sources"] if s["tag"] in cited])
    return entry


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("question")
    ap.add_argument("--db", default=str(RS.HERE / "facts.db"))
    a = ap.parse_args()
    A.load_env()
    client = A.make_client()
    entry = answer(a.question, R.Retriever(str(RS.HERE / "vector_store")), client, A.build_chain(client), A.Cache(str(RS.HERE / "answer_cache.json")), AG.Agent(a.db))
    if entry is None:
        print("-> not a why question about one company's sales or profit: the ordinary pipeline answers it")
        return
    print(f"\n{entry['answer']}\n\nmodel: {entry['model']}   cached: {entry['cached']}   {entry['seconds']} s\n\nSOURCES")
    for c in entry["citations"]:
        print(f"  [{c['tag']}] {c['company']} {c['year']}  p. {c['page']}  {str(c['section'])[-70:]}")
    for x in entry.get("removed") or []:
        print(f"  TAKEN OUT: {x}")


if __name__ == "__main__":
    main()
