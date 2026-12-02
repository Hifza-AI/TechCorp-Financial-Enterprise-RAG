"""Real-user test: run a bank of questions the way a recruiter, supervisor or examiner would ask them.

    python STAGE_1/real_user_test.py                      # run what is not done yet (resumes)
    python STAGE_1/real_user_test.py --limit 20           # at most 20 new model calls this run
    python STAGE_1/real_user_test.py --only U35,U38       # re-run these ids (after a fix)
    python STAGE_1/real_user_test.py --all                # re-run everything (after a fix; cache makes repeats free)
    python STAGE_1/real_user_test.py --summary            # summary only, no calls
    python STAGE_1/real_user_test.py --set b              # the 50 new questions (set B), same options

Use the app's model only, so no answer comes from a fallback model (PowerShell):
    $env:LLM_MODELS="groq:openai/gpt-oss-120b"; python STAGE_1/real_user_test.py --all

Writes STAGE_1/eval/real_user_results.csv: one row per question with the answer, whether it says
"not stated", whether the SQL source [D1] was used, sources cited, seconds and model. Fill the
`verdict` column by hand (good / weak / wrong) and a short `note`; the summary counts them.

It stops on its own when every model's daily limit is used up, so no question is recorded as a
failure only because of the free tier. Cached answers cost nothing.
"""
import argparse
import csv
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

QUESTIONS = HERE / "eval" / "real_user_questions.csv"
RESULTS = HERE / "eval" / "real_user_results.csv"
FIELDS = ["id", "category", "asked_by", "question", "expected", "answer", "not_stated", "d1", "cited",
          "seconds", "model", "error", "verdict", "note"]


def read_rows(path):
    if not path.exists():
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_rows(path, rows):
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in FIELDS})
    tmp.replace(path)


def summary(rows):
    done = [r for r in rows if r.get("answer") or r.get("error")]
    print(f"\n{len(done)} of {len(rows)} questions run.\n")
    by = defaultdict(Counter)
    for r in done:
        c = by[r["category"]]
        c["run"] += 1
        c["not stated"] += r["not_stated"] == "yes"
        c["D1"] += r["d1"] == "yes"
        c["error"] += bool(r["error"])
        if r.get("verdict"):
            c[r["verdict"].strip().lower()] += 1
    print(f"{'category':22} {'run':>4} {'not stated':>11} {'D1':>4} {'error':>6} {'good':>5} {'weak':>5} {'wrong':>6}")
    for cat, c in sorted(by.items()):
        print(f"{cat:22} {c['run']:>4} {c['not stated']:>11} {c['D1']:>4} {c['error']:>6} "
              f"{c['good']:>5} {c['weak']:>5} {c['wrong']:>6}")
    secs = [float(r["seconds"]) for r in done if r.get("seconds")]
    if secs:
        secs.sort()
        print(f"\nseconds: median {secs[len(secs) // 2]:.1f}, slowest {secs[-1]:.1f}")
    left = [r["id"] for r in rows if not (r.get("answer") or r.get("error"))]
    if left:
        print(f"not run yet: {', '.join(left)}")


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=None, help="at most this many questions this run")
    ap.add_argument("--only", default="", help="comma-separated ids to (re)run")
    ap.add_argument("--summary", action="store_true", help="print the summary and stop")
    ap.add_argument("--all", action="store_true", help="re-run every question (cached answers cost nothing)")
    ap.add_argument("--model", default=None, help="first model, e.g. groq:openai/gpt-oss-120b")
    ap.add_argument("--set", default="a", choices=["a", "b"],
                    help="a: the 100 questions the fixes were made on; b: 50 new questions, not used for fixes")
    a = ap.parse_args()
    global QUESTIONS, RESULTS
    if a.set == "b":
        QUESTIONS = HERE / "eval" / "real_user_questions_b.csv"
        RESULTS = HERE / "eval" / "real_user_results_b.csv"

    questions = read_rows(QUESTIONS)
    old = {r["id"]: r for r in read_rows(RESULTS)}
    rows = [{**q, **{k: v for k, v in old.get(q["id"], {}).items() if k not in q}} for q in questions]
    if a.summary:
        summary(rows)
        return

    only = {x.strip().upper() for x in a.only.split(",") if x.strip()}
    if only:
        todo = [r for r in rows if r["id"] in only]
    elif a.all:
        todo = list(rows)
    else:
        todo = [r for r in rows if not (r.get("answer") or r.get("error"))]
    if a.limit:
        todo = todo[:a.limit]
    if not todo:
        summary(rows)
        return

    import answer as A
    from retriever import Retriever
    A.load_env()
    client = A.make_client()
    chain = A.build_chain(client, a.model)
    retriever = Retriever(str(HERE / "vector_store"))
    cache = A.Cache(str(HERE / "answer_cache.json"))
    print(f"\nRunning {len(todo)} questions. Model: {chain.models[0]}\n")

    out_of_quota, waiting = False, []
    for i, r in enumerate(todo, 1):
        t0 = time.time()
        e = A.answer_one(retriever, client, cache, chain, r["question"])
        # The free tier allows about two answers a minute: a busy model is waited for, not counted as a failure.
        for wait in (() if out_of_quota else (65, 65)):
            if e.get("error") != "no_model":
                break
            print(f"    (model busy -- waiting {wait} s)")
            time.sleep(wait)
            e = A.answer_one(retriever, client, cache, chain, r["question"])
        if e.get("error") == "no_model":
            if not out_of_quota:
                print("    (the model's limit is used up -- questions that need it are skipped; the rest still run)")
            out_of_quota = True
            waiting.append(r["id"])
            r.update(answer="", not_stated="", d1="", cited="", seconds="", model="", error="waiting for model",
                     verdict="", note="")
            write_rows(RESULTS, rows)
            continue
        r.update(answer=(e.get("answer") or "").strip(), not_stated="yes" if e.get("not_stated") else "no",
                 d1="yes" if e.get("structured") else "no",
                 cited=" ".join(c.get("tag", "") for c in e.get("citations") or []),
                 seconds=f"{e.get('seconds') or (time.time() - t0):.1f}", model=e.get("model") or "",
                 error=e.get("error") or "", verdict="", note="")
        write_rows(RESULTS, rows)
        flag = "NOT STATED" if r["not_stated"] == "yes" else ("D1" if r["d1"] == "yes" else "")
        print(f"[{i}/{len(todo)}] {r['id']} {r['category']:<20} {r['seconds']:>5}s  {flag}")
    summary(rows)
    if waiting:
        print(f"\nWaiting for the model limit ({len(waiting)}): {', '.join(waiting)}\n"
              f"Run again later with:  --only {','.join(waiting)}")
    print(f"\nResults: {RESULTS}")


if __name__ == "__main__":
    main()
