"""Print the most common section headings (first two levels) of a few chunk files, to see how a 10-K names its parts.
    python STAGE_1/headings_check.py "ConocoPhillips_2020" "CSX_2020" ...
"""
import collections
import json
import pathlib
import sys

DEFAULT = ["ConocoPhillips_2020", "Exxon Mobil_2020", "CSX_2020", "McDonalds_2020", "Procter & Gamble_2020",
           "Clorox_2020", "Mastercard_2022", "FedEx_2017"]


def section(c):
    s = c.get("section_path") or ""
    parts = s if isinstance(s, list) else str(s).split(" > ")
    return " > ".join(str(p) for p in parts[:2])


for name in sys.argv[1:] or DEFAULT:
    path = next(pathlib.Path("STAGE_1/chunks").rglob(f"{name}_10K_chunks.json"), None)
    print(f"\n### {name}")
    if not path:
        print("   (file not found)")
        continue
    chunks = json.load(open(path, encoding="utf-8"))
    for sec, n in collections.Counter(section(c) for c in chunks).most_common(25):
        print(f"{n:5}  {sec[:110]}")
    titles = collections.Counter(str(c.get("text", ""))[:80].replace("\n", " ") for c in chunks
                                 if c.get("chunk_type") == "table" and "onsolidated" in str(c.get("text", ""))[:200])
    for t, n in titles.most_common(5):
        print(f"  table: {t}")
