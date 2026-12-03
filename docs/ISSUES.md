# Open issues

One list of what is known to be wrong or missing, so nothing found in testing is lost. Each issue says where it was found and what will close it. Closed issues stay at the bottom with the commit that closed them.

## Open

| # | Issue | Found in | Plan | Needs |
|---|---|---|---|---|
| I1 | **Units from PDF tables can be lost.** Ametek 2016: cash shown as "$717,259" for a table "in thousands" ($717.3 million). Figures from [D1] are always right; passage figures depend on the model reading the table header. | Outside review of the demo video | Add the unit line ("figures in thousands of USD") above table passages in code, and a prompt rule to state units. | Held-out rerun |
| I2 | **Wrong-premise questions get "Not stated".** "Why did Costco / Chipotle report a net loss?" should say there was no loss and give net income. (A11) | Real-user set A U35, set B B34, demo video | Prompt rule: if the premise contradicts [D1] or a passage, say so and give the figure. | Held-out rerun |
| I3 | **"Why" answers can overstate a cause.** Southwest 2020 loss attributed "largely" to hedge accounting; the pandemic passage was not retrieved. | Set B B33 | Prompt rule: name a cause only if a passage states it as one; otherwise say the filings retrieved do not give the reason. | Held-out rerun |
| I4 | **Several questions in one** retrieve once for the whole question, so one part can come back "not stated". (A10) | Roper smoke test, set A U46 | Split into sub-questions, retrieve for each, merge sources. | Retriever change, golden and held-out rerun |
| I5 | **Palo Alto FY2025 revenue missing** from [D1] although FY2018 is there. | Set B B15 | Check the facts table for Palo Alto 2025; fill from XBRL if missing. | SQL dev set |
| I6 | **"See it on SEC.gov" once opened an empty XBRL page.** | Demo video | Check 5 statement links; fall back to the filing index when the R page is not found. | — |
| I7 | **Some "why" answers miss the main reason** (eBay 2022: equity investment losses). | Set B B31 | Likely retrieval; record in limitations unless I3's prompt change helps. | — |
| I8 | **Ratios are not computed** (net profit margin, debt to equity) although both figures are in [D1]. | Set A U70, U72 | Prompt rule: compute simple ratios from given figures and show the formula. | Held-out rerun |
| I9 | **No live link yet.** Hugging Face free Spaces no longer run Docker; Azure for Students needs a university email. | Deployment | Azure for Students once the email is available; the app now fits 1 GB (779 MB with ONNX). | University email |
| I10 | **Code comments and messages partly in Roman Urdu.** | Self-review | Translate to English before applications. | — |

## Closed

| Issue | Closed by |
|---|---|
| "Kitni companies hain?" answered "Not stated" | fix(answer): answer short coverage questions and unknown companies plainly |
| Header said FY2016-2025 | feat(web): give the 2.3M facts their own badge, show FY2016-2026 |
| Slow answers when the model quota is used up | feat(api): limit questions per visitor; fix(web): explain the rate limit and quota |
| Greetings, off-topic and market-data questions answered "Not stated" (or with a Colgate acquisition for "hello") | feat(answer): reply plainly to questions the filings cannot answer |
| Answers cut off and page scrolled sideways on phones | fix(web): keep answers within the screen on phones |
| Highlight on the wrong lines of cited pages | fix(viewer): find whole sentences on printed 10-K pages |
| Comparison prompt over the per-request limit showed "no model available" | fix(answer): retry over-long prompts with fewer passages |
| "Explain the trend" dropped [D1] | fix(sql): keep [D1] for "explain the trend" and last-N-years questions |
| "Cricket world cup" not caught by the front door | fix(answer): send sport, film and general-knowledge questions to the front door |
