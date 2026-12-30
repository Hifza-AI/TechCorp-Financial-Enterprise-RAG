"""
own_questions.py  -  questions a person writes from the PDFs, and one page that shows how the system answered them.

The person opens any 10-K, picks any page and writes the question and the answer. Nothing is suggested by the program.

    python STAGE_1/own_questions.py add       write the questions, one after the other (stop and go on at any time)
    python STAGE_1/own_questions.py run       ask the system, then open the page with all answers
    python STAGE_1/own_questions.py run --again   ask the practice questions once more after a change of the system
    python STAGE_1/own_questions.py page      only make the page again

Sets:  practice (10 questions, may be repeated; --set 2 is the second round)  and, with --final, the final test (30 questions, one run only:
it starts only when the questions are committed, so nobody can change them after seeing the answers).
"""
import argparse
import csv
import html
import json
import os
import re
import subprocess
import sys
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import printed_tables as P                                  # noqa: E402
from add_companies import pdf_path                          # noqa: E402
import query_understanding as Q                             # noqa: E402

FIELDS = ["id", "question", "company", "year", "answer", "type", "page", "notes"]
SETS = {False: ("practice_questions.csv", "answers_practice.json", "practice.html", "P", 10),
        True: ("my_questions_final.csv", "answers_final.json", "final.html", "F", 30)}
YEARS = range(2016, 2027)


# ---------- the questions ----------

def load(path):
    if not Path(path).exists():
        return []
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:                              # saved by Excel
        text = raw.decode("cp1252", errors="replace")
    head = text.split("\n", 1)[0]
    return [r for r in csv.DictReader(text.splitlines(), delimiter=";" if head.count(";") > head.count(",") else ",")
            if (r.get("question") or "").strip()]


def save(path, rows):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def value(x):
    """"$250.00" and "$250" are the same number."""
    return re.sub(r"\.00$", "", P.digits(x))


def key_numbers(text):
    """The numbers that carry an answer: not years, not "2" in "2 stores"."""
    found = [value(x) for x in P.IN_TEXT.findall(text or "")]
    return [n for n in dict.fromkeys(found) if (len(n.replace(".", "")) >= 3 or "." in n) and not re.fullmatch(r"(19|20)\d\d", n)]


def pages_with(company, year, numbers):
    """{page: how many of the numbers are printed on it} from the PDF itself, and the number of pages."""
    pdf = pdf_path(company, year)
    if not pdf.exists():
        return None, 0
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf
    with pymupdf.open(pdf) as doc:
        out = {}
        for n, page in enumerate(doc, 1):
            have = {value(x) for x in P.IN_TEXT.findall(page.get_text())}
            if sum(x in have for x in numbers):
                out[n] = sum(x in have for x in numbers)
        return out, len(doc)


def ask(label, long=False):
    print(f"\n{label}" + ("   (then press Enter twice)" if long else ""))
    if not long:
        return input("> ").strip()
    lines = []                                              # text copied from a PDF has line breaks
    while True:
        x = input("> " if not lines else "  ").strip()
        if not x:
            return " ".join(lines)
        lines.append(x)


def add(path, prefix, goal):
    rows, aliases = load(path), Q.company_aliases()
    print(f"{len(rows)} of {goal} questions are written. An empty question stops; what is written stays saved.")
    while len(rows) < goal:
        print("\n" + "-" * 60 + f"\nQuestion {len(rows) + 1} of {goal}")
        question = ask("Your question, as a user would ask it", long=True)
        if not question:
            break
        while True:
            names = Q.find_companies(ask("Company (two for a comparison: Nike, Adobe)"), aliases)
            if names:
                break
            print("  This company is not in the data. Check the spelling.")
        while True:
            years = [y for y in re.findall(r"\d{4}", ask("Year of the 10-K")) if int(y) in YEARS]
            if years:
                break
            print(f"  A year from {YEARS[0]} to {YEARS[-1]}.")
        page = ask("Page number shown by the PDF viewer (not the one printed on the page)")
        answer = ask("Your answer from that page, a number with its unit", long=True)
        numbers = key_numbers(answer)
        if names and not Q.find_companies(question, aliases):
            print("  Note: the question does not name the company. The system sees only the question.")
        if not re.search(r"(19|20)\d\d", question):
            print("  Note: the question does not say the year, so the newest 10-K will be used.")
        if numbers and page.isdigit() and len(names) == 1 and len(years) == 1:
            found, n = pages_with(names[0], years[0], numbers)
            if found is not None and int(page) not in found:
                near = sorted(found, key=lambda p: (-found[p], abs(p - int(page))))[:3]
                print(f"  Check: {', '.join(numbers)} is not on page {page} of the PDF ({n} pages)."
                      + (f" It is on page {', '.join(map(str, near))}." if near else " It is on no page of this 10-K."))
                page = ask("Correct page (Enter keeps it)") or page
        rows.append({"id": f"{prefix}{len(rows) + 1:02d}", "question": question, "company": " | ".join(names),
                     "year": " | ".join(years), "answer": answer, "type": "number" if numbers else "text", "page": page, "notes": ""})
        save(path, rows)
        print(f"  Saved: {len(rows)} of {goal}")
    print(f"\n{len(rows)} of {goal} questions in {path}"
          + (f"\nNow:  python STAGE_1/own_questions.py run{' --final' if prefix == 'F' else ''}" if len(rows) >= goal else ""))


# ---------- the page ----------

def esc(x):
    return html.escape(str(x or ""), quote=False)


def mark(text, numbers):
    """Text as HTML with the person's numbers highlighted."""
    want = set(numbers)
    return P.IN_TEXT.sub(lambda m: f"<mark>{m[0]}</mark>" if value(m[0]) in want else m[0], esc(text))


def rendered(answer, numbers):
    """The answer's simple markdown (bold, lists, tables, headings) as HTML."""
    def line(x):
        return re.sub(r"\[([SDF]\d*)\]", r'<sup>\1</sup>', re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", mark(x, numbers)))
    out, table = [], []
    for x in (answer or "").split("\n") + [""]:
        x = x.strip()
        if x.startswith("|"):
            if not re.fullmatch(r"[|\s:-]+", x):
                table.append([line(c.strip()) for c in x.strip("|").split("|")])
            continue
        if table:
            rows = ["<tr>" + "".join(f"<{t}>{c}</{t}>" for c in r) + "</tr>" for r, t in zip(table, ["th"] + ["td"] * len(table))]
            out.append('<div class="wide"><table>' + "".join(rows) + "</table></div>")
            table = []
        m = re.match(r"(?:[-*\u2022]|\d+[.)])\s+(.*)", x)
        if m:
            out.append(f'<p class="li">{line(m[1])}</p>')
        elif x:
            out.append(f"<p>{line(x.lstrip('# '))}</p>")
    return "".join(out)


def found_page(row, sources):
    """Tags of the sources that come from the page the person named."""
    companies = [P.letters(c) for c in row["company"].split("|")]
    pages = {int(p) for p in re.findall(r"\d+", row.get("page") or "")}
    return [s["tag"] for s in sources if pages & {int(p) for p in s.get("pages") or []} and str(s["year"]) in row["year"]
            and P.letters(s["company"]) in companies]


def checks(row, d):
    """What can be said without reading: was the page found, are the numbers in the sources and in the answer."""
    sources, numbers = d.get("sources") or [], key_numbers(row["answer"])
    out, tags = [], found_page(row, sources)
    if any(s.get("type") == "structured" for s in sources) and not tags:
        out.append((None, "Company figures checked with the SEC were given to the model"))
    else:
        out.append((bool(tags), f"Page {row['page']} was found ({', '.join(tags)})" if tags else f"Page {row['page']} was not among the sources"))
    if numbers:
        def lacks(text):
            have = {value(x) for x in P.IN_TEXT.findall(text)}
            return [n for n in numbers if n not in have]
        where = [s["tag"] for s in sources if not lacks(s["text"] + "".join("\n" + t for _, t in s.get("printed") or []))]
        out.append((True, f"Your numbers are in the sources ({', '.join(where[:4])})") if where
                   else (None, "No single source has all your numbers as written"))
        gone = lacks(d.get("answer") or "")                 # 13,444 million may be written 13.4 billion: no mark against it
        out.append((None, f"Not in the answer as written: {', '.join(gone)}") if gone else (True, "Your numbers are in the answer"))
    else:
        out.append((None, "Text answer: compare the two yourself"))
    return out


CSS = """
:root{--bg:#fbfcfd;--ink:#17222d;--soft:#5a6876;--line:#d5dde4;--you:#0b5cad;--sys:#7a3b9a;--yes:#12693f;--no:#a32020;--mark:#ffe58a;--box:#f0f4f7}
@media(prefers-color-scheme:dark){:root{--bg:#12181e;--ink:#e4eaf0;--soft:#9ba9b6;--line:#2f3b46;--you:#86bdf5;--sys:#d3a5ea;--yes:#7fd3a7;--no:#f29a9a;--mark:#6b5600;--box:#1b242c}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.6 "Segoe UI",system-ui,sans-serif}
main{max-width:1040px;margin:auto;padding:36px 20px 80px}h1{font-size:30px;margin:0 0 4px}.sub{color:var(--soft);margin:0 0 8px}
section{border-top:1px solid var(--line);margin-top:34px;padding-top:22px}h2{font-size:20px;line-height:1.4;margin:0 0 4px;max-width:75ch}
.meta{color:var(--soft);margin:0 0 16px}.two{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,2fr);gap:28px}
h3{font-size:15px;margin:0 0 6px}.you h3{color:var(--you)}.sys h3{color:var(--sys)}p{margin:0 0 10px;overflow-wrap:anywhere}
.li{padding-left:18px;text-indent:-12px}.li:before{content:"\\2022";display:inline-block;width:12px;text-indent:0}
mark{background:var(--mark);color:inherit;border-radius:3px;padding:0 2px}sup{color:var(--soft);font-size:11px;margin-left:2px;line-height:0}
ul.c{list-style:none;padding:0;margin:14px 0 0;display:flex;flex-wrap:wrap;gap:4px 22px;font-size:15px}.y{color:var(--yes)}.n{color:var(--no)}.o{color:var(--soft)}
details{margin-top:14px;font-size:14px}summary{cursor:pointer;color:var(--you);font-size:15px}summary:focus-visible{outline:2px solid var(--you);outline-offset:3px}
.src{margin:14px 0;padding:12px 14px;background:var(--box);border-radius:6px}.src h4{margin:0 0 6px;font-size:14px}.src pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:0;font:13px/1.5 Consolas,ui-monospace,monospace}
.src pre.t{white-space:pre;overflow-x:auto;margin-top:10px;padding-top:10px;border-top:1px dashed var(--line)}
.wide{overflow-x:auto;margin:0 0 12px}table{border-collapse:collapse;font-size:15px}th,td{text-align:left;padding:6px 12px 6px 0;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums}
@media(max-width:720px){.two{grid-template-columns:1fr;gap:14px}}
"""


def make_page(rows, answers, out, title, before=()):
    """before: the answers of the run before, shown closed under the new ones when they differ."""
    done, was = {d["id"]: d for d in answers}, {d["id"]: d for d in before}
    body = []
    for i, row in enumerate(rows, 1):
        d, numbers = done.get(row["id"]), key_numbers(row["answer"])
        head = (f'<section><h2>{i}. {esc(row["question"])}</h2><p class="meta">{esc(row["company"].replace("_", " "))}, 10-K {esc(row["year"])}, '
                f'PDF page {esc(row["page"])}</p>')
        if not d or d.get("category") == "no_model":
            body.append(head + '<p class="n">Not answered yet. Run the same command again.</p></section>')
            continue
        marks = "".join(f'<li class="{ {True: "y", False: "n", None: "o"}[ok] }">{ {True: "&#10003;", False: "&#10007;", None: "&#8226;"}[ok] } {esc(t)}</li>'
                        for ok, t in checks(row, d))
        sources = "".join(
            f'<div class="src"><h4>{esc(s["tag"])}: {esc(s["company"])} {esc(s["year"])}'
            + (f', PDF page {", ".join(map(str, s["pages"]))}' if s.get("pages") else "") + f'<br>{esc(s.get("section"))}</h4><pre>{mark(s["text"], numbers)}</pre>'
            + "".join(f'<pre class="t">The table as printed on page {p}\n\n{mark(t, numbers)}</pre>' for p, t in s.get("printed") or []) + "</div>"
            for s in d.get("sources") or [])
        old = was.get(row["id"])
        earlier = "" if not old or old["question"].strip() != row["question"].strip() or old["answer"] == d["answer"] else (
            f'<details><summary>The answer before this change</summary><div class="src">{rendered(old["answer"], numbers)}</div></details>')
        body.append(head + f'<div class="two"><div class="you"><h3>Your answer</h3><p>{mark(row["answer"], numbers)}</p></div>'
                    f'<div class="sys"><h3>The system\'s answer</h3>{rendered(d["answer"], numbers)}</div></div><ul class="c">{marks}</ul>{earlier}'
                    f'<details><summary>Sources given to the model ({len(d.get("sources") or [])})</summary>{sources}</details></section>')
    n = sum(1 for r in rows if (done.get(r["id"]) or {}).get("category") not in (None, "no_model"))
    Path(out).write_text(
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)}</title>'
        f'<style>{CSS}</style></head><body><main><h1>{esc(title)}</h1><p class="sub">{n} of {len(rows)} questions answered. '
        f'<mark>Yellow</mark> is the number you wrote. The ticks only compare numbers and pages; whether an answer is right is decided by reading it.</p>'
        + "".join(body) + "</main></body></html>", encoding="utf-8")


# ---------- run ----------

def committed(path):
    r = subprocess.run(["git", "status", "--porcelain", "--ignored", "--", str(path)], capture_output=True, text=True, cwd=HERE)
    return r.returncode == 0 and not r.stdout.strip()


def run(questions, answers, final):
    rows = load(questions)
    if final and not committed(questions):
        raise SystemExit(f"Commit the final questions first, so they cannot change after the answers are seen:\n  git add -f {questions}")
    if answers.exists() and not final:                      # a changed practice question is asked again
        same = {r["id"]: r["question"].strip() for r in rows}
        old = json.loads(answers.read_text(encoding="utf-8"))
        answers.write_text(json.dumps([d for d in old if same.get(d["id"]) == d["question"].strip()], ensure_ascii=False, indent=1), encoding="utf-8")
    env = dict(os.environ)
    for k, v in (("EMBED_ENGINE", "onnx"), ("ONNX_THREADS", "10"), ("LLM_MODELS", "or:openai/gpt-oss-120b,groq:openai/gpt-oss-120b")):
        env.setdefault(k, v)
    subprocess.run([sys.executable, str(HERE / "eval_answers.py"), "--gold", str(questions), "--out", str(answers), "--limit", "50", "--pause", "1"],
                   env=env, cwd=HERE.parent, check=True)


def last_kept(answers):
    """The answers of the run before (answers_practice_2.json, not _1), [] when there is none."""
    files = sorted(answers.parent.glob(f"{answers.stem}_*.json"), key=lambda p: int(p.stem.rsplit("_", 1)[1]))
    return json.loads(files[-1].read_text(encoding="utf-8")) if files else []


def keep(answers):
    """answers_practice.json -> answers_practice_1.json, or the next free number."""
    n = 1
    while answers.with_name(f"{answers.stem}_{n}.json").exists():
        n += 1
    return answers.rename(answers.with_name(f"{answers.stem}_{n}.json"))


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["add", "run", "page"])
    ap.add_argument("--final", action="store_true", help="the 30 questions of the final test")
    ap.add_argument("--set", type=int, default=1, help="number of the practice round (2: practice2_questions.csv)")
    ap.add_argument("--again", action="store_true", help="practice only: ask every question again (the earlier answers are kept in a numbered file)")
    a = ap.parse_args()
    q, j, h, prefix, goal = SETS[a.final]
    if a.set > 1 and not a.final:
        q, j, h, prefix = f"practice{a.set}_questions.csv", f"answers_practice{a.set}.json", f"practice{a.set}.html", "QRSTUVW"[(a.set - 2) % 7]
    q, j, h = (HERE / "eval" / x for x in (q, j, h))
    if a.command == "add":
        return add(q, prefix, goal)
    if not load(q):
        raise SystemExit(f"No questions yet. First:  python STAGE_1/own_questions.py add{' --final' if a.final else ''}")
    if a.again and a.final:
        raise SystemExit("The final test runs once. --again is for the practice questions.")
    if a.command == "run":
        if a.again and j.exists():
            kept = keep(j)
            print(f"The earlier answers are kept in {kept.name}")
        run(q, j, a.final)
    if not j.exists():
        raise SystemExit("No answers yet. First:  python STAGE_1/own_questions.py run" + (" --final" if a.final else ""))
    make_page(load(q), json.loads(j.read_text(encoding="utf-8")), h, "Final test" if a.final else "Practice questions", last_kept(j))
    print(f"\nPage: {h}")
    webbrowser.open(h.as_uri())


if __name__ == "__main__":
    main()
