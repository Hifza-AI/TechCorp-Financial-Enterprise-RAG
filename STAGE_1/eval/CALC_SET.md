# Calculation test set (C01–C20)

Twenty questions that need a calculation over several reported figures: liquidity ratios, turnover and days
measures, EBITDA, free-cash-flow conversion, multi-year averages and CAGR. They were written on 8 Dec 2026,
**before** any code for these calculations existed, and committed to git before that code, so the result after
the change is not fitted to them.

- **Companies:** none of the 13 companies in the FinanceBench subset, so the set is separate from the failures
  that motivated the change.
- **Formulas:** fixed per question in the `notes` column before the first run, so the gold answer does not
  depend on the system's own choice. "Average" inventory, payables or receivables means the mean of the opening
  and closing balance of the year.
- **Gold answers:** to be computed from SEC XBRL figures with a separate script, and spot-checked by hand
  against the PDFs.
- **Runs:** once with the current system (before) and once after the change, both labelled by hand.
- **Wording:** mixed on purpose: plain, analyst phrasing ("how liquid", "how capital-intensive") and three in
  Roman Urdu.
