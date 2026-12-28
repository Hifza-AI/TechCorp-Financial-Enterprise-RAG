"""
year_audit.py  -  ONE year rule for every company: is it followed everywhere? (reads only, changes nothing)

The rule (the same for all 110 companies, nothing to remember per company):
    A filing's year = the calendar year in which its fiscal year ENDS, read from its own cover
    ("For the fiscal year ended January 30, 2021" -> 2021). One exception, also mechanical: a 52/53-week year
    that ends in the first 10 days of January belongs to the year before (L3Harris "January 1, 2021" -> 2020),
    because almost all of that year is in 2020. This is add_companies.fiscal_label(), already used for every
    file name.

Why: today a few companies have two years at once. Target_2021_10K.pdf holds the year ended January 30, 2021,
but its data was labelled 2020 (Target's own name for it, applied by fix_years.py), so the file says one year and
its data another. Answers then mix them up (Dollar General, 27 Dec 2026).

For every filing the audit compares three things:
    name   the year in the file name                      (Target_2021_10K_chunks.json -> 2021)
    cover  the rule applied to the cover's year-end date   ("January 30, 2021" -> 2021)
    data   the year stored inside the chunks / index       (2020 for Target after fix_years)
(The cover date comes from the first chunks, or from the PDF's first 3 pages when the cover was not chunked.)

    python STAGE_1/year_audit.py                # summary per company + STAGE_1/logs/year_audit.csv
    python STAGE_1/year_audit.py --all          # also list every filing that is not OK
"""
import argparse
import csv
import json
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHUNKS = HERE / "chunks"
MONTHS = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|" \
         r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
FYE = re.compile(r"(?:fiscal\s+)?year\s+ended:?\s*(" + MONTHS + r"\.?\s+\d{1,2}\s*,?\s*\d{4})", re.I)
NAME_YEAR = re.compile(r"_(\d{4})_10-?K", re.I)
PDFS = HERE / "data"


def fiscal_label(d):
    """Year a fiscal year ends; a year ending in the first 10 days of January belongs to the year before."""
    return d.year - 1 if d.month == 1 and d.day <= 10 else d.year


def parse_date(s):
    s = re.sub(r"\s+", " ", s.replace(".", "").replace(",", ", ")).strip()
    s = re.sub(r"\s*,\s*", ", ", s).title().replace("Sept ", "Sep ")
    for fmt in ("%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def first_date(text):
    m = FYE.search(" ".join(str(text).split()))
    return parse_date(m.group(1)) if m else None


def cover_end(chunks, first=6):
    """'For the fiscal year ended <date>' on the cover: the first chunks only (later pages recall other years,
    e.g. Costco 2024 mentions "the fiscal year ended September 3, 2023") -> date or None."""
    for c in chunks[:first]:
        d = first_date(c.get("text", ""))
        if d:
            return d
    return None


def pdf_for(chunks_path):
    stem = Path(chunks_path).name.replace("_chunks.json", "")
    hits = list(PDFS.rglob(f"{stem}.pdf")) if PDFS.exists() else []
    return hits[0] if hits else None


def pdf_cover_end(pdf):
    """The same date from the PDF's first 3 pages (the cover is not always in the chunks)."""
    try:
        import fitz
        with fitz.open(pdf) as doc:
            return first_date(" ".join(doc[i].get_text() for i in range(min(3, doc.page_count))))
    except Exception:                                    # noqa: BLE001
        return None


def audit_file(path, tops=None):
    chunks = json.load(open(path, encoding="utf-8"))
    name = Path(path).name
    m = NAME_YEAR.search(name)
    name_year = int(m.group(1)) if m else None
    data_year = int(chunks[0].get("year")) if chunks and str(chunks[0].get("year", "")).isdigit() else None
    end, where = cover_end(chunks), "chunks"
    if end is None:
        pdf = pdf_for(path)
        end, where = (pdf_cover_end(pdf), "pdf") if pdf else (None, "")
    rule = fiscal_label(end) if end else None
    problems = []
    if rule is None:
        problems.append("NO_COVER_DATE")
    else:
        if name_year != rule:
            problems.append("NAME")          # the file name does not follow the rule
        if data_year != rule:
            problems.append("DATA")          # the data inside is labelled with another year
    return {"company": chunks[0].get("company") if chunks else "", "file": name.replace("_chunks.json", ""),
            "name_year": name_year, "cover_end": end.isoformat() if end else "", "cover_from": where if end else "",
            "rule_year": rule, "data_year": data_year, "status": "+".join(problems) or "OK"}


def run(show_all=False):
    rows = [audit_file(p) for p in sorted(CHUNKS.rglob("*_chunks.json"))]
    out = HERE / "logs" / "year_audit.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    by = defaultdict(list)
    for r in rows:
        by[r["company"]].append(r)
    counts = defaultdict(int)
    for r in rows:
        counts[r["status"]] += 1
    print(f"{len(rows)} filings of {len(by)} companies:  " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    print("  NAME = file name breaks the rule;  DATA = data inside labelled with another year;  "
          "NO_COVER_DATE = cover date not read\n")
    for comp, rs in sorted(by.items()):
        bad = [r for r in rs if r["status"] != "OK"]
        if not bad:
            continue
        kinds = defaultdict(int)
        for r in bad:
            kinds[r["status"]] += 1
        print(f"{comp}: {len(bad)} of {len(rs)} filings  ({', '.join(f'{k} {v}' for k, v in kinds.items())})")
        for r in (bad if show_all else bad[:3]):
            print(f"    {r['file']:<45} name {r['name_year']}  cover {r['cover_end'] or '?':<10} -> {r['rule_year']}"
                  f"  data {r['data_year']}")
    print(f"\n-> {out}")
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true")
    run(ap.parse_args().all)


if __name__ == "__main__":
    main()
