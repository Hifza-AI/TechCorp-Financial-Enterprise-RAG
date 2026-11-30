"""
app.py  -  Streamlit front end: ask a question about 500 SEC 10-K filings, get a cited answer.

Run (from the repo root):
    python -m streamlit run STAGE_1/app.py

Uses the same backend as the API (api.Backend): retriever, model chain, answer cache and the SQL source.
Settings come from .env / environment exactly as for answer.py (LLM_MODELS, STRUCTURED_DATA, ...).
"""
import re
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
import answer as A  # noqa: E402
import api  # noqa: E402
import os  # noqa: E402
import urllib.request  # noqa: E402

from financials_db import METRIC_LABELS, fmt  # noqa: E402
from sec_links import statement_url  # noqa: E402

TITLE = "TechCorp Financial RAG"
EXAMPLES = [
    "Which companies and years do you cover?",
    "What was Apple's total revenue in fiscal 2021?",
    "Compare AMD and 3M's diluted EPS in 2020.",
    "How did tariffs hit CAT's profits in 2025?",
    "Who audited Lockheed Martin's financial statements for 2022?",
    "Boeing ki 2017 (reported) mein operating income kitni thi?",
    "What is Nordson's Ascend strategy?",
]
STATUS = {
    "sec_verified": "PDF value matches SEC XBRL",
    "sec_only": "From SEC XBRL (PDF row not used)",
    "pdf_verified": "PDF value, checked",
    "pdf_unchecked": "PDF value, not checked against SEC",
}
ERRORS = {
    "no_model": "All language models are at their rate limit right now. Please try again in a few minutes.",
    "network": "Could not reach the language model provider. Please try again.",
    "too_large": "This question needs more context than the model's per-minute limit allows. Try a narrower question.",
}


def md_safe(text):
    """Streamlit reads $...$ as LaTeX; financial answers are full of dollar signs."""
    return (text or "").replace("$", "\\$")


def filing_page(url):
    """SEC folder link -> the filing's Interactive Data viewer, which opens the financial statements themselves
    (the filing index page lists documents but shows no numbers)."""
    m = re.search(r"/data/(\d+)/(\d{10})(\d{2})(\d{6})/?$", url or "")
    if not m:
        return url or ""
    cik, accn = m.group(1), f"{m.group(2)}-{m.group(3)}-{m.group(4)}"
    return f"https://www.sec.gov/cgi-bin/viewer?action=view&cik={cik}&accession_number={accn}&xbrl_type=v"


@st.cache_data(ttl=7 * 24 * 3600, show_spinner=False)
def sec_text(url):
    """SEC asks automated requests to name a contact (SEC_USER_AGENT in .env)."""
    ua = os.environ.get("SEC_USER_AGENT") or "TechCorp-Financial-RAG research demo"
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read().decode("utf-8", errors="replace")


def figure_link(row):
    """Straight to the statement with the number highlighted; the filing viewer if that cannot be found."""
    return (statement_url(row.get("sec_url"), row.get("metric"), row.get("value"), sec_text)
            or filing_page(row.get("sec_url")))


def tag_badges(text):
    """[S1][D1] -> small bold tags so citations stand out."""
    return re.sub(r"\[([SD]\d+)\]", r" **[\1]**", text)


@st.cache_resource(show_spinner="Loading the index and models (first run takes about a minute)...")
def backend():
    return api.Backend.from_env()


def show_sources(entry):
    cited = {c["tag"] for c in entry.get("citations") or []}
    sources = sorted(entry.get("sources") or [], key=lambda s: (s["tag"] not in cited, s["tag"]))
    if not sources:
        return
    st.markdown("**Sources**")
    for s in sources:
        pages = ", ".join(str(p) for p in s.get("pages") or [])
        where = "SEC-checked database" if s.get("type") == "structured" else f"PDF page {pages or '?'}"
        label = f"[{s['tag']}] {s.get('company', '')} · FY{s.get('year', '')} · {where}" + ("  ✓ cited" if s["tag"] in cited else "")
        with st.expander(label, expanded=False):
            if s.get("rows"):
                st.dataframe(
                    [{"Company": r.get("company"), "Fiscal year": r.get("fiscal_year"),
                      "Item": METRIC_LABELS.get(r.get("metric"), r.get("metric")),
                      "Value": r.get("display") or fmt(r.get("value"), r.get("metric")),
                      "Check": STATUS.get(r.get("status"), r.get("status")),
                      "PDF page": r.get("page") or "", "SEC filing": figure_link(r)}
                     for r in s["rows"]],
                    column_config={"SEC filing": st.column_config.LinkColumn("SEC filing", display_text="open")},
                    hide_index=True, width="stretch")
                st.caption("“open” shows the figure in the company's own statement on SEC.gov, highlighted "
                           "(Chrome or Edge). Older filings open the filing's financial data viewer instead.")
            else:
                if s.get("section"):
                    st.caption(s["section"])
                st.text(s.get("text") or "")


def show_answer(entry):
    err = entry.get("error")
    if err in ERRORS:
        st.warning(ERRORS[err])
        return
    st.markdown(tag_badges(md_safe(entry.get("answer"))))
    bits = [entry.get("model") or ""]
    if entry.get("cached"):
        bits.append("from cache")
    if entry.get("seconds") is not None:
        bits.append(f"{entry['seconds']:.1f}s")
    st.caption(" · ".join(b for b in bits if b))
    show_sources(entry)


def ask(question):
    question = " ".join(question.split())
    if len(question) < 3:
        return
    if len(question) > api.MAX_QUESTION:
        st.session_state.history.append({"question": question, "entry": {"error": None, "answer":
                                         f"Please keep questions under {api.MAX_QUESTION} characters."}})
        return
    with st.spinner("Searching the filings and writing the answer..."):
        entry = backend().ask(question, 5)
    st.session_state.history.append({"question": question, "entry": entry})


def main():
    st.set_page_config(page_title=TITLE, page_icon="📊", layout="wide")
    st.session_state.setdefault("history", [])

    with st.sidebar:
        st.header(TITLE)
        st.write("Questions over **500 SEC 10-K filings** (50 US companies, fiscal 2016–2025). "
                 "Every answer cites its sources; numbers come from a database checked against SEC XBRL data.")
        st.markdown("**Held-out test (60 hand-written questions)**\n\n"
                    "- Correct: **91.7%**\n- Faithful to sources: **98.3%**")
        st.markdown("**Try an example**")
        for q in EXAMPLES:
            if st.button(q, width="stretch"):
                ask(q)
        if st.session_state.history and st.button("Clear conversation"):
            st.session_state.history = []
        st.caption("Not investment advice. Answers can be wrong; check the cited page.")

    st.title("Ask the 10-K filings")
    if not st.session_state.history:
        st.info("Ask about revenue, profit, assets, risks, segments, auditors, executives... "
                "English or Roman Urdu both work. Name the company and, if you can, the year.")

    question = st.chat_input("e.g. What was Microsoft's gross margin in fiscal 2024?")
    if question:
        ask(question)

    for turn in st.session_state.history:
        with st.chat_message("user"):
            st.markdown(md_safe(turn["question"]))
        with st.chat_message("assistant"):
            show_answer(turn["entry"])


main()