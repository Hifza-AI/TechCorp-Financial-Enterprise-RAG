"""
eval_why.py  -  does the long "why" answer (why.py) work for EVERY company, not only for the three it was built on?

One question per company: the year in which its net margin moved most, so the hard cases come first (losses, settlements, spin-offs, tax
reforms). The rule picks the year, nobody does.

    python STAGE_1/eval_why.py check              no model, free: which companies lack figures or management's reasons for the main part
    python STAGE_1/eval_why.py run                asks all 110 questions, 6 at a time; the same command goes on after a stop
    python STAGE_1/eval_why.py run --only Target,Lowes --again
    python STAGE_1/eval_why.py report             the marks of the saved answers, the weakest first

A mark is no verdict: it says which answers a person should read first. Answers: STAGE_1/eval/why_answers.json (with their sources).
"""
import argparse
import collections
import concurrent.futures as cf
import json
import re
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import agent as AG                                         # noqa: E402
import answer as A                                         # noqa: E402
import query_understanding as Q                            # noqa: E402
import retriever as R                                      # noqa: E402
import why as W                                            # noqa: E402

OUT = HERE / "eval" / "why_answers.json"
UNEXPLAINED = re.compile(r"do(?:es)? not (?:explain|state|give|mention|provide)|not explained|nahi (?:bata|milt|diy|likh)\w*|zikr nahi|maujood nahi", re.I)


def hardest_year(rows):
    """The year with the biggest move of the net margin against the year before, or None."""
    m = {y: r["net_income"] / r["revenue"] for y, r in rows.items() if r.get("revenue") and r.get("net_income") is not None}
    return max((y for y in m if y - 1 in m), key=lambda y: abs(m[y] - m[y - 1]), default=None)


def questions(panel):
    out = []
    for i, c in enumerate(sorted(panel)):
        y = hardest_year(panel[c])
        if y is None:
            continue
        name, up = R.display_name(c), panel[c][y]["net_income"] > panel[c][y - 1]["net_income"]
        q = f"{name} ka net income {y} mein kyun {'barha' if up else 'gira'}?" if i % 2 else f"Why did {name}'s net income {'rise' if up else 'fall'} in {y}?"
        out.append({"company": c, "year": y, "question": q})
    return out


def look(company, y, rows, db):
    """What Python has before the model writes: [(problem)] for one company and year."""
    old = W.like_for_like(db, company, rows, y)
    parts = W.parts_of(old, rows[y], W.income_tax(db, company, y), W.sold_business(db, company, y))
    marks = ["not like for like"] if old.get("restated") else []
    if not any(p[0] == "operating costs" for p in parts):
        marks.append("no operating income in the data")
    if not any(p[0] == "income tax" for p in parts):
        marks.append("no income tax in the data")
    way = rows[y]["net_income"] - old["net_income"]
    main = next((p[0] for p in parts if p[3] * way > 0), None)
    n = len(W.library(company, y, [p for p in parts if p[0] == main], "none", 50)) if main else 0
    if main and n < 2:
        marks.append(f"{n} reasons for the main part ({main})")
    return marks


def marks_of(e):
    """Why a person should read this answer first."""
    if not e.get("answer") or e.get("error"):
        return [f"no answer ({e.get('error') or 'question not taken'})"]
    t, out = e["answer"], []
    points = len(re.findall(r"(?m)^\s*(?:[-*\u2022]|\d+\.) ", t.partition("**Reasons**")[2].partition("**What it means**")[0]))
    if points < 3:
        out.append(f"only {points} reasons")
    if "**What it means**" not in t or len(t.partition("**What it means**")[2]) < 120:
        out.append("no real conclusion")
    if UNEXPLAINED.search(t):
        out.append("says that the filing does not explain it")
    if len(e.get("removed") or []) >= 3:
        out.append(f"{len(e['removed'])} sentences taken out")
    if not any(c["tag"][0] == "S" for c in e.get("citations") or []):
        out.append("no passage cited")
    return out


class Yielding:
    """The model chain for several questions at a time: everything but the waiting for the model happens one after the other."""

    def __init__(self, chain, lock):
        self.chain, self.lock, self.max_tokens, self.timeout = chain, lock, None, None

    def generate(self, *a, **k):
        self.chain.max_tokens, self.chain.timeout = self.max_tokens, self.timeout
        self.lock.release()
        try:
            return self.chain.generate(*a, **k)
        finally:
            self.lock.acquire()


def save(done):
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps([done[k] for k in sorted(done)], indent=1, ensure_ascii=False), encoding="utf-8")


def report(done, log=print):
    rows = sorted(((marks_of(e), e) for e in done.values()), key=lambda x: (-len(x[0]), x[1]["company"]))
    log(f"\n{len(rows)} answers, {sum(not m for m, _ in rows)} without a mark")
    for what, n in collections.Counter(re.sub(r"\d+ ", "", m) for ms, _ in rows for m in ms).most_common():
        log(f"  {n:3d}  {what}")
    for ms, e in rows:
        if ms or e.get("data"):
            log(f"  {e['company'][:28]:<28} {e['year']}  {'; '.join(ms) or '-'}{'   | data: ' + '; '.join(e['data']) if e.get('data') else ''}")


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["check", "run", "report"])
    ap.add_argument("--only", default="")
    ap.add_argument("--again", action="store_true")
    ap.add_argument("--parallel", type=int, default=6)
    a = ap.parse_args()
    agent = AG.Agent(str(HERE / "facts.db"))
    done = {e["company"]: e for e in json.loads(OUT.read_text(encoding="utf-8"))} if OUT.exists() else {}
    if a.cmd == "report":
        return report(done)
    only = [x.strip().lower() for x in a.only.split(",") if x.strip()]
    todo = [q for q in questions(agent.panel()) if not only or any(x in q["company"].lower() for x in only)]
    for q in todo:
        q["data"] = look(q["company"], q["year"], agent.panel()[q["company"]], agent.db)
        if W.question_kind(Q.rules_plan(q["question"])) != ("why", q["company"], "net_income"):
            q["data"].append("the question is not understood")
    if a.cmd == "check":
        print(f"{len(todo)} companies, {sum(not q['data'] for q in todo)} without a problem")
        for q in todo:
            if q["data"]:
                print(f"  {q['company'][:28]:<28} {q['year']}  {'; '.join(q['data'])}")
        return
    todo = [q for q in todo if a.again or not (done.get(q["company"]) or {}).get("answer") or done[q["company"]].get("error")]
    print(f"{len(todo)} questions, {a.parallel} at a time")
    if not todo:
        return report(done)
    A.load_env()
    client = A.make_client()
    chain, retr, cache, lock = A.build_chain(client), R.Retriever(str(HERE / "vector_store")), A.Cache(str(HERE / "answer_cache.json")), threading.Lock()

    def one(q):
        with lock:
            plan = Q.QueryPlan(intent="why", companies=[q["company"]], metrics=["net_income"], years=[q["year"]], rewritten=q["question"])
            return W.answer(q["question"], retr, client, Yielding(chain, lock), cache, agent, plan=plan, log=lambda m: None)
    pool = cf.ThreadPoolExecutor(a.parallel)
    jobs, n = {pool.submit(one, q): q for q in todo}, 0
    try:
        while jobs:
            for job in cf.wait(jobs, timeout=1, return_when=cf.FIRST_COMPLETED)[0]:
                q, n = jobs.pop(job), n + 1
                try:
                    e = job.result() or {"question": q["question"]}
                except Exception as err:                       # noqa: BLE001  one bad question must not stop the run
                    e = {"question": q["question"], "error": f"{type(err).__name__}: {err}"[:200]}
                done[q["company"]] = {**e, "company": q["company"], "year": q["year"], "data": q["data"]}
                save(done)
                if chain.current() is None and jobs:
                    print("No model is left (no credit, or the daily limit): stopping. Look with  python STAGE_1/check_openrouter.py, then the same command without --again")
                    [j.cancel() for j in jobs]
                    jobs = {}
                print(f"[{n}/{len(todo)}] {q['company'][:28]:<28} {q['year']}  {'; '.join(marks_of(done[q['company']])) or 'ok'}", flush=True)
    except KeyboardInterrupt:
        print("Stopping; the same command goes on later.")
    pool.shutdown(wait=True, cancel_futures=True)
    report(done)
    print(f"\nAnswers: {OUT}")


if __name__ == "__main__":
    main()
