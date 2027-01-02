"""
company_names.py  -  the names people type for our 110 companies, shared by the retriever and the query plan.

Found by check_company_names.py (28 Dec 2026): the data names some companies without the apostrophe or with an
odd spelling (Wendys, McDonalds, Lowes, Dominos Pizza, Papa Johns), so "Wendy's" was refused as an unknown
company ("Wendy is not one of the 110 companies"). Everyday names (ExxonMobil, P&G, Amex, Raytheon, Take-Two,
J.B. Hunt, Estée Lauder) were not known either, and the query plan did not know any ticker.

    normalize(text)   -> the question's words as the alias lists use them, in two forms: apostrophes dropped
                         ("wendy's" -> "wendys") and the possessive dropped ("nike's" -> "nike").
    ALIASES           lower-case everyday name -> company name in our data
    CAPS              names that count only in capitals (NYT, FIS, UPS: also ordinary words or too short)
"""
import re
import unicodedata

ALIASES = {
    # the data's spelling has no apostrophe: "Wendy's" -> wendys after normalize()
    "wendys": "Wendys", "mcdonalds": "McDonalds", "lowes": "Lowes", "dominos": "Dominos Pizza",
    "dominos pizza": "Dominos Pizza", "papa johns": "Papa Johns",
    # everyday names
    "exxonmobil": "Exxon Mobil", "exxon": "Exxon Mobil",
    "p&g": "Procter & Gamble", "procter and gamble": "Procter & Gamble", "procter gamble": "Procter & Gamble",
    "raytheon technologies": "RTX", "raytheon": "RTX", "united technologies": "RTX",
    "amex": "American Express", "advanced micro devices": "AMD",
    "estee lauder": "Estee Lauder", "j b hunt": "JB Hunt", "jb hunt": "JB Hunt",
    "charter communications": "Charter Communications", "charter": "Charter Communications",
    "church and dwight": "Church & Dwight", "church dwight": "Church & Dwight",
    "take two": "Take-Two Interactive", "take two interactive": "Take-Two Interactive",
    "new york times": "New York Times", "the new york times": "New York Times",
    "fidelity national information services": "Fidelity National Information Services",
    "fidelity national": "Fidelity National Information Services",
    "coca cola": "Coca-Cola", "coke": "Coca-Cola", "colgate palmolive": "Colgate_Palmolive", "colgate": "Colgate_Palmolive",
    "kimberly clark": "KImberly_Clark", "walt disney": "Walt Disney", "disney": "Walt Disney",
    "warner bros discovery": "Warner Bros Discovery", "warner bros": "Warner Bros Discovery",
    "parker hannifin": "Parker Hannifin", "rockwell automation": "Rockwell Auomation",
    "meta platforms": "META", "alphabet": "Google", "salesforce": "SalesForce", "paypal": "Paypal", "ebay": "Ebay",
    "yum brands": "Yum Brands", "live nation entertainment": "Live Nation",
    "huntington ingalls industries": "Huntington Ingalls", "northrop grumman": "NORTHROP",
    "southwest airlines": "Southwest", "nextera": "NextEra Energy", "occidental": "Occidental Petroleum",
    "old dominion": "Old Dominion Freight Line", "valero": "Valero Energy", "darden": "Darden Restaurants",
    "chipotle": "Chipotle Mexican Grill", "watts water": "WATTS WATER TECHNOLOGIES",
}
CAPS = {"NYT": "New York Times", "FIS": "Fidelity National Information Services", "UPS": "United Parcel Service",
        "SLB": "Schlumberger", "EOG": "EOG Resources", "AMD": "AMD", "RTX": "RTX", "P&G": "Procter & Gamble"}

_APOS = re.compile(r"['’`´]")


_ASU = re.compile(r"\bASUs?\b|\bAccounting Standards? Update", re.I)


def no_standard_numbers(question):
    """A question without the numbers of accounting standards: "ASU 2014-09" in a question about a 2017 10-K is no year. It
    also asked for 2014 and was taken for a comparison of two years (Darden, 30 Dec 2026)."""
    return re.sub(r"(?<!\d)(?:19|20)\d{2}-\d{2}(?!\d)", " ", question) if _ASU.search(question or "") else question or ""


def strip_accents(text):
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))


def normalize(text):
    """(apostrophes dropped, possessive dropped), both lower case, words separated by single spaces.
    "Wendy's 2022" -> ("wendys 2022", "wendy 2022"); "J.B. Hunt" -> ("j b hunt", "j b hunt")."""
    t = strip_accents(text or "").lower()
    t = re.sub(r"(['’`´]s)['’`´]s\b", r"\1", t)       # "McDonald's's" (a possessive of a name ending in 's) -> "McDonald's"
    keep = lambda s: re.sub(r"\s+", " ", re.sub(r"[^a-z0-9&]+", " ", s)).strip()
    return keep(_APOS.sub("", t)), keep(re.sub(r"['’`´]s?\b", " ", t))


def find_aliases(text, aliases):
    """Aliases (lower case, whole words) found in either normalized form of the text -> set of company names."""
    found = set()
    for q in normalize(text):
        q = f" {q} "
        for a, target in aliases.items():
            if f" {a} " in q:
                found |= target if isinstance(target, set) else {target}
    return found


def find_caps(text, caps):
    """Names that count only in capitals (tickers, NYT, UPS) -> set of company names."""
    return {name for c, name in caps.items() if re.search(rf"(?<![A-Za-z0-9&]){re.escape(c)}(?![A-Za-z0-9&])", text)}
