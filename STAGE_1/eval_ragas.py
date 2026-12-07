"""
eval_ragas.py - RAGAS Faithfulness and Answer Relevancy for answers that eval_answers.py already saved.

It asks no new questions: it reads a results file (question, answer and the exact sources the model saw) and
scores each answer with the two RAGAS metrics named in the FYP proposal:

  faithfulness       RAGAS splits the answer into short statements, then checks each one against the sources.
                     Score = supported statements / all statements (1.0 = nothing made up).
  answer_relevancy   RAGAS writes 3 questions that the answer would fit, embeds them and the real question, and
                     takes the mean cosine similarity. An evasive answer ("not stated") scores 0.

The prompts and formulas are the ones in ragas.metrics.collections (pinned in requirements-eval.txt). The two
steps are called one by one, instead of metric.ascore(), so the file also keeps WHICH statements were judged
unsupported and which questions were generated -- the per-answer evidence behind each score.

Evaluator model: use a model from a different company than the one that wrote the answers, so it does not
grade its own work, and so the Groq daily limit stays free for the app.

    python -m pip install -r requirements-eval.txt
    $env:RAGAS_LLM="gemini:gemini-2.5-flash"
    python STAGE_1/eval_ragas.py --check                 # one tiny call: key and model work?
    python STAGE_1/eval_ragas.py --limit 20              # 20 more answers (resumes, never repeats)
    python STAGE_1/eval_ragas.py --report                # scores so far, no API calls
"""
import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import answer as A                                              # noqa: E402

ENDPOINTS = {
    "groq": ("https://api.groq.com/openai/v1", ("GROQ_API_KEY",)),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", ("GEMINI_API_KEY", "GOOGLE_API_KEY")),
}
DEFAULT_EMBED = "BAAI/bge-small-en-v1.5"
STRICTNESS = 3                       # RAGAS default: questions generated per answer
WAITS = (65, 65)                     # per-minute limit: wait twice, then treat it as the daily limit
MAX_TOKENS = 8192                    # evaluator output room, thinking included
TARGET = 0.95                        # target in the approved FYP report

_CITE = re.compile(r"\s*\[S\d+(?:\s*[,;]\s*S?\d+)*\]")
# Common Roman Urdu words. Two or more in a question -> translate it before answer relevancy, because the
# embedding model only knows English and would score the language, not the answer.
_URDU = re.compile(r"\b(kitn[aei]|kya|kia|kaun|kab|kyun|kaisa|kaise|batao|karo|kar|karti|karta|mein|hai|tha|thi|"
                   r"apni|apna|apne|ki|ka|ke|ko|se|ne|aur|saal|zyada|kis)\b", re.I)


class Stop(Exception):
    """Stop the run: daily limit, network, or a bad key. Everything done so far is saved."""


# ---------------------------------------------------------------- inputs

def clean_response(text):
    """The answer as a reader sees it: citation tags [S1] and markdown bold removed."""
    text = _CITE.sub("", text or "")
    return re.sub(r"\*\*|__", "", text).strip()


def contexts(entry):
    """One context per source, with the same header line the model saw (company, year, page, section)."""
    out = []
    for s in entry.get("sources") or []:
        head = (f"[{s.get('tag', '')}] {s.get('company', '')} FY{s.get('year', '')} | "
                f"PDF page {A.page_str(s.get('pages'))} | section: {s.get('section', '')}")
        out.append(f"{head}\n{s.get('text', '')}")
    return out


def is_roman_urdu(question):
    return len(_URDU.findall(question or "")) >= 2


def skip_reason(entry):
    if entry.get("category") in ("no_model", "too_large"):
        return "no answer was produced"
    if not entry.get("sources"):
        return "no sources (the retriever refused)"
    if not clean_response(entry.get("answer")):
        return "empty answer"
    return None


# ---------------------------------------------------------------- the two metrics

def _prompts():
    from ragas.metrics.collections.faithfulness.util import (
        NLIStatementInput, NLIStatementOutput, NLIStatementPrompt,
        StatementGeneratorInput, StatementGeneratorOutput, StatementGeneratorPrompt)
    from ragas.metrics.collections.answer_relevancy.util import (
        AnswerRelevanceInput, AnswerRelevanceOutput, AnswerRelevancePrompt)
    return {
        "stmt": (StatementGeneratorPrompt(), StatementGeneratorInput, StatementGeneratorOutput),
        "nli": (NLIStatementPrompt(), NLIStatementInput, NLIStatementOutput),
        "rel": (AnswerRelevancePrompt(), AnswerRelevanceInput, AnswerRelevanceOutput),
    }


async def faithfulness(llm, P, question, response, ctxs):
    prompt, In, Out = P["stmt"]
    stmts = (await llm.agenerate(prompt.to_string(In(question=question, answer=response)), Out)).statements
    if not stmts:
        return {"faithfulness": None, "statements": []}       # nothing to check (RAGAS returns NaN)
    prompt, In, Out = P["nli"]
    res = await llm.agenerate(prompt.to_string(In(context="\n".join(ctxs), statements=stmts)), Out)
    rows = [{"statement": s.statement, "verdict": int(s.verdict), "reason": s.reason} for s in res.statements]
    score = sum(r["verdict"] for r in rows) / len(rows) if rows else None
    return {"faithfulness": score, "statements": rows}


TRANSLATE = """Translate this question from Roman Urdu into natural English. Keep every company name, year,
number and financial term exactly as written. Do not answer it.

Question: {question}"""


async def to_english(llm, question):
    from pydantic import BaseModel

    class Translation(BaseModel):
        question: str
    return (await llm.agenerate(TRANSLATE.format(question=question), Translation)).question.strip()


async def answer_relevancy(llm, emb, P, question, response):
    prompt, In, Out = P["rel"]
    gen = []
    for _ in range(STRICTNESS):
        r = await llm.agenerate(prompt.to_string(In(response=response)), Out)
        if r.question:
            gen.append({"question": r.question, "noncommittal": int(r.noncommittal)})
    if not gen:
        return {"answer_relevancy": 0.0, "generated": []}
    import numpy as np
    q = np.asarray(await emb.aembed_text(question)).reshape(1, -1)
    g = np.asarray(await emb.aembed_texts([x["question"] for x in gen])).reshape(len(gen), -1)
    cos = (g @ q.T).reshape(-1) / (np.linalg.norm(g, axis=1) * np.linalg.norm(q, axis=1))
    for x, c in zip(gen, cos):
        x["cosine"] = round(float(c), 4)
    noncommittal = all(x["noncommittal"] for x in gen)
    return {"answer_relevancy": float(cos.mean()) * int(not noncommittal), "generated": gen}


# ---------------------------------------------------------------- errors and waiting

def error_kind(e):
    seen, parts, x = set(), [], e
    while x is not None and id(x) not in seen:
        seen.add(id(x))
        parts.append(f"{type(x).__name__}: {x}")
        x = x.__cause__ or x.__context__
    t = " ".join(parts).lower()
    if any(k in t for k in ("401", "403", "invalid api key", "api key not valid", "permission")):
        return "auth"
    if any(k in t for k in ("429", "rate limit", "ratelimit", "rate_limit", "resource_exhausted", "quota",
                                "503", "overloaded", "unavailable")):
        return "rate"
    if any(k in t for k in ("413", "too large", "context length", "context_length", "maximum context")):
        return "too_large"
    if any(k in t for k in ("connection", "timeout", "timed out", "getaddrinfo", "network")):
        return "network"
    return "other"


async def with_waits(make, sleep=asyncio.sleep, waits=WAITS):
    for wait in (*waits, None):
        try:
            return await make()
        except Exception as e:                                   # noqa: BLE001 - sorted by error_kind
            kind = error_kind(e)
            if kind == "rate" and wait is not None:
                print(f"    (evaluator busy -- waiting {wait} s)")
                await sleep(wait)
                continue
            if kind == "rate":
                raise Stop("The evaluator is still busy after two waits, so its daily limit is probably used "
                           "up. Run the same command later; it continues from here.") from e
            if kind == "auth":
                raise Stop(f"The API key was refused ({e}). Check .env.") from e
            if kind == "network":
                raise Stop("No internet connection. Run the same command again once it is back.") from e
            raise


async def score_entry(llm, emb, P, entry, sleep=asyncio.sleep, waits=WAITS):
    q, r, ctx = entry["question"], clean_response(entry["answer"]), contexts(entry)
    extra = {}
    if is_roman_urdu(q):
        extra = {"language": "roman_urdu", "question_en": await with_waits(lambda: to_english(llm, q), sleep, waits)}
    f = await with_waits(lambda: faithfulness(llm, P, q, r, ctx), sleep, waits)
    a = await with_waits(lambda: answer_relevancy(llm, emb, P, extra.get("question_en", q), r), sleep, waits)
    return {**extra, **f, **a}


# ---------------------------------------------------------------- models

def parse_llm(spec):
    if ":" not in (spec or ""):
        raise SystemExit("Set the evaluator as provider:model, for example\n"
                         '  $env:RAGAS_LLM="gemini:gemini-2.5-flash"\n'
                         '  $env:RAGAS_LLM="groq:openai/gpt-oss-120b"   (same model as the app: it grades itself)')
    provider, model = spec.split(":", 1)
    if provider not in ENDPOINTS:
        raise SystemExit(f"Unknown provider '{provider}'. Use one of: {', '.join(ENDPOINTS)}")
    return provider, model


def make_llm(spec):
    import instructor
    from openai import AsyncOpenAI
    from ragas.llms.base import llm_factory
    provider, model = parse_llm(spec)
    url, names = ENDPOINTS[provider]
    key = next((os.environ[n] for n in names if os.environ.get(n)), None)
    if not key:
        raise SystemExit(f"{names[0]} is not set in .env")
    client = AsyncOpenAI(base_url=url, api_key=key, max_retries=0, timeout=120)
    # RAGAS defaults to max_tokens=1024. Gemini 2.5 spends part of that on thinking, so a long answer's statement
    # list was cut off ("max_tokens length limit"). 8192 leaves room for both.
    return llm_factory(model, client=client, mode=instructor.Mode.MD_JSON, temperature=0, max_tokens=MAX_TOKENS)


class LocalEmbeddings:
    """bge-small, the retriever's own embedding model, run locally: no API calls, no cost."""

    def __init__(self, name=DEFAULT_EMBED):
        from sentence_transformers import SentenceTransformer
        self.name, self.model = name, SentenceTransformer(name)

    def embed_texts(self, texts):
        return [v.tolist() for v in self.model.encode(list(texts), normalize_embeddings=True)]

    async def aembed_text(self, text):
        return self.embed_texts([text])[0]

    async def aembed_texts(self, texts):
        return self.embed_texts(texts)


# ---------------------------------------------------------------- report

def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def summary(done, entries):
    scored = [d for d in done.values() if "faithfulness" in d]
    f = [d["faithfulness"] for d in scored if d["faithfulness"] is not None]
    a = [d["answer_relevancy"] for d in scored if d.get("answer_relevancy") is not None]
    stmts = [s for d in scored for s in d.get("statements", [])]
    return {
        "total": len(entries), "scored": len(scored),
        "skipped": {d["id"]: d["skipped"] for d in done.values() if "skipped" in d},
        "errors": {d["id"]: d["error"] for d in done.values() if "error" in d},
        "faithfulness": _mean(f), "faithful_answers": sum(1 for x in f if x >= 1.0), "faithfulness_n": len(f),
        "no_statements": [d["id"] for d in scored if d["faithfulness"] is None],
        "statements": len(stmts), "supported": sum(s["verdict"] for s in stmts),
        "answer_relevancy": _mean(a), "relevancy_n": len(a),
        "noncommittal": [d["id"] for d in scored if d.get("answer_relevancy") == 0.0],
        "low_faithfulness": [d["id"] for d in sorted(scored, key=order_key)
                             if d["faithfulness"] is not None and d["faithfulness"] < 1.0],
        "evaluators": sorted({d.get("evaluator", "?") for d in scored}),
        "relevancy_by_language": {
            lang: (_mean(xs), len(xs)) for lang in ("english", "roman_urdu")
            for xs in [[d["answer_relevancy"] for d in scored if d.get("language", "english") == lang
                        and d.get("answer_relevancy") is not None]] if xs},
    }


def report(done, entries):
    s = summary(done, entries)
    pct = lambda x: "  n/a" if x is None else f"{100 * x:5.1f}%"           # noqa: E731
    print("\n" + "=" * 70)
    print(f"RAGAS: {s['scored']}/{s['total']} answers scored   evaluator: {', '.join(s['evaluators']) or '-'}")
    print("=" * 70)
    print(f"  Faithfulness (mean)        {pct(s['faithfulness'])}   over {s['faithfulness_n']} answers   "
          f"target {TARGET:.0%}")
    print(f"    fully faithful answers   {s['faithful_answers']}/{s['faithfulness_n']}")
    if s["statements"]:
        print(f"    supported statements     {s['supported']}/{s['statements']} = "
              f"{100 * s['supported'] / s['statements']:.1f}%")
    print(f"  Answer relevancy (mean)    {pct(s['answer_relevancy'])}   over {s['relevancy_n']} answers   "
          f"target {TARGET:.0%}")
    for lang, (m, n) in s["relevancy_by_language"].items():
        print(f"    {lang.replace('_', ' ') + ' questions':<24} {pct(m)}   over {n}"
              + ("   (translated to English first)" if lang == "roman_urdu" else ""))
    if s["low_faithfulness"]:
        print(f"\n  Answers with an unsupported statement: {', '.join(s['low_faithfulness'])}")
    if s["noncommittal"]:
        print(f"  Scored 0 relevancy (evasive / 'not stated'): {', '.join(s['noncommittal'])}")
    if s["no_statements"]:
        print(f"  No checkable statement (left out of faithfulness): {', '.join(s['no_statements'])}")
    for k, v in s["skipped"].items():
        print(f"  skipped {k}: {v}")
    for k, v in s["errors"].items():
        print(f"  error {k}: {v}  (run again to retry)")
    if len(s["evaluators"]) > 1:
        print("\n  WARNING: more than one evaluator in this file -- the scores are not comparable. "
              "Use a new --out per evaluator.")
    print()
    return s


# ---------------------------------------------------------------- main

def order_key(d):
    return int("".join(ch for ch in d["id"] if ch.isdigit()) or 0)


async def run(a, entries, done, save):
    spec = os.environ.get("RAGAS_LLM", "")
    llm, P = make_llm(spec), _prompts()
    if a.check:
        res = await with_waits(lambda: answer_relevancy(llm, _NoEmbed(), P, "What was Apple's revenue?",
                                                        "Apple's revenue was $391 billion in fiscal 2024."))
        print(f"OK: {spec} answered. Generated question: {res['generated'][0]['question']!r}")
        return
    todo = [e for e in entries if e["id"] not in done or "error" in done[e["id"]]][:a.limit]
    if not todo:
        print("All answers are already scored.")
        return
    emb = LocalEmbeddings(a.embed)
    print(f"\n{len(todo)} answers to score with {spec} (already done: "
          f"{sum(1 for d in done.values() if 'faithfulness' in d)})\n")
    for i, e in enumerate(todo, 1):
        base = {"id": e["id"], "question": e["question"], "category": e.get("category")}
        why = skip_reason(e)
        if why:
            done[e["id"]] = {**base, "skipped": why}
            save()
            print(f"[{i:>3}/{len(todo)}] {e['id']:<5} skipped: {why}")
            continue
        t0 = time.time()
        try:
            res = await score_entry(llm, emb, P, e)
        except Stop:
            raise
        except Exception as ex:                                  # noqa: BLE001 - one bad reply must not end the run
            done[e["id"]] = {**base, "error": f"{error_kind(ex)}: {str(ex)[:200]}"}
            save()
            print(f"[{i:>3}/{len(todo)}] {e['id']:<5} error ({error_kind(ex)}) -- will retry next run")
            continue
        done[e["id"]] = {**base, **res, "evaluator": spec, "embeddings": a.embed,
                         "seconds": round(time.time() - t0, 1)}
        save()
        f = res["faithfulness"]
        print(f"[{i:>3}/{len(todo)}] {e['id']:<5} faithfulness {'  n/a' if f is None else f'{f:5.2f}'}   "
              f"relevancy {res['answer_relevancy']:5.2f}   {e['question'][:50]}")
        time.sleep(a.pause)


class _NoEmbed:
    async def aembed_text(self, text):
        return [1.0]

    async def aembed_texts(self, texts):
        return [[1.0] for _ in texts]


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--answers", default="STAGE_1/eval/held_out_v5.json", help="results file from eval_answers.py")
    ap.add_argument("--out", default="STAGE_1/eval/ragas_held_out_v5.json")
    ap.add_argument("--embed", default=DEFAULT_EMBED, help="local sentence-transformers model")
    ap.add_argument("--limit", type=int, default=20, help="how many more answers in this run (default 20)")
    ap.add_argument("--pause", type=float, default=2.0, help="seconds between answers")
    ap.add_argument("--report", action="store_true", help="show the scores so far, no API calls")
    ap.add_argument("--check", action="store_true", help="one tiny call to test the key and model")
    a = ap.parse_args()

    entries = sorted(json.loads(Path(a.answers).read_text(encoding="utf-8")), key=order_key)
    out = Path(a.out)
    done = {d["id"]: d for d in json.loads(out.read_text(encoding="utf-8"))} if out.exists() else {}

    def save():
        out.write_text(json.dumps(sorted(done.values(), key=order_key), ensure_ascii=False, indent=1),
                       encoding="utf-8")

    if not a.report:
        A.load_env()
        try:
            asyncio.run(run(a, entries, done, save))
        except Stop as e:
            print(f"\n{e}")
        if a.check:
            return
    report(done, entries)


if __name__ == "__main__":
    main()
