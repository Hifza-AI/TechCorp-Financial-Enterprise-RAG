"""
check_all.py  -  is every tool good for EVERY company? The examiner may ask anything about any of the 110.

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
import eval_why as EW                                      # noqa: E402
import financials_db as F                                  # noqa: E402
import query_understanding as Q                            # noqa: E402
import retriever as R                                      # noqa: E402
import sector_math as X                                    # noqa: E402
import sectors as S                                        # noqa: E402
import why as W                                            # noqa: E402

OUT = HERE / "eval" / "all_answers.json"
TOOLS = ("sir", "sector", "place", "pair", "advice", "why", "number", "company")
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
SIR = (("Tell me about any five companies whose revenue increases recent year", "sector_rank"), ("Tell me about the dividends of computers", ""),
       ("Tell me about coffee", "company_analysis"), ("Give me the company details of Dell", "company_analysis"), ("Carlisle cash equivalent 2028", ""),
       ("Compare Apple with Dell", "compare"), ("Who are you? Who built you?", ""), ("Top 5 companies in Technology", "sector_rank"),
       ("Beverages: who is going up most and how?", "compare"), ("Transportation: who has losses and whose earnings grow?", "sector_rank"),
       ("Apple: what is going on, should I invest or not?", "advice"), ("Compare Apple and Boeing over the last 5 years: why and how did the loss happen?", "compare"),
       ("What was Apple's deferred revenue in 2024? Explain it.", ""))
EVERY = (("Which sector grows fastest?", "sector_sectors"), ("Kaun sa sector sab se zyada munafa kamata hai?", "sector_sectors"), ("Which company has the most stable growth?", "sector_stable"),
         ("Compare the technology and energy sectors", "sector_sectors"))
WANT = {"number": "", "company": "company_analysis", "advice": "advice", "pair": "compare", "place": "sector_company", "why": "why",
        "top": "sector_rank", "average": "sector_average", "stable": "sector_stable", "losses": "sector_rank", "growth": "sector_rank"}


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


# ---------- without a model ----------

def route(question):
    """(tool, companies) by the rules, in the order of api.Backend.ask."""
    plan = Q.rules_plan(question)
    kind = X.question_kind(question, plan)
    if kind:
        return f"sector_{kind}", plan.companies
    if plan.intent in AY.ANALYSIS_INTENTS and AG.route(plan) != "rag":
        return AG.route(plan), plan.companies
    return ("why" if W.question_kind(plan) else ""), plan.companies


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


# ---------- with the model ----------

class Turns:
    """The model chain of one question: while it waits for the model, the other questions go on."""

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


def marks(q, e, agent):
    """What a person should look at first; an empty list is no proof that the answer is right."""
    text = e.get("answer") or ""
    if e.get("error") or not text:
        return [f"no answer ({e.get('error') or 'empty'})"]
    out, tool = [], e.get("tool") or e.get("kind") or ""
    tool = tool if tool in set(WANT.values()) | {"sector_sectors", "company_analysis"} else ""
    if tool != q["want"]:
        out.append(f"answered by {tool or 'the ordinary pipeline'}, not by {q['want'] or 'the ordinary pipeline'}")
    got = e.get("companies") or []
    if q["companies"] and got and set(got) != set(q["companies"]):
        out.append(f"about {', '.join(got)}")
    if q["tool"] == "number":
        v = (agent.panel().get(q["companies"][0], {}).get(q["year"]) or {}).get("revenue")
        shown = [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", text) if x.strip(",")]
        if v and not any(abs(n * s - v) <= 0.006 * v for n in shown for s in (1, 1e3, 1e6, 1e9)):
            out.append(f"the SEC says {F.fmt(v, 'revenue')}")
    if e.get("not_stated"):
        out.append("says that the filings do not state it")
    if q["tool"] == "why":
        out += EW.marks_of(e)
    if e.get("notice"):
        out.append(e["notice"])
    out += [f"left: {x[:120]}" for x in ((e.get("check") or {}).get("left") or [])]
    if q["tool"] in ("company", "advice", "pair") and len(text.split()) < 250:
        out.append("short answer")
    return out


def kept(q, e, agent):
    cited = {c["tag"] for c in e.get("citations") or []}
    return {**q, "answer": e.get("answer") or "", "error": e.get("error"), "model": e.get("model"), "seconds": e.get("seconds"), "marks": marks(q, e, agent),
            "removed": e.get("removed") or [], "sources": [{**{k: s.get(k) for k in ("tag", "company", "year", "section", "pages")}, "text": str(s.get("text") or "")[:1500]}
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


def run(todo, done, agent, a):
    import api
    client = A.make_client()
    chain, plans = A.build_chain(client), A.build_chain(client, env_name="QUERY_MODELS")
    lock, retr, cache = threading.Lock(), R.Retriever(str(HERE / "vector_store")), A.Cache(str(HERE / "answer_cache.json"))
    began, n, stop = spent(client), 0, ""

    def one(q):
        turns, asks = Turns(chain, lock), Turns(plans, lock)
        backend = api.Backend(retr, client, turns, cache, agent=agent, qllm=lambda p, s: asks.generate(client, p, system=s, log=lambda *x: None)[1])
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
                    done[q["id"]] = kept(q, e, agent)
                    save(done)
                    print(f"[{n}/{len(todo)}] {q['id'][:44]:<44} {'; '.join(done[q['id']]['marks'])[:110] or 'ok'}", flush=True)
                    if chain.current() is None or e.get("error") in ("no_model", "too_large", "network"):
                        stop = "no model is left, or no internet; look with  python STAGE_1/check_openrouter.py"
                    elif n % 10 == 0 and began is not None and (spent(client) or began) - began > a.budget:
                        stop = f"${a.budget:.2f} are spent"
                    if stop:
                        [j.cancel() for j in jobs]
        except KeyboardInterrupt:
            stop = "stopped by you"
        pool.shutdown(wait=True, cancel_futures=True)
        now = spent(client)
        if None not in (began, now):
            print(f"{tool} done. Spent in this run: ${now - began:.2f}")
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
    ap.add_argument("cmd", choices=["check", "run", "page"])
    ap.add_argument("--tool", choices=TOOLS)
    ap.add_argument("--only", default="", help="companies or sectors, with commas")
    ap.add_argument("--again", action="store_true", help="ask again although an answer is saved")
    ap.add_argument("--parallel", type=int, default=6)
    ap.add_argument("--budget", type=float, default=2.0, help="dollars after which the run stops")
    a = ap.parse_args()
    A.load_env()
    agent = AG.Agent(str(HERE / "facts.db"))
    every = questions(agent.panel(), {c: s for s in S.all_sectors() for c in S.companies_in(s, agent.db)})
    only = [x.strip().lower() for x in a.only.split(",") if x.strip()]
    todo = [q for q in every if (not a.tool or q["tool"] == a.tool)
            and (not only or any(x in " ".join([*q["companies"], *map(R.display_name, q["companies"]), q["sector"]]).lower() for x in only))]
    if a.cmd == "check":
        return check(todo, agent)
    done = {d["id"]: d for d in json.loads(OUT.read_text(encoding="utf-8"))} if OUT.exists() else {}
    if a.cmd == "run":
        left = [q for q in todo if a.again or q["id"] not in done or done[q["id"]].get("error") or done[q["id"]]["question"] != q["question"]]
        if left:
            run(left, done, agent, a)
    summary(done, every)
    path = answers_page.write([done[q["id"]] for q in every if q["id"] in done], OUT.with_suffix(".html"), len(every))
    print(f"\nPage: {path}")
    webbrowser.open(path.as_uri())


if __name__ == "__main__":
    main()
