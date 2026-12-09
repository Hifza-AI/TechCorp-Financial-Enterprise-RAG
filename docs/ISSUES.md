# Open issues

One list of what is known to be wrong or missing, so nothing found in testing is lost. Each issue says where it was found and what will close it. Closed issues stay at the bottom with the commit that closed them.

## Open

| # | Issue | Found in | Plan | Needs |
|---|---|---|---|---|
| I4 | **Several questions in one** retrieve once for the whole question, so one part can come back "not stated". (A10) | Roper smoke test, set A U46 | Split into sub-questions, retrieve for each, merge sources. | Retriever change, golden and held-out rerun |
| I5 | **Palo Alto FY2025 revenue missing** from [D1] although FY2018 is there. | Set B B15 | Check the facts table for Palo Alto 2025; fill from XBRL if missing. | SQL dev set |
| I7 | **Some "why" answers miss the main reason** (eBay 2022: equity investment losses). | Set B B31, FinanceBench F18 (AMD 2022: gives a cash-flow item as the cause of revenue growth) | Retrieval: the passage with the main reason is not retrieved; prompt v5 did not change this. Record in limitations. | — |
| I9 | **No live link yet.** Hugging Face free Spaces no longer run Docker; Azure for Students needs a university email. | Deployment | Azure for Students once the email is available; the app now fits 1 GB (779 MB with ONNX). | University email |
| I10 | **Code comments and messages partly in Roman Urdu.** | Self-review | Translate to English before applications. | — |
| I11 | **v5 can be too cautious on a part-answer.** Graco 2020 working capital: the amount was not retrieved and v5 replied only "not stated", although the passage gave the reason (v3 gave the reason). | Held-out H20 (v5 run; since v1.1 H20 is answered, because [D1] gives the working capital) | Answer the parts the sources cover and name the missing part; a prompt change, so it needs the dev and held-out runs again. | Dev and held-out rerun |
| I15 | **Formulas the model writes itself come out as LaTeX** (`\frac{...}{...}`), which the web app shows as raw text. Ratios computed in [D1] are plain text; ratios outside that list are not. | FinanceBench F20 | Turn `\frac{a}{b}` into `a ÷ b` in the answer clean-up. | Unit test |
| I16 | **A question about a forecast "for FY2023" retrieves the FY2023 filing (actuals) instead of the FY2022 filing (the forecast).** (The other half of I16, "explain why" keeping [D1] out of ratio questions, is closed.) | FinanceBench F25 | Map "forecast for year N" to the year N-1 filing. | FinanceBench rerun |
| I18 | **A formula defined in the question is not followed.** A calculation uses one standard definition, so FinanceBench's DPO (which adds the change in inventory to COGS) and its narrower quick ratio give a different figure: Amazon FY2017 DPO 97.7 vs 93.86, AMD quick ratio 1.77 vs 1.57. | FinanceBench F10, F13, F42 | Read the formula from the question and compute it with [D1] figures: an agent step with a calculator tool. Until then [D1] names the formula it used, so the difference can be seen in the source. | FinanceBench rerun |
| I17 | **An answer can attach a figure to the wrong party or state a cause in the wrong order.** Dell's VMware spin-off: "$11.5 billion received, $9.3 billion kept", while VMware paid $11.5 billion in total and Dell received $9.3 billion. Rockwell's impairment: dissolution given as the cause of the review, while the review led to the dissolution. (A1) | RAGAS on held-out H15, H38 (both relabelled partial) | Record in the limitations. A prompt rule was tried for this family in v4 and made descriptive answers incomplete, so no prompt change; RAGAS now catches these in evaluation. | — |
| I13 | **A year with no filing of its own is reported as not covered**, although the next filing compares against it (Kennametal FY2016 is in the FY2017 10-K). (A7) | Held-out H24 | When the year's filing is missing, also search the next year's filing. | Retriever change, golden and held-out rerun |

## Closed

| Issue | Closed by |
|---|---|
| I6 "See it on SEC.gov" opened the wrong statement or highlighted nothing: the calculation inputs (current assets, payables) went to the income statement (Graco, Woodward), and a figure printed in millions with a decimal (Starbucks 928.3) was not matched | fix(web): link calculation inputs to their statement and highlight millions with a decimal |
| I19 A wrong premise inside a "why" question was answered "not stated" ("Why did Microsoft post a loss in 2024?", with net income $88.14 billion in [D1]) | fix(answer): state the profit when a question claims a loss that [D1] contradicts |
| I14 Multi-step analyst metrics were not computed (DPO, inventory turnover, CAGR, multi-year averages; 0 of 7 FinanceBench questions) | feat(sql): compute liquidity, turnover, days, EBITDA, averages and CAGR in D1 (calculation set: 2/20 to 20/20) |
| I16 (first half) "Explain why" kept [D1] out of ratio questions (FinanceBench F08) | same commit: a ratio or calculation keeps [D1] when the question also asks why |
| I12 A comparison took the wrong year from [D1] (held-out H59: Parker Hannifin FY2017 capex given as FY2018, which reversed the comparison) | fix(answer): correct D1 figures given for the wrong fiscal year |
| I1 Units from PDF tables lost (Ametek "$717,259"; Netflix "$45,183,036 million") | feat(answer): prompt v5 unit line; fix(answer): decide unit slips against the D1 values |
| I2 Wrong-premise questions answered only "Not stated" | feat(answer): prompt v5; feat(sql): send D1 for loss premises (now the default prompt) |
| I3 "Why" answers overstating a cause | feat(answer): prompt v5 rule 12 (now the default prompt) |
| Two-digit fiscal years ("FY22") not read as years (FinanceBench AMD questions) | fix(retriever): read two-digit fiscal years such as FY22 |
| Long analyst questions got the coverage reply (FinanceBench F02, F36, F37) | fix(answer): send long or metric questions past the coverage reply |
| I8 Ratios not computed | feat(sql): compute ratios in D1 and name a missing input |
| "Kitni companies hain?" answered "Not stated" | fix(answer): answer short coverage questions and unknown companies plainly |
| Header said FY2016-2025 | feat(web): give the 2.3M facts their own badge, show FY2016-2026 |
| Slow answers when the model quota is used up | feat(api): limit questions per visitor; fix(web): explain the rate limit and quota |
| Greetings, off-topic and market-data questions answered "Not stated" (or with a Colgate acquisition for "hello") | feat(answer): reply plainly to questions the filings cannot answer |
| Answers cut off and page scrolled sideways on phones | fix(web): keep answers within the screen on phones |
| Highlight on the wrong lines of cited pages | fix(viewer): find whole sentences on printed 10-K pages |
| Comparison prompt over the per-request limit showed "no model available" | fix(answer): retry over-long prompts with fewer passages |
| "Explain the trend" dropped [D1] | fix(sql): keep [D1] for "explain the trend" and last-N-years questions |
| "Cricket world cup" not caught by the front door | fix(answer): send sport, film and general-knowledge questions to the front door |
