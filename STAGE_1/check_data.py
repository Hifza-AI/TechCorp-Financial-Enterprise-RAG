"""
check_data.py  -  a 1-minute check of all chunk files: are the company names and years right?

Run:      python STAGE_1/check_data.py
Report:   on screen + STAGE_1/eval/data_check.txt

Why: the retriever filters by company and year. If one company appears under two names ("KMT" and
"KENNAMETAL") or a file has the wrong year label, the retriever says "No data found" even though the answer
exists -- an error in the data labels, not in the retriever.

Did the PDF text reach the chunks? (a few minutes, reads the PDFs):
    python STAGE_1/check_data.py --bullets
    -> looks for each PDF's ordinary lines and bullet items (•, ●, ·, ...) in the chunks' text / section names.
       Missing ones go to STAGE_1/eval/missing_text.csv. (ServiceNow 2025: the PDF had 6 competitor bullets,
       but the chunk went straight from "including:" to the next paragraph -- the list was lost.)
"""
import argparse
import csv
import json
import re
from collections import defaultdict
from pathlib import Path

from collections import Counter

COLS = re.compile(r"^Columns:\s*(.+)$", re.M)
YEAR4 = re.compile(r"\b(?:19|20)\d{2}\b")

# Bullet marks found in 10-K PDFs: • ● ▪ ■ ◦ ‣ ⁃ ➢ ► · and Symbol/Wingdings font ones (private-use)
BULLET_GLYPHS = "\u2022\u25cf\u25aa\u25a0\u25e6\u2023\u2043\u27a2\u25ba\u00b7\uf0b7\uf0a7\uf06e\uf076\uf0d8\uf0fc"


def table_year(chunks):
    """The newest year in the tables' 'Columns:' -- the most common one across the whole file."""
    cnt = Counter()
    for c in chunks:
        if c.get("chunk_type") != "table":
            continue
        m = COLS.search(c.get("text") or "")
        ys = [int(y) for y in YEAR4.findall(m.group(1))] if m else []
        if ys:
            cnt[max(ys)] += 1
    if not cnt:
        return None, 0, 0
    y, n = cnt.most_common(1)[0]
    return y, n, sum(cnt.values())


FISCAL = re.compile(r"\b[Ff]iscal (?:[Yy]ear )?((?:19|20)\d{2})\b")


def data_year(chunks):
    """Which year's data a file really holds (by the company's own 'fiscal' naming).
    Evidence 1: the newest year in the tables' 'Columns:' (in most tables).
    Evidence 2: words like 'fiscal 2025' in the text -- years that occur often (>= 20 and 25% of the top one).
    Decision: 1) the tables' year also occurs often in the text -> that year.
              2) tables clear (60%+) -> tables, except a Home Depot-like case (text = tables - 1, 50+ times).
              3) otherwise the newest of the frequent text years.  4) No text -> tables only."""
    fc = Counter(int(y) for c in chunks for y in FISCAL.findall(c.get("text") or ""))
    ty, n, tot = table_year(chunks)
    strong = []
    if fc:
        top = fc.most_common(1)[0][1]
        strong = [y for y, k in fc.items() if k >= max(20, 0.25 * top)]
    if strong and ty is not None and ty in strong:
        return ty, f"tables: {ty} ({n}/{tot}) + text 'fiscal {ty}' {fc[ty]} times"
    if ty is not None and tot and n / tot >= 0.6:
        # The tables are clear. The text wins in one case only: the company names a year after the year it
        # STARTS in (Home Depot: the year ending Feb 2017 = "fiscal 2016"), i.e. text = tables - 1 and very
        # frequent. Otherwise names of old programmes such as "fiscal 2020 restructuring" would mislead.
        if (ty - 1) in strong and fc[ty - 1] >= 50:
            return ty - 1, f"text 'fiscal {ty - 1}' {fc[ty - 1]} times (company naming); tables: {ty} ({n}/{tot})"
        return ty, f"newest year in table columns {ty} ({n}/{tot} tables)"
    if strong:
        fy = max(strong)
        return fy, f"text 'fiscal {fy}' {fc[fy]} times; tables: {ty} ({n}/{tot})"
    if ty is None:
        return None, "no evidence for the year"
    return ty, f"newest year in table columns {ty} ({n}/{tot} tables)"


def _alnum(s):
    """Lower-case letters and digits only -- to compare PDF and chunk text (ignores spaces / hyphens / quotes)."""
    s = (s or "").replace("ﬁ", "fi").replace("ﬂ", "fl").lower()
    return re.sub(r"[^a-z0-9]+", "", s)


def pdf_text_items(pdf_path):
    """Two lists from a PDF: the first line of bullet items [(page, text)] and ordinary prose lines [(page, text)].
    Ordinary line = 8+ words. The cover (first 2 pages), URLs, table-of-contents dots and lines repeated on 3+
    pages (header / footer) are not counted -- the pipeline removes them on purpose."""
    try:
        import pymupdf as fitz                    # PyMuPDF -- the same library that built the cleaned JSON
    except ImportError:
        import fitz
    with fitz.open(pdf_path) as doc:
        pages = [[x.strip() for x in page.get_text("text").splitlines()] for page in doc]
    repeated = Counter(s for lines in pages for s in set(lines))
    bullets, prose = [], []
    for pno, lines in enumerate(pages, 1):
        i = 0
        while i < len(lines):
            s = lines[i]
            if s and s[0] in BULLET_GLYPHS:
                body = s[1:].strip()
                if not body and i + 1 < len(lines):    # nishan akela, text agli line par
                    i += 1
                    body = lines[i]
                if len(_alnum(body)) >= 12:          # not fragments like "and" / "Inc."
                    bullets.append((pno, body))
            elif (pno > 2 and len(re.findall(r"[A-Za-z]{2,}", s)) >= 8 and "http" not in s
                  and "...." not in s and ". . ." not in s and repeated[s] < 3):
                prose.append((pno, s))
            i += 1
    return bullets, prose


def text_check(pdf_dir, chunk_files, csv_path):
    """Find each chunk file's PDF; look for the PDF's ordinary lines and bullet items in the chunks (text + section name).
    Returns the report lines. Anything missing goes to csv_path."""
    pdfs = {_alnum(p.stem): p for p in Path(pdf_dir).rglob("*.pdf")}
    if not pdfs:
        return [f"  PDFs not found: {Path(pdf_dir).resolve()}  (give the right folder with --pdfs)"]
    T = Counter()
    per_file, rows, unmatched = [], [], []
    for n, f in enumerate(chunk_files, 1):
        if n % 25 == 0:
            print(f"  text check: {n}/{len(chunk_files)} files ...", flush=True)
        try:
            ch = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue                                   # read errors are already listed in section 3 above
        fname = str((ch[0].get("file_name") if ch else "") or re.sub(r"_chunks$", "", f.stem, flags=re.I))
        pdf = pdfs.get(_alnum(Path(fname).stem if fname.lower().endswith(".pdf") else fname))
        if pdf is None:
            unmatched.append(f.name)
            continue
        try:
            bullets, prose = pdf_text_items(pdf)
        except Exception as e:
            unmatched.append(f"{f.name} ({e})")
            continue
        text = _alnum(" ".join(c.get("text") or "" for c in ch))
        head = _alnum(" ".join(str(c.get("section_path") or "") for c in ch))
        mb = ml = 0
        for pg, t in bullets:
            k = _alnum(t)[:40]
            T["bullets"] += 1
            if k in text:
                T["b_text"] += 1
            elif k in head:
                T["b_head"] += 1                       # became a heading (in the section name) -- not lost
            else:
                mb += 1
                rows.append((f.name, pg, "bullet", t))
        for pg, t in prose:
            k = _alnum(t)[:45]
            T["lines"] += 1
            if k not in text and k not in head:
                ml += 1
                rows.append((f.name, pg, "line", t))
        T["b_miss"] += mb
        T["l_miss"] += ml
        if mb or ml:
            first = next(r for r in rows if r[0] == f.name)
            per_file.append((mb + ml, ml, len(prose), mb, len(bullets), f.name, first))

    out = Path(csv_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8-sig") as fh:          # -sig: so Excel / Sheets open it correctly
        w = csv.writer(fh)
        w.writerow(["chunk_file", "pdf_page", "kind", "text"])
        w.writerows(rows)

    def pct(x, y):
        return f"{100.0 * x / y:.1f}%" if y else "-"
    L = [f"  Files milayi: {len(chunk_files) - len(unmatched)}",
         f"  a) Ordinary lines (8+ words; excluding cover, URLs, header/footer): of {T['lines']}, "
         f"{T['l_miss']} ({pct(T['l_miss'], T['lines'])}) NOT in the chunks",
         f"  b) Bullet items: {T['bullets']} -- in the text {T['b_text']}, only in a section name (heading) "
         f"{T['b_head']} (not lost), NOWHERE {T['b_miss']} ({pct(T['b_miss'], T['bullets'])})",
         f"  Files with something missing: {len(per_file)}"]
    if per_file:
        L.append("  Most missing (lines missing/total, bullets missing/total):")
        for _, ml, nl, mb, nb, name, first in sorted(per_file, reverse=True)[:25]:
            L.append(f"    {name:46s} lines {ml:3d}/{nl:<5d} bullets {mb:3d}/{nb:<4d} e.g. p{first[1]}: {first[3][:55]}")
    L.append(f"  Poori list: {out}")
    L.append("  (This is an estimate -- the pipeline removes some lines on purpose. Real losses are usually around")
    L.append("   tables: table_analyzer's rescue passes (2-4) pull short lines above/below a table -- an intro sentence,")
    L.append("   footnote, list -- into the table, paragraph_parser skips table lines, and whatever TableParser")
    L.append("   does not use is lost.)")
    if unmatched:
        L.append(f"  PDF not found ({len(unmatched)}): {', '.join(unmatched[:8])}" + (" ..." if len(unmatched) > 8 else ""))
    return L


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunks", default="STAGE_1/chunks")
    ap.add_argument("--out", default="STAGE_1/eval/data_check.txt")
    ap.add_argument("--bullets", action="store_true", help="check whether the PDF text (ordinary lines + bullets) reached the chunks (a few minutes)")
    ap.add_argument("--pdfs", default="STAGE_1/data/pdfs")
    ap.add_argument("--missing-csv", default="STAGE_1/eval/missing_text.csv")
    a = ap.parse_args()

    files = sorted(Path(a.chunks).rglob("*_chunks.json"))
    if not files:
        raise SystemExit(f"No *_chunks.json found: {Path(a.chunks).resolve()}")

    by_company = defaultdict(list)          # company -> [(year, file)]
    year_issues, field_issues, read_issues = [], [], []
    for f in files:
        try:
            ch = json.load(open(f, encoding="utf-8"))
        except Exception as e:
            read_issues.append(f"{f.name}: could not read ({e})")
            continue
        comps = {str(c.get("company", "")).strip() for c in ch}
        years = {str(c.get("year", "")).strip() for c in ch}
        if len(comps) != 1 or "" in comps or len(years) != 1 or "" in years:
            field_issues.append(f"{f.name}: company={sorted(comps)} year={sorted(years)}")
        comp, year = sorted(comps)[0], sorted(years)[0]
        by_company[comp].append((year, f.name))
        dy, why = data_year(ch)
        if dy is None:
            year_issues.append(f"{f.name}: label {year}, {why} -- not found (check by hand)")
        elif str(dy) != year:
            year_issues.append(f"{f.name}: label {year}, but the data looks like {dy}  [{why}]")

    lines = []
    P = lines.append
    P(f"Files: {len(files)}   Companies (by name): {len(by_company)}\n")
    P("=" * 78)
    P("1) YEARS PER COMPANY  (fewer/more than 10, or a year twice = check)")
    P("=" * 78)
    for comp in sorted(by_company, key=str.lower):
        ys = sorted(y for y, _ in by_company[comp])
        dup = sorted({y for y in ys if ys.count(y) > 1})
        flag = []
        if len(ys) != 10:
            flag.append(f"{len(ys)} files")
        if dup:
            flag.append(f"twice: {dup}")
        if "_" in comp or "  " in comp:
            flag.append("_ or double space in the name")
        if re.fullmatch(r"[A-Z0-9&]{2,5}", comp):
            flag.append("ticker-like name")
        P(f"  {comp:32s} {', '.join(ys)}" + (f"    <-- {'; '.join(flag)}" if flag else ""))
    P("\n  Tip: if one company appears under two names (e.g. KMT and KENNAMETAL), both should get one name.")
    P("  Check the spelling too (e.g. 'Rockwell Auomation'). This name appears in answer citations.\n")

    P("=" * 78)
    P("2) YEAR LABEL vs THE DATA INSIDE THE FILE ('fiscal 2025' text, otherwise table columns)")
    P("=" * 78)
    mism = [x for x in year_issues if "but the data looks like" in x]
    notf = [x for x in year_issues if "not found" in x]
    P(f"  Label year differs from the data inside: {len(mism)}")
    for x in mism:
        P("   ! " + x)
    P("  (Meaning: this file's 'year' does not hold the data the label says. A question about 'X 2025'")
    P("   would open the wrong file. Keep one rule per company: label = the fiscal year of the data.)")
    P(f"  No evidence for the year: {len(notf)}")
    if mism:
        P("  To fix:  python STAGE_1/fix_years.py   (first only shows; --apply changes)")
    for x in notf[:40]:
        P("   ? " + x)
    if len(notf) > 40:
        P(f"   ... more: {len(notf) - 40}")

    P("\n" + "=" * 78)
    P("3) COMPANY / YEAR FIELD EMPTY OR TWO IN ONE FILE")
    P("=" * 78)
    for x in field_issues + read_issues or ["  no problems"]:
        P("   " + x)

    if a.bullets:
        P("\n" + "=" * 78)
        P("4) DID THE PDF TEXT REACH THE CHUNKS?  (ordinary lines + bullet items)")
        P("=" * 78)
        lines.extend(text_check(a.pdfs, files, a.missing_csv))

    text = "\n".join(lines)
    print(text)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"\nReport saved: {out.resolve()}")


if __name__ == "__main__":
    main()