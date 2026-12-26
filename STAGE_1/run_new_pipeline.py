"""
run_new_pipeline.py  -  runs the existing PDF pipeline (extract -> clean -> headings -> tables -> paragraphs ->
hierarchy -> chunks) on NEW companies only, without touching the first 500 filings, and then checks each new
filing automatically instead of by hand.

Why a separate runner: every pipeline script reads and writes fixed folders (STAGE_1/extracted, STAGE_1/cleaned,
...) and processes EVERYTHING in them. Running them on 1,100 filings to add 600 would redo hours of work. So the
new companies' PDFs are copied into a work folder that looks like the project (STAGE_1/_work/STAGE_1/data/pdfs),
the unchanged scripts run there, and their outputs are copied back next to the old ones.

Commands (repo root):
    python STAGE_1/run_new_pipeline.py parse --company Target Lowes     chosen companies
    python STAGE_1/run_new_pipeline.py parse --all                      every added company not parsed yet
    python STAGE_1/run_new_pipeline.py report --company Target          the automatic check, again

The check (per filing): number of chunks and tables, and whether the main parts of a 10-K were found
(Business, Risk Factors, MD&A, Financial Statements). A filing with a problem is marked CHECK; only those need a
look by hand.

After parsing, the shared steps run once for everyone (they are quick or cached):
    python STAGE_1/build_embeddings.py        (old files come from the cache; only new ones are embedded)
    python STAGE_1/facts_db.py build
    python STAGE_1/metrics_db.py build
    python STAGE_1/xbrl_db.py download  then  python STAGE_1/xbrl_db.py load
    python STAGE_1/validate_xbrl.py run
    python STAGE_1/financials_db.py build
    python STAGE_1/sectors.py fetch  then  python STAGE_1/sectors.py load
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE / "_work"
STAGES = ["extractor.py", "cleaner.py", "heading_detector.py", "table_analyzer.py", "table_parser.py",
          "paragraph_parser.py", "fix_paragraphs.py", "hierarchy_builder.py", "chunk_builder.py"]
OUTPUT_DIRS = ["extracted", "cleaned", "heading_detection", "table_analysis", "parsed_tables", "paragraphs",
               "paragraphs_fixed", "hierarchy", "chunks"]
PARTS = {
    "business": re.compile(r"\bitem\s*1\b(?!\s*[ab0-9])|^\s*(?:part\s+i\s*>\s*)?business\s*(?:>|$)", re.I),
    "risks": re.compile(r"\bitem\s*1a\b|\brisk factors\b", re.I),
    # MD&A by its own sub-headings too: in an Exhibit 13 (RTX before 2020) it sits under "Item 15. Exhibits"
    "mdna": re.compile(r"\bitem\s*7\b(?!\s*a)|management(?:'|\u2019)?s discussion|results of operations|"
                       r"liquidity and (?:capital resources|financial condition)|critical accounting estimates", re.I),
    "statements": re.compile(r"\bitem\s*8\b|financial statements", re.I),
}
MIN_CHUNKS, MIN_TABLES, MIN_PART = 150, 20, 5
# a statement table is known by its own title too, whatever heading it sits under (TJX)
STATEMENT_TITLE = re.compile(r"consolidated\s+(?:statements?\s+of\s+(?:income|operations|earnings|cash\s+flows|"
                             r"comprehensive|financial\s+position)|balance\s+sheets?|income\s+statements?|"
                             r"cash\s+flow\s+statements?)", re.I)


def safe(name):
    return re.sub(r"[^\w .&-]", "_", name).strip()


def new_company_names():
    from add_companies import NEW_COMPANIES
    return [safe(n) for n, _, _ in NEW_COMPANIES]


def parsed(company):
    d = HERE / "chunks" / company
    return d.exists() and any(d.glob("*_chunks.json"))


# ---------- parse ----------

def parse(companies, keep_work=False):
    pdf_root = HERE / "data" / "pdfs"
    missing = [c for c in companies if not (pdf_root / c).exists()]
    if missing:
        raise SystemExit(f"No PDFs for: {', '.join(missing)}  (run add_companies.py download first)")
    if WORK.exists():
        shutil.rmtree(WORK)
    work_pdfs = WORK / "STAGE_1" / "data" / "pdfs"
    for c in companies:
        shutil.copytree(pdf_root / c, work_pdfs / c)
    n_pdfs = sum(len(list((work_pdfs / c).glob("*.pdf"))) for c in companies)
    print(f"{len(companies)} companies, {n_pdfs} PDFs -> work folder {WORK}")
    log = open(WORK / "pipeline.log", "w", encoding="utf-8")
    t_all = time.time()
    for i, script in enumerate(STAGES, 1):
        t0 = time.time()
        print(f"  [{i}/{len(STAGES)}] {script:<22}", end="", flush=True)
        r = subprocess.run([sys.executable, str(HERE / script)], cwd=WORK, stdout=log, stderr=subprocess.STDOUT)
        print(f"{time.time() - t0:6.0f} s" + ("" if r.returncode == 0 else f"   FAILED (exit {r.returncode})"))
        if r.returncode != 0:
            log.close()
            raise SystemExit(f"Stopped at {script}. The last lines of {WORK / 'pipeline.log'} say why.")
    log.close()
    copied = 0
    for d in OUTPUT_DIRS:
        src = WORK / "STAGE_1" / d
        if not src.exists():
            continue
        for comp_dir in src.iterdir():
            if comp_dir.is_dir():
                dst = HERE / d / comp_dir.name
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(comp_dir, dst)
                copied += 1
    print(f"done in {(time.time() - t_all) / 60:.1f} min; {copied} folders copied into STAGE_1")
    if not keep_work:
        shutil.rmtree(WORK, ignore_errors=True)


# ---------- check ----------

def section_of(c):
    s = c.get("section_path", "")
    return " > ".join(s) if isinstance(s, list) else str(s or "")


def check_file(path):
    chunks = json.load(open(path, encoding="utf-8"))
    text = [c for c in chunks if c.get("chunk_type") == "text"]
    tables = [c for c in chunks if c.get("chunk_type") == "table"]
    # a part counts as found only with real text under it -- judged exactly as the summaries will read it
    from summarize import passages
    parts, _ = passages(path)
    found = {p: len(parts[p]) >= MIN_PART for p in ("business", "risks", "mdna")}
    found["statements"] = sum(1 for c in tables if PARTS["statements"].search(section_of(c))
                              or STATEMENT_TITLE.search(str(c.get("text", ""))[:400])) >= 3
    pages = {int(p) for c in chunks for p in (c.get("page_numbers") or []) if str(p).isdigit()}
    problems = []
    if len(chunks) < MIN_CHUNKS:
        problems.append(f"only {len(chunks)} chunks")
    if len(tables) < MIN_TABLES:
        problems.append(f"only {len(tables)} tables")
    problems += [f"no {p}" for p, ok in found.items() if not ok]
    return {"file": path.name.replace("_chunks.json", ""), "chunks": len(chunks), "text": len(text),
            "tables": len(tables), "pages": max(pages) if pages else 0, "found": found, "problems": problems}


def report(companies):
    rows, bad = [], 0
    for c in companies:
        files = sorted((HERE / "chunks" / c).glob("*_chunks.json"))
        if not files:
            print(f"  {c}: not parsed yet")
            continue
        for f in files:
            r = check_file(f)
            rows.append(r)
            mark = "ok   " if not r["problems"] else "CHECK"
            bad += bool(r["problems"])
            parts = " ".join(("+" if r["found"][p] else "-") + p for p in PARTS)
            print(f"  {mark} {r['file']:<42} {r['pages']:>4} pages {r['chunks']:>5} chunks {r['tables']:>4} tables"
                  f"   {parts}" + (f"   <- {'; '.join(r['problems'])}" if r["problems"] else ""))
    print(f"\n{len(rows)} filings checked, {bad} marked CHECK")
    return rows


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="Run the PDF pipeline on new companies only, then check them")
    ap.add_argument("cmd", choices=["parse", "report"])
    ap.add_argument("--company", nargs="+", help="company folder names, e.g. Target Lowes")
    ap.add_argument("--all", action="store_true", help="every added company (parse: those not parsed yet)")
    ap.add_argument("--keep-work", action="store_true", help="keep the work folder (for debugging)")
    ap.add_argument("--batch", type=int, default=8,
                    help="companies per run (default 8): some stages load every report into memory at once, so "
                         "500 PDFs in one go can fill the RAM and crawl; 8 companies (80 PDFs) take ~13 min")
    a = ap.parse_args()
    if a.company:
        companies = [safe(c) for c in a.company]
    elif a.all:
        companies = new_company_names()
        if a.cmd == "parse":
            companies = [c for c in companies if not parsed(c) and (HERE / "data" / "pdfs" / c).exists()]
    else:
        raise SystemExit("Give --company NAME [NAME ...] or --all")
    if not companies:
        raise SystemExit("Nothing to do.")
    if a.cmd == "parse":
        batches = [companies[i:i + a.batch] for i in range(0, len(companies), a.batch)]
        for b, group in enumerate(batches, 1):
            print(f"\n=== batch {b}/{len(batches)}: {', '.join(group)}")
            parse(group, a.keep_work)
    report(companies)


if __name__ == "__main__":
    main()
