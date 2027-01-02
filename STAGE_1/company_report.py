"""
company_report.py  -  "How is Boeing doing?" as a full report: what the company does, every year of the last seven with its reason, where the
last year's profit came from, its place in the sector, strengths, risks and a plain view on investing. In the language of the question.

Who does what:
  Python   all figures, the charts, the step from last year's profit to this year's, the place in the sector, and ONE-OFF items: a gain on
           selling a business or a write-down that is large against the profit (Boeing's 2025 profit exists only because it sold a business)
  Library  management's own reasons for every year (reasons.py), with pages; the retriever adds the business description and the risks
  Python   the view itself: up to seven plain checks (profit, loss years, growth, margin, cash, trend, debt) decide "yes", "wait" or "no" (verdict)
  Model    two calls: the story of each year, then the rest, both as JSON; it writes, it calculates nothing and does not choose the view
  Model    a second reading: does each sentence say what its source says? One repair with the list of faults
  Model    for a question in Roman Urdu: the finished English report is translated text by text (one report, two languages, the same facts)
  Python   takes out every sentence with a figure that nothing gives, a cause without a source, or a source of another year

    python STAGE_1/company_report.py facts Boeing                                      no model, free: what the model would get
    python STAGE_1/company_report.py ask "Boeing ka kya haal chal raha hai?"           writes STAGE_1/eval/reports/Boeing.html and opens it
    python STAGE_1/company_report.py ask "How is Dell doing?" "How is Apple doing?"
"""
import argparse
import concurrent.futures as cf
import copy
import json
import os
import re
import sys
import time
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import agent as AG                                         # noqa: E402
import analysis as AN                                      # noqa: E402
import analyst as AY                                       # noqa: E402
import answer as A                                         # noqa: E402
import details as D                                        # noqa: E402
import main_points as MP                                   # noqa: E402
import query_understanding as Q                            # noqa: E402
import report_page                                         # noqa: E402
import retriever as R                                      # noqa: E402
import sector_math as X                                    # noqa: E402
import sectors as S                                        # noqa: E402
import summarize as SM                                     # noqa: E402
import why as W                                            # noqa: E402

OUT = HERE / "eval" / "reports"
YEARS, PER_YEAR, CUT = 7, 4, 900
URDU = re.compile(r"\b(?:ka|ki|ke|ko|hai|hain|kya|kaisa|kaisi|kyun|mein|batao|bataen|haal|karo|chal|raha|rahi|mujhe|chahiye|kitna|kitni|aur|ya|nahi|nahin|karun|karoon|karein|karna|hoon|hua|hui|hue|se|kis|kaun|kon|kaunsi|konsi|sab|zyada|ziada|kam|pichh?le|saal|munaf[ae]|nuqsan|muqabl[ae]|wajah|acha|achi|behtar|barha|barhi|barh|gira|giri|apna|apne|wala|wali|konsa)\b", re.I)
SURELY = re.compile(r"\b(?:ka|ki|ke|hai|hain|kya|kyun|mein|batao|bataen|bataiye|karun|muqabl[ae]|munaf[ae]|nuqsan|kaisa|kaisi)\b", re.I)
CAUSE = re.compile(r"\b(?:because|due to|driven by|as a result|thanks to|caused by|led by|owing to|kyun ?ke|kyunki|ki wajah|wajah se|is liye|sabab|baais)\b", re.I)
# words that show a title is Roman Urdu; "Revenue surge and one-off profit" has none (three reports of 31 Dec 2026 had English titles)
URDU_TITLE = re.compile(r"\b(?:ka|ki|ke|ko|se|ne|mein|par|hai|hain|tha|thi|aur|lekin|magar|phir|bhi|abhi|nahi|na|saal|munaf[ae]|nuqsan|barh\w*|gir\w*|kam|zyada|wapsi|wapas|behtar\w*|mehn?g\w*|sab|bar[aei]|naya|nayi|"
                        r"wala|wali|asar|farokht|hartal|mandi|mazboot|kamzor\w*|khatr\w*|qarz\w*|jahaz\w*|kharch\w*|lagat)\b", re.I)
WORK = ("operating income", "cost", "expense", "revenue", "net income", "tax", "interest and other")

# items that come once; the concept names of the SEC -> (words, is it a gain when positive)
ONE_OFF = (
    # Boeing files its $9.67 billion of 2025 as "gain on dispositions", without the word business; securities, loans and hedges are everyday work
    (re.compile(r"^(?!.*(?:Securit|Marketable|Investment|Derivative|Debt|Loan|Hedg|Extinguish|Receivable|Tax|Lease))\w*Gain\w*(?:Sale|Sold|Disposition|Disposal|Divestiture)", re.I), "gain on selling a business or assets", 1),
    (re.compile(r"^GoodwillImpairmentLoss$|^GoodwillAndIntangibleAssetImpairment$", re.I), "write-down of goodwill", -1),
    (re.compile(r"^(?:AssetImpairmentCharges|ImpairmentOfLongLivedAssetsHeldForUse|TangibleAssetImpairmentCharges|OtherAssetImpairmentCharges)$", re.I), "write-down of assets", -1),
    (re.compile(r"^RestructuringCharges$|^RestructuringSettlementAndImpairmentProvisions$|^RestructuringCostsAndAssetImpairmentCharges$", re.I), "restructuring cost", -1),
    (re.compile(r"^LitigationSettlementExpense$|^GainLossRelatedToLitigationSettlement$", re.I), "legal settlement", -1))


# the amount must be the gain itself. The first version took any amount near "gain ... sale": P&G got a gain of $19.50 billion and Southwest one of $1.90 billion,
# and Southwest's view became "no" because of it (found while reading all 110 answers, 1 Jan 2027)
_AMOUNT = r"\$\s?([\d,.]*\d)\s?(million|billion)"
_SALE = r"(?:divestitures?|dispositions?|disposals?|sales?|selling)"
_FREE = r"(?:(?!\$|\bfor\b|\bproceeds\b|\bcash\b|\bprice\b|\bconsideration\b|\brevenues?\b|\bnet sales\b|\bearnings\b|\bincome\b|\bcompared\b|\bincreas|\bdecreas|\boffset\b|\band\b)[^.;])"
SOLD_FOR = (re.compile(rf"\bgains?\b{_FREE}{{0,20}}\b(?:on|from|related to|due to)\b{_FREE}{{0,80}}\b{_SALE}\b{_FREE}{{0,80}}\bof (?:approximately |about )?{_AMOUNT}", re.I),
            re.compile(rf"\bgains? of (?:approximately |about )?{_AMOUNT}{_FREE}{{0,60}}\b(?:on|from|related to|due to)\b{_FREE}{{0,60}}\b{_SALE}\b", re.I),
            re.compile(rf"{_AMOUNT} (?:one-time |pre-?tax |non-?cash |net )*gains?\b{_FREE}{{0,20}}\b(?:on|from|related to|due to)\b{_FREE}{{0,80}}\b{_SALE}\b", re.I))
EXPECTED = re.compile(r"\b(?:expects?|expected|estimated|anticipates?|anticipated|will|would|may|could)\b", re.I)        # FIS: "we expect to recognize an estimated pre-tax gain of $2.2 billion" is no gain yet
# Wendy's: "decreased during 2019 due to the prior year $450.0 million gain"; Graco: "In 2015, the Company sold ... included the pre-tax gain on sale of $150 million". Both stood in the next
# reports as gains of 2019 and 2017 (found while reading all why answers, 1 Jan 2027)
PRIOR = re.compile(r"\b(?:prior|previous|last|preceding)[ -](?:fiscal )?year|\byear (?:before|earlier)\b", re.I)
NO_SALE = re.compile(r"\b(?:securities|investments?|loans?|receivables|marketable|swaps?|hedg\w+|leaseback|inventor\w+|comparable|store sales)\b", re.I)


def of_this_year(text, start, around, year):
    """The sentence speaks of this year: it names it, or the last year named shortly before it is this one, or none is named at all."""
    near = re.findall(r"\b20\d\d\b", around) or re.findall(r"\b20\d\d\b", text[max(0, start - 300):start])[-1:]
    return not PRIOR.search(around) and (not near or str(year) in near)


def gains_in_words(srcs, row, tax):
    """[(amount, the words)] of every gain on a sale that the filing of this year names and that weighs a quarter of the result before tax."""
    pre, out = row["net_income"] + tax, []
    for s in srcs:
        for rx in SOLD_FOR:
            for m in rx.finditer(s["text"]):
                v = float(m[1].replace(",", "").strip(".") or 0) * (1e9 if m[2].lower() == "billion" else 1e6)
                around = s["text"][s["text"].rfind(". ", 0, m.start()) + 1:m.end() + 60]
                if str(s["year"]) == str(row["year"]) and not NO_SALE.search(s["text"][m.start():m.end() + 40]) and not EXPECTED.search(around[:around.find(m[0]) + len(m[0])]) and of_this_year(s["text"], m.start(), around, row["year"]) and v <= row["revenue"] and v >= 0.25 * abs(pre) and v >= 0.01 * row["revenue"]:
                    out.append((v, " ".join(around.split())))
    return sorted(out, reverse=True)


def said_one_off(srcs, row, tax):
    """The same from the words of the filing, when the SEC data have no such figure: "a 2025 gain on the ... divestiture of $9,566 million"."""
    found, pre = gains_in_words(srcs, row, tax), row["net_income"] + tax
    return [{"what": "gain on selling a business or assets", "amount": found[0][0], "before_tax": pre, "without": pre - found[0][0]}] if found else []


LOSS_ON = re.compile(rf"\bloss(?:es)?\b[^.;$]{{0,30}}\b(?:on|from|related to)\b[^.;$]{{0,80}}\b{_SALE}\b", re.I)       # also "the loss on the business held for sale" (FIS FY2023, $1.9 billion)
GAIN_ON = re.compile(rf"\bgains?\b{_FREE}{{0,30}}\b(?:on|from|related to)\b{_FREE}{{0,80}}\b{_SALE}\b", re.I)


def signed(items, srcs, year, last=False):
    """A company files the loss on a sale as a positive figure under "gain or loss": Clorox's $240 million loss on its Argentina business and Global Payments' loss on Russia stood in the reports as gains.
    The words of the filing decide: a loss with this amount is a loss; without a gain in the words of that year
    the figure is left out. `last`: the year behind the view on investing; there only the words "loss on a sale" take the figure out."""
    texts, own, out = [s["text"] for s in srcs if str(s["year"]) in (str(year), str(year + 1))], [s["text"] for s in srcs if str(s["year"]) == str(year)], []
    for o in items:
        if o["amount"] <= 0 or not o["what"].startswith("gain"):
            out.append(o)
            continue
        amount = re.compile(r"\$\s?(?:{:,.0f}(?:\.0)?|{:,.1f}|{:.2f} billion)\b".format(o["amount"] / 1e6, o["amount"] / 1e6, o["amount"] / 1e9))
        near = [t[max(0, m.start() - 160):m.end() + 60] for t in texts for m in amount.finditer(t)]
        gain, loss = (any(rx.search(t) for t in near) for rx in (GAIN_ON, LOSS_ON))
        if loss and not gain:
            out.append({"what": "loss on selling a business or assets", "amount": -o["amount"], "before_tax": o["before_tax"], "without": o["before_tax"] + o["amount"]})
        elif gain or any(GAIN_ON.search(t) for t in own) and (last or not any(LOSS_ON.search(t) for t in own)) or last and not any(LOSS_ON.search(t) for t in own):
            out.append(o)
    return out


def check_signs(f, retriever):
    """signed() for every year of a company's figures that holds a gain on a sale."""
    for r in f["rows"]:
        if any(o["amount"] > 0 for o in r["one_off"]):
            r["one_off"] = signed(r["one_off"], evidence(retriever, f, r["year"], r["one_off"]), r["year"], r["year"] == f["last"])
    f["checks"] = weigh(f["rows"], f["rows"][-1]["one_off"], f["me"], f["median"])


def debt_text(items, checks):
    """"Low debt: That gives it room." had lost the sentence with the figure; Python puts it back."""
    d = next((v for k, _, v in checks if k == "debt"), None)
    for x in items if d else ():
        if re.match(r"(?:That|This)\b", x["text"]) and re.search(r"\b(?:debts?|liabilit|owes?)\b", x["title"], re.I):
            x["text"] = Said(f"It owes {d['a']:.1f} times the owners' money, while the company in the middle of its sector owes {d['b']:.1f} times. {x['text']}")
    return items


def evidence(retriever, f, year, items=()):
    """What the filings of this and the next year say about a gain or a loss on a sale: the saved reasons first, then a search. Clorox's sentence stood only in the first."""
    found = [s for y in (year, year + 1) for s in W.as_sources(W.library(f["company"], y, [(k,) for k in W.LIBRARY], "net_income", 60), f["company"])]
    found += W.searched(retriever, f"{f['name']} fiscal {year} gain or loss on the sale, divestiture or disposition of a business", f["company"], {str(year), str(year + 1)}, found, 8)
    for o in items:
        if o["amount"] > 0:                                  # the filing of the next year tells it once more, with the amount
            for y in (year, year + 1):
                found += W.searched(retriever, f"{f['name']} {y} loss on divestiture or gain on sale of ${o['amount'] / 1e6:,.0f} million", f["company"], {str(y)}, found, 6)
    return found


def in_urdu(question):
    return len(URDU.findall(question)) >= 2 or bool(SURELY.search(question))


# ---------- the figures ----------

def way_up(what):
    return what.startswith("gain")


def outside_owners(figures, pre):
    """The part of the result that belongs to outside owners. Comcast FY2022: its net income of $5.37 billion is without their loss of $0.45 billion, so the result before tax stood $0.4 billion too high (1 Jan 2027).
    0 when it is less than 1% of the result before tax: no other report changes."""
    v = {f["concept"]: f["now"] for f in figures if f["concept"] in ("ProfitLoss", "NetIncomeLoss") and f["now"] is not None}
    part = v["ProfitLoss"] - v["NetIncomeLoss"] if len(v) == 2 else 0
    return part if abs(part) >= 0.01 * abs(pre) else 0


def one_offs(db, company, year, rows):
    """[{what, amount, before_tax, without}] of one-off items that weigh at least a quarter of the profit before tax and 1% of sales."""
    r, tax = rows.get(year) or {}, W.income_tax(db, company, year)
    if r.get("net_income") is None or not r.get("revenue") or tax is None:
        return []
    pre, best = r["net_income"] + tax[1], {}
    figures = AY.own_figures(db, company, year)
    pre += outside_owners(figures, pre)
    for f in figures:
        for rx, what, way in ONE_OFF:
            if f["now"] and rx.search(f["concept"]) and abs(f["now"]) > abs(best.get(what, 0)):
                best[what] = abs(f["now"]) * way if way < 0 else -f["now"] if "LossGain" in f["concept"] else f["now"]
    if abs(best.get("write-down of goodwill", 0)) >= 0.9 * abs(best.get("write-down of assets", 0)):
        best.pop("write-down of assets", None)                 # FIS: $17.59 billion of goodwill is inside the $17.71 billion, not beside it
    # a minus under "gain or loss" is a loss. Clorox (-$240 million), Global Payments (-$199.1 million) and Darden (-$221.0 million) stood in the reports as gains, because only the amount was printed
    return [{"what": "loss on selling a business or assets" if way_up(w) and v < 0 else w, "amount": v, "before_tax": pre, "without": pre - v} for w, v in sorted(best.items(), key=lambda x: -abs(x[1]))
            if abs(v) >= 0.25 * abs(pre) and abs(v) >= 0.01 * r["revenue"]]


def weigh(rows, one_off, me, med):
    """The checks behind the view on investing: [(key, side, figures)], side +1 speaks for the company, -1 against it, 0 for neither.
    A fixed rule on SEC figures, so a company gets the same view in every report; the model only explains it."""
    five, last, out = rows[-5:], rows[-1], []
    gain = next((o for o in one_off if o["amount"] > 0), None)
    if last["net_income"] < 0:
        out.append(("loss", -1, {"a": -last["net_income"]}))
    elif gain and gain["without"] < 0:
        out.append(("loss_without", -1, {"a": gain["amount"]}))
    else:
        out.append(("profit", 1, {"a": last["net_income"]}))
    bad = sum(r["net_income"] < 0 for r in five)
    out.append(("no_losses", 1, {"n": len(five)}) if not bad else ("losses", -1 if bad > 1 else 0, {"n": bad, "of": len(five)}))
    for k in ("growth", "margin"):
        if me and me[k] is not None and med.get(k) is not None:
            d = me[k] - med[k]
            out.append((k, 0 if abs(d) < 0.005 else 1 if d > 0 else -1, {"a": me[k], "b": med[k]}))
    cash = [r["fcf"] for r in five if r["fcf"] is not None]
    if last["fcf"] is not None:
        out.append(("cash_out", -1, {"a": -last["fcf"]}) if last["fcf"] < 0 else ("cash", 1 if min(cash) >= 0 else 0, {"a": last["fcf"]}))
    if len(five) > 2 and not gain:                          # a one-off gain would look like a better business
        before = sum(r["margin"] for r in five[:-1]) / (len(five) - 1)
        d = last["margin"] - before
        out.append(("trend", 0 if abs(d) < 0.01 else 1 if d > 0 else -1, {"a": last["margin"], "b": before}))
    if last["negative_equity"]:
        out.append(("equity", -1, {}))
    elif last["leverage"] is not None and med.get("debt") is not None:
        lev = last["leverage"]
        out.append(("debt", -1 if lev > max(3, med["debt"]) else 1 if lev <= min(3, med["debt"]) else 0, {"a": lev, "b": med["debt"]}))
    return out


def verdict(checks):
    """"yes" | "wait" | "no". No profit of its own means no, whatever else is good; otherwise the checks are counted."""
    if any(k in ("loss", "loss_without") for k, _, _ in checks):
        return "no"
    score = sum(s for _, s, _ in checks)
    return "yes" if score >= 3 else "no" if score <= -2 else "wait"


def split_gain(parts, one_off, move):
    """The step from last year's profit with the one-off gain as a step of its own: Boeing's $9.57 billion stood hidden inside the operating costs."""
    gain = next((o for o in one_off if o["amount"] > 0 and o["amount"] >= 0.5 * abs(move)), None)
    if not gain or len(parts) < 2:
        return parts
    names = [p for p, _ in parts]
    rest = next((p for p, d in parts if p.startswith("interest") and d >= 0.5 * gain["amount"]), None)
    home = rest or next((p for p in names if p in ("operating costs", "costs and other items before tax")), None)
    return [(p, d - gain["amount"] if p == home else d) for p, d in parts] + [(gain["what"], gain["amount"])] if home else parts


def tax_rate(db, company, year, net_income):
    tax = W.income_tax(db, company, year)
    return tax[1] / (net_income + tax[1]) if tax and net_income + tax[1] > 0 else None


def sold_step(db, company, year, raw):
    """What businesses that were sold or split off did to net income against the year before, when that was a third of the whole move; else None."""
    pair, old, new = W.sold_business(db, company, year), (raw.get(year - 1) or {}).get("net_income"), raw[year]["net_income"]
    if not pair or old is None:
        return None
    d = pair[1] - pair[0]
    return d if d * (new - old) > 0 and abs(d) >= abs(new - old) / 3 and abs(d) >= 0.02 * raw[year]["revenue"] else None


def figures(agent, company, span=None):
    """Everything that Python knows for the report, or None without at least three years."""
    AY.complete(agent)
    raw = agent.panel().get(company, {})
    years = sorted(y for y, r in raw.items() if r.get("revenue") and r.get("net_income") is not None)[-(span or YEARS):]
    if len(years) < 3:
        return None
    rows = []
    for y in years:
        r = AN.year_row(raw[y])
        rows.append({"year": y, "revenue": r["revenue"], "net_income": r["net_income"], "operating_income": raw[y].get("operating_income"), "fcf": r["fcf"], "margin": r["net_margin"],
                     "leverage": r["leverage"], "negative_equity": r["negative_equity"], "tax_rate": tax_rate(agent.db, company, y, r["net_income"]), "one_off": one_offs(agent.db, company, y, raw),
                     "sold": sold_step(agent.db, company, y, raw), **MP.measure(agent.db, company, raw, y)})
    y, first = years[-1], raw.get(years[0] - 1) or {}
    earlier = {**first, "tax_rate": tax_rate(agent.db, company, years[0] - 1, first["net_income"])} if first.get("revenue") and first.get("net_income") is not None else None
    parts, old = [], None
    if y - 1 in raw:
        old = W.like_for_like(agent.db, company, raw, y)
        parts = W.parts_of(old, raw[y], W.income_tax(agent.db, company, y), W.sold_business(agent.db, company, y))
    sector = next((s for s in S.all_sectors() if company in S.companies_in(s, agent.db)), None)
    peers = X.group(agent, S.companies_in(sector, agent.db))[0] if sector else []
    med = {k: X.middle(peers, k)[1] for k in ("margin", "growth", "debt")}
    me = next((r for r in peers if r["company"] == company), None)
    steps = split_gain([(p, d) for p, _, _, d in parts], rows[-1]["one_off"], raw[y]["net_income"] - old["net_income"]) if parts else []
    return {"checks": weigh(rows, rows[-1]["one_off"], me, med), "me": me, "company": company, "name": R.display_name(company), "sector": sector, "rows": rows, "earlier": earlier, "last": y, "steps": [list(s) for s in steps],
            "before": old["net_income"] if parts else None,
            "peers": [[r["name"], r["margin"]] for r in X.ranked(peers, "margin")], "median": med,
            "place": {k: X.place(peers, k, company) for k in ("margin", "growth")} if me else {}, "growth": me and me["growth"], "restated": bool(old and old.get("restated"))}


def money(v):
    return W.money(v)


def hundred(v):
    """"of every $100 of sales it kept $27.30" says a margin to a reader without finance."""
    return f"of every $100 of sales it {'kept' if v >= 0 else 'lost'} ${abs(100 * v):.2f}"


def profit_moved(old, new):
    """"net income rose from -$4.93 billion to -$2.22 billion" is right and still misleads: the loss shrank."""
    if old < 0 and new < 0:
        return f"the loss {'shrank' if new > old else 'grew'} from {money(-old)} to {money(-new)}"
    if old < 0 or new < 0:
        side = lambda v: f"a {'loss' if v < 0 else 'profit'} of {money(abs(v))}"
        return f"it went from {side(old)} to {side(new)}"
    return AY.moved("net income", old, new, money)


def result(v):
    """"a loss of $7.04 billion": -$7.04 billion was copied into Roman Urdu sentences as it stands."""
    return f"a loss of {money(-v)}" if v < 0 else money(v)


def fact_lines(f):
    out, prev = [], f.get("earlier")
    for r in f["rows"]:
        line = f"FY{r['year']}: revenue {money(r['revenue'])}, net income {result(r['net_income'])} ({hundred(r['margin'])}; net margin {AY.share(r['margin'])})"
        line += f", free cash flow {money(r['fcf'])}" if r["fcf"] is not None else ""
        if prev:
            line += ". Against the year before: " + AY.moved("revenue", prev["revenue"], r["revenue"], money) + ", " + profit_moved(prev["net_income"], r["net_income"])
            if r["tax_rate"] is not None and prev.get("tax_rate") is not None and abs(r["tax_rate"] - prev["tax_rate"]) >= 0.05:
                line += f". Income tax took {AY.share(r['tax_rate'])} of the profit before tax, after {AY.share(prev['tax_rate'])}"
        for o in r["one_off"]:
            line += (f". ONE-OFF: a {o['what']} of {money(abs(o['amount']))} is inside this result. The result before tax was {result(o['before_tax'])}; without the item it would have been "
                     f"roughly {result(o['without'])}")
        if r.get("sold") and not any("selling" in o["what"] for o in r["one_off"]):
            line += f". Businesses sold or split off {'added' if r['sold'] > 0 else 'took'} {money(abs(r['sold']))} {'to' if r['sold'] > 0 else 'from'} net income against the year before; name this as a main reason of the year"
        out.append(line)
        prev = r
    last, first = f["rows"][-1], f["rows"][0]
    loss = [r for r in f["rows"] if r["net_income"] < 0]
    more = [f"From FY{first['year']} to FY{last['year']} revenue went from {money(first['revenue'])} to {money(last['revenue'])}"]
    if loss:
        more.append(f"Loss years: {', '.join('FY' + str(r['year']) for r in loss)}; the losses add up to {money(-sum(r['net_income'] for r in loss))}")
    more.append("Liabilities/equity FY{}: {}".format(last["year"], "negative equity, it owes more than it owns" if last["negative_equity"] else "n/a" if last["leverage"] is None else f"{last['leverage']:.1f}x"))
    if f["steps"]:
        more.append(f"From the net income of FY{f['last'] - 1} ({result(f['before'])}) to FY{f['last']} ({result(last['net_income'])}): "
                    + ", ".join(f"{p} {'added' if d > 0 else 'took'} {money(abs(d))}" for p, d in f["steps"]))
    for k, words in (("margin", "net margin"), ("growth", "revenue growth per year")):
        at, of = f["place"].get(k, (None, 0))
        mine = last["margin"] if k == "margin" else f["growth"]
        if at and mine is not None:
            more.append(f"In {f['sector']}: number {at} of {of} by {words} ({AY.share(mine)}); the median is {AY.share(f['median'][k])}")
    return out, more


# ---------- the sources ----------

def year_sources(f, want=PER_YEAR):
    """Management's reasons for every year, at most `want` pages a year, the parts that moved most first."""
    out = []
    for r in reversed(f["rows"]):
        steps = [(p,) for p, _ in f["steps"]] if r["year"] == f["last"] else None
        out += W.as_sources(W.library(f["company"], r["year"], steps, "net_income", 9), f["company"])[:want + (r["year"] == f["last"])]
    return out


def thin_years(retriever, f, have):
    """Years with fewer than two sources: General Dynamics had none at all in the library and its story was only figures (31 Dec 2026)."""
    out = []
    for r in f["rows"]:
        if sum(str(s["year"]) == str(r["year"]) and s.get("company_key") == f["company"] for s in have) < 2:
            for ask in ("results of operations: revenue increased or decreased due to", "operating earnings and margin changed primarily due to"):
                out += W.searched(retriever, f"{f['name']} fiscal {r['year']} {ask}", f["company"], {str(r["year"])}, have + out, 5)[:2]
    return out


def asked(retriever, question, company, year, want, section):
    try:
        resp = retriever.search(question, top_k=20)
    except Exception:                                      # noqa: BLE001  the library alone still makes a report
        return []
    mine = [s for s in (A.build_sources(resp["results"]) if resp.get("matched") else []) if s.get("company_key") == company and str(s.get("year")) == str(year) and s.get("type") != "table"]
    right = [s for s in mine if section.search(str(s["section"]))]
    return (right + [s for s in mine if s not in right])[:want]


def event_sources(retriever, f, want=2):
    """A loss, a big move or a one-off item needs its event."""
    out, name = [], f["name"]
    for i, r in enumerate(f["rows"]):
        jump = i and abs(r["margin"] - f["rows"][i - 1]["margin"]) >= W.BIG_MOVE
        if r["net_income"] < 0 or jump or r["one_off"]:
            words = W.EVENTS.format(name=name, y=r["year"], result="loss" if r["net_income"] < 0 else "income")
            out += W.searched(retriever, words, f["company"], {str(r["year"])}, out, 3)[:want]
            for o in r["one_off"][:1]:
                out += one_off_sources(retriever, f, r["year"], o, out, want)
    return out


SOLD_NAME = re.compile(r"\b(?:gain on|(?:completed|closed) (?:a|the|our) (?:sale|divestiture)|sale of|sold|divest\w+|disposition of)\b", re.I)
SOLD_WHAT = re.compile(r"(?:[A-Z][\w&.-]+ ){1,5}(?:Divestiture|Disposition|Sale)\b|\b(?:sale|divestiture|disposition|sold|divested)(?: of)? (?:our |the |its |a |portions of )*(?:[A-Z][\w&.-]+ ?){1,5}")


def one_off_sources(retriever, f, year, o, have, want=2):
    """Passages on a one-off item; for a sale those that name what was sold come first, cut to the place where they do."""
    if o["amount"] < 0:
        return W.searched(retriever, f"{f['name']} fiscal {year} {o['what']}", f["company"], {str(year)}, have, 10)[:want]
    found = []
    for ask in ("completed the sale divestiture of business, gain on divestiture, sold for cash", "acquisitions and dispositions note: sale of business closed, gain on disposition"):
        found += [s for s in W.searched(retriever, f"{f['name']} fiscal {year} {ask}", f["company"], {str(year)}, have, 10) if s["text"] not in {x["text"] for x in found}]
    found.sort(key=lambda s: -(5 * len(SOLD_WHAT.findall(s["text"])) + len(SOLD_NAME.findall(s["text"]))))
    out = []
    for s in found[:want]:
        m = SOLD_WHAT.search(s["text"]) or SOLD_NAME.search(s["text"])
        at = max(0, m.start() - 250) if m else 0
        out.append({**s, "text": s["text"][at:] if at else s["text"]})
    return out


def sources(retriever, f, only_rest=False):
    """(sources of the years, sources of the rest), each with its own tag."""
    name, y, c = f["name"], f["last"], f["company"]
    years = [] if only_rest else year_sources(f)
    known = "\n".join(s["text"] for s in years)
    years += [] if only_rest else [s for s in event_sources(retriever, f) if s["text"] not in known]
    years += [] if only_rest else thin_years(retriever, f, years)
    rest = asked(retriever, f"{name} {y} Item 1 Business overview reportable segments products and services", c, y, 4, re.compile(r"\bbusiness\b", re.I))
    rest += [s for s in asked(retriever, f"{name} fiscal {y} risk factors competition demand customers debt", c, y, 5, re.compile(r"\brisk", re.I)) if s not in rest]
    for i, s in enumerate(years + rest, 1):
        s["tag"] = f"S{i}"
    return years, rest


# ---------- the model ----------

STYLE = """Write in {language}. {urdu}
The reader never studied finance. She said about the last report: "it only repeats numbers, there is little text, and I do not understand it." So write like a good teacher who tells what
happened in the company, why, what that did to the money, and what it means. One idea in a sentence, about twenty words. The next sentence says why, or what follows from it. You may explain in general
how such a business works (that needs no tag). Never a list of figures, never a sentence copied from a source.
- The figures stand in charts and tables beside the text. A text holds at most two of them, a summary three, written as digits ("$5.94 billion", "19%"), never as words.
- Everyday words for accounting terms: operating income = profit from the daily business; gross margin = what is left of a sale after paying for making the product; cost of sales = the cost of making the
  products; R&D = developing new products; SG&A = offices, staff and advertising; interest and other = interest on debt; product mix = which products it sold; negative equity = it owes more than all it owns is worth.
- Copy a figure exactly, with its unit. Calculate nothing.
- Say a loss as "{loss}", never with a minus sign.
- Names, not abbreviations: "the airplane business", never BCA, BDS, ISG.
- The sector median of growth belongs to the company's growth PER YEAR; never set last year's growth against it.
- A tax bill that falls because last year held a special charge is a return to normal, no benefit. A stronger dollar lowers the foreign sales of a US company.
- "Net income", "free cash flow" and "operating cash flow" are different things; use the name that FACTS use. Say liabilities against equity as "it owes 3.9 times the owners' money".
- The sector median is the company in the middle of its sector: call it that, never the average.
- "Close to" and "in line with" only for figures that nearly match. A company with a positive net income made no loss.
- Explain a finance word in plain words the first time. A "reach-forward loss" is a loss the company expects on a contract and books at once.
- When a source does not make clear whether something helped or hurt, leave it out.
- Every cause and every event ends with the tag of the source that states it, like [S4]. If no source gives the reason, say only what the figures show.
- Never write Buy, Hold, "red flag", "the sources", "the facts", "the rule", "the view", "strong brand" or other praise that no figure supports.
Example of the tone, from another company: "{example}"
Not like this: "Revenue rose 12% as BSG net revenue grew; gross margin fell 80 basis points on the shift to wholesale [S2]."
But like this: "More supermarkets began to buy their bread from the bakery instead of baking it themselves [S2]. That is why sales grew so fast. But a supermarket orders much and pays less for each loaf.
So the bakery sold far more bread, while its profit grew more slowly than one would hope [S2]."
(The examples show the way of writing. Nothing in them is true of the company of this report.)
Reply with ONE JSON object and nothing else."""
EXAMPLE = {False: "A strike closed the factories for two months, so fewer trucks reached the customers. The rent and the wages went on all the same, and that turned a small profit into a loss [S7].",
           True: "Hartal ne factories do mahine band rakhin, is liye kam truck customers tak pohanche. Kiraya aur tankhwahein phir bhi deni parin, aur isi wajah se chota sa munafa nuqsan mein badal gaya [S7]."}
ROMAN = """This is the everyday Roman Urdu of Pakistan, Latin letters only: munafa, nuqsan, lagat, wajah, zyada, kam; sales, cash, margin, profit may stay
English. EVERY text and EVERY title is Roman Urdu: "Hartal ka saal", "Wapsi, magar aik farokht se", never an English title such as "Revenue surge". No Hindi words such
as mukhya, anya, vriddhi. By how much something moved is said without "se": "sales $4 billion barhi", not "sales $4 billion se barhi".
No half-English sentences. Say it like this: higher deliveries = zyada jahaz deliver hue; lower revenue = kam sales; cost of sales = maal banane ki lagat; reach-forward loss = contract ka
aane wala nuqsan jo pehle hi likh diya gaya; fixed-price program = tay shuda qeemat ka contract; charge = kharcha jo aik dafa likha gaya; work stoppage = hartal; grounding = jahazon ke urne par
pabandi; partially offset = is ka kuch asar kam kiya; pension cost, tax, cloud, chips stay."""


def style(urdu):
    return STYLE.format(language="Roman Urdu" if urdu else "English", urdu=ROMAN if urdu else "", loss="$2 billion ka nuqsan" if urdu else "a loss of $2 billion", example=EXAMPLE[urdu])


FIRST = """You are a senior equity analyst. You tell what happened to one company in each year, from FACTS (figures checked against the SEC) and
SOURCES (sentences of the company's own 10-K filings).
{style}
JSON: {{"years": [{{"year": 2025, "title": "three to six words that name what decided the year", "text": "three to five sentences, 45 to 90 words: what happened and why"}}]}}
- one entry for every year of FACTS, the newest first
- the reader sees sales, net income and cash of the year right beside your text, so do not open with them; open with the event that decided the year
- for a year use only sources of that same year
- the biggest cause first; name the event (a strike, a grounding, a product, a law), not only "costs rose"
- if FACTS name a ONE-OFF item in a year, say plainly what it was, with the name of the business that was sold when a source gives it, and that it will not repeat"""
SECOND = """You are a senior equity analyst who writes the report on one company for someone who thinks about investing. You get FACTS, the story of the
years that is already written, and SOURCES on the business and its risks.
{style}
JSON: {{
 "headline": "at most nine words, the one thing to know; no figure",
 "lead": "two sentences: how the company is doing and the most important reason",
 "summary": "five to seven sentences that hang together: what improved, what did not, what is behind it, and whether it can last. If FACTS name a ONE-OFF item in the
   last year, say what the result is without it",
 "business": "two sentences: what the company does and how it earns its money",
 "parts": [{{"name": "segment or product group", "text": "one or two sentences: what it sells and to whom"}}],
 "numbers": "four or five sentences on all years together: the direction, the turning points and what caused them, the cash, the debt",
 "strengths": [{{"title": "...", "text": "two or three sentences: what it is, and why it matters for the profit"}}],
 "risks": [{{"title": "...", "text": "two or three sentences: what can go wrong, and what it would do to the profit"}}],
 "view": "four to six sentences that explain the VIEW below: what weighed most for the company, what weighed most against it",
 "change": "two sentences: what would have to happen for this view to change"
}}
- strengths and risks are those of the LAST year; never sell an event of an older year as today's
- two to four parts, three strengths, three risks, each about something else and special to this company
- the VIEW is decided by a fixed rule; explain it and never contradict it. "view" and "change" need no tags, but no new facts either"""


def view_lines(f, urdu=False):
    """The view and its checks, for the model, in the language of the answer (it copied "No, do not invest now" into Roman Urdu)."""
    w, checks = report_page.WORDS[urdu], f["checks"]
    say = lambda side: "; ".join(report_page.check_text(c, w) for c in checks if c[1] == side) or "nothing"
    return f"VIEW (decided): {w['verdict'][verdict(checks)]}\nFor it: {say(1)}\nAgainst it: {say(-1)}\nNeither: {say(0)}"


def prompt_facts(f):
    a, b = fact_lines(f)
    return f"FACTS, {f['name']} ({f['sector']}):\n" + "\n".join(f"- {x}" for x in reversed(a)) + "\n" + "\n".join(f"- {x}" for x in b)


def blocks(srcs):
    return "\n\n".join(f"[{s['tag']}] FY{s['year']} | {str(s['section'])[-80:]}\n{s['text'][:CUT]}" for s in srcs) or "(none)"


def parse(text):
    m = re.search(r"\{.*\}", (text or "").translate(A._UNI), re.S)
    if not m:
        return None
    for t in (m[0], re.sub(r",\s*([}\]])", r"\1", m[0]), re.sub(r"(?<!\\)\n", " ", m[0])):
        try:
            got = json.loads(t)
            return got if isinstance(got, dict) else None
        except json.JSONDecodeError:
            continue
    return None


def titles(got):
    """Every title and headline of a reply, at any depth."""
    if isinstance(got, dict):
        return [str(v) for k, v in got.items() if k in ("title", "headline") and isinstance(v, str)] + [x for v in got.values() for x in titles(v)]
    return [x for v in got for x in titles(v)] if isinstance(got, list) else []


def in_english(got):
    """Are the titles English although the reader asked in Roman Urdu? Names ("iPhone", "Global Services") do not count."""
    long = [x for x in titles(got) if len(x.split()) >= 3]
    return len(long) >= 2 and sum(not URDU_TITLE.search(x) for x in long) > 0.4 * len(long)


MENDER = """Some sentences of these texts are WRONG. You get a JSON object with numbered texts, below it the faults, and SOURCES. Reply with ONE JSON object: the same numbers, each with the whole mended text.
Put what the source says in place of the wrong sentence; where the fault is the wording, say the same in everyday words. The reader never studied finance. Change nothing else. Keep the tags. No accounting terms, no new figure outside SOURCES."""
CRITIC = """You check a report against its evidence before it is printed. You get FACTS, SOURCES and numbered SENTENCES (they may be in Roman Urdu). A sentence is wrong when
- its source says something else: the other direction, another segment, another year, a cause that the source does not give, or a lower charge told as higher sales
- it contradicts FACTS, gives a figure the wrong name (free cash flow called operating cash flow), or says "close to" about figures that are far apart
- it has no tag and tells an event or a cause of this company that stands neither in FACTS nor in SOURCES (how such a business works in general needs no source)
- it says in words more or less than the figures do ("doubled", "a third more", "almost all")
- it cannot be understood, or says the opposite of what it means
Translating, rounding, shortening and explaining in plain words is NOT wrong. Judgements and advice are not wrong. When in doubt, it is right.
Reply with ONE JSON object: {"wrong": [{"n": 3, "why": "at most twenty words"}]}; an empty list when all are right."""
NOT_TEXT = {"title", "headline", "company", "name", "year"}
AMOUNT = re.compile(r"\$\s?\d[\d,.]*|\d[\d.,]*\s?%|\b\d+(?:\.\d+)?x\b")
TERMS = re.compile(r"\b(?:basis points|gross margin|operating (?:income|margin|expenses)|cost of sales|SG&A|R&D|reach-forward|valuation allowance|contingent consideration|remeasurement|effective tax rate|"
                   r"BCA|BDS|BGS|ISG|CSG|EBITDA|interest and other(?: items)?|net revenue|foreign[- ](?:exchange|currency) (?:headwinds?|impact|effect)|mix shift|product mix|leverage|top[- ]line|bottom line|headwinds?|catch-up|contra|amortization|discrete tax|one-off item|"
                   r"net unfavorable|partially offset)\b", re.I)
HALF_ENGLISH = re.compile(r"\b(?:higher|lower|partially|offset|due to|primarily|increase hua|decrease hua|reach-forward|unfavorable|adjustments?)\b", re.I)


def texts(got, key=""):
    """[(key, text)] of a reply, at any depth, without titles and names."""
    return [(k, x) for k, x, _, _ in placed(got, key)]


def placed(got, key="", company=None, year=None):
    """[(key, text, company, year)]: each text with the company and the year of the part it stands in."""
    if isinstance(got, dict):
        company, year = got.get("company") or company, str(got.get("year") or "").replace("FY", "") or year
        return [x for k, v in got.items() if k not in NOT_TEXT for x in placed(v, k, company, year)]
    if isinstance(got, list):
        return [x for v in got for x in placed(v, key, company, year)]
    return [(key, got, company, year)] if isinstance(got, str) and got.strip() else []


# not after the initial of a name: "the Delbert D. Black destroyer" left "Black destroyer, and year-to-year changes ..." in the comparison of Huntington Ingalls
ENDS = re.compile(r"(?<![a-z] [A-Z]\.)(?<=[.!?\]])\s+(?=[A-Z0-9\"\u201c])")


def sentences(text):
    return [s.strip() for s in ENDS.split(W.tidy(text).strip()) if s.strip()]


def swapped(got, new):
    """The reply with other texts and titles in the place of the old ones: {old: new}."""
    if isinstance(got, dict):
        return {k: v if k in ("company", "name", "year") else swapped(v, new) for k, v in got.items()}
    return [swapped(v, new) for v in got] if isinstance(got, list) else new.get(got, got) if isinstance(got, str) else got


def figures_in(s):
    return {float(n) for n in (x.replace(",", "").rstrip(".") for x in re.findall(r"\d[\d,.]*", re.sub(r"\[[SD]\d+\]", "", s))) if re.fullmatch(r"\d+(?:\.\d+)?", n)}


def tags_in(s):
    return set(re.findall(r"\[[SD]\d+\]", s))


def mended(got, wrong, srcs, ask):
    """The texts with a wrong sentence once more, with their sources at hand."""
    bad = [x for x in dict.fromkeys(x for _, x in texts(got)) if any(s in wrong for s in sentences(x))]
    new = {}
    for at in range(0, len(bad), 8):
        part = {str(i): x for i, x in enumerate(bad[at:at + 8], 1)}
        cited = {t.strip("[]") for x in part.values() for t in tags_in(x)}
        notes = "\n".join(f'- {i}: "{s}": {wrong[s]}' for i, x in part.items() for s in sentences(x) if s in wrong)
        try:
            reply = ask(MENDER, f"{json.dumps(part, ensure_ascii=False)}\n\nFAULTS:\n{notes}\n\nSOURCES:\n\n{blocks([s for s in srcs if s['tag'] in cited])}") or {}
        except (A.DailyQuota, A.NetworkDown):
            break
        new.update({x: reply[i].strip() for i, x in part.items() if isinstance(reply.get(i), str) and len(reply[i].split()) > 0.6 * len(x.split()) and not tags_in(reply[i]) - tags_in(x)})
    return swapped(got, new)


OWN = {"lead", "summary", "view", "change", "once", "meaning", "learn", "turning", "explain", "average", "engine", "business", "watch"}


def reach(chain, *a, **k):
    """chain.generate, but a connection that breaks for a moment does not throw away a report that is nearly done (two comparisons, 31 Dec 2026).
    `chain.waits`: seconds between the attempts; a long run sets longer ones."""
    for pause in (*(getattr(chain, "waits", None) or (3,)), None):
        try:
            return chain.generate(*a, **k)
        except A.NetworkDown:
            if pause is None:
                raise
            time.sleep(pause)


def lightly(chain, *a, **k):
    """`reach` with little thinking: translating and mending need no long thoughts, and those were most of the price and of the time."""
    A.LIGHT.on = True
    try:
        return reach(chain, *a, **k)
    finally:
        A.LIGHT.on = False


def second_reading(client, chain, got, srcs, facts, log):
    """The sentences that do not say what their sources say: {sentence: why}. No answer means none."""
    said = [s for _, text in texts(got) for s in sentences(text)][:140]
    if not said:
        return {}
    cited = set(re.findall(r"\[(S\d+)\]", " ".join(said)))
    prompt = f"{facts}\n\nSOURCES:\n\n{blocks([s for s in srcs if s['tag'] in cited])}\n\nSENTENCES:\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(said, 1))
    try:
        found = (parse(reach(chain, client, prompt, system=CRITIC, log=lambda m: log(f"    ({m})"))[1]) or {}).get("wrong") or []
    except (A.DailyQuota, A.NetworkDown):
        return {}
    return {said[int(x["n"]) - 1]: str(x.get("why") or "")[:160] for x in found if isinstance(x, dict) and str(x.get("n", "")).isdigit() and 0 < int(x["n"]) <= len(said)}


def without(got, wrong):
    """The reply without some sentences."""
    if isinstance(got, dict):
        return {k: v if k in NOT_TEXT else without(v, wrong) for k, v in got.items()}
    if isinstance(got, list):
        return [without(v, wrong) for v in got]
    return " ".join(s for s in sentences(got) if s not in wrong) if isinstance(got, str) else got


# who writes the reports: chosen on 31 Dec 2026 by reading the same report of four models without their names (try_models.py). The next one steps in when the first is down
WRITERS = "or:deepseek/deepseek-v4.1-flash-1214,or:anthropic/claude-haiku-5.5,or:openai/gpt-oss-120b"


def writers(client):
    """The model chain of the reports (REPORT_MODELS in .env changes it), None without a key for any of them; numbers and passages keep LLM_MODELS."""
    os.environ.setdefault("REPORT_MODELS", WRITERS)
    try:
        return A.build_chain(client, env_name="REPORT_MODELS")
    except SystemExit:                                     # no key for any of them: the caller takes its ordinary chain
        return None


def writer_of(chain):
    """The first model of a chain, for the key of the cache: another writer, another report."""
    return ((getattr(chain, "models", None) or [""])[0]) + "|"


def write(client, chain, cache, system, prompt, log, urdu, check, srcs, facts):
    """(the JSON of the model, model name, from the cache?, sentences taken out). Draft, second reading, repair with the list of faults."""
    key = A.Cache.key("report-v7|" + writer_of(chain) + system, prompt)
    hit = cache.get(key)
    first = (getattr(chain, "models", None) or [None])[0]
    # a long run (chain.patient) writes again what a substitute wrote only because the first writer was busy
    stand_in = getattr(chain, "patient", 0) and first and isinstance(hit, dict) and hit.get("model") != first and not hit.get("last_try")
    if isinstance(hit, dict) and parse(hit.get("text")) and not stand_in:
        return parse(hit["text"]), hit.get("model"), True, hit.get("gone") or []
    budget, wait = getattr(chain, "max_tokens", None), getattr(chain, "timeout", None)
    chain.max_tokens, chain.timeout = 12000, 240
    got, gone = None, []
    try:
        again = "\n\n(Your last reply was no valid JSON. Reply with the JSON object only.)"
        # nine of 54 sector reports came back without a readable JSON: long thoughts eat the budget of the answer. On 1 Jan 2027 54 of 99 first drafts were lost that way,
        # while the second try with little thinking read just as well. So: little thinking first, then long thoughts, then the next writer
        for note, pen, models in (("", lightly, None), (again, reach, None), (again, reach, (getattr(chain, "models", None) or [])[1:])):
            if models == []:
                break
            chain.max_tokens = 20000
            use = chain
            if models:
                use = chain.__class__.__new__(chain.__class__)
                use.__dict__.update(chain.__dict__)
                if "chain" in use.__dict__:                  # check_all.Turns: the copy gets a chain of its own
                    use.__dict__["chain"] = copy.copy(use.__dict__["chain"])
                use.models = models
            used, text = pen(use, client, prompt + note, system=system, log=lambda m: log(f"    ({m})"))
            got = parse(text)
            if got:
                break
            log(f"    ({used}: no readable JSON, {len(text or '')} characters{', cut off' if A.TRUNCATED in (text or '') else ''})")
        chain.max_tokens = 12000
        if not got:
            return None, used, False, []
        ask = lambda system_, text: parse(lightly(chain, client, text, system=system_, log=lambda m: log(f"    ({m})"))[1])
        wrong, dry = second_reading(client, chain, got, srcs, facts, log), check()
        for k, x, company, year in placed(got):              # what Python would take out may be mended as well
            dry(x, own=k in OWN, year=year, company=dry.company_of(company))
        there = {s for _, x in texts(got) for s in sentences(x)}
        python = {s: why for s, _, why in (g.rpartition("  << ") for g in dry.gone) if s in there and s not in wrong}
        plain = {}
        for _, x in texts(got):
            for s in sentences(x):
                if s not in wrong and (TERMS.search(s) or len(AMOUNT.findall(s)) > 2):
                    plain[s] = f'the words "{TERMS.search(s)[0]}" are for accountants' if TERMS.search(s) else "too many figures in one sentence, keep one"
        if wrong or python or len(plain) > 2:
            got = mended(got, {**plain, **python, **wrong}, srcs, ask)
        left = [s for _, x in texts(got) for s in sentences(x) if s in wrong]
        got, gone = without(got, set(left)), [f"{s}  << {wrong[s]}" for s in left]
    finally:
        chain.max_tokens, chain.timeout = budget, wait
    cache.put(key, {"text": json.dumps(got, ensure_ascii=False), "model": used, "gone": gone, "last_try": bool(models)})
    return got, used, False, gone


# ---------- Roman Urdu ----------
TRANSLATE = """You translate a finished financial report into the everyday Roman Urdu of Pakistan (Latin letters), for a reader without a finance background.
You get a JSON object with numbered texts; reply with ONE JSON object with the same numbers and the translated texts.
""" + ROMAN + """
- The reader never studied finance. Short sentences, words of daily life; explain where an English finance word has to stay.
- Translate the meaning, sentence by sentence, as a Pakistani teacher would say it aloud; not word by word.
- Every figure with its unit, every tag like [S4] and every name stays exactly as it is and in its sentence. Add nothing, leave out nothing.
- "profit fell to $2 billion" is "munafa kam ho kar $2 billion reh gaya"; the word nuqsan is ONLY for a loss, never for a smaller profit.
- Short sentences, at most about eighteen words; make two out of a long one. The easiest word is the best one: customers, demand, order, not grahak, gahak, maang, inhisar.
- Names of business units stay English: Infrastructure Solutions Group, Services. "last year" = "pichle saal"; "median" = "sector ki beech wali company"; "average" = "average".
- Never address the reader: no "aap dekhein ke", no "aap dekhte hain ke", when the original does not. In advice use karein, dekhein, never karo, raho. Figures stay digits. Pakistani words, not Hindi: mulazimeen, tabdeeli, tor par; never karmchari, badlav, roop.
- "revenue" = "sales"; "net income" = "munafa"; "negative equity" or "owes more than it owns" = "company par qarz us ki apni sab cheezon ki qeemat se zyada hai"; "gear, equipment" = "saman"; "ample" = "kaafi".
- "grew 5% a year" = "har saal 5% barhi"; "free cash flow" = "sab kharchon ke baad bacha cash" the first time, then free cash flow; "peers" = "doosri companies"; "leverage" = "qarz ka bojh";
  "one-off" = "aik dafa ka"; "margin" stays margin.
Example: "Profit fell to $2.4 billion because interest costs rose [S3]." -> "Munafa kam ho kar $2.4 billion reh gaya, kyunke sood ka kharcha barh gaya [S3].\""""
LEFT_ENGLISH = re.compile(r"\b(?:ample|gear|equipment|modest|robust|flexib\w+|momentum|generate[sd]?|surge[sd]?|slump|offset|favou?rable|unfavou?rable|benchmark|exceed\w*|maintain\w*|unsustainable|sustainab\w+|"
                          r"compensation|macro-?economic|disciplined|ongoing|squeeze|boost\w*|swing|overall|stronger|weaker|stron?g|weak|respectively|approximately|significant\w*|despite|however|because|due|"
                          r"increase[sd]?|decrease[sd]?|declin\w+|decent|solid|expansion|contributions?|unfavorable|adjustment|financing|cushion|earnings|resources|limited|scale|gain|dip|hit)\b", re.I)
URDU_WORD = re.compile(r"\b(?:ka|ki|ke|ko|se|ne|mein|par|hai|hain|tha|thi|the|aur|jo|ye|yeh|wo|is|us|bhi|nahi|kya|kyunke|lekin|magar)\b", re.I)
SAYS_LOSS = re.compile(r"\b(?:loss\w*|lost|los(?:e|ing)|negative|harm\w*|hurt\w*|damag\w*|deficit)\b", re.I)


class Said(str):
    """A text of the model (not a word of the page), so the translation finds it in a finished report."""


def said_in(x):
    """Every Said text of a report, once, in its order."""
    if isinstance(x, Said):
        return [x] if x.strip() else []
    return list(dict.fromkeys(s for v in (x.values() if isinstance(x, dict) else x if isinstance(x, (list, tuple)) else ()) for s in said_in(v)))


def put_in(x, new):
    if isinstance(x, Said):
        return new.get(x, str(x))
    return {k: put_in(v, new) for k, v in x.items()} if isinstance(x, dict) else [put_in(v, new) for v in x] if isinstance(x, (list, tuple)) else x


TAIL = re.compile(r"(?:[,;] (?:but|and|though|although) |; |, )(?:the )?(?:amount is not given|(?:filing|source|report|text)s? (?:does|do) not (?:name|say|give|explain|describe|break)\b[^.]*|(?:available )?facts do not support [^.]*|its cause is not (?:fully )?(?:described|explained|given)|its comparison is not clear[^.]*)(?=\.)", re.I)
META = re.compile(r"\b(?:the source (?:excerpt|shows only|only says)\b|in the FACTS\b|there is no sector comparison here\b|the figures do not give\b|the (?:provided |given )?(?:text|sources?|filings?|facts|report) (?:[^.]{0,80}\bbut )?(?:does|do|did) not (?:break|name|separate|describe|list|tie)\b|the filing has a table\b|no filing sentence\b|\bsource gives [^.]*\bdoes not say\b|without a source explanation|company ki filing [^.]*wajah nahi batat\w*|no (?:filing|source) (?:says|explains|identifies|names|gives)\b|(?:figure|number)s? for (?:the|its) [\w ]{3,40} is not given\b|we cannot say\b|cannot be told\b|no prior-year figure\b|the (?:text|sources?|filings?|facts) (?:does|do|did) not (?:say|explain|give|state|tell|report|show)|the sources? for this company\b|(?:sources?|facts) (?:yeh?|ye) (?:seedha )?nahi (?:batat|kehte)\w*|koi wajah nahi batayi|a different company reported|sources here do not\b|there is no reliable figure|no comparison with [^.]*\bis given|is its own figure, not a comparison|is not compared with [^.]*in the sources|belongs to another company|is what I mean|high profit is not the reason|that gap is there|(?:the|no) (?:company )?(?:available )?(?:filings?|disclosures?|excerpts?|accounts?|stor(?:y|ies)|reports?)(?: text| note| excerpt)? (?:does not|do not|did not|gives? no|names? (?:no|that)|only explains?|excerpt)|the (?:company's )?filings? do(?:es)? not (?:clearly )?(?:name|promise)|nothing in the (?:story|stories|accounts?) (?:says|shows)|(?:no|not) [^.]{0,60}\bfigure\b[^.]{0,60}\b(?:is given|in the comparison)|(?:cash flow|debt) is not given|that is (?:what|all) the (?:reported )?(?:[a-z]+ )?(?:figures|filing)[^.]{0,20}(?:shows?|makes? clear)|the checklist gives|the company gives no reason)\b", re.I)
# only the half sentence goes: "..., and the account does not name a sales driver"
HALF = re.compile(r"(?:[,;] (?:but|and|though|although|so) |; )(?:the (?:company's )?(?:account|excerpt|filing|filing excerpt|checklist|filings) (?:gives? no|does not|do not)|no figure is given)\b[^.;\[]*?(?=\s*(?:\[S\d+\]\s*)*[.;])", re.I)
THOUSANDS = re.compile(r"\$(\d{1,3},\d{3}(?:\.\d+)?) million\b")                # "$1,214 million" beside "$1.21 billion" in the same report
_VERBS = {"gives": "give", "says": "say", "looks": "look", "favors": "favor", "treats": "treat", "notes": "show", "shows": "show", "follows": "follow", "counts": "count"}
SMOOTH = ((r"\bcomes next and (?:is )?last\b", "comes second"), (r"\bin the (?:fixed )?test (counts|weighs)\b", r"in the figures \1"), (r"\b([Tt])he (?:fixed |decided )?(?:test|assessment)((?: still)?) (gives|says|looks|favors|treats|notes|shows|counts)\b", lambda m: f"{m[1]}he figures{m[2]} {_VERBS[m[3]]}"), (r"\bpass(es)? (?:the (?:fixed )?tests?(?: on (?:the|their|its) figures)?|all of those tests)\b", lambda m: "do" + (m[1] or "") + " well on the figures"),
          (r"\b([Tt]he|[Oo]ur) decided view\b", r"\1 view"), (r"\bdecided view\b", "figures"), (r"\b([Tt])he figures says\b", r"\1he figures say"),
          (r"\b(\d+) hundredths of a percentage point\b", lambda m: f"{int(m[1]) / 100:g} percentage point" + ("s" if m[1] != "100" else "")), (r"\b([Tt]he|[Oo]ur) fixed view\b", r"\1 view"), (r"\bin the test (weigh)", r"\1"), (r"(\bFY\d{4})-(?=[a-z]{2,})", r"\1, "),
          (r"\b[Tt]he (?:verdict|decision|view|answer) follows a fixed (?:checklist|rule|test)\.\s*", ""), (r"\b[Tt]he fixed rule gives\b", "The figures give"), (r"\bon the fixed (?:decision )?(?:standard|rule|test)\b", "on the figures"), (r"\bfixed (?:decision )?(?:rule|standard|checklist)\b", "figures"),
          # all found while reading the 659 answers of 1 Jan 2027: "the figures still says no", "the fixed decision test asks", "sales shrink -7.5% a year", "$18.30 of every sale"
          (r"(?<!in )(?<!of )(?<!from )\b(?:[Aa]|([Tt])he) figures((?: still| therefore| also)?) (says|decides|asks|looks|gives|favors|treats|shows|follows|counts)\b", lambda m: f"{m[1] or 'T'}he figures{m[2]} {_VERBS.get(m[3], m[3][:-1])}"),
          (r"\bfollows a (?:fixed|decided) (?:decision )?(?:test|assessment)(?=:)", "rests on these points"), (r"\bfrom a fixed (?:decision )?test\b", "from the figures"), (r"\b([Tt])he (?:fixed|decided)(?: decision)? (?:test|assessment)\b", lambda m: f"{m[1]}his view"), (r"\b([Tt])he fixed calls\b", r"\1he views"),
          (r"\b(shrinks?|shrank|fell|falls?|declined?)((?: by)?) -(?=\d)", r"\1\2 "), (r"(\$\d{1,2}\.\d0 of (?:every|each)) sale\b", r"\1 $100 of sales"), (r"\b([Ff])ree cash flow was a loss of\b", r"\1ree cash flow was a shortfall of"), (r"\b([Ff]ree cash flow(?:, [^.,]{5,60},)?) was a loss\b(?! of)", r"\1 was negative"),
          (r", (?:the )?(?:second|third|fourth|fifth)[- ](?:lowest|slowest|highest|fastest)(?=\.)", ""),
          (r"\b(?:[Ii]n the |the )?pichle saal\b", "last year"), (r"\bThe rule that decides this view looks at\b", "This view rests on"), (r"\b[Tt]he rule\b", "this view"),
          # found while reading all pairs and places (1 Jan 2027)
          (r"(^|[.!?\]] )Neither: ", r"\1Neither for nor against: "), (r"\b([Cc])omes from a figures\b", r"\1omes from the figures"), (r"\b([Tt])he (?:decided|decision) (?:call|judge?ment|standard|test|verdict)\b", r"\1his view"), (r"\b([Ss])ame decided (?:call|judge?ment|verdict)\b", r"\1ame view"), 
          (r"; the written explanation says ((?:the )?costs of)", r" because \1"))


def smoothed(x, urdu):
    """The finished report without remarks about its own making; in English also without the Roman Urdu that a word list of ours had put into it (31 Dec 2026)."""
    if isinstance(x, dict):
        return {k: smoothed(v, urdu) for k, v in x.items()}
    if isinstance(x, list):
        return [smoothed(v, urdu) for v in x]
    if not isinstance(x, Said):
        return x
    s = THOUSANDS.sub(lambda m: money(float(m[1].replace(",", "")) * 1e6), re.sub(r"\s*\[\d{1,3}\]", "", HALF.sub("", TAIL.sub("", str(x)))))
    if META.search(s):
        s = " ".join(p for p in sentences(s) if not META.search(p)) or s
    if urdu:
        return Said(re.sub(r"\bmain paisa lagaunga\b", "numbers invest karne ke haq mein hain", s))
    for a, b in SMOOTH:
        s = re.sub(a, b, s)
    return Said(re.sub(r"(^|[.!?\]] )(last year|this view)", lambda m: m[1] + m[2][0].upper() + m[2][1:], s))


def no_repeats(x, seen=None):
    """A later sentence that says almost word for word what an earlier one said goes, if its text still has others: the same cost line stood in the reasons and again under "watch" (1 Jan 2027)."""
    seen = [] if seen is None else seen
    if isinstance(x, dict):
        return {k: no_repeats(v, seen) for k, v in x.items()}
    if isinstance(x, list):
        return [no_repeats(v, seen) for v in x]
    if not isinstance(x, Said):
        return x
    kept = []
    parts = sentences(x)
    for p in parts:
        w = set(re.findall(r"[a-z0-9.%$]+", re.sub(r"\[S\d+\]", "", p).lower()))
        if len(w) > 7 and any(len(w & s) / len(w | s) > 0.72 for s in seen) and len(parts) > 1 and (kept or p is not parts[-1]):
            continue
        seen.append(w)
        kept.append(p)
    return Said(" ".join(kept)) if kept else x


def lost_in_translation(old, new):
    """(can it not be used?, what is wrong with a translation or "")."""
    if not isinstance(new, str) or not new.strip():
        return True, "it is missing"
    if figures_in(new) - figures_in(old):
        return True, "its figures are not those of the original"
    if re.search(r"\baap (?:dekh|ye dekh|ko pata)", new, re.I) and not re.search(r"\byou\b", old, re.I):
        return False, "it addresses the reader (aap dekhein); say only the matter itself"
    if figures_in(old) - figures_in(new):
        return False, "a figure of the original is missing; keep it as digits"
    if tags_in(old) != tags_in(new):
        return True, "its tags are not those of the original"
    if re.search(r"\bnuqsan", new, re.I) and not SAYS_LOSS.search(old):
        return True, "it says nuqsan although the original speaks of no loss"
    if len(old.split()) > 5 and not URDU_WORD.search(new):
        return True, "it is still English"
    left = list(dict.fromkeys(x.lower() for x in LEFT_ENGLISH.findall(new) + HALF_ENGLISH.findall(new) + TERMS.findall(new)))
    return False, f"these words are English: {', '.join(left[:8])}; say them in Roman Urdu" if left else ""


def in_roman_urdu(x, client, chain, cache, log):
    """(the report with every Said text in Roman Urdu, how many texts stayed English)."""
    old = said_in(x)
    groups, size = [[]], 0
    for s in old:
        if size > 3000:
            groups.append([])
            size = 0
        groups[-1].append(s)
        size += len(s)
    new, budget, wait = {}, getattr(chain, "max_tokens", None), getattr(chain, "timeout", None)
    ask = lambda system, text: parse(lightly(chain, client, text, system=system, log=lambda m: log(f"    ({m})"))[1]) or {}
    chain.max_tokens, chain.timeout = 9000, 240

    def group(g):
        key = A.Cache.key("report-urdu-v4|" + writer_of(chain) + TRANSLATE, json.dumps(g, ensure_ascii=False))
        hit = cache.get(key)
        if isinstance(hit, dict) and isinstance(hit.get("texts"), dict):
            return {s: hit["texts"][s] for s in g if s in hit["texts"]}
        best, note = {}, {}                                  # text -> (what is wrong with it, translation); the last fault of each number
        left = {str(i): s for i, s in enumerate(g, 1)}
        for _ in range(3):
            told = "\n".join(f"- {i}: {note[i]}" for i in left if note.get(i))
            got = ask(TRANSLATE, json.dumps(left, ensure_ascii=False) + (f"\n\nYour last translation of these had faults:\n{told}" if told else ""))
            for i, s in left.items():
                text = got.get(i)
                if isinstance(text, str):
                    text = W.tidy(text).strip()
                    text = text.rstrip(".") if not s.rstrip().endswith((".", "]")) else text      # a title has no dot
                hard, note[i] = lost_in_translation(s, text)
                if not hard and (s not in best or bool(note[i]) <= bool(best[s][0])):
                    best[s] = (note[i], text)
            left = {i: s for i, s in left.items() if note[i]}
            if not left:
                break
        done = {s: text for s, (_, text) in best.items()}
        if len(done) == len(g):
            cache.put(key, {"texts": done})
        return done
    todo = [g for g in groups if g]
    try:
        if getattr(chain, "one_at_a_time", False) or len(todo) < 2:
            for g in todo:
                new.update(group(g))
        else:                                                # one reader waits: all groups at the same time
            with cf.ThreadPoolExecutor(6) as pool:
                for done in pool.map(group, todo):
                    new.update(done)
    finally:
        chain.max_tokens, chain.timeout = budget, wait
    return smoothed(put_in(x, {s: Said(v) for s, v in new.items()}), True), len([s for s in old if s not in new and len(s.split()) > 5])


# ---------- the check ----------
FALSE_LOSS = re.compile(r"\b(?:posted|reported|made|recorded|suffered|with|ended|into) (?:a|an|its|another) (?:\w+ ){0,2}loss\b|\bnet loss of\b|\b(?:contributed to|led to|leading to|caused|widened|narrowed) (?:the|a|its) (?:net )?loss\b", re.I)
DOLLAR = re.compile(r"\b(?:weak|weaker|weakening) (?:US |U\.S\. )?dollar\b[^.;]*\b(?:reduc|lower|hurt|squeez|pressur|cut|drag|shav|trim)|\b(?:strong|stronger|strengthening) (?:US |U\.S\. )?dollar\b[^.;]*\b(?:lift|rais|improv|boost|help|support)|\b(?:lift|rais|improv|boost|help)\w*[^.;]*\b(?:from|by|due to|thanks to|and) (?:a |the )?(?:strong|stronger) (?:US |U\.S\. )?dollar\b", re.I)
TAX_HELPED = re.compile(r"\b(?:lower|smaller|reduced|falling|lighter|favou?rable)\b[^.;,]*\btax\w*|\btax\w*\b[^.;,]*\b(?:fell|dropped|declined|decreased|was lower|helped|lifted|benefit(?:ed)?|reduction)\b|\b(?:reduction|decrease|drop) in (?:income |the )?tax", re.I)
TAX_HURT = re.compile(r"\b(?:higher|larger|rising|heavier)\b[^.;,]*\btax\w*|\btax\w*\b[^.;,]*\b(?:rose|increased|climbed|was higher|cut into|weighed)\b", re.I)

# "last year's one-time tax benefit did not repeat" is the very reason of a fall, and the check had taken it out of Electronic Arts, Nike, Charter and JB Hunt (1 Jan 2027)
TAX_BEFORE = re.compile(r"\b(?:did|does|will|would) not (?:repeat|recur)\b|\bpartly offset|\bsmaller (?:tax )?benefit|\bbenefit to an? (?:tax )?(?:expense|charge|cost)\b|\btax\b[^.;]{0,40}\b(?:still )?took \$?[\d.,]* ?(?:billion |million )?(?:more|money)\b|"
                        r"(?<!than )(?<!than in )(?<!than the )(?<!with )(?<!with the )(?<!against )(?<!against the )(?<!to )(?<!to the )\b(?:(?:last|prior|previous) year|year (?:before|earlier))\b(?! ?\.)|\byear before, when\b", re.I)
RATING = re.compile(r"\b(?:Buy|Hold|Sell)\b(?! (?:on|back))|\bhold (?:stance|rating|position|recommendation)", re.M)
BY = re.compile(r"((?:\$[\d.,]+ (?:billion|million)|\d[\d.]*%)) se (?=(?:barh|gir|ghat)\w*(?! ?kar)\b|(?:kam|zyada) hu\w+)", re.I)
MOVED_UR = re.compile(r"^(?:company ki |company ka |total |kul |net )*(revenue|sales|net income|munafa)\b[^.,;]{0,45}?\b(barh|gir|ghat|kam hu|kam ho g)", re.I)


NEAR = re.compile(r"\b(?:close to|near|nearly|in line with|ke qareeb|ke barabar)\b", re.I)


def not_near(sentence):
    """"3.9x, close to the median of 0.9x" (Apple, 31 Dec 2026)."""
    sentence = re.sub(r"\bnear(?:ly)? the (?:bottom|top|end)\b|\b(?:close to|near|nearly) (?=\d)", "", sentence, flags=re.I)      # "ranks near the bottom", "close to 20%"
    for unit in (r"(\d+(?:\.\d+)?)x\b", r"(\d+(?:\.\d+)?)\s?%"):
        v = [float(x) for x in re.findall(unit, sentence)]
        if NEAR.search(sentence) and len(v) == 2 and max(v) > 1.25 * min(v) + 0.2:
            return True
    return False


def against_urdu(text, change):
    """summarize.contradicts reads English; the same for "Sales $4 billion barhi" when the SEC figure fell."""
    m = MOVED_UR.search(text.strip())
    if not m or re.search(r"\bnuqsan\b", m[0], re.I):
        return False
    now, old = change.get("revenue" if m[1].lower() in ("revenue", "sales") else "net_income") or (0, 0)
    return now != old and (m[2].lower() == "barh") != (now > old)


EVERY_YEAR = re.compile(r"\b(?:each|every) (?:of the (?:last|past)|year)\b|\byears? (?:in a row|running|straight)\b|\b(?:straight|consecutive) years\b|\bfor (?:two|three|four|five|six|\d) years\b", re.I)
LAST_N = re.compile(r"\b(two|three|four|five|six|[2-6]) (?:straight |consecutive )?years\b", re.I)
NUMBER = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
METRIC = {"revenue": re.compile(r"\b(?:sales|revenue)\b", re.I), "net_income": re.compile(r"\b(?:profit|net income)\b", re.I), "fcf": re.compile(r"\bcash\b", re.I)}
UP = re.compile(r"\b(?:rose|risen|rises?|grew|grown|grows?|increased|climbed)\b", re.I)
DOWN = re.compile(r"\b(?:fell|fallen|falls?|declined|shrank|shrunk|shrinks?|slipped|dropped|decreased)\b", re.I)


PER_YEAR = re.compile(r"\b(?:a|per|each|every) year\b|\bhar saal\b|\bover (?:the )?(?:five|last|past)\b", re.I)          # the pace of several years, not the last step
SLOWER = re.compile(r"(?:^|\b(?:its|the|sales|revenue|their|yearly|so|and|but|while|last year|[A-Z][\w.]*'s) )growth (?:is |has |was )?(?:been )?(?:slowing|slowed|fading|cooled|cooling)|\ba year, down from last year", re.I)
FASTER = re.compile(r"\bgrowth (?:is |has |was )?(?:been )?(?:improved|speeding up|sped up|accelerat\w+|picking up|picked up)|\bgrew faster last year than\b|\ba year, up from last year", re.I)
PLACE = re.compile(r"\b(?:(?P<low>thinnest|lowest|smallest|weakest)|(?P<high>highest|widest|fattest|best)) (?:net |profit )?margin (?:in|of) (?:the|this|its) (?:whole )?(?:group|sector)\b"
                   r"|\bmargin(?: of [\d.]+%)? is the (?:(?P<low2>thinnest|lowest)|(?P<high2>highest|widest)) (?:in this group|in the group|here)\b", re.I)


PACE = re.compile(r"(?<!of )(?<!among )\bthe (?:(?P<slow>slowest)|(?P<fast>fastest))\b[^.;]{0,45}\b(?:group|sector|here)\b", re.I)
NO_UNIT = re.compile(r"\$(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,3}\.\d)(?![\d,.]*\d)(?!\s*(?:million|billion|trillion|thousand|[MBK]\b|per\b|an?\b|cents))", re.I)      # "$5,103 in 2025", "added $6.5 to profit": from a table in millions


BARE = re.compile(r"\$(\d{1,3}(?:,\d{3}){1,2})(?![\d,.]*\d)(?!\s*(?:million|billion|trillion|thousand|[MBK]\b|per\b|an?\b|cents))", re.I)
# Chipotle: "a total loss of $200 on its Nuro investment", from a table in thousands
TINY = re.compile(r"\b(?:loss|gain|charge|expense|benefit|write-down|impairment)s? of \$\d{1,3}(?![\d,.%]|\s*(?:million|billion|thousand|per\b|an?\b))", re.I)

LESS = re.compile(r"\b(?:costs?|expenses?|sales|revenue|income|profit)\b[^.;]*(?:\.\d[^.;]*)*[\s(]\$\d{1,3} (?:less|more|lower|higher) than\b", re.I)       # Emerson: costs "$39 less than in 2024", from a table in millions


RAISES = re.compile(r"\baverage\b[^.;]*(?:\.\d[^.;]*)*\b(?:because|as|since)\b[^.;]*\b(?:pull|lift|rais)\w*\b", re.I)
WRITTEN_OFF = re.compile(r"\bcosts?\b[^.;]*\b(?:fell|drop\w*|decreas\w*|down)\b(?:[^.;]|\.(?=\d))*\bfully (?:depreciated|written off)\b", re.I)


BOTH_SIDES = re.compile(r"\bboth\b[^.;]{0,60}\b(?:(?P<up>above|more than)|(?P<down>below|less than)) the (?:middle|company in the middle|sector (?:middle|median))", re.I)
ABOUT = (("debt", re.compile(r"\b(?:debt|owes?|qarz)\b", re.I)), ("margin", re.compile(r"\bprofit\b", re.I)), ("growth", re.compile(r"\bsales\b", re.I)))


CURRENCY = re.compile(r"\b(?:dollar|currenc\w+|exchange rates?)\b[^.;]*?\b(?P<n>\d+(?:\.\d+)?) ?(?:%|percent)(?=[^.;]*\b(?:foreign|international) sales\b)|\b(?:dollar|currenc\w+)\b[^.;]*\bsales\b[^.;]*?\b(?P<m>\d+(?:\.\d+)?) ?(?:%|percent)", re.I)
SALES_MOVED = re.compile(r"(?:^|, |\b(?:and|but|while|as) )(?:last year,? |its |total |the company's )*(?:sales|revenue) (?:still |also |even )?(?:(?P<up>rose|grew|increased|climbed)|(?P<down>fell|dropped|declined|decreased|slipped)) (?:by |about )?(?P<n>\d+(?:\.\d+)?)%(?! a year| per year| each year)", re.I)
PART_ONLY = re.compile(r"\b(?:without|outside|excluding|leaving out|setting aside|aside from|apart from|existing|comparable|organic|currency|segment|division|unit|america|europe|asia|china|same)\b", re.I)


# Delta 2025: "profit rose as more flying added sales", and its operating income fell: gains on investments had lifted the net income (2 Jan 2027)
MOVED = r"(?:(?P<up>up from|rises|grows|increases|climbs|jumps|recovers|rose|risen|grew|increased|climbed|jumped|recovered|barh\w*|(?:was |were )?(?:slightly |much |a little )?higher)|(?P<down>down from|falls|drops|declines|slips|shrinks|fell|dropped|declined|slipped|decreased|shrank|gir\w*|kam hu\w*|(?:was |were )?(?:slightly |much |a little )?lower))\b"
NET_MOVED = re.compile(r"\b(?:net income|net earnings|profit|munafa)\b(?! (?:from|before|margin|on|left|per|in its|of its|for its|at its|measure|growth)\b)(?:, [^,]{5,60},)?(?:[^.;,]|\.(?=\d)|,(?= (?:up|down) from)){0,45}?\b" + MOVED + r"(?! (?:only|just|barely|a little|slightly|little))", re.I)
NET_FIRST = re.compile(r"^(?:even so, |still, )?(?:its |their )?(?:net income|net earnings|profit|munafa)\b(?! (?:from|before|margin))", re.I)
MOVED_AGAIN = re.compile(r"^(?:it |they |then |also |again )*(?:(?:in )?FY ?20\d\d )?(?:\w+ )?" + MOVED, re.I)
LINK = re.compile(r"^(?:(?:and|but|while|then|before|after that|so|yet|magar|lekin),? )+", re.I)
CLAUSE = re.compile(r";\s+|:\s+|,\s+(?=(?:then|and|but|while|before|after that|so|yet|magar|lekin|FY ?20\d\d)\b)", re.I)
REASON = re.compile(r"\b(?:because|as|after|on|helped|driven|due|since|when|kyunke|wajah)\b", re.I)
NOT_DAILY = re.compile(r"\b(?:tax\w*|invest\w*|interest|sood|debt|qarz\w*|one-off|one-time|aik dafa|charges?|gains? (?:on|from)|sale of|sold (?:\w+ ){0,3}(?:business\w*|units?|stakes?|shares|parts?|interests?)|selling (?:\w+ ){0,3}(?:business\w*|units?|stakes?|parts?|interests?)|write-?\w+|wrote|impair\w*|pension|retirement|settle\w*|legal|lawsuit\w*|repeat\w*|dobara|discontinued|"
                       r"divest\w*|slowly|[A-Z]\w+ sale|swing|other items|bahar|even (?:though|as|while)|although|though|despite|but|halanke|magar|lekin)\b", re.I)
LIFTED = re.compile(r"\b(?:(?P<up>lifted|raised|boosted|pushed up)|(?P<down>cut|hurt|squeezed|pulled down)) (?:the |its )?(?:net income|net earnings|profit) in (?=(?:FY ?)?20\d\d)", re.I)
# American Express: "profit jumped as marketing and rewards costs rose": higher costs do not lift a profit (2 Jan 2027)
COST_LIFTS = re.compile(r"\b(?:profit|net income|net earnings) (?:still |then |also )?(?:rose|grew|increased|climbed|jumped)\b(?![^.;]*\b(?:slowly|only|barely|even)\b)[^.;,]{0,25}?\b(?:as|because) (?:\w+ and )?(?:\w+ ){0,3}(?:costs?|expenses|spending) (?:rose|increased|grew|climbed)\b(?! (?:more slowly|less|slower|almost|nearly))", re.I)
# Electronic Arts: "Battlefield 6 added sales but the other games took more away", and sales rose (2 Jan 2027)
TOOK_MORE = re.compile(r"\badded sales\b.*\b(?:took|taking) (?:even )?more away\b", re.I)
# Three more that reading found on 2 Jan 2027: (what the sentence says, what its source says, why it goes)
AGAINST = (
    (re.compile(r"\b(?:costs?|expenses?|spending)\b[^.;,]{0,20}\bdid not fall\b", re.I), re.compile(r"\bhigher (?:[\w&-]+,? ){0,5}(?:expenses?|costs?)\b", re.I), "these costs rose"),                 # Nike 2020
    (re.compile(r"\bcosts?\b[^.;]{0,20}\bfaster than prices\b", re.I), re.compile(r"\bmargin expansion was offset\b|\bmargins? expanded\b", re.I), "the margin grew"),                         # Xylem 2025
    (re.compile(r"\bonly because\b(?![^.;]*\bprimarily\b)", re.I), re.compile(r"\bprimarily due to\b[^.]*\band higher (?:revenues?|sales)\b", re.I), "the source names more than one reason"))              # Global Payments 2025
BEFORE = re.compile(r"\b(?:last|prior|previous|earlier|before|then|after|repeat\w*|comparison|compared|since)\b", re.I)
# the words right before "profit": nothing, "its", "last year", "2024" or a company; "Ticketing profit" and "Pizza Hut's profit" are the profit of a part
WHOLE = re.compile(r"(?:^|[,:(]\s*|\b(?:its|their|the|net|year|so|and|but|while|yet|because|then|that|as|saal|ka|mein|again|(?:made|earned|reported|posted|booked) an?|(?:FY ?)?\d{4})\s+)$", re.I)


def whose(before, names):
    """Is it the profit of the whole company? `before`: the words in front of it; `names`: names of the company, without spaces."""
    before = re.sub(r"\b(?:last|latest|final|reported|net|overall|total)\s+$", "", before, flags=re.I)
    m = re.search(r"([A-Z][\w&.\- ]*?)(?:'s|’s| ka)\s+$", before)
    if m:
        said = re.sub(r"\W", "", m[1]).lower()
        return any(n.startswith(w) for n in names for w in {said, re.sub(r"\W", "", m[1].split()[-1]).lower()} if len(w) > 2)
    return bool(WHOLE.search(before))


def other_line(plain, rows, year=None, names=()):
    """The year whose net income gets a reason of the daily business although that moved the other way, or None. rows: {year as text: row}; `year`: of the
    sentence when it names none."""
    plain, subject = plain.strip(), False
    for part in CLAUSE.split(plain):
        part = LINK.sub("", part.strip())
        m = NET_MOVED.search(part)
        if m and not whose(part[:m.start()], names):
            m, subject = None, False
        elif not m and subject:
            m = MOVED_AGAIN.match(part)
        subject = subject or bool(m) or bool(NET_FIRST.match(part))
        if not m or NOT_DAILY.search(part) or not REASON.search(part[m.end():]) and not REASON.match(part):
            continue
        said = set(re.findall(r"(?<!\d)20\d\d(?!\d)", part))
        if not said:
            at = [(part.find(money(abs(r["net_income"]))), y) for y, r in rows.items() if r.get("net_income")]
            said = {y for _, y in sorted(x for x in at if x[0] >= 0)[:1]}        # "$5.00 billion, up from $3.46 billion": the first one
        if not said and re.search(r"\b(?:last year|latest|last profit|pichle saal)\b", plain, re.I) and rows:
            said = {max(rows)}
        said = said or ({str(year)} if year else set())
        if len(said) == 2 and not re.search(r"(?:FY ?)?20\d\d and (?:FY ?)?20\d\d", part) or len(said) > 2:
            continue
        for y in sorted(said):
            if moved_apart(rows, y, 1 if m["up"] else -1):
                return y
    for part in re.split(r"[;,]\s+", plain):                 # "Cost cuts lifted profit in FY2023 and FY2024 even as sales fell"
        m = LIFTED.search(part)
        if m and not NOT_DAILY.search(part[:m.start()]):
            for y in re.findall(r"20\d\d", part[m.end():]):
                if moved_apart(rows, y, 1 if m["up"] else -1):
                    return y
    return None


def moved_apart(rows, y, way):
    """The net income moved this way in the year y, and the profit from the daily business did not."""
    a, b = rows.get(str(int(y) - 1)) or {}, rows.get(y) or {}
    if MP.small_daily(b, way):                               # it moved the same way, but the tax or the investments took three times as much (Salesforce 2020)
        return True
    ops, net = (a.get("operating_income"), b.get("operating_income")), (a.get("net_income"), b.get("net_income"))
    if None in (*ops, *net) or (net[1] - net[0]) * way <= 0:
        return False
    step = (ops[1] - ops[0]) * way
    return step < -0.005 * abs(ops[0]) or step < 0.01 * abs(ops[0]) and abs(net[1] - net[0]) > 0.1 * abs(net[0])


def honest_title(title, rows, year, name):
    """"Profit falls as marketing costs rise" above a year in which the daily business earned more (Block 2025, found by Hifza on 2 Jan 2027)."""
    y = str(year)
    if not title or not other_line(str(title), rows, y, [re.sub(r"\W", "", str(name)).lower()]):
        return title
    up = rows[y]["net_income"] > rows[str(int(y) - 1)]["net_income"]
    return Said(f"Profit {'rose' if up else 'fell'} for reasons outside the daily business")


# Block's page 79: "Remeasurement loss (gain) on bitcoin investment is the result of gains or losses arising from remeasurements": it explains the line and does not
# say which of the two it was; page 95 says "losses on bitcoin remeasurement"
BOTH_WAYS = re.compile(r"\b(?:loss(?:es)? \(gains?\)|gains? \(loss(?:es)?\)|gains? (?:or|and) loss(?:es)?|loss(?:es)? (?:or|and) gains?)", re.I)
TELLS = re.compile(r"\$ ?\d|\b(?:increas|decreas|lower|higher|primarily|driven|recogni[sz]ed|recorded|net (?:loss|gain) of)", re.I)
GROWS = re.compile(r"\b(?:sales|revenues?|grows?|grew)\b", re.I)
LOST, WON = re.compile(r"\b(?:lost money|loss(?:es)?)\b", re.I), re.compile(r"\bgains?\b", re.I)
PLAIN_WORDS = {w[:6] for w in """year years ended december january june july september fiscal compared primarily increase increased decrease decreased million billion company companies income
profit profits sales revenue revenues costs cost expenses expense business which while with from that this their higher lower growth grew last also more less than because driven partially offset
net total result results operating daily money made kept""".split()}


def words_of(text):
    same = {"person": "staff", "employ": "staff", "headco": "staff", "labor": "staff", "wages": "staff", "compen": "staff"}
    return {same.get(w[:6], w[:6]) for w in re.findall(r"[a-z]{4,}", re.sub(r"\[S\d+\]", "", text).lower())} - PLAIN_WORDS


def spread_tags(text, source, names=""):
    """The model often hangs all the sources of a paragraph on its last sentence: [S1][S2][S3] stood behind Block's bitcoin loss, and only one of them was about
    bitcoin. Each source goes to the sentence that it speaks of; in doubt it stays where it is. `source`: {tag: text}."""
    s = sentences(text)
    end = re.search(r"((?:\[S\d+\]){2,})[.!?]?$", s[-1]) if len(s) > 1 else None
    if not end or "[S" in s[-1][:end.start()] or any("[S" in x or re.search(r"\b(?:U\.S|U\.K|Inc|Corp|Co|No|St)\.$", x) for x in s[:-1]):
        return text
    own, bare, to = words_of(names), [words_of(x) for x in s], {}
    for tag in dict.fromkeys(re.findall(r"S\d+", end[1])):
        text_ = source.get(tag, "")                          # a sentence with figures of our own table takes no source that does not have them
        ours = [bool(n) and not any(x in text_ for x in n) for n in (re.findall(r"\d[\d,]*\.?\d*", re.sub(r"\[S\d+\]|\b(?:FY ?)?20\d\d\b", "", x)) for x in s)]
        fit = [0 if o and i < len(s) - 1 else len((w - own) & words_of(text_)) for i, (w, o) in enumerate(zip(bare, ours))]
        sells = next((i for i, x in enumerate(s) if GROWS.search(x) and not ours[i]), None) if GROWS.search(source.get(tag, "")) else None
        at = fit.index(max(fit)) if max(fit) > 1 and max(fit) > fit[-1] else sells if not max(fit) and sells is not None else len(s) - 1
        to.setdefault(at, []).append(tag)
    s[-1] = re.sub(r"\s*(?:\[S\d+\])+", "", s[-1])
    for i, tags in to.items():
        s[i] = re.sub(r"([.!?]?)$", lambda m: " " + "".join(f"[{x}]" for x in tags) + m[1], s[i].rstrip(), count=1)
    return Said(" ".join(s))


def outside(name, year, rows):
    """The true sentence in the place of the wrong one."""
    up = rows[year]["net_income"] > ((rows[year].get("old") or {}).get("net_income") or rows[str(int(year) - 1)]["net_income"])
    if MP.deciding(rows[year]):                              # Python knows what it was, with its amount
        return f"In FY{year} {name}{chr(39) if name.endswith('s') else chr(39) + 's'} net income {'rose' if up else 'fell'} to {result(rows[year]['net_income'])}, mainly because {MP.clause(rows[year])} [D1]."
    a, b = rows[str(int(year) - 1)]["operating_income"], rows[year]["operating_income"]
    other = "hardly moved" if abs(b - a) < 0.01 * abs(a) else "rose" if b > a else "fell"
    return (f"In FY{year} {name}{chr(39) if name.endswith("s") else "'s"} net income {'rose' if up else 'fell'} to {money(rows[year]['net_income'])} although its profit from the daily business {other}, "
            "so the reason lies outside the daily business, in items such as tax, interest or investments." if rows[year]["net_income"] > 0 else "")


SAME_MONEY = re.compile(r"\b(?P<way>increased|decreased|grew|rose|fell|declined) (?P<n>\d+(?:\.\d+)?)% \((?P<m>\d+(?:\.\d+)?)% in constant currenc", re.I)
DOLLAR_HURT = re.compile(r"\b(?:strong\w*|rising|higher|mazboot) (?:\w+ )?dollar\b|\b(?:dollar|currenc\w+|exchange rates?)\b[^.;]{0,50}\b(?:hurt|cut|lower\w*|reduc\w*|weigh\w*|shrank|shrinks?|kam)\b", re.I)


def dollar_helped(plain, text):
    """McDonald's: "a stronger dollar lowered the foreign sales", and the filing has +3%, +1% in constant currencies: the currency helped (2 Jan 2027)."""
    said = [(float(m["n"]) - float(m["m"])) * (1 if m["way"].lower() in ("increased", "grew", "rose") else -1) for m in SAME_MONEY.finditer(text)]
    return bool(said) and all(d > 0 for d in said) and bool(DOLLAR_HURT.search(plain))


class Check:
    """Takes out what nothing supports and keeps a list of it. `rows`: the figures of the years {company: rows}; `tax`: +1 when tax added to the
    profit of the year in question, -1 when it took from it; `growth`: (last year, sector median per year) of one company, as they are printed."""

    def __init__(self, basis, facts, srcs, rows=None, tax=0, growth=None):
        self.given = {float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", basis) if x.strip(",")}
        self.facts, self.year, self.owner, self.gone = facts, {s["tag"]: str(s["year"]) for s in srcs}, {s["tag"]: s.get("company_key") for s in srcs}, []
        self.names = {re.sub(r"\W", "", str(n)).lower(): s.get("company_key") for s in srcs for n in (s.get("company"), s.get("company_key")) if n}
        self.shown, self.told = [str(s["company"]) for s in srcs if s.get("company")], set()
        self.text, self.years_named = {s["tag"]: str(s.get("text") or "") for s in srcs}, {}
        for s in srcs:                                       # Home Depot calls our FY2025 "fiscal 2024": the reader gets our name of the year
            if s.get("company_key") in A.fiscal_naming_info()[0] and str(s["year"]).isdigit() and not re.search(rf"\bfiscal (?:years? )?(?:20\d\d(?:,| and|, and) )*{s['year']}\b", self.text[s["tag"]], re.I):
                self.years_named[s["tag"]] = int(s["year"])
        self.begins = {s["company_key"]: re.compile(rf"(?:\*\*)?{re.escape(str(s['company']))}(?:'s|’s)?\s", re.I) for s in srcs if s.get("company") and s.get("company_key")}
        self.risk = {s["tag"]: bool(re.search(r"\brisks?\b|\bsubject us to\b", str(s.get("section")), re.I)) for s in srcs}      # what could happen, never what did: a risk factor stood behind Block's bitcoin loss
        self.rows, self.tax, self.growth = {c: {str(r["year"]): r for r in rs} for c, rs in (rows or {}).items()}, tax, growth
        units = A.filing_units()
        self.units = {s["tag"]: {"thousands": 1e3, "millions": 1e6}.get(units.get((s.get("company_key"), int(s["year"])) if str(s["year"]).isdigit() else None)) for s in srcs}
        self.prior = None                                    # the year before the one that is explained (reports.why)

    table = ()                                               # the rows of a ranking (reports.sector): [{company, name, growth, last, margin}]

    def against_table(self, plain, company=None):
        """What a sentence says about pace and place against the table under it: "the thinnest margin in the group" (it was the second), "growth has slowed from 5.2% to 4.8%"
        (4.8% was the pace per year, 5.2% the last year). 31 Dec 2026."""
        low = re.sub(r"\W", "", plain).lower()
        at = [r for r in self.table if re.sub(r"\W", "", r["name"]).lower() in low] or [r for r in self.table if r["company"] == company]
        both = [r for r in at if None not in (r.get("growth"), r.get("last"))]
        if len(at) == 1 and RAISES.search(plain):            # "the average margin is 7.0% because Amazon's very large profit pulls it up": eBay does, by its margin
            keys = ("margin",) if re.search(r"\b(?:margin|profit)", plain, re.I) and not re.search(r"\bgr(?:ow|ew)", plain, re.I) else ("margin", "growth", "last")
            if not any(at[0].get(k) is not None and at[0][k] in (f(r[k] for r in self.table if r.get(k) is not None) for f in (min, max)) for k in keys):
                return "not the company that moves the average"
        if any(r["last"] > r["growth"] for r in both) and SLOWER.search(plain):
            return "its last year was faster, not slower"
        if any(r["last"] < r["growth"] for r in both) and FASTER.search(plain):
            return "its last year was slower, not faster"
        m = PACE.search(plain)
        if m and len(at) == 1:
            pick = min if m["slow"] else max
            if not any(at[0].get(k) is not None and at[0][k] == pick(r[k] for r in self.table if r.get(k) is not None) for k in ("growth", "last")):
                return f"not the {'slowest' if m['slow'] else 'fastest'} of the group"
        m, all_ = PLACE.search(plain), [r["margin"] for r in self.table if r.get("margin") is not None]
        if m and len(at) == 1 and at[0].get("margin") is not None and at[0]["margin"] != (min if m["low"] or m["low2"] else max)(all_):
            return "not the " + next(x for x in m.groups() if x) + " margin of the group"
        return ""

    def others(self, plain, tags):
        """"Ametek's segment gain came from upfront license fees [S2]", and S2 is a filing of Graco: the sentence begins with one company and cites only others (1 Jan 2027)."""
        at = {k for k, rx in self.begins.items() if rx.match(plain.strip())}
        return len(at) == 1 and not at & {self.owner[t] for t in tags}

    against_middle, topic = {}, ""                           # a comparison (reports.compare): {"debt": [(own, median) of each side]}; the title of the part that is read

    def not_both(self, plain):
        """"Both Intuit and Meta Platforms are above the middle company" under "Debt and safety", where Meta owes less than it (1 Jan 2027)."""
        m = BOTH_SIDES.search(plain)
        k = next((k for k, rx in ABOUT if rx.search(self.topic)), None)
        pairs = self.against_middle.get(k) or []
        return bool(m and len(pairs) > 1 and all(None not in p for p in pairs) and any((a < b) if m["up"] else (a > b) for a, b in pairs))

    def example_of_one(self, plain, tags):
        """"Graco and Ametek both got help from high-margin items such as license fees": only Graco's filing knows them (2 Jan 2027)."""
        m = re.search(r"\bboth\b[^.;]*\bsuch as ([^.;,]+)", plain, re.I)
        at = {self.owner[t] for t in tags}
        if not m or len(at) < 2:
            return False
        words = [w[:6] for w in re.findall(r"[a-z]{5,}", m[1].lower())]
        of = {c: " ".join(x for t, x in self.text.items() if self.owner[t] == c).lower() for c in at}
        return any(w in of[c] and any(w not in x for x in of.values()) for w in words for c in at)

    def not_daily(self, plain, tags, year, company):
        """other_line() for the company that the sentence is about -> (company, year) or None."""
        low = re.sub(r"\W", "", plain).lower()
        said = {v for n, v in self.names.items() if v in self.rows and len(n) > 2 and n in low}
        at = said if len(said) == 1 else {self.owner[t] for t in tags}
        key = company or (next(iter(at)) if len(at) == 1 else next(iter(self.rows)) if len(self.rows) == 1 else None)
        if key not in self.rows:
            return None
        years = {self.year[t] for t in tags}
        y = other_line(plain, self.rows[key], year or (next(iter(years)) if len(years) == 1 else None), [n for n, v in self.names.items() if v == key])
        return (key, y) if y else None

    before = ()                                              # the tags of the sentence before this one, in the same text

    def sales_rose(self, company):
        key = company or (next(iter(self.rows)) if len(self.rows) == 1 else None)
        rows = [r for _, r in sorted((self.rows.get(key) or {}).items())]
        return len(rows) > 1 and None not in (rows[-1].get("revenue"), rows[-2].get("revenue")) and rows[-1]["revenue"] > rows[-2]["revenue"]

    def against_source(self, plain, tags):
        text = " ".join(self.text.get(t, "") for t in tags)
        return next((why for said, src, why in AGAINST if said.search(plain) and src.search(text)), "")

    def names_the_year_before(self, company):
        """Home Depot, Lowe's and Dollar General call our 2025 "fiscal 2024" in all their texts."""
        if company in A.fiscal_naming_info()[0]:
            return True
        texts = [(self.year[t], x) for t, x in self.text.items() if self.owner[t] == company and self.year[t].isdigit() and re.search(rf"\b(?:{self.year[t]}|{int(self.year[t]) - 1})\b", x)]
        return len(texts) > 2 and sum(y in x for y, x in texts) < 0.5 * len(texts)

    def other_year(self, plain, tags, year):
        """Comcast 2021: "media expenses fell because marketing was lower", and the sentence of its filing says it of 2020 (2 Jan 2027)."""
        if not year or "$" in plain or BEFORE.search(plain) or re.search(rf"\b{int(year) - 1}\b", plain) or any(self.names_the_year_before(self.owner[t]) for t in tags):
            return False
        mine, best = {w[:6] for w in re.findall(r"[a-z]{4,}", plain.lower())}, []
        for t in tags:
            for q in re.split(r"(?<=[a-z%)]\.)\s+(?=[A-Z(*•])|\n", self.text.get(t, "")):
                best.append((len(mine & {w[:6] for w in re.findall(r"[a-z]{4,}", q.lower())}), q))
        top = max((n for n, _ in best), default=0)
        said = [set(map(int, re.findall(r"(?<![\d,$])20[12]\d\b(?![,.]\d)", q))) for n, q in best if n >= max(3, 0.75 * top)]
        return bool(said) and all(y and max(y) == int(year) - 1 for y in said) and all(re.search(rf"\b(?:in|for|during) (?:fiscal (?:year )?)?{int(year) - 1}\b", q) for n, q in best if n >= max(3, 0.75 * top))

    def currency_on_profit(self, plain, tags):
        """Coca-Cola: "a stronger dollar took 11% off the value of foreign sales", and the filing says it of the operating income (2 Jan 2027)."""
        m = CURRENCY.search(plain)
        n = m and (m["n"] or m["m"])
        if not n or re.search(r"\b(?:profit|income|earnings)\b", plain, re.I):
            return False
        said = [q for t in tags for q in re.split(r"(?<=[a-z%)]\.)\s+|\n", self.text.get(t, "")) if re.search(rf"\b(?:currenc|exchange)[^.;]*?\b{re.escape(n)} ?(?:%|percent)", q, re.I)]
        return bool(said) and all(re.search(r"\b(?:operating income|earnings|net income|profit)\b", q[:200], re.I) and not re.search(r"\b(?:sales|revenues?)\b", q[:80], re.I) for q in said)

    def other_growth(self, plain, company):
        """Nike: "last year revenue fell 2%" (without currency moves) above a table with +0.2% (2 Jan 2027)."""
        last = next((r.get("last") for r in self.table if r["company"] == company), None)
        m = SALES_MOVED.search(plain)
        if last is None or not m or PART_ONLY.search(plain[:m.end() + 11]) or re.search(r"\b(?:FY ?)?20\d\d\b", plain):
            return False
        v = float(m["n"]) * (1 if m["up"] else -1)
        return abs(v - 100 * last) > 1.1

    def company_of(self, written):
        """The key of a company name in a reply, None when no source belongs to it."""
        w = re.sub(r"\W", "", str(written or "")).lower()
        return next((k for n, k in self.names.items() if w and (w in n or n in w)), None)

    def false_loss(self, plain, year, company):
        """"A loss of $2.44 billion in 2023" when that was a smaller profit (Dell, 31 Dec 2026)."""
        # "the company made a profit that year, even though falling prices of investments caused a loss of $3.8 billion" is right (Walmart)
        if not FALSE_LOSS.search(plain) or re.search(r"\bmade a profit\b|\binvestments?\b[^.;]*\bloss of \$", plain, re.I) or re.search(r"\b(?:without|would|no|never|avoid\w*|instead|not)\b", plain, re.I):
            return False
        rows = self.rows.get(company) or (next(iter(self.rows.values())) if len(self.rows) == 1 else {})
        named = [y for y in re.findall(r"\b(20\d\d)\b", plain) if y in rows] or ([str(year)] if year and str(year) in rows else [])
        return bool(named) and all(rows[y]["net_income"] > 0 for y in named) and not (year and (rows.get(str(int(year) - 1)) or {"net_income": -1})["net_income"] < 0)

    def other_profit(self, plain, company=None):
        """"Profit fell 6.5% to $405.6 million" beside a table with $414.3 million: the share of the parent company, another figure of the same name."""
        m = re.search(r"^(?:Last year |In (?:FY ?)?20\d\d,? )?(?:the )?(?:profit|net income)\b(?:[^.;,]|\.(?=\d))*? to \$([\d.]+) (million|billion)", plain, re.I)
        key = company if company in self.rows else next(iter(self.rows)) if len(self.rows) == 1 else None
        if not m or key is None or re.search(r"\b(?:daily|day-to-day|operating|gross|before tax|segment|per share|adjusted|business)\b", m[0], re.I):
            return False
        v, known = float(m[1].strip(".")) * (1e9 if m[2].lower() == "billion" else 1e6), [r["net_income"] for r in self._list(key) if r.get("net_income")]
        return not any(abs(v - k) <= 0.006 * abs(k) for k in known) and any(abs(v - k) <= 0.06 * abs(k) for k in known)

    def _list(self, key):
        return list(self.rows[key].values()) if isinstance(self.rows[key], dict) else list(self.rows[key])

    def not_every_year(self, plain, company=None):
        """"CSX's sales fell in each of the last four years" when they rose in one of them (31 Dec 2026)."""
        if not EVERY_YEAR.search(plain) or re.search(r"\b(?:almost|nearly|most|but|except|although|though|while)\b", plain, re.I):
            return False
        hits = [k for k, rx in METRIC.items() if rx.search(plain)]
        up, down = UP.search(plain), DOWN.search(plain)
        named = [k for k in self.rows if any(v == k and len(n) > 2 and n in re.sub(r"\W", "", plain).lower() for n, v in self.names.items())]
        key = named[0] if len(named) == 1 else company if company in self.rows and not named else next(iter(self.rows)) if len(self.rows) == 1 else None
        if len(hits) != 1 or bool(up) == bool(down) or key is None:
            return False
        rows = [r for _, r in sorted(self.rows[key].items())]
        span, since = LAST_N.search(plain), re.search(r"\b(?:since|after) (?:FY\s?)?(20\d\d)\b", plain)
        if span:
            n = NUMBER.get(span[1].lower()) or int(span[1])
            n -= n > 4                                       # "in five years" are four steps for most writers
        elif since:
            n = int(rows[-1]["year"]) - int(since[1])
        else:
            return False
        if not 0 < n < len(rows):
            return False
        steps = [(a.get(hits[0]), b.get(hits[0])) for a, b in zip(rows[-n - 1:], rows[-n:])]
        return all(None not in s for s in steps) and any(b < a if up else b > a for a, b in steps)

    def mixed_growth(self, plain):
        last, median = self.growth or ("", "")
        near = lambda x: x and re.search(rf"(?<![\d.]){re.escape(x)}(?:\.0)?\s?%", plain)
        return bool(self.growth and near(median) and (near(last) or near(str(round(float(last))))) and re.search(r"\b(?:growth|grow|grew|rose)\b", plain, re.I))

    def __call__(self, text, year=None, own=False, change=None, company=None):
        """The text without wrong sentences. `year`, `company`: only sources of these. `own`: a judgement, a cause needs no tag."""
        kept, self.before = [], set()
        text = " ".join(map(str, text)) if isinstance(text, list) else str(text or "")
        text = re.sub(r"\[(\d{1,3})\]", r"[S\1]", text)        # "[26]" after "[S3][S7]"
        text = re.sub(r"\s*\[(?!S\d+\]|D1\])[^\]\d]{0,40}\]", "", text)                 # "[facts]", "[VIEW]"
        for sent in ENDS.split(W.tidy(text).strip()):
            if not kept and self.gone and re.match(r"So [a-z]", sent):      # its first half was taken out
                sent = sent[3].upper() + sent[4:]
            sent = re.sub(r"((?:\[S\d+\]){3})(?:\[S\d+\])+", r"\1", sent)
            sent = BY.sub(r"\1 ", re.sub(r"(?<![\w$])-(?=\$\d)(?=[^.;]*\b(?:nuqsan|loss))", "", sent))
            plain = re.sub(r"\[[SD]\d+\]|\*\*", "", sent)
            for t in re.findall(r"\[(S\d+)\]", sent):
                better = self.says_it(t, plain)
                if better != t:
                    sent = re.sub(rf"\[{t}\]", "" if f"[{better}]" in sent else f"[{better}]", sent)
            tags = set(re.findall(r"\[(S\d+)\]", sent))
            named = {self.years_named.get(t) for t in tags}
            if len(named) == 1 and None not in named:
                y = next(iter(named))
                sent, plain = (re.sub(rf"\bfiscal (?:year )?{y - 1}\b", f"fiscal {y}", x, flags=re.I) for x in (sent, plain))
            printed, scale = plain, {self.units.get(t) for t in tags}
            if len(scale) == 1 and next(iter(scale)):        # Nordson: "a large charge of $87,371", from a table in thousands; without the sentence the next one hung in the air
                in_words = lambda m: m[0] if m[1].endswith(",000") else money(float(m[1].replace(",", "")) * next(iter(scale)))
                sent, plain = BARE.sub(in_words, sent), BARE.sub(in_words, plain)
            wrong = [x for x in D.figures(re.sub(r"\bFY(?=\d)", "", printed)) if not D.is_given(x, self.given) and not W.worked_out(x, printed, self.facts, self.given)]
            why = (f"{', '.join(wrong)} is in no source" if wrong else "no such source" if tags - set(self.year) else
                   "a source of another year" if year and any(self.year[t] != str(year) for t in tags) else
                   "a source of another company" if company and any(self.owner[t] != company for t in tags) else
                   "a source of another company" if tags and not company and self.others(plain, tags) else
                   "a cause without a source" if CAUSE.search(plain) and not tags and not own and not D.figures(plain) and not any("[S" in k for k in kept) else
                   "not the net income of the table" if self.other_profit(plain, company) else
                   "an amount without its unit" if NO_UNIT.search(plain) or TINY.search(plain) or (LESS.search(plain) and not re.search(r"\b(?:per|each|every|a) (?:share|barrel|ton|unit|customer|visit|package|piece)\b", plain, re.I)) else
                   "far apart, not close" if not_near(plain) else
                   "the small part of the fall in costs" if WRITTEN_OFF.search(plain) else      # Marathon: $86 million of a fall of $6.69 billion
                   "an example that only one of them has" if tags and self.example_of_one(plain, tags) else
                   "the currency moved the profit by this, not the sales" if tags and self.currency_on_profit(plain, tags) else
                   "the currency helped, it did not hurt" if dollar_helped(plain, " ".join(self.text.get(t, "") for t in tags or self.before)) else
                   "the source says it of the year before" if tags and self.other_year(plain, tags, year) else
                   self.against_source(plain, tags) if self.against_source(plain, tags) else
                   "higher costs do not lift a profit" if COST_LIFTS.search(plain) else
                   "sales rose, so more was added" if TOOK_MORE.search(plain) and self.sales_rose(company) else
                   "the daily business moved the other way" if self.not_daily(plain, tags, year, company) else
                   "another growth than in the table" if company and self.other_growth(plain, company) else
                   "not true of both sides" if self.not_both(plain) else
                   "a rating word" if RATING.search(plain.replace("Best Buy", "")) else
                   "it made a profit in that year" if self.false_loss(plain, year, company) else
                   self.against_table(plain, company) or ("not in every one of these years" if self.not_every_year(plain, company) else "") or (
                   "last year's growth against the median per year" if self.mixed_growth(plain) else
                   "a stronger dollar lowers foreign sales" if DOLLAR.search(plain) else
                   self.against_tax(plain, year) or
                   ("against the SEC figures" if change and not PER_YEAR.search(plain) and (SM.contradicts(plain, change) or against_urdu(plain, change)) else "")))
            if why == "the daily business moved the other way":      # Python says what the figures show, once for a year
                key, y = self.not_daily(plain, tags, year, company)
                name = next((n for n in self.shown if self.names.get(re.sub(r"\W", "", n).lower()) == key), None)
                true = outside(name, y, self.rows[key]) if name and (key, y) not in self.told else ""
                self.told.add((key, y))
                if true:
                    kept.append(true)
            self.before = tags or self.before
            if why:
                self.gone.append(f"{sent.strip()}  << {why}")
            elif sent.strip():
                kept.append(re.sub(r"^(?!eBay|i[A-Z])[a-z]", lambda m: m[0].upper(), sent.strip()))
        return spread_tags(Said(" ".join(kept)), self.text, " ".join(self.shown))

    def says_it(self, tag, plain):
        """The source that says loss or gain, in the place of one that only explains the line of the statement; the same tag when there is none."""
        text, way = self.text.get(tag, ""), LOST if LOST.search(plain) else WON if WON.search(plain) else None
        if way is None or not BOTH_WAYS.search(text) or TELLS.search(text):
            return tag
        mine = words_of(plain) & words_of(text) - words_of(" ".join(self.shown))
        fits = [(len(mine & words_of(x)), t) for t, x in self.text.items() if t != tag and not self.risk.get(t) and (self.owner[t], self.year[t]) == (self.owner[tag], self.year[tag])
                and not (BOTH_WAYS.search(x) and not TELLS.search(x)) and any(way.search(q) and mine & words_of(q) for q in re.split(r"[;.]\s", x))]
        return max(fits, key=lambda f: f[0])[1] if fits else tag

    def against_tax(self, plain, year=None):
        plain = re.sub(r"\b(?:before|after|pre-?)[ -]?tax\b", "", plain, flags=re.I)
        if self.tax < 0 and re.search(r"\btax\w*\b[^.;,]{0,30}\b(?:took less|fell|was lower)\b[^.;,]{0,40}\bthan (?:in )?(?:the )?(?:year before|last year|prior year|previous year)", plain, re.I):
            return "tax took from the profit"                # Clorox: "Tax took less from profit than the year before" beside "tax took $148 million"
        if TAX_BEFORE.search(plain) or (year is None and self.prior and re.search(rf"(?<!than )(?<!than in )(?<!with )\b(?:FY)?{self.prior}\b", plain)):
            return ""
        if self.tax < 0 and TAX_HELPED.search(plain) and not TAX_HURT.search(plain):
            return "tax took from the profit"
        return "tax added to the profit" if self.tax > 0 and TAX_HURT.search(plain) and not TAX_HELPED.search(plain) else ""

    def items(self, got, first="title", **how):
        out = []
        for x in got if isinstance(got, list) else []:
            if isinstance(x, dict) and x.get(first):
                wrong = self.against_tax(str(x[first]))
                self.topic = str(x[first])
                text = "" if wrong else self(x.get("text"), **how)
                self.topic = ""
                if wrong:
                    self.gone.append(f"{x[first]}: {str(x.get('text'))[:160]}  << {wrong}")
                if text:
                    out.append({"title": clean(x[first]), "text": text})
        return out


def clean(x):
    """A title without tags and without the dot at its end."""
    return Said(re.sub(r"\s*\[(?:[SD]\d+|facts)\]", "", str(x or "")).strip(" ."))


HANGS = re.compile(r"(?:So|That|This|Those|These|Even so|But|And|Still|It also|Is se|Is liye|Ye|Yeh|Wo|Woh|Lekin|Magar|Phir bhi)\b")


def without_opening(text):
    """The text of a year without a first sentence that only repeats the figures beside it."""
    s = sentences(text)
    hangs = len(s) > 1 and HANGS.match(s[1])                 # "So profit fell faster than revenue." says nothing without the sentence before it (Exxon, Carlisle)
    return Said(" ".join(s[1:])) if len(s) > 1 and not hangs and len(AMOUNT.findall(s[0])) > 1 and "[S" not in s[0] else text


def bare(r, urdu):
    """The sentence of a year when the model gave nothing that holds."""
    up = r["net_income"] >= 0
    if urdu:
        return f"Sales {money(r['revenue'])} thin aur {'munafa' if up else 'nuqsan'} {money(abs(r['net_income']))} raha. Is saal ki wajah filings ke chune hue hisson mein nahi mili."
    return f"Revenue was {money(r['revenue'])} and the {'profit' if up else 'loss'} {money(abs(r['net_income']))}. The passages at hand do not give the reason."


def completed(f, told, numbers, years, rest, retriever, client, chain, cache, basis, facts, seen, log):
    """The years that leave out what mattered most, told once more (main_points.py) -> (years, the paragraph on all years, new sources, was it in the cache?). `seen`: the Check of
    the report, which keeps the list of what was taken out. Without a model Python's own sentence still stands in front."""
    srcs, rows, english = years + rest, {r["year"]: r for r in f["rows"]}, [{**t, "text": t["text"] if isinstance(t["text"], Said) else bare(t, False)} for t in told]
    lacks = MP.gaps(f, {t["year"]: t["text"] for t in english}, {s["tag"]: s["text"] for s in srcs}, sentences)
    if not lacks:
        return told, numbers, [], True
    more, on = [], {}
    for y in sorted(lacks, reverse=True):
        new, on[y] = MP.passages(f, rows[y], lacks[y], retriever, srcs + more)
        for s in new:
            more.append(s)
            s["tag"] = f"S{len(srcs) + len(more)}"
    use = set(re.findall(r"\[(S\d+)\]", numbers + " ".join(t["text"] for t in english if t["year"] in lacks))) | {s["tag"] for kinds in on.values() for ss in kinds.values() for s in ss}
    near = [s for s in srcs if s["tag"] in use] + more
    lines = "\n".join(MP.effects(rows[y]) for y in lacks)
    fresh = lambda: Check(basis + lines + blocks(more), f"{facts}\n{lines}", srcs + more, {f["company"]: f["rows"]}, growth=growth_pair(f))
    got, hit, gone = None, True, []
    if client is not None or chain is not None:
        try:
            got, _, hit, gone = write(client, chain, cache, MP.COMPLETE.format(style=style(False)), MP.prompt(f, english, numbers, lacks, on, near, blocks, facts), log, False, fresh, near, f"(the tag [D1] stands for these FACTS)\n{facts}\n{lines}")
        except (A.DailyQuota, A.NetworkDown):                # the report itself is written: it is not thrown away for this
            hit = False
    check, out = fresh(), []
    by_year = {str(x.get("year", "")).replace("FY", ""): x for x in (got or {}).get("years") or [] if isinstance(x, dict)}
    for t in told:
        if t["year"] in lacks:
            r, x = rows[t["year"]], by_year.get(str(t["year"])) or {}
            change = {m: (r[m], r["old"][m]) for m in ("revenue", "net_income")}
            new = Said(MP.tidy_year(check(x.get("text"), year=r["year"], change=change), r, check.text, sentences))
            if "sales" in lacks[r["year"]] and not re.search(r"\bprices?\b", new):
                new = Said(f"{new} {MP.price_sentence(on[r['year']].get('sales', []))}".strip())
            if len(new.split()) >= 25:
                t = {**t, "title": honest_title(clean(x.get("title")) or t["title"], check.rows[f["company"]], r["year"], f["name"]), "text": new}
            if isinstance(t["text"], Said):
                t = {**t, "text": Said(MP.finished(t["text"], r, sentences))}
            elif MP.sentence(r):                             # a year without any reason so far: the SEC figures at least say what it was
                t = {**t, "text": Said(MP.sentence(r))}
        out.append(t)
    whole = check((got or {}).get("numbers"), own=True)
    seen.gone += gone + check.gone
    return out, whole if len(whole.split()) >= 0.6 * len(numbers.split()) else numbers, more, hit


def growth_pair(f):
    """(growth of the last year, sector median of growth per year) as they are printed, for Check.mixed_growth."""
    me, med = f["me"], f["median"].get("growth")
    return (f"{100 * me['last']:.1f}", f"{100 * med:.1f}") if me and me.get("last") is not None and med is not None and abs(me["last"] - (me["growth"] or 0)) > 0.005 else None


def whole_company(plan):
    """"How is Dell doing?" and "What happened to 3M in five years?" ask for the same report."""
    return len(plan.companies) == 1 and (plan.intent == "company_analysis" or (plan.intent == "trend" and not plan.metrics))


def answer(question, retriever, client, chain, cache, agent, plan=None, log=print):
    """The report as a dict (entry of the API plus "report"), or None when the question is not about one company as a whole."""
    t0 = time.time()
    plan = plan or Q.rules_plan(question)
    if not whole_company(plan):
        return None
    f = figures(agent, plan.companies[0])
    if not f:
        return None
    urdu = in_urdu(question)
    last, tax = f["rows"][-1], W.income_tax(agent.db, f["company"], f["last"])
    check_signs(f, retriever)
    if not any(o["amount"] > 0 for o in last["one_off"]) and tax:
        found = W.searched(retriever, f"{f['name']} fiscal {f['last']} earnings increased due to gain on the sale or divestiture of a business", f["company"], {str(f["last"])}, [], 8)
        said = said_one_off(found, last, tax[1])
        if said:
            last["one_off"] = said + last["one_off"]
            f["steps"] = [list(s) for s in split_gain(f["steps"], said, last["net_income"] - f["before"])] if f["steps"] else []
            f["checks"] = weigh(f["rows"], last["one_off"], f["me"], f["median"])
    years, rest = sources(retriever, f)
    facts = prompt_facts(f)
    entry = {"question": question, "kind": "company_report", "tool": "company_analysis", "companies": [f["company"]], "structured": True, "comparison": False, "retrieval_matched": True,
             "not_stated": False, "cached": False}
    try:
        view = view_lines(f)
        basis, pair = facts + view + blocks(years + rest), growth_pair(f)
        fresh = lambda: Check(basis, facts, years + rest, {f["company"]: f["rows"]}, growth=pair)
        check, task = fresh(), f"How is {f['name']} doing?"       # not the user's own words: any wording of the question finds the saved report
        one, used, c1, g1 = write(client, chain, cache, FIRST.format(style=style(False)), f"{facts}\n\nSOURCES:\n\n{blocks(years)}\n\nQUESTION: {task}", log, False, fresh, years, facts)
        told, by_year = [], {int(x["year"]): x for x in (one or {}).get("years") or [] if isinstance(x, dict) and str(x.get("year", "")).replace("FY", "").isdigit()}
        rows = {r["year"]: r for r in f["rows"]}
        for r in reversed(f["rows"]):
            x, old = by_year.get(r["year"]) or {}, rows.get(r["year"] - 1)
            change = {m: (r[m], old[m]) for m in ("revenue", "net_income") if old} if old else None
            told.append({**r, "title": honest_title(clean(x.get("title")), check.rows.get(f["company"], {}), r["year"], f["name"]), "text": without_opening(check(x.get("text"), year=r["year"], change=change)) or bare(r, urdu)})
        story = "\n".join(f"FY{t['year']}: {t['title']}. {t['text'] if isinstance(t['text'], Said) else bare(t, False)}" for t in told)
        two, used2, c2, g2 = write(client, chain, cache, SECOND.format(style=style(False)),
                                   f"{facts}\n\n{view}\n\nTHE YEARS, ALREADY WRITTEN (you may repeat their tags):\n{story}\n\nSOURCES:\n\n{blocks(rest)}\n\nQUESTION: {task}", log, False, fresh, years + rest, f"{facts}\n\n{view}")    # the second reader needs the view too: it took "the middle company owes 3.2 times" out of seven reports as unknown (1 Jan 2027)
        check.gone += g1 + g2
        two = two or {}
        numbers, business = check(two.get("numbers"), own=True), check(two.get("business"), own=True)
        told, numbers, more, c3 = completed(f, told, numbers, years, rest, retriever, client, chain, cache, basis, facts, check, log)
        if one and two:
            MP.save_years(cache, f, business, told, years + rest + more)
        w = report_page.WORDS[urdu]
        rep = {"urdu": urdu, "question": question, **{k: f[k] for k in ("name", "company", "sector", "last", "steps", "before", "peers", "median", "place", "growth", "restated")},
               "years": [{k: v for k, v in x.items() if k not in MP.INNER} for x in told], "headline": honest_title(clean(two.get("headline")), check.rows.get(f["company"], {}), f["last"], f["name"]), "lead": check(two.get("lead"), own=True), "summary": check(two.get("summary"), own=True), "business": business,
               "parts": check.items(two.get("parts"), "name")[:4], "numbers": numbers, "strengths": debt_text(check.items(two.get("strengths"))[:4], f["checks"]), "risks": debt_text(check.items(two.get("risks"))[:4], f["checks"]),
               "view_title": w["verdict"][verdict(f["checks"])], "checks": [[s, report_page.check_text((k, s, v), w)] for k, s, v in f["checks"]], "view": check(two.get("view"), own=True), "change": check(two.get("change"), own=True)}
        left = 0
        if urdu and one:
            rep, left = in_roman_urdu(rep, client, chain, cache, log)
        elif not urdu:
            rep = smoothed(rep, False)
    except (A.DailyQuota, A.NetworkDown) as e:
        net = isinstance(e, A.NetworkDown)
        entry.update(answer=A.NO_NET if net else A.NO_MODEL, model=None, citations=[], sources=[], error="network" if net else "no_model", seconds=round(time.time() - t0, 2))
        return entry
    if not one and not two:
        return {**entry, "answer": A.NO_MODEL, "model": None, "citations": [], "sources": [], "error": "no_model", "seconds": round(time.time() - t0, 2)}
    text = markdown(rep)
    cited = set(re.findall(r"\[([SD]\d+)\]", text))          # [D1]: our own figures from the SEC data get a button like any other source
    srcs = [{"tag": "D1", "company": f["name"], "year": f"FY{f['rows'][0]['year']}-FY{f['last']}", "section": "SEC-checked figures, computed in Python", "pages": [], "type": "structured", "text": "\n".join([f"- {MP.effects(r)}" for r in reversed(f["rows"]) if MP.effects(r)] + [facts])}] + years + rest + more
    entry.update(answer=text, report=rep, stayed_english=left, model=used2 or used, cached=c1 and c2 and c3, removed=check.gone, sources=srcs, seconds=round(time.time() - t0, 2),
                 citations=[{"tag": s["tag"], "company": s["company"], "year": s["year"], "type": s["type"], "page": A.page_str(s["pages"]), "section": s["section"]} for s in srcs if s["tag"] in cited])
    return entry


def markdown(r):
    """The same report as text, for the present web app and for the tests."""
    w = report_page.WORDS[r["urdu"]]
    items = lambda xs: "\n".join(f"- **{x['title']}:** {x['text']}" for x in xs)
    table = "\n".join([f"| {w['year']} | {w['sales']} | {w['profit']} | {w['cash']} |", "|---|---|---|---|"]
                      + [f"| {y['year']} | {money(y['revenue'])} | {money(y['net_income'])} | {money(y['fcf']) if y['fcf'] is not None else 'n/a'} |" for y in r["years"]])
    out = [(None, f"**{r['headline']}**" if r["headline"] else ""), (None, r["lead"]), (None, r["summary"]), (w["does"], f"{r['business']}\n{items(r['parts'])}".strip()),
           (w["numbers"], f"{r['numbers']}\n\n{table}"), (w["years"], "\n".join(f"- **{y['year']}: {y['title']}.** {y['text']}" for y in r["years"])),
           (w["good"], items(r["strengths"])), (w["bad"], items(r["risks"])), (f"{w['view']}: {r['view_title']}", f"{r['view']} {r['change']}".strip())]
    return "\n\n".join((f"## {h}\n" if h else "") + t for h, t in out if t)


# ---------- the command line ----------

def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["facts", "ask"])
    ap.add_argument("words", nargs="+")
    a = ap.parse_args()
    agent = AG.Agent(str(HERE / "facts.db"))
    if a.cmd == "facts":
        for name in a.words:
            plan = Q.rules_plan(f"How is {name} doing?")
            f = figures(agent, plan.companies[0]) if plan.companies else None
            if not f:
                print(f"No figures for {name}")
                continue
            srcs = year_sources(f)
            big = sorted((x for x in AY.own_figures(agent.db, f["company"], f["last"]) if re.search(r"Gain|Impairment|Restructuring|Settlement", x["concept"]) and x["now"]
                          and abs(x["now"]) >= 0.05 * f["rows"][-1]["revenue"] * abs(f["rows"][-1]["margin"])), key=lambda x: -abs(x["now"]))[:6]
            print(prompt_facts(f) + f"\nlarge single items of FY{f['last']} in the SEC data: " + (", ".join(f"{x['concept']} {money(x['now'])}" for x in big) or "none") + "\nreasons in the library: " + ", ".join(f"FY{r['year']} {sum(s['year'] == r['year'] for s in srcs)}" for r in f["rows"]) + "\n")
        return
    A.load_env()
    client = A.make_client()
    chain, retr, cache = writers(client) or A.build_chain(client), R.Retriever(str(HERE / "vector_store")), A.Cache(str(HERE / "answer_cache.json"))
    OUT.mkdir(parents=True, exist_ok=True)
    for q in a.words:
        e = answer(q, retr, client, chain, cache, agent)
        if e is None or e.get("error"):
            print(f"{q}\n  -> {'not a question about one company as a whole' if e is None else e['answer']}")
            continue
        path = OUT / f"{re.sub(r'[^A-Za-z0-9]+', '_', e['report']['name']).strip('_')}.html"
        path.with_suffix(".json").write_text(json.dumps(e, ensure_ascii=False, indent=1), encoding="utf-8")
        path.write_text(report_page.page(e), encoding="utf-8")
        print(f"{e['report']['name']}: {len(e['answer'].split())} words, {len(e['citations'])} sources, {len(e['removed'])} sentences taken out, {e['seconds']} s, {e['model']} -> {path}")
        for x in e["removed"]:
            print(f"    TAKEN OUT: {x[:230]}")
        webbrowser.open(path.as_uri())


if __name__ == "__main__":
    main()
