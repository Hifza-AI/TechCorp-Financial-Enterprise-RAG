"""
main_points.py  -  what the story of a year has to say: the biggest reason, not just a true one.

Why (2 Jan 2027). Every sentence of a story can agree with its source while the event of the year is missing. Hifza found it at Block: its story of 2021 told
of marketing and hiring, all of it true, and never said what lifted the sales most. Reading 769 years of 110 companies beside the SEC figures showed two kinds:
  - the net income was decided outside the daily business, and the story gave a reason of the daily business. Amazon 2022 told of wages and warehouses; the
    loss came from its shares in Rivian. Such reasons were missing in about half of these 146 years;
  - the sales moved much, and the story said only "sales rose sharply": Exxon 2022 without a word on the price of oil. About one year in eight.
The writer got the effects of tax, investments and the rest for the last year only. Now every year has them, and a finished story is held against them:

  1. outside_part()   Python: the part outside the daily business that moved the net income of a year most, or nearly as much as the daily business; named with the line of the SEC data
  2. sales_reasons()  the filing's own reasons for the sales, the ones that speak of the most money first
  3. gaps()           the years whose story leaves one of the two out
  4. completed()      the model tells these years once more, with the missing reason and its passages in front of it; what is still missing then, Python adds
A year that already says both is not touched, and nothing is paid for it.
"""
import json
import re
import sqlite3

import analyst as AY
import reasons as RS
import why as W

LEAST = 0.05                                               # a net income, or sales, that moved less need no reason of their own
SECOND = 0.4                                               # a part outside the daily business that made so much of the move has to be named beside it
TAX, SOLD, OTHER = "income tax", "businesses sold or split off", "interest, investments and other items"
DAILY, PRE_TAX = {"sales", "operating costs"}, {"sales", "costs and other items before tax"}
INNER = ("old", "parts", "item")                           # what figures() adds to a year for this file; a page does not need it

# lines of the SEC data that stand below the daily business: (concept, everyday words, +1 for an income and -1 for a cost, how a text speaks of it)
ITEMS = [(re.compile(rf"(?:{rx})", re.I), words, sign, about) for rx, words, sign, about in (
    (r"(?:EquitySecurities|MarketableSecurities|DebtAndEquitySecurities)\w*GainLoss|(?:Unrealized)?GainLossOn(?:SaleOf)?(?:\w+)?Investments?\w*|EquityMethodInvestmentRealizedGainLoss\w*",
     "gains and losses on its investments", 1, r"invest\w*|stakes?|shares? (?:in|of)|equity|securities"),
    (r"InterestExpense(?:Nonoperating|Debt|NetOfCapitalizedInterest)?|InterestAndDebtExpense|InterestIncomeExpenseNet", "interest on its debt", -1, r"interest|debts?|borrow\w*|loans?"),
    (r"InvestmentIncomeInterest|InvestmentIncomeInterestAndDividend|InterestAndDividendIncomeOperating", "the interest it earned", 1, r"interest|cash and investments"),
    # no interest alone: at UPS this line holds the yearly revaluation of the pension plans ($9.6 billion in 2021), at Wendy's the sale of a stake
    (r"InvestmentIncomeInterestAndOther|InterestAndOtherIncome|InvestmentIncomeNet", "income from investments and other items", 1, r"invest\w*|pensions?|retirement|stakes?|other income|interest"),
    (r"GainsLossesOnExtinguishmentOfDebt", "paying back debt early", 1, r"debts?|notes|loans?"),
    (r"NetPeriodicDefinedBenefitsExpenseReversalOfExpenseExcludingServiceCostComponent", "its pension plans", -1, r"pensions?|retirement"),
    (r"ForeignCurrencyTransactionGainLossBeforeTax", "changes of exchange rates", 1, r"currenc\w+|exchange rates?"),
    (r"IncomeLossFromEquityMethodInvestments", "its share in the result of other companies", 1, r"invest\w*|stakes?|shares?|ventures?|partners?"),
    (r"(?:Goodwill|Asset|GoodwillAndIntangibleAsset)Impairment(?:Loss|Charges)|ImpairmentOf(?:LongLived|Intangible)Assets\w*", "write-downs of what it owns", -1, r"write-?downs?|wrote|written|impair\w*|value of what it owns"),
    (r"NetIncomeLossAttributableTo(?:Redeemable)?NoncontrollingInterest", "the part that belongs to outside owners", -1, r"outside owners?|partners?|minority"))]
NET_INTEREST = re.compile(r"InterestIncomeExpenseNet$")      # an income when positive, unlike the other lines of interest

_AMOUNT = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s?(million|billion)", re.I)
_SCALE = {"million": 1e6, "billion": 1e9}
_MOVES = r"(?:increas\w+|decreas\w+|grew|growth|rose|fell|declin\w+|up|down|higher|lower|drop\w*|added|contribut\w+|reduc\w+)"
_LEVEL = re.compile(r"\b(?:to|from|compared (?:with|to)|was|were|of|totaled|at)\s+(?:a total of |approximately |about |an? )?$", re.I)
_SHARE = re.compile(rf"\b{_MOVES}\b[^.;]{{0,60}}?\d+(?:\.\d+)?\s?(?:%|percent)|\d+(?:\.\d+)?\s?(?:%|percent)\s+(?:increase|decrease|growth|decline)", re.I)
_TOTAL = re.compile(r"\b(?:total|consolidated|our|net|worldwide|full-year|company|overall)\s+(?:\w+\s+){0,2}(?:revenues?|sales)\b|(?:^|[.:]\s+)(?:net |total )?(?:revenues?|sales)\b", re.I)
_PART = re.compile(r"\bsegments?\b|\bdivisions?\b|\bbusiness units?\b|\b(?:barrels|tons|units) (?:per|a) day\b", re.I)
_OF_PART = re.compile(r"\b(?:sales|revenues?) (?:for|of|in|from) (?:the |our )?(?!fiscal|\d)[A-Z]")          # "Sales for Measurement & Analytical Instrumentation"
_ALWAYS = re.compile(r"\b(?:typically|generally|depends?|continues? to|are impacted|is impacted|(?-i:may)|can|excluded|until)\b", re.I)
_QUARTER = re.compile(r"\b(?:first|second|third|fourth)[- ]quarter\b|\bthree months\b|\bquarter (?:ended|of)\b", re.I)
_COST = re.compile(r"\b(?:costs?|expenses?|amortization|depreciation|headcount|provision|margins?)\b", re.I)
_SALES = re.compile(r"\b(?:sales|revenues?)\b", re.I)
SELLS = re.compile(r"\b(?:sales|revenues?|volumes?|pric(?:es?|ing)|demand|customers?|orders?|traffic|bookings?|subscri\w+|acqui\w+|divest\w+|sold|bought|buy)\b", re.I)
_CAUSE = re.compile(r"\b(?:due|driven|attributable|result of|reflect\w*|because|led by|primarily|contributed|owing)\b", re.I)
_PLAIN = {w[:6] for w in """product products service services segment segments customer customers compared versus result results partially offset impact primarily approximately reflecting reflects
attributable consolidated worldwide related including included during strong strength continued total across offering offerings mainly largely well certain various number amount percent following year years
fiscal quarter prior change changes contributed contribution significant driven particularly excluding overall existing additional improvement improved growing increase increased decrease decreased higher
lower growth sales sale revenue revenues company companies business million billion from that this with which than they their more less also because while ended december january june september october
were when have been both each other into""".split()}


# ---------- what decided the net income ----------

def item_of(found, effect):
    """The line of the SEC data that makes most of an effect below the daily business: {words, sign, before, now}, or None. Its own move has to explain between half and one
    and a half times the effect, so a line that only sounds right is never named."""
    best = None
    for f in found:
        if None in (f.get("now"), f.get("before")):
            continue
        for rx, words, sign, about in ITEMS:
            if rx.fullmatch(f["concept"]):
                sign = 1 if NET_INTEREST.match(f["concept"]) else sign
                moved = sign * (f["now"] - f["before"])
                if effect and 0.5 <= moved / effect <= 1.5 and (best is None or abs(moved - effect) < best[0]):
                    best = (abs(moved - effect), {"words": words, "about": about, "sign": sign, "before": f["before"], "now": f["now"]})
    return best[1] if best else None


def measure(db, company, raw, y):
    """What figures() adds to a year: last year's figures as this year's filing shows them, the parts of the move of net income, and the line that decided it."""
    if y - 1 not in raw:
        return {}
    old = W.like_for_like(db, company, raw, y)
    out = {"old": {k: old.get(k) for k in ("revenue", "net_income", "operating_income")}, "parts": W.parts_of(old, raw[y], W.income_tax(db, company, y), W.sold_business(db, company, y))}
    d = outside_part({"net_income": raw[y].get("net_income"), **out})
    return {**out, "item": item_of(AY.own_figures(db, company, y), d["effect"]) if d and d["part"] == OTHER else None}


def outside_part(r):
    """{part, before, now, effect, daily, move, whole, main}: the largest part outside the daily business that pushed the net income of a year the way it went. `main`: it weighed more than
    the daily business; otherwise it made at least 40% of the move (Intel 2024: $8.9 billion of a fall of $20.4 billion was tax). None when neither holds, or when the net income hardly
    moved. Sales and running costs belong together: more sales are no gain when the costs took more. `whole`: the data has an operating income."""
    parts, old = r.get("parts") or [], (r.get("old") or {}).get("net_income")
    if not parts or old is None or r.get("net_income") is None:
        return None
    move = r["net_income"] - old
    if not move or abs(move) < LEAST * abs(old):
        return None
    way, whole = 1 if move > 0 else -1, any(p[0] == "operating costs" for p in parts)
    daily = sum(p[3] for p in parts if p[0] in (DAILY if whole else PRE_TAX))
    top = max((p for p in parts if p[0] not in (DAILY if whole else PRE_TAX)), key=lambda p: p[3] * way, default=None)
    if top is None or top[3] * way <= 0:
        return None
    main = top[3] * way > daily * way
    return {"part": top[0], "before": top[1], "now": top[2], "effect": top[3], "daily": daily, "move": move, "whole": whole, "main": main} if main or abs(top[3]) >= SECOND * abs(move) else None


def deciding(r):
    """The part outside the daily business when it moved the net income of a year most, else None."""
    d = outside_part(r)
    return d if d and d["main"] else None


def small_daily(r, way):
    """The daily business explains less than a third of this move of net income, and something else more than that: "those costs grew faster than sales, so profit fell 89%"
    (Salesforce 2020) when the tax took three times as much."""
    d = deciding(r)
    return bool(d and d["move"] * way > 0 and d["daily"] * way < abs(d["move"]) / 3)


def clause(r):
    """That part as half a sentence with its amounts: "gains and losses on its investments turned from a gain of $11.53 billion into a loss of $16.81 billion"."""
    d, money = outside_part(r), W.money
    if not d:
        return ""
    a, b = d["before"], d["now"]
    if d["part"] == TAX:
        if a >= 0 and b >= 0:
            return f"the tax bill {'rose' if b > a else 'fell'} to {money(b)} from {money(a)} the year before"
        if b < 0 <= a:
            return f"a tax benefit of {money(-b)} came in, after a tax bill of {money(a)} the year before"
        if a < 0 <= b:
            return f"a tax benefit of {money(-a)} the year before was gone, and the tax bill was {money(b)}"
        return f"the tax benefit {'grew' if b < a else 'shrank'} to {money(-b)} from {money(-a)} the year before"
    if d["part"] == SOLD:
        return f"businesses that it sold or split off {'added' if d['effect'] > 0 else 'took'} {money(abs(d['effect']))} compared with the year before"
    x = r.get("item")
    if not x:
        return f"interest, investments, write-downs and other items outside the daily business {'added' if d['effect'] > 0 else 'took'} {money(abs(d['effect']))} compared with the year before"
    a, b = x["sign"] * x["before"], x["sign"] * x["now"]      # above zero: it brought money
    if a > 0 > b:
        return f"{x['words']} turned from a gain of {money(a)} into a loss of {money(-b)}"
    if a < 0 < b:
        return f"{x['words']} turned from a loss of {money(-a)} into a gain of {money(b)}"
    some = lambda v: money(v) if round(v / 1e5) else "almost nothing"
    return f"{x['words']} brought {some(b)} after {some(a)} the year before" if b >= 0 and a >= 0 else f"{x['words']} cost {some(-b)} after {some(-a)} the year before"


def sentence(r):
    """What a story left out, in Python's own words and from SEC figures alone; "" when nothing outside the daily business weighed much."""
    d = outside_part(r)
    if not d:
        return ""
    way, money = d["move"] > 0, W.money
    word = "profit" if min(r["net_income"], r["old"]["net_income"]) >= 0 else "result"
    what = clause(r).replace(" and other items outside the daily business", " and other items")
    if not d["main"]:
        return f"Something outside the daily business {'lifted' if way else 'pulled down'} the {word} as well: {what} [D1]."
    own = "The daily business itself earned" if d["whole"] else "Before tax the company earned"
    daily = (f"{own} about as much as the year before" if abs(d["daily"]) < LEAST * abs(d["move"]) else
             f"{own} {money(abs(d['daily']))} {'more' if d['daily'] > 0 else 'less'} than the year before")
    first, where = f"What lifted the {word} most" if way else f"What pulled the {word} down most", "was the income tax" if d["part"] == TAX else "came from outside the daily business"
    return f"{first} {where}: {what} [D1]. {daily} [D1]."


def effects(r):
    """All parts of the move in one line, for FACTS and for the source that stands behind [D1]."""
    if not r.get("parts") or (r.get("old") or {}).get("net_income") is None:
        return ""
    whole = any(p[0] == "operating costs" for p in r["parts"])
    own = DAILY if whole else PRE_TAX
    say = lambda name, v: f"{name} {'added' if v > 0 else 'took'} {W.money(abs(v))}"
    step, ops = sum(p[3] for p in r["parts"] if p[0] in own), r.get("operating_income") if whole else None
    level = "" if ops is None else f" and {'made a profit' if ops > 0 else 'lost'} of {W.money(abs(ops))}".replace("lost of", "lost")
    gave = lambda v: f"a gain of {W.money(v)}" if v > 0 else f"a loss of {W.money(-v)}" if v < 0 else "nothing"
    told = lambda p: f"{p[0]} brought {gave(p[2])} after {gave(p[1])} the year before" if p[0] == SOLD and None not in p[1:3] else say(p[0], p[3])          # "businesses took $13.35 billion" became a burden; the gain of the year before was only gone (eBay 2022)
    parts = [f"{'the daily business' if whole else 'before tax the company'} earned {W.money(abs(step))} {'more' if step > 0 else 'less'} than the year before{level}"] + [told(p) for p in r["parts"] if p[0] not in own and p[3]]
    d, moved = outside_part(r), abs(r["net_income"] - r["old"]["net_income"]) >= LEAST * abs(r["old"]["net_income"])
    own = ". MAIN REASON: the daily business itself" if whole and moved and not (d and d["main"]) else ""
    return f"FY{r['year']}, what moved net income against the year before: {'; '.join(parts)}{own}" + (f". {'MAIN REASON' if d['main'] else 'ALSO LARGE'}: {clause(r)}" if d else "")


# ---------- does a text say it? ----------

_GOOD = r"gains?|income|benefits?|profit from selling"
_BAD = r"charges?|write-?(?:downs?|offs?)|wrote (?:down|off)|impairments?|settlements?|loss(?:es)?|interest|debt|pension cost"
# a thing of the year before that is not there any more, or a smaller one; "it will not repeat" speaks of the next year and is taken out first
_GONE = re.compile(rf"\b(?:not (?:repeat|return|recur|come back)|gone|absen\w+|missing|no longer|without|disappear\w*|returned to normal|back to normal)\b|\b(?:lower|smaller|less|fewer|no) (?:[\w-]+ ){{0,3}}(?:{_GOOD}|{_BAD})\b", re.I)
_NEXT = re.compile(r"\b(?:will|may|would|should|can) not (?:repeat|return|recur|come back|happen again)\b|\blower (?:its )?future tax\w*|\btax losses\b", re.I)
_TAX_HELPS = re.compile(r"\btax (?:benefit|credit)|\b(?:lower|smaller|less|no) (?!future)(?:\w+ ){0,2}tax|\btax(?:es)?\b[^.;]{0,60}\b(?:fell|lower|less|helped|lifted|added|shrank|became a benefit|turned into a benefit)\b", re.I)
_TAX_HURTS = re.compile(r"\b(?:higher|bigger|larger|more) (?:\w+ ){0,2}tax|\btax(?:es)?\b[^.;]{0,70}\b(?:rose|higher|more|cut|took|hurt|normal|swung|pulled|grew|weighed|jumped)\b|\btax benefit\w*[^.;]{0,60}\b(?:not repeat|gone|absen\w+|missing|shrank|smaller)|\b(?:absence|loss|end) of (?:\w+ ){0,3}tax benefit", re.I)
_ABOUT = {TAX: re.compile(r"(?<!before )(?<!pre-)(?<!after )\btax(?:es)?\b(?! software)", re.I),
          SOLD: re.compile(r"\b(?:sale of|sales? gains?|the sale|sold (?!more|less|fewer|for)|selling (?:its|the|a) |split[- ]?off|spin-?off|spun|divest\w*|separat\w*|discontinued)\b", re.I),
          OTHER: re.compile(r"\b(?:outside (?:of )?the daily business|investments?(?! in)|stakes?|shares? in|equity|pensions?|retirement plans?|interest|debt|write-?downs?|wrote (?:down|off)|impairments?|one-off|one-time|settlements?|"
                            r"currenc\w+|exchange rates?|derivatives?|hedg\w+|other (?:income|items)|outside owners|gains? (?:on|from)|loss(?:es)? (?:on|from))\b", re.I)}


def says(r, text, sentences):
    """Does the text name the large part outside the daily business? Its amount is proof; otherwise a sentence about that part that points the right way: a gain in a better year, a
    charge in a worse one, or the other way round when it says that the thing did not repeat."""
    d = outside_part(r)
    if not d:
        return True
    plain = re.sub(r"\[[SD]\d+\]", "", text)
    x = r.get("item") or {}
    amounts = [abs(v) for v in (d["effect"], x.get("now"), x.get("before"), *((d["now"], d["before"]) if d["part"] == TAX else ())) if v]
    up, about = d["move"] > 0, re.compile(rf"\b(?:{x['about']})\b", re.I) if x else _ABOUT[d["part"]]
    for s in sentences(plain):
        s = _NEXT.sub("", s)
        told = [float(a.replace(",", "")) * _SCALE[u.lower()] for a, u in _AMOUNT.findall(s)]
        if any(abs(v - a) <= 0.015 * a for v in told for a in amounts):        # "$16.8 billion" for $16.81 billion
            return True
        if not about.search(s):
            continue
        if told and max(told) < 0.4 * abs(d["effect"]):      # UPS 2020: a write-down of $686 million beside an effect of $3.7 billion is not the main thing
            continue
        if d["part"] == TAX:
            if _TAX_HURTS.search(s) if not up else _TAX_HELPS.search(s) and not _TAX_HURTS.search(s):
                return True
            continue
        gone = bool(_GONE.search(s))
        good, bad = bool(re.search(rf"\b(?:{_GOOD})\b", s, re.I)), bool(re.search(rf"\b(?:{_BAD})\b", s, re.I))
        pushed = bool(re.search(r"\b(?:lifted|added|helped|raised|boosted|rose|jumped|produced|brought|booked|turned|drove|came from|made)\b" if up else
                                r"\b(?:cut|took|hurt|lowered|pulled|reduced|weighed|fell|dragged|drove|turned|caused|booked)\b", s, re.I))
        if (good and not gone and pushed or bad and gone) if up else (bad and not gone and (pushed or d["part"] == OTHER) or good and gone):
            return True
        if d["part"] == SOLD and (pushed or not up and gone):
            return True
    return False


def mentions(r, text):
    """Is the deciding part at least spoken of? For texts that are not about one year alone."""
    d = deciding(r)
    return not d or bool(_ABOUT[d["part"]].search(text))


# ---------- the reasons for the sales ----------

def _moved_by(text):
    """The amounts that a sentence gives as a move, not as a level: in "increased by $5.4 billion to $10.0 billion" the first one."""
    out = []
    for m in _AMOUNT.finditer(text):
        v, before, after = float(m[1].replace(",", "")) * _SCALE[m[2].lower()], text[:m.start()], text[m.end():m.end() + 24]
        if (re.match(r"\s*,?\s*(?:or (?:approximately )?\d|(?:increase|decrease|higher|lower|decline|growth)\b)", after, re.I)
                or re.search(rf"\b{_MOVES}\b(?: (?:by|of|an additional|approximately|about|primarily|over|nearly|more than))*\s*$", before, re.I)
                or re.search(rf"\b{_MOVES}\b[^.;$]{{0,40}}$", before, re.I) and not _LEVEL.search(before)):
            out.append(v)
    return out


_OPENS = re.compile(r"^(?:The|This) (?:\w+ )?(?:increases?|decreases?|declines?|growth|improvements?|changes?) (?:in|of) ([^.]{3,90}?)(?= (?:was|were|is|are|reflects?|reflected|resulted|for|during|in (?:fiscal|20\d\d)|from|compared)\b)", re.I)


def _subject(text):
    """What a sentence is about, before it says that it moved."""
    m = _OPENS.match(text)
    verb = None if m else re.search(rf"\b{_MOVES}\b", text, re.I)
    return m[1] if m else text[:verb.start()] if verb else text


def _way(text):
    a, b = RS.UP.search(text), RS.DOWN.search(text)
    return 0 if not a and not b else 1 if a and (not b or a.start() < b.start()) else -1


def _rows(company, year, lines):
    if not RS.DB.exists():
        return []
    con = sqlite3.connect(f"file:{RS.DB}?mode=ro", uri=True)
    try:
        con.row_factory = sqlite3.Row
        return [dict(x) for x in con.execute("SELECT * FROM reasons WHERE company = ? AND year = ? ORDER BY rowid", (company, int(year))) if x["line"] in lines]
    finally:
        con.close()


def largest(text):
    """The largest move that a sentence speaks of, 0 without an amount."""
    return max(_moved_by(text), default=0)


def said_in(row):
    return f"{row['before']} {row['sentence']}".strip() if row.get("before") else row["sentence"]


def sales_reasons(company, r, want=4):
    """The filing's reasons for the sales of a year: first the one that explains the whole move, then those with the largest amounts in the same direction. Each row gets "size":
    4 = its amount or percentage is the move of the company's sales itself, 3 = all sales, 2 = a part with a figure, 1 = anything else."""
    old, out, seen = r["old"]["revenue"], [], set()
    step = r["revenue"] - old
    for x in _rows(company, r["year"], ("revenue",)):
        t = said_in(x)
        head = _subject(t)
        cost, sale = _COST.search(head), _SALES.search(head)
        if _QUARTER.search(t) or cost and (not sale or cost.start() < sale.start()) or _way(t) * step <= 0 or t in seen:
            continue
        seen.add(t)
        v, share = max(_moved_by(t), default=0), [float(n) for n in re.findall(r"(\d+(?:\.\d+)?)\s?(?:%|percent)", t[:260])]
        whole = bool(_TOTAL.search(t[:170])) and not _PART.search(t[:170]) and not _OF_PART.search(t[:110]) and not _ALWAYS.search(t[:170])
        exact = abs(v - abs(step)) <= 0.04 * abs(step) or whole and any(abs(n - abs(100 * step / old)) <= 0.6 for n in share) or bool(re.search(r"\d+(?:\.\d+)?% of the total (?:increase|decrease|growth)", t))
        out.append({**x, "amount": v, "size": 4 if exact else 3 if whole and _CAUSE.search(t) else 2 if v or _SHARE.search(t) else 1})
    return sorted(out, key=lambda x: (-x["size"], -x["amount"]))[:want]


def _words(text):
    return {w[:6] for w in re.findall(r"[a-z]{4,}", text.lower())} - _PLAIN


def names_sales(text, reasons, source, sentences, usual=()):
    """Does the text give the filing's main reason for the sales? `source`: {tag: text}; `usual`: words that stand in most reasons of this company and year, so they prove nothing:
    "Cash App" was in the story of Block 2021, and the bitcoin that brought half of the growth was not."""
    told = any(SELLS.search(s) and any(_SALES.search(source.get(t, "")) for t in re.findall(r"\[(S\d+)\]", s)) for s in sentences(text))
    if not reasons:
        return told
    have, top = _words(re.sub(r"\[[SD]\d+\]", "", text)), reasons[0]
    near = enough = 0
    for x in reasons[:3]:
        if x["size"] < top["size"] and enough or x["amount"] < 0.5 * top["amount"] and x["size"] == top["size"]:
            continue
        t = said_in(x)
        m = _CAUSE.search(t)
        key = ((_words(t[m.start():]) if m else _words(t)) | _words(_subject(t)[:110])) - set(usual)
        enough = enough or len(key) >= 3                     # "driven by growth in all categories" names nothing: the next reason counts as well
        near = max(near, min(2, len(have & key)) if len(key) > 2 else 2 * bool(have & key))
    return told and near >= 2


def usual_words(company, year):
    """Words that stand in more than four of ten reasons of this filing."""
    rows = [_words(said_in(x)) for x in _rows(company, year, [name for name, _ in RS.LINES])]
    count = {}
    for w in (w for ws in rows for w in ws):
        count[w] = count.get(w, 0) + 1
    return {w for w, n in count.items() if len(rows) > 4 and n > 0.4 * len(rows)}


def sales_step(r):
    old = (r.get("old") or {}).get("revenue")
    return r["revenue"] / old - 1 if old and r.get("revenue") else 0


def gaps(f, stories, source, sentences):
    """{year: {"profit", "sales"}}: what the story of a year leaves out. `stories`: {year: text}."""
    out = {}
    for r in f["rows"]:
        text, lacks = stories.get(r["year"]), set()
        if not text or not r.get("parts"):
            continue
        if not says(r, text, sentences):
            lacks.add("profit")
        if abs(sales_step(r)) >= LEAST and not names_sales(text, sales_reasons(f["company"], r), source, sentences, usual_words(f["company"], r["year"])):
            lacks.add("sales")
        if lacks:
            out[r["year"]] = lacks
    return out


# ---------- the passages ----------

LINES = {TAX: ("tax",), OTHER: ("interest and other", "income before tax", "net income"), SOLD: ("net income", "interest and other", "income before tax")}
ASK = {"sales": "total net sales revenues {way} compared with the year before primarily due to prices volumes",
       TAX: "provision for income taxes effective tax rate changed compared with the year before, one-time benefit, valuation allowance",
       OTHER: "other income (expense) net changed compared with the year before, gains or losses on equity investments, interest expense, pension",
       "prices": "earnings factor analysis: price, higher or lower realizations increased or decreased earnings, margins, volume",
       SOLD: "income from discontinued operations, gain or loss on the sale or separation of a business"}
AT = {"sales": re.compile(r"(?:net sales|sales and other operating revenues?|revenues?|realizations?|prices)\b[^.]{0,140}\b(?:increas|decreas|higher|lower|grew|declin|rose|fell)", re.I),
      TAX: re.compile(r"(?:provision for|benefit from|expense for)[^.]{0,40}income tax|effective (?:income )?tax rate|valuation allowance", re.I),
      OTHER: re.compile(r"other (?:income|expense)[^.]{0,120}|(?:equity|marketable) (?:securities|investments)[^.]{0,80}(?:gain|loss)|mark-to-market|(?:gain|loss)(?:es|s)? (?:on|from)[^.]{0,40}investments?", re.I),
      SOLD: re.compile(r"discontinued operations|(?:gain|loss) on[^.]{0,40}(?:sale|disposal|separation|divestiture)|(?:completed|closed)[^.]{0,40}(?:sale|separation|divestiture)", re.I)}


_PRICE = re.compile(r"\b(?P<way>higher|lower) (?:\w+ ){0,3}realizations? (?P<did>increased|improved|decreased|reduced) earnings by (?:about |approximately )?\$ ?(?P<n>[\d.,]+) (?P<unit>million|billion)", re.I)


def price_sentence(sources):
    """Exxon 2022: what the price of oil did, when the story still says only that sales rose."""
    for s in sources:
        m = _PRICE.search(s["text"])
        if m:
            v, up = float(m["n"].rstrip(".,").replace(",", "")) * _SCALE[m["unit"].lower()], m["way"].lower() == "higher"
            return f"{'Higher' if up else 'Lower'} prices for the oil and gas that it sold {'added' if up else 'took'} {W.money(v)} {'to' if up else 'from'} the earnings of that business [{s['tag']}]."
    return ""


def _cut(s, rx):
    """A long passage from the place where it speaks of the matter."""
    m = rx.search(s["text"])
    at = max(0, s["text"].rfind(". ", 0, m.start()) + 2) if m and m.start() > 300 else 0
    return {**s, "text": s["text"][at:]} if at else s


def passages(f, r, lacks, retriever, have):
    """(new sources without tags, {"sales" or "profit": the sources that give this reason, the best first}) for the missing reasons of a year: the filing's own sentences first, then
    a search when none of them has an amount that fits."""
    y, name, company, out, on = r["year"], f["name"], f["company"], [], {}

    def add(kind, rows, topic, enough):
        new, mine = [], on.setdefault(kind, [])
        for x in rows:
            at = next((s for s in have + out if x["sentence"][-110:] in s["text"][:900]), None)
            if at is None:
                new.append(x)
            elif at not in mine:
                mine.append(at)
        known = [s["text"] for s in have + out]
        more = W.as_sources(new, company)
        if not enough:
            way = "increased" if r["revenue"] > r["old"]["revenue"] else "decreased"
            found = W.searched(retriever, f"{name} fiscal {y} {ASK[topic].format(way=way)}", company, {str(y)}, have + out, 8)
            found = sorted((_cut(s, AT[topic]) for s in found if AT[topic].search(s["text"])), key=lambda s: -len(_AMOUNT.findall(s["text"][:900])))
            found = [s for s in found if not any(s["text"][-110:] in k for k in known)][:2]
            if topic == "sales" and not any(_CAUSE.search(s["text"][:900]) and _SALES.search(s["text"][:900]) for s in found):        # Exxon explains its earnings, never its sales
                found = [{**s, "text": s["text"][max(0, s["text"].rfind("Price", 0, _PRICE.search(s["text"]).start())):]} for s in
                         W.searched(retriever, f"{name} {y} {ASK['prices']}", company, {str(y)}, have + out, 10) if _PRICE.search(s["text"])][:2] + found[:1]
            more += found
        out.extend(more)
        place = lambda s: next((i for i, x in enumerate(rows) if x["sentence"][-110:] in s["text"]), 99)
        mine[:] = sorted(mine + more, key=place)
    if "sales" in lacks:
        rows = sales_reasons(company, r)
        add("sales", rows, "sales", any(x["size"] >= 2 for x in rows))
    d = outside_part(r)
    if "profit" in lacks and d:
        want = abs(d["effect"])
        off = lambda x: min((abs(v - want) / want for v in (float(a.replace(",", "")) * _SCALE[u.lower()] for a, u in _AMOUNT.findall(said_in(x)))), default=9)
        rows = sorted((x for x in _rows(company, y, LINES[d["part"]]) if not _QUARTER.search(said_in(x))), key=lambda x: (off(x), LINES[d["part"]].index(x["line"])))[:3]
        add("profit", rows, d["part"], any(off(x) < 0.3 for x in rows))
    return out, on


# ---------- telling the year once more ----------

COMPLETE = """You are a senior equity analyst and the last reader of a report before it is printed. Every sentence of the years below agrees with its source, but these years leave out what mattered most.
You get FACTS (computed in Python from SEC figures, their tag is [D1]; they decide what weighed most), the YEARS AS WRITTEN and SOURCES (sentences of the company's own 10-K filings).
{style}
JSON: {{"years": [{{"year": 2022, "title": "three to six words that name what decided the year", "text": "three to six sentences, 50 to 110 words"}}], "numbers": "four or five sentences on all years together"}}
- one entry for every year under YEARS AS WRITTEN and for no other year
- a year whose MAIN REASON lies outside the daily business begins with it, in everyday words, with its amount and the tag [D1]; then comes what was behind it, when a source of the same year tells it. Example:
  "The company lost money although its daily business earned some. Its shares in a maker of electric cars had lost much of their value, and investments turned from a gain of $2.1 billion into a loss of
  $3.4 billion [D1][S41]."
- a year with ALSO LARGE names this second reason too, in one sentence with its amount and the tag [D1]
- a year with a line SALES also says what moved the sales most, with the tag of its source: the reason behind the largest amount, or the one that the filing names first
- the sales of an oil company follow its prices: a source that says what higher or lower realizations (the prices it got) did to the earnings gives the reason for the sales as well
- "earned less than the year before" is no loss: say that the daily business lost money only when FACTS say that it lost
- a tag stands only behind a sentence that its source really says; a figure of FACTS needs [D1] alone. Never open with "That is why"
- higher costs or wages are never the reason for a lower net income when FACTS give another MAIN REASON; say what the daily business did beside it
- keep what is true and important in the text as written, in its words and with its tags, and drop small things to make room. A text that already says all this stays as it is
- "numbers" is the paragraph ALL YEARS AS WRITTEN once more: where it gives a wrong or a small reason for one of these years, put the main one in its place; everything else stays word for word"""


def prompt(f, told, numbers, lacks, on, srcs, blocks, facts):
    """`on`: {year: {"sales" or "profit": its sources}}, so the writer finds the right passage at once."""
    rows, lines = {r["year"]: r for r in f["rows"]}, []
    at = lambda y, kind: "".join(f"[{s['tag']}]" for s in on.get(y, {}).get(kind, [])[:3])
    for y in sorted(lacks, reverse=True):
        r, step = rows[y], sales_step(rows[y])
        lines.append(effects(r) + (f", sources on it: {at(y, 'profit')}" if at(y, "profit") else "")
                     + (f". SALES {'rose' if step > 0 else 'fell'} {abs(100 * step):.0f}% to {W.money(r['revenue'])}" + (f", the filing's reasons: {at(y, 'sales')}" if at(y, "sales") else "") if "sales" in lacks[y] else ""))
    years = "\n\n".join(f"FY{t['year']}: {t['title']}. {t['text']}" for t in told if t["year"] in lacks)
    return f"{facts}\n" + "\n".join(f"- {x}" for x in lines) + f"\n\nYEARS AS WRITTEN:\n\n{years}\n\nALL YEARS AS WRITTEN:\n{numbers}\n\nSOURCES:\n\n{blocks(srcs)}"


def finished(text, r, sentences):
    """The text of a year with what it still leaves out: the main reason in front, a second one at the end. Python's sentence needs no model and no belief: it holds SEC figures only."""
    if says(r, text, sentences):
        return text
    return f"{sentence(r)} {text}".strip() if deciding(r) else f"{text} {sentence(r)}".strip()


LOST_MONEY = re.compile(r"(\b[Dd]aily business (?:itself |also |still |even )*)(?:lost money|lost ground|lost(?= because| as |,|\.| \[)|(?:made|posted|had|ran at|fell into|swung to|slipped into|turned to|was) (?:a|an operating) loss)")
# the same in a translation: "Rozmarra ke karobar mein bhi nuqsan hua" (Amazon 2022, which earned $12.25 billion)
LOST_URDU = re.compile(r"\b([Rr])oz(?:marra|ana|ana ka|marra ka)?(?: k[ae])? (?:karobar|business)(?: (?:mein|ko|ne))?(?P<too> bhi)? nuqsan (?:hua|raha|tha|diya|uthaya|kiya)\b")
HANGING = re.compile(r"^(?:That is why|That swing|That benefit|That gain|That charge|That drop)\b")


def tidy_year(text, r, source, sentences):
    """Small repairs of a year that was told once more. `source`: {tag: text}.
    - "the daily business also lost money" (Amazon 2022) when it earned $12.25 billion, only less than the year before
    - a first sentence that points back to one that was taken out
    - a passage behind one of our own figures that does not speak of it: Amazon's effect of exchange rates stood behind its gains on investments"""
    d, out = outside_part(r), []
    about = (r.get("item") or {}).get("about") if d and r.get("item") else None
    about = re.compile(rf"\b(?:{about})\b", re.I) if about else _ABOUT[d["part"]] if d else None
    x = r.get("item") or {}
    sizes = [abs(v) for v in (d["effect"], x.get("now"), x.get("before"), *((d["now"], d["before"]) if d["part"] == TAX else ())) if v] if d else []
    for i, s in enumerate(sentences(text)):
        if (r.get("operating_income") or 0) > 0:
            s = LOST_MONEY.sub(r"\1earned less than the year before", s)
        if "[D1]" in s and d and about.search(re.sub(r"\[[SD]\d+\]", "", s)):
            for t in re.findall(r"\[(S\d+)\]", s):
                if not _speaks_of(source.get(t, ""), about, sizes) and len(_words(s) & _words(source.get(t, ""))) < 4:
                    s = s.replace(f"[{t}]", "")
        out.append(s)
    if len(out) > 1 and HANGING.match(out[0]):
        out = out[1:]
    return " ".join(out)


def _speaks_of(text, about, sizes):
    """Does a passage give one of these amounts, or a reason why this item moved?"""
    given = [float(a.replace(",", "")) * _SCALE[u.lower()] for a, u in re.findall(r"\$ ?\(?(\d[\d,]*(?:\.\d+)?)\)? (million|billion)", text, re.I)]
    if any(abs(v - a) <= 0.12 * a for v in given for a in sizes):
        return True
    for q in re.split(r"(?<=[a-z%)]\.)\s+|\n", text):
        m = _CAUSE.search(q)
        if m and about.search(q[:m.start()]) and re.search(rf"\b(?:{_MOVES[3:-1]}|gains?|loss(?:es)?)\b", q[:m.start()], re.I):
            return True
    return False


def store_key(company, last):
    return f"years-v1|{company}|{last}"


def save_years(cache, f, business, told, srcs):
    """The finished years of a company, for every other tool that tells them: one story of a year, not two that differ."""
    cited = set(re.findall(r"\[(S\d+)\]", business + " ".join(t["text"] for t in told)))
    cache.put(store_key(f["company"], f["last"]), {"text": json.dumps({"business": business, "years": [{k: str(t[k]) if k != "year" else t[k] for k in ("year", "title", "text")} for t in told],
                                                                      "sources": [s for s in srcs if s["tag"] in cited]}, ensure_ascii=False)})


def saved_years(cache, f):
    hit = cache.get(store_key(f["company"], f["last"])) if cache is not None else None
    try:
        return json.loads(hit["text"]) if isinstance(hit, dict) and hit.get("text") else None
    except (TypeError, ValueError):
        return None
