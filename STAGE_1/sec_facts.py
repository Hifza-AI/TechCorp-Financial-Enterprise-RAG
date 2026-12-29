"""
sec_facts.py  -  every whole-company figure of a 10-K as the SEC holds it, found by the words of the question.

Why: [D1] serves 19 metrics, but a 10-K has about 200 to 300 whole-company figures tagged for the SEC (dividends per
share, tax, leases, buybacks, debt due each year, stock compensation ...). They are already in facts.db (table
xbrl_facts, xbrl_db.py load). For all of them the model had to read a PDF table turned into text, and that is where
most wrong numbers of the 30 hand questions came from (29 Dec 2026). Here Python looks the figure up:

  1. the company's own 10-K for the fiscal year asked (validate_xbrl.pick_accn, the one year rule),
  2. every us-gaap figure of that year in it, with the year before from the same filing,
  3. the figures whose SEC name shares the most telling words with the question.

The company facts hold no segments, regions, products or fair-value levels, so those still come from the tables, and
the text given to the model says so.

Check (free, no model): is the right figure among the lines the model would get?
    python STAGE_1/sec_facts.py cards --gold STAGE_1/eval/number_cards_test.csv
Look at one question:
    python STAGE_1/sec_facts.py show "What dividends did Darden declare in fiscal 2021?" --company "Darden Restaurants" --year 2021
"""
import argparse
import csv
import math
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from validate_xbrl import d, load_offsets, pick_accn     # noqa: E402

DB = HERE / "facts.db"
LINES = 7                # figures shown per company and year
COVER = 0.7              # an SEC name must cover this share of what the question names, or nothing is shown
UNITS = ("USD", "USD/shares", "shares", "pure")

# The everyday words of a question -> the SEC's words for the same thing, the more specific phrase first. General
# finance language, no company names.
SAY = [
    (r"\b(?:unrecogni[sz]ed|unearned) (?:(?:stock|share)[- ]based )?compensation(?: expense| cost)?\b",
     "compensation cost not yet recognized nonvested awards"),
    (r"\b(?:(?:stock|share|equity)[- ]based|stock) (?:comp\w*|pay\w*)(?: expense| cost)?|\bsbc\b",
     "share based compensation noncash expense"),    # the cash flow statement's figure first
    (r"\bnon-?current(?: portion)?\b", "noncurrent"),
    (r"\bbuy ?backs?\b|\bbought back\b|\bbuy back\b|\b(?:share|stock) (?:buy ?backs?|repurchases?)\b|\brepurchas\w*"
     r"(?: of)?(?: its| their)?(?: own)? (?:common )?(?:shares?|stock)\b", "payments repurchase common stock"),
    (r"\bdividends?\b(?:(?! and\b).){0,40}\bper (?:common )?share\b|\bper[- ]share dividends?\b|\bdividends?/share\b",
     "common stock dividends per share declared"),
    (r"\bdividends?\b.{0,40}\bdeclar\w+|\bdeclar\w+\b.{0,40}\bdividends?\b", "common stock dividends declared per share cash"),
    (r"\bdividends? paid\b|\b(?:pay|pays|paid)\b.{0,40}\bdividends?\b", "payments dividends"),
    (r"\b(?:deferred|unearned) revenues?\b", "contract customer liability"),
    (r"\bremaining performance obligations?\b|\brpo\b|\bbacklog\b", "revenue remaining performance obligation"),
    (r"\beffective (?:income )?tax rate\b", "effective income tax rate continuing operations"),
    (r"\bcash tax(?:es)?\b|\btax(?:es)? paid\b|\b(?:pay|paid)\b.{0,20}\btax(?:es)?\b", "income taxes paid"),
    (r"\b(?:(?:income )?tax expense|provision for (?:income )?tax(?:es)?|tax bill)\b", "income tax expense benefit"),
    (r"\b(?:pre-?tax (?:income|profit|earnings)|(?:income|profit|earnings) before (?:income )?tax(?:es)?)\b",
     "income loss continuing operations before income taxes"),
    (r"\blease liabilit\w+\b", "lease liability"), (r"\bowe[ds]? (?:on|for) (?:its |their )?(?:operating )?leases?\b",
                                                      "operating lease liability"),
    (r"\bright[- ]of[- ]use(?: assets?)?\b|\brou assets?\b", "lease right use asset"),
    (r"\bsg ?& ?a\b", "selling general administrative expense"),
    (r"\br ?& ?d\b", "research development expense"),
    (r"\bpp ?& ?e\b|\bproperty(?:, plant,?)? and equipment\b", "property plant equipment net"),
    (r"\b(?:spen[dt]|cash|paid|pay)\b.{0,25}\b(?:acquisitions?|acquir\w+)\b", "payments acquire businesses net cash acquired"),
    (r"\b(?:un)?recogni[sz]ed tax benefits?\b|\buncertain tax positions?\b", "unrecognized tax benefits"),
    (r"\badvertis\w+(?: (?:expenses?|costs?|spending|kharcha|and (?:marketing|promotion)))?\b", "advertising expense"),
    (r"\bdebt\b.{0,30}\b(?:due|matur\w+)\b|\b(?:due|matur\w+)\b.{0,30}\bdebt\b", "long term debt maturity"),
    (r"\bdiluted shares?\b(?: outstanding)?", "weighted average diluted shares outstanding"),
    (r"\bshares? outstanding\b", "shares outstanding"), (r"\bintangibles\b", "intangible assets"),
    (r"\b(?:stock|share)holders'? deficit\b", "stockholders equity"), (r"\bshareholders?\b", "stockholders"),
]
SAY = [(re.compile(a, re.I), b) for a, b in SAY]
STOP = set("""a an the of and or in on at by for to from with as is are was were be been did do does has have had it its
their our his her that this these those which what how much many who whose when where there than then not no any all
each per year years fiscal ended ending end during fy total amount value figure number company companies inc corp
corporation co report reports 10 k 10k filing annual had versus vs between tell me about us give show kitna kitni kitne
ka ki ke tha thi the mein me hai hain january february march april may june july august september october november
december million billion thousand dollars usd aur kya kia ko ne se par pe tak hua hui hue kaise kyun konsi kaunsi
saal batao dikhao liye wala wali own kiya kiye kari diya diye di mila mile hota hoti hote raha rahi gaya gayi kharch
kharcha kharche zyada ziada kam barha barhi ghata company ki""".split())
# Words that say what is done with a figure, not which figure it is: used to rank, never to decide.
SOFT = set("""spend spent spending pay paid make made report reported record recorded owe owed use used using declare
declared expect expected compare compared change changed grow grew grown growth increase increased decrease decreased
rise rose fall fell higher lower more less big high large average cash money next last latest recent overall
according hold held level balance sheet statement cost costs drove drive""".split())
# The question asks for a figure ("how much", "what was the ...", "kitna"), not for a description.
ASKS_FIGURE = re.compile(
    r"\bhow (?:much|many|big|high|large)\b|\bwhat (?:was|were|is|are|did)\b|\bwhat\b.{0,60}\b(?:amount|total|rate|value|dividends?)\b|"
    r"\b(?:amount|total|rate|percent\w*|per share|balance)\b|[%$]|\bcompar\w+\b|\b(?:grew|grow|growth|rose|fell|increas\w+|"
    r"decreas\w+|chang\w+|higher|lower|more|less)\b|\bkitn[aeiy]\w*\b|\bbatao\b", re.I)
# A quarter or month is not in these annual figures.
NOT_ANNUAL = re.compile(r"\bquarter\w*\b|\bq[1-4]\b|\bmonth\w*\b|\bweek\w*\b", re.I)
PARTS = re.compile(r"[?;]|(?:,| and|, and)(?= (?:what|how|who|which|did|does|was|were|by)\b)", re.I)


def words(text):
    """Telling words of a question or an SEC name, singular and lower case ('LongTermDebtMaturities' -> long term debt ...)."""
    t = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", str(text or "")).lower()
    out = []
    for w in re.findall(r"[a-z]+", t):
        if w in STOP or len(w) < 2:
            continue
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
            w = w[:-1]
        out.append(w)
    return out


def items(question, names=()):
    """What the question names: [(words, weight, telling)]. A known phrase ("share buybacks") is one item in the
    SEC's words; every other word is an item of its own. names = the companies' names, which are no part of it."""
    q = str(question or "").lower()                  # lower case first: "PayPal" is one word, not "pay" and "pal"
    own = {w for n in names for x in (str(n), str(n).lower()) for w in words(x.replace("_", " "))}
    spans, out = [], []
    for rx, said in SAY:
        for m in rx.finditer(q):
            if not any(m.start() < e and b < m.end() for b, e in spans):
                spans.append(m.span())
                out.append((frozenset(words(said)), max(1, len(words(m.group(0)))), True))
    rest = "".join(" " if any(b <= i < e for b, e in spans) else ch for i, ch in enumerate(q))
    return out + [(frozenset([w]), 1, w not in SOFT) for w in dict.fromkeys(words(rest)) if w not in own]


def one_word(its, f):
    """A part that names a single plain word ("which program drove it") fits only a figure that is about that word:
    half of its SEC name at least ("Goodwill", not "Stock Repurchase Program, Authorized Amount")."""
    want = [(ws, n) for ws, n, telling in its if telling]
    if len(want) != 1 or want[0][1] > 1 or len(want[0][0]) > 1:
        return True
    return any(len(want[0][0] & set(x)) >= 0.5 * len(set(x)) for x in (words(f["label"]), words(f["concept"])) if x)


def coverage(its, name_words):
    """How much of what the question names is in an SEC name, 0 to 1. A phrase counts when most of its words are there."""
    want = [(ws, n) for ws, n, telling in its if telling]
    got = sum(n for ws, n in want if len(ws & name_words) >= 0.6 * len(ws))
    return got / sum(n for _, n in want) if want else 0.0


def _precise(values):
    """A filing can state a figure twice, exact in the table and rounded in a sentence: the exact one is used."""
    def zeros(v):
        s = f"{abs(v):.6f}".rstrip("0").rstrip(".")
        return len(s) - len(s.rstrip("0")) if "." not in s else 0
    return min(values, key=zeros)


class Figures:
    """The SEC figures of one company and fiscal year, read once and kept."""

    def __init__(self, con):
        self.con, self.offs, self._acc, self._year = con, load_offsets(con), {}, {}

    def filings(self, company):
        """[(accn, form, filed, year end)] of a company's 10-Ks; as validate_xbrl.accession_map, for one company.
        Two differences. The SEC marks some 10-Ks "Q4" instead of "FY" (Mastercard 2015, 2017, 2018), so that mark is
        not asked for. And the year end is the latest one that MANY of its figures share, not simply the latest: a
        filing can hold a single figure for a later year (the 21% tax rate of 2018 in a 2017 report), and then the
        whole filing was taken for the next year's 10-K (Boeing 2018, Procter & Gamble 2020; 29 Dec 2026)."""
        if company not in self._acc:
            ends = defaultdict(dict)
            for accn, form, filed, e, n in self.con.execute(
                    "SELECT accn, MIN(form), MIN(filed), end, COUNT(*) FROM xbrl_facts WHERE company=? AND form LIKE "
                    "'10-K%' AND taxonomy='us-gaap' AND start IS NOT NULL "
                    "AND julianday(end) - julianday(start) BETWEEN 300 AND 380 GROUP BY accn, end", (company,)):
                if d(e):
                    ends[(accn, form, filed)][d(e)] = n
            self._acc[company] = [key + (max(e for e, n in es.items() if n >= 0.3 * max(es.values())),)
                                  for key, es in ends.items() if sum(es.values()) >= 20]   # fewer: a late amendment
        return self._acc[company]

    def latest_year(self, company):
        from validate_xbrl import fy_of
        ys = [fy_of(a[3]) - self.offs.get(company, 0) for a in self.filings(company)]
        return max(ys) if ys else None

    def of(self, company, year):
        """[{concept, label, unit, now, before}] of the company's own 10-K for that fiscal year; [] when there is none."""
        key = (company, year)
        if key in self._year:
            return self._year[key]
        own = pick_accn(self.filings(company), year, self.offs.get(company, 0))
        out = []
        if own:
            accn, end = own[0], own[3]
            now, before, label = defaultdict(list), defaultdict(list), {}
            for concept, name, unit, value, start, e in self.con.execute(
                    "SELECT concept, label, unit, value, start, end FROM xbrl_facts WHERE company=? AND accn=? "
                    "AND taxonomy='us-gaap' AND value IS NOT NULL", (company, accn)):
                e, s = d(e), d(start) if start else None
                if unit not in UNITS or not e or (s and not 300 <= (e - s).days <= 380):
                    continue
                gap = (end - e).days
                k = (concept, unit, bool(s))
                if gap == 0:
                    now[k].append(value)
                elif 350 <= gap <= 380:
                    before[k].append(value)
                label[concept] = re.sub(r"\s*\(Deprecated [^)]*\)", "", name or concept)
            for k, vs in now.items():
                out.append({"concept": k[0], "label": label[k[0]], "unit": k[1], "now": _precise(vs),
                            "before": _precise(before[k]) if before.get(k) else None, "accn": accn,
                            "words": set(words(label[k[0]])) | set(words(k[0]))})
        self._year[key] = out
        return out


def pick(question, figures, names=(), n=LINES):
    """The figures whose SEC name shares the most telling words with the question: rare words count more, and a name
    with many words the question never mentions counts less."""
    its = items(question, names)
    q = {w for ws, _, _ in its for w in ws}
    if not q or not figures:
        return []
    df = Counter(w for f in figures for w in f["words"])
    idf = {w: math.log(1 + len(figures) / c) for w, c in df.items()}
    scored = []
    for f in figures:
        hit = f["words"] & q
        if hit:
            got, rest = sum(idf[w] for w in hit), sum(idf[w] for w in f["words"] - q)
            scored.append((got * got / (got + 0.5 * rest) * (0.2 + coverage(its, f["words"])), f))
    scored.sort(key=lambda t: (-t[0], len(t[1]["words"]), t[1]["concept"]))
    return [f for x, f in scored[:n] if x >= 0.4 * scored[0][0]]


# What [D1] answers under other words: METRIC_LABELS and ALIASES of financials_db.py, and these.
SERVED_WORDS = {"operating_income": "income from operations", "capex": "purchases of property plant and equipment",
                "operating_cash_flow": "net cash provided by operating activities from operations", "eps_diluted": "basic",
                "cost_of_revenue": "cost of goods sold sales", "depreciation": "depreciation amortization expense",
                "net_income": "net profit earnings loss", "receivables": "accounts trade receivable net",
                "payables": "accounts trade payable", "equity": "stockholders shareholders equity"}


def served_names(metrics):
    """The words under which [D1] already gives each metric, so the same figure is not shown twice."""
    from financials_db import ALIASES, METRIC_LABELS
    return [" ".join([METRIC_LABELS[m], SERVED_WORDS.get(m, "")] + [a for a, x in ALIASES.items() if x == m])
            for m in metrics]


def wanted(question, figures, names=(), served=(), n=LINES):
    """The figures to show for a question, part by part ("... , and how much did it spend on buybacks?"). A part gets
    figures only when one SEC name covers most of what the part names, and covers more of it than the names already
    served by [D1] ("deferred revenue" is not revenue, "pre-tax income" is not net income)."""
    found = []
    for part in [p for p in PARTS.split(str(question or "")) if p.strip()]:
        if NOT_ANNUAL.search(part):
            continue
        its = items(part, names)
        chosen = [f for f in pick(part, figures, names, n) if one_word(its, f)]
        best = max((coverage(its, f["words"]) for f in chosen), default=0.0)
        already = coverage(its, {w for x in served for w in words(x)})
        if best >= COVER and best > already:
            found.append([f for f in chosen if coverage(its, f["words"]) >= 0.5 * best])
    out = []                                         # every part of the question gets its share of the lines
    for part in found:
        out += [f for f in part if f not in out][:max(3, n // len(found))]
    return out[:max(n, 3 * len(found))]


def show_value(v, unit):
    """As printed in most filings: "$4,168.2 million", "$6.355 million", "$5.66 per share", "21.0%"."""
    if v is None:
        return ""
    sign, a = ("-" if v < 0 else ""), abs(v)
    short = f"{a / 1e6:,.3f}".rstrip("0").rstrip(".")
    if unit == "USD":
        return f"{sign}${short} million" if a >= 1e6 else f"{sign}${a:,.0f}"
    if unit == "USD/shares":                         # two decimals, or as many as the filing gives ($0.795)
        t = f"{a:,.4f}".rstrip("0")
        return f"{sign}${t + '0' * max(0, 2 - len(t.split('.')[1]))} per share"
    if unit == "shares":
        return f"{sign}{short} million shares" if a >= 1e6 else f"{sign}{a:,.0f} shares"
    return f"{sign}{a * 100:.1f}%" if a <= 2 else f"{sign}{a:g}"


def change(f):
    now, was = f["now"], f["before"]
    if was is None or f["unit"] not in ("USD", "USD/shares") or now == was:
        return ""
    pct = f" ({100 * (now - was) / was:+.1f}%)" if was > 0 and now >= 0 else ""
    x = show_value(now - was, f["unit"])
    return f"; change {'' if x.startswith('-') else '+'}{x}{pct}"


def wants_figures(question):
    return bool(ASKS_FIGURE.search(question or ""))


HEAD = ("Other figures of the same 10-K as the company filed them with the SEC (XBRL), under their SEC names, the best "
        "match for the question first. They are totals of the WHOLE company for the whole fiscal year. When the question "
        "asks for the company's own figure and a name here says it, answer with that figure and the change given with it, "
        "even if a passage shows another number: a passage can be about a subsidiary, a part of the amount or another "
        "year. Never use a line for a segment, region, product, share class, fair-value level or quarter; for those, and "
        "when no name here is what the question asks for, use the passages.")


def between(rows):
    """"Difference FY2024 <name>: A is higher than B by ..." for a figure shown for two companies, so the model does
    no arithmetic (the comparison prompt tells it to use the differences given)."""
    out = []
    for (y, concept), xs in rows.items():
        if len(xs) >= 2 and xs[0][1]["unit"] == xs[1][1]["unit"] and xs[0][1]["now"] != xs[1][1]["now"]:
            (ca, a), (cb, b) = sorted(xs[:2], key=lambda t: -t[1]["now"])
            gap = a["now"] - b["now"]
            d = f"{gap * 100:.1f} percentage points" if a["unit"] == "pure" and a["now"] <= 2 else show_value(gap, a["unit"])
            pct = f" ({100 * gap / b['now']:+.1f}%)" if b["now"] > 0 and a["unit"] != "pure" else ""
            out.append(f"Difference FY{y} {a['label']}: {ca} is higher than {cb} by {d}{pct}")
    return out


def source(fig, question, companies, years, names=(), metrics=(), shown=(), tag="D2"):
    """-> a source dict like answer.build_sources' (the model's [D2]), or None when no SEC figure fits the question.
    names: other names of the companies (tickers, aliases); metrics: what [D1] serves for this question; shown:
    {(company, fiscal year, value)} of its rows."""
    if not companies or not wants_figures(question):
        return None
    names, served, shown = list(names) + list(companies), served_names(metrics), set(shown)
    lines, used, seen, rows = [], [], set(), defaultdict(list)
    for comp in list(companies)[:3]:
        for y in sorted(years, reverse=True)[:3] or [fig.latest_year(comp)]:
            chosen = wanted(question, fig.of(comp, y), names, served) if y else []
            chosen = [f for f in chosen if (comp, f["concept"], y) not in seen and (comp, y, f["now"]) not in shown]
            if not chosen:
                continue
            lines.append(f"{comp}, fiscal year {y}:")
            for f in chosen:
                was = f"; FY{y - 1}: {show_value(f['before'], f['unit'])}" if f["before"] is not None else ""
                lines.append(f"  {f['label']}: FY{y}: {show_value(f['now'], f['unit'])}{was}{change(f)}")
                seen.add((comp, f["concept"], y))
                rows[(y, f["concept"])].append((comp, f))
            used.append((comp, y))
    if not lines:
        return None
    return {"tag": tag, "company": ", ".join(dict.fromkeys(c for c, _ in used)), "company_key": used[0][0],
            "year": max(y for _, y in used), "section": "Other figures filed with the SEC (XBRL)", "pages": [],
            "pdf_pages": [], "type": "structured", "text": "\n".join([HEAD] + lines + between(rows)), "rows": [],
            "shown": "\n".join(lines + between(rows))}                # for the screen: without the notes to the model


def cards(con, path, n=LINES):
    """Is the figure of each number card among the lines? (free, no model)"""
    from number_cards import DISPLAY
    fig, rows = Figures(con), list(csv.DictReader(open(path, encoding="utf-8-sig")))
    hit, first, miss = 0, 0, []
    for r in rows:
        got = wanted(r["question"], fig.of(r["company"], int(r["year"])),
                     [r["company"], DISPLAY.get(r["company"], "")], (), n)
        at = next((i for i, f in enumerate(got, 1) if f["concept"] == r["concept"]
                   and abs(f["now"] - float(r["sec_value"])) <= 0.005 * abs(float(r["sec_value"]))), None)
        hit, first = hit + bool(at), first + (at == 1)
        if not at:
            miss.append(f"  {r['id']} {r['company']} FY{r['year']} {r['concept']}")
    print(f"{len(rows)} cards: the right SEC figure is among the {n} lines in {hit}, first in {first}")
    print("\n".join(miss[:40]))
    return hit


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="SEC figures found by the words of a question")
    ap.add_argument("--db", default=str(DB))
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("cards")
    c.add_argument("--gold", required=True)
    s = sub.add_parser("show")
    s.add_argument("question")
    s.add_argument("--company", action="append", required=True)
    s.add_argument("--year", action="append", type=int, default=[])
    a = ap.parse_args()
    if not Path(a.db).exists():
        raise SystemExit(f"Database not found: {a.db}")
    con = sqlite3.connect(a.db)
    if a.cmd == "cards":
        cards(con, a.gold)
    else:
        src = source(Figures(con), a.question, a.company, a.year)
        print(src["text"] if src else "no figure fits")


if __name__ == "__main__":
    main()
