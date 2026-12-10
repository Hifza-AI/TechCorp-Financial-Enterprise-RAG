"""
compare_runs.py  -  compare two evaluation runs question by question (ablation: without vs with SQL [D1]).

    python STAGE_1/compare_runs.py STAGE_1/eval/cmp_gptoss120b_v3.json STAGE_1/eval/cmp_gptoss120b_sql.json

Shows, for both runs: judge accuracy, number questions answered correctly, faithfulness -- and only the questions
whose judge verdict changed (better / worse). A question counts only if it is in both runs (a fair comparison).
"""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

RANK = {"correct": 2, "partial": 1, "wrong": 0}


def load(p):
    return {d["id"]: d for d in json.loads(Path(p).read_text(encoding="utf-8"))}


def wilson(k, n, z=1.96):
    if not n:
        return 0.0, 0.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def number_mark(d):
    from eval_answers import number_in_answer          # the same rule as in the eval_answers report
    return number_in_answer({"type": d.get("type"), "answer": d.get("gold"), "question": d.get("question")},
                            d.get("answer") or "")


def verdict(d):
    return (d.get("judge") or {}).get("verdict")


def stats(rows):
    j = [d for d in rows if verdict(d) in RANK]
    ok = sum(verdict(d) == "correct" for d in j)
    faith = sum(not (d.get("judge") or {}).get("unsupported") for d in j)
    # Recompute the number check from the answer (as in the eval_answers report): older files store number_match
    # for only some questions, so relying on it would not count both runs the same way.
    marks = [(d, number_mark(d)) for d in rows]
    num = [d for d, m in marks if m is not None]
    nok = sum(bool(m) for _, m in marks if m is not None)
    return len(j), ok, faith, len(num), nok


def line(label, k, n):
    lo, hi = wilson(k, n)
    return f"  {label:<34}{k:>4}/{n:<4}{100 * k / n if n else 0:6.1f}%   (95% CI {100 * lo:.1f}-{100 * hi:.1f})"


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    a, b = load(sys.argv[1]), load(sys.argv[2])
    ids = sorted(set(a) & set(b), key=lambda i: int(i[1:]))
    ids = [i for i in ids if verdict(a[i]) in RANK and verdict(b[i]) in RANK]
    if not ids:
        raise SystemExit("No judged questions are common to both runs.")
    A, B = [a[i] for i in ids], [b[i] for i in ids]
    print(f"\nCOMPARISON ({len(ids)} common questions, judged in both)\n  A = {sys.argv[1]}\n  B = {sys.argv[2]}\n")
    for name, rows in (("A", A), ("B", B)):
        n, ok, faith, nn, nok = stats(rows)
        print(f"{name}:")
        print(line("judge: correct", ok, n))
        print(line("faithfulness (nothing unsupported)", faith, n))
        if nn:
            print(line("number questions: right number in answer", nok, nn))
    sd = [i for i in ids if b[i].get("structured")]
    print(f"\nQuestions with [D1] (SQL) in B: {len(sd)}" + (f"  ({', '.join(sd)})" if sd else ""))
    if sd:
        sa = sum(verdict(a[i]) == "correct" for i in sd)
        sb = sum(verdict(b[i]) == "correct" for i in sd)
        print(f"  judge correct on these:  A {sa}/{len(sd)}  ->  B {sb}/{len(sd)}")
    better = [i for i in ids if RANK[verdict(b[i])] > RANK[verdict(a[i])]]
    worse = [i for i in ids if RANK[verdict(b[i])] < RANK[verdict(a[i])]]
    print(f"\nBetter ({len(better)}):")
    for i in better:
        print(f"  {i:<5} {verdict(a[i])} -> {verdict(b[i])}  {'[D1] ' if b[i].get('structured') else ''}{a[i]['question'][:70]}")
    print(f"Worse ({len(worse)}):")
    for i in worse:
        print(f"  {i:<5} {verdict(a[i])} -> {verdict(b[i])}  {'[D1] ' if b[i].get('structured') else ''}{a[i]['question'][:70]}")
    print()


if __name__ == "__main__":
    main()