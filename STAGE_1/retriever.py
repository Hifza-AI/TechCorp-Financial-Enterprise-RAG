"""
retriever.py  -  the Retriever class (same search() and the same result format), over the new index.

How to run:
    python STAGE_1/retriever.py "Woodward 2025 total assets"
    python STAGE_1/retriever.py "net income" --company Nordson --year 2016
    python STAGE_1/retriever.py "Rockwell Automation 2016 goodwill" --off strip      (try with one feature off)
    python STAGE_1/retriever.py --test          (the test questions below; VS Code's Run button does the same.
                                                 Gold answers from STAGE_1/test_questions.csv; results in
                                                 retriever_test_results.json)

From other code (the answer step):
    from retriever import Retriever
    r = Retriever()
    resp = r.search("What was Woodward's total assets in 2025?", top_k=5)
    # resp = {"matched": True/False, "reason": ..., "results": [ {score, rrf_score, company, company_display, year,
    #          section_path, page_numbers, chunk_type, text}, ... ]}

v2: the 66 failures of the evaluation (441 questions) were studied one by one, giving 4 features. Each can be
switched off in FEATURES, so eval_retriever.py --ablation measures each one alone:
  guard    An unknown company ("What risks does Samsung face?") gets "not found". It used to catch only listed
           names; it now reads the subject of the question (does X face / X's revenue / "X 2024 ...").
  clutter  Tables of contents, indexes, page-number lists and exhibit-list leftovers stay out of the search. A
           chunk with real figures (5+ large numbers) or a signature is never dropped.
  strip    The company name (already a filter) is removed from the search words; otherwise chunks such as
           "Northrop Grumman Corporation is a leading..." ranked high on the name alone. The year is removed
           too, except in number questions (there it helps find the right table and column).
  stmt     For number questions ("total assets / revenue / D&A") the actual financial statement (balance sheet,
           income statement, cash flow) gets a vote from a third list (RRF). Notes and MD&A used to win.
v2.1 (from the remaining 20 failures of the v2 evaluation):
  strip    also removes "according to its 2024 10-K", "annual report" and similar words. Every chunk comes from
           a 10-K, so these words only lifted boilerplate such as "This Annual Report on Form 10-K ...".
  clutter  also XBRL / Exhibit 101 lists ("(i) Consolidated Statements of ..., (ii) ...", "101.SCH ...").
  dedup    Without a year, the same paragraph used to appear 5 times from 5 years. Identical text now appears
           once (the newest year), leaving room for other content.
v2.2 (from 23 failures on the golden set of 56 realistic user questions; focus on paragraphs):
  recency  "currently", "now", "today", "nowadays" also mean the newest year (before: only "current/latest").
  fresh    Without a year in the question, the best chunks of the newest 10-K get an extra vote (like stmt),
           because "How many employees does Dell have?" asks for today's number. Older years still appear.
  synonyms User words -> filing words, in keyword (BM25) search only: headcount -> employees,
           bottom line -> net income, audit firm -> auditor / Ernst & Young / Deloitte ...
  stem     Keyword search matches word forms: employ = employed = employees = employment.
  names    Recognises misspelt company names (Wallmart, Micorsoft) and removes the full name
           ("Dell Technologies") from the search words.
  oos2     Catches well-known outside companies in lower case too (samsung, uber), and when no company is found
           the confidence check also applies to questions with a year (FIFA 2022). It applies only when no
           indexed company is in the question ("Apple vs Samsung" is fine).
  diverse  A question about two companies or two years: the two sides' chunks alternate (before, one side only).
  expand   Each result carries the previous and next chunk of the same section (an answer often breaks at a
           chunk boundary; the answer step needs the whole passage).
v2.3 (22 Oct 2026) -- from the errors of the first 100-question test (first score 80/100):
  intent   "What does X make / sell", "growth plan / strategy", "auditor kaun tha" (who was the auditor): the
           Item 1 Business overview, the MD&A overview, or the auditor's signature chunk ("/s/ ... LLP") gets an
           extra vote.
  typo     A question word that never occurs in the data and is very close to a common word is corrected:
           proft -> profit.
  roman    Common Roman Urdu words also search with their English meaning: banati -> make, bechti -> sell,
           kab bani -> founded.
  tickers  Short / common-word tickers only in CAPITALS (PH, NOW, HD, COST, CRM ...), and "nike's" / "apple's"
           (possessive) count as companies in lower case too.
  words    More everyday words -> 10-K words (keyword search only): layoffs -> restructuring workforce
           reduction, profit -> net income, payout -> dividends, climate / carbon -> sustainability ...
v2.4 (13 Nov 2026) -- from the error in the supervisor's demo (Amazon 2022, page 26):
  heading  When the question holds a SECTION title ("Management's Discussion and Analysis ...", "Risk Factors",
           "Human Capital Resources") or "Item 7" / "MD&A", that section's chunks get an extra vote and its
           FIRST chunk (where the heading is) ranks top. Before, only chunk text was searched, so chunks that
           mention the title in a cross-reference ("see Item 7 ...") came up instead of the section's own page.
           Off for number questions (net income, revenue ...). The section-title index is built once, in
           headings.json.
Every feature can be switched off in FEATURES; eval_retriever.py --ablation and eval_golden.py --ablation measure
each one alone.

The index does NOT need rebuilding. On the first run the chunk flags (table of contents? statement?) are built
once and saved in vector_store/flags.npz (loaded directly afterwards).
"""
import argparse
import csv
import difflib
import inspect
import json
import os
import re
import sys
import time
import zlib
from pathlib import Path

import faiss
import numpy as np
import scipy.sparse as sp

from build_embeddings import EmbeddingIndexBuilder, tok, section_str, INC_REF, EXHIBIT_REF, FORM_REF
import company_names as CN

# Each feature on/off. eval_retriever.py --ablation / eval_golden.py --ablation toggle them to measure each one.
OLD_FEATURES = ["guard", "clutter", "strip", "stmt", "dedup"]                          # v2 / v2.1
NEW_FEATURES = ["recency", "fresh", "synonyms", "stem", "names", "oos2", "diverse", "expand"]   # v2.2
V23_FEATURES = ["intent", "typo", "roman", "tickers", "words"]                                        # v2.3
V24_FEATURES = ["heading"]                                                                            # v2.4
FEATURES = {f: True for f in OLD_FEATURES + NEW_FEATURES + V23_FEATURES + V24_FEATURES}


def ablation_variants():
    """v2.2 -> each v2.3 feature alone -> v2.3 -> each v2.4 feature alone -> all on. Both evaluation files use this list."""
    base = {f: f not in V23_FEATURES + V24_FEATURES for f in FEATURES}
    v23 = {f: f not in V24_FEATURES for f in FEATURES}
    return ([("v2.2 (naye off)", base)] + [(f"+ {f}", dict(base, **{f: True})) for f in V23_FEATURES]
            + [("v2.3 (sab on)", v23)] + [(f"+ {f}", dict(v23, **{f: True})) for f in V24_FEATURES]
            + [("v2.4 (sab on)", {f: True for f in FEATURES})])


# ---------------------------------------------------------------------------------------------
# Other company names / tickers -> the indexed name. Applies only when that company is in the index.
# (Google = Alphabet, META = Facebook, Block = Square, etc.)  Add new names here.
# ---------------------------------------------------------------------------------------------
EXTRA_ALIASES = {
    "alphabet": "Google", "googl": "Google", "goog": "Google",
    "facebook": "META", "meta platforms": "META",
    "square": "Block",
    "watts": "WATTS WATER TECHNOLOGIES", "watts water": "WATTS WATER TECHNOLOGIES", "wts": "WATTS WATER TECHNOLOGIES",
    "northrop grumman": "NORTHROP", "noc": "NORTHROP",
    "rockwell automation": "Rockwell Auomation", "rok": "Rockwell Auomation",
    "kimberly clark": "KImberly_Clark", "kmb": "KImberly_Clark",
    "colgate palmolive": "Colgate_Palmolive",
    "cmg": "Chipotle Mexican Grill", "panw": "Palo Alto Networks",
    "southwest airlines": "Southwest", "luv": "Southwest", "union pacific": "Union Pacific", "unp": "Union Pacific",
    "home depot": "Home Depot", "the home depot": "Home Depot",
    "aapl": "Apple", "amzn": "Amazon", "msft": "Microsoft", "nvda": "Nvidia", "nflx": "Netflix", "intc": "Intel",
    "adbe": "Adobe", "wday": "Workday", "pypl": "Paypal", "wmt": "Walmart", "sbux": "Starbucks", "nke": "Nike",
    "lmt": "Lockheed Martin", "mmm": "3M", "emr": "Emerson Electric", "rop": "Roper Technologies",
    "ggg": "Graco", "ndsn": "NORDSON", "kmt": "KENNAMETAL", "dci": "Donaldson", "fele": "Franklin Electric",
    "csl": "Carlisle", "xyl": "Xylem Inc", "pnr": "Pentair plc", "wwd": "Woodward Inc", "cvx": "CHEVRON",
    "intu": "Intuit", "salesforce": "SalesForce", "cat": "Caterpillar",
}
# Clean name shown in answers / citations (the index name stays as it is).
DISPLAY_NAMES = {
    "CHEVRON": "Chevron", "NORDSON": "Nordson", "NORTHROP": "Northrop Grumman", "KENNAMETAL": "Kennametal",
    "WATTS WATER TECHNOLOGIES": "Watts Water Technologies", "Colgate_Palmolive": "Colgate-Palmolive",
    "KImberly_Clark": "Kimberly-Clark", "Rockwell Auomation": "Rockwell Automation", "META": "Meta Platforms",
    "SalesForce": "Salesforce", "Ebay": "eBay", "Paypal": "PayPal", "Google": "Alphabet (Google)",
    "Woodward Inc": "Woodward", "Xylem Inc": "Xylem", "Pentair plc": "Pentair",
}
# These names are also common English words -- count them as companies only when capitalised (Block, Workday...)
AMBIGUOUS = {"block", "workday", "southwest", "apple", "amazon", "meta", "graco", "intel", "nike", "cat"}
# Do not make the first word an alias (too common): "union" (labor union), "home", "palo"...
# 30 Dec 2026: "new" was a name of the New York Times ("the new revenue standard" in a Darden question brought its filing
# too), "best" of Best Buy, "take" of Take-Two. The names people do use ("take two", "old dominion") are in company_names.py.
NO_FIRST_WORD = {"union", "home", "general", "united", "american", "first", "national", "new", "best", "old", "take", "live",
                 "global", "western", "texas", "electronic", "dollar", "church"}
# Names that are ordinary words in small letters: "target asset allocation" is not Target. In small letters they count only
# when no other company is named, or beside another name ("compare walmart and target").
SMALL_WORDS = {"target", "charter", "delta", "marathon", "square"}


def display_name(company):
    return DISPLAY_NAMES.get(company, company)


# ---------------------------------------------------------------------------------------------
# Chunk flags (built once into flags.npz)
# ---------------------------------------------------------------------------------------------
FLAGS_VERSION = 2          # (if the rules below change, flags.npz is rebuilt automatically -- see _rules_sig)

TABLE_TITLE = re.compile(r"^The following table shows (.+?) data for ", re.M)
# Title of an actual financial statement: 1 = balance sheet, 2 = income statement, 3 = cash flow,
# 4 = comprehensive income (gets no vote, recognised only)
STMT_TITLE = re.compile(
    r"\b(?:(?P<bs>(?:consolidated\s+|combined\s+)?balance\s+sheets?|(?:consolidated\s+)?statements?\s+of\s+"
    r"(?:consolidated\s+)?financial\s+(?:position|condition)|consolidated\s+financial\s+position)"
    r"|(?P<ci>statements?\s+of\s+(?:consolidated\s+)?comprehensive\s+(?:income|loss|earnings)"
    r"|comprehensive\s+income\s+statements?)"
    r"|(?P<is>statements?\s+of\s+(?:consolidated\s+)?(?:income|operations|earnings)|income\s+statements?"
    r"|consolidated\s+results\s+of\s+operations)"
    r"|(?P<cf>statements?\s+of\s+(?:consolidated\s+)?cash\s+flows?|cash\s+flows?\s+statements?))\b", re.I)
STMT_CODE = {"bs": 1, "is": 2, "cf": 3, "ci": 4}
# Small sub-heading under a statement ("EMERSON ELECTRIC CO. & SUBSIDIARIES", "(In thousands)") -> look at the parent
SUBTITLE = re.compile(r"subsidiar|\(?\s*(?:in |dollars in |amounts in )?(?:millions|thousands)\b|^years? ended|"
                      r"^for the (?:fiscal )?(?:years?|periods?) ended|^as of\b|^(?:at|as at)\s|corporation|\binc\b|"
                      r"\bco\b|&|^\(?unaudited|^(?:january|february|march|april|may|june|july|august|september|"
                      r"october|november|december)\s+\d", re.I)
NOT_STMT = re.compile(r"supplement|condensed|consolidating|guarant|parent|summar|selected|unaudited|pro forma|"
                      r"segment|discussion|quarterly|reconcil|non-gaap|other|additional|details?|classification|"
                      r"included|off-|arrangement|fair value|derivative|\bnote\s*\d|\bin the\b", re.I)
# If this comes AFTER the statement name, it is a note / something else ("... Balance Sheet Classification")
BAD_SUFFIX = re.compile(r"^\W*(?:information|info\b|classification|data\b|liabilit|arrangement|risk|the effect|"
                        r"effect|fair value|derivative|as\b|details?|items?\b|captions?|line)", re.I)


def _stmt_code(s):
    s = (s or "").strip()
    m = STMT_TITLE.search(s) if 0 < len(s) <= 100 else None
    if not m or m.start() > 45 or NOT_STMT.search(s[:m.start()]) or BAD_SUFFIX.search(s[m.end():]):
        return 0                                       # "NIKE, Inc. Consolidated Balance Sheets" is fine
    return STMT_CODE[m.lastgroup]


def statement_type(c):
    """0 = not a statement. Only a table chunk whose title / heading is the name of an actual statement."""
    if c.get("chunk_type") != "table":
        return 0
    parts = section_str(c).split(" > ")
    m = TABLE_TITLE.search((c.get("text") or "")[:400])
    cands = ([m.group(1)] if m else []) + [parts[-1]]
    if len(parts) >= 2 and any(SUBTITLE.search(x) for x in cands) and not any(NOT_STMT.search(x) for x in cands):
        cands.append(parts[-2])
    for s in cands:
        code = _stmt_code(s)
        if code:
            return code
    return 0


ITEM_TITLES = re.compile(
    r"\b(business|risk factors|unresolved staff comments|properties|legal proceedings|mine safety disclosures|"
    r"market for (?:the )?registrant|selected financial data|management.s discussion|quantitative and qualitative|"
    r"financial statements and supplementary|changes in and disagreements|controls and procedures|other information|"
    r"directors, executive officers|executive compensation|security ownership|certain relationships|"
    r"principal account\w* fees|form 10-k summary|cybersecurity|exhibits(?:,| and) financial statement)", re.I)
EXH_LEAF = re.compile(r"^(?:\(?[a-z0-9]{1,3}[.)]\s*)*(?:index to |index of |list of )?(?:the )?exhibits?"
                      r"(?: index| list(?:ing)?)?\s*[:*]?\s*$", re.I)
BIG_NUM = re.compile(r"(?<![\d.])\d{1,3}(?:,\d{3})+(?:\.\d+)?|\b\d+\.\d+\b")
PAGE_LINE = re.compile(r"^\s*(?:[^|\d]{0,80}\|\s*)?(?:\$\s*\|\s*)?(\d{1,3})\s*$")
ITEM_TOKEN = re.compile(r"\bItem\s*\d{1,2}[A-C]?\b", re.I)
XBRL_DOC = re.compile(r"\b101\.(?:INS|SCH|CAL|DEF|LAB|PRE)\b|taxonomy extension", re.I)
ROMAN_ITEM = re.compile(r"\((?:i|ii|iii|iv|v|vi|vii|viii|ix|x)\)")
CONS_STMT = re.compile(r"consolidated (?:statements?|balance sheets?)", re.I)


def clutter_reason(c):
    """None = real content.  'toc' = table of contents / index,  'exhibit' = an exhibit-list leftover.
    Checked on 75 files: 0.7% of chunks flagged, none with real figures or an evaluation gold answer."""
    t = c.get("text") or ""
    if re.search(r"/s/|attorney-in-fact", t, re.I):          # signatures (naam) -> rakho
        return None
    if len(BIG_NUM.findall(t)) >= 5:                         # chunk with real figures -> keep
        return None
    sec = section_str(c)
    leaf = sec.split(" > ")[-1].strip()
    pages = [p for p in (c.get("page_numbers") or []) if isinstance(p, int)]
    early = bool(pages) and min(pages) <= 6
    titles = {x.lower() for x in ITEM_TITLES.findall(t[:2000])}
    if early and re.match(r"(?:index|table of contents|contents)\b", leaf, re.I):
        return "toc"
    if c.get("chunk_type") == "table":
        if len(titles) >= 4:                                 # "Business | 4 / Risk Factors | 12 / ..."
            return "toc"
        body = t.split("\n")[1:]
        nums = [int(m.group(1)) for m in (PAGE_LINE.match(x) for x in body) if m]
        if len(nums) >= 5 and len(nums) >= 0.5 * len(body):  # page numbers only: 65 / 68 / 69 / 70 ...
            if sum(1 for a, b in zip(nums, nums[1:]) if b >= a) >= 0.8 * (len(nums) - 1):
                return "toc"
    elif early and len(t) <= 400 and len(titles) >= 3 and len(ITEM_TOKEN.findall(sec)) >= 3:
        return "toc"                                         # heading hi "Item 1B. | Item 3. | Item 4." ho
    if EXH_LEAF.match(leaf):
        return "exhibit"
    if XBRL_DOC.search(t):                                   # "101.SCH XBRL Taxonomy Extension Schema ..."
        return "exhibit"
    if (len(ROMAN_ITEM.findall(t)) >= 3 and len(CONS_STMT.findall(t)) >= 2
            and re.search(r"xbrl|notes to (?:the )?consolidated financial statements", t, re.I)):
        return "exhibit"                                     # Exhibit 101: "(i) Consolidated Statements of ..., (ii) ..."
    n_inc, n_ex, n_form = len(INC_REF.findall(t)), len(EXHIBIT_REF.findall(t)), len(FORM_REF.findall(t))
    if re.search(r"\bexhibit", sec, re.I) and ((n_ex >= 1 and (n_inc or n_form)) or n_ex >= 2 or n_inc >= 2):
        return "exhibit"
    return None


# ---------------------------------------------------------------------------------------------
# "stmt": which statement a question is about
# ---------------------------------------------------------------------------------------------
LINE_ITEMS = [
    (1, re.compile(r"\b(?:total (?:current )?assets|total (?:current )?liabilities|current assets|current liabilities|"
                   r"cash and (?:cash )?equivalents|inventor(?:y|ies)|goodwill|long[- ]term debt|total debt|"
                   r"(?:stockholders|shareholders|shareowners)['’]?\s+equity|total equity|accounts receivable|"
                   r"accounts payable|retained earnings|property,? plant,? and equipment)\b", re.I)),
    (2, re.compile(r"\b(?:revenues?|net sales|total sales|cost of (?:sales|revenues?|goods sold|products sold)|"
                   r"gross (?:profit|margin)|operating (?:income|profit|loss|expenses)|selling, general|sg&a|"
                   r"research and development|interest expense|provision for income taxes|"
                   r"income tax (?:expense|provision)|net (?:income|earnings|loss)|earnings per share|"
                   r"(?:income|earnings|profit) (?:from continuing operations )?before (?:provision for )?income "
                   r"tax(?:es)?|pre-?tax (?:income|earnings|profit))\b", re.I)),
    # number_cards.py, 28 Dec 2026: stock-based compensation (16/33 right), buybacks (14/23) and pre-tax income
    # (12/18) had no statement list, and the cash flow / income statement was often not among the sources
    (3, re.compile(r"\b(?:depreciation(?: and amortization)?|capital expenditures?|capex|"
                   r"cash (?:provided by|from|used (?:in|for)) (?:operating|investing|financing)|operating cash flows?|"
                   r"free cash flow|dividends paid|(?:stock|share|equity)[- ]based compensation|stock compensation|"
                   r"repurchases? of (?:its |our )?(?:common )?(?:stock|shares)|(?:stock|share) repurchases?|"
                   r"buybacks?|purchases? of (?:treasury|common) (?:stock|shares))\b", re.I)),
]
QUANT_CUE = re.compile(r"\b(?:what (?:was|were|is|are)|how much|how many|total|amount|value|figure)\b", re.I)
CONCEPT_CUE = re.compile(r"\b(?:how (?:does|do)|why|recogni(?:[sz]\w*|tion)|polic(?:y|ies)|describe|explain|risks?|"
                         r"strateg\w*|factors?|driv\w*|drove)\b", re.I)


def line_item_types(query):
    """Statement types {1,2,3} for a financial number question, otherwise an empty set."""
    types = {t for t, rx in LINE_ITEMS if rx.search(query)}
    if not types or CONCEPT_CUE.search(query):
        return set()
    if QUANT_CUE.search(query) or len(query.split()) <= 8:
        return types
    return set()


# ---------------------------------------------------------------------------------------------
# "guard": is the subject of the question an unknown company?
# ---------------------------------------------------------------------------------------------
# "according to its 2024 10-K", "in the annual report" -- every chunk is from a 10-K, so these words carry no meaning
FILING_WORDS = re.compile(
    r"\b(?:(?:according to|as (?:per|stated in|reported in|disclosed in)|in|from|per)\s+(?:its|their|the|this|his|her)\s+)?"
    r"(?:(?:most recent|latest|recent)\s+)?(?:annual\s+report(?:\s+on\s+form\s*10-?k)?|form\s*10-?k|10-?k)"
    r"(?:\s+(?:filing|report))?(?![\w-])", re.I)

_CAP = r"[A-Z][\w&.\-]*"
SUBJECT_RES = [
    # "What risks does Samsung face?"  "How many employees does Unilever have?"
    re.compile(r"\b(?:[Dd]oes|[Dd]o|[Dd]id|[Ii]s|[Ww]as|[Hh]as|[Hh]ave|[Hh]ad|[Ww]ill|[Cc]an|[Ss]hould|[Ww]ould)\s+"
               r"(?P<e>" + _CAP + r"(?:\s+(?:" + _CAP + r"|&|of|and)){0,3})\s+"
               r"(?:face[sd]?|ha(?:ve|s|d)|pa(?:y|ys|id)|report(?:s|ed)?|owns?|leases?|uses?|compete[sd]?|"
               r"disclose[sd]?|describes?|ma(?:ke|kes|de)|sel(?:l|ls)|sold|employs?|manages?|sa(?:y|ys|id)|"
               r"earn(?:s|ed)?|spen(?:d|ds|t)|generate[sd]?|operates?|expects?|plans?|invest(?:s|ed)?|buy|bought|"
               r"acquire[sd]?|owes?|holds?|record(?:s|ed)?|produces?|manufactures?|depends?|rel(?:y|ies)|"
               r"offers?|provides?|issue[sd]?)\b"),
    # "What was Toyota's revenue?"  "Who audits Siemens' financial statements?"
    re.compile(r"(?P<e>\b" + _CAP + r"(?:\s+(?:" + _CAP + r"|&)){0,3})(?:['’]s\b|(?<=s)['’](?=\s|$))"),
    # "Siemens 2024 revenue"
    re.compile(r"^\s*(?P<e>" + _CAP + r"(?:\s+(?:" + _CAP + r"|&)){0,3})\s+(?:FY\s*)?['’]?(?:19|20)\d{2}\b"),
]
STOP_ENTITY = {
    "the", "a", "an", "what", "which", "who", "whom", "whose", "how", "when", "where", "why", "tell", "show", "give",
    "list", "compare", "describe", "explain", "find", "please", "me", "about", "does", "do", "did", "is", "was",
    "in", "of", "for", "and", "or", "to", "on", "at", "by", "i", "we", "our", "you", "your", "they", "their", "it",
    "its", "this", "that", "these", "those", "there", "he", "she", "his", "her", "my", "company", "companies",
    "corporation", "board", "management", "directors", "group", "segment", "fiscal", "fy", "item", "part", "note",
    "form", "sec", "us", "u.s.", "usa", "uk", "eu", "united states", "america", "europe", "china", "india",
    "gaap", "ifrs", "fasb", "irs", "ceo", "cfo", "coo", "cto", "esg", "ai", "eps", "ebitda", "covid", "covid-19",
    "q1", "q2", "q3", "q4", "january", "february", "march", "april", "may", "june", "july", "august", "september",
    "october", "november", "december", "inc", "inc.", "corp", "corp.", "co", "co.", "ltd", "llc", "plc",
}


# ---------------------------------------------------------------------------------------------
# v2.2 "oos2": well-known companies NOT in the index (caught in lower case too).
# Only names that are not common English / Roman Urdu words ("kia", "shell", "target", "gap", "visa" left out on purpose).
# If one of these is ever added to the index, it is skipped automatically (_mentions_unknown_company checks).
# ---------------------------------------------------------------------------------------------
MORE_UNKNOWN_COMPANIES = [
    "samsung", "toyota", "honda", "nissan", "hyundai", "volkswagen", "bmw", "mercedes-benz", "mercedes", "stellantis",
    "ferrari", "porsche", "sony", "panasonic", "nintendo", "xiaomi", "huawei", "lenovo", "alibaba", "tencent", "baidu",
    "bytedance", "tiktok", "nestle", "nestlé", "unilever", "procter & gamble", "procter and gamble", "pepsico", "pepsi",
    "kraft heinz", "mondelez", "novartis", "roche", "astrazeneca", "sanofi", "glaxosmithkline", "bayer", "merck",
    "eli lilly", "abbvie", "amgen", "gilead", "moderna", "biontech", "siemens", "philips", "honeywell", "raytheon",
    "general dynamics", "l3harris", "airbus", "embraer", "bombardier", "lufthansa", "uber", "lyft", "airbnb",
    "doordash", "expedia", "spotify", "shopify", "snapchat", "pinterest", "reddit", "twitter", "mastercard",
    "american express", "goldman sachs", "morgan stanley", "citibank", "bank of america", "wells fargo", "hsbc",
    "barclays", "berkshire hathaway", "blackrock", "exxonmobil", "conocophillips", "aramco", "totalenergies",
    "petrobras", "kroger", "ikea", "adidas", "lululemon", "under armour", "inditex", "lvmh", "gucci", "infosys",
    "wipro", "accenture", "cisco", "qualcomm", "broadcom", "texas instruments", "micron", "asml", "tsmc",
    "hewlett packard", "verizon", "at&t", "t-mobile", "comcast", "warner bros", "fedex", "maersk",
    "john deere", "lowe's", "lowes", "best buy", "walgreens", "unitedhealth", "johnson & johnson", "mcdonald's",
    "burger king", "yum brands", "dominos", "domino's", "zara", "h&m",
]

# v2.2 "synonyms": user words -> 10-K words. Added to the keyword (BM25) query only; the dense query is unchanged.
SYNONYMS = [
    (r"\bhead ?counts?\b|\bworkforce\b|\bstaff(?:ing)?\b|\bpersonnel\b|\bhow many (?:people|workers)\b|"
     r"\bemploy(?:s|ed|ees?)?\b", "employees employed workforce human capital"),
    (r"\bbottom line\b|\bnet profits?\b|\bprofit after tax\b", "net income net earnings"),
    (r"\btop line\b", "revenue net sales"),
    (r"\bcapex\b", "capital expenditures"),
    (r"\br&d\b", "research and development"),
    (r"\bsg&a\b", "selling general administrative"),
    (r"\beps\b", "earnings per share"),
    (r"\bfcf\b", "free cash flow"),
    (r"\bheadquarter(?:s|ed)?\b|\bhq\b|\bhead office\b|\bmain office\b|\bbased in\b|\bwhere is\b.{0,40}\blocated\b",
     "headquarters principal executive offices located"),
    (r"\baudits\b|\bauditors?\b|\baudit firm\b|\baccounting firm\b|\bwho audit",
     "auditor independent registered public accounting firm ernst young deloitte pricewaterhousecoopers kpmg"),
    (r"\border book\b|\bunfilled orders\b|\borders on hand\b", "backlog"),
    (r"\b(?:biggest|largest|major|top|main|key) (?:customers?|clients?|buyers?)\b|\bcustomer concentration\b",
     "largest customer single customer accounted percent net sales"),
    (r"\bbuy ?backs?\b|\brepurchas\w*", "share repurchase program repurchased shares"),
    (r"\blawsuits?\b|\bsued\b|\blitigation\b|\blegal (?:cases?|issues?|matters?)\b", "legal proceedings litigation"),
    (r"\bcyber\w*|\bhack\w*|\bdata breach\w*|\bciso\b|\bsecurity officer\b",
     "cybersecurity chief information security officer"),
    (r"\bcompetitors?\b|\brivals?\b|\bcompet\w*", "competition competitors compete"),
    (r"\bdivisions?\b|\bbusiness (?:units?|lines?)\b|\blines of business\b", "reportable segments"),
    (r"\bfactories\b|\bplants?\b|\bmanufacturing (?:sites?|locations?)\b", "manufacturing facilities plants properties"),
    (r"\bsuppliers?\b|\bsupply chain\b|\braw materials?\b", "suppliers raw materials supply chain sources"),
    (r"\bfounded\b|\bestablished\b|\bhistory\b", "incorporated founded"),
    (r"\bceo\b|\bchief executive\b", "chief executive officer"),
    (r"\bacquisitions?\b|\bacquir\w*|\bbought\b|\btakeover\b", "acquisition acquired business combination"),
    (r"\bstores?\b|\boutlets?\b|\bwarehouses?\b|\bbranches\b", "stores locations operated"),
    (r"\bcountries\b|\bglobal (?:presence|footprint)\b|\binternational presence\b", "countries"),
]
SYNONYMS = [(re.compile(p, re.I), add) for p, add in SYNONYMS]


def synonym_terms(query):
    """10-K words matching the question's words (empty string if none)."""
    return " ".join(add for rx, add in SYNONYMS if rx.search(query))


# v2.3 "roman": common Roman Urdu words -> English 10-K words (added to both the dense and the keyword query)
ROMAN = [
    (r"\bbana(?:ti|ta|te)\b|\bbnati\b", "make manufacture products"),
    (r"\bbech(?:ti|ta|te|na)\b|\bfarokht\b", "sell sales customers"),
    (r"\bkab (?:bani|bana|qaim|shuru)\b|\bbuniyad\b", "founded incorporated"),
    (r"\bnuqsan\b|\bnuksan\b|\bkhasar[ae]\b", "loss adversely affect harm"),
    (r"\bmunaf[ae]h?\b|\bfaid[ae]\b", "profit net income"),
    (r"\ba+mdani\b|\bkamai\b", "revenue income"),
    (r"\bkharch[ae]?\b", "spending expense"),
    (r"\bmulazi?m\w*|\bmulazmeen\b", "employees"),
    (r"\bdaft[ae]r\b", "office headquarters"),
    (r"\bhiss[ae]y?\b|\bshob[ae]y?\b", "segments"),
    (r"\bmu[qk]abl[ae]\w*", "competition competitors"),
    (r"\bkhatr[ae]\w*", "risk"),
    (r"\bqarz[ae]?\b", "debt borrowings"),
    (r"\bgaa?hak\b|\bkhareedar\w*", "customers"),
]
ROMAN = [(re.compile(p, re.I), add) for p, add in ROMAN]
# "typo" does not "correct" these words as English misspellings
ROMAN_WORD = re.compile(r"^(?:kitn[aie]|kahan|kaise|kyun|banati|banata|banate|bechti|bechta|bechte|karti|karta|karte|"
                        r"karein|karen|nuqsan|nuksan|munafa|munafe|aamdani|amdani|kharch\w*|mulazim\w*|mulazmeen|"
                        r"daftar|hisse|shobay|muqabla|mukabla|khatra|khatre|qarza|thein|thiin|wapas|zyada|kitne)$", re.I)


def roman_terms(query):
    return " ".join(add for rx, add in ROMAN if rx.search(query))


# v2.3 "words": like synonyms (keyword query only), more everyday user words
WORDS = [
    (r"\blay ?offs?\b|\blaid off\b|\bjob cuts?\b|\bcut(?:ting)? jobs\b|\bdownsiz\w*|\bfir(?:e|ed|ing) (?:staff|employees|workers)\b",
     "restructuring reduction workforce severance"),
    (r"(?<!gross )(?<!operating )(?<!segment )\bprofits?\b(?! (?:sharing|margin))|\bearn(?:ed|s)?\b(?! per)",
     "net income earnings"),
    (r"\blos(?:e|t|ing) money\b|\bunprofitable\b", "net loss"),
    (r"\bpay ?outs?\b|\bpaid (?:out )?to (?:shareholders|investors)\b", "dividends paid"),
    (r"\bgreen\b|\bclimate\b|\bcarbon\b|\bnet[- ]zero\b|\beco[- ]friendly\b", "sustainability greenhouse gas emissions climate"),
    (r"\bboss\b|\bwho runs\b|\bin charge of\b", "chief executive officer"),
]
WORDS = [(re.compile(p, re.I), add) for p, add in WORDS]


def words_terms(query):
    return " ".join(add for rx, add in WORDS if rx.search(query))


# v2.3 "intent": which part of the filing a question is about -> its chunks get an extra vote (like stmt). Bits: 1 = Item 1 Business
# overview / products / strategy, 2 = MD&A overview, 4 = signature of the auditor's report ("/s/ ... LLP").
INTENT_BUSINESS = re.compile(
    r"\bwhat (?:does|do|did)\b[^?]{0,50}\b(?:make|makes|sell|sells|produce|produces|offer|offers|manufactur\w*)\b|"
    r"\bwhat (?:kinds?|types?|sorts?) of (?:products?|business(?:es)?|services?|company)\b|\bwhat (?:products?|services?)\b|"
    r"\bwhat (?:is|are)\b[^?]{0,40}\b(?:main |core )?(?:business|products?|services?)\b|\bmake (?:most of )?(?:its |their )?"
    r"(?:money|revenue)\b|\bsources? of revenue\b|\brevenue (?:sources?|streams?)\b|\bbusiness model\b|"
    r"\bdescribe\b[^?]{0,40}\bbusiness\b|\b(?:company|business) overview\b|\bbana(?:ti|ta|te)\b|\bbech(?:ti|ta|te)\b|"
    r"\bkaam kar(?:ti|ta|te)\b|\bkarobar\b", re.I)
INTENT_STRATEGY = re.compile(
    r"\bgrow(?:th|ing)?\b|\bexpan(?:d|sion)\b|\bstrateg\w*|\b(?:business|growth|expansion) plans?\b|\bplans? to\b|"
    r"\bhow did\b[^?]{0,40}\b(?:do|perform|go)\b|\b(?:overall|financial) performance\b|\bhighlights?\b|\boutlook\b", re.I)
INTENT_AUDITOR = re.compile(r"\baudit(?:or|ors|ed|s)?\b|\baccounting firm\b", re.I)


def intent_bits(query):
    b = 0
    if INTENT_BUSINESS.search(query):
        b |= 1
    if INTENT_STRATEGY.search(query):
        b |= 1 | 2
    if INTENT_AUDITOR.search(query):
        b |= 4
    return b


BIZ_ITEM = re.compile(r"\bitems?\s*1(?![0-9a-z]).{0,25}\bbusiness\b", re.I)
BUSINESS_HEAD = re.compile(r"^\s*(?:business|general|overview|our business|business overview|company overview|the company|"
                           r"our company|description of (?:the )?business|products(?: and services)?|our products|"
                           r"strategy|our strategy|business strategy|who we are)\b", re.I)
MDA = re.compile(r"management['’]?s\s+discussion|results of operations", re.I)
MDA_OVERVIEW = re.compile(r"\b(?:overview|executive (?:summary|overview)|highlights|business outlook|outlook|strategy|"
                          r"our business|summary of results|key (?:developments|events|trends))\b", re.I)
NOT_OVERVIEW_ANY = re.compile(r"risk factors|item\s*1a\b|\bnotes? to (?:the )?(?:consolidated )?financial|accounting polic|"
                              r"report of independent|controls and procedures|\bexhibits?\b|\bsignatures?\b|forward[- ]looking|"
                              r"financial statements and supplementary", re.I)
NOT_OVERVIEW_EL = re.compile(r"^\s*(?:item\s*\w{1,3}\s*[\.:\-–—]?\s*)?(?:risk factors|legal proceedings|properties|"
                             r"(?:information about )?(?:our )?executive officers|available information|competition|"
                             r"human capital|employees|seasonality|backlog|raw materials|intellectual property|patents|"
                             r"trademarks|environmental|government regulation|regulation|cybersecurity|special note|"
                             r"unresolved staff comments|mine safety)", re.I)
AUDIT_SIG = re.compile(r"/s/\s*[A-Z][A-Za-z&.,'’\- ]{1,60}?\bL\.?L\.?P\b")


def section_bits(m):
    """Chunk kind for v2.3 "intent" (built once into flags.npz)."""
    parts = [p.strip() for p in section_str(m).split(" > ") if p.strip()]
    path = " > ".join(parts)
    pages = m.get("page_numbers") or []
    bits = 0
    if not NOT_OVERVIEW_ANY.search(path) and not any(NOT_OVERVIEW_EL.search(p) for p in parts):
        if any(BIZ_ITEM.search(p) for p in parts):
            bits |= 1
        elif pages and min(pages) <= 15 and not MDA.search(path) and any(BUSINESS_HEAD.search(p) for p in parts):
            bits |= 1
        if MDA.search(path) and parts and MDA_OVERVIEW.search(parts[-1]):
            bits |= 2
    if m.get("chunk_type") != "table" and AUDIT_SIG.search(m.get("text") or ""):
        bits |= 4
    return bits


# v2.3 "tickers": these tickers are also common words -> a company only in CAPITALS (PH, NOW, HD ...). ticker -> name
TICKER_NAMES = {"ph": "parker hannifin", "now": "servicenow", "crm": "salesforce", "hd": "home depot", "cost": "costco",
                "cl": "colgate palmolive", "ba": "boeing", "ame": "ametek", "sq": "block", "xyz": "block"}


def new_company_tickers():
    """{ticker (lower case): clean company name} for the 60 companies added in v2 (add_companies.py).
    Found by the v2 test set (27 Dec 2026): 16 of its 26 misses were ticker questions ("Which firm audited LOW
    in 2022?") because only the first 50 companies' tickers were known."""
    try:
        from add_companies import NEW_COMPANIES
    except Exception:                                            # noqa: BLE001  (file missing -> no extra tickers)
        return {}
    out = {}
    for name, ticker, _ in NEW_COMPANIES:
        clean = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9& ]+", " ", re.sub(r"\(.*?\)", "", name).lower())).strip()
        for t in {ticker, "FI" if ticker == "FISV" else ticker}:
            out[t.lower()] = clean
    return out


# v2.2 "stem": word stem (employees -> employ). Keyword search only, on the query side; the index is unchanged.
_SUFFIXES = ("ations", "ation", "ments", "ment", "ings", "ing", "ers", "ees", "ed", "es", "er", "ee", "s", "ly")


def stem(w):
    """Chhota sa stemmer: employs/employed/employees/employment -> employ, countries -> country, acquired -> acquir."""
    if len(w) < 5 or not w.isalpha():
        return w
    for _ in range(2):
        if len(w) > 5 and w.endswith(("ies", "ied")):
            w = w[:-3] + "y"
            continue
        for s in _SUFFIXES:
            if w.endswith(s) and len(w) - len(s) >= 5:
                if s == "es" and not re.search(r"(?:s|x|z|ch|sh)es$", w):
                    continue                                   # stores -> store (not stor), taxes -> tax
                if s == "s" and w.endswith("ss"):
                    continue                                   # business, loss, process -> waise hi
                w = w[:-len(s)]
                break
        else:
            break
    if len(w) > 5 and w.endswith("e"):
        w = w[:-1]                                             # acquire -> acquir (same as acquired)
    return w


# v2.2 "names": "Dell Technologies", "Lockheed Martin Corporation" -> the full name is removed from the search words
LEGAL_SUFFIX = (r"(?:,?\s+(?:inc|corp|corporation|co|company|plc|ltd|technologies|technology|holdings|group|"
                r"incorporated|international|industries)\b\.?)?")
OLD_LEGAL_SUFFIX = r"(?:,?\s+(?:inc|corp|corporation|co|company|plc|ltd)\b\.?)?"


# ----------------------------------------------------------------------
# v2.4 "heading": when the question holds a section TITLE ("Management's Discussion and Analysis...", "Risk Factors",
# "Human Capital Resources") or "Item 7" -- that section's chunks get an extra vote and its FIRST chunk ranks
# top. Before, the retriever searched chunk text only, so heading questions brought up chunks
# whose text mentions the title as a cross-reference ("see Item 7, Management's Discussion..."),
# and the section's real first page (where the heading is) never came up (confirmed on Amazon 2022 page 26).
# ----------------------------------------------------------------------
HEAD_VERSION = 1
HEAD_FILLER = {
    "tell", "me", "about", "the", "of", "in", "for", "a", "an", "and", "or", "what", "is", "are", "does", "do",
    "say", "says", "said", "describe", "explain", "discuss", "summarize", "summary", "give", "show",
    "section", "item", "part", "report", "annual", "10", "k", "10k", "filing", "fiscal", "year", "years",
    "company", "companys", "its", "their", "please", "can", "you", "how", "on", "to", "from", "with", "by", "at",
    "as", "that", "this", "which", "be", "was", "were", "it", "under", "per", "according", "according", "did",
    "has", "have", "had", "there", "any", "all", "some", "i", "want", "know", "read", "find", "information",
    "details", "detail", "regarding", "related", "overview", "brief", "briefly", "mention", "mentioned", "write",
}
HEAD_ITEM = re.compile(r"\bitem\s*(\d{1,2})\s*([a-c])?\b", re.I)
HEAD_MDA = re.compile(r"\bmd\s*&\s*a\b|\bmda\b", re.I)
# Standard 10-K Item titles: in many filings the top element of the hierarchy is just "Item 7." (the title is on
# a separate line), so a title in the question finds the section by its Item number. Titles of 2+ words only.
CANON_ITEMS = [
    ("1a", "Risk Factors"), ("1b", "Unresolved Staff Comments"), ("3", "Legal Proceedings"),
    ("4", "Mine Safety Disclosures"), ("5", "Market for Registrant's Common Equity"),
    ("5", "Market for Registrant's Common Equity, Related Stockholder Matters and Issuer Purchases of Equity Securities"),
    ("6", "Selected Financial Data"),
    ("7", "Management's Discussion and Analysis"),
    ("7", "Management's Discussion and Analysis of Financial Condition and Results of Operations"),
    ("7a", "Quantitative and Qualitative Disclosures About Market Risk"),
    ("8", "Financial Statements and Supplementary Data"),
    ("9", "Changes in and Disagreements with Accountants on Accounting and Financial Disclosure"),
    ("9a", "Controls and Procedures"), ("9b", "Other Information"),
    ("10", "Directors, Executive Officers and Corporate Governance"), ("11", "Executive Compensation"),
    ("12", "Security Ownership of Certain Beneficial Owners and Management"),
    ("13", "Certain Relationships and Related Transactions, and Director Independence"),
    ("14", "Principal Accountant Fees and Services"), ("15", "Exhibits and Financial Statement Schedules"),
]


def head_tokens(text):
    """Words for heading matching: lower case, apostrophes removed (management's -> managements)."""
    return re.findall(r"[a-z0-9]+", (text or "").lower().replace("'", "").replace("\u2019", ""))


def head_key(title):
    """The 'meaning' of a section element (filler words removed): a frozenset, or None if fewer than 2 words remain."""
    toks = frozenset(t for t in head_tokens(title) if t not in HEAD_FILLER)
    return toks if 2 <= len(toks) <= 10 else None


def head_item_id(top_element):
    """'Item 7.' / 'Item 7A - ...' -> '7' / '7a'; otherwise None."""
    m = HEAD_ITEM.match((top_element or "").strip())
    return (m.group(1) + (m.group(2) or "")).lower() if m else None


class Retriever:

    RECENCY_KEYWORDS = re.compile(
        r"\b(most recent|latest|current|this year|last fiscal year|newest|up[- ]to[- ]date)\b", re.IGNORECASE)
    RECENCY_V2 = re.compile(                                                    # v2.2 "recency"
        r"\b(most recent|latest|current(?:ly)?|this year|last fiscal year|newest|up[- ]to[- ]date|now|today|"
        r"nowadays|these days|at present|presently|recent(?:ly)?)\b", re.IGNORECASE)
    # "2024", "FY2024", "in 2020, Kennametal" (comma after the year) -- but not "2,020,000" / "$2,019"
    YEAR_PATTERN = re.compile(r"(?<![\d,.$])(?:19|20)\d{2}(?!\d|,\d)")
    # "FY22", "FY 22", "FY'22" -> 2022. Analysts write years this way (FinanceBench AMD questions); without it the
    # year filter was skipped and filings from other years were retrieved.
    FY_SHORT = re.compile(r"\bFY\s*['’]?(\d{2})(?!\d)", re.I)
    FRESH_POOL = 3          # "fresh": extra vote for this many best chunks of the newest 10-K
    EXPAND_MAX = 3200       # "expand": previous + main + next chunk, at most this many characters
    FUZZY_CUTOFF = 0.85     # "names": how close a misspelling must be (1.0 = identical)
    FUZZY_MAX_DF = 30       # a word in more chunks than this is a real English word, not a misspelt name

    # Check on the dense cosine (not the RRF score). The model changed (bge-small), so re-check it in the evaluation:
    # if valid questions also get "not found", lower this towards 0.50.
    MIN_CONFIDENCE_SCORE = 0.58
    RRF_K = 60
    POOL = 50
    STMT_POOL = 10
    INTENT_POOL = 5         # "intent": extra vote for this many best chunks of the right part
    HEAD_POOL = 8           # "heading": vote for this many first chunks of the section (page order)
    HEAD_WEIGHT = 3         # "heading": that vote this many times (dense and keyword can both land on cross-references)
    RERANK_POOL = 30        # RERANK=all|text: the cross-encoder re-scores this many candidates (reranker.py)
    TYPO_CUTOFF = 0.85      # "typo": how close a word must be (difflib ratio)
    TYPO_MIN_DF = 20        # "typo": replace only with words found in at least this many chunks

    WELL_KNOWN_COMPANIES = [
        "tesla", "microsoft", "jpmorgan", "citigroup", "pfizer", "coca-cola", "costco", "cvs", "disney",
        "amazon", "google", "alphabet", "nvidia", "walmart", "netflix", "intel", "ibm", "oracle", "exxon",
        "starbucks", "mcdonald", "ford", "general motors", "boeing", "apple", "meta platforms", "facebook",
    ]

    def __init__(self, store_dir="STAGE_1/vector_store"):
        d = Path(store_dir)
        if not (d / "index.faiss").exists():
            raise SystemExit(f"Index not found: {d.resolve()}  (run build_embeddings.py first)")
        print("Loading FAISS index and metadata...")
        cfg = json.loads((d / "config.json").read_text(encoding="utf-8"))
        # INDEX_MMAP=1: read the vectors from disk on demand instead of loading ~350 MB into memory (same results)
        flags = faiss.IO_FLAG_MMAP if os.environ.get("INDEX_MMAP") == "1" else 0
        self.index = faiss.read_index(str(d / "index.faiss"), flags)
        L = np.load(d / "light.npz")
        self.names = cfg["companies"]
        self.type_names = cfg["type_names"]
        self.ccode, self.year, self.tcode = L["company"], L["year"], L["type"]
        self.gid, self.offset = L["gid"], L["offset"]
        self.N = len(self.offset)
        if self.index.ntotal != self.N:
            raise SystemExit("Index and metadata sizes do not match -- run build_embeddings.py again.")
        self._mf = open(d / "meta.jsonl", "rb")
        print("Loading keyword (BM25) index...")
        self.X = sp.load_npz(d / "bm25.npz").tocsc()
        self.dl = np.load(d / "doclen.npy")
        self.vocab = json.loads((d / "bm25_vocab.json").read_text(encoding="utf-8"))
        self.avgdl = float(self.dl.mean())
        self.df = np.diff(self.X.indptr)
        self.stmt, self.clutter, self.sect = self._load_flags(d)

        self.embedder = EmbeddingIndexBuilder(cfg["model"])
        self.features = dict(FEATURES)
        self._qcache = {}

        self.known_companies = sorted(self.names)
        self.latest_year_by_company = {}
        for ci, n in enumerate(self.names):
            ys = self.year[self.ccode == ci]
            ys = ys[ys > 0]
            if ys.size:
                self.latest_year_by_company[n] = int(ys.max())
        self.global_latest_year = max(self.latest_year_by_company.values()) if self.latest_year_by_company else None
        self._years_by_company = {n: sorted({int(y) for y in set(self.year[self.ccode == ci].tolist()) if y > 0})
                                  for ci, n in enumerate(self.names)}
        self._latest_arr = np.array([self.latest_year_by_company.get(n, 0) for n in self.names], dtype=np.int16)
        self._stem_ids = None                    # "stem": built on first use (stem -> vocab ids)
        self._typo_idx = None                    # "typo": built on first use (first letter -> common words)
        self._head = None                        # "heading": built on first use (section-title index)
        self._store_dir = d
        self._build_aliases()

    def _meta(self, i):
        self._mf.seek(int(self.offset[i]))
        return json.loads(self._mf.readline())

    def _chunk_meta(self, g):
        """Metadata of chunk number g (gid), or None."""
        if g < 0:
            return None
        i = int(np.searchsorted(self.gid, g))
        if i >= self.N or int(self.gid[i]) != g:
            return None
        return self._meta(i)

    @staticmethod
    def _join(a, b):
        """Join two chunks; when the next starts with the end of the previous one (overlap), it is not repeated."""
        probe = b[:60]
        if len(probe) >= 20:
            p = a.rfind(probe, max(0, len(a) - 1500))
            if p >= 0 and a[p:] == b[:len(a) - p]:
                return a + b[len(a) - p:]
        return a + "\n" + b

    ANNOUNCES = re.compile(r"\b(?:as follows|following tables?|tables? below|summarized below)\b", re.I)
    NOT_TELLING = set("what were was the and for with from that this how much many did does have has compare compared versus "
                      "between fiscal year years million billion company its their which who when where total value values "
                      "amount tell about show give".split())

    def announced_tables(self, question, results, limit=2, reach=8):
        """The table a found paragraph announces ("The fair value of our pension plan assets by major category ... is as
        follows:") when the search brought the paragraph and not the table: Textron's plan assets (M011, 29 Dec 2026)
        carry the title "Non-U.S. Plan Assets" and rows named only "Domestic" and "International". Looks at the next
        table chunks of the same filing on the same or the next page; a table must hold at least three of the
        question's telling words. The results themselves stay as they are, so retrieval scores do not change."""
        telling = {w[:-1] if w.endswith("s") else w for w in re.findall(r"[a-z]{4,}", (question or "").lower())}
        telling -= self.NOT_TELLING | {w for r in results for w in re.findall(r"[a-z]{4,}", r["company"].lower())}
        have, found = {g for r in results for g in r.get("gids") or []}, {}
        for r in results:
            if r.get("chunk_type") == "table" or not r.get("gids") or not self.ANNOUNCES.search(r["text"] or ""):
                continue
            pages, home = set(r.get("page_numbers") or []), self._chunk_meta(r["gids"][0])
            pages |= {max(pages) + 1} if pages else set()
            for g in range(max(r["gids"]) + 1, max(r["gids"]) + 1 + reach):
                m = None if g in have or g in found else self._chunk_meta(g)
                if not m or m.get("chunk_type") != "table" or not home or m.get("file") != home.get("file") \
                        or not pages & set(m.get("page_numbers") or []):
                    continue
                text = (m.get("text") or "").lower()
                hits = sum(1 for w in telling if w in text)
                if hits >= 3:
                    found[g] = (hits, {"score": r.get("score"), "company": m["company"],
                                       "company_display": display_name(m["company"]), "year": m["year"],
                                       "section_path": m["section_path"], "page_numbers": m["page_numbers"],
                                       "chunk_type": "table", "text": m["text"], "gids": [g], "announced": True})
        return [x for _, x in sorted(found.values(), key=lambda t: -t[0])[:limit]]

    def _expanded_text(self, doc, m, covered=()):
        """"expand": the previous and next chunk of the same file and section (at most EXPAND_MAX characters).
        A neighbour already shown with a higher result (covered) is not repeated.
        Returns (text, chunk numbers used, all page numbers)."""
        g, text = int(self.gid[doc]), m["text"] or ""
        used, pages = {g}, list(m.get("page_numbers") or [])
        prev, nxt = self._chunk_meta(g - 1), self._chunk_meta(g + 1)
        same = lambda x: x and x.get("file") == m.get("file") and x.get("section_path") == m.get("section_path")
        room = max(0, self.EXPAND_MAX - len(text)) // 2
        if room < 200:
            return text, used, pages
        if same(prev) and (g - 1) not in covered:
            joined = self._join(prev["text"] or "", text)
            head = joined[:len(joined) - len(text)]
            text = (("... " + head[-room:]) if len(head) > room else head) + text
            used.add(g - 1)
            pages += prev.get("page_numbers") or []
        if same(nxt) and (g + 1) not in covered:
            joined = self._join(m["text"] or "", nxt["text"] or "")
            tail = joined[len(m["text"] or ""):]
            text = text + ((tail[:room] + " ...") if len(tail) > room else tail)
            used.add(g + 1)
            pages += nxt.get("page_numbers") or []
        return text, used, sorted(set(pages))
        if same(prev):
            joined = self._join(prev["text"] or "", text)
            head = joined[:len(joined) - len(text)]
            text = (("... " + head[-room:]) if len(head) > room else head) + text
        if same(nxt):
            joined = self._join(m["text"] or "", nxt["text"] or "")
            tail = joined[len(m["text"] or ""):]
            text = text + ((tail[:room] + " ...") if len(tail) > room else tail)
        return text

    @staticmethod
    def _rules_sig():
        """Fingerprint of the flag rules: when a rule (regex / function) changes, the old flags.npz becomes invalid."""
        parts = [p.pattern for p in (STMT_TITLE, SUBTITLE, NOT_STMT, BAD_SUFFIX, TABLE_TITLE, ITEM_TITLES, EXH_LEAF,
                                     BIG_NUM, PAGE_LINE, ITEM_TOKEN, XBRL_DOC, ROMAN_ITEM, CONS_STMT,
                                     INC_REF, EXHIBIT_REF, FORM_REF, BIZ_ITEM, BUSINESS_HEAD, MDA, MDA_OVERVIEW,
                                     NOT_OVERVIEW_ANY, NOT_OVERVIEW_EL, AUDIT_SIG)]
        try:
            parts += [inspect.getsource(f) for f in (statement_type, _stmt_code, clutter_reason, section_bits)]
        except (OSError, TypeError):
            pass
        return zlib.crc32("\x00".join(parts).encode("utf-8"))

    def _load_flags(self, d):
        """Per chunk: statement type (0-4) and clutter (True/False). Built once into flags.npz."""
        mp, fp = d / "meta.jsonl", d / "flags.npz"
        key = f"{FLAGS_VERSION}|{self._rules_sig()}|{mp.stat().st_size}|{self.N}"
        if fp.exists():
            try:
                with np.load(fp) as z:                # 'with' -> the file is closed on Windows
                    if str(z["key"]) == key and "sect" in z.files:
                        return z["stmt"].copy(), z["clutter"].copy(), z["sect"].copy()
            except Exception:
                pass
        print("First run: building chunk flags (table of contents? financial statement?) -- once only...")
        t0 = time.time()
        stmt = np.zeros(self.N, dtype=np.int8)
        clut = np.zeros(self.N, dtype=bool)
        sect = np.zeros(self.N, dtype=np.int8)
        last_g, last = None, (0, False, 0)
        with open(mp, "rb") as fh:
            for i, line in enumerate(fh):
                g = int(self.gid[i])
                if g != last_g:                       # all pieces (windows) of a chunk share the same flags
                    m = json.loads(line)
                    last = (statement_type(m), clutter_reason(m) is not None, section_bits(m))
                    last_g = g
                stmt[i], clut[i], sect[i] = last
        np.savez(fp, key=np.array(key), stmt=stmt, clutter=clut, sect=sect)
        print(f"  ho gaya ({time.time() - t0:.0f} sec): statement tukde {int((stmt > 0).sum())}, "
              f"fehrist/exhibit tukde {int(clut.sum())}, overview tukde {int(((sect & 3) > 0).sum())}, "
              f"auditor signature {int(((sect & 4) > 0).sum())}  -> {fp.name}")
        return stmt, clut, sect

    # ------------------------------------------------------------------
    # v2.4 "heading": section-title index (built once into headings.json)
    # ------------------------------------------------------------------
    def _load_headings(self):
        if self._head is not None:
            return self._head
        d = self._store_dir
        mp, hp = d / "meta.jsonl", d / "headings.json"
        key = f"{HEAD_VERSION}|{mp.stat().st_size}|{self.N}"
        data = None
        if hp.exists():
            try:
                data = json.loads(hp.read_text(encoding="utf-8"))
                if data.get("key") != key:
                    data = None
            except Exception:
                data = None
        if data is None:
            print("First run: building the section-title index -- once only...")
            t0 = time.time()
            paths, pid, page0 = {}, np.zeros(self.N, dtype=np.int32), np.zeros(self.N, dtype=np.int32)
            last_g, last = None, (0, 0)
            with open(mp, "rb") as fh:
                for i, line in enumerate(fh):
                    g = int(self.gid[i])
                    if g != last_g:
                        m = json.loads(line)
                        sp = (m.get("section_path") or "").split(" | ")[0].strip()
                        pg = m.get("page_numbers") or []
                        last = (paths.setdefault(sp, len(paths)), int(min(pg)) if pg else 0)
                        last_g = g
                    pid[i], page0[i] = last
            data = {"key": key, "paths": [None] * len(paths), "pid": pid.tolist(), "page0": page0.tolist()}
            for sp, j in paths.items():
                data["paths"][j] = sp
            hp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            print(f"  ho gaya ({time.time() - t0:.0f} sec): {len(paths)} alag section paths -> {hp.name}")
        paths = data["paths"]
        pid = np.asarray(data["pid"], dtype=np.int32)
        page0 = np.asarray(data["page0"], dtype=np.int32)
        # per path: element keys and the Item id of the top element
        elem_paths = {}                      # frozenset(tokens) -> set(path ids)
        elem_label = {}                      # frozenset(tokens) -> the title as written (for display)
        item_paths = {}                      # '7' -> set(path ids)
        for j, sp in enumerate(paths):
            elems = [e.strip() for e in sp.split(" > ") if e.strip()]
            if not elems:
                continue
            iid = head_item_id(elems[0])
            if iid:
                item_paths.setdefault(iid, set()).add(j)
            for e in elems:
                k = head_key(e)
                if k:
                    elem_paths.setdefault(k, set()).add(j)
                    elem_label.setdefault(k, e)
        for iid, title in CANON_ITEMS:       # standard title -> all paths of that Item
            k = head_key(title)
            if k and iid in item_paths:
                elem_paths.setdefault(k, set()).update(item_paths[iid])
                elem_label[k] = f"Item {iid.upper()} ({title})"
        first = np.ones(self.N, dtype=bool)  # several pieces of one chunk -> only the first
        first[1:] = self.gid[1:] != self.gid[:-1]
        self._head = {"paths": paths, "pid": pid, "page0": page0, "elem": elem_paths, "label": elem_label,
                      "item": item_paths, "first": first}
        return self._head

    def _heading_match(self, query, comps, typos=()):
        """Does the question hold a section title / Item N? -> (label, set(path ids)) or None. Conservative: ALL
        meaningful title words are in the question, and the title has 3+ words or the question holds nothing else."""
        H = self._load_headings()
        q = set(head_tokens(query))
        for c in list(comps) + list(typos):
            q -= set(head_tokens(c)) | set(head_tokens(display_name(c))) | set(head_tokens(re.sub(r"\(.*?\)", "", c)))
        q -= {t for t in q if t.isdigit() and len(t) == 4}          # years
        qc = {t for t in q if t not in HEAD_FILLER}
        best, best_label = None, None
        for k, pids in H["elem"].items():
            if k <= q and (len(k) >= 3 or qc <= k):
                if best is None or len(k) > len(best):
                    best, best_label = k, pids
        if best is not None:
            return H["label"].get(best, " ".join(sorted(best))), best_label
        m = HEAD_ITEM.search(query)
        iid = (m.group(1) + (m.group(2) or "")).lower() if m else ("7" if HEAD_MDA.search(query) else None)
        if iid and iid in H["item"]:
            return f"Item {iid.upper()}", H["item"][iid]
        return None

    # ------------------------------------------------------------------
    # company / year detection
    # ------------------------------------------------------------------
    def _build_aliases(self):
        first = {}
        for n in self.known_companies:
            clean = re.sub(r"\(.*?\)", "", n).strip().lower()
            w = re.findall(r"[a-z0-9&]+", clean)
            first.setdefault(w[0] if w else clean, set()).add(n)
        self.aliases = {}
        for n in self.known_companies:
            clean = re.sub(r"\(.*?\)", "", n).strip().lower()
            clean = re.sub(r"[^a-z0-9& ]+", " ", clean).strip()
            self.aliases[clean] = {n}
            w = re.findall(r"[a-z0-9&]+", clean)
            if w and len(w[0]) >= 3 and len(first[w[0]]) == 1 and w[0] not in NO_FIRST_WORD:
                self.aliases[w[0]] = {n}
            m = re.search(r"\((.*?)\)", n)
            if m and len(m.group(1)) >= 2:
                self.aliases[m.group(1).lower()] = {n}
        for a, target in {**CN.ALIASES, **EXTRA_ALIASES}.items():     # everyday names: Wendy's, ExxonMobil, P&G
            if target in self.known_companies:
                self.aliases[a] = self.aliases.get(a, set()) | {target}
        for n, dn in DISPLAY_NAMES.items():              # "Kimberly-Clark", "Watts Water Technologies" ...
            if n in self.known_companies:
                dclean = re.sub(r"[^a-z0-9& ]+", " ", re.sub(r"\(.*?\)", "", dn).lower())
                dclean = re.sub(r"\s+", " ", dclean).strip()
                if dclean:
                    self.aliases[dclean] = self.aliases.get(dclean, set()) | {n}
        self._compact = {re.sub(r"[^a-z0-9]", "", a) for a in self.aliases}
        # "names": only names of 5+ letters are matched for misspellings (not short ones like dell, nike)
        self._fuzzy_keys = sorted(a for a in self.aliases if len(a) >= 5 and not re.search(r"\d", a))
        # v2.3 "tickers": common-word tickers in CAPITALS only (not in the fuzzy / compact list)
        self._upper_only = set()
        for t, nm in TICKER_NAMES.items():
            ns = self.aliases.get(nm)
            if ns and t not in self.aliases:
                self.aliases[t] = set(ns)
                self._upper_only.add(t)
        # v2 (110 companies): the tickers of the 60 added companies. Many are also words (LOW, UPS, MA, V, DIS,
        # COP, EA, YUM), so all of them count only in CAPITALS, like TICKER_NAMES above.
        for t, nm in new_company_tickers().items():
            ns = self.aliases.get(nm)
            if ns and t not in self.aliases:
                self.aliases[t] = set(ns)
                self._upper_only.add(t)
        for c, target in CN.CAPS.items():                  # NYT, FIS, UPS, SLB: only in capitals
            t = c.lower()
            if target in self.known_companies and t not in self.aliases:
                self.aliases[t] = {target}
                self._upper_only.add(t)

    def _detect_companies(self, query):
        # two forms of the question: apostrophes dropped ("Wendy's" -> wendys, as the data spells it) and the
        # possessive dropped ("Nike's" -> nike); accents removed ("Estée" -> estee). See company_names.py.
        qs = [f" {v} " for v in CN.normalize(query)]
        tick = self.features.get("tickers", True)
        found, small = set(), set()
        for a, ns in self.aliases.items():
            if a and any(re.search(r"\b" + re.escape(a) + r"\b", q) for q in qs):
                if a in getattr(self, "_upper_only", ()):           # "PH" yes, "ph" / "Ph" no
                    if not tick or not re.search(r"(?<![A-Za-z0-9])" + re.escape(a.upper()) + r"(?![A-Za-z0-9])", query):
                        continue
                elif a in AMBIGUOUS and not re.search(r"\b(?:" + re.escape(a.capitalize()) + "|" + re.escape(a.upper()) + r")\b", query):
                    if not (tick and re.search(r"\b" + re.escape(a) + r"['’]s\b", query, re.I)):
                        continue                     # "block of shares" -> not the Block company;  "nike's" -> Nike
                elif a in SMALL_WORDS and not re.search(r"\b(?:" + a.capitalize() + "|" + a.upper() + r")\b|\b" + a + r"['’]s\b"
                                                        r"|(?:\b(?:and|or|vs\.?|versus|than|with)|,)\s+" + a + r"\b(?!\s+[a-z]+ing\b)|\b"
                                                        + a + r"\s+(?:and|or|vs\.?|versus)\b", query):
                    small |= ns
                    continue
                found |= ns
        return found or small

    def _detect_company(self, query):          # legacy name (one company or None)
        f = self._detect_companies(query)
        return sorted(f)[0] if len(f) == 1 else None

    def _mentions_unknown_company(self, query, extended=False):
        q = query.lower()
        if not extended:                                          # v2.1 jaisa
            for name in self.WELL_KNOWN_COMPANIES:
                if re.search(r"\b" + re.escape(name) + r"\b", q):
                    if self._detect_companies(name.title()):      # in the index under some name (Alphabet = Google)
                        continue
                    return name
            return None
        for name in self.WELL_KNOWN_COMPANIES + MORE_UNKNOWN_COMPANIES:
            if re.search(r"(?<![\w&])" + re.escape(name) + r"(?![\w&])", q):
                if self._detect_companies(name.title()) or self._detect_companies(name):   # in the index
                    continue
                return name
        return None

    def _fuzzy_companies(self, query):
        """"names": a misspelt company name -> an indexed company.  ("Wallmart's" -> Walmart)
        Only words that (almost) never occur in the data -- a real English word never becomes a company."""
        found, hits = set(), []
        words = re.findall(r"[A-Za-z][A-Za-z&'’.\-]+", query)
        cands = [(w, w) for w in words]
        cands += [(f"{a} {b}", f"{a} {b}") for a, b in zip(words, words[1:])]      # two-word names
        for raw, w in cands:
            c = re.sub(r"(?:['’]s|['’])$", "", w).lower().strip(".-")
            if len(c) < 5 or c in STOP_ENTITY or c in self.aliases:
                continue
            if " " not in c:
                j = self.vocab.get(c)
                df = int(self.df[j]) if j is not None else 0
                if df > self.FUZZY_MAX_DF:
                    continue
            else:
                df = 0
            best, score = None, 0.0
            for key in self._fuzzy_keys:
                if (" " in key) != (" " in c) or abs(len(key) - len(c)) > 3:
                    continue
                s = difflib.SequenceMatcher(None, c, key).ratio()
                if s > score:
                    best, score = key, s
            if best and (score >= self.FUZZY_CUTOFF or
                         (score >= 0.80 and df == 0 and c[0] == best[0] and abs(len(c) - len(best)) <= 1)):
                found |= self.aliases[best]
                hits.append(re.sub(r"(?:['’]s|['’])$", "", raw))
        return found, hits

    def _is_known_name(self, e):
        if self._detect_companies(e):
            return True
        ce = re.sub(r"[^a-z0-9]", "", e.lower())          # "Service Now" = servicenow, "Walmart Inc" = walmart
        return any(ce == a or (len(a) >= 4 and ce.startswith(a)) for a in self._compact)

    def _unknown_subject(self, query):
        """A capitalised subject name that is not in the index -> that name. (Only when no indexed company was found.)"""
        for rx in SUBJECT_RES:
            for m in rx.finditer(query):
                words = re.sub(r"(?:['’]s|['’])$", "", m.group("e")).strip(" .,;:").split()
                while words and words[0].lower().strip(".,") in STOP_ENTITY:      # "What", "The" ...
                    words = words[1:]
                while words and words[-1].lower() in {"of", "and", "&", "the"}:
                    words = words[:-1]
                e = " ".join(words)
                if len(e) < 2 or all(w.lower().strip(".,") in STOP_ENTITY for w in words) or self._is_known_name(e):
                    continue
                return e
        return None

    def _fix_typos(self, query, skip=()):
        """"typo": a word of 5+ letters that never occurs in the data and is very close to a common word (TYPO_MIN_DF+
        chunks) is replaced by it: proft -> profit, reserch -> research. Company names, CAPITALISED words
        (tickers) and Roman Urdu are left alone. Returns (new question, {old: new})."""
        if self._typo_idx is None:
            ti = {}
            for v, j in self.vocab.items():
                if len(v) >= 4 and v.isalpha() and self.df[j] >= self.TYPO_MIN_DF:
                    ti.setdefault(v[0], []).append(v)
            self._typo_idx = ti
        skip = {w.lower() for s in skip for w in re.findall(r"[A-Za-z]+", s)}
        fixes = {}
        for w in set(re.findall(r"[A-Za-z]{5,}", query)):
            lw = w.lower()
            if w.isupper() or lw in self.vocab or lw in self.aliases or lw in skip or ROMAN_WORD.match(lw):
                continue
            cands = [v for v in self._typo_idx.get(lw[0], ()) if abs(len(v) - len(lw)) <= 2]
            cut = self.TYPO_CUTOFF if len(lw) > 5 else 0.9           # short word: needs a closer match (thier != tier)
            best = difflib.get_close_matches(lw, cands, n=3, cutoff=cut)
            if best:
                sc = [difflib.SequenceMatcher(None, lw, b).ratio() for b in best]
                keep = [b for b, x in zip(best, sc) if x >= sc[0] - 0.05][:2]   # two near-equal ones: distributes distributors
                fixes[w] = " ".join(keep)
        if not fixes:
            return query, {}
        return re.sub(r"[A-Za-z]{5,}", lambda mm: fixes.get(mm.group(0), mm.group(0)), query), fixes

    def _search_text(self, query, comps, years, extra=(), legal=OLD_LEGAL_SUFFIX):
        """'strip': remove company names already used as filters, the given years and words like "10-K / annual report".
        extra = misspelt names ("Wallmart") recognised by 'names' -- removed as well."""
        s = " " + query + " "
        for raw in extra:
            s = re.sub(r"(?<![A-Za-z0-9&])" + re.escape(raw) + r"(?:['’]s\b|['’])?(?![A-Za-z0-9&])", " ", s)
        if comps:
            for a in sorted((a for a, ns in self.aliases.items() if ns & comps), key=len, reverse=True):
                pat = (r"(?<![A-Za-z0-9&])" + r"[\W_]+".join(re.escape(w) for w in a.split()) +
                       legal + r"(?:['’]s\b|['’])?(?![A-Za-z0-9&])")
                s = re.sub(pat, " ", s, flags=re.I)
        for y in sorted(years or []):
            s = re.sub(r"(?:\b(?:in|for|during|of)\s+)?(?:\b(?:the\s+)?(?:fiscal(?:\s+year)?|fy)\s*)?['’]?(?<!\d)" + str(y) +
                       r"(?!\d)", " ", s, flags=re.I)
        for y in sorted(years or []):                             # "FY22" as well as "FY2022"
            s = re.sub(r"(?:\b(?:in|for|during|of|as of)\s+)?(?:\bthe\s+)?\bFY\s*['’]?" + str(y)[2:] + r"(?!\d)", " ", s,
                       flags=re.I)
        s = FILING_WORDS.sub(" ", s)
        s = re.sub(r"\s+", " ", s).strip()
        return s if re.search(r"[A-Za-z]{3,}", s) else query          # nothing left -> the original question

    # ------------------------------------------------------------------
    # dense / bm25
    # ------------------------------------------------------------------
    def _embed(self, text):
        v = self._qcache.get(text)
        if v is None:
            v = np.ascontiguousarray(self.embedder.embed_query(text), dtype=np.float32)      # (1, dim)
            if len(self._qcache) > 5000:
                self._qcache.clear()
            self._qcache[text] = v
        return v

    def _dense(self, q, k, ids):
        if ids.size == self.N:
            return self.index.search(q, k)
        ids = np.ascontiguousarray(ids, dtype=np.int64)
        params = faiss.SearchParameters()
        params.sel = faiss.IDSelectorBatch(len(ids), faiss.swig_ptr(ids))
        return self.index.search(q, k, params=params)

    def _term(self, j, k1, b):
        """BM25 part of one vocabulary word: (which chunks, what score)."""
        s, e = self.X.indptr[j], self.X.indptr[j + 1]
        rows, tf = self.X.indices[s:e], self.X.data[s:e]
        idf = np.log(1 + (self.N - self.df[j] + 0.5) / (self.df[j] + 0.5))
        return rows, idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * self.dl[rows] / self.avgdl))

    def _variants(self, w):
        """"stem": all forms of this word in the vocabulary (employ -> employ, employed, employees, employment ...)."""
        if self._stem_ids is None:
            m = {}
            for v, j in self.vocab.items():
                if len(v) >= 5 and v.isalpha():
                    m.setdefault(stem(v), []).append(j)
            self._stem_ids = m
        ids = list(self._stem_ids.get(stem(w), []))
        j = self.vocab.get(w)
        if j is not None and j not in ids:
            ids.append(j)
        return ids

    def _bm25(self, query, k1=1.5, b=0.75, use_stem=False):
        score = np.zeros(self.N, dtype=np.float32)
        done = set()
        for w in set(tok(query)):
            ids = self._variants(w) if use_stem else ([self.vocab[w]] if w in self.vocab else [])
            key = tuple(sorted(ids))
            if not ids or key in done:                # "employ" and "employees" both in the question -> once only
                continue
            done.add(key)
            if len(ids) == 1:
                rows, c = self._term(ids[0], k1, b)
                score[rows] += c
                continue
            g = np.zeros(self.N, dtype=np.float32)    # several forms of one word: the best form per chunk
            for j in ids:
                rows, c = self._term(j, k1, b)
                g[rows] = np.maximum(g[rows], c)
            score += g
        return score

    # ------------------------------------------------------------------
    # search
    # ------------------------------------------------------------------
    def search(self, query, top_k=5, company=None, year=None, chunk_type=None):
        F = self.features
        NONE = lambda why: {"matched": False, "reason": why, "results": []}

        if not F["oos2"]:                                   # v2.1: the unknown-name list comes first
            unknown = self._mentions_unknown_company(query)
            if unknown:
                return NONE(f"No indexed data for '{unknown}'.")

        comps = self._detect_companies(query)
        if company:
            comps = {n for n in self.known_companies if company.lower() in n.lower()}
        typos = []
        if F["oos2"] and not comps:                         # v2.2: the list only when no indexed company is present
            unknown = self._mentions_unknown_company(query, extended=True)
            if unknown:
                return NONE(f"No indexed data for '{unknown}'.")
        if F["names"] and not comps:                        # "Wallmart" -> Walmart
            comps, typos = self._fuzzy_companies(query)
        if F["guard"] and not comps:
            unknown = self._unknown_subject(query)
            if unknown:
                return NONE(f"No indexed data for '{unknown}'.")
        years = {int(y) for y in self.YEAR_PATTERN.findall(CN.no_standard_numbers(query))} | {2000 + int(y) for y in self.FY_SHORT.findall(query)}
        if year:
            years = {int(year)}
        recency_rx = self.RECENCY_V2 if F["recency"] else self.RECENCY_KEYWORDS
        wants_recent = bool(recency_rx.search(query)) and not years

        needs_hard_filter = bool(comps or years or wants_recent)
        mask = np.ones(self.N, dtype=bool)

        if comps:
            mask &= np.isin(self.ccode, [self.names.index(c) for c in comps])
            if not mask.any():
                return NONE(f"No data found for company '{sorted(comps)}'.")
        if years:
            m2 = mask & np.isin(self.year, list(years))
            if not m2.any():
                avail = {c: self._years_by_company.get(c, []) for c in (comps or [])}
                extra = f" Available years: {avail}" if avail else ""
                return NONE(f"No data found for year(s) {sorted(years)}.{extra}")
            mask = m2
        elif wants_recent:
            mask &= (self.year == self._latest_arr[self.ccode])
        if chunk_type:
            mask &= (self.tcode == self.type_names.index(chunk_type))
        if F["clutter"]:
            m3 = mask & ~self.clutter
            if m3.any():
                mask = m3

        idx = np.where(mask)[0]
        if idx.size == 0:
            return NONE("No sufficiently relevant data found for this query.")

        query_t = query
        if F["typo"]:                                  # v2.3: "proft" -> "profit" (company names are left alone)
            query_t, _ = self._fix_typos(query, skip=typos)
        item_types = line_item_types(query_t)          # number question? (total assets, revenue, D&A ...)
        if F["strip"]:
            sq = self._search_text(query_t, comps, set() if item_types else years,
                                   extra=typos, legal=LEGAL_SUFFIX if F["names"] else OLD_LEGAL_SUFFIX)
        else:
            sq = query_t
        if F["roman"]:                                 # v2.3: Roman Urdu -> English words (dense + keyword)
            rt = roman_terms(query_t)
            if rt:
                sq = f"{sq} {rt}"
        q = self._embed(sq)

        # ---- dense (FAISS) : top POOL within the filter ----
        D, I = self._dense(q, int(min(self.POOL, idx.size)), idx)
        dense_hits = [(int(i), float(s)) for i, s in zip(I[0], D[0]) if i >= 0]
        rd = {doc: r for r, (doc, _) in enumerate(dense_hits)}
        dscore = dict(dense_hits)
        best_dense = dense_hits[0][1] if dense_hits else 0.0

        # ---- keyword (BM25) : top POOL within the filter ----
        bq = sq
        if F["synonyms"]:
            more = synonym_terms(query_t)
            if more:
                bq = f"{sq} {more}"
        if F["words"]:                                 # v2.3: layoffs -> restructuring ... (keyword only)
            more2 = words_terms(query_t)
            if more2:
                bq = f"{bq} {more2}"
        bm_all = self._bm25(bq, use_stem=F["stem"])
        bm = bm_all[idx]
        rb = {int(idx[i]): r for r, i in enumerate(np.argsort(-bm)[:self.POOL]) if bm[i] > 0}
        lists = [rd, rb]

        # ---- stmt: for number questions, a third list of actual statements ----
        types = item_types if F["stmt"] else set()
        if types:
            sel = idx[np.isin(self.stmt[idx], list(types))]
            if sel.size:
                D3, I3 = self._dense(q, int(min(self.STMT_POOL, sel.size)), sel)
                lists.append({int(i): r for r, i in enumerate(I3[0]) if i >= 0})

        # ---- intent (v2.3): overview / strategy / auditor questions -> extra vote for the best chunks of that part ----
        bits = intent_bits(query_t) if (F["intent"] and not item_types) else 0
        if bits:
            sel = idx[(self.sect[idx] & bits) != 0]
            if sel.size:
                Di, Ii = self._dense(q, int(min(self.INTENT_POOL, sel.size)), sel)
                bi = bm_all[sel]
                ri = {}
                for r, i in enumerate(Ii[0]):
                    if i >= 0:
                        ri[int(i)] = ri.get(int(i), 0.0) + 1.0 / (self.RRF_K + r + 1)
                for r, i in enumerate(np.argsort(-bi)[:self.INTENT_POOL]):
                    if bi[i] > 0:
                        d = int(sel[i])
                        ri[d] = ri.get(d, 0.0) + 1.0 / (self.RRF_K + r + 1)
                lists.append({doc: r for r, doc in enumerate(sorted(ri, key=lambda x: -ri[x])[:self.INTENT_POOL])})

        # ---- heading (v2.4): question = a section title / Item N -> vote for that section's chunks, first chunk on top ----
        heading_label = None
        hm = self._heading_match(query_t, comps, typos) if (F["heading"] and not item_types) else None
        if hm:
            H = self._load_headings()
            label, pids = hm
            sel = idx[np.isin(H["pid"][idx], list(pids)) & H["first"][idx]]
            if sel.size:
                heading_label = label
                # list A: in section order (newest year first, then page) -> the first chunk on top; HEAD_WEIGHT times
                order = np.lexsort((sel, H["page0"][sel], -self.year[sel].astype(np.int32)))
                la = {int(sel[i]): r for r, i in enumerate(order[:self.HEAD_POOL])}
                lists += [la] * self.HEAD_WEIGHT
                # list B: best content within the same section (dense + keyword), like intent
                Dh, Ih = self._dense(q, int(min(self.INTENT_POOL, sel.size)), sel)
                bh = bm_all[sel]
                rh = {}
                for r, i in enumerate(Ih[0]):
                    if i >= 0:
                        rh[int(i)] = rh.get(int(i), 0.0) + 1.0 / (self.RRF_K + r + 1)
                for r, i in enumerate(np.argsort(-bh)[:self.INTENT_POOL]):
                    if bh[i] > 0:
                        dd = int(sel[i])
                        rh[dd] = rh.get(dd, 0.0) + 1.0 / (self.RRF_K + r + 1)
                lists.append({doc: r for r, doc in enumerate(sorted(rh, key=lambda x: -rh[x])[:self.INTENT_POOL])})

        # ---- fresh: with no year given, an extra vote for the best chunks of the newest 10-K ----
        if F["fresh"] and not years and not wants_recent:
            new_idx = idx[self.year[idx] == self._latest_arr[self.ccode[idx]]]
            if 0 < new_idx.size < idx.size:
                Dn, In = self._dense(q, int(min(self.FRESH_POOL, new_idx.size)), new_idx)
                bn = bm_all[new_idx]
                rn = {}
                for r, i in enumerate(In[0]):
                    if i >= 0:
                        rn[int(i)] = rn.get(int(i), 0.0) + 1.0 / (self.RRF_K + r + 1)
                for r, i in enumerate(np.argsort(-bn)[:self.FRESH_POOL]):
                    if bn[i] > 0:
                        d = int(new_idx[i])
                        rn[d] = rn.get(d, 0.0) + 1.0 / (self.RRF_K + r + 1)
                lists.append({doc: r for r, doc in enumerate(sorted(rn, key=lambda x: -rn[x])[:self.FRESH_POOL])})

        rrf = {}
        for L in lists:
            for doc, r in L.items():
                rrf[doc] = rrf.get(doc, 0.0) + 1.0 / (self.RRF_K + r + 1)

        # ---- diverse: two companies / two years -> their chunks alternate ----
        group_by = None
        if F["diverse"]:
            if len(comps) >= 2:
                group_by = "company"
            elif len(years) >= 2:
                group_by = "year"
        want = top_k * 4 if (group_by or F["expand"]) else top_k
        rmode = os.environ.get("RERANK", "off").strip().lower()
        use_rerank = rmode == "all" or (rmode == "text" and not item_types)
        if use_rerank:
            want = max(want, self.RERANK_POOL)

        cands, seen, same_text = [], set(), {}
        for doc in sorted(rrf, key=lambda x: -rrf[x]):
            g = int(self.gid[doc])
            if g in seen:                    # several pieces of a long table -> once only
                continue
            seen.add(g)
            m = self._meta(doc)
            item = {
                "score": dscore[doc] if doc in dscore else float(self.index.reconstruct(doc) @ q[0]),
                "rrf_score": rrf[doc],
                "company": m["company"],
                "company_display": display_name(m["company"]),
                "year": m["year"],
                "section_path": m["section_path"],
                "page_numbers": m["page_numbers"],
                "chunk_type": m["chunk_type"],
                "text": m["text"],
                "_doc": doc,
                "_m": m,
            }
            if F["dedup"]:                   # identical paragraph from another year -> once (the newest year)
                sig = re.sub(r"\s+", " ", (m["text"] or "")[:250].lower()).strip()
                j = same_text.get(sig)
                if j is not None:
                    if int(m["year"] or 0) > int(cands[j]["year"] or 0):
                        cands[j] = item
                    continue
                same_text[sig] = len(cands)
            cands.append(item)
            if len(cands) == want:
                break

        if use_rerank and len(cands) > 1:            # cross-encoder: question + chunk read together -> new order
            from reranker import get_reranker
            scores = get_reranker().score(query_t, [it["text"] for it in cands])
            for it, sc in zip(cands, scores):
                it["rerank_score"] = float(sc)
            cands.sort(key=lambda it: -it["rerank_score"])

        if group_by:
            buckets = {}
            for it in cands:                                    # first group = the one with the best chunk
                buckets.setdefault(it[group_by], []).append(it)
            order, ordered = list(buckets), []
            while any(buckets[k] for k in order):
                for k in order:
                    if buckets[k]:
                        ordered.append(buckets[k].pop(0))
        else:
            ordered = cands

        results, covered = [], set()
        for it in ordered:
            if len(results) == top_k:
                break
            it["gids"] = [int(self.gid[it["_doc"]])]
            if F["expand"]:
                if it["gids"][0] in covered:     # this chunk already came with a higher result
                    continue
                it["text"], used, it["page_numbers"] = self._expanded_text(it["_doc"], it["_m"], covered)
                it["gids"] = sorted(used)
                covered |= used
            results.append(it)
        for it in cands:
            it.pop("_doc", None)
            it.pop("_m", None)

        if not results:
            return NONE("No sufficiently relevant data found for this query.")
        gate = (not comps) if F["oos2"] else (not needs_hard_filter)
        if gate and best_dense < self.MIN_CONFIDENCE_SCORE:
            return NONE("No sufficiently relevant data found for this query.")
        return {"matched": True, "reason": None, "results": results, "heading": heading_label}


# Test questions (21 Oct 2026): 50 companies x 2 = 100 questions in an everyday user's style (casual, Roman Urdu,
# light typos, tickers, no year ...). Hifza chose the files; Claude wrote the questions and gold answers from the PDFs
# by a rule fixed in advance (topic and style decided BEFORE reading the PDF), and checked every answer in the PDF.
# They were written AFTER the v2.2 tuning and committed (frozen) before the first run, so they could not be changed
# after seeing results. Q01..Q100 = T01..T100 of STAGE_1/test_questions.csv (gold answer + PDF page there), plus 3
# outside questions at the end. "--test" (or VS Code's ▷ Run with no arguments) runs them. Anyone can add questions
# here (category -> list); a question without a gold answer in the CSV only shows its results, with no auto-check.
TEST_QUESTIONS = {
    'T01-T20: 3M se Caterpillar tak': [
        'Who does 3M compete with, according to its 2016 annual report?',   # T01
        'how many people work at 3m 2016',   # T02
        'what happens to adobe if its new products dont match what custmers want? 2017',   # T03
        '2017 mein Adobe ka head office kahan tha?',   # T04
        'Does AMZN use temp workers or have unions? (2018)',   # T05
        "Who audited Amazon's financial statements for 2018?",   # T06
        'How was AMD trying to grow its business in 2019?',   # T07
        'Who was the CEO of AMD in 2019?',   # T08
        'what does ametek make 2020',   # T09
        'in how many contries outside the US does ametek manufacture products in 2020?',   # T10
        'Apple apne products kaise bechti hai aur us ke customers kaun log hain? 2021',   # T11
        'AAPL total revenue fiscal 2021',   # T12
        'Does Block make its own Square card readers, or do other companies manufacture them? (2022)',   # T13
        'How much money did Block make or lose in 2022?',   # T14
        "What is the FAA doing about Boeing's quality problems, according to the 2023 10-K?",   # T15
        'boeing backlog 2023',   # T16
        'how many busness segments does carlisle have in 2024 and what are they?',   # T17
        'Carlisle kis state mein incorporated hai? (2024 report)',   # T18
        "How did tariffs hit CAT's profits in 2025?",   # T19
        'when was caterpillar founded',   # T20
    ],
    'T21-T40: Chevron se Google tak': [
        'What cyber risks did Chevron warn about in 2016?',   # T21
        'chevron r&d spending 2016',   # T22
        'What new technology or innovations was Chipotle working on in 2017?',   # T23
        'Kya Chipotle 2017 mein apne shareholders ko dividend deti thi?',   # T24
        'How could climate change hurt Colgate, according to its 2018 report?',   # T25
        'how many employes did colgate have in 2018?',   # T26
        'How does Costco compete, and who are its biggest rivals? (2019)',   # T27
        "Where is Costco's head office, according to its 2019 annual report?",   # T28
        'what does dell worry about with competitors in 2020',   # T29
        "Who was Dell's auditor for fiscal 2020?",   # T30
        'What benefits does Donaldson give its employees? (fiscal 2021)',   # T31
        'Who is the CEO of DCI in 2021?',   # T32
        "whats ebay's growth plan for 2022",   # T33
        'In how many markets is eBay available, per its 2022 report?',   # T34
        'Emerson company kya banati aur bechti hai? 2023',   # T35
        "What were Emerson's total sales in fiscal 2023?",   # T36
        'does franklin electric sell its pumps through distributers or directly? 2024',   # T37
        "What was Franklin Electric's net income in 2024?",   # T38
        'does google make its own phones and servers or use other factories 2025',   # T39
        "how big is google cloud's backlog right now",   # T40
    ],
    'T41-T60: Graco se Netflix tak': [
        'Is Graco dealing with any big lawsuits or legal problems in 2016?',   # T41
        'how many segments does graco have 2016',   # T42
        'How is Home Depot organized into business segments in fiscal 2017?',   # T43
        'Home Depot company kab bani thi? (fiscal 2017 report)',   # T44
        'How did Intel do overall in 2018?',   # T45
        'how much did intel spend on reserch and development in 2018?',   # T46
        'How could hackers or cyberattacks hurt Intuit, according to its fiscal 2019 report?',   # T47
        'How much did Intuit pay in dividends per share in fiscal 2019?',   # T48
        'what does kennametal focus on in r&d 2020',   # T49
        'How many people did Kennametal employ in fiscal 2020?',   # T50
        "What are Kimberly-Clark's environmental goals in 2021?",   # T51
        'Where is KMB headquartered? (2021)',   # T52
        'who does lockheed martin compete against 2022',   # T53
        "Who audited Lockheed Martin's financial statements for 2022?",   # T54
        'Agar log Facebook aur Instagram kam use karein to Meta ko kya nuqsan hoga? 2024',   # T55
        'Who is the CEO of Meta in 2024?',   # T56
        "what is microsoft's company culture like in 2023, acording to its annual report?",   # T57
        "Where are Microsoft's main offices, and how much space does it have there? (fiscal 2023)",   # T58
        "whats netflix's plan to keep growing in 2025",   # T59
        "what is netflix's latest yearly revenue",   # T60
    ],
    'T61-T80: Nike se Roper tak': [
        'What kinds of products does Nike sell in fiscal 2017?',   # T61
        "whats nike's net income for 2017",   # T62
        "Who are Nordson's customers, and how does it sell its products? (2016)",   # T63
        'Nordson ka 2016 mein order backlog kitna tha?',   # T64
        'Does Northrop Grumman rely on outside suppliers and subcontractors for its products? (2018)',   # T65
        'how many segments does northrop grumman have in 2018 and what are thier names?',   # T66
        'Why did shareholders sue Nvidia in fiscal 2019?',   # T67
        'When was Nvidia founded? (fiscal 2019 report)',   # T68
        'is palo alto networks split into different business segments 2020',   # T69
        'How much did Palo Alto Networks spend on research and development in fiscal 2020?',   # T70
        'Did Parker Hannifin make or announce any big acquisitions in fiscal 2021?',   # T71
        'How much did PH pay in dividends in fiscal 2021?',   # T72
        'how does paypal protect itself from hackers 2022',   # T73
        'How many employees did PayPal have at the end of 2022?',   # T74
        'Pentair research and development mein kya karti hai, aur 2023 mein us par kitna kharch kiya?',   # T75
        "Where is Pentair's head office located, according to its 2023 annual report?",   # T76
        "what are rockwell automation's sustainabilty goals in fiscal 2024?",   # T77
        "Who was Rockwell Automation's auditor for fiscal 2024?",   # T78
        'who does roper technologies compete with 2025',   # T79
        'who is the current ceo of roper technologies',   # T80
    ],
    'T81-T100: Salesforce se Xylem tak': [
        'What could happen to Salesforce if hackers break into its systems and steal customer data? (fiscal 2017)',   # T81
        "where are salesforce's offices and data centers 2017",   # T82
        "How big is ServiceNow's workforce, and are its employees in a union? (2016)",   # T83
        'ServiceNow ki 2016 mein total revenue kitni thi?',   # T84
        "What is Southwest Airlines' strategy for staying profitable and growing in 2018?",   # T85
        'how much proft did southwest airlines make in 2018?',   # T86
        'How does Starbucks make its money, and what does it actually sell? (fiscal 2019)',   # T87
        'How many business segments did Starbucks have in fiscal 2019, and what are they?',   # T88
        'what kind of customers does union pacific serve 2020',   # T89
        'How many business segments does Union Pacific report in 2020?',   # T90
        'Where does Walmart get the products it sells, and how do they reach its stores? (fiscal 2021)',   # T91
        'When was WMT founded? (2021 report)',   # T92
        'what regulations do watts water products have to meet 2022',   # T93
        'How much did Watts Water spend on research and development in 2022?',   # T94
        'Woodward ke business segments kaun se hain? (fiscal 2023)',   # T95
        'How much did Woodward spend buying back its own shares in fiscal 2023?',   # T96
        'did workday anounce any layoffs in fiscal 2025?',   # T97
        'How many employees did Workday have at the end of fiscal 2025?',   # T98
        'what is xylem doing about cybersecurity 2025',   # T99
        'where is xylem headquartered',   # T100
    ],
    "Outside questions (expected: 'not found')": [
        "What was Tesla's revenue in 2023?",
        "what does spotify say about podcasts",
        "Who won the Cricket World Cup in 2023?",
    ],
}

_PREVIEW_STOP = {
    "what", "which", "who", "whom", "whose", "how", "when", "where", "why", "does", "did", "do", "is", "was", "were",
    "are", "the", "a", "an", "of", "in", "on", "for", "to", "and", "or", "its", "their", "it", "this", "that", "these",
    "those", "about", "say", "says", "said", "tell", "me", "please", "describe", "explain", "much", "many", "has", "have",
    "had", "be", "been", "with", "from", "by", "as", "at", "any", "there", "company", "companies", "fiscal", "year",
    "annual", "report", "main", "mention", "mentions", "january", "february", "march", "april", "may", "june", "july",
    "august", "september", "october", "november", "december",
}


def answer_preview(text, query, n=2, width=320, skip=""):
    """The 1-2 sentences (or table lines) of a result that best match the question. For display only, with
    no effect on search; it helps check results by eye before the answer step.
    skip = the company name: it is in every sentence, so it does not select one."""
    skip_set = {stem(w) for w in tok(skip)}
    want = {stem(w) for w in tok(query + " " + synonym_terms(query))
            if w.isalpha() and len(w) > 2 and w not in _PREVIEW_STOP} - skip_set
    if not want:
        return []
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+|\n| / ", text or "") if len(p.strip()) > 25]
    scored = []
    for i, p in enumerate(parts):
        have = {stem(w) for w in tok(p) if w.isalpha()}
        s = len(want & have)
        if s:
            scored.append((s, -i, p))
    best = sorted(scored, reverse=True)[:n]
    best.sort(key=lambda x: -x[1])                      # in PDF order
    return [p if len(p) <= width else p[:width] + " ..." for _, _, p in best]


# ---- auto-check: compare with the gold answers in test_questions.csv (a helper only; your own mark decides) ----
_GOLD_NUM = re.compile(r"^[\s$(]*-?\d[\d,]*(?:\.\d+)?\s*\)?%?$")
_SOFT = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-",
                       " ": " "})


def _soft(t):
    """Like eval_golden.norm (quotes, dashes, spaces made uniform), but upper / lower case is kept."""
    return re.sub(r"\s+", " ", (t or "").translate(_SOFT)).strip()


def _gold_pattern(alt):
    """'4,240' -> with or without commas (not '14,240');  text -> the same phrase, ignoring case."""
    if _GOLD_NUM.match(alt):
        whole, _, dec = re.search(r"\d[\d,]*(?:\.\d+)?", alt).group(0).partition(".")
        d, groups = whole.replace(",", ""), []
        while len(d) > 3:
            groups.insert(0, d[-3:])
            d = d[:-3]
        groups.insert(0, d)
        return re.compile(r"(?<![\d,.])" + ",?".join(groups) + (r"\." + dec if dec else "") + r"(?!\d)(?!,\d)(?!\.\d)")
    return re.compile(re.escape(_soft(alt)), re.I)


def load_gold(path):
    """test_questions.csv -> {question: row}. No file -> {} (--test still runs, without the auto-check)."""
    p = Path(path)
    if not p.is_file():
        return {}
    raw = p.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    lines = text.splitlines()
    delim = ";" if lines and lines[0].count(";") > lines[0].count(",") else ","
    return {(r.get("question") or "").strip(): r for r in csv.DictReader(lines, delimiter=delim)
            if (r.get("question") or "").strip()}


def gold_check(retriever, row, results, width=110):
    """Which results hold the gold answer, with the right company and year, by the eval_golden rule ("|" = any one).
    Adds a 'gold_snippet' to each such result (the text around the answer, marked **like this**).
    Returns the ranks: [1, 3] = the answer is in #1 and #3."""
    comps = set()
    for name in [x.strip() for x in (row.get("company") or "").split("|") if x.strip()]:
        comps |= retriever._detect_companies(name) or retriever._detect_companies(name.title())
    years = {int(y) for y in re.findall(r"(?:19|20)\d{2}", row.get("year") or "")}
    pats = [_gold_pattern(x.strip()) for x in (row.get("answer") or "").split("|") if x.strip()]
    ranks = []
    for j, res in enumerate(results, 1):
        if (comps and res["company"] not in comps) or (years and int(res["year"] or 0) not in years):
            continue
        soft = _soft(res["text"])
        m = next((m for m in (p.search(soft) for p in pats) if m), None)
        if m:
            a, b = max(0, m.start() - width), min(len(soft), m.end() + width)
            res["gold_snippet"] = (("... " if a else "") + soft[a:m.start()] + "**" + m.group(0) + "**"
                                   + soft[m.end():b] + (" ..." if b < len(soft) else ""))
            ranks.append(j)
    return ranks


def _show(question, response, label="Q", gold=None):
    print("\n" + "=" * 70)
    print(f"{label}:", question)
    if gold:
        alts = " or ".join(f'"{x.strip()}"' for x in (gold.get("answer") or "").split("|") if x.strip())
        print(f"    Expected answer ({gold.get('id', '')}): {gold.get('company', '')} {gold.get('year') or 'any year'}"
              f" -> {alts}  (PDF page {gold.get('page') or '?'})")
    print("=" * 70)
    if not response["matched"]:
        print("    ⚠️  ", response["reason"])
        return
    if response.get("heading"):
        print(f"    Section recognised: {response['heading']}  (that section's first chunk on top)")
    for i, r in enumerate(response["results"], 1):
        pg = r["page_numbers"]
        pg = (f"{min(pg)}-{max(pg)}" if pg and min(pg) != max(pg) else (str(pg[0]) if pg else "?"))
        print(f"\n[{i}] {r['company_display']} {r['year']} | {r['chunk_type']} | PDF page {pg} | "
              f"dense={r['score']:.3f} rrf={r['rrf_score']:.4f}")
        print("    Section:", r["section_path"][-110:])
        lines = answer_preview(r["text"], question, skip=f"{r['company']} {r['company_display']}")
        for s in lines:
            print("    >>", s.replace("\n", " / "))
        if not lines:
            print("    " + r["text"][:300].replace("\n", " / "))
        if r.get("gold_snippet"):
            print("    ✓ AUTO: the gold answer is in this result ->", r["gold_snippet"])


def run_question_file(path, store, k=5, out="retriever_questions_results.json"):
    """Every question of a gold CSV: is the gold answer in the top k (right company + year)? Prints Hit@1 and
    Hit@k overall and by type, and the misses; writes the details to `out`. Nothing is tuned on these results."""
    gold = load_gold(path)
    if not gold:
        raise SystemExit(f"No questions in {path}")
    retriever = Retriever(store)
    log = []
    for q, row in gold.items():
        resp = retriever.search(q, top_k=k)
        ranks = gold_check(retriever, row, resp["results"]) if resp["matched"] else []
        top = resp["results"][0] if resp["matched"] and resp["results"] else None
        log.append({"id": row.get("id"), "question": q, "type": row.get("type"), "company": row.get("company"),
                    "year": row.get("year"), "answer": row.get("answer"), "page": row.get("page"),
                    "gold_ranks": ranks,
                    "top1": (f"{top['company_display']} {top['year']} p{min(top['page_numbers'])}"
                             if top and top.get("page_numbers") else "not found")})
        print(f"{row.get('id', ''):>5}  {'#' + str(ranks[0]) if ranks else 'miss':>4}  {q[:80]}")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(log, f, indent=2, ensure_ascii=False)

    def line(name, xs):
        if not xs:
            return
        h1 = sum(1 for x in xs if x["gold_ranks"] and x["gold_ranks"][0] == 1)
        hk = sum(1 for x in xs if x["gold_ranks"])
        print(f"  {name:<10} {len(xs):>4} questions   Hit@1 {h1:>4} ({100 * h1 / len(xs):.1f}%)   "
              f"Hit@{k} {hk:>4} ({100 * hk / len(xs):.1f}%)")
    print(f"\nRESULT ({path})")
    line("all", log)
    for t in sorted({x["type"] for x in log if x["type"]}):
        line(t, [x for x in log if x["type"] == t])
    miss = [x for x in log if not x["gold_ranks"]]
    if miss:
        print(f"\nMisses ({len(miss)}): expected -> what came first")
        for x in miss:
            print(f"  {x['id']}  {x['company']} {x['year']} '{x['answer']}' p{x['page']}  ->  {x['top1']}")
    print(f"\nDetails: {out}")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(errors="replace")    # when output goes to a file (> out.txt), do not ✓ / ⚠️ crash on
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("query", nargs="?")
    ap.add_argument("-k", type=int, default=None, help="kitne results (default 5)")
    ap.add_argument("--company")
    ap.add_argument("--year", type=int)
    ap.add_argument("--type", choices=["text", "table"])
    ap.add_argument("--store", default="STAGE_1/vector_store")
    ap.add_argument("--off", default="", help="comma-separated features to switch off: " + ",".join(FEATURES))
    ap.add_argument("--test", action="store_true", help="run the TEST_QUESTIONS below (also the default with no question)")
    ap.add_argument("--gold", default="STAGE_1/test_questions.csv", help="CSV with gold answers (for the auto-check)")
    ap.add_argument("--questions", default=None,
                    help="run every question of this CSV (id,question,company,year,answer,type,page) and score it")
    a = ap.parse_args()
    if a.questions:
        run_question_file(a.questions, a.store, a.k or 5)
        sys.exit(0)
    if not a.query and not a.test:                  # VS Code's ▷ Run (no arguments) -> test questions
        print('No question given, so running --test.  Your own question: python STAGE_1/retriever.py "..."')
        a.test = True
    retriever = Retriever(a.store)
    for f in [x.strip() for x in a.off.split(",") if x.strip()]:
        if f not in retriever.features:
            ap.error(f"'{f}' is not a feature. Choose from: {', '.join(retriever.features)}")
        retriever.features[f] = False
    if a.test:
        k = a.k or 5
        gold = load_gold(a.gold)
        print(f"Gold answers from {a.gold}: {len(gold)} questions (auto-check)" if gold
              else f"(Gold-answer CSV not found: {a.gold} -- auto-check off, results still shown)")
        log = []
        for cat, qs in TEST_QUESTIONS.items():
            print("\n" + "#" * 70 + f"\n# CATEGORY: {cat}\n" + "#" * 70)
            for qn in qs:
                resp = retriever.search(qn, top_k=k)
                row = gold.get(qn.strip())
                entry = {"n": len(log) + 1, "category": cat, "question": qn}
                if row:
                    entry["expected"] = {f: (row.get(f) or "").strip() for f in ("id", "company", "year", "answer", "type", "page")}
                    entry["gold_ranks"] = gold_check(retriever, row, resp["results"]) if resp["matched"] else []
                _show(qn, resp, label=f"Q{entry['n']:02d}", gold=row)
                entry.update(resp)
                log.append(entry)
        with open("retriever_test_results.json", "w", encoding="utf-8") as f:
            json.dump(log, f, indent=4, ensure_ascii=False)
        n_ok = sum(1 for x in log if x["matched"])
        print(f"\n\n{len(log)} questions: results for {n_ok} (top {k}), 'not found' for {len(log) - n_ok}.")
        print("\nMARKING LIST -- read each question's '>>' above and write in [ ]:  ✓ answered | ~ partial | ✗ not found")
        print("(an outside question that gets 'not found' is ✓; also check the company / year)")
        for x in log:
            if x["matched"]:
                r = x["results"][0]
                pg = r["page_numbers"]
                got = f"#1: {r['company_display']} {r['year']} p{min(pg) if pg else '?'}"
            else:
                got = "not found"
            q_ = x["question"] if len(x["question"]) <= 62 else x["question"][:59] + "..."
            auto = ""
            if "expected" in x:
                auto = f"  [auto: #{x['gold_ranks'][0]}]" if x["gold_ranks"] else "  [auto: none]"
            print(f"[ ] Q{x['n']:02d}  {q_:<62}  -> {got}{auto}")
        if gold:
            g = [x for x in log if "expected" in x]
            print(f"\nAuto-check: {sum(1 for x in g if x['gold_ranks'])}/{len(g)} questions have the gold answer in the top {k} "
                  f"(with the right company + year).")
            print("This is only a helper: an answer can be worded differently, so check and mark each question yourself.")
        print("\nFull results: retriever_test_results.json")
    else:
        _show(a.query, retriever.search(a.query, top_k=a.k or 5, company=a.company, year=a.year,
                                        chunk_type=a.type))