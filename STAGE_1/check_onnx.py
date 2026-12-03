"""Check that the ONNX embedding engine gives the same search as PyTorch, and how much memory each needs.

    python STAGE_1/check_onnx.py               # compares the query vectors and the top 5 dense hits
    python STAGE_1/check_onnx.py --memory      # memory of the full retriever with each engine

Then the full retrieval score with ONNX (compare with the frozen v2.4.1 score):
    $env:EMBED_ENGINE="onnx"; python STAGE_1/eval_golden.py
"""
import argparse
import csv
import os
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def questions():
    with open(HERE / "golden_questions.csv", encoding="utf-8-sig", newline="") as f:
        return [r["question"] for r in csv.DictReader(f) if r.get("question")]


def compare():
    import faiss
    from build_embeddings import EmbeddingIndexBuilder
    qs = questions()
    os.environ.pop("EMBED_ENGINE", None)
    torch_e = EmbeddingIndexBuilder()
    os.environ["EMBED_ENGINE"] = "onnx"
    onnx_e = EmbeddingIndexBuilder()
    a = np.vstack([torch_e.embed_query(q) for q in qs])
    b = np.vstack([onnx_e.embed_query(q) for q in qs])
    cos = (a * b).sum(axis=1)
    print(f"\n{len(qs)} questions. Cosine between the two engines: min {cos.min():.6f}, mean {cos.mean():.6f}")
    index = faiss.read_index(str(HERE / "vector_store" / "index.faiss"))
    _, ia = index.search(a, 5)
    _, ib = index.search(b, 5)
    same = sum(list(x) == list(y) for x, y in zip(ia, ib))
    overlap = np.mean([len(set(x) & set(y)) / 5 for x, y in zip(ia, ib)])
    print(f"Top 5 dense hits identical (same order): {same}/{len(qs)}; average overlap {overlap:.1%}")
    print("Verdict:", "same search -- safe to switch" if cos.min() > 0.999 and overlap > 0.98
          else "differs -- run eval_golden.py with EMBED_ENGINE=onnx before switching")


def memory():
    code = ("import os, sys; sys.path.insert(0, r'%s'); from retriever import Retriever; "
            "r = Retriever(r'%s'); r.search('Apple revenue 2024', top_k=5); "
            "import psutil; print(round(psutil.Process().memory_info().rss / 2**20))") % (HERE, HERE / "vector_store")
    for name, env in (("PyTorch", {}), ("ONNX", {"EMBED_ENGINE": "onnx"}),
                      ("ONNX + index from disk", {"EMBED_ENGINE": "onnx", "INDEX_MMAP": "1"})):
        out = subprocess.run([sys.executable, "-c", code], env={**os.environ, **env}, capture_output=True, text=True)
        mb = out.stdout.strip().splitlines()[-1] if out.returncode == 0 and out.stdout.strip() else "error: " + out.stderr[-300:]
        print(f"{name:24} {mb} MB")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--memory", action="store_true")
    (memory if ap.parse_args().memory else compare)()
