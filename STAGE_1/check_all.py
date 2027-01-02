"""
check_all.py  -  is every tool good for EVERY company? The examiner may ask anything about any of the 110.

Since 31 Dec 2026 the answers are the full reports of company_report.py and reports.py; each one is also saved as its page in eval/reports/all.

For each company: one number, the company analysis, "should I invest", "why did profit move" and its place in the sector; every company also
stands in a comparison with another one of its sector. For each sector: top 5, average, stable growth, losses, fastest growth.
Then the questions over all sectors and the teacher's own 13. Half of the questions are in Roman Urdu.

    python STAGE_1/check_all.py check                  free: does each question reach the right tool, and are the numbers there?
    python STAGE_1/check_all.py run --tool sir         asks the questions of one tool (sir, sector, place, pair, advice, why, number, company)
    python STAGE_1/check_all.py run                    all of them, tool by tool; stopped? the same command goes on
    python STAGE_1/check_all.py run --tool pair --only Dell,Intel --again
    python STAGE_1/check_all.py page                   the answers as a web page, for reading and marking

The run stops by itself when it has spent --budget dollars (2.00). Answers: STAGE_1/eval/all_answers.json, page: STAGE_1/eval/all_answers.html
"""
import argparse
import collections
import concurrent.futures as cf
import copy
import json
import logging
import os
import re
import sys
import threading
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import agent as AG                                         # noqa: E402
import analyst as AY                                       # noqa: E402
import answer as A                                         # noqa: E402
import answers_page                                        # noqa: E402
import company_report as CR                                # noqa: E402
import eval_why as EW                                      # noqa: E402
import financials_db as F                                  # noqa: E402
import pages as PG                                         # noqa: E402
import query_understanding as Q                            # noqa: E402
import report_page                                         # noqa: E402
import reports as RP                                       # noqa: E402
import retriever as R                                      # noqa: E402
import sector_math as X                                    # noqa: E402
import sectors as S                                        # noqa: E402

VERSION = 19                                                # raise it when the tools change: older answers are asked again
OUT, PAGES = HERE / "eval" / "all_answers.json", HERE / "eval" / "reports" / "all"
TOOLS = ("sir", "company", "sector", "place", "pair", "advice", "why", "number")            # the companies first: a comparison tells the years of their finished reports
SAID = {"Aerospace & Defense": "aerospace and defense", "Consumer Goods": "consumer goods", "Energy": "energy", "Industrials": "industrial",
        "Media & Entertainment": "media", "Payments & Fintech": "payments", "Restaurants": "restaurant", "Retail & E-commerce": "retail",
        "Technology": "technology", "Transportation": "transportation"}
FORMS = {
    "number": ("What was {a}'s revenue in fiscal {y}?", "{a} ki revenue {y} mein kitni thi?"),
    "company": ("How is {a} doing? Give me the full picture.", "{a} ka kya haal chal raha hai?"),
    "advice": ("Should I invest in {a}?", "Kya mujhe {a} mein invest karna chahiye?"),
    "pair": ("Compare {a} and {b}", "{a} aur {b} ka muqabla karo"),
    "place": ("Is {a}'s net margin above the sector average?", "Kya {a} ka net margin sector ke average se zyada hai?"),
    "top": ("What are the top 5 {s} companies?", "{s} sector mein top 5 companies kaun si hain?"),
    "average": ("What is the average net margin of the {s} sector?", "{s} sector ka average net margin kitna hai?"),
    "stable": ("Which {s} companies have the most stable growth?", "{s} sector mein kis company ki growth sab se stable hai?"),
    "losses": ("Which {s} companies are losing money?", "{s} sector mein kis company ko loss ho raha hai?"),
    "growth": ("Which {s} companies have the fastest revenue growth?", "{s} sector mein kis company ki revenue sab se tez barh rahi hai?")}
# the teacher's questions, as he asked them; the tool that should answer ("" = the ordinary pipeline or the front door)
SIR = (("Tell me about any five companies whose revenue increases recent year", "sector"), ("Tell me about the dividends of computers", ""),
       ("Tell me about coffee", "company"), ("Give me the company details of Dell", "company"), ("Carlisle cash equivalent 2028", ""),
       ("Compare Apple with Dell", "compare"), ("Who are you? Who built you?", ""), ("Top 5 companies in Technology", "sector"),
       ("Beverages: who is going up most and how?", "compare"), ("Transportation: who has losses and whose earnings grow?", "sector"),
       ("Apple: what is going on, should I invest or not?", "invest"), ("Compare Apple and Boeing over the last 5 years: why and how did the loss happen?", "compare"),
       ("What was Apple's deferred revenue in 2024? Explain it.", ""))
EVERY = (("Which sector grows fastest?", "measure"), ("Kaun sa sector sab se zyada munafa kamata hai?", "measure"), ("Which company has the most stable growth?", "measure"),
         ("Compare the technology and energy sectors", "measure"))
WANT = {"number": "", "company": "company", "advice": "invest", "pair": "compare", "place": "measure", "why": "why",
        "top": "sector", "average": "measure", "stable": "measure", "losses": "sector", "growth": "sector"}


# ---------- the questions ----------

def questions(panel, sector_of):
    """[{id, tool, sector, companies, question, want}], the same list every time."""
    out = []

    def add(tool, form, i, sector, comps, want=None, **words):
        q = FORMS[form][i % 2].format(**words)
        out.append({"id": f"{tool}: {form + ' ' if tool == 'sector' else ''}{' + '.join(comps) or sector}", "tool": tool, "sector": sector, "companies": comps,
                    "question": q[0].upper() + q[1:], "want": WANT[form] if want is None else want})
    for i, (q, want) in enumerate(SIR, 1):
        out.append({"id": f"sir: {i:02d}", "tool": "sir", "sector": "", "companies": [], "question": q, "want": want})
    for i, (q, want) in enumerate(EVERY, 1):
        out.append({"id": f"sector: all {i}", "tool": "sector", "sector": "", "companies": [], "question": q, "want": want})
    groups = collections.defaultdict(list)
    for c in sorted(sector_of):
        groups[sector_of[c]].append(c)
    for n, (sector, comps) in enumerate(sorted(groups.items())):
        for k, form in enumerate(("top", "average", "stable", "losses", "growth")):
            add("sector", form, n + k, sector, [], s=SAID.get(sector, sector.lower()))
        for i in range(0, len(comps), 2):                    # with an odd number the last one is compared with the first
            a, b = comps[i], comps[i + 1] if i + 1 < len(comps) else comps[0]
            add("pair", "pair", n + i // 2, sector, [a, b], a=R.display_name(a), b=R.display_name(b))
        for i, c in enumerate(comps):
            name, last = R.display_name(c), max((y for y, r in panel.get(c, {}).items() if r.get("revenue")), default=2025)
            for k, form in enumerate(("place", "advice", "company")):
                add(form, form, i + k, sector, [c], a=name)
            y = last - (i % 3)                               # not always the newest year
            add("number", "number", i, sector, [c], a=name, y=y)
            out[-1]["year"] = y
    for q in EW.questions(panel):
        if q["company"] in sector_of:
            out.append({"id": f"why: {q['company']}", "tool": "why", "sector": sector_of[q["company"]], "companies": [q["company"]], "question": q["question"], "want": "why", "year": q["year"]})
    return sorted(out, key=lambda q: TOOLS.index(q["tool"]))


def in_english(every, done):
    """The questions that have no answer yet, in English: the Roman Urdu report is a translation of the English one and is made from the saved report on demand,
    so 110 companies in both languages would pay twice for the same facts. What was already asked in Roman Urdu stays."""
    out = []
    for q in every:
        form, c = q["tool"] if q["tool"] != "sector" else q["id"].split()[1], q["companies"]
        said = q["question"]
        if q["tool"] == "why":
            m = re.match(r"(.+) ka net income (\d{4}) mein kyun (barha|gira)\?$", said)
            said = f"Why did {m[1]}'s net income {'rise' if m[3] == 'barha' else 'fall'} in {m[2]}?" if m else said
        elif form in FORMS:
            said = FORMS[form][0].format(a=R.display_name(c[0]) if c else "", b=R.display_name(c[-1]) if c else "", y=q.get("year"), s=SAID.get(q["sector"], q["sector"].lower()))
            said = said[0].upper() + said[1:]
        old = done.get(q["id"])
        out.append(q if old and not old.get("error") and old["question"] == q["question"] else {**q, "question": said})
    return out


# ---------- without a model ----------

def route(question):
    """(tool, companies) by the rules, as reports.py chooses."""
    plan = Q.rules_plan(question)
    return RP.kind_of(question, plan), plan.companies


def problems(q, agent):
    out = []
    tool, comps = route(q["question"])
    if tool != q["want"]:
        out.append(f"goes to {tool or 'the ordinary pipeline'}, not to {q['want'] or 'the ordinary pipeline'}")
    if q["companies"] and set(comps) != set(q["companies"]):
        out.append(f"companies understood: {', '.join(comps) or 'none'}")
    if q["tool"] in ("company", "number"):
        n = X.numbers(agent, q["companies"][0])
        if not n:
            out.append("no trusted revenue at all")
        elif q["tool"] == "company":
            gone = [X.MEASURES[k][0] for k in ("growth", "last", "margin", "operating", "cash") if n[k] is None]
            out += [f"FY{n['year']} without: {', '.join(gone)}"] if gone else []
            out += [f"newest year is FY{n['year']}"] if n["year"] < 2025 else []
            if n["margin"] is not None and abs(n["margin"]) > 0.6:
                out.append(f"net margin {AY.share(n['margin'])}: look at it")
    return out


def check(todo, agent):
    AY.complete(agent)
    bad = 0
    for tool in TOOLS:
        mine = [(q, problems(q, agent)) for q in todo if q["tool"] == tool]
        if mine:
            ok = sum(not p for _, p in mine)
            bad += len(mine) - ok
            print(f"{tool:<8} {ok} of {len(mine)} without a problem")
            for q, p in mine:
                if p:
                    print(f"    {', '.join(map(R.display_name, q['companies'])) or q['question'][:60]:<40} {'; '.join(p)}")
    print(f"\n{len(todo)} questions, {bad} to look at")


def gains(agent):
    """Free, without the model: every one-off gain on a sale that the reports use, in every year, and what the words of the filings make of it."""
    import why as WY
    retriever = R.Retriever(str(HERE / "vector_store"))
    for c in sorted({c for s in S.all_sectors() for c in S.companies_in(s, agent.db)}):
        f = CR.figures(agent, c)
        if not f:
            continue
        before = {r["year"]: [o for o in r["one_off"] if o["amount"] > 0] for r in f["rows"]}
        CR.check_signs(f, retriever)
        for r in f["rows"]:
            for o in before[r["year"]]:
                now = [x for x in r["one_off"] if "selling" in x["what"]]
                print(f"{f['name']}, FY{r['year']}: {CR.money(o['amount'])} in the SEC data -> {now[0]['what'] + ' ' + CR.money(abs(now[0]['amount'])) if now else 'left out, no gain in the words of the filing'}")
            if r.get("sold"):
                print(f"{f['name']}, FY{r['year']}: businesses sold moved net income by {CR.money(r['sold'])}")
        last, tax = f["rows"][-1], WY.income_tax(agent.db, c, f["last"])
        if tax and not any(o["amount"] > 0 for o in last["one_off"]):
            found = WY.searched(retriever, f"{f['name']} fiscal {f['last']} earnings increased due to gain on the sale or divestiture of a business", c, {str(f["last"])}, [], 8)
            words = CR.gains_in_words(found, last, tax[1])
            if words:
                print(f"{f['name']}, FY{f['last']}: ${words[0][0] / 1e9:.2f} billion, in words\n    {words[0][1][:400]}")


# ---------- with the model ----------

class Turns:
    """The model chain of one question: while it waits for the model, the other questions go on."""
    one_at_a_time = True                                    # the lock belongs to one thread

    def __init__(self, chain, lock):
        self.__dict__.update(chain=copy.copy(chain), lock=lock)

    def __getattr__(self, name):
        return getattr(self.chain, name)

    def __setattr__(self, name, value):
        setattr(self.chain, name, value)

    def generate(self, *a, **k):
        self.lock.release()
        try:
            return self.chain.generate(*a, **k)
        finally:
            self.lock.acquire()


LEAST = {"company": 700, "compare": 900, "why": 350, "sector": 600, "measure": 300, "invest": 450}
SHOULD = {"company": {"lead", "summary", "business", "numbers", "strengths", "risks", "view", "change"}, "compare": {"summary", "points", "years", "turning", "view"}, "why": {"summary", "causes", "once", "meaning"},
          "sector": {"summary", "top", "low", "average", "all", "view"}, "measure": {"summary", "average", "all", "view"}, "invest": {"summary", "scales", "numbers", "view"}}


def report_marks(q, e):
    """What a full report lacks: a part, a reason, sources, length, the language of the question."""
    r, out, text = e["report"], [], e["answer"]
    kind = r.get("kind", "company")
    have = {k for k in SHOULD["company"] if r.get(k)} if kind == "company" else {b["id"] for b in r["blocks"]} | ({"why"} if kind == "why" else set())
    gone = SHOULD[kind] - have
    if kind != "company":
        gone |= {f"{b['id']} without text" for b in r["blocks"] if b["type"] in ("text", "view") and not (b.get("lead") or "").strip() and b["id"] in ("summary", "view")}
    out += [f"missing: {', '.join(sorted(gone))}"] if gone else []
    out += [f"{e['stayed_english']} texts stayed English"] if e.get("stayed_english") else []
    for b in r.get("blocks", []):
        if b["type"] == "faces":
            out += [f"no reason with a source for {n}" for i, n in enumerate(b["names"]) if sum(bool(y["sides"][i]) and "[S" in y["sides"][i]["text"] for y in b["years"]) < 2]
    years = [y for y in r.get("years", []) if "do not give the reason" in y["text"] or "nahi mili" in y["text"]]
    out += [f"no reason for {', '.join(str(y['year']) for y in years)}"] if years else []
    n = len(text.split())
    told = [x for _, x in CR.texts({k: v for k, v in r.items() if k in ("lead", "summary", "business", "numbers", "strengths", "risks", "view", "change", "years")} if kind == "company" else [b for b in r["blocks"] if b["type"] not in ("table", "scales")])]
    words, figs = sum(len(x.split()) for x in told), sum(len(CR.AMOUNT.findall(x)) for x in told)
    out += [f"many figures: {figs} in {words} words"] if words and figs / words > (0.06 if kind == "sector" else 0.03) else []
    out += [f"short: {n} words"] if n < LEAST[kind] else []
    out += ["no headline"] if not r.get("headline") else []
    out += [f"only {len(e.get('citations') or [])} sources"] if len(e.get("citations") or []) < (2 if kind == "measure" else 4) else []
    out += [f"{len(e.get('removed') or [])} sentences taken out"] if len(e.get("removed") or []) > 5 else []
    return out


def marks(q, e, agent):
    """What a person should look at first; an empty list is no proof that the answer is right."""
    text = e.get("answer") or ""
    if e.get("error") or not text:
        return [f"no answer ({e.get('error') or 'empty'})"]
    out, tool = [], {"company_analysis": "company"}.get(e.get("tool"), e.get("tool") or "") if e.get("report") else ""
    if tool != q["want"]:
        out.append(f"answered by {tool or 'the ordinary pipeline'}, not by {q['want'] or 'the ordinary pipeline'}")
    got = [c for c in q["companies"] if R.display_name(c) in text or c in text] if e.get("report") and q["companies"] else []
    if q["companies"] and got and set(got) != set(q["companies"]):
        out.append(f"about {', '.join(got)}")
    if q["tool"] == "number":
        v = (agent.panel().get(q["companies"][0], {}).get(q["year"]) or {}).get("revenue")
        shown = [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", text) if x.strip(",")]
        if v and not any(abs(n * s - v) <= 0.006 * v for n in shown for s in (1, 1e3, 1e6, 1e9)):
            out.append(f"the SEC says {F.fmt(v, 'revenue')}")
    if e.get("not_stated"):
        out.append("says that the filings do not state it")
    if e.get("report"):
        out += report_marks(q, e)
    return out


LIBRARY = PG.PdfLibrary()


def save_page(q, e):
    """The report as its own page; -> its address seen from eval/, or ""."""
    if not e.get("report"):
        return ""
    PAGES.mkdir(parents=True, exist_ok=True)
    path = PAGES / (re.sub(r"[^A-Za-z0-9]+", "_", q["id"]).strip("_") + ".html")
    path.write_text(report_page.page(e), encoding="utf-8")
    return f"reports/all/{path.name}"


def kept(q, e, agent):
    cited = {c["tag"] for c in e.get("citations") or []}
    PG.correct(e, LIBRARY)
    return {**q, "version": VERSION, "answer": e.get("answer") or "", "error": e.get("error"), "model": e.get("model"), "seconds": e.get("seconds"), "page": save_page(q, e), "marks": marks(q, e, agent),
            "removed": e.get("removed") or [], "sources": [{**{k: s.get(k) for k in ("tag", "company", "year", "section", "pages")}, "text": str(s.get("text") or "")[:4500 if str(s["tag"]).startswith("D") else 1500]}
                                                           for s in e.get("sources") or [] if s["tag"] in cited]}


def save(done):
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(list(done.values()), ensure_ascii=False, indent=1), encoding="utf-8")


def spent(client):
    """Dollars used on this OpenRouter key so far, or None."""
    import check_openrouter as C
    try:
        return (C.ask("/key", client.openrouter_key)[1].get("data") or {}).get("usage")
    except Exception:                                      # noqa: BLE001  no network, no key: the run itself will say so
        return None


def better(old, new):
    """(the answer to keep, is it the old one?): a run without credit must not replace a good answer by "no model"."""
    lasts = bool(new.get("error") and old and not old.get("error") and old.get("question") == new.get("question"))
    return (old if lasts else new), lasts


def run(todo, done, agent, a):
    import api
    client = A.make_client()
    chain, plans = A.build_chain(client), A.build_chain(client, env_name="QUERY_MODELS")
    lock, retr, cache = threading.Lock(), R.Retriever(str(HERE / "vector_store")), A.Cache(str(HERE / "answer_cache.json"))
    if getattr(a, "fresh", False):
        cache.get = lambda k: None                         # nothing is read, everything new is saved
    pens = CR.writers(client) or chain
    pens.patient = 3                                       # a busy first writer is asked again: the next one costs many times as much
    chain.waits = pens.waits = (10, 30, 60, 120)
    print(f"The reports are written by {pens.current()}, numbers by {chain.current()}")
    logging.basicConfig(level=logging.WARNING)
    (HERE / "eval").mkdir(exist_ok=True)
    why = logging.FileHandler(HERE / "eval" / "check_all.log", encoding="utf-8")       # why a report was not written
    why.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    api.log.addHandler(why)
    api.log.setLevel(logging.INFO)
    api.log.propagate = False
    began, n, stop, lost = spent(client), 0, "", 0

    def one(q):
        turns, asks = Turns(chain, lock), Turns(plans, lock)
        backend = api.Backend(retr, client, turns, cache, agent=agent, qllm=lambda p, s: asks.generate(client, p, system=s, log=lambda *x: None)[1], writers=Turns(pens, lock))
        backend.lock = lock                                # one lock for all questions; Turns opens it during a model call
        return backend.ask(q["question"])
    for tool in TOOLS:
        mine = [q for q in todo if q["tool"] == tool]
        if not mine or stop:
            continue
        print(f"\n{tool}: {len(mine)} questions, {a.parallel} at a time")
        pool = cf.ThreadPoolExecutor(a.parallel)
        jobs = {pool.submit(one, q): q for q in mine}
        try:
            while jobs:
                for job in cf.wait(jobs, timeout=1, return_when=cf.FIRST_COMPLETED)[0]:
                    q, n = jobs.pop(job), n + 1
                    try:
                        e = job.result() or {}
                    except cf.CancelledError:
                        continue
                    except Exception as err:               # noqa: BLE001  one bad question must not stop the run
                        e = {"error": f"{type(err).__name__}: {err}"[:200]}
                    new = kept(q, e, agent)
                    done[q["id"]], lasts = better(done.get(q["id"]), new)
                    save(done)
                    print(f"[{n}/{len(todo)}] {q['id'][:44]:<44} {'; '.join(new['marks'])[:110] or 'ok'}{' (the earlier answer stays)' if lasts else ''}", flush=True)
                    lost = lost + 1 if e.get("error") == "network" else 0
                    if None in (chain.current(), pens.current()) or e.get("error") == "no_model" or lost > 2:
                        stop = "no model is left, or no internet; look with  python STAGE_1/check_openrouter.py"
                    elif A.SPENT["dollars"] > a.budget or n % 10 == 0 and began is not None and (spent(client) or began) - began > a.budget:
                        stop = f"${a.budget:.2f} are spent"
                    if stop:
                        [j.cancel() for j in jobs]
        except KeyboardInterrupt:
            stop = "stopped by you"
        pool.shutdown(wait=True, cancel_futures=True)
        now = spent(client)
        if None not in (began, now):
            print(f"{tool} done. Spent in this run: ${max(now - began, A.SPENT['dollars']):.2f} in {A.SPENT['calls']} calls")
    if stop:
        print(f"\nStopped: {stop}. The same command goes on from here.")


def summary(done, todo):
    print()
    for tool in TOOLS:
        rows, want = [d for d in done.values() if d["tool"] == tool], sum(q["tool"] == tool for q in todo)
        if want:
            print(f"{tool:<8} {sum(not d['error'] for d in rows)} of {want} answered, {sum(bool(d['marks']) for d in rows)} to read first")


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["check", "run", "page", "gains"])
    ap.add_argument("--tool", choices=TOOLS)
    ap.add_argument("--only", default="", help="companies or sectors, with commas")
    ap.add_argument("--again", action="store_true", help="ask again although an answer is saved")
    ap.add_argument("--fresh", action="store_true", help="write anew, without the saved report (only together with --only)")
    ap.add_argument("--parallel", type=int, default=10)
    ap.add_argument("--budget", type=float, default=2.0, help="dollars after which the run stops")
    a = ap.parse_args()
    for k, v in (("EMBED_ENGINE", "onnx"), ("ONNX_THREADS", "10"), ("LLM_MODELS", "or:openai/gpt-oss-120b,groq:openai/gpt-oss-120b")):
        os.environ.setdefault(k, v)                        # before .env: a new terminal window had lost them, and Gemini answered instead
    A.load_env()
    agent = AG.Agent(str(HERE / "facts.db"))
    every = questions(agent.panel(), {c: s for s in S.all_sectors() for c in S.companies_in(s, agent.db)})
    only = [x.strip().lower() for x in a.only.split(",") if x.strip()]
    if a.cmd == "run" and a.fresh and not only:
        ap.error("--fresh pays for every answer again: name the companies with --only")
    # Sir's questions are the last test: a run of everything leaves them out, only --tool sir asks them
    todo = [q for q in every if (q["tool"] == a.tool if a.tool else a.cmd != "run" or q["tool"] != "sir")
            and (not only or any(x in " ".join([*q["companies"], *map(R.display_name, q["companies"]), q["sector"], q["id"]]).lower() for x in only))]
    if a.cmd == "check":
        return check(todo, agent)
    if a.cmd == "gains":
        return gains(agent)
    done = {d["id"]: d for d in json.loads(OUT.read_text(encoding="utf-8"))} if OUT.exists() else {}
    todo = in_english(todo, done)
    if a.cmd == "run":
        left = [q for q in todo if a.again or q["id"] not in done or done[q["id"]].get("error") or done[q["id"]]["question"] != q["question"] or done[q["id"]].get("version") != VERSION or (q["want"] and not done[q["id"]].get("page"))]
        if left:
            run(left, done, agent, a)
    summary(done, every)
    path = answers_page.write([done[q["id"]] for q in every if q["id"] in done], OUT.with_suffix(".html"), len(every))
    print(f"\nPage: {path}")
    webbrowser.open(path.as_uri())


if __name__ == "__main__":
    main()
