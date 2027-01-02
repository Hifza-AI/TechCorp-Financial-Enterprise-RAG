"""
report_page.py  -  the reports of company_report.py and reports.py as one web page (web/report.css, web/report.js). The page holds its font, style, script and data,
so the file opens anywhere. Each sector has its own sign; it is a drawing of our own, never a company's logo.
"""
import base64
import csv
import json
import math
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEB = HERE / "web"

WORDS = {
    False: {"year": "Year", "sales": "Sales", "profit": "Net income", "cash": "Free cash flow", "summary": "Summary", "does": "What the company does", "numbers": "The numbers", "years": "What happened each year",
            "steps_title": "How the {year} profit came about", "steps_text": "From last year's net income to this year's. Blue added to the profit, red took from it, yellow comes only once.", "sector": "Its place in the sector",
            "good": "Strengths", "bad": "Risks", "view": "Our view", "change": "What would change this view", "basis": "Based on the company's own annual reports, checked against SEC data.", "all_sources": "Show all sources",
            "verdict_short": {"yes": "Yes", "wait": "Wait", "no": "No"},
            "verdict": {"yes": "Yes, the figures speak for investing", "wait": "Not yet, wait for clearer signs", "no": "No, do not invest now"},
            "checks": "What the view is built on", "for": "Reasons to invest", "against": "Reasons not to", "neither": "Neither",
            "check": {"profit": "Last year it made a profit of {a}", "loss": "Last year it lost {a}", "loss_without": "Without the one-off gain of {a} last year would be a loss", "no_losses": "No loss in the last {n} years",
                      "losses": "Loss in {n} of the last {of} years", "growth": "Sales grow {a} a year; the sector median is {b}", "margin": "Net margin {a}; the sector median is {b}",
                      "cash": "After all investments {a} of cash was left last year", "cash_out": "Last year {a} more cash went out than came in", "trend": "Net margin {a} last year; {b} on average in the years before",
                      "equity": "It owes more than it owns (negative equity)", "debt": "Debts and other liabilities are {a} times the owners' money; the sector median is {b}"},
            "short": {"profit": "Profit", "loss": "Loss", "loss_without": "Profit from a sale", "no_losses": "No loss years", "losses": "Loss years", "growth": "Growth", "margin": "Margin", "cash": "Cash", "cash_out": "Cash goes out", "trend": "Trend",
                      "equity": "Negative equity", "debt": "Debt"},
            "sources": "Sources", "close": "Close", "again": "Play again", "median": "median", "mean": "average", "map_axes": ["Sales growth per year", "Net margin"],
            "canvas_of": {"area": "Sales per year", "faces": "Net margin per year, each company in its own colour", "steps": "From last year's profit to this year's", "map": "Every company: growth to the right, profit upwards. Green: top, red: lowest",
                          "strip": "Every light cluster is one company or sector; point at one to see its name", "columns": "One column of light for every company", "scales": "Green: reasons to invest. Red: reasons not to. The heavier side goes down"}, "canvas": "Net income per year", "canvas_loss": "Net income per year. Below the dotted line: a loss.",
            "place": "We cover {n} companies with complete figures in {sector}. The net margin says how much of every $100 of sales is left as profit. Here it is number {at}.",
            "one_off": "Only once: a {what} of {amount} is inside this result. Before tax the result was {pre}. Without this item it would have been about {without}.",
            "restated": "A business left the company, so the comparison uses last year's figures as the newest report shows them.",
            "t_understood": "Question understood: company analysis", "t_years": "{n} years compared", "t_sources": "{n} sources used", "t_checked": "Figures checked against SEC data",
            "steps": {"sales": "Sales", "operating costs": "Operating costs", "income tax": "Income tax", "businesses sold or split off": "Businesses sold", "interest, investments and other items": "Interest and other",
                      "costs and other items before tax": "Costs and other", "gain on selling a business or assets": "Gain on a sale, once"}, "once": {}},
    True: {"year": "Saal", "sales": "Sales", "profit": "Net income", "cash": "Free cash flow", "summary": "Khulasa", "does": "Company kya karti hai", "numbers": "Numbers", "years": "Har saal kya hua",
           "steps_title": "{year} ka munafa kaise bana", "steps_text": "Pichle saal ke net income se is saal tak. Neela hissa munafa barhata hai, laal ghatata hai, peela sirf aik dafa aata hai.", "sector": "Apne sector mein jagah",
           "good": "Taqat", "bad": "Khatre", "view": "Hamari rai", "change": "Rai kab badlegi", "basis": "Ye rai company ki apni salana reports par hai, aur figures SEC ke data se check kiye gaye hain.", "all_sources": "Sab sources dekhein",
           "verdict_short": {"yes": "Haan", "wait": "Intezar", "no": "Nahi"},
           "verdict": {"yes": "Haan, numbers invest karne ke haq mein hain", "wait": "Abhi intezar karein", "no": "Abhi invest na karein"},
           "checks": "Rai kin baaton par bani", "for": "Invest karne ki wajah", "against": "Na karne ki wajah", "neither": "Dono taraf nahi",
           "check": {"profit": "Pichle saal {a} ka munafa hua", "loss": "Pichle saal {a} ka nuqsan hua", "loss_without": "{a} ka aik dafa wala faida nikal dein to pichle saal nuqsan hota", "no_losses": "Pichle {n} saal mein koi nuqsan nahi",
                     "losses": "Pichle {of} saal mein se {n} mein nuqsan", "growth": "Sales har saal {a} barhi; sector ka median {b} hai", "margin": "Net margin {a}; sector ka median {b} hai",
                     "cash": "Pichle saal sab kharche aur investment ke baad {a} cash bacha", "cash_out": "Pichle saal {a} cash aane se zyada bahar gaya", "trend": "Pichle saal net margin {a}; us se pehle ka average {b}",
                     "equity": "Company par qarz us ke asaason se zyada hai (negative equity)", "debt": "Qarz aur zimmedariyan malikon ke paise ka {a} guna hain; sector ka median {b} guna hai"},
           "short": {"profit": "Munafa", "loss": "Nuqsan", "loss_without": "Farokht ka munafa", "no_losses": "Koi nuqsan nahi", "losses": "Nuqsan ke saal", "growth": "Growth", "margin": "Margin", "cash": "Cash", "cash_out": "Cash bahar", "trend": "Rukh",
                     "equity": "Negative equity", "debt": "Qarz"},
           "sources": "Sources", "close": "Band karein", "again": "Dobara dekhein", "median": "median", "mean": "average", "map_axes": ["Sales ki growth har saal", "Net margin"],
           "canvas_of": {"area": "Har saal ki sales", "faces": "Har saal ka net margin, har company apne rang mein", "steps": "Pichle saal ke munafe se is saal tak", "map": "Har company: dayen growth, upar munafa. Hara: top, laal: sab se neeche",
                         "strip": "Roshni ka har guccha aik company hai; naam dekhne ke liye mouse le jayen", "columns": "Roshni ka har khamba aik company hai", "scales": "Hara: invest karne ki wajah. Laal: na karne ki wajah. Jis taraf zyada wazan, wo palra neeche"}, "canvas": "Har saal ka net income", "canvas_loss": "Har saal ka net income. Nuqton wali line ke neeche nuqsan.",
           "place": "{sector} mein hamare paas {n} companies ke poore numbers hain. Net margin batata hai ke har $100 ki sale par kitna munafa bacha. Is mein ye company number {at} par hai.",
           "one_off": "Sirf aik dafa: is nateeje mein {what} shamil hai, {amount}. Tax se pehle ka nateeja {pre} tha. Is ke baghair wo taqreeban {without} hota.",
           "restated": "Karobar ka aik hissa company se alag hua, is liye muqabla pichle saal ke un numbers se hai jo nayi report dikhati hai.",
           "t_understood": "Sawal samjha: company analysis", "t_years": "{n} saal ka muqabla", "t_sources": "{n} sources istemal hue", "t_checked": "Numbers SEC data se milaye",
           "steps": {"sales": "Sales", "operating costs": "Operating lagat", "income tax": "Income tax", "businesses sold or split off": "Becha hua karobar", "interest, investments and other items": "Interest aur doosra",
                     "costs and other items before tax": "Lagat aur doosra", "gain on selling a business or assets": "Farokht ka faida, aik dafa"},
           "once": {"gain on selling a business or assets": "karobar ya asaase bechne ka faida", "loss on selling a business or assets": "karobar ya asaase bechne ka nuqsan", "write-down of goodwill": "goodwill ki qeemat mein kami", "write-down of assets": "asaason ki qeemat mein kami",
                    "restructuring cost": "company ki dobara tanzeem ka kharcha", "legal settlement": "qanooni tasfiye ka kharcha"}}}


# words of the reports of reports.py
TEXT = {
    False: {"short": "The short answer", "who": "Who they are", "side": "Side by side", "side_note": "The better figure of each row is green.", "points": "Who is ahead, and why", "turning": "Where they parted", "negative": "negative equity",
            "causes": "The causes, the biggest first", "once": "What comes once, what stays", "around": "The years up to {year}", "meaning": "What it means", "watch": "What to watch", "map": "Growth and profit of every company",
            "map_text": "Further right: sales grow faster. Higher up: more of every $100 of sales stays as profit. The dotted lines are the medians, so the top right corner is the strongest place.",
            "top": "The top {n}", "low": "The lowest {n}", "losers": "Who loses money", "smallest": "Nobody had a loss: the smallest profits", "winners": "For contrast: the biggest profits", "ranked": "Ranked by {how}.",
            "average": "What is normal here", "average_text": "The median is the company in the middle: half are above it, half below. The average moves when one company is far away from the others.",
            "everyone": "All {n} companies", "missing": "Left out, no complete recent figures: {names}.", "for_you": "What it means for an investor", "company": "Company", "n_companies": "{n} companies", "all": "All {n} companies", "ten": "All sectors",
            "both": "Both sides of the scales", "line": "Everyone side by side", "reasons": "Why they stand there", "reason_one": "Why it stands there", "all_sectors": "All sectors in one table", "by_sector": "Sector by sector, and why", "one_each": "Each sector with the company that is ahead in it. One company is an example, not the whole sector.", "figures": "The figures", "record": "The last five years", "rule": "The view follows a fixed rule: a loss, or a profit that exists only through a one-off gain, always means no; otherwise the points of both sides are counted.",
            "t_years": "{n} years compared", "t_why": "{a} compared with {b}", "t_companies": "{n} companies compared", "t_checks": "{n} checks on the figures", "t_understood": "Question understood: {kind}",
            "kinds": {"compare": "comparison", "why": "reasons", "sector": "ranking", "measure": "average and place", "invest": "invest or not"},
            "measure": {"growth": "Sales growth per year", "last": "Sales growth, last year", "margin": "Net margin", "operating": "Operating margin", "cash_share": "Free cash flow, share of sales", "debt": "Liabilities/equity", "sales_size": "Sales", "profit_size": "Net income"},
            "focus": {"invest": "our view: the points for investing against those that speak against it", "loss": "net income, the biggest loss first", "profit": "how much net income rose in the last year, measured against sales", "last": "sales growth in the latest year",
                      "growth": "sales growth per year over five years", "score": "growth, net margin and financial strength together"},
            "heads": {}},
    True: {"short": "Mukhtasar jawab", "who": "Ye kaun si companies hain", "side": "Aamne samne", "side_note": "Har line mein behtar number hara hai.", "points": "Kaun aage hai, aur kyun", "turning": "Raaste kahan alag hue", "negative": "negative equity",
           "causes": "Wajuhat, sab se bari pehle", "once": "Kya aik dafa tha, kya rahega", "around": "{year} tak ke saal", "meaning": "Is ka matlab", "watch": "Kis cheez par nazar rakhein", "map": "Har company ki growth aur munafa",
           "map_text": "Jitna dayen taraf, sales utni tez barh rahi hain. Jitna upar, har $100 ki sale mein se utna zyada munafa bachta hai. Nuqton wali lines median hain, is liye upar dayan kona sab se mazboot jagah hai.",
           "top": "Top {n}", "low": "Sab se neeche ki {n}", "losers": "Kis ko nuqsan ho raha hai", "smallest": "Nuqsan kisi ko nahi: sab se kam munafa", "winners": "Muqable ke liye: sab se zyada munafa", "ranked": "Tarteeb ki bunyad: {how}.",
           "average": "Yahan aam taur par kya hota hai", "average_text": "Median beech wali company hai: aadhi us se upar, aadhi neeche. Average aik bohat door khari company ki wajah se bhi hil jata hai.",
           "everyone": "Sab {n} companies", "missing": "Ye shamil nahi, taaza numbers poore nahi: {names}.", "for_you": "Invest karne wale ke liye matlab", "company": "Company", "n_companies": "{n} companies", "all": "Sab {n} companies", "ten": "Sab sectors",
           "both": "Tarazu ke dono palre", "line": "Sab aik sath", "reasons": "Ye wahan kyun hain", "reason_one": "Ye wahan kyun hai", "all_sectors": "Sab sectors aik table mein", "by_sector": "Har sector, aur wajah", "one_each": "Har sector ke sath us ki sab se aage wali company. Aik company misal hai, poora sector nahi.", "figures": "Numbers", "record": "Pichle paanch saal", "rule": "Rai aik tay shuda usool se nikalti hai: nuqsan ho, ya munafa sirf aik dafa ke faide se bana ho, to jawab hamesha nahi hai. Warna dono taraf ke points gine jate hain.",
           "t_years": "{n} saal ka muqabla", "t_why": "{a} ka {b} se muqabla", "t_companies": "{n} companies ka muqabla", "t_checks": "Numbers par {n} sawal", "t_understood": "Sawal samjha: {kind}",
           "kinds": {"compare": "muqabla", "why": "wajah", "sector": "ranking", "measure": "average aur jagah", "invest": "invest ya nahi"},
           "measure": {"growth": "Sales ki growth, har saal", "last": "Sales ki growth, pichla saal", "margin": "Net margin", "operating": "Operating margin", "cash_share": "Free cash flow, sales ka hissa", "debt": "Qarz/equity", "sales_size": "Sales", "profit_size": "Net income (munafa)"},
           "focus": {"invest": "hamari rai, yani invest ke haq aur khilaf ke points", "loss": "net income, sab se bara nuqsan pehle", "profit": "pichle saal munafa kitna barha, sales ke hisab se", "last": "pichle saal sales ki growth",
                     "growth": "paanch saal mein sales ki salana growth", "score": "growth, net margin aur maali mazbooti mila kar"},
           "heads": {"Measure": "Paimana", "Sector average": "Sector ka average", "Sector median": "Sector ka median", "Against the median": "Median se farq", "Place": "Number", "Year": "Saal", "Growth per year": "Growth har saal", "Growth last year": "Growth pichla saal",
                     "All together, last year": "Sab mila kar, pichla saal", "Ahead": "Sab se aage", "Behind": "Sab se peeche", "Years with a fall": "Girawat ke saal", "Swing": "Utaar charhao", "Swing of growth": "Utaar charhao",
                     "Yearly growth, oldest first": "Har saal ki growth, purana pehle"}}}


def one_off_text(o, words):
    import company_report as C
    return words["one_off"].format(what=words["once"].get(o["what"], o["what"]), amount=C.money(abs(o["amount"])), pre=shown_result(o["before_tax"], words), without=shown_result(o["without"], words))


def shown_result(v, words):
    import why as W
    return W.money(v) if v >= 0 else f"{W.money(-v)} ka nuqsan" if words is WORDS[True] else f"a loss of {W.money(-v)}"


def check_short(key, words):
    """One or two words for a weight on the scales."""
    return words["short"][key]


def check_text(check, words):
    """One check of company_report.weigh as a sentence."""
    import why as W
    key, _, v = check
    show = {k: str(x) if k in ("n", "of") else W.money(x) if key in ("profit", "loss", "loss_without", "cash", "cash_out") else f"{x:.1f}" if key == "debt" else f"{100 * x:.1f}%" for k, x in v.items()}
    return words["check"][key].format(**show)


def _gear():
    pts = []
    for i in range(48):
        r, a = (43 if i % 6 < 3 else 33), 2 * math.pi * i / 48
        pts.append(f"{120 + r * math.cos(a):.1f} {43 + r * math.sin(a):.1f}")
    return "M" + "L".join(pts) + "zM106 43a14 14 0 1 0 28 0a14 14 0 1 0-28 0z"


PLANE = ("M14 38L2 6h18l30 28zM22 41L4 55h12l30-10zM8 44c0-8 12-11 32-11h150c22 0 40 5 46 11-6 7-22 9-40 9H44C24 53 10 50 8 44zM98 46L66 80h17l60-32zM103 56h20c8 0 8 11 0 11h-20c-8 0-8-11 0-11z", "nonzero")
TRAIN = ("M16 14h150c34 0 54 26 58 48H16zM34 24h26v16H34zM72 24h26v16H72zM110 24h26v16h-26zM150 24h14c14 0 24 8 30 16h-44zM10 68h220v5H10z", "evenodd")
TRUCK = ("M14 10h134v52H14zM154 26h32l26 20v16h-58zM162 32h20l14 12h-34zM34 72a11 11 0 1 0 22 0a11 11 0 1 0-22 0zM62 72a11 11 0 1 0 22 0a11 11 0 1 0-22 0zM172 72a11 11 0 1 0 22 0a11 11 0 1 0-22 0z", "evenodd")
CHIP = ("M70 0h100v84H70zM88 16h64v52H88zM100 26h40v32h-40z" + "".join(f"M44 {8 + 15 * i}h22v5H44zM174 {8 + 15 * i}h22v5h-22z" for i in range(5)), "evenodd")
BOLT = ("M136 0L84 48h28l-12 38 56-52h-30z", "nonzero")
SIGNS = {"Aerospace & Defense": PLANE, "Technology": CHIP, "Transportation": TRUCK, "Industrials": (_gear(), "evenodd"),
         "Energy": ("M120 0c22 30 36 42 36 58a36 28 0 0 1-72 0c0-16 14-28 36-58zM100 58c0 10 8 16 18 17v-5c-7-1-12-5-12-12z", "evenodd"),
         "Restaurants": ("M50 62a70 46 0 0 1 140 0zM34 67h172v9H34zM112 10a8 7 0 1 0 16 0a8 7 0 1 0-16 0z", "nonzero"),
         "Retail & E-commerce": ("M82 26h76l10 60H72zM98 26c0-34 44-34 44 0h-8c0-23-28-23-28 0z", "nonzero"),
         "Consumer Goods": ("M108 0h24v20c0 8 16 12 16 28v32c0 4-3 6-6 6H98c-3 0-6-2-6-6V48c0-16 16-20 16-28zM98 54h44v16H98z", "evenodd"),
         "Media & Entertainment": ("M40 2h160v68H40zM104 20v32l32-16zM88 76h64v8H88z", "evenodd"),
         "Payments & Fintech": ("M46 6h148c6 0 10 4 10 10v54c0 6-4 10-10 10H46c-6 0-10-4-10-10V16c0-6 4-10 10-10zM36 22h168v13H36zM52 54h44v10H52z", "evenodd")}
OWN = {**dict.fromkeys(("Delta Air Lines", "United Airlines", "Southwest"), PLANE), **dict.fromkeys(("CSX", "Norfolk Southern", "Union Pacific"), TRAIN),
       **dict.fromkeys(("Duke Energy", "NextEra Energy"), BOLT)}


def sign(company, sector):
    return OWN.get(company) or SIGNS.get(sector) or CHIP


def ticker(company):
    try:
        with open(HERE / "sectors.csv", newline="", encoding="utf-8") as f:
            return next((r["ticker"] for r in csv.DictReader(f) if r["company"] == company), "")
    except OSError:
        return ""


GENERAL = ("M20 52h34v32H20zM66 34h34v50H66zM112 44h34v40h-34zM158 14h34v70h-34z", "nonzero")


def as_text(r, words):
    """The blocks of a report as Markdown: for the present web app, the count of cited sources and the tests."""
    bar = lambda xs: "| " + " | ".join(map(str, xs)) + " |"
    points = lambda xs: "\n".join(f"- **{x['title']}:** {x['text']}" for x in xs)
    out = [f"**{r['headline']}**" if r["headline"] else ""]
    for b in r["blocks"]:
        k, part = b["type"], []
        if k in ("text", "view"):
            part = [b.get("lead")] + (b.get("text") or [] if k == "text" else [points(b.get("items") or []), b.get("change")])
        elif k in ("items", "cards", "ranked"):
            part = [points(b["items"])]
        elif k == "two":
            part = [f"*{cap}*\n" + "\n".join([f"- {x}" for s, x in b["checks"] if s == side] + [points(xs)]) for cap, xs, side in ((*b["left"], 1), (*b["right"], -1))]
        elif k == "faces":
            part = [f"**{y['year']}**\n" + "\n".join(f"- **{n}, {s['title']}:** {s['text']}" for n, s in zip(b["names"], y["sides"]) if s) for y in b["years"]]
        elif k in ("table", "pair"):
            t = b if k == "table" else b["table"]
            part = ["\n".join([bar(t["head"]), "|" + "---|" * len(t["head"])] + [bar(c["t"] for c in row) for row in t["rows"]])]
        elif k == "scales":
            part = ["\n".join(f"- {'+' if s > 0 else '-' if s < 0 else '='} {x}" for s, x in side["checks"]) for side in b["sides"]]
        elif k == "steps":
            part = [b["once"], b["note"]]
        elif k == "cols":
            part = [b.get("text")]
        elif k == "strip":
            part = [b.get("said")]
        part = [x for x in part if x]
        if part:
            out.append(f"## {b['title']}\n" + "\n\n".join(part))
    return "\n\n".join(x for x in out if x)


def own_figures_text(text):
    """The lines behind [D1] for a reader: what moved the net income, year by year, before all other figures."""
    lines = [x.strip().removeprefix("- ") for x in text.split("\n") if x.strip()]
    moved = [re.sub(r"^(FY\d{4}), what moved net income against the year before: ", r"\1: ", x).replace("MAIN REASON", "Main reason") for x in lines if "what moved net income" in x]
    return "\n\n".join((["What moved the net income against the year before"] + moved if moved else []) + [x for x in lines if "what moved net income" not in x])[:4500]


def data_of(entry):
    """What the script of the page needs: the report, the cited sources and the words of its language."""
    r, cited = entry["report"], {c["tag"] for c in entry["citations"]}
    words = WORDS[r["urdu"]]
    path, rule = GENERAL if "kind" in r and not r["sector"] else sign(r["company"], r["sector"])
    srcs = {}
    for s in entry["sources"]:
        if s["tag"] in cited and s["tag"].startswith("D"):   # our own figures: a button of their own, so a reader sees where a sentence without a passage comes from
            srcs[s["tag"]] = {"label": "SEC figures", "head": "From the figures that the company filed with the SEC", "text": own_figures_text(str(s["text"]))}
        elif s["tag"] in cited:
            page = ", ".join(map(str, s.get("pages") or []))
            srcs[s["tag"]] = {"label": f"{s['year']}, p. {page}" if page else str(s["year"]), "head": f"{s['company']} 10-K {s['year']}" + (f", page {page}" if page else ""), "text": str(s["text"])[:1600]}
    if "kind" in r:
        t = TEXT[r["urdu"]]
        steps = [r["trail"], words["t_sources"].format(n=len(srcs)), words["t_checked"]]
        r = {**r, "trail": [t["t_understood"].format(kind=t["kinds"][r["kind"]])] + steps, "t": {k: t[k] for k in ("watch",)}}
        for s in r["hero"].get("sides", []):
            s["sign"], s["sign_rule"] = sign(s["company"], s["sector"])
    return {**r, "words": words, "sources": srcs, "sign": path, "sign_rule": rule, "ticker": ticker(r["company"])}


def page(entry):
    return page_of(data_of(entry))


def page_of(r):
    data = json.dumps(r, ensure_ascii=False).replace("</", "<\\/")
    font = base64.b64encode((WEB / "geist.woff2").read_bytes()).decode()
    css, js = ((WEB / n).read_text(encoding="utf-8") for n in ("report.css", "report.js"))
    return f"""<!DOCTYPE html>
<html lang="{'ur-Latn' if r['urdu'] else 'en'}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{r['name'].replace('<', '')}, TechCorp</title>
<style>@font-face{{font-family:Geist;font-weight:100 900;src:url(data:font/woff2;base64,{font}) format('woff2')}}
{css}</style></head><body>
<div class="tape" aria-hidden="true"><div id="tape"></div></div>
<header class="top"><canvas id="sky" role="img"></canvas><div class="say"><div class="brand"><svg viewBox="0 0 32 32" aria-hidden="true"><path d="M4 24L12 14l6 5L28 6" fill="none" stroke="#3ff0b0" stroke-width="2.6"/><g fill="#7fdcff"><circle cx="4" cy="24" r="3.2"/><circle cx="12" cy="14" r="3.2"/><circle cx="18" cy="19" r="3.2"/><circle cx="28" cy="6" r="3.2"/></g></svg>TechCorp</div><div id="head"></div><button class="again" id="again"></button><span id="what"></span></div></header>
<div class="jump"><div class="in" id="jump"></div></div><main class="page"><div class="in" id="page"></div></main>
<aside id="pane"><header><h2 id="pt"></h2><button id="px"></button></header><div id="ps"></div></aside>
<script type="application/json" id="data">{data}</script>
<script>{js}</script></body></html>
"""
