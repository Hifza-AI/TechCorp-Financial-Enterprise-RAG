"""Pick random pages from the new companies' 10-Ks, so a person can write test questions by hand.

Why random: when we choose the pages ourselves we pick easy ones without noticing.
The script picks company, year and page; the person only writes the question and the
answer from that page. This is how the v1 held-out set was made.

Rules (fixed before anyone looks at a page):
  - each company is used at most once (a compare peer counts too), so no company repeats
  - pages come from the body of the filing: not the first 3 pages (cover, contents) and
    not the last 15% (exhibits, signatures)
  - if the picked page has nothing to ask about (a blank page, only a heading, legal
    boilerplate), go FORWARD to the next page that has, and write "moved to page N" in notes
  - "compare" rows get a second company from the same sector and the same year

    python STAGE_1/pick_pages.py                     # 30 rows: 12 text, 12 number, 6 compare
    python STAGE_1/pick_pages.py --seed 7 --out STAGE_1/eval/my_questions.csv

The final test (all 110 companies, without those of the first 30 questions):
    python STAGE_1/pick_pages.py --all --exclude STAGE_1/eval/my_questions.csv --seed 2030 --prefix F ^
        --out STAGE_1/eval/my_questions_final.csv

The output CSV has empty question and answer columns. It never overwrites an existing file.
"""
import argparse
import csv
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from add_companies import NEW_COMPANIES, pdf_path  # noqa: E402

YEARS = range(2016, 2027)
FIELDS = ["id", "question", "company", "year", "answer", "type", "page", "notes"]
SKIP_FRONT = 3
SKIP_BACK = 0.15


def page_count(path):
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz
    with fitz.open(path) as doc:
        return len(doc)


def body_page(n_pages, rng):
    """A random 1-based page from the body of a filing with n_pages pages."""
    last = max(SKIP_FRONT + 1, int(n_pages * (1 - SKIP_BACK)))
    return rng.randint(SKIP_FRONT + 1, last)


def available_years(company, exists=lambda p: p.exists()):
    return [y for y in YEARS if exists(pdf_path(company, y))]


def all_companies(db=HERE / "facts.db"):
    """[(company, "", sector)] of every company in the data, in a fixed order."""
    import sectors as S
    return [(c, "", s) for s in sorted(S.all_sectors()) for c in sorted(S.companies_in(s, db))]


def used_in(path):
    """The companies of an earlier question file, compare peers included ("...; vs Best Buy 2018 page 58; ...")."""
    out = set()
    with open(path, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            m = re.search(r"\bvs (.+?) (?:19|20)\d\d page", r.get("notes") or "")
            out |= {r["company"]} | ({m.group(1)} if m else set())
    return out


def pick(n_text=12, n_number=12, n_compare=6, seed=2027, companies=NEW_COMPANIES,
         years_of=available_years, pages_of=lambda c, y: page_count(pdf_path(c, y)), prefix="M"):
    rng = random.Random(seed)
    pool = [c for c in companies if years_of(c[0])]
    rng.shuffle(pool)
    types = ["text"] * n_text + ["number"] * n_number + ["compare"] * n_compare
    if len(types) + len([t for t in types if t == "compare"]) > len(pool):
        raise ValueError(f"{len(types)} rows asked, only {len(pool)} companies have PDFs")
    rng.shuffle(types)
    used, rows = set(), []
    for company, ticker, sector in pool:
        if len(rows) == len(types):
            break
        if company in used:                      # already taken as a compare peer
            continue
        kind = types[len(rows)]
        used.add(company)
        year = rng.choice(years_of(company))
        page = body_page(pages_of(company, year), rng)
        notes = f"{sector}; random page; seed {seed}"
        if kind == "compare":
            peers = [c for c in companies if c[2] == sector and c[0] not in used and year in years_of(c[0])]
            if not peers:
                kind, notes = "number", notes + "; no peer with this year, changed to number"
            else:
                other = rng.choice(peers)[0]
                used.add(other)                  # a peer is not used again
                notes = f"{sector}; vs {other} {year} page {body_page(pages_of(other, year), rng)}; seed {seed}"
        rows.append({"id": f"{prefix}{len(rows) + 1:03d}", "question": "", "company": company, "year": year,
                     "answer": "", "type": kind, "page": page, "notes": notes})
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=2027)
    ap.add_argument("--text", type=int, default=12)
    ap.add_argument("--number", type=int, default=12)
    ap.add_argument("--compare", type=int, default=6)
    ap.add_argument("--out", default=str(HERE / "eval" / "my_questions.csv"))
    ap.add_argument("--all", action="store_true", help="all companies in the data, not only the 60 new ones")
    ap.add_argument("--exclude", help="an earlier question file: its companies are not used again")
    ap.add_argument("--prefix", default="M", help="letter of the ids: M001, F001 ...")
    a = ap.parse_args()
    out = Path(a.out)
    if out.exists():
        sys.exit(f"{out} already exists; not overwriting (delete it or use --out)")
    kw = {"companies": all_companies() if a.all else NEW_COMPANIES}
    if a.all:                                        # the first 50 companies' PDFs have other names and folders
        from pages import PdfLibrary
        lib = PdfLibrary()
        kw["years_of"] = lambda c: [y for y in YEARS if lib.find(c, y)]
        kw["pages_of"] = lambda c, y: page_count(lib.find(c, y))
    if a.exclude:
        gone = used_in(a.exclude)
        kw["companies"] = [c for c in kw["companies"] if c[0] not in gone]
    rows = pick(a.text, a.number, a.compare, a.seed, prefix=a.prefix, **kw)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        print(f"{r['id']}  {r['type']:<7}  {r['company']} {r['year']}  page {r['page']}   {r['notes'].split('; seed')[0]}")
    print(f"\n{len(rows)} rows -> {out}")


if __name__ == "__main__":
    main()
