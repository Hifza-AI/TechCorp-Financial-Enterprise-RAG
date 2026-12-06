# Open issues

One list of what is known to be wrong or missing, so nothing found in testing is lost. Each issue says where it was found and what will close it. Closed issues stay at the bottom with the commit that closed them.

## Open

| # | Issue | Found in | Plan | Needs |
|---|---|---|---|---|
| I4 | **Several questions in one** retrieve once for the whole question, so one part can come back "not stated". (A10) | Roper smoke test, set A U46 | Split into sub-questions, retrieve for each, merge sources. | Retriever change, golden and held-out rerun |
| I5 | **Palo Alto FY2025 revenue missing** from [D1] although FY2018 is there. | Set B B15 | Check the facts table for Palo Alto 2025; fill from XBRL if missing. | SQL dev set |
| I6 | **"See it on SEC.gov" once opened an empty XBRL page.** | Demo video | Check 5 statement links; fall back to the filing index when the R page is not found. | — |
| I7 | **Some "why" answers miss the main reason** (eBay 2022: equity investment losses). | Set B B31 | Retrieval: the passage with the main reason is not retrieved; prompt v5 did not change this. Record in limitations. | — |
| I9 | **No live link yet.** Hugging Face free Spaces no longer run Docker; Azure for Students needs a university email. | Deployment | Azure for Students once the email is available; the app now fits 1 GB (779 MB with ONNX). | University email |
| I10 | **Code comments and messages partly in Roman Urdu.** | Self-review | Translate to English before applications. | — |
| I11 | **v5 can be too cautious on a part-answer.** Graco 2020 working capital: the amount was not retrieved and v5 replied only "not stated", although the passage gave the reason (v3 gave the reason). | Held-out H20 (v5 run) | Answer the parts the sources cover and name the missing part; a prompt change, so it needs the dev and held-out runs again. | Dev and held-out rerun |
| I12 | **A comparison can take the wrong year from [D1].** Parker Hannifin FY2017 capital expenditure ($203.7M) was given as FY2018 ($247.7M), which reversed the comparison. | Held-out H59 (v5 run) | Check each [D1]-cited figure against the [D1] value for the year it is stated for, and correct it in code like the unit check. | Unit tests, held-out H59 |
| I13 | **A year with no filing of its own is reported as not covered**, although the next filing compares against it (Kennametal FY2016 is in the FY2017 10-K). (A7) | Held-out H24 | When the year's filing is missing, also search the next year's filing. | Retriever change, golden and held-out rerun |

## Closed

| Issue | Closed by |
|---|---|
| I1 Units from PDF tables lost (Ametek "$717,259"; Netflix "$45,183,036 million") | feat(answer): prompt v5 unit line; fix(answer): decide unit slips against the D1 values |
| I2 Wrong-premise questions answered only "Not stated" | feat(answer): prompt v5; feat(sql): send D1 for loss premises (now the default prompt) |
| I3 "Why" answers overstating a cause | feat(answer): prompt v5 rule 12 (now the default prompt) |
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
