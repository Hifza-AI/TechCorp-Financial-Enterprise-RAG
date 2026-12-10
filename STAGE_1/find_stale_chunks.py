"""
find_stale_chunks.py
Which chunk files were built by the old table_parser (the duplicate-column-name bug)?

How to run (from the project root):
    python STAGE_1/find_stale_chunks.py

Opens every *_chunks.json in STAGE_1/chunks and checks:
  - how many tables repeat a name in 'Columns:' (e.g. 2016, 2015, 2016, 2015)
  - if there are such tables, the file is old and must be rebuilt
Output: stale_chunks_report.txt
"""
import json
import re
import sys
from pathlib import Path

root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("STAGE_1/chunks")
files = sorted(root.rglob("*_chunks.json"))
if not files:
    print("No *_chunks.json found:", root.resolve())
    sys.exit(1)

stale, ok = [], 0
for f in files:
    try:
        chunks = json.load(open(f, encoding="utf-8"))
    except Exception as e:
        print("Could not read:", f.name, e)
        continue
    dup_tables = 0
    colN = sum(len(re.findall(r"\(col \d+\)", c.get("text", ""))) for c in chunks)
    for c in chunks:
        if c.get("chunk_type") != "table":
            continue
        m = re.search(r"Columns:\s*(.+)", c.get("text", ""))
        if not m:
            continue
        cols = [x.strip() for x in m.group(1).split(",")]
        if len(cols) != len(set(cols)):
            dup_tables += 1
    # Old = duplicate names AND no "(col N)" at all (the new fix was never applied)
    if dup_tables and colN == 0:
        stale.append((f.name, dup_tables))
    else:
        ok += 1

lines = [f"Total files: {len(files)}", f"OK (new fix applied): {ok}",
         f"Old (need rebuilding): {len(stale)}", ""]
for name, n in sorted(stale, key=lambda x: -x[1]):
    lines.append(f"{n:4d} tables  {name}")
Path("stale_chunks_report.txt").write_text("\n".join(lines), encoding="utf-8")
print("\n".join(lines[:40]))
print("\nPoori list: stale_chunks_report.txt")