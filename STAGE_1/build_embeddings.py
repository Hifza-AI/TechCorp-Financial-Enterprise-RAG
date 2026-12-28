"""
build_embeddings.py  -  builds the vector and keyword indexes over all 500 files.

How to run (from the project root):
  1) Small test:    python STAGE_1/build_embeddings.py --only Nordson
  2) Full:          python STAGE_1/build_embeddings.py
     (if it stops midway, run the same command again -- files already done are not rebuilt)

Design (compared with the first version):
  * Model: bge-small (~3x faster than bge-base; on 500 files base would take ~1 day, small ~9-10 hours).
    Optionally  --model BAAI/bge-base-en-v1.5 .
  * Each file's embeddings are saved separately (STAGE_1/vector_store/cache) -> nothing is lost on a crash.
  * Vector index: FAISS (IndexFlatIP = exact cosine search). Added file by file, low RAM.
  * Keyword search (BM25) is built here too -- a sparse matrix instead of rank_bm25 (rank_bm25 needs several GB
    of RAM for ~300k chunks). Numbers (e.g. 1,285) are kept whole.
  * Junk chunks stay out of the index: only EXHIBIT LISTS (lists of other documents) and empty lines such as
    "See accompanying notes." Signatures, power of attorney and short chunks are KEPT (they hold the names of the
    CEO/CFO/directors and some real numbers). To include everything: --keep-junk.
  * Embedding text = "Company | Year 10-K | Section" + chunk text (helps section retrieval).
    If headings are fixed later, only files whose labels changed are embedded again (the cache detects it).
    Without the section: --no-section.
  * Long chunks (mostly large tables) are embedded in pieces (windows), so their tails are not lost.

Install (once):  python -m pip install sentence-transformers faiss-cpu numpy scipy
"""
import argparse
import json
import os
import re
import time
import zlib
from array import array
from collections import Counter
from pathlib import Path

import numpy as np
import scipy.sparse as sp

TOKEN_RE = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?|[a-z]+")


def tok(text):
    return TOKEN_RE.findall(text.lower())


def section_str(c):
    s = c.get("section_path", "")
    parts = s if isinstance(s, list) else str(s or "").split(" > ")
    parts = [str(x).strip() for x in parts if x is not None and str(x).strip() not in ("", "None")]
    return " > ".join(parts)


# ---------------- bekaar (junk) chunks ----------------
# Only EXHIBIT LISTS (lists of other documents: "3.1 Restated Certificate ... incorporated by reference to
# Exhibit 3.1 of Form 10-Q ...") and empty lines such as "See accompanying notes." are removed.
# SIGNATURES and POWER OF ATTORNEY stay: they hold the names and titles of the CEO / CFO / directors.
# Short chunks stay too: some hold real data ("Total long-term debt $ 15,696").
EXHIBIT_LEAF = re.compile(r"^(index to )?exhibits?( index| list)?\.?$", re.I)
EXHIBIT_TABLE = re.compile(r"Description of Document|Incorporated (?:by|herein by) Reference|Exhibit Number", re.I)
INC_REF = re.compile(r"incorporated\s+(?:herein\s+)?by\s+reference", re.I)
EXHIBIT_REF = re.compile(r"\bExhibit\s+\d{1,3}(?:\.\d{1,3})?", re.I)
FORM_REF = re.compile(r"\bForm\s+(?:10-?K|10-?Q|8-?K|S-\d)", re.I)
SIGNATURE_LIKE = re.compile(r"/s/|attorney-in-fact|Pursuant to the requirements of Section 13", re.I)
BOILERPLATE = re.compile(
    r"^(?:(?:see|refer to) (?:the )?accompanying notes(?: to (?:the )?(?:consolidated )?financial statements)?"
    r"|the accompanying notes are an integral part of (?:these|the) (?:consolidated )?financial statements"
    r"|\(?(?:in|dollars in|\$ in) (?:millions|thousands)[^)]{0,40}\)?)\.?$", re.I)


def junk_reason(c):
    """None = keep. Otherwise the reason (string)."""
    t = (c.get("text") or "").strip()
    if not t:
        return "empty"
    if len(t) < 120 and BOILERPLATE.match(t):
        return "boilerplate"
    sec = section_str(c)
    if EXHIBIT_LEAF.match(sec.split(">")[-1].strip()):
        return "exhibit list"
    if c.get("chunk_type") == "table" and EXHIBIT_TABLE.search(t[:600]):
        return "exhibit list"
    if SIGNATURE_LIKE.search(t):          # signatures / power of attorney: names and titles -> keep
        return None
    n_inc, n_ex, n_form = len(INC_REF.findall(t)), len(EXHIBIT_REF.findall(t)), len(FORM_REF.findall(t))
    if n_ex >= 3 or (n_ex >= 2 and n_inc >= 2):                       # "filed as Exhibit 10.4 to Form 8-K ..."
        return "exhibit list"
    if re.search(r"exhibit", sec, re.I) and (n_inc >= 2 or n_ex + n_form >= 4):
        return "exhibit list"
    return None


def is_junk(c):
    return junk_reason(c) is not None


class _Stub:
    """Only for testing the code (not for real search)."""
    dim = 384

    def encode(self, texts, batch_size=32):
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in tok(t):
                h = zlib.crc32(w.encode())
                out[i, h % self.dim] += 1.0 if (h >> 9) & 1 else -1.0
        n = np.linalg.norm(out, axis=1, keepdims=True)
        n[n == 0] = 1
        return out / n


class EmbeddingIndexBuilder:
    MODEL_NAME = "BAAI/bge-small-en-v1.5"

    # BGE's asymmetric rule: passages as they are, this instruction goes before the QUERY.
    QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "

    # The model silently truncates beyond 512 tokens, so long chunks are split into pieces.
    # Numbers in tables take many tokens, so table pieces are shorter (150 words).
    WINDOW_WORDS_TEXT = 300
    WINDOW_WORDS_TABLE = 150
    OVERLAP_WORDS = 25

    def __init__(self, model_name=None, batch_size=32, max_len=512, include_section=True):
        self.model_name = model_name or self.MODEL_NAME
        self.batch_size = batch_size
        self.max_len = max_len
        self.include_section = include_section
        print(f"Loading embedding model: {self.model_name} ...")
        self._enc = self._load(self.model_name, max_len)
        self.dimension = int(self._enc(["test"]).shape[1])
        print(f"Model loaded. Embedding dimension: {self.dimension}")

    # ---------------- model ----------------
    def _load(self, name, max_len):
        if name == "stub":
            m = _Stub()
            return lambda texts: m.encode(texts)
        # EMBED_ENGINE=onnx: the same model run by fastembed (ONNX Runtime) instead of PyTorch. It needs a
        # fraction of the memory, so the app fits a small server; the vectors match (checked by eval_golden.py).
        if os.environ.get("EMBED_ENGINE", "").lower() == "onnx":
            return self._load_onnx(name)
        try:
            from sentence_transformers import SentenceTransformer
            try:
                m = SentenceTransformer(name, device="cpu", local_files_only=True)   # no network needed
            except Exception:
                m = SentenceTransformer(name, device="cpu")
            m.max_seq_length = max_len

            def enc(texts):
                return np.asarray(m.encode(texts, batch_size=self.batch_size, normalize_embeddings=True,
                                           show_progress_bar=False), dtype=np.float32)
            return enc
        except ImportError:
            pass
        try:
            return self._load_onnx(name)
        except ImportError:
            raise SystemExit("No embedding library found. Run:  python -m pip install sentence-transformers")

    def _load_onnx(self, name):
        """The model's own ONNX export (onnx/model.onnx in the model repo, full float32 precision) run by ONNX
        Runtime, with BGE's pooling: the [CLS] vector, L2-normalised. No PyTorch needed."""
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        def get(fname):
            try:
                return hf_hub_download(name, fname, local_files_only=True)
            except Exception:
                return hf_hub_download(name, fname)

        tok = Tokenizer.from_file(get("tokenizer.json"))
        tok.enable_truncation(max_length=self.max_len)
        tok.enable_padding(pad_id=0, pad_token="[PAD]")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = int(os.environ.get("ONNX_THREADS", "2"))
        sess = ort.InferenceSession(get("onnx/model.onnx"), opts, providers=["CPUExecutionProvider"])
        wanted = {i.name for i in sess.get_inputs()}

        def enc(texts):
            out = []
            for j in range(0, len(texts), self.batch_size):
                batch = tok.encode_batch(list(texts[j:j + self.batch_size]))
                feed = {"input_ids": np.array([b.ids for b in batch], dtype=np.int64),
                        "attention_mask": np.array([b.attention_mask for b in batch], dtype=np.int64),
                        "token_type_ids": np.array([b.type_ids for b in batch], dtype=np.int64)}
                hidden = sess.run(None, {k: v for k, v in feed.items() if k in wanted})[0]
                out.append(hidden[:, 0, :])                                   # [CLS]
            v = np.vstack(out).astype(np.float32)
            n = np.linalg.norm(v, axis=1, keepdims=True)
            n[n == 0] = 1
            return v / n
        return enc

    def embed_passages(self, texts):
        if not texts:
            return np.zeros((0, self.dimension), dtype=np.float32)
        return np.vstack([self._enc(texts[j:j + 256]) for j in range(0, len(texts), 256)]).astype(np.float32)

    def embed_query(self, query_text):
        prefix = self.QUERY_INSTRUCTION if "bge" in self.model_name.lower() else ""
        return self._enc([prefix + query_text]).astype(np.float32)      # shape (1, dim)

    # ---------------- chunk -> embeddable units ----------------
    def header(self, c):
        """Prefix of the embedding text: company | year | section (heading). Helps section retrieval."""
        base = f"{c.get('company', '')} | {c.get('year', '')} 10-K"
        sec = section_str(c)
        return f"{base} | {sec}\n" if (self.include_section and sec) else f"{base}\n"

    def windows(self, c):
        words = c["text"].split()
        size = self.WINDOW_WORDS_TABLE if c.get("chunk_type") == "table" else self.WINDOW_WORDS_TEXT
        head = self.header(c)
        if len(words) <= size:
            return [head + c["text"]]
        out, st = [], 0
        while st < len(words):
            out.append(head + " ".join(words[st:st + size]))
            if st + size >= len(words):
                break
            st += size - self.OVERLAP_WORDS
        return out

    @staticmethod
    def pages_str(c):
        p = c.get("page_numbers") or []
        if not p:
            return ""
        return str(min(p)) if min(p) == max(p) else f"{min(p)}-{max(p)}"

    # ---------------- poora build ----------------
    def build(self, chunks_dir="STAGE_1/chunks", out_dir="STAGE_1/vector_store", only="", keep_junk=False):
        try:
            import faiss                      # check at the start (not an error after 9 hours)
        except ImportError:
            raise SystemExit("FAISS not found. Run:  python -m pip install faiss-cpu")
        out = Path(out_dir)
        cache = out / "cache"
        cache.mkdir(parents=True, exist_ok=True)
        files = sorted(Path(chunks_dir).rglob("*_chunks.json"))
        if only:
            keys = [k.strip().lower() for k in only.split(",") if k.strip()]
            files = [f for f in files if any(k in f.name.lower() for k in keys)]
        if not files:
            raise SystemExit(f"No *_chunks.json found: {Path(chunks_dir).resolve()}")
        print(f"{len(files)} files mileen.")

        t0 = time.time()
        TYPE_NAMES = ["text", "table", "other"]
        comp_names, comp_code = [], {}
        a_comp, a_year, a_type, a_gid, a_off = array("h"), array("h"), array("b"), array("i"), array("q")
        a_dl = array("f")
        vocab = {}
        idx_parts, val_parts, len_parts, emb_files = [], [], [], []
        skipped, chunk_counter, pos = {}, 0, 0
        meta_fh = open(out / "meta.jsonl", "wb")

        for i, f in enumerate(files, start=1):
            safe = re.sub(r"[^A-Za-z0-9_.-]", "_", f.stem)
            cache_npy, cache_sig = cache / (safe + ".npy"), cache / (safe + ".sig")
            try:
                chunks = json.load(open(f, encoding="utf-8"))
            except Exception as e:
                print("  Could not read:", f.name, e)
                continue
            if keep_junk:
                keep = chunks
            else:
                keep = []
                for c in chunks:
                    r = junk_reason(c)
                    if r:
                        skipped[r] = skipped.get(r, 0) + 1
                    else:
                        keep.append(c)
            meta, texts = [], []
            for c in keep:
                for wi, wt in enumerate(self.windows(c)):
                    meta.append(dict(company=str(c.get("company", "")),
                                     year=int(c["year"]) if str(c.get("year", "")).isdigit() else 0,
                                     chunk_type=c.get("chunk_type", ""), page=self.pages_str(c),
                                     page_numbers=c.get("page_numbers") or [], section_path=section_str(c),
                                     file=f.name, win=wi, text=c["text"], _gid=chunk_counter))
                    texts.append(wt)
                chunk_counter += 1
            sig = str(zlib.crc32("\x00".join(texts).encode("utf-8")))   # changed text makes the cache stale
            ok = False
            if cache_npy.exists() and cache_sig.exists() and cache_sig.read_text(encoding="utf-8") == sig:
                ok = np.load(cache_npy, mmap_mode="r").shape[0] == len(meta)
            if ok:
                how = "from cache"
            else:
                np.save(cache_npy, self.embed_passages(texts))
                cache_sig.write_text(sig, encoding="utf-8")
                how = f"{(time.time() - t0) / 60:.1f} min elapsed"
            emb_files.append((cache_npy, len(meta)))

            cols, vals, lens = [], [], []
            for m in meta:
                gid = m.pop("_gid")
                line = (json.dumps(m, ensure_ascii=False) + "\n").encode("utf-8")
                meta_fh.write(line)
                a_off.append(pos)
                pos += len(line)
                if m["company"] not in comp_code:
                    comp_code[m["company"]] = len(comp_names)
                    comp_names.append(m["company"])
                a_comp.append(comp_code[m["company"]])
                a_year.append(m["year"])
                a_type.append(TYPE_NAMES.index(m["chunk_type"]) if m["chunk_type"] in TYPE_NAMES else 2)
                a_gid.append(gid)
                toks = tok(f"{m['company']} {m['year']} {m['section_path']} {m['text']}")
                a_dl.append(len(toks))
                cnt = Counter(toks)
                lens.append(len(cnt))
                for w, n in cnt.items():
                    cols.append(vocab.setdefault(w, len(vocab)))
                    vals.append(n)
            idx_parts.append(np.array(cols, dtype=np.int32))
            val_parts.append(np.array(vals, dtype=np.float32))
            len_parts.append(np.array(lens, dtype=np.int64))
            del cols, vals, lens, meta, texts, chunks, keep
            print(f"[{i}/{len(files)}] {f.name}: {how}")

        meta_fh.close()
        N = len(a_off)
        if N == 0:
            raise SystemExit("No chunks left.")

        dim = next(np.load(p, mmap_mode="r").shape[1] for p, n in emb_files if n > 0)
        print("Building the FAISS index...")
        index = faiss.IndexFlatIP(dim)        # normalized vectors -> inner product = cosine (exact search)
        for p, n in emb_files:
            if n:
                index.add(np.ascontiguousarray(np.load(p), dtype=np.float32))
        if index.ntotal != N:
            raise SystemExit(f"Mismatch: FAISS has {index.ntotal} vectors, meta has {N}")
        faiss.write_index(index, str(out / "index.faiss"))
        del index

        print("Building BM25...")
        indices, data = np.concatenate(idx_parts), np.concatenate(val_parts)
        lens_all = np.concatenate(len_parts)
        del idx_parts, val_parts, len_parts
        indptr = np.zeros(N + 1, dtype=np.int64)
        np.cumsum(lens_all, out=indptr[1:])
        X = sp.csr_matrix((data, indices, indptr), shape=(N, len(vocab))).tocsc()
        del data, indices
        sp.save_npz(out / "bm25.npz", X, compressed=False)
        np.save(out / "doclen.npy", np.frombuffer(a_dl, dtype=np.float32))
        (out / "bm25_vocab.json").write_text(json.dumps(vocab), encoding="utf-8")
        np.savez(out / "light.npz", company=np.frombuffer(a_comp, dtype=np.int16), year=np.frombuffer(a_year, dtype=np.int16),
                 type=np.frombuffer(a_type, dtype=np.int8), gid=np.frombuffer(a_gid, dtype=np.int32),
                 offset=np.frombuffer(a_off, dtype=np.int64))
        (out / "config.json").write_text(json.dumps(dict(model=self.model_name, n_chunks=N, dim=int(dim),
                                                         companies=comp_names, type_names=TYPE_NAMES,
                                                         section_in_embedding=self.include_section,
                                                         skipped=skipped)), encoding="utf-8")
        print(f"\nDone. {N} vectors in the index.")
        print(f"Skipped (junk): {sum(skipped.values())}  {skipped}")
        print(f"Folder: {out.resolve()}")
        print('Ab test:  python STAGE_1/retriever.py "Woodward 2025 total assets"')


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunks", default="STAGE_1/chunks")
    ap.add_argument("--out", default="STAGE_1/vector_store")
    ap.add_argument("--model", default=EmbeddingIndexBuilder.MODEL_NAME, help="'stub' = for testing only")
    ap.add_argument("--only", default="", help="comma-separated: only these companies' files, e.g. Woodward,Nordson")
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--keep-junk", action="store_true", help="also include exhibit lists etc.")
    ap.add_argument("--no-section", action="store_true", help="do not put the section name in the embedding")
    ap.add_argument("--partial-index", action="store_true",
                    help="with --only: really replace the main index by these companies alone")
    a = ap.parse_args()
    if a.only and Path(a.out) == Path(ap.get_default("out")) and not a.partial_index:
        # 28 Dec 2026: --only into the main folder replaced the 567,964-vector index by 26,249 vectors.
        raise SystemExit("--only builds an index of those companies ALONE. Into the main folder that would replace "
                         "the full index.\n  To refresh some companies: run without --only (the others come from "
                         "the cache).\n  For a small test: add --out STAGE_1/vector_store_test")
    print("\n=====================================")
    print(" Embedding Index Builder Started")
    print("======================================\n")
    EmbeddingIndexBuilder(a.model, a.batch, include_section=not a.no_section).build(a.chunks, a.out, a.only, a.keep_junk)