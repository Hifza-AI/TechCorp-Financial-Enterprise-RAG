"""
calc_check.py - score the calculation set (eval/calc_questions.csv) by number, not by wording.

Every gold answer is a number from a fixed formula (calc_gold.py), so a run is scored by a fixed rule instead of
hand labels: an answer is correct when it states each gold number (all of them for a comparison), read in the
gold's unit (billion / million, %, days, times) and equal to it within half a unit of the last digit that either
side gives ($805.70 million = $805.7 million; $0.81 billion = $805.7 million). The sign is not compared, because
answers write a negative figure as "negative $57.91 million"; the two signed cases (C14, C17) were checked by hand.

    python STAGE_1/calc_check.py STAGE_1/eval/calc_before.json STAGE_1/eval/calc_after.json
"""
import csv
import json
import re
import sys
from pathlib import Path

NUM = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(billion|million|thousand|%|percent(?:age points?)?|days?|times|x|×)?",
                 re.I)
SCALE = {"billion": 1e9, "million": 1e6, "thousand": 1e3}


def parse(text):
    """-> [(value, unit_scale or None, step)]: every number with its scale and the size of its last digit."""
    out = []
    for m in NUM.finditer(text.replace("**", "")):
        raw, unit = m.group(1).replace(",", ""), (m.group(2) or "").lower()
        if re.fullmatch(r"(?:19|20)\d\d", raw) and not unit:          # a year
            continue
        dec = len(raw.split(".")[1]) if "." in raw else 0
        out.append((float(raw), SCALE.get(unit), 10 ** -dec))
    return out


def has(answer, gold):
    """Does the answer state this gold figure? Compared in the gold's unit, sign ignored."""
    g = parse(gold)
    if not g:
        return False
    gv, gs, gstep = g[0]
    for v, s, step in parse(answer):
        if gs and s:                                     # both money: convert to the gold's scale
            v, step = v * s / gs, step * s / gs
        elif bool(gs) != bool(s):
            continue
        if abs(v - gv) <= max(gstep, step) / 2 + 1e-9:
            return True
    return False


def score(run, gold):
    res = {}
    for q in gold:
        ans = run.get(q["id"], {}).get("answer", "")
        res[q["id"]] = all(has(ans, part) for part in q["answer"].split("|"))
    return res


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    gold = list(csv.DictReader(open(Path(__file__).parent / "eval" / "calc_questions.csv", encoding="utf-8")))
    runs = [(Path(p).stem, {d["id"]: d for d in json.loads(Path(p).read_text(encoding="utf-8"))})
            for p in sys.argv[1:]]
    if not runs:
        raise SystemExit(__doc__)
    scores = [(name, score(run, gold)) for name, run in runs]
    print(f"{'id':<5}" + "".join(f"{name:>16}" for name, _ in scores) + "   gold")
    for q in gold:
        print(f"{q['id']:<5}" + "".join(f"{'correct' if s[q['id']] else '-':>16}" for _, s in scores)
              + f"   {q['answer']}")
    print("\n" + "".join(f"{name}: {sum(s.values())}/{len(s)}   " for name, s in scores))


if __name__ == "__main__":
    main()
