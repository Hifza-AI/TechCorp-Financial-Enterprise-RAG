"""
judge_calibration.py  -  check the LLM judge: human (Hifza) labels vs Qwen judge verdicts.

    python STAGE_1/judge_calibration.py make     -> STAGE_1/eval/judge_review.html  (open in a browser)
    python STAGE_1/judge_calibration.py report   -> agreement + kappa from STAGE_1/eval/judge_labels.csv

Held-out (final test): a human label for every answer, judged or not; broken down by type and difficulty:
    python STAGE_1/judge_calibration.py --run STAGE_1/eval/held_out_final.json --name held_out --all make
    python STAGE_1/judge_calibration.py --run STAGE_1/eval/held_out_final.json --name held_out --all \
        --gold STAGE_1/eval/held_out_questions.csv report
    -> STAGE_1/eval/held_out_review.html and STAGE_1/eval/held_out_labels.csv

Why: our 88% is an "LLM judge" number. How accurate the judge itself is gets measured against human labels.
The report states: "LLM judge agreed with human labels on X% (Cohen's kappa = Y)".

BLIND: the review page does NOT show the judge verdict or exact-match -- otherwise the human leans towards it.
Each question on the page shows: the question, the gold answer (PDF page), the model answer, and the sources the
model was given. For each answer, mark correct / partial / wrong, and tick "made-up claim" if something is not in
the sources. Progress saves in the browser; at the end "Download labels CSV" -> STAGE_1/eval/judge_labels.csv
"""
import argparse
import csv
import html
import json
import math
import re
from collections import Counter
from pathlib import Path

VERDICTS = ("correct", "partial", "wrong")


def load_run(path, all_answered=False):
    """all_answered: every question that got an answer (judged or not, e.g. too_large); otherwise only judged ones."""
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    if all_answered:
        return [d for d in rows if d.get("category") not in ("no_model", "too_large")]
    return [d for d in rows if (d.get("judge") or {}).get("verdict") in VERDICTS]


def make(run, out, name="judge", all_answered=False):
    rows = load_run(run, all_answered)
    cards = []
    for d in rows:
        cited = []
        for s in d.get("sources", []):
            pages = "-".join(str(p) for p in (s.get("pages") or [])[:2]) or "database"
            head = f"[{s['tag']}] {s.get('company', '')} FY{s.get('year', '')} | p{pages} | {s.get('section', '')[-90:]}"
            body = html.escape(s.get("text", ""))
            used = f"[{s['tag']}]" in (d.get("answer") or "")
            cited.append(f"<details{' open' if used else ''}><summary>{html.escape(head)}"
                         f"{' <b>(cited in the answer)</b>' if used else ''}</summary><pre>{body}</pre></details>")
        gold = html.escape(str(d.get("gold") or "-"))
        cards.append(f"""
<section class="card" id="{d['id']}" data-id="{d['id']}">
  <h2>{d['id']} <span class="q">{html.escape(d['question'])}</span></h2>
  <div class="gold"><b>Gold answer:</b> {gold} <span class="pg">(PDF page {html.escape(str(d.get('gold_page') or '?'))},
     {html.escape(str(d.get('company') or ''))} {html.escape(str(d.get('year') or ''))})</span></div>
  <div class="ans"><b>Model answer:</b><pre>{html.escape(d.get('answer') or '')}</pre></div>
  <div class="src"><b>Sources given to the model</b> (cited ones are open):{''.join(cited)}</div>
  <div class="lab">
    <label><input type="radio" name="v_{d['id']}" value="correct"> correct</label>
    <label><input type="radio" name="v_{d['id']}" value="partial"> partial</label>
    <label><input type="radio" name="v_{d['id']}" value="wrong"> wrong</label>
    <label class="uns"><input type="checkbox" name="u_{d['id']}"> made-up claim (not in the sources)</label>
    <input class="note" name="n_{d['id']}" placeholder="note (optional)">
  </div>
</section>""")
    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>{html.escape(name)} -- {len(rows)} answers</title>
<style>
body{{font-family:system-ui,Segoe UI,sans-serif;max-width:980px;margin:0 auto;padding:16px 16px 90px;background:#fafafa;color:#222}}
.card{{background:#fff;border:1px solid #ddd;border-radius:8px;padding:14px 18px;margin:16px 0}}
.card.done{{border-left:6px solid #2e7d32}}
h2{{font-size:16px;margin:0 0 8px}} .q{{font-weight:400}}
pre{{white-space:pre-wrap;font-family:inherit;margin:6px 0;line-height:1.45}}
.gold{{background:#eef6ee;padding:8px;border-radius:6px}} .pg{{color:#666;font-size:13px}}
.ans{{margin:10px 0}} .ans pre{{background:#f4f6fb;padding:8px;border-radius:6px}}
details{{margin:4px 0;font-size:13px}} details pre{{background:#fbfbf6;padding:6px;border-radius:4px}}
.lab{{margin-top:10px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}}
.lab label{{cursor:pointer}} .uns{{color:#a33}} .note{{flex:1;min-width:200px;padding:4px}}
.bar{{position:fixed;bottom:0;left:0;right:0;background:#222;color:#fff;padding:10px;text-align:center}}
.bar button{{margin-left:12px;padding:6px 14px;font-size:14px}}
.help{{background:#fff8e1;border:1px solid #f0d58a;padding:10px 14px;border-radius:8px;font-size:14px}}
</style></head><body>
<h1>{html.escape(name)} ({len(rows)} answers)</h1>
<div class="help"><b>How:</b> compare each answer with the gold answer and the sources.
<b>correct</b> = the question is answered correctly and fully. <b>partial</b> = right but incomplete, or one small error.
<b>wrong</b> = wrong, or "not found" although the answer was in the sources.
<b>made-up claim</b> = the answer states something that is not in the given sources (even if it looks true).
The gold answer is one example -- a correct answer in other words is also <b>correct</b>. Progress saves automatically.</div>
{''.join(cards)}
<div class="bar"><span id="prog"></span><button onclick="dl()">Download labels CSV</button></div>
<script>
const KEY="{'judge_calib_v1' if name == 'judge' else name + '_labels_v1'}";
let st={{}};try{{st=JSON.parse(localStorage.getItem(KEY)||"{{}}")}}catch(e){{st={{}}}}
function save(){{try{{localStorage.setItem(KEY,JSON.stringify(st))}}catch(e){{}}prog()}}
function prog(){{const cs=document.querySelectorAll(".card");let n=0;cs.forEach(c=>{{const d=st[c.dataset.id];
 const ok=d&&d.v;c.classList.toggle("done",!!ok);if(ok)n++}});document.getElementById("prog").textContent=n+" / "+cs.length+" done"}}
document.querySelectorAll(".card").forEach(c=>{{const id=c.dataset.id,d=st[id]||{{}};
 c.querySelectorAll("input").forEach(i=>{{
  if(i.type==="radio"&&d.v===i.value)i.checked=true;
  if(i.type==="checkbox"&&d.u)i.checked=true;
  if(i.classList.contains("note")&&d.n)i.value=d.n;
  i.addEventListener("change",()=>{{const x=st[id]||{{}};
   if(i.type==="radio")x.v=i.value; if(i.type==="checkbox")x.u=i.checked; if(i.classList.contains("note"))x.n=i.value;
   st[id]=x;save()}});
 }})}});
prog();
function dl(){{let rows=[["id","human_verdict","human_unsupported","note"]];
 document.querySelectorAll(".card").forEach(c=>{{const d=st[c.dataset.id]||{{}};
  rows.push([c.dataset.id,d.v||"",d.u?1:0,(d.n||"").replace(/"/g,"'")])}});
 const csv=rows.map(r=>r.map(x=>'"'+x+'"').join(",")).join("\\n");
 const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([csv],{{type:"text/csv"}}));
 a.download="{name}_labels.csv";a.click()}}
</script></body></html>"""
    out.write_text(page, encoding="utf-8")
    print(f"{out}: {len(rows)} answers. Open it in a browser (double-click), label them, and at the end "
          f"'Download labels CSV' -> STAGE_1/eval/{name}_labels.csv")


def kappa(pairs, labels):
    n = len(pairs)
    if not n:
        return float("nan")
    po = sum(a == b for a, b in pairs) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum(ca[l] * cb[l] for l in labels) / (n * n)
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


def wilson(k, n, z=1.96):
    if not n:
        return 0.0, 0.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def difficulty(notes):
    m = re.search(r"\b(easy|medium|hard)\b", notes or "", re.I)
    return m.group(1).lower() if m else "?"


def human_accuracy(answered, lab, gold_path):
    """The real number: human labels -- overall, by type and by difficulty (with Wilson 95% CI)."""
    gold = {}
    if gold_path and Path(gold_path).exists():
        with Path(gold_path).open(encoding="utf-8-sig") as f:
            gold = {r["id"]: r for r in csv.DictReader(f)}
    ids = [i for i in answered if i in lab]
    missing = [i for i in answered if i not in lab]

    def line(name, group):
        n = len(group)
        if not n:
            return
        c = sum(lab[i]["human_verdict"] == "correct" for i in group)
        p = sum(lab[i]["human_verdict"] == "partial" for i in group)
        lo, hi = wilson(c, n)
        print(f"    {name:<14} {c:>3}/{n:<3} correct = {100 * c / n:5.1f}%  (95% CI {100*lo:.1f}-{100*hi:.1f})"
              f"   partial {p}, wrong {n - c - p}")

    print(f"\nHUMAN LABELS -- {len(ids)} answers" + (f"  (still unlabelled: {', '.join(missing)})" if missing else ""))
    line("overall", ids)
    for key, fn in (("type", lambda i: (gold.get(i) or answered[i]).get("type") or "?"),
                    ("difficulty", lambda i: difficulty((gold.get(i) or {}).get("notes")))):
        groups = {}
        for i in ids:
            groups.setdefault(fn(i), []).append(i)
        print(f"  {key}:")
        for g in sorted(groups):
            line(g, groups[g])
    hu = [i for i in ids if lab[i].get("human_unsupported") in ("1", "true", "True")]
    print(f"  Faithfulness (no made-up claim): {len(ids) - len(hu)}/{len(ids)}" + (f"   made-up claim: {', '.join(hu)}" if hu else ""))


def report(run, labels_path, all_answered=False, gold_path=None):
    if not labels_path.exists():
        raise SystemExit(f"{labels_path} not found. Use 'Download labels CSV' on the review page and put the file here.")
    answered = {d["id"]: d for d in load_run(run, all_answered)}
    with labels_path.open(encoding="utf-8-sig") as f:
        lab = {r["id"]: r for r in csv.DictReader(f) if r.get("human_verdict") in VERDICTS}
    if all_answered:
        human_accuracy(answered, lab, gold_path)
    runs = {i: d for i, d in answered.items() if (d.get("judge") or {}).get("verdict") in VERDICTS}
    ids = [i for i in sorted(lab, key=lambda x: int(x[1:])) if i in runs]
    if not ids:
        raise SystemExit("No labelled answers found.")
    pairs = [(lab[i]["human_verdict"], runs[i]["judge"]["verdict"]) for i in ids]
    n = len(pairs)
    agree = sum(a == b for a, b in pairs)
    bin_pairs = [(a == "correct", b == "correct") for a, b in pairs]
    bagree = sum(a == b for a, b in bin_pairs)
    lo, hi = wilson(agree, n)
    blo, bhi = wilson(bagree, n)
    print(f"\nJUDGE CALIBRATION -- {n} answers (human vs Qwen judge)\n")
    print(f"  3 classes (correct/partial/wrong) agreement: {agree}/{n} = {100 * agree / n:.1f}%  (95% CI {100*lo:.1f}-{100*hi:.1f})")
    print(f"  Cohen's kappa (3 classes):                    {kappa(pairs, VERDICTS):.2f}")
    print(f"  correct vs rest agreement:                    {bagree}/{n} = {100 * bagree / n:.1f}%  (95% CI {100*blo:.1f}-{100*bhi:.1f})")
    print(f"  Cohen's kappa (correct vs rest):              {kappa(bin_pairs, (True, False)):.2f}")
    hc = sum(a == "correct" for a, _ in pairs)
    jc = sum(b == "correct" for _, b in pairs)
    print(f"\n  Correct according to human: {hc}/{n} = {100 * hc / n:.1f}%     according to judge: {jc}/{n} = {100 * jc / n:.1f}%")
    print("\n  Confusion (rows = human, cols = judge):")
    print("              " + "".join(f"{v:>10}" for v in VERDICTS))
    for h in VERDICTS:
        print(f"    {h:<10}" + "".join(f"{sum(1 for a, b in pairs if a == h and b == j):>10}" for j in VERDICTS))
    hu = {i for i in ids if lab[i].get("human_unsupported") in ("1", "true", "True")}
    ju = {i for i in ids if runs[i]["judge"].get("unsupported")}
    print(f"\n  Faithfulness (no made-up claim): human {n - len(hu)}/{n}, judge {n - len(ju)}/{n};"
          f" both caught {len(hu & ju)}, only human {sorted(hu - ju)}, only judge {sorted(ju - hu)}")
    dis = [i for i, (a, b) in zip(ids, pairs) if a != b]
    if dis:
        print(f"\n  Disagreements ({len(dis)}):")
        for i in dis:
            note = lab[i].get("note") or ""
            print(f"    {i:<5} human {lab[i]['human_verdict']:<8} judge {runs[i]['judge']['verdict']:<8} "
                  f"{runs[i]['question'][:55]}" + (f"  | {note[:60]}" if note else ""))
    print()


def main():
    ap = argparse.ArgumentParser(description="LLM judge vs human labels")
    ap.add_argument("--run", default="STAGE_1/eval/cmp_gptoss120b_v3.json")
    ap.add_argument("--dir", default="STAGE_1/eval")
    ap.add_argument("--name", default="judge", help="file names: <name>_review.html, <name>_labels.csv")
    ap.add_argument("--all", action="store_true", help="label every answer, judged or not (held-out)")
    ap.add_argument("--gold", help="questions CSV: results by type and difficulty (notes)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("make")
    sub.add_parser("report")
    a = ap.parse_args()
    d = Path(a.dir)
    if a.cmd == "make":
        make(a.run, d / f"{a.name}_review.html", a.name, a.all)
    else:
        report(a.run, d / f"{a.name}_labels.csv", a.all, a.gold)


if __name__ == "__main__":
    main()