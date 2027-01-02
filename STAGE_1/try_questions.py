"""
try_questions.py  -  questions through the whole system, exactly as the website sends them: it corrects the spelling, chooses the tool, and answers.

    python STAGE_1/try_questions.py --routes STAGE_1/real_questions.txt                     which tool each question gets; free, no model
    python STAGE_1/try_questions.py STAGE_1/real_questions.txt --out real.json --budget 0.30      the answers; goes on where it stopped
"""
import argparse
import json
import sys
import time
from pathlib import Path

import answer as A
import filing_agent as FA
import query_understanding as Q
import reports as RP

HERE = Path(__file__).resolve().parent


def route(question):
    """(question as it is understood, tool, companies) by the rules, as api.Backend.ask() chooses."""
    asked = Q.spelled(question)
    plan = Q.rules_plan(asked)
    return asked, RP.kind_of(asked, plan) or ("agents" if FA.wanted(asked, plan) else "ordinary"), plan.companies


def short(entry, question, tool, seconds, dollars):
    """What a reader needs to judge an answer: the text and, of each cited source, where it stands and what it says."""
    cited = {c["tag"] for c in entry.get("citations") or []}
    return {"question": question, "tool": tool, "answer": entry.get("answer"), "error": entry.get("error"), "seconds": round(seconds, 1), "dollars": round(dollars, 5), "cached": bool(entry.get("cached")),
            "trail": entry.get("trail") if isinstance(entry.get("trail"), list) else None, "removed": entry.get("removed"),
            "sources": [{k: s.get(k) for k in ("tag", "company", "year", "pages", "section")} | {"text": str(s.get("text") or "")[:2600]} for s in entry.get("sources") or [] if s["tag"] in cited]}


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--routes", action="store_true")
    ap.add_argument("--out", default="real.json")
    ap.add_argument("--compare", action="store_true", help="for questions of the agents: also the answer without them")
    ap.add_argument("--budget", type=float, default=0.30, help="dollars: no new question is started above this")
    a = ap.parse_args()
    questions = [x.strip() for x in Path(a.file).read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")]
    if a.routes:
        for q in questions:
            _, tool, comps = route(q)
            print(f"{tool:<9} {', '.join(comps) or '-':<32} {q[:90]}")
        return
    import api
    out, done = HERE / "eval" / a.out, []
    out.parent.mkdir(exist_ok=True)
    if out.exists():
        done = [x for x in json.loads(out.read_text(encoding="utf-8")) if x.get("answer") and not x.get("error")]
    todo = [q for q in questions if q not in {x["question"] for x in done}]
    print(f"{len(done)} answers are there, {len(todo)} to go; limit ${a.budget:.2f}")
    if not todo:
        return
    backend = api.Backend.from_env()
    for n, q in enumerate(todo, 1):
        if A.SPENT["dollars"] >= a.budget:
            print(f"Stopped: ${A.SPENT['dollars']:.3f} spent, the limit is ${a.budget:.2f}.")
            break
        t0, before = time.time(), A.SPENT["dollars"]
        tool = route(q)[1]
        print(f"[{n}/{len(todo)}] {q[:90]}", flush=True)
        entry = backend.ask(q)
        old = A.answer_one(backend.retriever, backend.client, backend.cache, backend.chain, Q.with_names(Q.spelled(q)))["answer"] if a.compare and tool == "agents" else None
        done.append({"without": old, **short(entry, q, tool, time.time() - t0, A.SPENT["dollars"] - before), "direct": entry.get("direct"), "failed": backend.failed, "read": getattr(backend, "read", None), "chosen": {k: (backend.to or {}).get(k) for k in ("way", "kind", "asked")} if getattr(backend, "to", None) else None})
        out.write_text(json.dumps(done, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        if backend.failed:
            print(f"      GAVE UP: {backend.failed[:300]}")
        if done[-1]["chosen"]:
            print(f"      understood as: {done[-1]['chosen']['way']} {done[-1]['chosen']['kind']}")
        print(f"      {entry.get('error') or str(len(str(entry.get('answer')).split())) + ' words'}, {done[-1]['seconds']:.0f} s, together ${A.SPENT['dollars']:.3f}", flush=True)


if __name__ == "__main__":
    main()
