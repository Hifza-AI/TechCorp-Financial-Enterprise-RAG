# TechCorp Financial Enterprise RAG

[![tests](https://github.com/Hifza-AI/TechCorp-Financial-Enterprise-RAG/actions/workflows/tests.yml/badge.svg)](https://github.com/Hifza-AI/TechCorp-Financial-Enterprise-RAG/actions/workflows/tests.yml)

A local, verifiable Retrieval-Augmented Generation (RAG) knowledge base over **1,100 SEC 10-K annual reports** (110 US public companies × 10 fiscal years, 10 sectors with at least 10 companies each). Every answer is traceable to a company, fiscal year, section and page number in the original filing.

> **Two versions.** `v1.0` (git tag) is the evaluated question-answering system over 50 companies; the evaluation figures below come from it. The current version (v2, in progress) adds 60 companies so that every sector can be compared, and an analysis layer on top: sector rankings, trends, red flags and an agent that chooses the right tool for a question. v2 data quality is measured below; the question-answering evaluation will be rerun on v2.

![The web app: an answer with citations, and the cited 10-K page with the figures highlighted](docs/screenshot.png)

*Ask in English or Roman Urdu. Every claim carries a source tag; clicking it opens the real 10-K page with the cited figures and sentences highlighted.*

| Held-out accuracy (v1.0, 60 unseen questions, human labels) | Faithfulness (RAGAS, v1.0) | PDF figures vs SEC XBRL (v2, 110 companies) | Served numbers backed by the SEC (v2) | Tests |
|---|---|---|---|---|
| **88.3%** (91.7% after later fixes) | **97.9%** | **96.8%** (8,168 / 8,440) | **99.3%** (18,079 / 18,202) | 350+ offline, CI on every push |

-----

## Why this project

Financial filings are long (100–300 pages each), heavily tabular, and formatted differently by every company. Generic RAG tools split them into fixed-size text windows, which breaks tables, loses section context, and makes answers impossible to verify. This project builds the document-understanding layer first — headings, tables, hierarchy — and only then retrieves and answers, so that every result can be checked against the source page.

## What is built so far

| # | Module | Status | Files |
|---|--------|--------|-------|
| 1 | PDF extraction with font/position metadata | ✅ Complete | `pdf_extractor.py` |
| 2 | Text cleaning + cleaning rules | ✅ Complete | `text_cleaner.py`, `cleaning_rules.py` |
| 3 | Font-based heading detection (company-agnostic) | ✅ Complete | `heading_detector.py` |
| 4 | Table detection + parsing | ✅ Complete | `table_analyzer.py`, `table_parser.py` |
| 5 | Paragraph parsing + boilerplate removal | ✅ Complete | `paragraph_parser.py`, `fix_paragraphs.py` |
| 6 | Document hierarchy (nested section tree) | ✅ Complete | `hierarchy_builder.py` |
| 7 | Chunking with citation metadata | ✅ Complete | `chunk_builder.py` |
| 8 | Embeddings + FAISS index | ✅ Complete | `build_embeddings.py` |
| 9 | Hybrid retriever + evaluation suite | ✅ Complete, frozen (v2.4.1) | `retriever.py`, `eval_golden.py`, `ask.py` |
| 10 | SQL track: PDF facts, SEC XBRL, validation, serving layer, routing | ✅ Complete | `facts_db.py`, `metrics_db.py`, `xbrl_db.py`, `validate_xbrl.py`, `financials_db.py`, `eval_sql.py`, `spotcheck.py` |
| 11 | Answer layer: Groq / Gemini model chain, citations, "not stated" guard, SQL source | ✅ Complete | `answer.py`, `eval_answers.py`, `eval_ragas.py` (RAGAS), `judge_calibration.py`, `compare_runs.py` |
| 12 | HTTP API: `/health`, `/ask`, `/page`, `/trend`, `/coverage`, one JSON log line per request | ✅ Complete | `api.py` |
| 13 | Automated tests (230+, offline) + GitHub Actions CI | ✅ Complete | `tests/`, `.github/workflows/tests.yml` |
| 14 | Web app: answers with clickable citations, PDF page viewer with highlights, company comparison, trend charts | ✅ Complete | `web/`, `pages.py`, `sec_links.py` (Streamlit prototype: `app.py`) |
| 15 | Deployment: Docker image, per-visitor rate limit, live demo | 🟡 Docker done, live demo in progress | `Dockerfile`, `docker/start.sh` |
| **v2** | | | |
| 16 | 60 more companies (10 per sector): download, Exhibit 13 handling, batch pipeline run | ✅ Complete | `add_companies.py`, `run_new_pipeline.py`, `fix_years.py` |
| 17 | Sector tags from SEC industry codes, user words → sector | ✅ Complete | `sectors.py` |
| 18 | Analysis layer: CAGR, margins, free cash flow, leverage, red flags, sector scorecard | ✅ Complete | `analysis.py` |
| 19 | Query understanding: intent, companies, sectors, metrics, years (rules + LLM, validated) | ✅ Complete | `query_understanding.py` |
| 20 | Agent: routes a question to sector ranking, company analysis, comparison or advice | ✅ Complete | `agent.py` |
| 21 | Data health audit of every company (gaps, stale years, impossible numbers) | ✅ Complete | `data_health.py` |
| 22 | Per-filing summaries (map-reduce, cited) | ⏸ Built and tested, not used: the reasons they give are not reliable enough ([D7](STAGE_1/known_limitations.md)) | `summarize.py` |
| 23 | Analyst-style answer: verdict, figures and method written by Python, reasons quoted from the 10-K, risks by the model ([limits](STAGE_1/known_limitations.md)) | ✅ Complete | `analyst.py`, `eval_analyst.py` |
| 24 | New UI for the analyst (sections, table, stance badges, sources) | ⏳ Next | |

## Architecture

```mermaid
flowchart LR
    U(["User question in English or Roman Urdu"]) --> FD{"Front door"}
    FD -->|"greeting, off-topic, market data, coverage"| R1["Plain reply, no model call"]
    FD -->|"question about the filings"| RT["Hybrid retriever: FAISS and BM25, top 5"]
    FD --> SQL["SQL track: facts.db"]
    RT --> P["Prompt: passages S1-S5 and verified figure D1"]
    SQL --> P
    P --> LLM["Groq GPT-OSS-120B with fallback chain"]
    LLM --> A["Answer with citations"]
    A --> V["Viewer: real 10-K page, used text highlighted"]
    subgraph OFF["Offline pipeline"]
        PDF["1,100 10-K PDFs"] --> EX["Extract, clean, headings, tables"]
        EX --> CH["565,088 indexed passages"]
        CH --> EMB["bge-small embeddings, FAISS index"]
        EX --> FACTS["2.5M PDF table facts"]
        XBRL["SEC XBRL, 2.8M facts"] --> CHECK["Cross-check"]
        FACTS --> CHECK
    end
    EMB --> RT
    CHECK --> SQL
```

The front door answers what the filings cannot (greetings, market data, questions about the system) without retrieval or a model call. Every other question goes to both tracks: the retriever finds passages, and the SQL track adds a figure verified against SEC XBRL when the question asks for a number. The model may only use what it is given and must cite it; the web app opens each cited page with the used text highlighted.

## The web app

A FastAPI service serves a single-page app (`STAGE_1/web/`, plain HTML, CSS and JavaScript, no build step).

- **Answers you can check.** Each sentence ends with a source tag. `S1`–`S5` are retrieved passages; `D1` is the structured value from the SQL track, verified against SEC XBRL.
- **The real page, highlighted.** Clicking a tag opens the cited 10-K page, rendered from the original PDF. The figures, names and sentences the answer used are marked, and the viewer scrolls to them. Passages the answer did not cite are shown unmarked.
- **Company comparison.** Questions about two companies give each one its own `D1` tab and its own verified page.
- **Trends.** Number answers come with a chart of the same figure across the covered years.
- **Coverage questions** ("which companies are covered?") are answered from the index catalogue, not the model.
- **Links to the source** open the full 10-K and, for statement figures, the matching SEC statement page.

## Dataset

- **Source:** SEC EDGAR — original 10-K annual report PDFs (no synthetic data)
- **Scope:** 110 companies × 10 fiscal years = **1,100 filings** (v1.0: 50 companies, 500 filings)
- **Sectors:** Technology, Payments & Fintech, Media & Entertainment, Retail & E-commerce, Consumer Goods, Restaurants, Aerospace & Defense, Transportation, Energy, Industrials (at least 10 companies each)
- **Search index:** **565,088** passages (text and whole-table chunks; 17,874 exhibit lists and boilerplate left out) from **80,364** parsed tables and the filings' text
- **Structured data (SQL track), in layers:**
  - **Raw:** every PDF table cell, **2,509,361** facts
  - **External:** SEC XBRL company facts for all 110 companies, **2,824,446** facts (1,045,315 from 10-Ks)
  - **Curated:** 12 core metrics per filing, with cross-year and balance checks, **8,844** values
  - **Serving:** one final value per company, fiscal year and metric, **18,227** values (12 core metrics plus seven SEC-only lines that feed the calculations), **99.3%** backed by SEC XBRL, **7,990** with the PDF page cited because the PDF value matches
- Year labels are **fiscal** years as stated in each filing (e.g. a company whose fiscal year ends in January files FY2024 in early 2025).

## Data quality (v2, 110 companies)

`data_health.py` audits the serving table for every company at once instead of one company at a time: years whose core number is missing or untrusted, a latest trusted year older than the latest filing, and numbers that cannot be right (net income larger than revenue, revenue changing 5x in a year, equity or cash larger than total assets, capex larger than revenue).

Its first run on the 110 companies found problems in 27 companies. The causes were traced, and the common ones fixed in code, each with a test:

| Found by the audit | Cause | Fix |
|---|---|---|
| Free cash flow missing (EOG) | Oil producers tag capex as `PaymentsToAcquireOilAndGasPropertyAndEquipment` | Concept added |
| Cash missing for whole periods (Chevron, P&G, Emerson, Huntington Ingalls, 3M and others) | From about 2024 many companies tag only "cash + restricted cash" | Cash = that total minus the restricted parts, from the same 10-K and year end; the total alone when no restricted cash is tagged |
| Cash 1,000x off (Hershey) | PDF unit read as millions instead of thousands | The SEC total is used when the PDF number is far from it |
| Latest year missing (Textron, L3Harris; also Wendy's, Domino's) | 52/53-week years that end on 1-10 January: the balance sheet says "January 3, 2026", the income statement "2025" | Such a column is the year before, by its date or by the SEC's period end, the rule the SEC itself uses |
| Growth of +25% a year for oil companies | Measured from FY2020, when revenue fell 30-47% (COVID) | Growth is measured from the year before a one-off dip, with a note |
| "50 companies" in answers | Hard-coded count | Real count |
| Year one off for Target, Lowe's, Dollar General, Home Depot | These retailers name a fiscal year by the year it starts in (the year ending January 2021 is "fiscal 2020") | Tables in those filings take the company's own year name; a test checks the rule on the full build |
| Clorox text missing FY2020-2026; United Technologies FY2019 | The annual-report exhibit was picked by file name, which gave Clorox's EX-99.2 | Exhibits are found by their type in the SEC filing index (EX-13, or EX-99.1 for Clorox) |
| 8 PDF numbers exactly 1,000x off | Unit read wrongly (thousands vs millions) | Multiplied by 1,000 or 0.001 when that brings the number in line with the company's other years; marked "unit corrected" |

After the fixes: **100 of 110 companies have no gap**, PDF-vs-SEC accuracy went from 95.9% to 96.8% (8,331 / 8,607), and numbers flagged as suspect from 24 to 7. Three numbers the audit calls impossible are real events and stay: Live Nation's 2020 revenue (concerts stopped), FIS's 2022 net loss larger than its revenue (goodwill impairment) and eBay's 2021 net income larger than its revenue (gain from selling its classifieds business). The remaining gaps are listed in [`known_limitations.md`](STAGE_1/known_limitations.md) (D1-D3); where the analysis layer has to use an older year, the answer names the year.

## Pipeline

```
PDF  →  extract (text + font size + bold + bbox)
     →  clean (URLs, timestamps, browser-print footers, unicode)
     →  detect headings (relative font size, bold/italic, line shape — no hardcoded "Item"/"Note")
     →  detect + parse tables (x/y alignment → rows/columns → {label, values})
     →  parse paragraphs (frequency-based boilerplate removal)
     →  build hierarchy (nested Item → Note → subsection tree; tables attached by position)
     →  build chunks (≤1200 chars, 150 overlap; one table = one chunk; section path + pages kept)
     →  embed (bge-small-en-v1.5, 384-d) → FAISS index
```

Every rule in the pipeline was added after a confirmed failure on a real filing; the file comments record which company and filing it was verified on (Apple, Nike, Intel, Costco, Dell, Netflix, PayPal, CVS, Nvidia, Chipotle, Workday, Caterpillar and others).

## Retrieval

`retriever.py` combines:

- **FAISS** dense search (semantic match)
- **BM25** sparse search (exact tokens — names, figures, tickers)
- **Reciprocal Rank Fusion** to merge both rankings
- Company / fiscal-year filters, and v2.3 query features: section intent, typo repair, ticker names, synonyms, Roman-Urdu terms

Everything runs locally. No API calls, no data leaves the machine.

**A cross-encoder reranker was tested and is off.** A MiniLM cross-encoder (MS MARCO), run on the top 30 candidates, lowered golden-set Hit@5 from 85.4% to 70.8% (68.8% when applied to text questions only) and added about 3 seconds per question. It was trained on short web passages, and reordering the candidates undid the retriever's own ranking signals (newest filing, statement routing). The code stays in `reranker.py` behind `RERANK=all|text`, default off; the decision rule (keep it only for +3 points) was fixed before the run.

## Evaluation

> The tables below were measured on v1.0 (50 companies). The rerun on v2 (110 companies) is in [Rerun on v2](#rerun-on-v2-110-companies-27-dec-2026).

| Testing at a glance | How much |
|---|---|
| Automated tests (offline, run on every push) | 350+ |
| Held-out questions, never used for tuning | 60 |
| Calculation questions, written before the calculation code | 20 |
| External benchmark (FinanceBench subset) | 44 |
| Answer statements checked by RAGAS | 245 |
| PDF figures checked against SEC XBRL | 4,339 |
| SQL routing, fresh test set | 150 number + 50 other questions |

A 100-question test set (`STAGE_1/test_questions.csv`) was written and **frozen in git before** the retriever was run on it. Each question carries the expected answer and page; checking is automatic.

| Test set | Questions | Correct chunk in top-5 | Hit@1 | MRR |
|----------|-----------|------------------------|-------|-----|
| Fair test — v2.2 (before fixes, unbiased) | 100 | **80** | 52 | 0.63 |
| Fair test — v2.3 (after fixes) | 100 | **90** | 56 | 0.70 |
| Golden set (hard questions) | 56 | 85.4% | — | — |
| Large eval set | 450 | 96.6% | — | — |
| Out-of-scope (companies not in the dataset) | 3 | 3/3 correctly return no match | | |

Per-feature gains from ablation (v2.3): intent +5, typo +3, tickers +2, words +1, roman 0.

> The v2.3 fixes were designed from this set's misses, so 90/100 is an in-sample figure. The unbiased number is 80/100. The retriever is frozen at v2.4.1; its final figure comes from the held-out set below.

### Rerun on v2 (110 companies, 27 Dec 2026)

Two new test sets were built from the data and **committed before they were run**: 115 questions on the 60 new companies (`STAGE_1/eval/new_company_questions.csv`, `make_new_tests.py`) and 44 hard questions (`golden_v2_new.csv`: 16 comparisons, 5 calculations, 17 "latest year", 6 out of scope).

| Test | v1 (50 companies) | v2 (110 companies) |
|---|---|---|
| Fair test, 100 questions: right chunk in top 5 | 90 | **90** |
| New companies, 115 questions: right chunk in top 5 | — | 77.4% on the first run, **93.9%** after adding tickers for the new companies |
| Golden set, old 56 questions | 85.4% | 84.1% |
| Golden set, new 44 questions | — | 68.4% (comparisons 68.8%, latest 82.4%, calculations 1/5) |
| SQL track, 150 number questions | 150/150 | 147/150 |
| Answers, first 30 of the 115 new questions (gpt-oss-120b) | — | **30/30** correct after reading each answer; the automatic check said 23/30 |

- **New-company misses:** 16 of the 26 first-run misses had one cause: the retriever did not know the new companies' tickers. The 7 left still find the right company and year, but not the exact page.
- **SQL 147/150:** the 3 misses are Home Depot questions whose gold was written with the old year names. Home Depot now uses its own fiscal-year names (see the data quality table).
- **Answers 30/30:** of the 7 the automatic check marked wrong, 5 were right but rounded ("$3.26 billion" for 3,257), and 2 were right where the gold was a year off (Lowe's, Dollar General; errata below). Ten answers, including Dollar General's, were also checked **by hand against the PDF pages: 10/10 correct**.
- **Errata:** in the frozen 115-question set, the gold of N001, N003 and N009 (Target, Lowe's, Dollar General) is one year off. It was written before the year-name fix. The file stays frozen and the errata are listed here.

### SQL track (number questions)

| Check | Result |
|-------|--------|
| PDF-extracted metrics vs SEC XBRL (v1.0, 50 companies) | **97.9%** (4,250 / 4,339) |
| PDF-extracted metrics vs SEC XBRL (v2, 110 companies) | **96.8%** (8,331 / 8,607) |
| Serving values checked by hand against the PDFs | **59/60** after fixes (55/60 at audit) |
| Question → right company, metric, year and SEC value (fresh held-out set) | **99.3%** (149/150, 95% CI 96.3–99.9) |
| Non-number questions given structured data by mistake | **0/50** |

The manual audit found two fiscal-year mapping bugs that no automatic test could see, because the test gold used the same mapping; both were fixed and the gold corrected with a logged change.

**Calculations (v1.1).** FinanceBench showed that analyst metrics built from several lines were never answered (0 of 7). The structured source [D1] now computes them in Python, so the model only reports them: working capital, current and quick ratio, inventory turnover, days inventory / payables / sales outstanding (with the mean of the opening and closing balance), EBITDA and EBITDA margin, free-cash-flow conversion, capital expenditure as a share of revenue, gross margin without a gross-profit line, and multi-year averages and CAGR. Each line states its formula. To measure this on questions the change was not fitted to, 20 new questions (`STAGE_1/eval/calc_questions.csv`, no FinanceBench company, three in Roman Urdu, analyst wording such as "how liquid" and "how capital-intensive") were written and committed **before** the code, with gold values computed from SEC XBRL by a separate script (`calc_gold.py`) and each formula fixed in advance ([`CALC_SET.md`](STAGE_1/eval/CALC_SET.md)).

| Calculation set, 20 questions | Before the change | After |
|---|---|---|
| **Answer states the gold figure** (`calc_check.py`, within the last digit's rounding) | 2/20 | **20/20** |

Before the change, 16 answers were "not stated" and two were the model's own arithmetic (158.5% for 158.4%; 3.3 points for 3.4). The SQL dev set stays at 199/199, and no descriptive question gets structured data by mistake (49/49). The new lines are used only inside calculations, so a question such as "How does Graco manage its inventory?" still gets none. A calculation uses one standard definition: when a question defines its own formula (FinanceBench's DPO adds the change in inventory; its quick ratio counts only cash, investments and receivables), the figure differs from that definition.

### Answer layer (LLM)

**Final result (held-out set).** Questions were written by hand from randomly chosen 10-K pages before the first run (29 text, 21 number, 10 comparisons; easy 17, medium 31, hard 12). Every answer was labelled by hand against the gold answer. The set was run twice: once with prompt v3 (29 Nov) and once, as a confirmation, with the final prompt v5 (6 Dec). The choice of v5 was made on the dev set; the held-out run only checked that v5 does not lower accuracy. The v5 labels were then reviewed against the RAGAS results (below), which moved two answers from correct to partial.

| Held-out set: 60 questions written by hand, never used for tuning | Prompt v3 | **Prompt v5 (default)** |
|---|---|---|
| **Correct, human labels** | 55/60 = 91.7% | **53/60 = 88.3%** (95% CI 77.8–94.2) |
| Correct after the I12 fix (in-sample, see below) | — | 54/60 = 90.0% (95% CI 79.9–95.3) |
| Correct after the v1.1 calculations (H20, see below) | — | 55/60 = 91.7% (95% CI 81.9–96.4) |
| Partial / wrong | 3 / 2 | 3 / 4 |
| Number questions | 19/21 | 19/21 |
| Text questions | 26/29 | 25/29 |
| Two-company comparisons | 10/10 | 9/10 |
| Easy / medium / hard | 16/17 · 27/31 · 12/12 | 17/17 · 26/31 · 10/12 |
| Faithfulness (no unsupported claim), human labels | **59/60 = 98.3%** | — |
| **Faithfulness, RAGAS** | — | **97.9%** (238 of 245 statements supported; 55/59 answers fully) |
| **Answer relevancy, RAGAS** | — | **88.1%** |
| Judge–human agreement | 48/52 = 92.3% (Cohen's κ 0.47) | — |

56 of the 60 v5 answers have the same outcome as v3. v5 answered one text question better (H34) and two worse: it replied "not stated" where v3 had given the reason (H20), and in one comparison it took Parker Hannifin's FY2017 capital expenditure for FY2018 (H59, a generation error; the correct figure was in [D1]). That error is now caught in code (I12): a figure stated for one year that is [D1]'s value for another year is corrected, and a comparison built on it is rebuilt from [D1]. Rerun from the cache, H59 is correct, so v5 reaches 54/60 = 90.0%; because the fix was designed after seeing H59, this second figure is in-sample and 88.3% remains the unbiased one. On the 86 saved answers that carry [D1] (held-out, dev and FinanceBench runs), the check changes H59 only. The v1.1 calculation code changes the route of one held-out question, H20 (Graco's working capital and why it rose): [D1] now gives the working capital, $702.41 million, and the answer quotes the reason from the filing, so it is correct and v5 reaches 55/60 = 91.7%. The code was built from FinanceBench and the calculation set, not from H20, but H20 was a known miss, so this figure is reported next to the unbiased 88.3%, not instead of it. No dev question changes route. Most misses in both runs come from retrieval or chunking (the right page was not retrieved, a fiscal-year label, a table or list cut across chunks); see A7–A9 in the limitations and [`docs/ISSUES.md`](docs/ISSUES.md). Labels are by one annotator, the system's author, who accepted wording differences from the gold answer when the meaning was the same. The v3 labels were not reviewed against RAGAS, so the two columns were labelled with different amounts of checking.

**RAGAS (held-out, v5 answers).** [RAGAS](https://docs.ragas.io) was run on the saved v5 answers with the two metrics named in the project proposal (`eval_ragas.py`, ragas 0.4.4). The evaluator is Gemini 2.5 Flash, a model from a different company than the one that wrote the answers, so it does not grade its own work; Answer Relevancy uses the retriever's local bge-small embeddings. H24 is left out because the retriever returned no sources.

| RAGAS, 59 answers | Score | Target in the proposal |
|---|---|---|
| **Faithfulness** (per answer: share of its statements supported by the sources; mean of 59) | **97.9%** | 95% |
| **Answer relevancy** | **88.1%** (English 90.1%, Roman Urdu 82.1%) | 95% |

- **Faithfulness meets the target.** RAGAS found 7 unsupported statements in 4 answers, and on review all 4 were real: H59 (a FY2017 figure given as FY2018, labelled wrong and since fixed in code, I12), H15 (a $11.5 billion total paid by VMware stated as the amount Dell received), H38 (the cause of an impairment given in the wrong order) and H07 (one word, "day-to-day", added). H15 and H38 had been labelled correct by hand and are now partial: the automated check found two errors the human review had missed.
- **Answer relevancy is below the target.** The score is the cosine similarity between the question and questions that RAGAS writes back from the answer, so a complete answer in other words still scores below 1: the 53 answers labelled correct average 0.91 (range 0.77–1.00). H14 and H20 score 0 because they answer "not stated"; both are labelled wrong by hand. Without them the mean is 91.2%. The 15 Roman Urdu questions are translated to English by the evaluator before this step (the translations are saved in the results file), because the embedding model is English-only.
- **All four answers labelled wrong by hand are flagged by RAGAS** (H14 and H20: relevancy 0; H24: no sources; H59: faithfulness 0.25), without RAGAS seeing the labels.

RAGAS scored the first v5 answers; H59 was not rescored after the fix. Results with every statement, verdict and generated question: `STAGE_1/eval/ragas_held_out_v5.json`. RAGAS's default embeddings are OpenAI's; with bge-small the relevancy numbers are not directly comparable to other published RAGAS scores.

**Why v5.** Real-user testing (150 questions written as a recruiter, examiner or supervisor would ask them) showed v3 replying only "not stated" to questions with a wrong premise ("Why did Costco report a net loss in 2024?"). v5 says what the filings show instead ("Costco did not report a net loss; net income was $7.37 billion [D1]"), names a cause only when a passage states it, and marks table units. On the dev set v5 scored 90/100 correct against 88/99 for v3 (LLM judge, with hand labels for the 23 answers the judge could not grade); on the held-out set the two are level.

**External benchmark: FinanceBench.** FinanceBench (Islam et al., 2023) is a set of questions written by financial analysts about public-company filings. Its open sample has 150 questions; 44 of them are about 10-K filings of companies and years in this corpus (3M, Adobe, Amazon, AMD, Block, Boeing, Costco, Lockheed Martin, Microsoft, Netflix, Nike, PayPal, Walmart). They were run with the final setup and labelled by hand against the FinanceBench answers ([`STAGE_1/eval/FINANCEBENCH.md`](STAGE_1/eval/FINANCEBENCH.md)).

| FinanceBench, 44 questions | First run | After two bug fixes | With the v1.1 calculations (in-sample) |
|---|---|---|---|
| **Correct** | 17 (38.6%) | **21 (47.7%)** | 24 (54.5%) |
| Partial | 2 | 3 | 8 |
| Wrong or "not stated" | 25 | 20 | 12 |

| By question type (after the two bug fixes, before v1.1) | Correct |
|---|---|
| A figure read from a statement (capex, total assets, net income) | 8/9 |
| A change or simple ratio (year-on-year growth, working-capital ratio, asset turnover) | 6/6 |
| A multi-step metric (DPO, inventory turnover, CAGR, a three-year average margin) | 0/7 |
| An analyst's judgement ("Is the margin profile improving?", "What drove the change?") | 7/22 |

The run found two bugs that the project's own test sets did not contain: two-digit fiscal years ("FY22") were not read as years, and long analyst questions that mention "you" and "year" got the coverage reply. Both are fixed (the 100-question retrieval test and the golden set are unchanged); the fixes turned four answers correct. Most misses are a plain "not stated" rather than an invented figure (2 of 44 answers state something the sources do not). The questions are harder than the held-out set because many ask for an analyst's calculation or opinion. The v1.1 calculations were motivated by these failures, so the third column is in-sample; their effect is measured on the separate calculation set above. With them, 13 answers changed: three became correct (F08 operating margin, F34 revenue CAGR, F39 inventory turnover after Nike's finished-goods inventory concept was added) and five went from wrong to partial, mostly because the question defines its own formula (DPO with the inventory change, a narrower quick ratio) or asks for a judgement the figure alone does not settle ("Is 3M capital-intensive?"). Judgement questions ("What drove the change?") are unaffected: they need reasoning over passages, not arithmetic. Labels: [`financebench_v11_labels.csv`](STAGE_1/eval/financebench_v11_labels.csv).

**Development history (dev set, used for tuning).**

| Measure (dev set, 95 of 100 questions) | Result |
|-------|--------|
| Correct, human labels | **92.6%** |
| Correct, LLM judge (Qwen3) | 88.4% |
| Judge–human agreement | 90.5% (Cohen's κ 0.46) |
| Faithfulness (no unsupported claim), human labels | **91.6%** |

The judge was checked blind against human labels. It is stricter on completeness but misses small unsupported additions, so human-labelled faithfulness is reported.

**Does the SQL source help?** Same model (GPT-OSS-120B), same judge, same 99 questions, only the [D1] source switched on:

| Dev set, 99 questions | SQL off | SQL on |
|---|---|---|
| Correct (LLM judge) | 87 (87.9%) | **88 (88.9%)** |
| Faithfulness (LLM judge) | 94 (94.9%) | **95 (96.0%)** |
| The 12 questions that receive [D1] | 10 correct | **11 correct** |
| Answers that got worse | | **0** |

One answer was fixed (ServiceNow 2016 revenue) and none got worse. The gain is small because only 12 dev questions are number questions and 10 of them were already right; the held-out set has 21 number and 10 comparison questions. One question (T96) is excluded from both runs because its prompt is larger than the free tier's per-minute limit (A6).

**Prompt v4 was tested and rejected.** v4 added rules against unstated effects and widened scope. On the same 99 dev questions it scored lower on both measures (correct 88 → 84, faithfulness 95 → 93; 0 answers better, 4 worse, all descriptive answers that became incomplete), so v4 was not used. The decision rule was fixed before the run.

Known issues are documented in [`STAGE_1/known_limitations.md`](STAGE_1/known_limitations.md) (retrieval R1–R23, SQL track F1–F6, answer layer A1–A10, v2 data D1–D6, analyst N1–N6).

## How to run

```bash
# 1. Ask questions interactively (model loads once)
python STAGE_1/ask.py
#   Question> Who is the CEO of Roper Technologies?
#   Question> 52 | What was Nike's net income in fiscal 2021?   # "52 |" = also check that page 52 is retrieved

# 2. Run the 100-question evaluation
python STAGE_1/retriever.py --test

# 3. Per-feature ablation on the golden set
python STAGE_1/eval_golden.py --ablation

# 4. Build the structured data (in this order)
python STAGE_1/facts_db.py build
python STAGE_1/metrics_db.py build
python STAGE_1/xbrl_db.py download     # SEC_USER_AGENT with your email in .env (SEC rule)
python STAGE_1/xbrl_db.py load
python STAGE_1/validate_xbrl.py run
python STAGE_1/financials_db.py build
python STAGE_1/sectors.py fetch && python STAGE_1/sectors.py load

# 4b. Analysis and the data audit
python STAGE_1/analysis.py sector Energy
python STAGE_1/analysis.py company Boeing
python STAGE_1/data_health.py

# 5. Start the web app and API (app at http://localhost:8000, API docs at /docs)
python -m uvicorn api:app --app-dir STAGE_1 --port 8000

# 6. Run the tests (offline: no API keys, vector store or database needed)
python -m pip install -r requirements-test.txt
python -m pytest

# 7. RAGAS on saved answers (evaluation only; resumes after rate limits)
python -m pip install -r requirements-eval.txt
#   PowerShell: $env:RAGAS_LLM="gemini:gemini-2.5-flash"
RAGAS_LLM=gemini:gemini-2.5-flash python STAGE_1/eval_ragas.py --limit 20
```

API keys go in a `.env` file at the repo root (`GROQ_API_KEY`, `GEMINI_API_KEY`), which is git-ignored.

To rebuild from PDFs, run the pipeline scripts in the order listed in the table above (`pdf_extractor.py` → … → `build_embeddings.py`). Each script reads the previous stage's folder under `STAGE_1/` and writes its own.

### Run with Docker

The image holds the code and the embedding model, run on ONNX Runtime instead of PyTorch (identical search results on the golden set, Hit@5 85.4% either way, and about 290 MB less memory: 779 MB instead of 1,066 MB); the data (search index, facts database and PDFs, about 4 GB) is mounted from your `STAGE_1` folder, and API keys come from `.env`.

```bash
docker build -t techcorp-rag .
docker run -p 7860:7860 --env-file .env -v "$PWD/STAGE_1:/data" techcorp-rag
# open http://localhost:7860
```

On Windows PowerShell use `-v "${PWD}\STAGE_1:/data"`. On a host without the data, set `DATA_REPO` to a Hugging Face dataset that holds `vector_store/`, `facts.db` and `data/pdfs/`, and the container downloads it at the first start. The public app limits each visitor to 5 model-backed questions a minute and 20 a day (`ASK_PER_MINUTE`, `ASK_PER_DAY`); cached answers, coverage questions and greetings are not counted. The `docker` workflow builds the image on every change.

### Requirements

Python 3.12. Versions are pinned to the ones the reported results were produced with.

```bash
python -m pip install -r requirements.txt
```

## Cost and rate limits

Measured on the Groq usage dashboard, not estimated from a price list:

| Item | Figure |
|---|---|
| One answer (GPT-OSS-120B, about 5,000 input tokens) | about **$0.001** |
| Largest prompt seen (about 9,000 input tokens, full 2,048-token answer budget) | about $0.003 |
| A full day of evaluation (about 200 model calls, answers plus judge) | **$0.18** at paid rates |

Most tokens are input (sources), not output: on 26 Nov the answer model used 201.7K input and 5.1K output tokens. Fewer or shorter sources would cut cost the most.

The free tier allows 8,000 tokens per minute and 200,000 per day on GPT-OSS-120B (about 45 answers a day), and the daily budget is a rolling 24-hour window, not a midnight reset. The code handles this instead of failing:

- **Minute limit:** wait for the time Groq gives, then retry.
- **Daily limit:** move to the next model in the chain (Gemini, other Groq models) and remember the exhausted one.
- **Prompt over the limit:** shrink the answer budget once; if the prompt alone is too large, report `too_large` instead of waiting.
- **Cache:** a repeated question costs nothing.
- **Evaluation:** refuses to run without an explicit model and judge, so a run never mixes models silently.

For a public deployment, the paid tier (no daily cap) with a spend limit in the Groq console bounds the monthly bill.

## Repository layout

```
STAGE_1/
├── data/pdfs/<Company>/        original 10-K PDFs
├── extracted/ cleaned/ heading_detection/ table_analysis/
├── parsed_tables/ paragraphs/ paragraphs_fixed/ hierarchy/
├── chunks/<Company>/           final chunks (JSON)
├── eval/                       test results and ablation outputs
├── logs/                       API request log (git-ignored)
├── test_questions.csv          frozen 100-question fair test
├── known_limitations.md        documented issues (R, F, A series)
├── pdf_extractor.py … chunk_builder.py     pipeline scripts
├── build_embeddings.py         FAISS index
├── retriever.py                hybrid retriever (v2.4.1, frozen)
├── eval_golden.py              evaluation + ablation
├── facts_db.py … financials_db.py   SQL track (facts, SEC XBRL, validation, serving layer)
├── sectors.py analysis.py      sectors; trends, red flags and sector scorecard
├── query_understanding.py agent.py   question → plan → tool (v2)
├── data_health.py              automatic audit of the serving data
├── add_companies.py run_new_pipeline.py   adding companies (download, batch pipeline)
├── answer.py                   answer layer (model chain, prompt, citations, cache)
├── eval_answers.py             answer evaluation with LLM judge
├── eval_ragas.py               RAGAS faithfulness and answer relevancy on saved answers
├── calc_gold.py                gold values for the calculation set, from SEC XBRL
├── calc_check.py               scores the calculation set by number
├── reranker.py                 optional cross-encoder reranker (tested, off by default)
├── api.py                      FastAPI service (answers, page images, trends, coverage)
├── pages.py                    renders a 10-K page with the cited text highlighted
├── sec_links.py                links to the filing and its SEC statement pages
├── web/                        the web app (HTML, CSS, JavaScript)
├── app.py                      Streamlit prototype
└── ask.py                      interactive questions
tests/                          offline unit and API tests (pytest)
.github/workflows/tests.yml     CI: runs the tests on every push
requirements.txt                pinned runtime dependencies
requirements-eval.txt           RAGAS (evaluation only, not in Docker)
```

## Scope note

The approved proposal referenced a Kaggle sales database for the SQL track and LangChain for orchestration. During implementation these were replaced with a facts database built from the filings' own tables and a purpose-built retriever, so that the SQL track answers questions about the actual documents and every retrieval feature can be measured in isolation. Live market APIs and user accounts are out of scope; the public app has a per-visitor rate limit instead. These changes are being finalised with the supervisor.

## About

Final year project, BS Information Technology, Emerson University Multan, supervised by Engr. Dr. Muhammad Naveed Yasir.
