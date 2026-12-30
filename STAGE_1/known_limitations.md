# Known Limitations

**Project:** TechCorp Financial Enterprise RAG: 1,100 SEC 10-K filings (110 companies × 10 fiscal years)
**Last updated:** 29 Dec 2026

**How to read this file**
- **Impact:** *Data* = a value or label is wrong or missing · *Structure* = text is intact but sits under a wrong or split heading · *Cosmetic* = display only, no effect on answers.
- **Tier** (as used in the audits): 1 = core financial statements · 2 = notes and MD&A tables · 3 = rarely queried detail.
- **Status:** Open · Deferred (known, not fixed on purpose) · Mitigated (handled at a later stage) · Resolved (kept for regression tracking) · By design.

**Top open items**
1. H2: Apple FY2021 MD&A content sits under "Item 6. [Reserved]".
2. R1: Wrong parent headings in several filings (Colgate-Palmolive, Watts Water, Parker Hannifin, Chevron, Block, Alphabet).
3. T4: Blank row labels recur across five companies (Meta, Nvidia, Rockwell Automation, Nordson, Lockheed Martin).
4. A7 / A8: Most remaining answer errors come from retrieval: a fiscal-year label that hides a filing (Kennametal) and tables or lists cut across chunks (held-out: 4 of 5 misses).
5. F1: Rockwell Automation's "operating income" in SEC XBRL is total segment operating earnings, not a GAAP line.
6. R14 / R15: Strategy-overview sentences and cover-page fields are still missed by retrieval in a few questions (retriever frozen at v2.4.1).
7. R20: 1.7% of bullet items in the PDFs never reach a chunk (table detection takes short list lines).

R4 (exact statement numbers) is now **Mitigated** by the SQL track (section 8): number questions get SEC-checked values, with 99.3% routing accuracy on a held-out set.

---

## 1. Scope of the corpus

**S1: 10-K filings only** · Status: By design
The corpus contains annual reports (Form 10-K) only: no 10-Q, 8-K or proxy statements. Part III items (executive compensation, director details) are usually "incorporated by reference" to the proxy statement, so those details are not available. Real-time data (for example today's stock price) is never in a 10-K; the answer stage must reply that it is not available.

**S2: Fiscal-year labels follow each company's own fiscal-year name** · Status: Resolved (relabeled); the limitation remains
21 files were relabeled with `fix_years.py` after `check_data.py` compared each file's label with the years inside its data: Home Depot names its fiscal year by the calendar year in which it starts (2017–2026 → 2016–2025), Workday by the year in which it ends (2016–2025 → 2017–2026), and one Southwest file (2026 → 2025). Originals are in `STAGE_1/chunks_backup_yearfix/`; the change log is `STAGE_1/eval/year_fixes.json`.
Ranges: most companies FY2016–2025; Dell, Donaldson, Intuit, Kennametal, Microsoft, Nike, Nvidia, Parker Hannifin, Salesforce, Walmart and Workday FY2017–2026. The same label is not the same calendar period across companies (for example, Walmart FY2026 ends on 31 Jan 2026). "Latest" means the newest fiscal year available for that company. The year-detection heuristic (column years in the tables plus "fiscal YYYY" mentions, with exceptions for start-year naming and programme names such as "Fiscal 2020 Restructuring") should be re-checked when new companies are added.

**S3: Company names are stored as they appear in the source files** · Status: Mitigated
Stored names include typos and mixed styles ("Rockwell Auomation", "KImberly_Clark", "WATTS WATER TECHNOLOGIES", "Google" for Alphabet, "META", "SalesForce"). The retriever maps tickers and alternate names (`EXTRA_ALIASES`) and shows clean names in results (`DISPLAY_NAMES`). A future rebuild should normalise the stored names.

---

## 2. PDF extraction and cleaning

**E1: Page numbers are physical PDF pages, not printed page numbers** · Status: By design
Printed footers (for example "Apple Inc. | Page 43") drift from the physical page because of how EDGAR HTML is converted to PDF, so printed numbers are ignored. "Page 61" in the metadata always means page 61 of the trimmed PDF file, which is the page the viewer opens when a citation is clicked. A citation can therefore differ from the number printed on the page.

**E2: URLs are removed** · Impact: Data (minor) · Status: Deferred
The cleaner removes URLs at the end of the document and inside paragraphs. Questions such as "What is Apple's investor-relations website?" cannot be answered. Such questions are rare.

**E3: Repeating page-header captions (Costco, Item 7)** · Impact: Cosmetic · Tier 2/3 · Status: Open
Captions such as "(In millions ...) (Continued)" remain as small paragraph clutter. Root cause in `paragraph_parser.py`; pending raw JSON verification.

---

## 3. Heading detection and hierarchy

**H1: Heading detection is visual (font-based), not semantic** · Impact: Structure · Status: Accepted
In narrative sections, sub-topics styled like body text or like their siblings are not detected as headings (Apple FY2016 Item 1: "iOS", "macOS", "Services"); their text is absorbed into the nearest parent heading. No data loss. Audit: 13 level-4 heading clusters in Apple FY2016; only 1 ("Products", p. 5) affected.

**H2: Apple FY2021, Item 7 (MD&A) heading not detected** · Impact: Structure · Tier 1/2 · Status: Open
In FY2016 Item 7 had 25 children. In FY2021 the Item 7 heading was not detected and the MD&A content (products, segments, iPhone sales ...) sits under "Item 6. [Reserved]" (9 children), probably because of different line wrapping or spacing in that PDF. These chunks carry "Item 6. [Reserved]" as their section, which is misleading in citations and for questions such as "What does Apple's MD&A say ...".

**H3: Oversized sub-headings flatten the tree (Intel FY2025, Palo Alto Networks FY2025)** · Impact: Structure · Status: Open (observing)
Newer 10-K styling uses large fonts for sub-headings, which become level-1 nodes (for example Item 8 → Notes, Audit Report → Critical Audit Matters). Direct questions are unaffected; requests for a whole subtree (all children of Item 8) may return partial results. A layout-aware rule will be added after more samples, to avoid over-segmentation.

**H4: Titles split across nodes or left blank** · Impact: Cosmetic / Structure · Status: Deferred
- Ametek FY2016: titles of Items 1, 1A, 2, 3 and 5 wrap into a separate child node (formerly #35).
- eBay FY2016: titles of Items 5, 7, 9, 12 and 13 wrap into separate child nodes (no item-title continuation logic).
- Kimberly-Clark FY2016 and FY2025: the ITEM 8 node has a blank title (title continuation not merged); it still works as the parent.
- Nike FY2025: the Shareholders' Equity statement title is cut to "CONSOLIDATED STATEMENTS OF" (the title wraps over more than two lines); data intact.
- Meta FY2025: a two-column Critical Audit Matter title splits into "Description of the" / "Matter" (two empty nodes).
- PayPal FY2025: the Item 16 exhibit-listing sentence splits into two small headings ("Consolidated Statements of Income (Loss), (iii) the Consolidated" / "... Stockholders' Equity, (v) the"); boilerplate only.

**H5: Captions and dividers promoted to child headings** · Impact: Cosmetic / Structure · Status: Deferred
- Emerson FY2016 and FY2025: "EMERSON ELECTRIC CO. & SUBSIDIARIES" becomes a child heading under all five core statements (same pattern as Union Pacific).
- Union Pacific FY2025: "Millions, except share and per share amounts ..." under the Balance Sheet; "Union Pacific Corporation and Subsidiary Companies" under the Cash Flow statement.
- Rockwell Automation FY2016 and FY2025: the "Liabilities and Shareowners' Equity" divider forms its own empty node, so the Balance Sheet is split across two sibling nodes; values are complete (Total Assets = Total Liabilities + Equity in both years) (formerly #31).

The retriever's statement detector checks the parent heading when the last heading is such a caption, so these statements are still recognised.

**H6: Spurious or merged nodes** · Impact: Cosmetic · Status: Deferred
- Intuit: stock-performance chart legends ("S&P 500", "S&P 500 Information Technology Index") create empty heading nodes.
- PayPal FY2016: the signature blocks of two directors (Wences Casares, John J. Donahoe) sit under one concatenated heading.

**H7: Emerson "ITEM 6 [RESERVED]" not matched as an Item marker** · Impact: None (the section is empty) · Status: Deferred
The bracketed format without trailing punctuation bypasses the `is_top_level_marker` regex.

**H8: Wrong parent headings found during the retrieval evaluation** · Status: Open
See R1 (Colgate-Palmolive, Watts Water, Block, Alphabet, Parker Hannifin, Chevron) and R3 (Caterpillar FY2016 cash-flow statement).

**H9: Resolved (kept for regression tracking)**
- AMD FY2025: a cash-flow statement repeated over page breaks without "(Continued)" created duplicate sibling nodes; fixed with node-reopening logic in `hierarchy_builder.py`.
- Rockwell Automation FY2016: the Item 5 heading was not recognised (its title exceeded a length threshold); fixed, and Items 4A / 5 / 6 now nest correctly.

---

## 4. Table analysis and parsing

**T1: Only year headers are auto-detected** · Status: Accepted for the MVP
Headers such as 2016 / 2015 / 2014 are matched automatically. Tables with other headers (Q1 / Q2 / Q3, Domestic vs International) use the `_parse_without_header()` fallback.

**T2: Batch scope, multi-level headers deferred** · Status: Deferred (future work)
The table batch was chosen for comparable structure (single-level year headers). Non-standard multi-level headers and narrative-embedded tables (for example insurance-style Insured / ASC / Total breakdowns) are future work.

**T3: Minor parsing gaps** · Impact: Cosmetic / Data (isolated) · Status: Deferred
- Segment tables: explicit "% change" columns are not extracted (they can be derived from the year values).
- Some rows with parenthesised values ("(228)") show a missing value (isolated cases).
- Wide text-label headers occasionally split into two redundant columns (data correct).
- Multi-line date-header fragments occasionally form an empty table object (harmless).
- Adjacent non-numeric lines (for example share-class details) may merge into one label when neither has a value (text intact).

**T4: Blank row labels (recurring)** · Impact: Data (label only) · Tier 1 · Status: Open, fix recommended
Values are correct but the row label is empty in:
- Meta FY2025 and Nvidia: the first data row after the "Columns:" line (for example "Revenue", "Net income").
- Rockwell Automation FY2016 and FY2025: two subtotal rows per year (Statement of Operations and Comprehensive Income) (formerly #32).
- Nordson FY2016 and FY2025: Balance Sheet "Total assets" and "Total liabilities and shareholders' equity".
- Lockheed Martin FY2025: one Comprehensive Income line (177 / -65 / 58).

The Meta audit said to wait for a third occurrence before fixing. It has now appeared in five companies, so a systematic fix in the table parser is recommended.

**T5: Adjacent small tables merge (Alphabet FY2025, note "Leases")** · Impact: Data · Tier 2 · Status: Deferred (low priority)
The lease-term and discount-rate tables merge: row values attach to the other table's labels, and one title swaps with a nearby caption. Cause: `table_parser` region splitting when two small tables sit close together on one page. The rest of the Tier-2 audit is clean.

**T6: Year inside row labels (Amazon, Note 8 RSU / stock-award activity)** · Impact: Data · Tier 3 · Status: Deferred
Row labels such as "Outstanding as of January 1, 2023" contain a standalone year, so the table (really Units / Fair Value) is read as a year-comparison table; values are garbled or incomplete.

**T7: Caption rows inside tables** · Impact: Cosmetic · Status: Deferred
- Nvidia: "(In millions)" leaks into the middle of 3 of 41 raw-fallback tables (Segment Info year blocks, Leases schedule, valuation-allowance rollforward); values traceable.
- eBay FY2025: "(In millions, except par value)" becomes an empty-label row at the top of the five core statements.
- Chevron FY2025: a footnote marker creates a spurious "1" column header in the Stockholders' Equity table.
- Nordson FY2016: the page-footer row "Nordson Corporation, 36" appears inside the Balance Sheet.
- Chipotle (MD&A, "Provision for Income Taxes"): one garbage caption row; values correct.

**T8: Header or first row absorbed incorrectly** · Impact: Data · Status: Deferred
- Chipotle (Note 6, "Income Taxes Paid"): the intro sentence becomes a column name; 2024 / 2023 data look incomplete (2025 values correct). Tier 3.
- Walmart FY2026 (Note 8, effective tax rate reconciliation, FY2026 sub-table): the first row "U.S. statutory tax rate" is swept into the column header ($6,188M / 21.0% appear in the column name, not in the row). Tier 2.
- Netflix (Stockholders' Equity): the group title "Common Stock and Additional Paid-in Capital" sits 24.8 pt away, beyond the 20 pt x-clustering tolerance, so "Amount" becomes a standalone column and the Treasury Stock value falls under it; share counts are correct. Tier 1, one table. Not fixed: changing the tolerance risks regressions in other companies.
- Parker Hannifin FY2021 Balance Sheet: see R2.

**T9: Text-only tables become paragraphs (Meta FY2025)** · Impact: Cosmetic · Tier 3 · Status: Deferred
Tables without numbers (for example "Useful Life: Five to 5.5 years") become bullet paragraphs; the text is present.

**T10: Table title uses the nearest heading** · Impact: Cosmetic · Status: Mitigated
Each table chunk starts with "The following table shows X data for ...", where X is the nearest heading. When that heading is a cover line, address or caption, the title is misleading (for example "44,202,147 shares" for Franklin Electric, "Pittsburgh, Pennsylvania" for Kennametal, "16430 North Scottsdale Road ..." for Carlisle, "(In thousands, except per share amounts)" for Woodward FY2016). The retriever's statement detector checks the parent heading in these cases.

**T11: Resolved (kept for regression tracking)**
Roper Technologies FY2016: (1) the Stockholders' Equity table was attached to the preceding Comprehensive Income statement (a company-name caption was swept into the table boundary); fixed, and its 33 rows were verified against the Balance Sheet. (2) The Balance Sheet "Total Assets" and "Total Liabilities and Stockholders' Equity" values were missing (both years' values fused into one string); fixed.

---

## 5. Chunk filtering (junk policy)

**C1: Exhibit lists and boilerplate are not embedded** · Status: By design
5,717 chunks are left out of the index: exhibit lists (4,886) and empty boilerplate lines such as "See accompanying notes" (831). Signatures, powers of attorney and short chunks are kept, because they contain names and some real figures. Questions about which documents were filed as exhibits cannot be answered. `build_embeddings.py --keep-junk` puts them back.

**C2: Navigation clutter is excluded at query time** · Status: By design (switchable)
2,176 of 240,919 vectors (tables of contents, page-number lists, exhibit-list leftovers, XBRL / Exhibit 101 lists) are excluded from search by the retriever's clutter rule (`FEATURES["clutter"]`).

---

## 6. Embeddings and retrieval

**M1: Small embedding model, no reranker** · Status: Deferred (bge-large); reranker tested and rejected
BAAI/bge-small-en-v1.5 (384 dimensions) was chosen to fit a CPU-only laptop (8 GB RAM; a full build takes about 9–10 hours). Larger models score higher on public retrieval benchmarks (MTEB retrieval average: small 51.68, base 53.25, large 54.29). A bge-large build on a GPU (Google Colab) is still deferred.

Reranker (7 Dec 2026): a MiniLM cross-encoder trained on MS MARCO (`reranker.py`, ONNX Runtime) reordered the top 30 candidates. Rule fixed before the run: keep it only if golden Hit@5 rises by 3 points or more.

| Golden set, 48 in-scope | Hit@1 | Hit@5 | Hit@10 | Time (56 questions) |
|---|---|---|---|---|
| No reranker (v2.4.1) | 62.5% | **85.4%** | 93.8% | 7 s |
| `RERANK=all` | 37.5% | 70.8% | 87.5% | 169 s |
| `RERANK=text` (questions without a statement line item) | 45.8% | 68.8% | 87.5% | 113 s |

Text questions fell from 100% to 50% Hit@5 and "latest" questions from 100% to 40%. The model was trained on short web passages, not 10-K tables, and reordering the candidates removed the retriever's own signals: asked for Dell's employee count, it ranked the 2021, 2022 and 2024 filings above the newest one. The reranker stays off (`RERANK` unset); the code is kept so the experiment can be repeated, for example with a finance-tuned model.

**M2: Stage 2 (Apple-only) findings, kept as history** · Status: Superseded / Mitigated
The first retriever, tested on Apple only (24 queries), reached Recall@3 ≈ 95% (21/22) but Precision@1 ≈ 54% (13/24). Issues found:
- "cash and cash equivalents 2022" and "net income 2019" did not return the figure;
- "latest R&D spending" returned product announcements;
- "current stock price" returned balance-sheet data with a high score (0.755);
- an out-of-scope Tesla question scored 0.657–0.668, inside the range of real Apple answers (dividend 0.670, executive officers 0.609), so a score threshold alone cannot reject out-of-scope questions.

Lesson: with one company, semantic similarity alone works; with 50 companies, company and year filtering must happen before ranking. Since then the retriever has added company/year filters, statement routing for line items (`stmt`), recency handling and the company guard (R7), and the v2 evaluation below replaces these numbers. These exact Apple queries were not re-run. In Stage 2, tables sometimes over-ranked for conceptual questions; in v2 this was not a major issue (Hit@5: section 97.3%, natural 95.6%). A reranker was tested in Dec 2026 and rejected (M1).

### Retrieval stage: retriever v2.2, evaluated 21 Oct 2026

Hybrid FAISS + BM25 with Reciprocal Rank Fusion, BAAI/bge-small-en-v1.5. Two evaluation sets:

- **Eval set v2** (450 auto-generated questions: 180 table line items, 112 section topics, 54 risk factors, 68 natural-language topics, 36 out-of-scope). The questions are generated from the chunks, so their wording overlaps the source text.
- **Golden dev set v1.1** (56 questions: 50 drafted by Claude from verified chunk text and reviewed by Hifza, 6 written by Hifza; 48 in-scope, 8 out-of-scope). Phrased like real users (synonyms, tickers, lowercase, a typo, Roman Urdu, "currently", comparisons). Five answers were checked by hand against the PDFs (5/5 correct). File: `STAGE_1/golden_questions.csv`, scored with `eval_golden.py`.

| | v2.1 | v2.2 (all fixes on) |
|---|---|---|
| Golden, Hit@5 (exact answer in top 5) | 58.3% | **85.4%** |
| Golden, Hit@5 counting rounded amounts ("$3.1 billion" for 3,131) | 66.7% | 89.6% |
| Golden, Hit@10 | 72.9% | 93.8% |
| Golden, out-of-scope rejected | 5/8 | 7/8 |
| Golden, paragraph-based answers (24) | about 70% | **23/24 (95.8%)** |
| Golden, table-based answers (24) | 12/24 (50.0%) | 18/24 (75.0%); 20/24 counting rounded amounts |
| Eval set v2, Hit@5 | 97.1% | 96.6% |
| Eval set v2, Hit@10 | 98.3% | 99.3% |
| Eval set v2, out-of-scope rejected | 36/36 | 36/36 |

v2.2 on eval set v2 in detail: Hit@1 87.0%, Hit@5 96.6%, Hit@10 99.3%, MRR 0.916 (table 96.7%, section 95.5%, risk 100%, natural 95.6%); without risk factors Hit@5 96.1%. "Paragraph-based" and "table-based" refer to where the answer is printed in the filing. The v2.1 golden figures come from the first run, before the G28 answer-key fix; with that fix v2.1 would be one question (about 2 points) higher.

**Ablation (each new fix added alone to v2.1; difference in Hit@5 points):**

| Fix | What it does | Golden | Eval v2 |
|---|---|---|---|
| `synonyms` | user words added to the keyword query (headcount → employees, bottom line → net income, audit firm → auditor and Big Four names) | +10.4 | 0.0 |
| `expand` | each result also carries the previous and next chunk of the same section | +10.4 | +0.2 |
| `fresh` | no year in the question → extra vote for the 3 best chunks of the newest 10-K | +4.2 | −0.5 |
| `stem` | keyword search matches word forms (employ, employed, employees, employment) | +4.2 | −0.7 |
| `recency` | "currently", "now", "today", "nowadays" mean the newest filing | +2.1 | 0.0 (one more out-of-scope answered; fixed by `oos2`) |
| `names` | typo-tolerant company names (Wallmart → Walmart) and full legal names ("Dell Technologies") | +2.1 | 0.0 |
| `diverse` | two companies or two years → results alternate between them | +2.1 | 0.0 |
| `oos2` | list of well-known non-indexed companies (any case) and the confidence gate also for no-company questions that contain a year | out-of-scope 5 → 7 of 8 | 0.0 |
| all together | | **+25.0** | −0.5 |

With all fixes on, eval set v2 loses two section-topic questions (97.3% → 95.5%); the same loss appears with `stem` alone. The golden ablation was run before one answer-key row (G28) was repaired, so G28 counted as a miss in every variant; the per-fix differences are unaffected and the final run above includes the repair. No fix lowered both sets, so all eight stay on. Every fix can be switched off in `FEATURES` and measured with `eval_golden.py --ablation` and `eval_retriever.py --ablation`.

**Caution:** the v2.2 fixes were designed by studying the golden dev set's failures, so 85.4% is an optimistic number for that set. A separate, frozen test set (paragraph-focused, partly written by people who did not build the retriever) is planned for the final figure. The flat result on eval set v2 shows that the fixes did not damage general behaviour; that set is saturated and cannot show vocabulary gains.

**R1: Heading hierarchy errors (affect citations more than retrieval)**
Some filings attach sections to the wrong parent heading. Examples:
- Colgate-Palmolive and Watts Water notes appear under "ITEM 16. FORM 10-K SUMMARY".
- The forward-looking statements at the start of some filings (Block, Alphabet) also appear under Item 16.
- Parker Hannifin MD&A sub-sections appear under "CONSOLIDATED STATEMENT OF INCOME".
- Some Chevron note titles are merged into the first line of the chunk text ("Operating Segments and Geographic Data Although each ...").
- One Alphabet FY2018 path joins two headings with "|".

The content is usually still retrieved, but the section name shown in a citation can be wrong, and section-based evaluation underestimates accuracy for these companies. Fixing this means re-running hierarchy_builder → chunk_builder and re-embedding only the affected files.

**R2: Broken table header (Parker Hannifin FY2021 balance sheet)**
The header row merged with the first data row ("Columns: 2021 733,117, 2020* 685,514"). The values are still in the chunk, but the column labels are wrong. Tables with such headers are excluded from evaluation answers.

**R3: Caterpillar FY2016 cash-flow statement under the wrong parent**
The statement is nested under "Consolidated Financial Position > See accompanying notes ...", so the statement detector does not recognise it as a cash-flow statement.

**R4: Exact statement numbers and comparisons still miss the primary statement** · Status: Mitigated (SQL track, section 8)
On eval set v2, about 4 of 180 table questions (for example Walmart FY2026 cost of sales, Dell FY2020 total net revenue, Woodward FY2021 depreciation and amortization, Nike FY2017 long-term debt). On the golden dev set, 6 of 24 table-based questions: "AMD's bottom line" (income statement only at #10), Dell FY2026 total net revenue (not in the top 10), and two-number comparisons (Woodward net earnings FY2024 vs FY2025 at #9; AMD vs Microsoft R&D, where Microsoft's figure is only in the income statement at #9). The statement vote helps only when the statement table also ranks reasonably in the dense or BM25 list. Not tuned further, to avoid overfitting the evaluation sets; exact line items and calculations are planned to come from the structured SQL track.

**R5: Rounded amounts in text vs exact amounts in tables** · Status: Mitigated in evaluation
MD&A and notes often state rounded values ("$4.35 billion", "We paid dividends totaling $3.1 billion") while the statements give exact values (4,349; 3,131). The strict score counts only exact matches; `eval_golden.py` also reports a second score that accepts the rounded form (golden v2.2: 85.4% strict, 89.6% with rounded amounts). The answer step should prefer the exact statement figure and say when a number is rounded.

**R6: Same line item, different amounts**
Some items are reported with a different scope in different statements, for example Home Depot depreciation and amortization in the income statement vs the cash-flow statement. Answers should state which statement a number comes from.

**R7: Out-of-scope questions** · Status: Mitigated (v2.2)
The guard catches a non-indexed company when it is the capitalised subject of the question ("What risks does Samsung face?", "Toyota's revenue"). Since v2.2, `oos2` also catches about 130 well-known non-indexed companies in any case ("how much revenue did samsung make in 2024", "what does uber say about its competitors"), applies this list only when no indexed company is named ("Does Boeing compete with Airbus?" still answers), and applies the dense-score confidence gate (0.58) to every question without an indexed company, even when it contains a year. Remaining gaps:
- An off-topic question with a year whose wording resembles business text still passes the gate ("Who won the FIFA World Cup in 2022?" returns Nike's competition section). The answer step must refuse when the retrieved text does not contain the answer.
- The company list is finite; an unknown company written in lowercase and not on the list falls back to the confidence gate.

**R8: Evaluation set limitations**
Eval set v2 is generated from the chunks themselves, so its wording overlaps the source text and it is easier than real user questions; risk-factor questions copy the heading and are reported separately. Known generator issues to fix in v3:
- duplicate question text when no year is given (Colgate-Palmolive derivatives);
- headings that repeat across a filing (Caterpillar "Machinery, Energy & Transportation");
- depreciation and amortization taken from either the income statement or the cash-flow statement;
- a natural-topic answer matched through a risk-factor sentence (Block "repurchase the Notes" for a share-buyback question).

The golden dev set is small (48 in-scope questions, so one question ≈ 2 percentage points), its answers come mostly from FY2016/FY2025-26 filings, and it was used to design v2.2 (see the caution above). Answer-key fixes are documented in git: v1.1 accepts other wordings of "200 countries and territories" (G28). A frozen 100-question test set and a hand-written held-out set followed (sections 6 and 9); RAGAS on the held-out answers is in section 9.

**R9: Query-time rules are pattern-based**
The clutter, statement and unknown-company rules are regular expressions designed on these 500 filings (2,176 of 240,919 vectors flagged as tables of contents or exhibit lists, 6,196 as primary-statement windows; flagged chunks reviewed on a 75-file sample). v2.2 adds more hand-made lists: 24 synonym rules, a small suffix stemmer, about 130 non-indexed company names, and fuzzy-name thresholds (similarity 0.85, or 0.80 for words that never occur in the corpus). Unusual layouts, new companies or new user vocabulary may need rule updates. Every rule can be switched off in `FEATURES` and measured with both ablation scripts.

**R10: Comparisons across two filings can miss one side** · Status: Open
`diverse` alternates results between the two requested companies or years, but one side can still rank low: "How did Costco's warehouse count change between fiscal 2024 and 2025?" finds both counts only by #8. Plan: give the answer step 8–10 results for comparison questions.

**R11: Questions without a year lean towards the newest filing** · Status: By design
`fresh` gives the three best chunks of the newest 10-K an extra vote, because "How many employees does Dell have?" asks for today's number. For history-type questions without a year, an older answer can be pushed down: measured alone on eval set v2, `fresh` moved two natural-topic questions out of the top 5 (−0.5 Hit@5). With all fixes on, natural-topic Hit@5 is unchanged (95.6%).

**R12: Results carry neighbouring chunks** · Status: By design
With `expand`, each result includes the previous and next chunk of the same section (at most 3,200 characters), and its page numbers include the neighbours' pages. This gives the answer step complete sentences across chunk boundaries but makes the context longer. Hit scores are computed on this expanded text, which is what the answer step receives.

**R13: Typo tolerance is limited** · Status: Known
Fuzzy company matching only covers names of five or more letters (a typo in "Nike" or "Dell" is not corrected), and a rare real word that is very close to a company name could be read as that company. Since v2.3, `typo` repairs other query words (see R17).

### Retrieval stage: retriever v2.3 and the 100-question fair test (21-23 Oct 2026)

**Test set t100** (`STAGE_1/test_questions.csv`): 100 questions, 2 per company across all 50 companies, one 10-K each (fiscal 2016-2025). Topics and question styles were fixed by rotation before each PDF was read (13 paragraph topics, 12 fact topics; normal, casual, light typo, Roman Urdu, ticker, how/why, no year). Gold answers are exact PDF phrases or numbers with their page. Hifza picked the files; Claude wrote the questions from the PDFs; the set was committed to git before the first run. Three out-of-scope questions run alongside.

| | Run #1: v2.2 (unbiased) | Run #2: v2.3 (same questions) |
|---|---|---|
| t100 Hit@1 | 52/100 | 56/100 |
| t100 Hit@5 (gold text in top 5, right company and year) | **80/100** | **90/100** |
| t100 MRR@5 | 0.63 | 0.70 |
| t100 out-of-scope rejected | 3/3 | 3/3 |
| Golden dev set Hit@5 (regression check) | 85.4% | 85.4% |
| Golden dev set out-of-scope rejected | 7/8 | 7/8 |

Gain of each v2.3 feature alone on t100 Hit@5: `intent` +5, `typo` +3, `tickers` +2, `words` +1, `roman` 0. v2.3 fixed 11 questions and lost 1 (T17). In run #1, 98 of 100 top results already had the right company (misses: "nike" in lower case, ticker "PH").

**Caution:** v2.3 was designed from run #1's misses, so 90/100 is in-sample; run #1 (80/100) is the unbiased figure. An unbiased v2.3 figure needs a fresh, frozen set. Hifza's human check of run #1 (review page) is in progress. Files: `retriever_test_results_run1.json`, `STAGE_1/eval/t100/golden_ablation.txt`.

**R14: Strategy and overview questions can miss the key sentence** · Status: Open
T07 AMD and T45 Intel (answer in the MD&A overview) and T59 Netflix and T34 eBay (one sentence in Item 1) still miss after `intent`. The right filing is found; the sentence is not lifted into the top 5.

**R15: Cover-page fields can be lost** · Impact: Data · Status: Open
Carlisle FY2024: the cover chunk keeps "(State or other jurisdiction of incorporation)" but not the word "Delaware", so the state of incorporation cannot be answered from the index (T18).

**R16: Latest-year lookups for facts on table pages** · Status: Open
"Where is Xylem headquartered?" (no year) returns the 2021 properties page; the 2025 cover address is not ranked (T100).

**R17: Typo repair can change ranking** · Status: Known
`typo` replaces unknown words with close, frequent words (proft -> profit). It fixed 3 questions but also moved T17 (Carlisle segments, "busness" -> "business") from rank 4 to outside the top 5.

**R18: Roman Urdu support is a word list** · Status: Known
`roman` maps common words (banati, bechti, kab bani, nuqsan ...). Questions phrased mostly in Roman Urdu still depend on their English words (T55 Meta still misses); the embedding model is English-only.

**R19: Some chunks start mid-word** · Impact: Cosmetic, minor for keyword search · Status: Open
Example: "ct offerings in nine key categories" (Nike FY2017), most likely where a long text was split by characters. The first word of such a chunk is lost to keyword search.

**R20: Bullet items missing from chunks** · Impact: Data · Status: Open
`check_data.py --bullets`: 697 of 40,027 bullet items (1.7%) in the PDFs appear in no chunk. Cause: rescue passes 3 and 4 in `table_analyzer.py` take short list lines as table candidates, and `paragraph_parser.py` skips table lines. Planned: a bullet guard plus returning unused candidate lines to paragraphs.

### Retrieval stage: v2.4 and v2.4.1 (Nov 2026), then frozen

**R21: Section-title questions returned cross-references instead of the section** · Status: Resolved (v2.4)
Found by the supervisor in the 12 Nov demo: "Amazon 2022, page 26, Item 7" returned chunks that only mention Item 7 instead of the section's first page. v2.4 adds a `heading` feature (section title and Item number matched against a heading index). The 100-question test stayed at 90/100 with identical ranking.

**R22: Some operating-expense tables lose their numbers** · Impact: Data · Status: Open
The header "Amount | Amount" is kept but the values are dropped, for example Palo Alto Networks FY2025 R&D table (p. 52). The answer layer correctly reports the figure as not stated; for the 12 core metrics the SQL track supplies the value from SEC XBRL.

**R23: A year followed by a comma was ignored** · Status: Resolved (v2.4.1)
The year pattern rejected any year followed by a comma (to skip numbers such as 2,020,000), so "in 2020, Kennametal" and "in 2023, according to" lost their year filter. Found by the SQL test set (7 of 150 failures). It affected 2 of the 100 test questions (T57, T88) and 1 golden question; all three still rank the answer at #1. The 100-question test is unchanged at 90/100.

**Retrieval freeze (26 Nov 2026).** With top-20 results on the 100 questions: answer at #1 for 58, #2-5 for 32, #6-20 for 3 (T17, T42, T45), not in the top 20 for 7 (T07, T18, T34, T44, T55, T59, T100). The 7 misses are cover-page fields (R15, R16) and broad strategy or overview questions (R14). After five tuned versions, further changes would be fitted to the same 100 questions, so the retriever is frozen at v2.4.1 and its unbiased figure comes from the held-out set (section 9).

---

## 7. QA tools

**Q1: `qa_check.py` false alarms** · Status: Known
The check flags Kennametal Item 1A and Franklin Electric Item 3. These are known false alarms, not data problems.

---

## 8. SQL track (structured financial data)

**Layers.** Raw: every PDF table cell (1,004,264 facts). External: SEC XBRL company facts for all 50 companies (1,303,114 facts). Curated: 12 metrics per filing with cross-year and balance checks. Serving (`financials`): one final value per company, fiscal year and metric (5,389 values, 98.9% backed by SEC XBRL), the standard XBRL concept per metric, PDF page citation when the PDF value equals it, and the prior-year value from the same filing for restatement-aware changes.

| Check | Result |
|---|---|
| PDF-extracted metrics vs SEC XBRL | 4,250 / 4,339 = 97.9% |
| Serving values checked by hand against the PDFs (60, weighted to risky groups) | 55/60 at audit; 59/60 after two fixes |
| Routing on a fresh held-out set (150 number questions) | 149/150 = 99.3% (95% CI 96.3-99.9) |
| Non-number questions given structured data by mistake | 0/50 |

Bugs found and fixed on the way: year followed by a comma (R23); one standard concept per metric (Kimberly-Clark net income incl. noncontrolling interest, Walmart net sales vs total revenue); next year's filing taken for a missing year (Dell FY2019); 52/53-week years ending in early January (Franklin Electric FY2015 read as 2016); changes computed across a restatement (Boeing 2017-2018 total assets, +27% vs +4.4%). The first test set (95.3%) was used to find the comma bug, so a fresh set (test2) gives the reported figure.

**F1: Operating income tagged on segment earnings** · Impact: Data · Status: Open
Rockwell Automation has no GAAP operating income line; its XBRL `OperatingIncomeLoss` is total segment operating earnings (FY2023: 1,929.8). The value is served as operating income. Company-specific; not fixed to avoid a one-off rule.

**F2: Fiscal-year label differs from the company's own name** · Status: Known
In the SQL track, fiscal year = the calendar year in which the period ends. Home Depot calls the year ending in January 2024 "fiscal 2023"; the SQL track labels it FY2024, while the PDF chunks follow the company's own label (S2), so the two tracks can differ by one year for Home Depot. A question using the company's own label can get a one-year-off structured value.

**F3: Revenue includes other income for some companies** · Status: By design
The standard concept `Revenues` is total revenues. For Chevron this includes income from equity affiliates and other income (FY2025: 189,031 vs sales and other operating revenues 184,432).

**F4: Per-share values across a stock split are not adjusted** · Status: Known
Each year's EPS is as originally reported. Chipotle's 50-for-1 split in 2024 makes FY2020 EPS (12.52) and FY2025 EPS (1.14) not comparable; the answer does not mention the split.

**F5: "cash from <year>" read as cash from operations** · Status: Open
"List WTS's cash from 2018 through 2021" got no structured data because "cash from" matches the operating-cash-flow phrase list (the one miss on test2).

**F7: Calculations use one standard definition** · Status: Known (v1.1, 9 Dec 2026)
Since v1.1, [D1] computes analyst metrics in Python from seven extra lines taken from SEC XBRL only (cost of revenue, inventory, receivables, payables, current assets and liabilities, depreciation; 3,178 values, none from the PDF curated layer and none hand-checked against the PDFs): working capital, current and quick ratio, inventory turnover, days inventory / payables / sales outstanding (average of the opening and closing balance in the same 10-K), EBITDA and EBITDA margin, free-cash-flow conversion, capital expenditure as a share of revenue, gross margin without a gross-profit line, and multi-year averages and CAGR. Each line names its formula. On 20 calculation questions written before the code (`eval/calc_questions.csv`) the answer states the gold figure in 2/20 before and 20/20 after. Limits:
- One definition per metric. A question that defines its own (FinanceBench: DPO with the change in inventory added to COGS; a quick ratio of cash, investments and receivables only) gets a different figure (Amazon FY2017 DPO 97.7 vs 93.86; AMD FY2022 quick ratio 1.77 vs 1.57). See ISSUES I18.
- EBITDA is operating income plus depreciation and amortization as tagged; company "adjusted EBITDA" figures differ (Union Pacific's own 2021 figure is higher than the 11.55 billion computed here).
- Averages and CAGR use each year's value as originally reported, so a later restatement is not applied (Emerson FY2022 revenue includes the later-discontinued Climate Technologies business).
- A company that tags a line with an unusual concept has no value until the concept is added: Nike's inventory is tagged `InventoryFinishedGoodsNetOfReserves` and was missing until FinanceBench F39 showed it; inventory is missing for some service companies that hold none.
- The extra lines are used only inside calculations, so descriptive questions about inventory or payables get no structured data (SQL dev: 49/49 non-number questions without [D1]).

**F6: Gaps** · Status: Known
Chevron FY2019 revenue has no value (absent from both the PDF curated layer and SEC data for that filing). 8 PDF-only values far from the company's SEC values are flagged `pdf_suspect` and never served.

---

## 9. Answer layer (LLM)

**Setup.** Retriever top 5 (8 for comparisons) plus, for number questions, one structured source [D1]; GPT-OSS-120B on Groq (free tier) with Gemini and other Groq models as fallback; grounded prompt with citations; refusal when retrieval finds no matching company or year.

**Held-out set, first run (29 Nov, prompt v3).** 60 questions written by hand from random 10-K pages (29 text, 21 number, 10 comparisons; easy 17, medium 31, hard 12), run once with the final setup (prompt v3, SQL source on) and labelled by hand.

| Held-out set: 60 questions written by hand, never used for tuning | Result |
|---|---|
| **Correct, human labels** | **55/60 = 91.7%** (95% CI 81.9–96.4) |
| **Faithfulness (no unsupported claim), human labels** | **59/60 = 98.3%** |
| Two-company comparisons | 10/10 |
| Number questions | 19/21 (90.5%) |
| Text questions | 26/29 (89.7%) |
| Easy / medium / hard | 16/17 · 27/31 · 12/12 |
| Judge–human agreement | 48/52 = 92.3% (Cohen's κ 0.47) |

Misses: H14 and H24 wrong; H05, H20 and H34 partial. H14, H20, H24 and H34 come from retrieval or chunking (A7, A8, A9); H05 from generation. Only H34 contains an unsupported claim. Labels are by one annotator (the system's author), who accepted wording differences when the meaning matched the gold answer; a second annotator on a sample is planned.

**Confirmation run with prompt v5 and RAGAS (6–7 Dec).** The same 60 questions were run with the final prompt v5 and labelled by hand, then scored with RAGAS (`eval_ragas.py`, ragas 0.4.4; evaluator Gemini 2.5 Flash, a different company's model than the answer model; local bge-small embeddings for relevancy; H24 left out, no sources).

| Held-out, prompt v5 | Result |
|---|---|
| **Correct, human labels (after the RAGAS review)** | **53/60 = 88.3%** (95% CI 77.8–94.2); partial 3 (H05, H15, H38), wrong 4 (H14, H20, H24, H59) |
| **RAGAS faithfulness** (mean per answer) | **97.9%**; 238 of 245 statements supported; 55/59 answers fully supported |
| **RAGAS answer relevancy** | **88.1%** (English 90.1%, Roman Urdu 82.1% after translation by the evaluator) |

RAGAS flagged 4 answers and all 4 were real errors on review: H59 (FY2017 Parker Hannifin capex given as FY2018, I12), H15 (VMware's $11.5 billion total payout stated as the amount Dell received; Dell received $9.3 billion), H38 (the impairment's cause in the wrong order) and H07 ("day-to-day" added to "certain oversight responsibilities"). H15 and H38 had been labelled correct by hand and were relabelled partial, so the v5 figure fell from 55/60 to 53/60; the v3 labels were not reviewed this way. H14 and H20 get relevancy 0 because the answer is "not stated" (both labelled wrong). Relevancy is a cosine similarity between the question and questions generated from the answer, so correct answers average 0.91, not 1.0; the 95% target in the proposal is met for faithfulness and not for relevancy. **I12 fix (7 Dec, in-sample).** H59's error is now corrected in code: a figure in a line that names one [D1] company and one year, and that equals [D1]'s value for another year of the same metric, is replaced; in a comparison the answer is rebuilt from [D1]'s values and computed difference, with a note that a figure was corrected. Lines about another period ("up from", "prior year", "compared with") are not checked. On the 86 saved answers that carry [D1] the check changes H59 only. Rerun from the cache, H59 is correct: **54/60 = 90.0%** (95% CI 79.9–95.3). The fix was designed from H59, so 53/60 stays the unbiased figure; RAGAS was not rerun for H59. Gemini's free tier returned rate-limit and 503 errors during the run; the script waits and resumes, and RAGAS's default 1,024 output tokens were raised to 8,192 after a long answer's statement list was cut off (H36).

**v1.1 calculations (9 Dec).** The calculation code changes the route of one held-out question: H20 (Graco working capital and why it rose) now gets [D1] with working capital $702.41 million, and the answer quotes the reason from the filing, so it is correct: **55/60 = 91.7%** (95% CI 81.9–96.4). The code was built from FinanceBench and the separate calculation set, not from H20, but H20 was a known miss, so 53/60 stays the unbiased figure. No dev question changes route. FinanceBench with the calculations (in-sample): 24/44 correct, 8 partial, 12 wrong (from 21 / 3 / 20).

**Dev evaluation (100 questions, used for tuning; 95 run).**

| Measure | Result |
|---|---|
| LLM judge (Qwen3), correct | 84/95 = 88.4% |
| Human labels, correct | 88/95 = 92.6% |
| Judge-human agreement (correct / partial / wrong) | 86/95 = 90.5%, Cohen's kappa 0.46 (0.51 correct vs other) |
| Faithfulness, judge | 91/95 = 95.8% |
| Faithfulness, human | 87/95 = 91.6% |

The judge was calibrated blind (its verdicts hidden from the reviewer). It is stricter than the human on completeness (5 answers it called partial were complete for the question asked) and misses small unsupported additions (it found 2 of the 8 the human flagged). Low kappa with high agreement is expected when about 90% of answers fall in one class. Human-labelled faithfulness is reported.

**SQL source on vs off (27 Nov).** Same model, judge and prompt (v3) on the 99 dev questions that ran in both: correct 87 → 88, faithfulness 94 → 95; of the 12 questions that receive [D1], 10 → 11 correct (T84 fixed); none got worse. The SQL source is on by default.

**A1: Small unsupported additions** · Impact: Data · Status: Open
Examples: "damage reputation" added to a security-risk answer (T81), "partners could become competitors" (T29), "supply chain disruption" (T25), "licensed stores contribute the remainder" (T87), "day-to-day" oversight (H07). Larger slips found by RAGAS: a total amount attributed to the wrong party (H15) and a cause stated in the wrong order (H38). Held-out faithfulness is 59/60 by hand (v3) and 97.9% by RAGAS (v5), so these are rare.

**Prompt v4 (rejected, 27 Nov).** v4 added rules against unstated effects and scope changes. On the same 99 dev questions: correct 88 → 84, faithfulness 95 → 93; 0 answers better, 4 worse (T11, T23, T59 to partial, T77 to wrong), all descriptive answers that became incomplete. The rule fixed before the run (adopt v4 only if faithfulness improves and correctness does not drop) was not met, so v3 stays the default; v4 remains selectable with `PROMPT_VERSION=4`.

**A2: Scope widened** · Status: Open (prompt v4 did not help)
A segment's facilities presented as the whole company's (T91: Walmart International's 221 distribution facilities); a risk factor's "may pursue acquisitions" presented as strategy (T07).

**A3: Abbreviation expanded without a source** · Status: Open
"CWT" expanded as "Carlisle WeatherTech" (T17), although the prompt forbids invented expansions.

**A4: Citation on the wrong source** · Impact: Cosmetic · Status: Known
Correct content tagged with a neighbouring source (T47, T89). The claim exists in the retrieved set, but the tag points to a different chunk.

**A5: Charts are not read** · Status: By design
Numbers shown only in images (for example Meta's daily active users chart) are not in the text index.

**A6: Prompt larger than the free tier's per-minute limit** · Impact: Data · Status: Known (free tier only)
T96 (Woodward share repurchases) builds a prompt of about 9,000 tokens; Groq's free tier allows 8,000 tokens per minute on GPT-OSS-120B and 7,000 input tokens per minute on the Qwen3 judge. It can never run there, however long the wait. The answer layer reports it as `too_large` and the evaluation leaves it out of the percentages for every run, so comparisons stay on the same questions. The paid tier (250K tokens per minute) removes the limit.

**A7: Fiscal-year label hides a filing** · Impact: Data · Status: Open
H24 asks about Kennametal's fiscal 2016; the answer sits in the filing the index labels 2017, so retrieval reported "no data for 2016" and the model correctly refused. Same family as S2 (fiscal-year labels): a question year should also search the next filing's comparatives.

**A8: Table or list cut across chunks** · Impact: Data · Status: Open
H20: the Graco working-capital sentence was retrieved but the table with the 702.4 figure was in a separate chunk. H34: Palo Alto Networks lists "five fundamental areas" but the chunk ends after two, so SASE was missed and the model filled the gap with an unsupported area (the only held-out faithfulness error).

**A9: Right page not retrieved** · Impact: Data · Status: Known (retriever frozen)
H14: Costco's merchandise costs (page 36) were not among the retrieved chunks, so the model answered "not stated" instead of guessing.

**A10: Several questions in one** · Impact: Data · Status: Open
Found while testing the web app: "Roper Technologies: in which year was revenue highest, what services does it offer, and who is the CEO?" retrieved only CEO and lease passages, so the services part was answered "not stated", although the same question asked alone is answered correctly from the business overview. The retriever searches once for the whole question, and the CEO and lease passages outrank the overview. Fix: split a multi-part question into sub-questions, retrieve for each, and merge the sources. Not applied, because it changes the frozen retriever and would need the held-out evaluation to be rerun.

**Fixed after the held-out run: percent change across a loss.** The [D1] source printed "+260.9%" for Watts Water's operating income moving from a loss of 90.1 to a profit of 145.0 (H46). A percent change is not meaningful when either value is negative, so [D1] now states that instead. The held-out answers were not rerun.

## 10. v2 data: 110 companies (found by `data_health.py`, 27 Dec 2026)

The audit runs over every company; after the fixes listed in the README (cash from the SEC total, early-January fiscal years, oil and gas capex, growth from before a one-off dip) 100 of 110 companies have no gap. What remains:

**D1: A core number missing for one to three years** · Impact: Data · Status: Known
ConocoPhillips capex FY2023-2025 (the cash-flow statement row was not parsed, and Conoco tags it with its own concept, which the SEC's company facts do not carry; free cash flow therefore comes from FY2022, and the answer says so). L3Harris revenue FY2025 (PDF only, not yet matched to the SEC). Capex: NextEra FY2020 and FY2025, Valero FY2025, Roper FY2020, 2021 and 2025, Electronic Arts FY2026, Nvidia FY2017, 2020 and 2021. Duke Energy and NextEra revenue FY2017, Walt Disney total assets and equity FY2017 (Disney changed its SEC registrant in 2019), Yum Brands operating cash flow and capex FY2016. Where the analysis layer uses an older year for free cash flow or cash, the answer names that year.

**D2: Real events that look impossible** · Impact: None (correct data) · Status: Explained
Live Nation FY2020 revenue fell from $11.55B to $1.86B (concerts stopped during COVID). FIS FY2022 net loss of $16.72B is larger than its $14.53B revenue (goodwill impairment). eBay FY2021 net income of $13.61B is larger than its $10.42B revenue (gain from selling its classifieds business). The audit lists them so they are checked, not changed.

**D3: Filings whose sections were not all found** · Impact: Summaries · Status: Known
Some of the 600 new filings do not pass the section check in `run_new_pipeline.py report`: four Procter & Gamble years without a risk section, FedEx FY2017-2018, Exxon Mobil FY2016 and Occidental FY2017 (the report command prints the full list). Clorox FY2020-2026 and RTX FY2019 were fixed by finding the annual-report exhibit by its type. Clorox's MD&A is now found, but its filings are still flagged "no statements": the balance sheet is there (total assets 6,158 in FY2022), but its table is titled "The Clorox Company", which the check does not recognise. Numbers come from the SEC; only the text summaries of these filings may be thinner.

**D4: Clorox FY2026 not verified** · Impact: Data · Status: Known
The SEC company facts do not yet carry Clorox's FY2026 annual figures, and the PDF figures needed a unit correction, so every FY2026 number is "pdf_unchecked". The analysis layer stops at FY2025 for Clorox. Clorox's leverage flag (15.8x) is real: buybacks pushed its equity close to zero.

**D5: "Fiscal 2020" can mean two years for some retailers** · Impact: Answers · Status: Open
Target, Lowe's, Dollar General and Home Depot name a year by the year it starts in: Dollar General's "fiscal 2020" ended on 29 January 2021. The system follows the company's own name, so "Dollar General cash fiscal 2020" gives $1.38B (checked by hand on the PDF), not the $240M at 31 January 2020. A user who means the calendar year could be misread. Fix (planned for the new answer format): state the year-end date with each figure, for example "fiscal 2020 (ended 29 Jan 2021)".

**D6: The automatic answer check misses rounded numbers** · Impact: Evaluation · Status: Known
`eval_answers.py` looks for the gold number in the answer, so "$3.26 billion" does not match 3,257, and "$41.687 billion" does not match 41,687. On the first 30 new questions it reported 23/30; reading the answers gave 30/30. Reported figures use the hand-checked count, and the option `--judge` checks by meaning.

**D7: Summaries of whole filings are not used** · Impact: Answers about many years · Status: Decided (30 Dec 2026)
`summarize.py` writes one summary per 10-K, meant to explain why results moved over many years. Thirty summaries of version 1 were read: Amazon's operating income of 2019 "fell" (it rose from $12.4B to $14.5B), 3M's sales of 2019 "grew 0.6%" (they fell 1.9%), fourth-quarter growth stood as the year's, and every sentence with a dollar amount was lost, among them Adobe's agreement to buy Figma. Version 2 fixed all of these: Python compares rose or fell with the SEC table, results carry no figures, and events stay without their amount.

Five summaries of version 2 were then read, and what looked doubtful was checked in the SEC data and the filings. No direction contradicted the SEC table and no big event was lost to an amount, but the reasons were still not reliable. Adobe's lower net income of 2022 was blamed on currencies (operating income rose; the tax provision went from $883M to $1,252M). 3M's higher net income of 2018 was credited to a legal charge. Darden "opened 159" restaurants in 2017 (19 net new ones, and 140 came with Cheddar's). The check against the passages also removed parts that were right (Olive Garden and LongHorn; Amazon's North America and International), and four Darden sentences had a hole where an amount had stood. Giving wrong reasons with a page number is worse than giving none, so the answers do not use them.

Today the analyst takes its numbers from ten years and its reasons from the latest filing only. If questions about many years need reasons, the plan is to search each year's filing for that question, so that every reason comes from a passage and not from a summary of it.

---

## 11. Analyst (top 5, comparison, "should I invest?")

**N1: What was measured** · Status: Known
Three sets of 30 generated questions, a new set each time (per sector: one top 5, one comparison, one "should I invest?"). Every answer was read in full. The reader was the AI assistant that also wrote the code, not an independent person, so the counts are a guide and not a benchmark. "Wrong" = at least one wrong statement in an answer of about 1,400 words.

| Set | Version | Answers with a wrong statement | The program's own check |
|---|---|---|---|
| 1 (seed 2031) | v6: the model writes everything, Python checks | 14 of 30 | 26 of 30 clean |
| 2 (seed 2032) | v8: more checks | 10 of 30 (two of them unchecked because the internet failed) | 29 of 30 clean |
| 3 (seed 2033) | v10: Python writes every sentence with a figure | 9 of 30, all in the reasons the model gave; no wrong figure was found in Python's text | 30 of 30 clean |

The own check is therefore no measure of quality. Since v11 the model no longer gives reasons: they are quoted word for word from the filing. **v11 has not been measured on a new set of 30**: it was tested on the stored passages of set 3 and with one live question.

**N2: A reason is not always found** · Impact: Answers · Status: By design
A reason is quoted only when one sentence of the filing names the change and its cause and fits the direction of the company's own figures. On set 3 this gave a reason for 57 of 80 company entries. Filings that explain themselves in lists or tables (Duke Energy, Hershey, Caterpillar) often get none: the answer then gives the figures without a reason. A quotation can also be about a part of the company; the answer says so.

**N3: Risks and "for an investor" are written by the model** · Impact: Answers · Status: Mitigated
They are checked by Python and by a second model call, but a loose or slightly wrong sentence remains possible.

**N4: No free cash flow, so no Buy** · Impact: Data · Status: Known
NextEra Energy: only one of its capital spending lines is in the data, so no free cash flow is shown. ConocoPhillips: the last figure is FY2022's (see D1); it still counts in the score. A company without a current free cash flow figure gets Hold at best.

**N5: Growth that was bought or restated** · Impact: Answers · Status: Mitigated
Mergers, sold businesses and changed definitions distort growth per year (L3Harris, Warner Bros Discovery, 3M, Roper). The answer names such years but does not correct the score.

**N6: One yardstick for all sectors** · Impact: Answers · Status: By design
Liabilities/equity is naturally high for lenders (American Express) and very high after buybacks (Colgate-Palmolive 296x), so such companies get a red flag. The stance is a fixed rule on past 10-K figures: no share price, valuation or forecast.

---

## Audit coverage (verified against the PDF)

- **Ametek, Rockwell Automation, Roper Technologies, Nordson (FY2016 and FY2025):** all Items cross-checked against the PDF table of contents; core financial statements verified line by line; cross-statement totals consistent (for example net income ties across the income, comprehensive income and cash-flow statements).
- **Alphabet FY2025 (Tier-2 audit):** core statements, segment and executive overview, cost lines, tax provision, share repurchases and most lease tables match the PDF (exception: T5).
- **Meta FY2025:** core statements match 100% (revenue, cost of revenue, R&D, net income, cash flow); no boilerplate or date-header leaks; charts correctly skipped rather than turned into fake tables (exceptions: H4, T4, T9).