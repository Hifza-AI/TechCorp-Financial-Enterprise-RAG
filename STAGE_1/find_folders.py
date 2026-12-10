"""
find_folders.py  -- lists folder/file names only (changes nothing).
How to run: open PowerShell in the project folder (the one containing STAGE_1) and:
    python find_folders.py
It writes 'folder_report.txt' (the same as the terminal output).
"""
import os, sys
from pathlib import Path

root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
out = []
def p(s=""):
    print(s); out.append(s)

p(f"Root folder: {root.resolve()}")
p("")

# 1) Top-level and STAGE_1 folders, with file counts
def count(d, pat):
    try: return sum(1 for _ in d.rglob(pat))
    except Exception: return 0

p("== Folders (two levels) ==")
for lvl1 in sorted(x for x in root.iterdir() if x.is_dir() and not x.name.startswith(".")):
    p(f"{lvl1.name}/   json={count(lvl1,'*.json')}  pdf={count(lvl1,'*.pdf')}  txt={count(lvl1,'*.txt')}")
    for lvl2 in sorted(x for x in lvl1.iterdir() if x.is_dir())[:15]:
        p(f"    {lvl2.name}/   json={count(lvl2,'*.json')}  pdf={count(lvl2,'*.pdf')}  txt={count(lvl2,'*.txt')}")

# 2) Samples of each file type
p("")
p("== Samples (3 files per type, full path) ==")
for pat in ["*_chunks.json", "*_hierarchy.json", "*_hierarchy_outline.txt", "*.pdf", "*_cleaned.json"]:
    found = []
    for f in root.rglob(pat):
        if ".git" in f.parts or "node_modules" in f.parts: continue
        found.append(f)
        if len(found) >= 3: break
    p(f"{pat}:")
    for f in found: p(f"    {f.relative_to(root)}")
    if not found: p("    (none found)")

# 3) Total chunks.json files and company folders
chunks = [f for f in root.rglob("*_chunks.json")]
p("")
p(f"Total *_chunks.json files: {len(chunks)}")
p(f"Company folders with chunks: {len({f.parent for f in chunks})}")

Path("folder_report.txt").write_text("\n".join(out), encoding="utf-8")
p("")
p("Done. 'folder_report.txt' written.")