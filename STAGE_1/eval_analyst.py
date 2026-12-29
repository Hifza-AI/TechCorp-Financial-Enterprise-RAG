"""
eval_analyst.py  -  does the analyst (analyst.py) work for EVERY sector, not only for the questions it was built on?

Three questions per sector, drawn at random with a fixed seed: a ranking ("top 5"), a comparison of two companies, and
"should I invest in ...?". No company is drawn twice, and half of the questions are in Roman Urdu.

    python STAGE_1/eval_analyst.py make            -> STAGE_1/eval/analyst_questions.csv   (written once, then frozen)
    python STAGE_1/eval_analyst.py run             -> STAGE_1/eval/answers_analyst.json    (stopped? run it again)
    python STAGE_1/eval_analyst.py report

What the report counts, per answer:
  route      the question reached the right tool with the right companies
  corrected  wrong sentences that the check found in the draft and had written again
  left       problems that are still there: this must be 0
Python cannot judge everything (is a reason convincing, is the risk the important one), so the answers are saved with
their facts and sources, to be read.
"""
import argparse
import csv
import json
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import query_understanding as Q      # noqa: E402
import sectors as S                  # noqa: E402

QUESTIONS = HERE / "eval" / "analyst_questions.csv"
ANSWERS = HERE / "eval" / "answers_analyst.json"
SAID = {"Aerospace & Defense": "aerospace and defense", "Consumer Goods": "consumer goods", "Energy": "energy",
        "Industrials": "industrial", "Media & Entertainment": "media and entertainment", "Payments & Fintech": "payments",
        "Restaurants": "restaurant", "Retail & E-commerce": "retail", "Technology": "tech", "Transportation": "transport"}
FORMS = {"rank": ("What are the top 5 {s} companies?", "{s} mein top 5 companies kaun si hain?"),
         "pair": ("Compare {a} and {b}", "{a} aur {b} ka muqabla karo"),
         "advice": ("Should I invest in {a}?", "Kya mujhe {a} mein invest karna chahiye?")}
TOOL = {"rank": "sector_rank", "pair": "compare", "advice": "advice"}
FIELDS = ["id", "kind", "sector", "question", "companies"]


def make(db, seed=2031, display=str, understood=None):
    """-> rows. understood(question) -> companies the rules find; a name that is not understood is not drawn."""
    rng, rows = random.Random(seed), []
    for i, sector in enumerate(S.all_sectors()):
        pool = list(S.companies_in(sector, db))
        rng.shuffle(pool)
        if understood:
            pool = [c for c in pool if understood(f"Compare {display(c)} and others") == [c]]
        if len(pool) < 3:
            continue
        for k, (kind, comps) in enumerate((("rank", []), ("pair", pool[:2]), ("advice", pool[2:3]))):
            form = FORMS[kind][(i + k) % 2]
            names = [display(c) for c in comps]
            q = form.format(s=SAID.get(sector, sector.lower()), a=names[0] if names else "", b=names[-1] if names else "")
            rows.append({"id": f"A{len(rows) + 1:02d}", "kind": kind, "sector": sector, "question": q[0].upper() + q[1:],
                         "companies": "|".join(comps)})
    return rows


def routed(row, entry, db):
    """Did the question reach the right tool, with the right companies?"""
    if not entry or entry.get("tool") != TOOL[row["kind"]]:
        return False
    want, got = [c for c in row["companies"].split("|") if c], list(entry.get("companies") or [])
    if row["kind"] == "rank":
        return len(got) == 5 and set(got) <= set(S.companies_in(row["sector"], db))
    return sorted(got) == sorted(want)


def keep(row, entry, ok):
    """What is saved of one answer: enough to read it next to its facts and sources."""
    e = entry or {}
    c = e.get("check") or {}
    return {**row, "route": ok, "tool": e.get("tool"), "got": e.get("companies"), "answer": e.get("answer") or "",
            "error": e.get("error"), "model": e.get("model"), "seconds": e.get("seconds"), "stances": e.get("stances"),
            "tested": c.get("tested"), "found": c.get("found") or [], "left": c.get("left") or [], "table": e.get("table"),
            "sources": [{k: s.get(k) for k in ("tag", "company", "year", "section", "pages", "cited", "text")}
                        for s in e.get("sources") or []]}


def line(d):
    if d.get("error"):
        return f"{d['id']} {d['kind']:<6} {d['sector']:<22} no answer ({d['error']})"
    state = "✗ not understood" if not d["route"] else ("✓" if not d["left"] else "!")
    return (f"{d['id']} {d['kind']:<6} {d['sector']:<22} {state}  corrected {len(d['found'])}, left {len(d['left'])}, "
            f"{len(d['answer'].split())} words, {sum(bool(s['cited']) for s in d['sources'])} sources, {d['seconds']} s")


def report(done):
    rows = [d for d in done if not d.get("error")]
    clean = [d for d in rows if d["route"] and not d["left"]]
    print("\n" + "=" * 78)
    print(f"ANALYST: {len(rows)} answers;  understood {sum(d['route'] for d in rows)};  nothing wrong left in {len(clean)}")
    print(f"  wrong sentences found in the drafts and written again: {sum(len(d['found']) for d in rows)}")
    if rows:
        print(f"  average {sum(len(d['answer'].split()) for d in rows) // len(rows)} words, "
              f"{sum(d['seconds'] or 0 for d in rows) / len(rows):.0f} seconds")
    for d in rows:
        if d["left"] or not d["route"]:
            print(f"\n  {d['id']} {d['question']}")
            if not d["route"]:
                print(f"     went to {d['tool']} with {d['got']}")
            for x in d["left"]:
                print(f"     left: {x[:220]}")
    print("=" * 78)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).exists() else []


def run(a):
    import agent as AG
    import analyst as AY
    import answer as A
    from retriever import Retriever
    rows = list(csv.DictReader(open(a.questions, encoding="utf-8-sig")))
    done = {d["id"]: d for d in load(a.out) if not d.get("error")}
    todo = [r for r in rows if r["id"] not in done and (not a.only or r["kind"] == a.only)][:a.limit]
    if todo:
        A.load_env()
        client = A.make_client()
        chain, llm = A.build_chain(client), Q.default_llm()
        retriever, cache, agent = Retriever(a.store), A.Cache(a.cache), AG.Agent(a.db)
        print(f"\n{len(todo)} questions to run (already done: {len(done)})\n")
    for i, r in enumerate(todo, 1):
        entry = AY.answer(r["question"], retriever, client, chain, cache, agent, llm=llm, log=lambda m: None)
        done[r["id"]] = keep(r, entry, routed(r, entry, a.db))
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps([done[k] for k in sorted(done)], ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[{i:>2}/{len(todo)}] {line(done[r['id']])}", flush=True)
        if (entry or {}).get("error"):               # "too_large" = only the small free fallback is left: no credit
            print("\nStopped (no internet, or the OpenRouter credit is used up). Run the same command again: it goes "
                  "on from here.")
            break
        time.sleep(a.pause)
    report([done[k] for k in sorted(done)])


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["make", "run", "report"])
    ap.add_argument("--db", default=str(HERE / "facts.db"))
    ap.add_argument("--store", default=str(HERE / "vector_store"))
    ap.add_argument("--cache", default=str(HERE / "answer_cache.json"))
    ap.add_argument("--questions", default=str(QUESTIONS))
    ap.add_argument("--out", default=str(ANSWERS))
    ap.add_argument("--seed", type=int, default=2031)
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--only", choices=list(FORMS))
    ap.add_argument("--pause", type=float, default=1.0)
    a = ap.parse_args()
    if a.cmd == "make":
        if Path(a.questions).exists():
            raise SystemExit(f"{a.questions} already exists and is not overwritten")
        from retriever import display_name
        aliases = Q.company_aliases()
        rows = make(a.db, a.seed, display_name, lambda q: Q.find_companies(q, aliases))
        Path(a.questions).parent.mkdir(parents=True, exist_ok=True)
        with open(a.questions, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, FIELDS)
            w.writeheader()
            w.writerows(rows)
        print("\n".join(f"{r['id']}  {r['question']}" for r in rows) + f"\n\n{len(rows)} questions -> {a.questions}")
    elif a.cmd == "run":
        if not Path(a.questions).exists():
            raise SystemExit("No questions yet. First run:  python STAGE_1/eval_analyst.py make")
        run(a)
    else:
        report(load(a.out))


if __name__ == "__main__":
    main()
