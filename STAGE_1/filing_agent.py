"""
filing_agent.py  -  the agents: they decide for themselves what a question needs, look it up, read it, write the answer, and it is checked.

The tools of agent.py and reports.py are a workflow: the question picks one of them, and its steps are fixed. An open question ("What happened to Amazon in 2022?") went to the
retriever once, with the words of the user, and five passages had to do: four risk factors, and not a word of the loss (2 Jan 2027). Here four agents share the work:

  1. the researcher  reads the question, writes a plan (what is asked, what is needed) and chooses the tools one by one, until the plan is covered
  2. the reader      reads every passage in full and takes out ALL points that matter for the question, each with its tag; the researcher goes on from these points
  3. the writer      writes from the plan, the SEC figures and the points: the direct answer first, then everything else that matters
  4. the checker     reads the answer beside its passages, sentence by sentence: an income told as an expense, a cause that the passage does not give
  5. Python          lets nobody write before the SEC figures of the question are there and the main reason was looked up (the first version answered "What happened to Amazon in 2022?"
                     after one search, without the loss of $2.72 billion, and nobody noticed); then it holds every figure and every cause against the evidence, and looks whether the main reason and the important points are in the answer; faults go back to the writer

    figures(company, years)          SEC figures, and what moved the net income of each year (main_points.py)
    search(query, company, year)     passages of the 10-K filings (the retriever); the researcher writes the query and asks again with better words
    reasons(company, year, about)    management's own sentences on why sales, costs, tax or other items moved (reasons.py)
    rank(sector, by)                 a sector ranked by growth, margin, cash or debt (sector_math.py)

No agent computes a figure. A wrong sentence is written once more with its passages at hand; what is still wrong then is taken out.

    python STAGE_1/filing_agent.py "What happened to Amazon in 2022?"              shows every step
    python STAGE_1/filing_agent.py --compare "What happened to Amazon in 2022?"    the same beside the answer without the agents
    python STAGE_1/filing_agent.py --compare --file questions.txt --out agent_test.json --budget 0.50      many questions; goes on where it stopped
"""
import argparse
import concurrent.futures as cf
import difflib
import json
import os
import re
import sys
import time
from pathlib import Path

import answer as A
import company_report as C
import main_points as MP
import query_understanding as Q
import report_page
import reports as RP
import retriever as R
import sector_math as X
import sectors as S
import why as W

HERE = Path(__file__).resolve().parent
STEPS, SHOWN = 12, 4500                                     # calls of tools, characters of a passage that the reader gets
AMOUNT = re.compile(r"\$\s?\(?(\d[\d,]*(?:\.\d+)?)\)?\s?(million|billion)", re.I)
# only a question on one figure or one name gets a short answer ("What risks does Nvidia talk about?" got four sentences, 2 Jan 2027)
ONE_FACT = re.compile(r"\bhow (?:much|many|high|large|big)\b|\bwhat (?:was|were|is|are)\b.*\b(?:sales|revenues?|income|profit|cash|debt|margin|dividends?|employees|ceo)\b|\bwhich year\b|\bwhen did\b|\bwho is\b|\bkitn[aie]\b|\bkis saal\b|\bkab\b", re.I)
DAILY_WHY = re.compile(r"\b(?:operating (?:income|loss|earnings|expenses|costs)|(?:loss|earnings)(?:es)? from operations|charges?|costs?)\b[^.]{0,200}\b(?:due|driven|reflect\w*|primarily|because|result of)\b", re.I)
CHARGE = re.compile(r"\b(?:charges?|write-?(?:downs?|offs?)|impairments?|reach-forward|loss(?:es)? on|provisions?|settlements?|litigation|costs?)\b", re.I)
TOP = re.compile(r"\b(?:most (?:material|important|serious|significant)|biggest|greatest|gravest)\b", re.I)
BATCH, LONG, AT_ONCE, NOTES = 3, 560, 5, 26                                        # passages that the reader gets at once (of ten it called seven "nothing on the question", 2 Jan 2027), words of an answer, sentences that the checker gets at once, points for the writer
LINES = {"sales": ("revenue",), "costs": ("cost", "expense", "operating income"), "tax": ("tax",), "other": ("interest and other", "income before tax", "net income")}

MODELS = "or:openai/gpt-oss-120b,or:deepseek/deepseek-v4.1-flash-1214,groq:openai/gpt-oss-120b"          # AGENT_MODELS in .env changes it

WRITERS = "or:deepseek/deepseek-v4.1-flash-1214,or:openai/gpt-oss-120b,groq:openai/gpt-oss-120b"         # AGENT_WRITERS in .env changes it

SYSTEM = """You are the researcher of a team that answers questions about companies from their 10-K filings. You decide what to look up, with the tools; a reader reads the passages for you and
gives you their points, and a writer writes the answer from them.

HOW TO WORK
- First call the tool plan: what exactly is asked, and everything that a complete answer needs. Think of what a financial analyst would want to know that the user did not think of.
- kind "result" is a question on what happened, how a company does, or why: the plan then brings the SEC figures, and they say what mattered most. Look up the reason for exactly that, the reason for the sales, and what else of the
  year mattered: how each part of the business did (segment operating income), a large deal, a charge, job cuts, a change of strategy, debt.
- kind "other" is a question on risks, strategy, products, law suits, people: first an overview, then one search for EACH of the most important things, in the words of the filing, for its details
  (what exactly, how large, what the company does about it). A list of headings is no answer.
- A question over many years: the plan brings all years with what moved each of them. Look up the reasons for the two or three years that moved most, no more.
- A question on one fact needs one or two calls, no more.
- Write a search as the filing would say it, about ONE thing. When the points do not explain it, ask again with other words, or use another tool. Never ask the same thing twice.
- Look for what DID happen; risk factors say only what could. Use them for questions on risks, and there look above all for what has ALREADY hurt the company ("have harmed", "have limited",
  "has reduced our revenue"): that weighs more than what might happen one day.
- Ask for what this question needs, not for what you happen to know about the company. Two searches without a result on one thing: leave it and go on to the next need.
- When every need of your plan is covered, or the filings do not have it, reply with the word DONE and no tool."""

READER = """You read passages of 10-K filings for a researcher. You get the QUESTION, the NEEDS of a complete answer and numbered PASSAGES.
Take out every point that matters for the question or the needs: what happened, why, how much, what it led to. Also an important event that nobody asked for. Read each passage to its end: one
passage may hold five points, another one none. In a table of the parts of a business, say which part earned and which one lost money.
- One point is one sentence in plain words, complete without the passage, with its amounts copied exactly, with their unit (tables are in millions: "$58,158 million") and with what they belong to.
  Brackets around an amount mean a loss or a minus; "provision (benefit) for income taxes of $(3.2) billion" is a tax BENEFIT of $3.2 billion.
- What the researcher is looking for is always a point when a passage has it.
- FACTS, when they are given, say what decided the year. A passage that names what stands behind it (the company whose shares were written down, the program, the law) gives the most important
  point of all. The reasons why sales or the profit of a part of the business moved are always points.
- What a company aims for, or what usually moves a figure, is NOT something that happened in this year: leave it out.
- Never conclude that there was nothing: a passage that only points to another place ("See Note 7") says nothing, and that is no point.
- Say what the passage says and nothing more; keep the year and the part of the company that it speaks of. Leave out boilerplate, accounting rules and what only could happen (unless risks are asked).
- In a statement, a line "... expense (income), net" shows an expense as a plain number and an income in brackets; a line "... income (expense), net" the other way round. Look at the name of the line.
- weight: "high" only when the answer would be wrong or incomplete without it, at most three in all; else "medium". Goodwill, carrying values and shares outstanding are medium at most.
Reply with ONE JSON object: {"points": [{"tag": "S3", "point": "...", "weight": "high"}]}; an empty list when nothing matters."""

WRITER = """You write the answer to a question about companies, for a reader without a finance background. You get the QUESTION, the PLAN, FACTS (SEC figures, their tag is [D1]) and POINTS
from the filings with their tags. Use only these.
- In the LANGUAGE that is named, and in no other.
- FIRST the direct answer to exactly what was asked, in two or three sentences, with no heading above it. The MAIN REASON of FACTS comes first when it was asked what happened or why.
- Depth "full": then three to five short sections, each with a heading line "## ...", 300 to 450 words together, never more. Kind "result": what was behind it, how the business itself did and which of its parts
  earned or lost, what else mattered, what it means. Kind "other": one section for each main theme, the most important first, with what it is, how it hurts or helps, and what the company does about it.
  Every high point has its place. Each event and each amount is told ONCE in the whole answer. Leave out accounting details that change nothing for the reader (goodwill, carrying values, tests
  without a result, in which line something was booked). Depth "short": two to five sentences, no headings.
- Over many years: first the answer in one picture with its figures, from THE YEARS TOGETHER (in which years it fell, by how much, which way it goes now); when it fell in one or two years only, say so.
  Then the two or three years that decided it and why; not every year one by one. Why a year moved is told with the year; what a program may do one day is no reason. Its last heading
  is not "what the year means" but what the years together mean.
- When FACTS say that the question has it the wrong way round, the first sentence corrects it kindly and plainly, with the figures.
- A point "under the heading North America", or of one business, one product or one region, is told of THAT part, by its name, in the same sentence; never as a figure of the whole company.
- Percentages without the effect of currencies ("currency-neutral", "constant currency") are called that. When they go another way than FACTS, give the figure of FACTS only.
- Name the thing itself when a point names it: the company whose shares lost value, the business that was bought, the law, the strike.
- When the sales moved by 5% or more, say why.
- Everyday words, never the name of a line of the statement: not "other income (expense), net" but "its investments"; operating income = profit from the daily business; impairment = write-down;
  depreciation = the yearly wear of machines and buildings. Amounts from a thousand million on in billions.
- The last section says what the year means: what comes only once, what may last, and what the reader should watch. It repeats no amount and no event list.
- A court decision or a deal that is not final yet is told as not final.
- "added" and "took" in FACTS are the CHANGE against the year before, not the amount itself: "the daily business added $3 billion" means that it earned $3 billion more.
- Roman Urdu is the everyday Urdu of Pakistan: barhna, nuqsan, munafa, wajah, zyada, pohanchna; never badhna, nuksan, vriddhi, mukhya.
- No dashes inside a sentence. One idea in a sentence, and the next one says why or what follows. Explain a finance word in plain words the first time.
- At most one semicolon in a sentence; never a list of ten things: put together what belongs together and leave out the small ones. What is "most important" is for the filing to say, not for you.
- Every cause and every event ends with its tag, like [S3]; a figure of FACTS gets [D1]. At most two figures in a sentence, copied exactly. Compute nothing.
- "Earned less" is no loss. Where the evidence gives no reason for the main thing or the sales, say so in one sentence; otherwise no word on what the evidence lacks. No share prices, no "the sources say"."""


def tool(name, what, **fields):
    """One tool in the form that the models were trained on."""
    fields = {"why": {"type": "string", "description": "one short sentence: what you know now and what is still missing"}, **fields}
    return {"type": "function", "function": {"name": name, "description": what, "parameters": {"type": "object", "properties": fields, "required": list(fields)}}}


TEXT, YEAR = {"type": "string"}, {"type": "integer"}
TOOLS = [
    tool("plan", "Your plan, before anything else. depth: short for one fact, full for everything else.", asked=TEXT, needs={"type": "array", "items": TEXT}, kind={"type": "string", "enum": ["result", "other"]}, depth={"type": "string", "enum": ["short", "full"]}),
    tool("figures", "SEC figures of a company and, for each year, WHAT MOVED THE NET INCOME, computed in Python. An empty list of years gives all years.", company=TEXT, years={"type": "array", "items": YEAR}),
    tool("search", "Passages of a 10-K filing. The query is about one thing, in the words of the filing, for example: other income expense equity securities valuation loss.", query=TEXT, company=TEXT, year=YEAR),
    tool("reasons", "Management's own sentences on why something moved in a year. other = interest, investments, pensions.", company=TEXT, year=YEAR, about={"type": "string", "enum": list(LINES)}),
    tool("rank", "The companies of a sector in order.", sector=TEXT, by={"type": "string", "enum": list(X.MEASURES)})]


def named_rows(text):
    """A table without the rows that carry the same name several times under one heading. The index lost the names of the parts of some tables: "Operating income (loss)" stood there four
    times, for North America, International, AWS and the whole company, and the answer said that AWS lost $2.85 billion (Amazon 2022, it was North America). Who cannot know, must not guess.
    A block of rows that ends with its own total keeps its rows, with that name: "Canada (part of: Total property and equipment, net)"."""
    lines, head, rows, block, of = text.split("\n"), "", [], [], {}
    for i, line in enumerate(lines):
        if " -- " not in line:
            head, block = line.strip() or head, []
            continue
        name, values = line.split(" -- ", 1)
        rows.append((i, head, re.sub(r"\([^)]*\)|\W", "", name).lower(), values.strip()))
        if re.match(r"(?:total|consolidated)\b.*\b[a-z]{4,}", name.strip(), re.I):
            of.update(dict.fromkeys(block, name.strip()))
            block = []
        else:
            block.append(i)
    same, closer = {}, {}
    for i, h, name, values in rows:
        same.setdefault((h, name), []).append((i, values))
        closer.setdefault((h, name, of.get(i)), []).append((i, values))
    twice = lambda g: len({v for _, v in g}) > 1
    lost, named = set(), {}
    for (h, name), g in same.items():
        for i, _ in g if twice(g) else ():
            if name and of.get(i) and not twice(closer[(h, name, of[i])]):
                named[i] = of[i]
            else:
                lost.add(i)
    for i, name in of.items():                               # "Client Computing" stood once among rows that were named, and its profit was told as its sales (Intel 2023)
        if i not in lost and name in named.values():
            named[i] = name
    out = [x.replace(" -- ", f" (part of: {named[i]}) -- ", 1) if i in named else x for i, x in enumerate(lines) if i not in lost]
    return "\n".join(out) + ("\n(Rows that do not say which part of the business they belong to were left out.)" if lost else "")


# "gains (losses) of $(118) million, $19 million and $386 million in 2020, 2021 and 2022" was told as a loss of $386 million, "other operating expense (income), net: 62" as an income
SIGNS = [(re.compile(rx, re.I), plain, other) for rx, plain, other in (
    (r"\bgains? \(loss(?:es)?\)", "gain", "loss"), (r"\b(?:income|benefit) \((?:expenses?|loss(?:es)?|provision|charges?)\)", "gain", "loss"),
    (r"\b(?:expenses?|loss(?:es)?|provision|charges?) \((?:income|gains?|benefit|credits?)\)", "loss", "gain"))]
SAID = {"loss": r"loss(?:es)?|expenses?|charges?|provision|nuqsan|kharcha?", "gain": r"gains?|income|benefit|profit|faida|munafa"}


# words of a heading that names a topic, not a part of the company
TOPIC = re.compile(r"\b(?:results?|operations|operating|income|expenses?|sales|revenues?|costs?|margins?|tax(?:es)?|net|notes?|item|part|overview|introduction|summary|highlights|review|liquidity|capital|cash|consolidated|"
                   r"financial|risks?|management\w*|executive|officers|company|business|discussion|analysis|statements?|accounting|policies|estimates|charges?|impairments?|restructuring|acquisitions?|divestitures?|"
                   r"mergers?|covid\S*|pandemic|environment|trends?|outlook|strategy|legal|proceedings|segments?|debt|interest|investments?|earnings|eps|non-?gaap|shares?|stock\w*|dividends?|supplemental|reconciliation|"
                   r"information|data|computed|quantitative|markets?|human|our|developments?|factors|inventory|depreciation|amortization|ebit\w*|profits?|loss(?:es)?|pension|plans?|contracts?|report|general|employees|"
                   r"customers?|competit\w+|seasonality|regulat\w+|agreements?|subsequent|events?|fair|value|goodwill|intangible|leases?|commitments|contingencies|properties|metrics|performance|items|activities|"
                   r"assets?|balance|impacts?|assumptions|repurchases|purchases|change|total|years?|rates?|currency|litigation|settlement|millions|jpg|terms|distribution)\b", re.I)


def part_of(section):
    """The part of a company that a passage stands under ("NORTH AMERICA"), or "". Nike's digital sales "fell by 19%": in North America; "the cost of sales rose by $4.1 billion to $25.6 billion"
    at Intel: of its factories alone. Both were told of the whole company (2 Jan 2027)."""
    found = []
    for path in str(section or "").split(" | "):
        head = next((h.strip() for h in reversed(path.split(" > ")) if not re.search(r"\bcompared (?:to|with)\b|\bvs\b|\bversus\b|^(?:fiscal |year )?(?:20\d\d\W*)+$", h, re.I)), "")
        found.append("" if TOPIC.search(head) or len(head) > 60 or not re.search(r"[A-Za-z]{3}", head) else head)
    return found[0] if found and all(found) else ""


def our_years(text, company, year):
    """The fiscal years of a point in our names, for a company that calls our FY2024 "2023". "Interest rose by $115.5 million in 2023" and "in FY2024" stood in one answer as two things (Dollar General, 2 Jan 2027)."""
    if company not in A.fiscal_naming_info()[0] or not str(year).isdigit():
        return text
    return re.sub(r"(\b(?:in|for|of|from|to|than|and|with|versus|vs\.?|during|over|since|was|,)\s+)(?:fiscal (?:year )?)?(20\d\d)\b(?!\s*(?:Plan|Notes?|Program))", lambda m: f"{m[1]}FY{int(m[2]) + 1}" if not re.search(
        r"(?:Jan|Febr|March|April|May|June|July|Aug|Sept|Octo|Nov|Dec)\w*\.?\s+(?:\d{1,2}\s*)?$", text[:m.start() + 1]) and int(m[2]) < int(year) else m[0], text)


def told_year(s):
    """Our name of the year that a passage is about when that is NOT the year of its filing, else None. The filing of 2023 compares 2022 with 2021 as well, and "$7.41 billion more, to
    $7.29 billion" was told as Disney's parks of 2023 (2 Jan 2027)."""
    if not str(s.get("year")).isdigit():
        return None
    shift = int(s.get("company_key") in A.fiscal_naming_info()[0])
    own, text, section = int(s["year"]) - shift, re.sub(r"data for [^\n]*? 20\d\d:", "", str(s["text"])), str(s.get("section") or "")
    two = re.findall(r"\b(20\d\d)\s*(?:vs\.?|versus|compared (?:to|with))\s*(?:fiscal )?(20\d\d)", section)
    found = [int(two[-1][0])] if two else [int(y) for m in re.findall(r"Columns: ([^\n]*)", text) for y in re.findall(r"\b20\d\d\b", m)]
    return max(found) + shift if found and max(found) < own and (two or str(own) not in text) else None


def could_be(s):
    """Does a passage speak mostly of what could happen? "Production timing delays raised its costs in 2023" came from a risk factor of Intel (2 Jan 2027)."""
    return len(re.findall(r"\b(?:may|could|can|might)\b", s["text"])) >= 6


def real_tax(line, r):
    """The line on what moved a year, with the tax bill itself beside its change: "the tax bill became $4.99 billion" was said of Disney 2026, and that was the change (2 Jan 2027)."""
    p = next((p for p in r.get("parts") or [] if p[0] == MP.TAX and None not in p[1:3]), None)
    say = lambda v: f"a tax bill of {C.money(v)}" if v >= 0 else f"a tax benefit of {C.money(-v)}"
    return re.sub(r"income tax (added|took) (\$[\d.,]+ \w+)", lambda m: f"income tax {m[1]} {m[2]} compared with the year before ({say(p[2])} after {say(p[1])})", line, count=1) if p else line


def signs(text):
    """{amount in dollars: {"gain", "loss"}} of the lines with two names, where only the brackets say which one is meant."""
    out = {}
    for q in re.split(r"(?<=[a-z%)\d]\.)\s+(?=[A-Z])|\n", text):
        row = " -- " in q
        for rx, plain, other in SIGNS:
            m = rx.search(q.split(" -- ")[0] if row else q)
            if m:
                found = re.findall(r"20\d\d[^:,]*: (\()?\$?\s?([\d,.]*\d)", q.split(" -- ", 1)[1]) if row else re.findall(r"\$\s?(\()?([\d,.]*\d)\)?\s?(?:million|billion)", q[m.end():])
                units = ["million"] * len(found) if row else re.findall(r"\$\s?\(?[\d,.]*\d\)?\s?(million|billion)", q[m.end():])
                for (minus, n), unit in zip(found, units):
                    out.setdefault(round(float(n.replace(",", "")) * (1e9 if unit == "billion" else 1e6)), set()).add(other if minus else plain)
                break
    return out


def wrong_sign(sentence, given):
    """"a loss of $386 million" when the passage gives a gain of $386 million, else ""."""
    for m in re.finditer(r"\$\s?([\d,.]*\d) (million|billion)", sentence):
        v = float(m[1].replace(",", "")) * (1e9 if m[2].lower() == "billion" else 1e6)
        ways = set().union(*[w for a, w in given.items() if a and abs(a - v) <= 0.006 * a] or [set()])
        if len(ways) != 1:
            continue
        way = next(iter(ways))
        rx = SAID["loss" if way == "gain" else "gain"]
        if re.search(rf"\b(?:{rx})(?: (?:of|was|were|reached|totaled|came to|about|approximately|roughly|a|ka|ki|ke))* $", sentence[:m.start()], re.I) or re.match(rf" (?:ka |ki )?(?:{rx})\b", sentence[m.end():], re.I):
            return f"its passage gives a {way} of ${m[1]} {m[2]} (there only the brackets tell a loss from a gain)"
    return ""


HANGS = re.compile(C.HANGS.pattern + r"|(?:Within|Among|Of|Beyond|Besides|In) (?:those|these|this|that|them)\b|(?:In ke|Is ke|In mein) ")

REPAIR = """You correct single sentences of a finished answer. For each number you get the sentence, what is wrong with it, and passages of the filing. Write the sentence once more so that it says
only what a passage says, in the same language and everyday words, with the tag of THAT passage at its end. It must still fit between its neighbours. Compute nothing. When no passage gives
anything to say, give "": never a definition, a rule of accounting or something general in the place of an event, and never the same sentence twice. Never "our" or "we": the company is spoken of by its name. Reply with ONE JSON object: {"1": "the new sentence [S3]."}"""


class Talk:
    """The models of the agent, one after the other: the next one steps in when one is down or answers with nothing."""

    def __init__(self, client, names=None):
        where = {"or": (getattr(client, "openrouter_key", None), A.OPENROUTER_URL), "groq": (client.groq_key, A.GROQ_URL)}
        names = [x.strip() for x in (names or MODELS).split(",")]
        self.errors = []
        self.models = [(where[n.split(":", 1)[0]], n.split(":", 1)[1]) for n in names if where.get(n.split(":", 1)[0], (None,))[0]]
        if not self.models:
            raise SystemExit("No key for the agent: OPENROUTER_API_KEY or GROQ_API_KEY in .env.")

    def name(self):
        return self.models[0][1] if self.models else None

    def next(self):
        self.models = self.models[1:]

    def __call__(self, messages, tools, choice="auto", budget=6000):
        while self.models:
            (key, base), model = self.models[0]
            for pause in (3, 8, None):
                try:
                    return A.call_tools(key, model, messages, tools, base, budget, timeout=90, choice=choice)
                except A.Busy as b:
                    if pause is None:
                        self.errors.append(f"{model}: busy or too slow")
                        break
                    time.sleep(min(pause, b.args[1]))
                except A.NetworkDown:                        # a minute without internet must not cost the work of four agents
                    if pause is None:
                        raise
                    time.sleep(5 * pause)
                except (A.DailyQuota, LookupError, RuntimeError) as e:
                    self.errors.append(f"{model}: {type(e).__name__} {str(e)[:160]}")
                    break
            self.next()
        return None


class FilingAgent:
    def __init__(self, retriever, talk, agent, reader=None, writer=None, checker=None, log=lambda m: None):
        """`talk`, `reader`, `writer`, `checker`: messages and tools -> the next message of a model (Talk)."""
        self.checker, self.looking, self.bad, self.trouble = checker, "", {}, []
        self.retriever, self.talk, self.agent, self.reader, self.writer, self.log = retriever, talk, agent, reader or talk, writer or talk, log
        self.aliases = Q.company_aliases()

    # ---------- the tools: each gives a text that the agent reads ----------

    def company(self, name):
        found = Q.find_companies(str(name or ""), self.aliases)
        return found[0] if found else None

    def figures(self, company=None, years=(), **_):
        c = self.company(company)
        f = self.known.get(c) or (C.figures(self.agent, c, 10) if c else None)
        if not f:
            return f"No figures for {company!r}."
        self.known[c] = f
        want = {int(y) for y in (years if isinstance(years, list) else [years]) if str(y).isdigit()}
        rows = [r for r in f["rows"] if not want or r["year"] in want]
        if not rows:
            return f"{f['name']} has figures for FY{f['rows'][0]['year']} to FY{f['last']} only."
        out, mine = [], ""
        for r in rows:
            step = MP.sales_step(r)
            ops = f", operating income {C.result(r['operating_income'])}" if r.get("operating_income") is not None else ""
            line = f"{f['name']} FY{r['year']}: sales {C.money(r['revenue'])}" + (f" ({100 * step:+.0f}%)" if step else "") + f", net income {C.result(r['net_income'])}"
            line += (f" after {C.result(r['old']['net_income'])} the year before" if (r.get("old") or {}).get("net_income") is not None else "") + ops
            line += f", free cash flow {C.money(r['fcf'])}" if r.get("fcf") is not None else ""
            out += [line] + ([real_tax(MP.effects(r), r)] if MP.effects(r) else [])
            self.years.add((c, r["year"]))
        if len(rows) > 3 and self.many_years():
            out.append(self.path(f["name"], rows))
        self.facts += [x for x in out if x not in self.facts]
        if len(rows) > 2 and self.planned["depth"] == "full" and self.many_years():          # the line through many years: the two that moved most
            steps = [MP.sales_step(r) for r in rows if (r.get("old") or {}).get("revenue")]
            usual = sorted(steps)[len(steps) // 2] if steps else 0
            moved = lambda r: 0 if not r.get("parts") or (r.get("old") or {}).get("net_income") is None else abs(MP.sales_step(r) - usual) if self.understood().metrics == ["revenue"] else abs(r["net_income"] - r["old"]["net_income"])          # (FedEx got ten years of figures and not one reason, 2 Jan 2027)
            way = {"fell": -1, "rose": 1}.get(self.assumes, 0)           # "why did it fall so much?" asks for the years with a fall, not for the best one
            step = (lambda r: MP.sales_step(r)) if self.understood().metrics == ["revenue"] else (lambda r: (r["net_income"] or 0) - ((r.get("old") or {}).get("net_income") or 0))
            rows = sorted([r for r in rows if way and moved(r) and step(r) * way > 0] or rows, key=moved)[-2:]
        if len(rows) <= 2 and self.planned["depth"] == "full":                # the reason behind the main points is too important to leave it to the mood of the researcher
            found = []
            for r in rows:
                if r.get("parts"):
                    lacks = {"profit"} | ({"sales"} if abs(MP.sales_step(r)) >= MP.LEAST else set())
                    _, on = MP.passages(f, r, lacks, self.retriever, [])
                    found += [s for kind in ("profit", "sales") for s in on.get(kind, [])[:3]] + self.daily(f, r)
            mine = "\n\nPASSAGES ON THESE REASONS:\n" + self.keep(found) if found else ""
            must = [p for r in rows if r.get("parts") for p in self.must(c, r)]
            if must:
                self.points += must
                mine += "\n\nTHE SENTENCES BEHIND THE MAIN REASON:\n" + "\n".join(f"  - {p['point']} [{p['tag']}]" for p in must)
        return "[D1]\n" + "\n".join(out) + mine

    @staticmethod
    def about(r):
        """(what the large part outside the daily business is called, its amounts) of a year, or (None, [])."""
        d, item = MP.outside_part(r), r.get("item") or {}
        if not d:
            return None, []
        return re.compile(rf"\b(?:{item['about']})\b", re.I) if item else MP._ABOUT[d["part"]], [abs(v) for v in (d["effect"], item.get("now"), item.get("before")) if v]

    def must(self, c, r):
        """The sentences of the filing that stand behind the main reason of a year, word for word, as points that no answer may leave out. The reader overlooked Rivian at Amazon, and the
        largest charge of Boeing 2020 went out with a wrong tag (2 Jan 2027)."""
        rx, sizes = self.about(r)
        step = sum(p[3] for p in r["parts"] if p[0] in MP.DAILY)
        own, out = "MAIN REASON: the daily business" in MP.effects(r) and step < 0, []
        for s in self.srcs:
            if s["company_key"] != c or str(s["year"]) != str(r["year"]):
                continue
            for q in re.split(r"(?<=[a-z%)\d]\.)\s+(?=[A-Z])|\n", s["text"]):
                there = self.amounts(q)
                if rx and rx.search(q):
                    keys = [a for a in there if any(abs(a - b) <= 0.12 * b for b in sizes[:2])]
                elif own and str(r["year"]) in q and CHARGE.search(q) and MP._CAUSE.search(q):
                    keys = [a for a in there if 0.2 * abs(step) <= a <= 1.5 * abs(step) and CHARGE.search(q[max(0, q.find(f"{a / 1e6:,.0f}") - 60):][:140])]
                else:
                    continue
                if keys and 40 < len(q) < 700 and " -- " not in q:
                    out.append({"tag": s["tag"], "point": q.strip(), "weight": "high", "keys": keys[:2]})
        seen, best = [], []
        for p in sorted(out, key=lambda p: -max(p["keys"])):
            if not any(abs(a - b) <= 0.01 * b for a in p["keys"] for b in seen):
                best.append(p)
                seen += p["keys"]
        return best[:2]

    def daily(self, f, r):
        """What management says on the daily business of a year: its own sentences on costs and operating income with the largest amounts, and a search."""
        c, y = f["company"], r["year"]
        rows = sorted(MP._rows(c, y, LINES["costs"]), key=lambda x: -MP.largest(MP.said_in(x)))[:2]
        way = "decreased" if any(p[0] in MP.DAILY and p[3] < 0 for p in r["parts"]) and (r["operating_income"] or 0) < ((r.get("old") or {}).get("operating_income") or 0) else "increased"
        return W.as_sources(rows, c) + W.searched(self.retriever, f"{f['name']} fiscal {y} operating income or loss from operations by segment {way} compared with the year before primarily due to charges and costs", c, {str(y)}, [], 8)[:3]

    def plan(self, asked="", needs=(), depth="full", kind="result", **_):
        short = depth == "short" and ONE_FACT.search(self.question) and not Q.WHY.search(self.question)
        self.planned = {"asked": str(asked), "needs": [str(x) for x in needs] if isinstance(needs, list) else [str(needs)], "kind": "result" if self.many else "other" if kind == "other" and self.understood().intent != "why" else "result",
                        "depth": "short" if short else "full"}
        got = self.bring()
        return "Good. " + (f"The SEC figures:\n{got}\n\n" if got else "") + "Now look up what it still needs, one thing after the other."

    @staticmethod
    def path(name, rows):
        """Many years in one line: when it rose and when it fell. "Why do the sales not rise every year?" was answered without saying that they fell in one year only (Lockheed Martin, 2 Jan 2027)."""
        steps = [(r["year"], MP.sales_step(r)) for r in rows if (r.get("old") or {}).get("revenue")]
        nets = [(r["year"], r["old"]["net_income"], r["net_income"]) for r in rows if (r.get("old") or {}).get("net_income") is not None and r.get("net_income") is not None]
        falls = [f"FY{y} ({100 * s:+.1f}%)" for y, s in steps if s < 0]
        down = [f"FY{y} ({C.result(a)} to {C.result(b)})" for y, a, b in nets if b < a]
        return (f"THE YEARS TOGETHER, {name}: sales fell in {len(falls)} of {len(steps)} years{': ' + ', '.join(falls) if falls else ''}; growth year by year: " + ", ".join(f"FY{y} {100 * s:+.1f}%" for y, s in steps)
                + f". Net income fell in {len(down)} of {len(nets)} years{': ' + ', '.join(down) if down else ''}.")

    question, given, many, meaning, assumes = "", None, False, "", None                  # what question_reader.py understood; None: the rules

    def understood(self):
        return self.given or Q.rules_plan(self.question, self.aliases)

    def many_years(self):
        return self.many or Q.over_years(self.question, self.understood())

    def bring(self):
        """The SEC figures of the companies and years of a question on a result, when they are not there yet."""
        if self.planned["depth"] == "short" or self.planned["kind"] == "other":
            return ""
        q, out = self.understood(), []
        years = [] if self.many_years() and len(q.years) < 2 else list(range(q.years[0], q.years[-1] + 1)) if len(q.years) == 2 else q.years
        for c in q.companies[:3]:
            want = [y for y in years if (c, y) not in self.years]
            if want or c not in self.known:
                out.append(self.figures(company=c, years=want))
                r = next((r for r in self.known[c]["rows"] if r["year"] == years[0]), None) if c in self.known and len(years) == 1 else None
                old = ((r or {}).get("old") or {}).get("net_income")
                if old is not None and "net_income" in q.metrics and (RP.assumes_other(self.question, old, r["net_income"]) or (Q.LOSS.search(self.question) and r["net_income"] > 0)):
                    self.facts.append(f"THE QUESTION HAS IT THE WRONG WAY ROUND: FY{r['year']}: {C.profit_moved(old, r['net_income'])}. The first sentence of the answer says so.")
                    out.append(self.facts[-1])
        return "\n\n".join(out)

    def keep(self, found):
        """New passages get the next tag and are read; the researcher gets their points."""
        new = []
        for s in found:
            if not any(s["text"][:200] in x["text"] and (x["company"], str(x["year"])) == (s["company"], str(s["year"])) for x in self.srcs):
                new.append({**s, "text": named_rows(s["text"]), "tag": f"S{len(self.srcs) + 1}"})
                self.srcs.append(new[-1])
        if not new:
            return "Nothing new found. Leave this and go on to the next need." if found else "Nothing found. Try other words once, then go on to the next need."
        points = self.read(new)
        if points is None:                                   # no reader: the passages themselves
            return "\n\n".join(f"{self.head(s)}\n{s['text'][:900]}" for s in new)
        self.points += points
        return "\n".join(f"{self.head(s)}\n" + ("\n".join(f"  - ({p['weight']}) {p['point']}" for p in points if p["tag"] == s["tag"]) or "  - nothing on the question") for s in new)

    @staticmethod
    def head(s):
        part, told = part_of(s.get("section")), told_year(s)
        return f"[{s['tag']}] {s['company']} FY{s['year']}, p. {A.page_str(s['pages']) or '?'}" + (f" | UNDER THE HEADING: {part}" if part else "") + (f" | IT IS ABOUT FY{told}, NOT FY{s['year']}" if told else "") + (" | MOSTLY WHAT COULD HAPPEN, NOT WHAT DID" if could_be(s) else "") + A.year_note(s)

    def read(self, new):
        """[{tag, point, weight}] of new passages, by the reader. Python keeps a point only when its passage holds all of its figures. None without a reader."""
        parts = [new[i:i + BATCH] for i in range(0, len(new), BATCH)]
        if len(parts) > 1:
            with cf.ThreadPoolExecutor(4) as pool:
                got = list(pool.map(self.read_some, parts))
        else:
            got = [self.read_some(parts[0])]
        return None if all(x is None for x in got) else [p for x in got for p in x or []]

    def read_some(self, new):
        needs = "\n".join(f"- {x}" for x in self.planned["needs"])
        facts = (f"\n\nTHE RESEARCHER IS LOOKING FOR: {self.looking}" if self.looking else "") + ("\n\nFACTS:\n" + "\n".join(self.facts) if self.facts else "")
        said = self.reader([{"role": "system", "content": READER}, {"role": "user", "content": f"QUESTION: {self.question}\n\nNEEDS:\n{needs}{facts}\n\nPASSAGES:\n\n" + "\n\n".join(f"{self.head(s)} | {str(s.get('section'))[-90:]}\n{s['text'][:SHOWN]}" for s in new)}], None)
        got = C.parse((said or {}).get("content"))
        if not got or not isinstance(got.get("points"), list):
            return None
        text, out = {s["tag"]: s["text"] for s in new}, []
        for p in got["points"]:
            tag = str(p.get("tag") or "").strip("[]") if isinstance(p, dict) else ""
            if tag in text and str(p.get("point") or "").strip():
                said = str(p["point"]).strip()
                mine = {n for n in C.figures_in(said) if n > 10} - {float(y) for y in range(2009, 2028)}
                fits = [x for x, words in text.items() if not mine - C.figures_in(words)]
                if not fits:
                    self.dropped.append(p)
                    continue
                if len(said.split()) < 7 and not mine:       # a heading: "Risks Related to Demand, Supply and Manufacturing"
                    continue
                if re.search(r"^no\b|\bno (?:material|significant|major)\b|\bnot report|\bdid not\b", said, re.I) and not re.search(r"\bno\b|\bnone\b|\b(?:did|were|was|have|has) not\b", text[tag], re.I):
                    self.dropped.append(p)                   # "No material legal proceedings were reported", from a passage that says "See Note 7"
                    continue
                best = max(fits, key=lambda x: self.share(said, text[x]))
                if tag not in fits or self.share(said, text[best]) > self.share(said, text[tag]) + 0.2:
                    tag = best                               # the right point with the tag of its neighbour: the 777X charge of Boeing, the trade restrictions of Nvidia
                why, s = wrong_sign(said, signs(text[tag])), next(x for x in new if x["tag"] == tag)
                said, part = our_years(said, s.get("company_key"), s["year"]), part_of(s.get("section"))
                if part and not any(w in said.lower() for w in re.findall(r"[a-z]{4,}", part.lower())):
                    said += f" (said under the heading {part})"
                if told_year(s):
                    said += f" (this is about FY{told_year(s)}, not FY{s['year']})"
                out.append({"tag": tag, "point": f"{said} (WATCH OUT: {why})" if why else said, "weight": "high" if p.get("weight") == "high" else "medium"})
        return out

    @staticmethod
    def share(point, text):
        """How many of the longer words of a point stand in a text, from 0 to 1."""
        words, there = ({w[:6] for w in re.findall(r"[a-z]{5,}", x.lower())} for x in (point, text))
        return len(words & there) / max(1, len(words))

    def search(self, query="", company=None, year=None, **_):
        c = self.company(company) if company else None
        words = " ".join(x for x in (R.display_name(c) if c else "", f"fiscal {year}" if year else "", str(query)) if x)
        resp = self.retriever.search(words, top_k=8)
        found = [{**s, "text": self.whole(r)} for s, r in zip(A.build_sources(resp["results"]), resp["results"])] if resp.get("matched") else []
        right = [s for s in found if (not c or s["company_key"] == c) and (not year or str(s["year"]) == str(year))]
        return self.keep(right[:5])

    def whole(self, r):
        """The text of a passage, with what follows when it breaks off in the middle of a sentence: "The United States has imposed unilateral controls restricting GPUs and associated"."""
        text, meta = r["text"] or "", getattr(self.retriever, "_chunk_meta", None)
        if not meta or not r.get("gids") or r.get("chunk_type") == "table" or re.search(r"[.!?:;)\"”]\s*$", text.removesuffix("...").rstrip()):
            return text
        here, after = meta(max(r["gids"])), meta(max(r["gids"]) + 1)
        if not here or not after or (here.get("file"), here.get("section_path")) != (after.get("file"), after.get("section_path")):
            return text
        more = self.retriever._join(here["text"] or "", after["text"] or "")[len(here["text"] or ""):]
        return text if text.endswith("...") else text + more[:1800]

    def reasons(self, company=None, year=None, about="sales", **_):
        c = self.company(company)
        if not c or not str(year).isdigit() or about not in LINES:
            return 'reasons needs a company, a year and about = "sales", "costs", "tax" or "other".'
        f = self.known.get(c) or C.figures(self.agent, c, 10)
        r = next((r for r in f["rows"] if r["year"] == int(year)), None) if f else None
        rows = MP.sales_reasons(c, r) if about == "sales" and r and r.get("parts") else sorted(MP._rows(c, int(year), LINES[about]), key=lambda x: -MP.largest(MP.said_in(x)))[:4]
        return self.keep(W.as_sources(rows, c))

    def rank(self, sector="", by="growth", **_):
        name = next((s for s in S.all_sectors() if str(sector).lower()[:5] in s.lower() and sector), None)
        if not name or by not in X.MEASURES:
            return f"Sectors: {', '.join(S.all_sectors())}. by: {', '.join(X.MEASURES)}."
        rows = X.ranked(X.group(self.agent, S.companies_in(name, self.agent.db))[0], by)
        line = f"{name} by {X.MEASURES[by][0]}: " + "; ".join(f"{i}. {r['name']} {X.show(by, r[by])}" for i, r in enumerate(rows, 1))
        self.facts.append(line)
        return "[D1]\n" + line

    # ---------- the loop ----------

    @staticmethod
    def amounts(text):
        return [float(a.replace(",", "")) * {"m": 1e6, "b": 1e9}[u[0].lower()] for a, u in AMOUNT.findall(text)]

    @staticmethod
    def same(s, bad):
        """The sentence of `bad` that is meant by this one, also when a check wrote "$16.81 billion" for "$16,806 million", or None."""
        return s if s in bad else next((b for b in bad if difflib.SequenceMatcher(None, s, b).ratio() > 0.88), None)

    def filled(self, text, bad, new):
        """The text with the new sentences in the place of the bad ones. A bad one without a new one goes, and with it the next one when it hangs on it: "That loss included Rivian" stood
        behind the daily business once its own sentence was gone, and an answer began with "Within those" (2 Jan 2027)."""
        out = []
        for line in text.split("\n"):
            left, lost = [], False
            for s in [line] if line.startswith("#") or not line.strip() else C.sentences(line):
                b = self.same(s, bad)
                if b is not None and new.get(b):
                    left.append(new[b])
                    lost = False
                elif b is not None or (lost and HANGS.match(s)):
                    lost = True
                else:
                    left.append(s)
                    lost = False
            out.append(" ".join(left))
        return self.tidy("\n".join(out))

    def without(self, text, bad):
        return self.filled(text, bad, {})

    @staticmethod
    def tidy(text):
        """Without the headings whose text is gone."""
        return re.sub(r"(?m)^#+ [^\n]*\n*(?=^#|\Z)", "", re.sub(r"\n{3,}", "\n\n", text)).strip()

    def faults(self, text):
        """(the text without what nothing supports, what is wrong or missing)."""
        facts, self.bad = "\n".join(self.facts), {}
        new = lambda: C.Check(facts + " ".join(f"{s['text']} FY{s['year']}" for s in self.srcs), facts, [{**s, "section": s.get("section") or ""} for s in self.srcs], {c: f["rows"] for c, f in self.known.items()})
        read = lambda c, t: "\n".join(x if x.startswith("#") or not x.strip() else c(x) for x in t.split("\n"))
        check = new()
        clean = read(check, text)
        self.bad = {s: why for s, _, why in (g.rpartition("  << ") for g in check.gone)}
        given = {s["tag"]: signs(s["text"]) for s in self.srcs}
        for s in C.sentences(re.sub(r"(?m)^#.*$", "", clean)):
            why = next((w for w in (wrong_sign(s, given.get(x, {})) for x in re.findall(r"\[(S\d+)\]", s)) if w), "")
            why = why or self.mixed_up(s)
            if why:
                self.bad[s] = why
        if self.bad:
            clean = read(new(), self.without(text, self.bad))
        clean = self.tidy(self.once(clean))
        clean = C.THOUSANDS.sub(lambda m: C.money(float(m[1].replace(",", "")) * 1e6), clean)          # "$16,806 million" -> "$16.81 billion"
        wrong = [f'Wrong or without support, {why}: "{sent}"' for sent, why in self.bad.items()]
        wrong += [f'This is the language of accountants, say it in everyday words: "{s}"' for s in C.sentences(clean) if re.search(r"\((?:expense|income|loss|gain)s?\)", s, re.I)]
        said = [s for x in clean.split("\n") if not x.startswith("#") for s in C.sentences(x)]
        if len(clean.split()) > LONG:
            wrong.append(f"The answer has {len(clean.split())} words, at most 500 are wanted: keep what matters most and leave out the small things.")
        wrong += [f'A list, not a sentence. Put together what belongs together and leave out the small things: "{s[:90]}..."' for s in said if s.count(";") > 1][:3]
        wrong += [f'Nothing says that this is the most important; say it without that: "{s}"' for s in said if self.planned["kind"] == "other" and TOP.search(s) and "[S" not in s]
        self.lacking = []
        for c, y in sorted(self.years) if len(self.years) == 1 else ():       # a question about one year: its largest reason has to be there
            r = next(r for r in self.known[c]["rows"] if r["year"] == y)
            if self.planned["depth"] == "full" and self.planned["kind"] == "result" and not MP.says(r, clean, C.sentences):
                self.lacking.append(r)
                wrong.append(f"What weighed most is missing. FACTS: {MP.clause(r)} [D1]")
        if self.many_years() and self.known and not re.search(r"\d\s?%|\$\s?\d", next((x for x in clean.split("\n") if x.strip() and not x.startswith("#")), "")):
            wrong.append("The first paragraph has no figure. It says in which years it fell or rose and by how much, from THE YEARS TOGETHER [D1]; when the question assumes more falls than there were, it says so.")
        if self.planned["depth"] == "full":
            cited = set(re.findall(r"\[(S\d+)\]", clean))
            there = self.amounts(clean + facts)              # "$513,983 million" is told when "$513.98 billion" is
            told = self.amounts(clean)
            left = [p for p in self.points if p.get("keys") and not all(any(abs(a - k) <= 0.01 * k for a in told) for k in p["keys"])]
            left += [p for p in self.points if p["weight"] == "high" and not p.get("keys") and p["tag"] not in cited and not any(abs(a - b) <= 0.01 * b for a in self.amounts(p["point"]) for b in there)]
            wrong += [f"An important point is missing: {p['point']} [{p['tag']}]" for p in left[:6]]
        return clean, wrong

    def mixed_up(self, s):
        """What Python can see in one sentence: a change told as the amount itself, the year of the filing in the place of the year of its table, the voice of the company."""
        for x in self.srcs:
            told = told_year(x) if f"[{x['tag']}]" in s else None
            if told and re.search(rf"\b(?:FY|fiscal |in )?{x['year']}\b", s) and str(told) not in s:
                return f"its passage is about FY{told}, not FY{x['year']}"
        if "[D1]" in s:
            facts = "\n".join(self.facts)
            moves = set(re.findall(r"(?:added|took) (\$[\d.,]+ (?:million|billion))", facts))
            for m in re.finditer(r"\$[\d.,]+ (?:million|billion)", s):
                near = s[max(0, m.start() - 45):m.end() + 30]
                if m[0] in moves and facts.count(m[0]) == len(re.findall(rf"(?:added|took) {re.escape(m[0])}", facts)) and re.search(r"\b(?:bill|charges?|ho ga(?:ya|yi|ye)|reached|came to)\b", near, re.I) and not re.search(
                        r"\b(?:more|less|added|took|extra|zyada|kam|izafa|farq|barh\w*|ghat\w*|compared|muqabl\w*|by|higher|lower|cost)\b", near, re.I):
                    return f"{m[0]} is the change against the year before, not the amount itself"
        if not C.in_urdu(self.question) and re.search(r"\b(?:[Oo]ur|[Ww]e)\b", re.sub(r'"[^"]*"', "", s)):
            return "it speaks with the voice of the company (our, we)"
        return ""

    @staticmethod
    def once(text):
        """Every sentence one time: the repair gave "the company books its sales as the work goes on" for four different sentences of Lockheed Martin (2 Jan 2027)."""
        seen, out = [], []
        bare = lambda s: re.sub(r"\s*\[[SD]\d+\]", "", s).strip(" .").lower()
        for line in text.split("\n"):
            left = []
            for s in [line] if line.startswith("#") or not line.strip() else C.sentences(line):
                b = bare(s)
                if not line.startswith("#") and len(b) > 40 and any(b == x or (len(b) < 400 and difflib.SequenceMatcher(None, b, x).ratio() > 0.9 and re.findall(r"\d[\d.,]*", b) == re.findall(r"\d[\d.,]*", x)) for x in seen):
                    continue
                seen += [b] if line.strip() and not line.startswith("#") else []
                left.append(s)
            out.append(" ".join(left))
        return "\n".join(out)

    def opening(self):
        """The first sentence of an answer over many years, by Python, for one that begins with something else (Lockheed Martin: with what a backlog is, 2 Jan 2027)."""
        if not self.many_years() or len(self.known) != 1:
            return ""
        f, urdu = next(iter(self.known.values())), C.in_urdu(self.question)
        rows = [r for r in f["rows"] if (r.get("old") or {}).get("revenue")]
        profit = self.understood().metrics != ["revenue"]
        falls = [r["year"] for r in rows if (r["net_income"] < (r["old"].get("net_income") or 0) if profit else MP.sales_step(r) < 0)]
        if len(rows) < 3:
            return ""
        first, last, n, years = rows[0]["old"].get("year") or rows[0]["year"] - 1, rows[-1]["year"], len(rows), ", ".join(f"FY{y}" for y in falls)
        sized = "" if profit else ", ".join(f"FY{r['year']} {100 * MP.sales_step(r):+.1f}%" for r in rows if r["year"] in falls)
        if urdu:
            what = "ka munafa" if profit else "ki sales"
            end = ("a", "a") if profit else ("i", "i")
            return (f"{f['name']} {what} FY{first} se FY{last} tak har saal barh{end[0]} [D1]." if not falls else
                    f"{f['name']} {what} FY{first} se FY{last} tak {n} mein se {'sirf ' if len(falls) == 1 else ''}{len(falls)} saal gir{end[1]}: {sized or years} [D1].")
        what = "profit" if profit else "sales"
        return f"{f['name']}'s {what} rose in every year from FY{first} to FY{last} [D1]." if not falls else f"From FY{first} to FY{last} {f['name']}'s {what} fell in {'only ' if len(falls) == 1 else ''}{len(falls)} of {n} years: {sized or years} [D1]."

    def repair(self, bad):
        """{bad sentence: new sentence} by the writer, each with its passages and the one that fits its words best. Only the wrong sentences are written anew: a whole new version brought new faults."""
        asks = []
        for i, (s, why) in enumerate(bad.items(), 1):
            cited = [x for x in self.srcs if f"[{x['tag']}]" in s]
            best = max((x for x in self.srcs if x not in cited), key=lambda x: self.share(s, x["text"]), default=None)
            asks.append(f'{i}. "{s}"\nWRONG: {why}\n' + "\n".join(f"{self.head(x)}\n{x['text'][:2500]}" for x in cited[:2] + ([best] if best else [])))
        urdu = C.in_urdu(self.question)
        said = self.ask_writer([{"role": "system", "content": REPAIR}, {"role": "user", "content": f"LANGUAGE: {'Roman Urdu' if urdu else 'English'}\n\nFACTS [D1]:\n" + "\n".join(self.facts) + "\n\n" + "\n\n".join(asks)}])
        got = C.parse(said) or {}
        tags = {x["tag"] for x in self.srcs} | {"D1"}
        return {s: str(got[str(i)]).strip() for i, s in enumerate(bad, 1) if isinstance(got.get(str(i)), str) and got[str(i)].strip() and (not urdu or C.in_urdu(got[str(i)])) and not set(re.findall(r"\[([SD]\d+)\]", got[str(i)])) - tags}

    def ask_writer(self, talk):
        """The text of the writer, "" when no model gives a whole one."""
        for _ in range(4):
            A.LIGHT.on = "none"                              # the thinking was done by the others
            try:
                said = self.writer(talk, None, budget=12000)
            finally:
                A.LIGHT.on = False
            if said is None:
                return ""
            words = re.sub(r"<think>.*?</think>", "", said.get("content") or "", flags=re.S).strip()
            if words and said.get("finish") != "length":
                return words
            self.trouble.append(f"{self.writer.name()}: {'cut off' if words else 'empty'}")          # the thinking had eaten the room: Amazon's answer broke off in the middle of a source, Boeing's never came (2 Jan 2027)
            self.log(f"   (the reply of the writer {self.trouble[-1]}: the next model)")
            self.writer.next()
        return ""

    def second_look(self, text):
        """{sentence: why} of the sentences that do not say what their passages say, by the checker."""
        said = [s for line in text.split("\n") if not line.startswith("#") for s in C.sentences(line)]
        if not said:
            return {}
        some = [(i, said[i:i + AT_ONCE]) for i in range(0, len(said), AT_ONCE)]          # thirty sentences beside twenty passages in one go: it overlooked four of five faults (2 Jan 2027)
        if len(some) > 1:
            with cf.ThreadPoolExecutor(6) as pool:
                return {s: why for got in pool.map(lambda x: self.look_at(*x), some) for s, why in got.items()}
        return self.look_at(0, said)

    def look_at(self, before, said):
        """second_look for a few sentences, which are numbered on from `before`."""
        cited = set(re.findall(r"\[(S\d+)\]", " ".join(said)))
        sources = "\n\n".join(f"{self.head(s)}\n{s['text'][:SHOWN]}" for s in self.srcs if s["tag"] in cited)
        facts = "\n".join(self.facts)
        got = C.parse((self.checker([{"role": "system", "content": C.CRITIC + '\n- In a statement, a line "... expense (income), net" shows an expense as a plain number and an income in brackets; "... income (expense), net" the other way round.\n- A passage UNDER THE HEADING of one part of the company (a region, a brand, a segment) speaks of that part. A sentence that tells its figure without naming the part, so that a reader takes it for the whole company, is wrong; say which part it is. The same for a percentage without currency effects that is told as the plain change.\n- The same event or amount told as if it had happened in two years is wrong.\n- What a passage says CAN, MAY or COULD happen, told as something that did happen, is wrong. So is tax that was PAID told as the tax bill of the result, and the share of outside owners told as a loss.\nDo it sentence by sentence: find the place in its passage and compare the figure, what it belongs to (the whole company or which part), the year, the direction and the cause. Put these places first into the JSON: {"places": [{"n": 1, "source": "at most ten words of it"}], "wrong": [...]}'},
                                     {"role": "user", "content": f"FACTS [D1]:\n{facts}\n\nSOURCES:\n\n{sources}\n\nSENTENCES:\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(said, before + 1))}], None) or {}).get("content")) or {}
        return {said[int(x["n"]) - 1 - before]: str(x.get("why") or "")[:160] for x in got.get("wrong") or [] if isinstance(x, dict) and str(x.get("n", "")).isdigit() and before < int(x["n"]) <= before + len(said)}

    def write(self):
        """The answer of the writer. When something is missing or it is too long, a second version; then the wrong sentences alone are written anew, and what is still wrong goes."""
        points = sorted(self.points, key=lambda p: p["weight"] != "high")[:22] if self.planned["kind"] == "other" else self.points
        if len(points) > NOTES:                              # the more small things, the more faults: Intel got 750 words
            best = sorted(range(len(points)), key=lambda i: (not points[i].get("keys"), points[i]["weight"] != "high", i))[:NOTES]
            points = [points[i] for i in sorted(best)]
        notes = "\n".join(f"- ({p['weight']}) {p['point']} [{p['tag']}]" for p in points) or "\n\n".join(f"{self.head(s)}\n{s['text'][:900]}" for s in self.srcs) or "(none)"
        talk = [{"role": "system", "content": WRITER}, {"role": "user", "content": f"QUESTION: {self.question}" + (f" (meant: {self.meaning})" if self.meaning else "") + f"\n\nLANGUAGE OF THE ANSWER: {'Roman Urdu' if C.in_urdu(self.question) else 'English'}\n\nPLAN: {json.dumps(self.planned, ensure_ascii=False)}\n\nFACTS [D1]:\n" + ("\n".join(self.facts) or "(none)") + f"\n\nPOINTS:\n{notes}"}]
        words, bad, best = "", {}, ""
        for last in (False, True):
            new = self.ask_writer(talk)
            if not new:
                break
            words = new
            best, wrong = self.faults(words)
            bad = dict(self.bad)
            bad.update(self.second_look(best) if self.checker else {})
            wrong += [f'Its passage says something else, {why}: "{s}"' for s, why in bad.items() if s not in self.bad]
            self.steps.append({"at": round(time.time() - self.t0), "why": "", "tool": "answer", "args": {"text": words}, "faults": wrong})
            self.log(f"\nThe writer wrote {len(words.split())} words; Python checks: " + ("nothing wrong, nothing missing" if not wrong else "\n   - ".join(["", *[w[:230] for w in wrong]])))
            if last or len(wrong) == len(bad) or time.time() - self.t0 > 200:          # a slow day: no second version, the wrong sentences are still corrected
                break
            talk += [{"role": "assistant", "content": words}, {"role": "user", "content": "These faults were found:\n- " + "\n- ".join(wrong) + "\nWrite the whole answer once more without them; change nothing else."}]
        return self.settled(words, best, bad)

    def settled(self, words, best, bad):
        """The text with its bad sentences written anew, or without them."""
        if bad:
            new = self.repair(bad)
            if new:
                self.faults(" ".join(new.values()))
                still = {**self.bad, **(self.second_look(" ".join(new.values())) if self.checker else {})}
                new = {s: x for s, x in new.items() if not any(self.same(q, still) is not None for q in C.sentences(x))}
            self.steps.append({"at": round(time.time() - self.t0), "why": "", "tool": "repair", "args": {"bad": bad, "new": new}})
            self.log(f"\n{len(bad)} sentences were wrong: {len(new)} corrected, {len(bad) - len(new)} taken out")
            best = self.faults(self.filled(words, bad, new))[0]
        return best

    def use(self, name, args, seen):
        """What a tool gives; a wrong call gets a sentence that the agent can learn from."""
        key = json.dumps([name, {k: v for k, v in args.items() if k != "why"}], sort_keys=True, default=str)
        if name not in {x["function"]["name"] for x in TOOLS}:
            return f"There is no tool {name!r}. Tools: {', '.join(x['function']['name'] for x in TOOLS)}."
        if key in seen:
            return "You have asked exactly this before. Ask for something else, or answer."
        seen.add(key)
        self.looking = " ".join(str(args.get(k) or "") for k in ("why", "query", "about")).strip() if name in ("search", "reasons") else ""
        try:
            return getattr(self, name)(**args)
        except (TypeError, ValueError, KeyError) as e:       # the model made the arguments up
            return f"That call did not work ({type(e).__name__}). Look at the fields of the tool."

    def open_points(self):
        """What has to be looked up before anybody may write. Python brings the SEC figures itself; the reason behind the main one is the work of the researcher."""
        if self.planned["depth"] == "short":
            return []
        q, looked = self.understood(), sum(bool(s.get("new")) for s in self.steps)
        if self.planned["kind"] == "other":
            return [] if looked >= 3 else ["You looked in one or two places only. Search for the details of the most important things that you found, each with its own search."]
        got = self.bring()
        if got:
            self.steps.append({"why": "Python: no answer without the SEC figures", "tool": "figures", "args": {}, "got": got, "new": []})
            self.log("\nPython brings the figures that were not asked for:\n   <- " + got.replace("\n", "\n      "))
        out = []
        for c, y in sorted(self.years):
            if len(self.years) > 2 or y not in (q.years or [y]):
                continue
            r = next(r for r in self.known[c]["rows"] if r["year"] == y)
            about, sizes = self.about(r)
            if about and not any(s["company_key"] == c and str(s["year"]) == str(y) and MP._speaks_of(s["text"], about, sizes) for s in self.srcs):
                out.append(f"{R.display_name(c)} FY{y}: {MP.clause(r)}. What was behind it?")
            if "MAIN REASON: the daily business" in MP.effects(r) and not any(s["company_key"] == c and str(s["year"]) == str(y) and DAILY_WHY.search(s["text"]) for s in self.srcs):
                out.append(f"{R.display_name(c)} FY{y}: the daily business itself decided the result. Which costs, charges or segments?")
            if abs(MP.sales_step(r)) >= MP.LEAST and not any(s["company_key"] == c and str(s["year"]) == str(y) and re.search(r"\b(?:sales|revenues?)\b[^.]{0,160}\b(?:due|driven|reflects?|primarily|because)\b", s["text"], re.I) for s in self.srcs):
                out.append(f"{R.display_name(c)} FY{y}: sales {'rose' if MP.sales_step(r) > 0 else 'fell'} {abs(100 * MP.sales_step(r)):.0f}%. Why?")
        return out

    def research(self):
        """The loop of the researcher: it chooses the tools until it says DONE."""
        talk, seen, silent, early, sent_back = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": self.question + (f"\n(What is meant: {self.meaning})" if self.meaning else "")}], set(), 0, 0, 0
        while len(self.steps) < STEPS:
            said = self.talk(talk, TOOLS)
            if said is None:
                return
            calls, words = said.get("tool_calls") or [], (said.get("content") or "").strip()
            if calls:
                silent = 0
                talk.append({"role": "assistant", "content": said.get("content") or "", "tool_calls": calls})
                for n, call in enumerate(calls):
                    name, args = call["function"]["name"].split("<")[0], C.parse(call["function"].get("arguments")) or {}
                    before = len(self.srcs)
                    got = self.use(name, args, seen) if n < 4 else "At most four calls in a turn."
                    talk.append({"role": "tool", "tool_call_id": call.get("id") or name, "content": got})
                    if n < 4:
                        self.steps.append({"at": round(time.time() - self.t0), "why": str(args.pop("why", "")), "tool": name, "args": args, "got": got, "new": [s["tag"] for s in self.srcs[before:]]})
                        self.log(f"\nStep {len(self.steps)}. {self.steps[-1]['why']}\n   -> {name}({', '.join(f'{k}={v}' for k, v in args.items())})\n   <- " + re.sub(r"\n+", "\n      ", got[:2200]))
                continue
            if words and (self.srcs or self.facts):
                missing = self.open_points() if sent_back < (1 if self.planned["kind"] == "other" else 2) else []
                if not missing:
                    return
                sent_back += 1
                self.log("\nThe researcher wants to stop; Python: not yet.\n   - " + "\n   - ".join(missing))
                talk += [{"role": "assistant", "content": words}, {"role": "user", "content": "Not yet." + ("".join(["\nThe SEC figures say:\n", "\n".join(self.facts)]) if self.facts else "") + "\n\nStill open:\n- " + "\n- ".join(missing) + "\nLook it up with the tools."}]
                continue
            silent, early = silent + (not words), early + bool(words)
            if early > 1:
                return
            if silent > 2:                                   # an empty message: ask once more, then the next model
                self.log("   (only empty replies: the next model)")
                self.talk.next()
                silent = 0
            talk.append({"role": "user", "content": "Call a tool: nothing has been looked up yet." if words else "Your reply was empty. Call a tool, or reply DONE."})

    def run(self, question):
        """{answer, plan, steps, points, sources, seconds, dollars}. Every step is kept, so a reader can see what the agents did and why."""
        self.t0 = t0 = time.time()
        spent = A.SPENT["dollars"]
        self.question, self.planned, self.trouble = question, {"asked": question, "needs": [question], "kind": "result", "depth": "full"}, []
        self.looking, self.bad = "", {}
        self.srcs, self.facts, self.points, self.known, self.years, self.lacking, self.steps, self.dropped = [], [], [], {}, set(), [], [], []
        self.research()
        self.open_points()                                   # also when the researcher ran out of steps
        text = self.write() if self.srcs or self.facts else ""
        if self.lacking and text:
            text = f"{MP.sentence(self.lacking[0])} {text}"
        if not text and self.facts:                          # no writer, but the figures are there
            text = " ".join(MP.sentence(r) for c, y in sorted(self.years) for r in self.known[c]["rows"] if r["year"] == y and MP.sentence(r)) or f"{self.facts[0]} [D1]."
            text += "".join(f"\n- {p['point']} [{p['tag']}]" for p in [p for p in self.points if p["weight"] == "high"][:8])           # what the filings say, without a story around it
        first = (C.sentences(next((x for x in text.split("\n") if x.strip()), "")) or [""])[0]
        if text and (first.startswith("#") or not re.search(r"\d\s?%|\$\s?\d", first)) and self.opening():
            text = f"{self.opening()} {text}" if not first.startswith("#") else f"{self.opening()}\n\n{text}"
        text = own_words(text, C.in_urdu(question))
        cited = set(re.findall(r"\[([SD]\d+)\]", text))
        return {"question": question, "answer": text or A.NO_MODEL, "plan": self.planned, "steps": self.steps, "points": self.points, "dropped": self.dropped, "sources": [s for s in self.srcs if s["tag"] in cited],
                "model": self.writer.name() if hasattr(self.writer, "name") else None, "years": sorted(self.years), "read": len(self.srcs), "passages": [{"tag": s["tag"], "year": s["year"], "pages": s["pages"], "section": str(s.get("section"))[-120:], "text": s["text"][:700]} for s in self.srcs], "facts": self.facts, "trouble": self.trouble + [e for t in (self.talk, self.reader, self.writer, self.checker) for e in getattr(t, "errors", [])], "seconds": round(time.time() - t0, 1), "dollars": round(A.SPENT["dollars"] - spent, 5)}


# ---------- the direct answer on top of a report ----------

DIRECT = """You write the first lines above a long report: the direct answer to exactly the question that was asked. You get the QUESTION, FACTS (SEC figures, computed in Python, their tag is [D1]) and the REPORT.
- Two to five short sentences, at most 90 words, no heading, no list. Growth is about SALES: prove it with the growth of sales per year, not with the profit. In the LANGUAGE that is named.
- The FIRST sentence answers the question itself: the name when it asks which one, yes or no when it asks whether, slower or faster when it asks that, good or bad when it asks that, with the one or two figures
  that prove it. When both sides have a point, say which one wins on what was asked.
- It asks for a recovery or a change since a year: give both ends, then and now, of each company (NET INCOME THEN AND NOW).
- Good or bad: the CHECKS decide. Mostly good is good, mostly weak is weak, otherwise mixed; one plain word first, then why.
- It asks why: one or two sentences with the main reasons of the REPORT, with their tags.
- The question assumes something that FACTS show to be wrong: say so first.
- Only what FACTS and REPORT say; figures copied exactly, each with [D1]; compute nothing. No advice that the REPORT does not give. Do not speak of "the report".
- Everyday words, no terms or names of regions from the filing (not "price realization", "EAME", "upstream"). Every sentence in the one LANGUAGE. Roman Urdu is the everyday Urdu of Pakistan: barhna, nuqsan, munafa, wajah, zyada; never badhna, nuksan."""
HINDI = [(re.compile(r"\b([Bb])adh(?=[a-z])"), r"\1arh"), (re.compile(r"\b([Nn])uks(?:aa?)n"), r"\1uqsan"), (re.compile(r"\b([Pp])ahunch"), r"\1ohanch")]


GOOD_BAD = re.compile(r"\bach+[aie]\b.*\bkharab\b|\bkharab\b.*\bach+[aie]\b|\bgood or bad\b|\bzyada hai ya (?:theek|thik|kam)\b|\bhaa?lat\b", re.I)
SLOW_FAST = re.compile(r"\b(?:slow|sust|ruk)\w*\b.*\bya\b|\bya\b.*\b(?:slow|sust|ruk)\w*|\bslow\w*\b.*\bor\b|\bstill grow", re.I)
WHICH = re.compile(r"\b(?:kis (?:ki|ka|ne|ke|par)|kaun|kon|kaun ?si|kon ?si|which|whose|who)\b", re.I)


def unanswered(question, text, names):
    """What the first sentence of a direct answer does not say although the question asks for it, or "". Caterpillar: "achi hai ya kharab?" got the growth of its sales (2 Jan 2027)."""
    first = (C.sentences(text) or [""])[0]
    if GOOD_BAD.search(question) and not re.search(r"\b(?:ach+h?[aie]|kharab|theek|behtar|kamzor|mazboot|zyada|kam|darmiyan\w*|mil[ia]? ?jul[aie]|good|bad|weak|strong|fine|mixed|high|low)\b", first, re.I):
        return "whether it is good, weak or mixed"
    if SLOW_FAST.search(question) and not re.search(r"\b(?:slow\w*|sust|ruk\w*|tez\w*|barh\w*|fast\w*|grow\w*|stopp\w*)\b", first, re.I):
        return "whether it became slower or still grows"
    if len(names) > 1 and WHICH.search(question) and not any(re.search(rf"\b{re.escape(n.split()[0])}", first, re.I) for n in names):
        return f"which one it is: {' or '.join(names)}"
    return ""


def own_words(text, urdu):
    for rx, new in HINDI if urdu else ():
        text = rx.sub(new, text)
    return text


def side_by_side(agent, plan, question):
    """({company: figures}, the lines that the direct answer needs): every year that was asked about, the growth of each year, and for two companies who is ahead in what."""
    known, out, span = {}, [], max(plan.period_years or 5, 2)
    for c in plan.companies[:3]:
        f = C.figures(agent, c, 10)
        if not f:
            continue
        known[c] = f
        rows = [r for r in f["rows"] if r["year"] >= f["last"] - span]           # with the year that the span starts from: "2020 ke baad" needs the loss of 2020
        if len(plan.years) == 1 and not plan.period_years:
            rows = [r for r in f["rows"] if plan.years[0] - 1 <= r["year"] <= plan.years[0] + 1] or rows
        steps = [(r["year"], MP.sales_step(r)) for r in rows if (r.get("old") or {}).get("revenue")]
        for r in rows:
            out.append(f"{f['name']} FY{r['year']}: sales {C.money(r['revenue'])}, net income {C.result(r['net_income'])}, net margin {100 * r['margin']:.1f}%" + (f", free cash flow {C.money(r['fcf'])}" if r.get("fcf") is not None else ""))
        if steps:
            out.append(f"{f['name']}, sales against the year before: " + ", ".join(f"FY{y} {100 * s:+.0f}%" for y, s in steps))
        sides = {1: [], -1: []}
        for x in f.get("checks") or []:
            if x[1]:
                sides[x[1]].append(report_page.check_text(x, report_page.WORDS[False]))
        out.append(f"{f['name']}, CHECKS by a fixed rule: {len(sides[1])} GOOD ({'; '.join(sides[1])}); {len(sides[-1])} WEAK ({'; '.join(sides[-1])})")
        losses = [r["year"] for r in rows if r["net_income"] < 0]
        out.append(f"{f['name']}, years with a loss since FY{rows[0]['year']}: {', '.join(f'FY{y}' for y in losses) or 'none'}")
    if len(known) >= 2:
        last = [(f["name"], f["rows"][-1], f) for f in known.values()]
        for name, key, show in (("SALES", "revenue", C.money), ("NET INCOME", "net_income", C.result), ("NET MARGIN", "margin", lambda v: f"{100 * v:.1f}%"), ("FREE CASH FLOW", "fcf", C.money)):
            have = sorted((x for x in last if x[1].get(key) is not None), key=lambda x: -x[1][key])
            if len(have) == len(last):
                out.append(f"LARGEST {name} in the latest year: " + ", then ".join(f"{n} with {show(r[key])} (FY{r['year']})" for n, r, _ in have))
        base = {n: next((r for r in f["rows"] if r["year"] == f["last"] - span), None) for n, _, f in last}
        if all(base.values()):
            out.append("NET INCOME THEN AND NOW: " + "; ".join(f"{n} went from {C.result(base[n]['net_income'])} (FY{base[n]['year']}) to {C.result(r['net_income'])} (FY{r['year']})" for n, r, _ in last))
    return known, out


def with_direct(question, entry, client, cache, agent, log=lambda m: None, plan=None, meaning=""):
    """The entry of a fixed report with the direct answer on top. "PepsiCo aur McDonald's mein se kis ki sales zyada hain?" got 2,100 words that never said PepsiCo (2 Jan 2027).
    The entry as it is when no model answers or nothing of the answer holds."""
    if not entry.get("report") or not (getattr(client, "openrouter_key", None) or getattr(client, "groq_key", None)):
        return entry
    plan, urdu = plan or Q.rules_plan(question), C.in_urdu(question)
    if entry.get("first"):                                   # Python knows the answer to "which one": no model can leave the name out
        return on_top(entry, entry["first"], urdu)
    known, facts = side_by_side(agent, plan, question)
    own = next((s["text"] for s in entry.get("sources") or [] if s["tag"] == "D1"), "")
    own = re.sub(r" The result before tax was [^;\n]*; without the item it would have been roughly [^\n]*?(?=\. [A-Z]|\n|$)", "", own)       # before tax, and told as the net income (Disney 2023, 2 Jan 2027)
    prompt = f"QUESTION: {question}" + (f"\nWHAT IS MEANT: {meaning}" if meaning else "") + f"\n\nLANGUAGE: {'Roman Urdu' if urdu else 'English'}\n\nFACTS [D1]:\n" + "\n".join(facts + [own[:5000]]) + f"\n\nREPORT:\n{entry['answer'][:9000]}"
    key = A.Cache.key("direct-v1|" + DIRECT, prompt)
    hit = cache.get(key)
    text = hit.get("text") if isinstance(hit, dict) else None
    if text is None:
        one, two = os.environ.get("AGENT_MODELS"), os.environ.get("AGENT_WRITERS") or WRITERS
        a = FilingAgent(None, Talk(client, one), agent, None, Talk(client, two), Talk(client, one), log=log)
        a.question, a.planned = question, {"depth": "short", "kind": "other", "needs": []}
        a.srcs = [{**s, "company_key": s.get("company_key") or s["company"]} for s in entry.get("sources") or [] if s["tag"] != "D1"]
        a.facts, a.points, a.known, a.years, a.steps, a.dropped, a.t0 = facts + [own], [], known, set(), [], [], time.time()
        talk = [{"role": "system", "content": DIRECT}, {"role": "user", "content": prompt}]
        names, text = [f["name"] for f in known.values()], ""
        for _ in range(2):
            words = a.ask_writer(talk)
            lacks = unanswered(question, words, names) if words else ""
            if lacks:
                words = a.ask_writer(talk + [{"role": "assistant", "content": words}, {"role": "user", "content": f"The first sentence does not say {lacks}. Write it once more and begin with exactly that."}]) or words
            if not words:
                return entry
            words = " ".join(x for x in words.split("\n") if x.strip() and not x.startswith("#"))
            best, _ = a.faults(words)
            bad = {**a.bad, **a.second_look(best)}
            text = a.settled(words, best, bad)
            first = (C.sentences(words) or [""])[0]
            wrong = a.same(first, bad)
            if wrong is None or a.steps[-1]["args"]["new"].get(wrong):
                break
            text = ""                                        # its answer was taken out and a stray sentence stayed: "FY2025 mein product sales 6% barh gayin" (Lockheed Martin, 2 Jan 2027)
            talk += [{"role": "assistant", "content": words}, {"role": "user", "content": f"The first sentence is not covered by the facts: {bad[wrong]}. Write the answer once more, its first sentence only from the FACTS."}]
        cache.put(key, {"text": text})
    text = own_words(text, urdu).strip()
    if not text:
        return entry
    return on_top(entry, text, urdu)


def on_top(entry, text, urdu):
    """The entry with this text as its first lines."""
    title = "Seedha jawab" if urdu else "The short answer"
    report = {**entry["report"], "direct": C.Said(text), "direct_title": title}              # the report on one company has no blocks (Netflix and eBay stayed without an answer, 2 Jan 2027)
    if "blocks" in report:
        report["blocks"] = [{"id": "direct", "type": "text", "title": title, "lead": C.Said(text), "text": []}] + report["blocks"]
    cited, have = set(re.findall(r"\[([SD]\d+)\]", text)), {c["tag"] for c in entry.get("citations") or []}
    more = [{"tag": s["tag"], "company": s["company"], "year": s["year"], "type": s["type"], "page": A.page_str(s["pages"]), "section": s["section"]} for s in entry["sources"] if s["tag"] in cited - have]
    return {**entry, "direct": text, "answer": f"## {title}\n{text}\n\n{entry['answer']}", "report": report, "citations": (entry.get("citations") or []) + more}


SAME = """Say this answer in the everyday Roman Urdu of Pakistan (barhna, nuqsan, munafa, wajah; never badhna, nuksan). Keep every figure, unit, year, name and tag like [S1] exactly as it is. Add nothing. Reply with
the translated answer only."""


def in_their_language(question, entry, client, log=lambda m: None):
    """"Apple ki 2023 mein revenue kitni thi?" was answered in English. The same entry when the translation loses a figure or a tag."""
    old = str(entry.get("answer") or "")
    if entry.get("error") or not old or len(old) > 3000 or not C.in_urdu(question) or C.in_urdu(old) or not (getattr(client, "openrouter_key", None) or getattr(client, "groq_key", None)):
        return entry
    a = FilingAgent(None, None, None, None, Talk(client, os.environ.get("AGENT_WRITERS") or WRITERS), log=log)
    bare = lambda x: re.sub(r"\[[SD]\d+\]", " ", x)
    figures, marks = lambda x: {float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", bare(x))}, lambda x: set(re.findall(r"\[[SD]\d+\]", x))
    talk, why = [{"role": "system", "content": SAME}, {"role": "user", "content": old}], ""
    for _ in range(2):
        new = own_words(a.ask_writer(talk), True)
        more, gone = figures(new) - figures(old), marks(old) - marks(new)
        if new and not more and not gone and C.in_urdu(new):
            return {**entry, "answer": new}
        why = f"figures that were not there: {sorted(more)}; tags lost: {sorted(gone)}" if more or gone else "it is not in Roman Urdu"
        talk += [{"role": "assistant", "content": new}, {"role": "user", "content": f"Not right, {why}. Once more, with every figure and tag exactly as it was."}]
    log(f"not translated: {why}")
    return entry


NUMBER = re.compile(r"\b(?:how (?:much|many|high|large|big)|kitn[aie]|total|highest|lowest|average)\b", re.I)


def wanted(question, plan):
    """Is this an open question on one to three companies that no fixed tool answers? A figure, a name, a ranking and advice stay where they are: cheaper, faster and exact."""
    if not 1 <= len(plan.companies) <= 3 or plan.intent in ("advice", "about", "out_of_scope", "sector_rank") or plan.group:
        return False
    if Q.over_years(question, plan):
        return True
    return not (ONE_FACT.search(question) and not Q.WHY.search(question)) and not NUMBER.search(question) and (not plan.metrics or plan.intent == "why")


def answer(question, retriever, client, cache, agent, plan=None, log=lambda m: None, many=False, meaning="", chosen=False, assumes=None):
    """An entry for the API, or None when the question is not for the agents or no model is there. `chosen`: question_reader.py sent it here, with its plan and its meaning."""
    plan = plan or Q.rules_plan(question)
    if agent is None or not (chosen or wanted(question, plan)) or not (getattr(client, "openrouter_key", None) or getattr(client, "groq_key", None)):
        return None
    key = A.Cache.key(f"agents-v5|{many}|{plan.years}|{plan.metrics}", question)
    hit = cache.get(key)
    if isinstance(hit, dict) and hit.get("answer"):
        return {**hit, "cached": True}
    one, two = os.environ.get("AGENT_MODELS"), os.environ.get("AGENT_WRITERS") or WRITERS
    team = FilingAgent(retriever, Talk(client, one), agent, Talk(client, one), Talk(client, two), Talk(client, one), log=log)
    if chosen:
        team.given, team.many, team.meaning, team.assumes = plan, many, meaning, assumes
    r = team.run(question)
    if r["answer"] == A.NO_MODEL:
        return None
    year = max((y for _, y in r["years"]), default="")
    d1 = [{"tag": "D1", "company": ", ".join(R.display_name(c) for c in plan.companies), "year": f"FY{year}" if year else "", "section": "SEC-checked figures, computed in Python", "pages": [], "type": "structured",
           "text": "\n".join(f"- {x}" for x in r["facts"])}] if r["facts"] else []
    srcs = d1 + r["sources"]
    cited = set(re.findall(r"\[([SD]\d+)\]", r["answer"]))
    entry = {"question": question, "kind": "agents", "open": True, "answer": r["answer"], "model": r["model"], "cached": False, "structured": bool(d1), "comparison": False, "retrieval_matched": True, "not_stated": False,
             "sources": srcs, "trail": [{"step": s["tool"], "why": s["why"], "args": {k: v for k, v in s["args"].items() if k not in ("text", "bad", "new")}} for s in r["steps"]], "seconds": r["seconds"],
             "citations": [{"tag": s["tag"], "company": s["company"], "year": s["year"], "type": s["type"], "page": A.page_str(s["pages"]), "section": s["section"]} for s in srcs if s["tag"] in cited]}
    if not r["trouble"] or len(r["answer"].split()) > 120:   # a plain list of figures, because no model wrote, is not kept
        cache.put(key, entry)
    return entry


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("questions", nargs="*")
    ap.add_argument("--file", help="a text file with one question per line; answers that are already in --out are kept, so a broken run goes on where it stopped")
    ap.add_argument("--out", default="agent_run.json", help="name of the result in STAGE_1/eval")
    ap.add_argument("--compare", action="store_true", help="first the answer of the ordinary pipeline, without the agent")
    ap.add_argument("--budget", type=float, default=0.15, help="dollars: no new question is started above this")
    a = ap.parse_args()
    os.environ.setdefault("EMBED_ENGINE", "onnx")
    os.environ.setdefault("LLM_MODELS", "or:openai/gpt-oss-120b,groq:openai/gpt-oss-120b")
    A.load_env()
    import agent as AG
    client = A.make_client()
    chain, retriever = A.build_chain(client), R.Retriever(str(HERE / "vector_store"))
    base, runs = AG.Agent(str(HERE / "facts.db")), []
    one, two = os.environ.get("AGENT_MODELS"), os.environ.get("AGENT_WRITERS") or WRITERS
    out_file, quiet = HERE / "eval" / a.out, bool(a.file)
    questions = list(a.questions)
    if a.file:
        questions += [x.strip() for x in Path(a.file).read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")]
        runs = json.loads(out_file.read_text(encoding="utf-8")) if out_file.exists() else []
        done = {x["question"] for x in runs}
        questions = [q for q in questions if q not in done]
        print(f"{len(done)} answers are there, {len(questions)} to go; limit ${a.budget:.2f}")
    for n, question in enumerate(questions, 1):
        if A.SPENT["dollars"] >= a.budget:
            print(f"\nStopped before {question!r}: ${A.SPENT['dollars']:.3f} spent, the limit is ${a.budget:.2f}.")
            break
        out = {"question": question}
        print(f"[{n}/{len(questions)}] {question}" if quiet else f"\n\n{'#' * 100}\nQUESTION: {question}", flush=True)
        if a.compare:
            e = A.answer_one(retriever, client, A.Cache(str(HERE / "answer_cache.json")), chain, question)
            out["without"] = {"answer": e["answer"], "sources": e.get("sources")}
            if not quiet:
                print(f"\n{'=' * 20} WITHOUT THE AGENTS {'=' * 20}\nPassages:")
                for s in e.get("sources") or []:
                    print(f"   [{s['tag']}] {s['company']} {s['year']}, p. {A.page_str(s['pages'])}: {' '.join(s['text'].split())[:150]}...")
                print(f"\nANSWER\n{e['answer']}")
        r = FilingAgent(retriever, Talk(client, one), base, Talk(client, one), Talk(client, two), Talk(client, one), log=(lambda m: None) if quiet else print).run(question)
        if quiet:
            print(f"      {len(r['answer'].split())} words, {r['read']} passages, {r['seconds']:.0f} s, ${r['dollars']:.4f}; together ${A.SPENT['dollars']:.3f}", flush=True)
        else:
            print(f"\nANSWER\n{r['answer']}\n\nSources:")
            for s in r["sources"]:
                print(f"   [{s['tag']}] {s['company']} 10-K {s['year']}, p. {A.page_str(s['pages'])}")
            print(f"\n{len(r['steps'])} steps, {r['read']} passages read, {len(r['points'])} points taken, {len(r['dropped'])} points thrown away, {r['seconds']} s, ${r['dollars']:.4f}")
            print(f"All questions so far: ${A.SPENT['dollars']:.4f}")
        runs.append({**out, "agent": r})
        (HERE / "eval").mkdir(exist_ok=True)
        out_file.write_text(json.dumps(runs, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
