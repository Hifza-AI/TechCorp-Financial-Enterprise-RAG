"""
check_tables.py  -  how many tables of the index lost the names of their parts? Free, no model.

"Operating income (loss)" stands four times in the segment table of Amazon 2022: for North America, International, AWS and the whole company. The index kept the rows and lost the names, and an
answer said that AWS lost $2.85 billion (2 Jan 2027). filing_agent.named_rows() leaves such rows out; this file counts them, so that we know how much is missing.

    python STAGE_1/check_tables.py            writes STAGE_1/eval/tables_without_names.json
"""
import json
import re
from collections import Counter
from pathlib import Path

import filing_agent as FA

HERE = Path(__file__).resolve().parent


def count(lines):
    """(chunks with a table, those with unnamed rows, [{company, year, section, pages, text}] of the segment tables among them)."""
    tables, bad, segments, seen = 0, 0, [], None
    for line in lines:
        m = json.loads(line)
        text = m.get("text") or ""
        key = (m.get("file"), m.get("section_path"), text[:400])
        if " -- " not in text or key == seen:                # the pieces of one chunk follow each other
            continue
        seen = key
        tables += 1
        if FA.named_rows(text) != text:
            bad += 1
            if re.search(r"segment|operating (?:income|profit|earnings)", f"{m.get('section_path')} {text[:600]}", re.I):
                segments.append({"company": m.get("company"), "year": m.get("year"), "section": m.get("section_path"), "pages": m.get("page_numbers"), "text": text[:1500]})
    return tables, bad, segments


def main():
    with open(HERE / "vector_store" / "meta.jsonl", encoding="utf-8") as f:
        tables, bad, segments = count(f)
    print(f"{tables} tables; {bad} ({100 * bad / max(1, tables):.1f}%) with rows that do not say what they belong to; {len(segments)} of them about segments or operating income, "
          f"in {len({(s['company'], s['year']) for s in segments})} filings")
    print("most often: " + ", ".join(f"{c} {n}" for c, n in Counter(s["company"] for s in segments).most_common(12)))
    (HERE / "eval").mkdir(exist_ok=True)
    (HERE / "eval" / "tables_without_names.json").write_text(json.dumps(segments[:: max(1, len(segments) // 60)], ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
