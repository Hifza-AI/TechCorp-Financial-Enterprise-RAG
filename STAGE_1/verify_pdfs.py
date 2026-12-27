"""
verify_pdfs.py  -  were the right PDFs downloaded? For every PDF of the 60 added companies it reads the cover
pages and checks, without trusting the file name:

    form      the cover says "FORM 10-K" (not a 10-Q, 8-K or proxy)
    company   the company's name is on the cover
    year      "for the fiscal year ended <date>" gives the same fiscal-year label as the file name
              (the year the fiscal year ends; a year ending on 1-10 January belongs to the year before,
              add_companies.fiscal_label)
    size      enough pages to be a full annual report (a cover-only or exhibit-only file is flagged)
    duplicate two files of one company with the same content

Read-only. Run (repo root):
    python STAGE_1/verify_pdfs.py                    all 60 companies
    python STAGE_1/verify_pdfs.py --company Target   one company
"""
import argparse
import hashlib
import re
import sys
from datetime import datetime

import fitz                                   # PyMuPDF, as in extractor.py

from add_companies import NEW_COMPANIES, fiscal_label, pdf_path

MIN_PAGES = 60
FORM = re.compile(r"form\s+10-?k\b", re.I)
FYE = re.compile(r"(?:for\s+the\s+)?fiscal\s+year\s+ended:?\s*([A-Z][a-z]+\.?\s+\d{1,2},?\s+\d{4})", re.I)
# a word of the company name that is on its cover (the stored name has no apostrophes: "McDonalds")
NAME_WORD = {"McDonalds": "mcdonald", "Wendys": "wendy", "Dominos Pizza": "domino", "Papa Johns": "papa john",
             "Lowes": "lowe", "Walt Disney": "disney", "JB Hunt": "hunt", "Estee Lauder": "lauder",
             "Fidelity National Information Services": "fidelity national", "Exxon Mobil": "exxon",
             "Take-Two Interactive": "take-two", "Old Dominion Freight Line": "old dominion",
             "United Parcel Service": "united parcel", "Warner Bros Discovery": "discovery",
             "Church & Dwight": "church", "Procter & Gamble": "procter"}


def name_word(company):
    return NAME_WORD.get(company, company.split()[0].lower())


def parse_date(s):
    s = re.sub(r"\s+", " ", s.replace(".", "").replace(",", ", ")).replace(" ,", ",").strip()
    for fmt in ("%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(re.sub(r",\s*", ", ", s), fmt).date()
        except ValueError:
            continue
    return None


def check(company, year, path):
    """-> (status, details dict)."""
    problems = []
    try:
        doc = fitz.open(path)
    except Exception as e:                                         # noqa: BLE001
        return "CHECK", {"problems": [f"cannot open ({e})"], "pages": 0}
    pages = doc.page_count
    cover = " ".join(doc[i].get_text() for i in range(min(3, pages)))
    cover = re.sub(r"\s+", " ", cover)
    doc.close()
    if not FORM.search(cover):
        problems.append("no 'Form 10-K' on the first 3 pages")
    if name_word(company) not in cover.lower():
        problems.append(f"'{name_word(company)}' not on the first 3 pages")
    m = FYE.search(cover)
    end = parse_date(m.group(1)) if m else None
    label = fiscal_label(end.isoformat()) if end else None
    if end is None:
        problems.append("fiscal year end date not found on the cover")
    elif label != year:
        problems.append(f"cover says fiscal year ended {end} (FY{label}), file name says {year}")
    if pages < MIN_PAGES:
        problems.append(f"only {pages} pages")
    return ("CHECK" if problems else "ok"), {"pages": pages, "year_end": str(end) if end else "?",
                                             "problems": problems}


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="Check the downloaded 10-K PDFs against their own cover pages")
    ap.add_argument("--company", default=None)
    a = ap.parse_args()
    comps = [c for c in NEW_COMPANIES if not a.company or a.company.lower() in c[0].lower()]
    n_ok = n_check = n_missing = 0
    flagged = []
    for company, ticker, sector in comps:
        hashes = {}
        line = []
        for year in range(2016, 2027):
            p = pdf_path(company, year)
            if not p.exists():
                continue
            status, info = check(company, year, p)
            h = hashlib.md5(p.read_bytes()).hexdigest()
            if h in hashes:
                status = "CHECK"
                info["problems"].append(f"same file as FY{hashes[h]}")
            hashes[h] = year
            if status == "ok":
                n_ok += 1
                line.append(f"{year}")
            else:
                n_check += 1
                line.append(f"{year}!")
                flagged.append((company, year, info))
        if len(hashes) < 10:
            n_missing += 10 - len(hashes)
        print(f"{company:<40} {len(hashes):>2} PDFs  {' '.join(line)}")
    print(f"\n{n_ok + n_check} PDFs: ok {n_ok}, CHECK {n_check}" + (f"; {n_missing} expected files missing"
                                                                  if n_missing else ""))
    if flagged:
        print("\nCHECK (open these PDFs and look at the cover):")
        for company, year, info in flagged:
            print(f"  {company} FY{year} ({info['pages']} pages, year end {info.get('year_end', '?')}): "
                  + "; ".join(info["problems"]))


if __name__ == "__main__":
    main()
