"""
api.py  -  the RAG backend as an HTTP service: the same answer layer that ask.py and answer.py run.

Run (from the repo root):
    python -m uvicorn api:app --app-dir STAGE_1 --port 8000
Then:
    GET  http://localhost:8000/health
    POST http://localhost:8000/ask   {"question": "What was Apple's total revenue in fiscal 2021?"}
    Docs (try it in the browser):  http://localhost:8000/docs

Settings (.env or environment):  LLM_MODELS, STRUCTURED_DATA, FIN_DB, VECTOR_STORE (default STAGE_1/vector_store),
ANSWER_CACHE (default STAGE_1/answer_cache.json), REQUEST_LOG (default STAGE_1/logs/requests.jsonl).
Every question writes one JSON log line: time, model, cache, error and prompt size, for latency and cost tracking.
"""
import hashlib
import json
import logging
import os
import sys
import threading
import time
import traceback
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional

import urllib.request
from functools import lru_cache

from fastapi import FastAPI, HTTPException, Request
from fastapi import Query
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import analyst as AY  # noqa: E402
import reports as RP  # noqa: E402
import sector_math as SX  # noqa: E402
import why as WY  # noqa: E402
import answer as A  # noqa: E402
import query_understanding as Q  # noqa: E402
import pages  # noqa: E402
import sec_links  # noqa: E402
from financials_db import METRIC_LABELS, fmt  # noqa: E402

log = logging.getLogger("rag.api")
WEB = HERE / "web"
EVALUATED_MODEL = "groq:openai/gpt-oss-120b"    # held-out results were measured on this model; others are fallbacks
MAX_QUESTION = 500                  # a longer question is a mistake or misuse
SOURCE_TEXT_LIMIT = 1500            # characters of each source in the response (enough for the UI)
ERROR_STATUS = {"no_model": 503, "network": 503, "too_large": 503}


class RateLimiter:
    """Per-visitor limit on questions that need a language model, so one visitor cannot use up the free
    model quota of a public demo. Answers from the cache, the coverage catalogue and the front door
    (greetings, off-topic) are free and never counted.

    ASK_PER_MINUTE (default 5) and ASK_PER_DAY (default 20) per visitor; 0 turns a limit off."""

    def __init__(self, per_minute=5, per_day=20):
        self.per_minute, self.per_day = per_minute, per_day
        self.hits = {}
        self.failed = ""                           # why a part of the system gave up on the last question
        self.lock = threading.Lock()

    @classmethod
    def from_env(cls):
        return cls(int(os.getenv("ASK_PER_MINUTE", "5")), int(os.getenv("ASK_PER_DAY", "20")))

    def _recent(self, key, now):
        times = [t for t in self.hits.get(key, []) if now - t < 86400]
        self.hits[key] = times
        return times

    def retry_after(self, key, now=None):
        """Seconds until this visitor may ask again, or 0 if they may ask now."""
        now = time.time() if now is None else now
        with self.lock:
            times = self._recent(key, now)
            last_minute = [t for t in times if now - t < 60]
            if self.per_minute and len(last_minute) >= self.per_minute:
                return int(60 - (now - last_minute[0])) + 1
            if self.per_day and len(times) >= self.per_day:
                return int(86400 - (now - times[0])) + 1
            return 0

    def record(self, key, now=None):
        with self.lock:
            self._recent(key, time.time() if now is None else now).append(time.time() if now is None else now)


def visitor(request):
    """The visitor's address; behind a proxy (Hugging Face, Azure) the first X-Forwarded-For entry."""
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() or (request.client.host if request.client else "unknown")


FREE_MODELS = {"front door", "index catalog", None, ""}
ERROR_TEXT = {
    "no_model": "All language models are at their rate limit. Try again in a few minutes.",
    "network": "Could not reach the language model provider.",
    "too_large": "This question needs more context than the model's per-minute limit allows.",
    "rate_limited": "You have asked a lot of questions in a short time. The demo runs on a free model quota, "
                    "so please wait a little. Saved example questions still answer at once.",
}


# ---------------------------------------------------------------- request / response shapes
class AskRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=MAX_QUESTION,                # "hi" is a question too
                          examples=["What was Apple's total revenue in fiscal 2021?"])
    k: int = Field(5, ge=1, le=10, description="How many retrieved chunks the model sees")


class Source(BaseModel):
    tag: str
    company: str
    fiscal_year: Optional[int] = None
    type: str
    section: str
    pages: List[int] = []
    text: str
    cited: bool
    file_name: Optional[str] = None
    rows: Optional[List[dict]] = Field(None, description="Structured source only: each figure with its SEC "
                                                        "status, PDF page and filing link")


class Analysis(BaseModel):
    tool: str = Field(..., description="sector_rank | company_analysis | compare | advice")
    title: str
    table: List[dict] = Field([], description="One row per company: revenue, growth, margin, free cash flow, score")
    trend: List[dict] = Field([], description="One row per company and year: revenue, net income, margin, cash flow")
    stances: dict = Field({}, description="Company -> Buy / Hold / Hold, watch closely / Avoid (a fixed rule)")
    notes: List[str] = []


class AskResponse(BaseModel):
    question: str
    answer: str
    not_stated: bool
    model: Optional[str]
    cached: bool
    structured_data: bool
    seconds: float
    sources: List[Source]
    analysis: Optional[Analysis] = Field(None, description="Analysis questions only (analyst.py)")


class Health(BaseModel):
    status: str
    models: List[str]
    structured_data: bool
    prompt_version: str


# ---------------------------------------------------------------- backend
def make_agent():
    """The analysis agent on the SEC-checked financials, or None (ANALYST=0, or no facts.db)."""
    if os.environ.get("ANALYST", "1") == "0":
        return None
    db = os.environ.get("FIN_DB") or str(HERE / "facts.db")
    if not Path(db).exists():
        return None
    import agent as AG
    return AG.Agent(db)


class Backend:
    """Loads the retriever, model chain and cache once; every question goes through answer.answer_one (the CLI path)."""

    def __init__(self, retriever, client, chain, cache, request_log=None, agent=None, qllm=None, analyst_llm=False, writers=None):
        self.retriever, self.client, self.chain, self.cache = retriever, client, chain, cache
        self.writers = writers or chain            # the models of the full reports (company_report.writers)
        self.agent, self.qllm = agent, qllm        # Step 6: rankings, analysis, comparisons and advice (analyst.py)
        self.analyst_llm = analyst_llm             # build the question-understanding model on first use
        self.request_log = Path(request_log) if request_log else None
        self.lock = threading.Lock()     # one question at a time uses the cache file and the model chain

    @classmethod
    def from_env(cls):
        A.load_env()
        from retriever import Retriever
        client = A.make_client()
        chain = A.build_chain(client)
        if not os.environ.get("LLM_MODELS") and EVALUATED_MODEL in chain.models:
            chain.models.remove(EVALUATED_MODEL)         # no LLM_MODELS: the evaluated model first, then fallbacks
            chain.models.insert(0, EVALUATED_MODEL)
        return cls(
            retriever=Retriever(os.environ.get("VECTOR_STORE", str(HERE / "vector_store"))),
            client=client,
            chain=chain,
            cache=A.Cache(os.environ.get("ANSWER_CACHE", str(HERE / "answer_cache.json"))),
            request_log=os.environ.get("REQUEST_LOG", str(HERE / "logs" / "requests.jsonl")),
            agent=make_agent(),
            analyst_llm=os.environ.get("ANALYST", "1") != "0",
            writers=RP.C.writers(client),
        )

    def ask(self, question, k=5):
        typed, question, self.failed = question, Q.spelled(question), ""      # "amzon ka 2022 kaisa tha?"
        with self.lock:
            entry, read, to = self.understood(typed)         # a model reads what is meant; the rules below are for when it is silent
            if entry is None and to and to["way"] == "ordinary":
                names = [c for c in read["companies"] if c not in Q.find_companies(question, Q.company_aliases())]
                q = f"{question} ({', '.join(Q.shown_name(c) for c in names)})" if names else question
                entry = A.answer_one(self.retriever, self.client, self.cache, self.chain, q, k)
            if entry is None:
                entry = self.report(question)
            if entry is None:
                entry = self.agents(question)
            if entry is None:
                entry = self.sector(question)
            if entry is None:
                entry = self.analyst(question)
            if entry is None:
                entry = self.why(question)
            if entry is None:
                entry = A.answer_one(self.retriever, self.client, self.cache, self.chain, Q.with_names(question), k)
            entry = self.direct(question, entry, read, to)
        pages.correct(entry, LIBRARY)
        self._log(question, entry)
        return entry if entry.get("question") == typed else {**entry, "question": typed}

    def understood(self, question):
        """(entry or None, the reading, the tool) by question_reader.py; (None, None, None) without a model. READER=0 turns it off."""
        if self.agent is None or os.environ.get("READER", "1") == "0" or not (getattr(self.client, "openrouter_key", None) or getattr(self.client, "groq_key", None)):
            return None, None, None
        self.read, self.to = None, None
        try:
            import question_reader as QR
            entry, self.read, self.to = QR.answer(question, self, log=lambda m: log.info(m), note=self.note)
            return entry, self.read, self.to
        except Exception as e:                 # noqa: BLE001  -- the rules still answer
            self.failed += f"reader: {type(e).__name__} {e} | " + " < ".join(f"{t.name}:{t.lineno}" for t in reversed(traceback.extract_tb(e.__traceback__)[-4:]))
            log.warning("the question reader failed, the rules decide: %s", self.failed)
            return None, None, None

    def direct(self, question, entry, read=None, to=None):
        """A fixed report gets the direct answer to the question on top, an English answer to a question in Roman Urdu is translated; anything else stays as it is."""
        if self.agent is None or os.environ.get("AGENTS", "1") == "0" or entry.get("open"):
            return entry
        try:
            import filing_agent as FA
            say = lambda m: log.info(m)
            return FA.with_direct(question, entry, self.client, self.cache, self.agent, say, to["plan"] if to else None, read["meaning"] if read else "") if entry.get("report") else \
                FA.in_their_language(question, entry, self.client, log=self.note)
        except Exception as e:                 # noqa: BLE001  -- the report itself is there
            self.failed += f" direct: {type(e).__name__} {e}"
            log.warning("no direct answer: %s", e)
            return entry

    def note(self, m):
        self.failed += f" {m}"

    def agents(self, question):
        """An open question on one to three companies ("What happened to Amazon in 2022?") -> the agents of filing_agent.py; else None. AGENTS=0 turns them off."""
        if self.agent is None or os.environ.get("AGENTS", "1") == "0":
            return None
        try:
            import filing_agent as FA
            return FA.answer(question, self.retriever, self.client, self.cache, self.agent, log=lambda m: log.info(m))
        except Exception as e:                 # noqa: BLE001  -- the older parts still answer
            self.failed += f" agents: {type(e).__name__} {e}"
            log.warning("agents failed, trying the older parts: %s", e)
            return None

    def report(self, question):
        """An analysis question that the rules understand -> a full report (company_report.py, reports.py) with a page of its own; else None."""
        if self.agent is None:
            return None
        try:
            entry = RP.answer(question, self.retriever, self.client, self.writers, self.cache, self.agent, log=lambda m: log.info(m))
            return entry                       # also "no model": the older part would name "the 5 strongest companies" to who asked for losses (31 Dec 2026)
        except Exception as e:                 # noqa: BLE001  -- the older parts still answer
            self.failed += f"report: {type(e).__name__} {e} | " + " < ".join(f"{t.name}:{t.lineno}" for t in reversed(traceback.extract_tb(e.__traceback__)[-4:]))
            log.warning("report failed, trying the older parts: %s", self.failed)
            return None

    def sector(self, question):
        """"Which sector grows fastest?", "Is Apple above the sector average?" -> sector_math.py; else None."""
        if self.agent is None:
            return None
        try:
            return SX.answer(question, self.client, self.chain, self.cache, self.agent, log=lambda m: log.info(m))
        except Exception as e:                 # noqa: BLE001  -- the other parts still answer
            log.warning("sector answer failed, trying the others: %s", e)
            return None

    def analyst(self, question):
        """An analysis question (ranking, company analysis, comparison, advice) -> analyst.py; else None."""
        if self.agent is None:
            return None
        if self.qllm is None and self.analyst_llm:
            try:
                self.qllm = Q.default_llm()
            except Exception as e:             # noqa: BLE001  -- the rules alone still understand the question
                log.warning("question model not available, rules only: %s", e)
            self.analyst_llm = False
        try:
            return AY.answer(question, self.retriever, self.client, self.chain, self.cache, self.agent,
                             llm=self.qllm, log=lambda m: log.info(m))
        except Exception as e:                 # noqa: BLE001  -- the ordinary pipeline still answers
            log.warning("analyst failed, ordinary answer instead: %s", e)
            return None

    def why(self, question):
        """"Why did profit fall?", "what happened in five years?" about one company -> why.py; else None."""
        if self.agent is None:
            return None
        try:
            return WY.answer(question, self.retriever, self.client, self.chain, self.cache, self.agent, log=lambda m: log.info(m))
        except Exception as e:                 # noqa: BLE001  -- the ordinary pipeline still answers
            log.warning("why failed, ordinary answer instead: %s", e)
            return None

    def ask_free(self, question, k=5):
        """Answer only if no model call is needed (cache, catalogue, front door); else None."""
        only = self.chain.models[0] if len(self.chain.models) == 1 else None
        with self.lock:
            entry = A.answer_free(self.retriever, self.cache, question, k, only_model=only)
        if entry is not None:
            self._log(question, entry)
        return entry

    def _log(self, question, entry):
        if not self.request_log:
            return
        rec = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "question_id": hashlib.sha256(question.encode("utf-8")).hexdigest()[:12],
            "question": question,
            "model": entry.get("model"),
            "cached": entry.get("cached", False),
            "error": entry.get("error"),
            "not_stated": entry.get("not_stated", False),
            "structured": entry.get("structured", False),
            "sources": len(entry.get("sources") or []),
            "prompt_chars": sum(len(s.get("text", "")) for s in entry.get("sources") or []),
            "answer_chars": len(entry.get("answer") or ""),
            "seconds": entry.get("seconds"),
        }
        try:
            self.request_log.parent.mkdir(parents=True, exist_ok=True)
            with self.request_log.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError as e:                   # the answer is returned even if the log cannot be written
            log.warning("request log not written: %s", e)


@lru_cache(maxsize=2048)
def sec_text(url):
    """SEC asks automated requests to name a contact (SEC_USER_AGENT in .env)."""
    ua = os.environ.get("SEC_USER_AGENT") or "TechCorp-Financial-RAG research demo"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": ua}), timeout=6) as r:
        return r.read().decode("utf-8", errors="replace")


def figure_row(r):
    """One [D1] figure, ready to show: readable label and value, and a link to the statement that prints it."""
    link = (sec_links.statement_url(r.get("sec_url"), r.get("metric"), r.get("value"), sec_text)
            or sec_links.viewer_url(r.get("sec_url")))
    try:
        from retriever import display_name
    except Exception:                               # noqa: BLE001
        display_name = str
    return {"company": r.get("company"), "company_display": display_name(r.get("company") or ""),
            "fiscal_year": r.get("fiscal_year"), "metric": r.get("metric"),
            "label": METRIC_LABELS.get(r.get("metric"), r.get("metric")),
            "value": r.get("value"), "display": r.get("display") or fmt(r.get("value"), r.get("metric")),
            "status": r.get("status"), "pdf_page": r.get("page"), "file_name": r.get("file_name"),
            "highlight": sec_links.highlight_terms(r.get("value"), r.get("metric")), "sec_link": link}


def source_file(s):
    """PDF file name for a passage: given, or found from its company and fiscal year (retrieval does not return it)."""
    if s.get("type") in ("structured", "analysis"):
        return None
    if s.get("file_name") and LIBRARY.path(s["file_name"]):
        return s["file_name"]
    p = LIBRARY.find(s.get("company_key") or s.get("company"), s.get("year"))
    return p.name if p else None


def to_response(entry):
    cited = {c["tag"] for c in entry.get("citations") or []}
    sources = []
    for s in entry.get("sources") or []:
        year = s.get("year")
        sources.append(Source(
            tag=s["tag"], company=s.get("company", ""),
            fiscal_year=int(year) if isinstance(year, int) or (isinstance(year, str) and year.isdigit()) else None,
            type=s.get("type", ""), section=s.get("section", ""),
            pages=[int(p) for p in s.get("pages") or [] if str(p).isdigit()],
            text=(s.get("shown") or s.get("text") or "")[:SOURCE_TEXT_LIMIT], cited=s["tag"] in cited, file_name=source_file(s),
            rows=[figure_row(r) for r in s["rows"]] if s.get("rows") else None))
    return AskResponse(
        question=entry["question"], answer=entry["answer"], not_stated=bool(entry.get("not_stated")),
        model=entry.get("model"), cached=bool(entry.get("cached")), structured_data=bool(entry.get("structured")),
        seconds=float(entry.get("seconds") or 0.0), sources=sources,
        analysis=Analysis(tool=entry["tool"], title=entry.get("title", ""), table=entry.get("table") or [],
                          trend=entry.get("trend") or [],
                          stances=entry.get("stances") or {}, notes=entry.get("notes") or [])
        if entry.get("tool") else None)


# ---------------------------------------------------------------- app
@asynccontextmanager
async def lifespan(app):
    if getattr(app.state, "backend", None) is None:      # tests set their own fake backend first
        app.state.backend = Backend.from_env()
        app.state.limiter = RateLimiter.from_env()      # the public app limits each visitor; tests do not
    yield


app = FastAPI(title="TechCorp Financial RAG API", version="1.0",
              description="Questions over 500 SEC 10-K filings, answered with page-level citations.",
              lifespan=lifespan)
app.state.backend = None
app.state.limiter = None


class RevalidatedStatic(StaticFiles):
    """Static files the browser must re-check on every load (a cheap 304 when unchanged),
    so a new app.js or style.css is never hidden behind a stale cache."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


if WEB.is_dir():
    app.mount("/static", RevalidatedStatic(directory=WEB), name="static")


def _version(name):
    """Short tag that changes whenever the file changes, for cache-busting URLs."""
    try:
        return format(int((WEB / name).stat().st_mtime), "x")
    except OSError:
        return "0"


@app.get("/", include_in_schema=False)
def home():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for name in ("app.js", "style.css"):
        html = html.replace(f'"/static/{name}"', f'"/static/{name}?v={_version(name)}"')
    # page images carry the renderer's version too, so an image cached before a highlight fix is never reused
    html = html.replace("</head>", f'<script>window.RENDER_V="{_version("../pages.py")}";</script>\n</head>', 1)
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-cache"})


LIBRARY = pages.PdfLibrary()


@app.get("/page", responses={200: {"content": {"image/png": {}}}, 404: {"description": "PDF or page not found"}})
def page_image(file: str, page: int = Query(..., ge=1, le=2000), hl: List[str] = Query(default=[]),
               width: int = Query(900, ge=80, le=1400), ctx: str = Query("", max_length=3000)):
    """One page of a 10-K as PNG. Every `hl` term found is highlighted; if none is, the sentences that share the
    most words with `ctx` (the answer's text citing this passage) are."""
    path = LIBRARY.path(file)
    if not path:
        raise HTTPException(status_code=404, detail="PDF not available on this server.")
    out = pages.render(str(path), page, tuple(t for t in hl if t)[:8], width, ctx.strip())
    if out is None:
        raise HTTPException(status_code=404, detail="No such page.")
    png, ypos = out
    headers = {"Cache-Control": "no-cache", "Access-Control-Expose-Headers": "X-Highlight"}   # renders are cached in the server
    if ypos is not None:
        headers["X-Highlight"] = f"{ypos[0]},{ypos[1]}"                # where the highlight is, so the viewer can scroll to it
    return Response(png, media_type="image/png", headers=headers)


@app.get("/pdf")
def pdf_file(file: str):
    """The whole 10-K PDF (the browser opens it at #page=N)."""
    path = LIBRARY.path(file)
    if not path:
        raise HTTPException(status_code=404, detail="PDF not available on this server.")
    return FileResponse(path, media_type="application/pdf", headers={"Content-Disposition": "inline"})


@app.get("/trend")
def trend(company: str, metric: str):
    """Ten years of one metric for one company from the SEC-checked serving table."""
    fd = A.financial_data()
    if fd is None or metric not in METRIC_LABELS:
        raise HTTPException(status_code=404, detail="No structured data.")
    import sqlite3
    con = sqlite3.connect(f"file:{fd.path}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT fiscal_year, value, status FROM financials WHERE company=? AND metric=? "
                           "AND status NOT IN ('pdf_suspect', 'pdf_conflict') AND value IS NOT NULL "
                           "ORDER BY fiscal_year", (company, metric)).fetchall()
    finally:
        con.close()
    return {"company": company, "metric": metric, "label": METRIC_LABELS[metric],
            "points": [{"fiscal_year": y, "value": v, "display": fmt(v, metric), "status": st} for y, v, st in rows]}


@app.get("/coverage")
def coverage(request: Request):
    """Companies in the index with their fiscal years (for the page's company register)."""
    r = request.app.state.backend.retriever
    years = getattr(r, "_years_by_company", {}) or {}
    try:
        from retriever import display_name
    except Exception:                               # noqa: BLE001
        display_name = str
    companies = [{"name": display_name(n), "key": n, "first_year": min(years.get(n) or [0]) or None,
                  "last_year": max(years.get(n) or [0]) or None, "filings": len(years.get(n) or [])}
                 for n in (getattr(r, "known_companies", None) or years)]
    companies.sort(key=lambda c: c["name"].lower())
    return {"companies": companies, "filings": sum(c["filings"] for c in companies)}


@app.get("/health", response_model=Health)
def health(request: Request):
    b = request.app.state.backend
    return Health(status="ok", models=list(b.chain.models), structured_data=A.financial_data() is not None,
                  prompt_version=A.PROMPT_VERSION)


@app.post("/ask", response_model=AskResponse, responses={503: {"description": "No model available right now"},
                                                          429: {"description": "Too many questions from this visitor"}})
def ask(req: AskRequest, request: Request):
    question = " ".join(req.question.split())
    if len(question) < 2:
        raise HTTPException(status_code=422, detail="Question is empty.")
    limiter = getattr(request.app.state, "limiter", None)
    who = visitor(request)
    wait = limiter.retry_after(who) if limiter else 0
    if wait:
        entry = request.app.state.backend.ask_free(question, req.k)    # saved answers stay free
        if entry is None:
            return JSONResponse(status_code=429, headers={"Retry-After": str(wait)},
                                content={"error": "rate_limited", "detail": ERROR_TEXT["rate_limited"],
                                         "retry_after": wait})
    else:
        entry = request.app.state.backend.ask(question, req.k)
    if limiter and not entry.get("cached") and entry.get("model") not in FREE_MODELS:
        limiter.record(who)
    err = entry.get("error")
    if err in ERROR_STATUS:
        return JSONResponse(status_code=ERROR_STATUS[err], headers={"Retry-After": "60"},
                            content={"error": err, "detail": ERROR_TEXT[err]})
    return to_response(entry)
