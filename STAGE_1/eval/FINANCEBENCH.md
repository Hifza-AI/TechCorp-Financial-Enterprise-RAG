# FinanceBench subset

`financebench_questions.csv` holds the 44 questions of the FinanceBench open-source sample (150 questions) that this
system can answer: 10-K filings of the 13 companies the two datasets share (3M, Adobe, Amazon, AMD, Block, Boeing,
Costco, Lockheed Martin, Microsoft, Netflix, Nike, PayPal, Walmart), in fiscal years this corpus covers. 10-Q, 8-K and
earnings-call questions and other companies were left out. Questions and answers are unchanged; "|" in an answer was
replaced with "/" because the evaluation script reads "|" as a separator. The `notes` column keeps the FinanceBench
id, question type and reasoning type. Pages are left empty because FinanceBench's page numbers refer to its own PDFs.

Source: Islam et al., "FinanceBench: A New Benchmark for Financial Question Answering", 2023
(arXiv:2311.11944), open-source sample from https://huggingface.co/datasets/PatronusAI/financebench,
licensed CC BY-NC 4.0. Used here for non-commercial evaluation only.
