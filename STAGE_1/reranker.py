"""
reranker.py -- cross-encoder reranking of the retriever's candidates (an experiment behind a switch).

The hybrid retriever often has the right chunk at rank 6-10 rather than 1-5 (golden set: Hit@5 85.4%, Hit@10 93.8%).
A cross-encoder reads the question and each candidate together and scores how well the chunk answers it, so the
best of the top RERANK_POOL candidates can move into the top 5.

Model: cross-encoder/ms-marco-MiniLM-L-6-v2 (Apache-2.0), ONNX weights from Xenova/ms-marco-MiniLM-L-6-v2, ~91 MB,
run with ONNX Runtime and the `tokenizers` library (no PyTorch), so it fits the 1 GB serving image.

    python STAGE_1/reranker.py --download            # once: model files into STAGE_1/models/ms-marco-MiniLM-L-6-v2
    python STAGE_1/reranker.py --check               # scores two sample passages

Switch (read by retriever.py):  RERANK=off (default) | all | text   ("text" skips number questions, where tables
and the SQL track already do the work and a model trained on web passages may rank tables poorly).
"""
import argparse
import os
from pathlib import Path

import numpy as np

REPO = "Xenova/ms-marco-MiniLM-L-6-v2"
FILES = ["onnx/model.onnx", "tokenizer.json"]
DEFAULT_DIR = Path(os.environ.get("RERANK_DIR", "STAGE_1/models/ms-marco-MiniLM-L-6-v2"))


def mode():
    m = os.environ.get("RERANK", "off").strip().lower()
    return m if m in ("all", "text") else "off"


class CrossEncoderReranker:
    def __init__(self, model_dir=DEFAULT_DIR, max_len=384):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        d = Path(model_dir)
        onnx_path, tok_path = d / "onnx" / "model.onnx", d / "tokenizer.json"
        if not onnx_path.exists() or not tok_path.exists():
            raise SystemExit(f"Reranker model not found in {d}. Run: python STAGE_1/reranker.py --download")
        so = ort.SessionOptions()
        so.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
        self.sess = ort.InferenceSession(str(onnx_path), so, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.sess.get_inputs()}
        self.tok = Tokenizer.from_file(str(tok_path))
        self.tok.enable_truncation(max_length=max_len, strategy="only_second")
        self.tok.enable_padding(pad_id=0, pad_token="[PAD]")

    def score(self, query, passages, batch=16):
        """One relevance score per passage (higher = better)."""
        out = []
        for i in range(0, len(passages), batch):
            enc = self.tok.encode_batch([(query, p or "") for p in passages[i:i + batch]])
            feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                    "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64)}
            if "token_type_ids" in self.inputs:
                feed["token_type_ids"] = np.array([e.type_ids for e in enc], dtype=np.int64)
            logits = self.sess.run(None, feed)[0]
            out.extend(np.asarray(logits).reshape(len(enc), -1)[:, 0].tolist())
        return out


_CACHE = {}


def get_reranker():
    if "r" not in _CACHE:
        _CACHE["r"] = CrossEncoderReranker()
    return _CACHE["r"]


def download(dest=DEFAULT_DIR):
    from huggingface_hub import hf_hub_download
    for f in FILES:
        try:
            p = hf_hub_download(REPO, f, local_dir=str(dest))
        except Exception:                                   # noqa: BLE001  tokenizer may only be in the original repo
            p = hf_hub_download("cross-encoder/ms-marco-MiniLM-L6-v2", f, local_dir=str(dest))
        print("ok", p)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    if a.download:
        download()
    if a.check or not a.download:
        r = get_reranker()
        q = "How many people live in Berlin?"
        s = r.score(q, ["Berlin has a population of 3,520,031 registered inhabitants.",
                        "New York City is famous for the Metropolitan Museum of Art."])
        print("scores:", [round(x, 2) for x in s], "(first should be much higher)")
