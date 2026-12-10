"""
ask.py  -  ask the retriever questions; the model loads only ONCE.

One at a time (interactive):   python STAGE_1/ask.py
    After the model loads, a "Question>" prompt appears: type a question, press Enter, read the results, repeat.
    To also check a page:   23 | What does Nike say about its competitors in fiscal 2017?
    (23 = the PDF viewer's page number, e.g. "23 / 140" -- not the number printed on the page)
    To see a whole chunk:   #2        (prints result [2] of the last question in full; #1, #3 ... likewise)
    To always show every result in full:   python STAGE_1/ask.py --full
    To quit: exit  (or an empty Enter)

From a file, all at once:   python STAGE_1/ask.py STAGE_1/my_questions.txt
    One question per line (in the shape above); lines starting with "#" and empty lines are skipped.

In both modes the results are saved after every question to my_questions_results.json (opens in the review page),
and at the end a marking list + the "Page check" count are printed. Does not modify retriever.py.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from retriever import Retriever, _show  # noqa: E402

STOP = {"exit", "quit", "q", "band", "bas"}


def parse_line(line):
    """'23 | question' -> (23, 'question');  'question' -> (None, 'question')"""
    m = re.match(r"^(?:p(?:age)?\s*)?(\d{1,4})\s*\|\s*(.+)$", line.strip(), re.I)
    return (int(m.group(1)), m.group(2).strip()) if m else (None, line.strip())


def read_questions(path):
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    return [parse_line(l) for l in text.splitlines() if l.strip() and not l.strip().startswith("#")]


def show_full(resp, i):
    """The FULL text of result [i] of the last question (the terminal shows only a 2-3 line preview)."""
    if not resp or not resp.get("matched"):
        print("    There is no previous question, or it had no results.")
        return
    rs = resp["results"]
    if not 1 <= i <= len(rs):
        print(f"    Only #1 to #{len(rs)} exist.")
        return
    r = rs[i - 1]
    pg = r.get("page_numbers") or []
    pg = f"{min(pg)}-{max(pg)}" if pg and min(pg) != max(pg) else (str(pg[0]) if pg else "?")
    print("\n" + "-" * 70)
    print(f"[{i}] POORA CHUNK  |  {r['company_display']} {r['year']}  |  {r['chunk_type']}  |  PDF page {pg}")
    print("Section:", r["section_path"])
    print("-" * 70)
    print(r["text"])
    print("-" * 70 + f"  ({len(r['text'])} chars)")


def ask_one(retriever, page, q, k, log, cat, full=False):
    resp = retriever.search(q, top_k=k)
    n = len(log) + 1
    _show(q, resp, label=f"Q{n:02d}")
    if full and resp["matched"]:
        for i in range(1, len(resp["results"]) + 1):
            show_full(resp, i)
    entry = {"n": n, "category": cat, "question": q}
    if page:
        ranks = ([i for i, r in enumerate(resp["results"], 1) if page in (r.get("page_numbers") or [])]
                 if resp["matched"] else [])
        entry.update(expected_page=page, page_ranks=ranks)
        print(f"\n    Your page {page}: " + (f"found at #{ranks[0]}  ✓" if ranks else f"not in the top {k}  ✗"))
    entry.update(resp)
    log.append(entry)


def save(log, out):
    with open(out, "w", encoding="utf-8") as f:
        json.dump(log, f, indent=4, ensure_ascii=False)


def summary(log, k, out):
    if not log:
        return
    print("\n\nMARKING LIST  (check the company and year too;  ✓ answered | ~ partial | ✗ not found)")
    for x in log:
        if x["matched"]:
            r = x["results"][0]
            pg = r["page_numbers"]
            got = f"#1: {r['company_display']} {r['year']} p{min(pg) if pg else '?'}"
        else:
            got = "not found"
        q_ = x["question"] if len(x["question"]) <= 60 else x["question"][:57] + "..."
        extra = ""
        if "expected_page" in x:
            extra = (f"  [page {x['expected_page']}: #{x['page_ranks'][0]}]" if x["page_ranks"]
                     else f"  [page {x['expected_page']}: no]")
        print(f"[ ] Q{x['n']:02d}  {q_:<60}  -> {got}{extra}")
    withp = [x for x in log if "expected_page" in x]
    if withp:
        top5 = sum(1 for x in withp if x["page_ranks"])
        top1 = sum(1 for x in withp if x["page_ranks"] and x["page_ranks"][0] == 1)
        print(f"\nPage check: {top5}/{len(withp)} questions had your page in the top {k} (at #1: {top1}).")
        print("The answer can be there even without the page (next / previous page): read the '>>' lines and decide.")
    print(f"\nFull results: {out}  (open it in the review page via the JSON file picker)")


def main():
    try:
        sys.stdout.reconfigure(errors="replace")    # do not crash when output goes to a file (> out.txt)
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="Ask the retriever questions (model loads once)")
    ap.add_argument("file", nargs="?", help="a .txt file of questions; without it, ask one at a time")
    ap.add_argument("-k", type=int, default=5, help="how many results (default 5)")
    ap.add_argument("--store", default="STAGE_1/vector_store")
    ap.add_argument("--out", default=None,
                    help="results file (default: my_questions_<date>_<time>.json -- a new file per run, older ones are kept)")
    ap.add_argument("--full", action="store_true", help="print every result's full chunk (not just a preview)")
    a = ap.parse_args()
    if not a.out:
        a.out = time.strftime("my_questions_%Y%m%d_%H%M.json")

    qs = read_questions(a.file) if a.file else None
    if a.file and not qs:
        raise SystemExit(f"{a.file}: no questions found (one question per line; lines starting with # are skipped).")
    retriever = Retriever(a.store)
    log = []
    if qs:
        cat = f"My questions ({Path(a.file).name})"
        print(f"{a.file}: {len(qs)} questions")
        for page, q in qs:
            ask_one(retriever, page, q, a.k, log, cat, a.full)
            save(log, a.out)
    else:
        cat = "My questions (one at a time)"
        print("\nModel ready. Type a question and press Enter.")
        print("To check a page:  23 | question      Full chunk:  #2      To quit: exit")
        last = None
        while True:
            try:
                line = input("\nQuestion> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not line or line.lower() in STOP:
                break
            m = re.fullmatch(r"#\s*(\d{1,2})", line)
            if m:
                show_full(last, int(m.group(1)))
                continue
            if line.lower() in ("#", "#all", "full"):
                for i in range(1, len((last or {}).get("results") or []) + 1):
                    show_full(last, i)
                continue
            page, q = parse_line(line)
            ask_one(retriever, page, q, a.k, log, cat, a.full)
            last = log[-1]
            save(log, a.out)
    summary(log, a.k, a.out)


if __name__ == "__main__":
    main()