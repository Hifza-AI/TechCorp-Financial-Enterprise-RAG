"""
eval_answers.py  -  evaluation of the RAG ANSWERS (retriever.py --test evaluates retrieval).

Runs the 100 fair-test questions (test_questions.csv, with gold answer + page) through answer.py and classifies
each one itself:

  correct         the right number / name is in the answer
  generation      the gold answer WAS in the sources given to the model but not in its answer (model error)
  retrieval       not in the sources (top-k) but in the top 30 (ranking error)
  not_found       the gold sentence is not word for word in the top 30. This says nothing about the answer: a gold
                  answer written by hand is never word for word in a filing. Shown as "? read by hand".
  refused         the retriever said "not found" (company / year not recognised)
  no_model        model free-tier limit -- run again later; the question is asked again automatically
  too_large       prompt larger than the model's free-tier per-minute limit -- waiting will not help; kept out
                  of the score and reported separately (to retry, remove it with drop_answers.py)

For the free tier: questions already answered are NOT asked again (resumes from the results file), and --limit
runs only N new questions per run.

    python STAGE_1/eval_answers.py --limit 25        # 25 new questions
    python STAGE_1/eval_answers.py --report          # only the summary so far, no API calls

LLM judge (--judge): exact match looks at words, not meaning (5 of 25 verdicts were wrong). The judge gets the
question, the gold answer, the sources and our answer; it says whether the answer is correct / partial / wrong, and
which part of the answer is NOT in the sources (hallucination). Answers not yet judged are judged first.
    python STAGE_1/eval_answers.py --judge --limit 25
"""
import argparse
import os
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import answer as A                                                             # noqa: E402
from retriever import Retriever, load_gold, _gold_pattern, _soft, gold_check  # noqa: E402

DEEP_K = 30
JUDGE_VERSION = 3          # v2: judge also gets section / page; v3: special check of full forms of names / abbreviations
VERDICTS = ["correct", "partial", "wrong"]

JUDGE_PROMPT = """You are grading an answer produced by a retrieval-augmented system over SEC 10-K filings.

QUESTION: {question}

REFERENCE ANSWER (the key fact; alternatives separated by "|"): {gold}

SOURCES given to the system (the header line of each source, including its section heading, is part of the
source and counts as support):
{sources}

SYSTEM ANSWER:
{answer}

Grade two things:
1. verdict: "correct" if the system answer conveys the reference fact (wording may differ, any language);
   "partial" if it conveys only part of it or mixes it with a wrong statement; "wrong" if it misses it,
   contradicts it, or says the information is not available.
2. unsupported: every statement in the system answer that is NOT supported by the SOURCES. Check carefully:
   - every name of a company, segment, product or person, and every spelled-out form of an abbreviation
     (if the sources only say "CWT", an answer saying "WeatherTech (CWT)" is unsupported);
   - every number and what it measures (a total stated as a change is unsupported);
   - computed values (differences, percentages) are supported only if the arithmetic from cited numbers is right.
   Quote each unsupported piece briefly. Empty list if everything is supported.

Reply with JSON only, no other text:
{{"verdict": "correct|partial|wrong", "unsupported": ["..."], "reason": "one sentence"}}"""
CATS = ["correct", "generation", "retrieval", "not_found", "refused", "no_model", "too_large"]
SKIP = ("no_model", "too_large")        # no answer was produced -- not counted in percentages


def gold_in_answer(row, text):
    soft = _soft(A.clean_answer(text).replace("**", "").replace("__", ""))
    return any(_gold_pattern(x.strip()).search(soft) for x in (row.get("answer") or "").split("|") if x.strip())


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _nums(text):
    return {n.replace(",", "").rstrip(".") for n in _NUM.findall(text or "")}


def _key_nums(text):
    """Real numbers: 3+ digits or with a decimal; not years (1900-2099) or small numbers such as dates.
    If an alternative holds only a year (e.g. "1925"), that year."""
    ns = _nums(text)
    key = {n for n in ns if ("." in n or len(n.replace(".", "")) >= 3) and not re.fullmatch(r"(?:19|20)\d\d", n)}
    return key or {n for n in ns if re.fullmatch(r"(?:19|20)\d\d", n)}


def number_in_answer(row, text):
    """Number questions: are ALL numbers of any one gold alternative in the answer? (numbers only, not the sentence).
    Numbers already in the question (years) do not count. None = the check does not apply to this question."""
    if (row.get("type") or "").strip().lower() != "number":
        return None
    have, asked = _nums(A.clean_answer(text)), _nums(row.get("question"))
    alts = [x for x in (row.get("answer") or "").split("|") if x.strip()]
    wanted = [n for n in (_key_nums(a) - asked for a in alts) if n]
    return any(n <= have for n in wanted) if wanted else None


LONG_GOLD = 12             # a gold answer longer than this many words is a summary, not a phrase to look for


def on_screen(row, cat, answer):
    """(mark, label): what the automatic check really knows. "✗ not_found" next to 26 answers of which 21 were right
    (29 Dec 2026) told the reader the opposite of the truth. Number cards are checked against their SEC value."""
    if cat in SKIP:
        return {"no_model": "…"}.get(cat, "–"), cat
    if row.get("sec_value"):
        from number_cards import classify
        k = classify(answer, row)
        return ("✓" if k == "correct" else "✗"), k
    if cat == "correct":
        return "✓", cat
    golds = [x for x in (row.get("answer") or "").split("|") if x.strip()]
    if cat == "not_found" or (cat == "generation" and golds and min(len(x.split()) for x in golds) > LONG_GOLD):
        return "?", "read by hand"
    return "✗", cat


def as_results(sources):
    return [{"company": s["company_key"], "year": s["year"], "text": s["text"]} for s in sources]


def said(entry):
    """The direct answer: figures of its second part (details.py) must not make a wrong answer look right."""
    return entry.get("direct") or entry["answer"]


def judge(retriever, row, entry):
    if entry.get("error") == "too_large":
        return "too_large", None
    if entry.get("error") in ("no_model", "network"):
        return "no_model", None
    if not entry["retrieval_matched"]:
        return "refused", None
    if gold_in_answer(row, said(entry)):
        return "correct", None
    src_ranks = gold_check(retriever, row, as_results(entry["sources"]))
    if src_ranks:
        return "generation", src_ranks
    deep = retriever.search(row["question"], top_k=DEEP_K)
    if deep["matched"]:
        deep_ranks = gold_check(retriever, row, deep["results"])
        if deep_ranks:
            return "retrieval", deep_ranks
    return "not_found", None


def make_judge_chain(client):
    """A judge from a DIFFERENT company than the answering model is better (a model rates its own answers higher).
    JUDGE_MODELS if given; otherwise Groq first if there is a Groq key, then Gemini."""
    if A._env_list("JUDGE_MODELS"):
        return A.build_chain(client, env_name="JUDGE_MODELS")
    chain = A.build_chain(client)
    chain.models = [m for m in chain.models if m.startswith("groq:")] + \
                   [m for m in chain.models if not m.startswith("groq:")]
    return chain


def judge_llm(chain, client, cache, d):
    """LLM verdict on one answer -> dict(verdict, unsupported, reason, model) or None (limit / internet)."""
    srcs = "\n\n".join(
        f"[{s['tag']}] {s['company']} FY{s['year']} | PDF page {A.page_str(s.get('pages'))} | "
        f"section: {s.get('section', '')}\n{s['text']}" for s in d["sources"]) or "(none)"
    prompt = JUDGE_PROMPT.format(question=d["question"], gold=d["gold"], sources=srcs, answer=d["answer"])
    key = A.Cache.key(f"judge-v{JUDGE_VERSION}", prompt)
    hit = cache.get(key)
    if isinstance(hit, dict) and "verdict" in hit:
        return hit
    try:
        model, text = chain.generate(client, prompt, log=lambda m: print(f"    ({m})"), system="")
    except A.TooLarge as e:          # judge prompt over the judge model's limit: retrying is useless, check by hand
        return {"verdict": "too_large", "unsupported": [], "model": str(e), "version": JUDGE_VERSION,
                "reason": "judge prompt over the judge model's free-tier limit -- label this answer by hand"}
    except (A.DailyQuota, A.NetworkDown):
        return None
    m = re.search(r"\{.*\}", text, re.S)
    try:
        out = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        out = {}
    verdict = str(out.get("verdict", "")).strip().lower()
    res = {"verdict": verdict if verdict in VERDICTS else "unparsed",
           "unsupported": [str(x) for x in (out.get("unsupported") or []) if str(x).strip()],
           "reason": str(out.get("reason", ""))[:300], "model": model, "version": JUDGE_VERSION}
    if res["verdict"] != "unparsed":
        cache.put(key, res)
    return res


def report(done, rows):
    n = len(done)
    counts = {c: sum(1 for d in done.values() if d["category"] == c) for c in CATS}
    answered = n - counts["no_model"] - counts["too_large"]
    print("\n" + "=" * 70)
    print(f"ANSWER EVALUATION: {n}/{len(rows)} questions run ({answered} answered)")
    print("=" * 70)
    rowmap = {r["id"]: r for r in rows if isinstance(r, dict)}
    labels = [on_screen(rowmap.get(d["id"], {"answer": d.get("gold")}), d["category"], said(d))[1] for d in done.values()]
    by_hand = labels.count("read by hand")
    for c in dict.fromkeys(["correct"] + sorted(set(labels) - {"correct", "read by hand"}) + ["read by hand"]):
        if labels.count(c):
            pct = f"{100 * labels.count(c) / answered:5.1f}%" if answered and not by_hand and c not in SKIP else ""
            print(f"  {c:<13} {labels.count(c):>4}   {pct}")
    if by_hand:
        print(f"\n  {by_hand} answers cannot be marked by this script: their gold answer is written in other words than the "
              "filing.\n  This is NOT an error count. Read each of them next to its gold answer.")
    elif answered and not any(r.get("sec_value") for r in rowmap.values()):
        print(f"\n  Exact phrase match: {counts['correct']}/{answered} = {100 * counts['correct'] / answered:.1f}%"
              "   (strict: gold sentence verbatim; underestimates descriptive answers)")
    numq = [d for d in done.values() if d["category"] not in SKIP + ("refused",)
            and (number_in_answer(rowmap[d["id"]], said(d)) if d["id"] in rowmap else d.get("number_match")) is not None]
    # not for a hand-written gold (it also lists figures nobody asked for) nor for number cards ("13.444 billion" is
    # never printed like that in a filing; they are marked against the SEC value above)
    if numq and not by_hand and not any(r.get("sec_value") for r in rowmap.values()):
        ok = [d for d in numq if (number_in_answer(rowmap[d["id"]], said(d)) if d["id"] in rowmap
                                  else d.get("number_match"))]
        print(f"  Number questions (right number in answer): {len(ok)}/{len(numq)} = {100 * len(ok) / len(numq):.1f}%"
              + (f"   wrong: {', '.join(sorted({d['id'] for d in numq} - {d['id'] for d in ok}))}" if len(ok) < len(numq) else ""))
    for c in sorted(set(labels) - {"correct", "read by hand"} - set(SKIP)):
        print(f"  {c}: {', '.join(d['id'] for d, x in zip(done.values(), labels) if x == c)}")
    judged = [d for d in done.values() if (d.get("judge") or {}).get("verdict") in VERDICTS]
    if judged:
        J = len(judged)
        v = {x: [d["id"] for d in judged if d["judge"]["verdict"] == x] for x in VERDICTS}
        hall = [d["id"] for d in judged if d["judge"]["unsupported"]]
        print(f"\n  LLM JUDGE ({J} answers):")
        big = [d["id"] for d in done.values() if (d.get("judge") or {}).get("verdict") == "too_large"]
        if big:
            print(f"    (could not be judged -- prompt over the judge model's limit, label by hand: {', '.join(big)})")
        print(f"    correct {len(v['correct']):>4}   {100 * len(v['correct']) / J:5.1f}%")
        print(f"    partial {len(v['partial']):>4}   {100 * len(v['partial']) / J:5.1f}%")
        print(f"    wrong   {len(v['wrong']):>4}   {100 * len(v['wrong']) / J:5.1f}%")
        print(f"    Faithfulness (nothing unsupported): {J - len(hall)}/{J} = {100 * (J - len(hall)) / J:.1f}%")
        for x in ("partial", "wrong"):
            if v[x]:
                print(f"    {x}: {', '.join(v[x])}")
        if hall:
            print(f"    unsupported baatein: {', '.join(hall)}")
        flips = [d["id"] for d in judged if (d["category"] == "correct") != (d["judge"]["verdict"] == "correct")]
        if flips:
            print(f"    exact match and judge disagree: {', '.join(flips)}  (check these by hand)")
    print()


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", default="STAGE_1/test_questions.csv")
    ap.add_argument("--out", default="STAGE_1/eval/answers_t100.json")
    ap.add_argument("--store", default="STAGE_1/vector_store")
    ap.add_argument("--cache", default="STAGE_1/answer_cache.json")
    ap.add_argument("--limit", type=int, default=25, help="how many NEW questions in this run (default 25)")
    ap.add_argument("--pause", type=float, default=4.0, help="seconds to wait after each question (per-minute limit)")
    ap.add_argument("--report", action="store_true", help="only show the summary, run nothing")
    ap.add_argument("--judge", action="store_true", help="also run the LLM judge (unjudged answers first)")
    a = ap.parse_args()

    gold = load_gold(a.gold)
    rows = sorted(gold.values(), key=lambda r: int("".join(ch for ch in r.get("id", "0") if ch.isdigit()) or 0))
    if not rows:
        raise SystemExit(f"Test questions not found: {a.gold}")
    out = Path(a.out)
    done = {d["id"]: d for d in json.loads(out.read_text(encoding="utf-8"))} if out.exists() else {}

    if a.report:
        report(done, rows)
        return

    todo = [r for r in rows if r["id"] not in done or done[r["id"]]["category"] == "no_model"][:a.limit]
    unjudged = [d for d in done.values() if d["category"] not in SKIP + ("refused",)
                and (d.get("judge") or {}).get("verdict") not in VERDICTS + ["too_large"]] if a.judge else []
    if not todo and not unjudged:
        report(done, rows)
        print("All questions done." + (" All judged as well." if a.judge else ""))
        return

    A.load_env()
    # The model must not change silently during an evaluation: choose the model line explicitly, or stop.
    missing = [v for v in ("LLM_MODELS",) + (("JUDGE_MODELS",) if a.judge else ()) if not os.environ.get(v)]
    if missing:
        raise SystemExit(f"{' and '.join(missing)} not set -- the default models (Gemini etc.) would be mixed in and "
                         f"the comparison would be wrong. Set it first, for example:\n"
                         f'  $env:LLM_MODELS="groq:openai/gpt-oss-120b"\n  $env:JUDGE_MODELS="groq:qwen/qwen3.8-27b"')
    client = A.make_client()
    chain = A.build_chain(client)
    judge_chain = make_judge_chain(client) if a.judge else None
    retriever = Retriever(a.store)
    cache = A.Cache(a.cache)
    out.parent.mkdir(parents=True, exist_ok=True)

    def save():
        out.write_text(json.dumps(sorted(done.values(), key=lambda d: int(d["id"][1:])), ensure_ascii=False,
                                  indent=1), encoding="utf-8")

    budget = a.limit
    if unjudged:                                         # judge older answers first
        print(f"\nJudge: {min(len(unjudged), budget)} older answers\n")
        for d in sorted(unjudged, key=lambda d: int(d["id"][1:]))[:budget]:
            res = judge_llm(judge_chain, client, cache, d)
            if res is None:
                print("\nModel limit / internet -- the judge stopped here. Run again later.")
                save()
                report(done, rows)
                return
            d["judge"] = res
            budget -= 1
            print(f"  {d['id']:<5} judge: {res['verdict']:<8} {'(unsupported: ' + str(len(res['unsupported'])) + ')' if res['unsupported'] else ''}")
            save()
            time.sleep(a.pause)
        todo = todo[:max(budget, 0)]
        if not todo:
            report(done, rows)
            return

    print(f"\n{len(todo)} questions to run (already done: {sum(1 for d in done.values() if d['category'] not in SKIP)})\n")
    for i, row in enumerate(todo, 1):
        entry = A.answer_one(retriever, client, cache, chain, row["question"])
        # The free tier allows about two answers a minute: a busy model is waited for (twice) before the run stops,
        # so a per-minute limit is not mistaken for the daily one.
        for wait in (65, 65):
            if entry.get("error") != "no_model":
                break
            print(f"    (model busy -- waiting {wait} s)")
            time.sleep(wait)
            entry = A.answer_one(retriever, client, cache, chain, row["question"])
        cat, ranks = judge(retriever, row, entry)
        done[row["id"]] = {
            "id": row["id"], "question": row["question"], "gold": row.get("answer"), "gold_page": row.get("page"),
            "company": row.get("company"), "year": row.get("year"), "type": row.get("type"),
            "category": cat, "gold_ranks": ranks, "answer": entry["answer"], "model": entry.get("model"),
            "direct": said(entry), "details_removed": entry.get("details_removed") or [],
            "number_match": number_in_answer(row, said(entry)) if entry.get("retrieval_matched") else None,
            "cached": entry.get("cached"), "seconds": entry.get("seconds"),
            "structured": entry.get("structured", False),
            "provider": entry.get("provider"), "out_tokens": entry.get("out_tokens"), "effort": A.effort(),
            "prompt_version": A.PROMPT_VERSION,
            "sources": [{k: s[k] for k in ("tag", "company", "year", "pages", "section", "type", "text")}
                        | ({"printed": s["printed"]} if s.get("printed") else {}) for s in entry.get("sources", [])],
        }
        jtxt = ""
        if a.judge and cat not in SKIP + ("refused",):
            res = judge_llm(judge_chain, client, cache, done[row["id"]])
            if res is not None:
                done[row["id"]]["judge"] = res
                jtxt = f"  judge: {res['verdict']}" + (f" (unsupported: {len(res['unsupported'])})" if res["unsupported"] else "")
        save()
        mark, label = on_screen(row, cat, said(entry))
        print(f"[{i:>3}/{len(todo)}] {row['id']:<5} {mark} {label:<13} {row['question'][:55]}{jtxt}")
        if cat == "no_model":
            if entry.get("error") == "network":
                print("\nNo internet. Fix the connection and run the same command again -- it resumes from here.")
            else:
                print("\nThe model is still busy after two waits, so its daily limit is probably used up. Run the same "
                      "command later; it continues from here.")
            break
        if not entry.get("cached"):
            time.sleep(a.pause)

    report(done, rows)


if __name__ == "__main__":
    main()