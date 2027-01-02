"""The other five reports: each question gets its own kind, Python ranks and decides the view, wrong sentences go. No network."""
import json
import re
import sqlite3

import pytest

import agent as AG
import company_report as C
import query_understanding as Q
import reasons as RS
import report_page as P
import reports as T
from test_company_report import Cache, Search, urdu

M = 1e6
# company: (sector, sales of the last year in millions, growth per year, net margin); made up but close to life
FIRMS = {"Nvidia": ("Technology", 215900, .669, .556), "AMD": ("Technology", 34600, .288, .125), "ServiceNow": ("Technology", 13300, .241, .132), "Palo Alto Networks": ("Technology", 9200, .22, .123), "Meta": ("Technology", 201000, .185, .301),
         "Workday": ("Technology", 9500, .172, .073), "Microsoft": ("Technology", 281700, .146, .403), "Salesforce": ("Technology", 41500, .143, .18), "Adobe": ("Technology", 23800, .131, .3), "Apple": ("Technology", 416000, .087, .269),
         "Dell": ("Technology", 113500, .055, .052), "Intel": ("Technology", 52900, -.075, -.005), "Boeing": ("Aerospace & Defense", 89463, .026, .025), "Lockheed Martin": ("Aerospace & Defense", 75000, .03, .067),
         "RTX": ("Aerospace & Defense", 88600, .08, .076), "TransDigm": ("Aerospace & Defense", 8800, .12, .20), "Delta Air Lines": ("Transportation", 63000, .09, -.02), "Union Pacific": ("Transportation", 24500, .02, .29), "FedEx": ("Transportation", 88000, .01, .045), "UPS": ("Transportation", 88700, -.02, .06)}
WORDS = "Hartal aur mehngi lagat ne is saal ka munafa kam kiya, magar sales phir bhi barhi. "


class Model:
    """Answers each prompt with the JSON it asks for; `extra` is put into every text."""
    max_tokens = timeout = None
    wrong = []

    def edit(self, system, prompt):
        return "no"

    def __init__(self, extra="", long=1, **own):
        self.extra, self.long, self.own, self.prompts, self.helpers = extra, long, own, [], []

    def generate(self, client, prompt, system=None, log=None):
        if system == C.CRITIC:
            return "or:openai/fake", json.dumps({"wrong": self.wrong})
        if system == C.TRANSLATE:
            return "or:openai/fake", urdu(prompt)
        if system in (C.MENDER,):
            self.helpers.append((system, prompt))
            return "or:openai/fake", self.edit(system, prompt)
        self.prompts.append((system, prompt))
        t = (WORDS * self.long + self.extra).strip()
        pts = [{"title": f"Baat number {i} ki wajah", "text": t} for i in "abcd"]
        names = re.findall(r"(?m)^\d+\. (.+?) \(", prompt)
        cut = len(names) - len(re.findall(r"(?m)^\d+\. ", prompt.split("\n\nLOWEST")[-1].split("SOURCES")[0]))
        got = {"headline": "Aik saaf baat jo sab ne nahi dekhi", "lead": t, "summary": t, "points": pts, "turning": t, "learn": t, "view": t, "change": t, "before": t, "causes": pts, "once": t, "meaning": t, "watch": pts[:2], "average": t, "explain": t, "engine": t,
               "for": pts[:3], "against": pts[:3], "record": t, "top": [{"company": n, "text": t} for n in names[:cut]], "low": [{"company": n, "text": t} for n in names[cut:]]}
        if "compare" in system or "compared" in system:
            got["companies"] = [{"company": n, "business": t, "years": [{"year": y, "title": "Hartal ka saal", "text": t} for y in range(2019, 2027)]} for n in re.findall(r"(?m)^(.+?) \([A-Z][^)]*\):$", prompt)]
        m = re.search(r"holds exactly these: (.+)", system)
        if m:
            got["companies"] = [{"company": n, "text": t} for n in m[1].split(", ")]
        return "or:openai/fake", json.dumps({**got, **self.own})


@pytest.fixture
def agent(tmp_path, monkeypatch):
    con = sqlite3.connect(tmp_path / "facts.db")
    con.execute("CREATE TABLE financials(company TEXT, fiscal_year INTEGER, metric TEXT, value REAL, status TEXT)")
    con.execute("CREATE TABLE company_sectors(company TEXT, ticker TEXT, cik INTEGER, sector TEXT, sic TEXT, industry TEXT)")
    names = {**Q.company_aliases(), "ups": Q.company_caps()["UPS"]}
    lib = sqlite3.connect(tmp_path / "reasons.db")
    lib.execute("CREATE TABLE reasons (company TEXT, year INTEGER, file TEXT, line TEXT, scope TEXT, whole INTEGER, direction TEXT, sentence TEXT, before TEXT, page INTEGER, pages TEXT, section TEXT)")
    for n, (sector, rev, g, m) in FIRMS.items():
        c = names[n.lower()]
        con.execute("INSERT INTO company_sectors VALUES (?,'',0,?,'','')", (c, sector))
        for y in range(2018, 2026):
            r = rev / (1 + g) ** (2025 - y) * (1 + .04 * (y % 3 - 1) * (y < 2025))
            ni = r * m * (1 - .06 * (2025 - y)) if n != "Boeing" or y == 2025 else -r * .06
            for k, v in (("revenue", r), ("net_income", ni), ("operating_cash_flow", ni * 1.3), ("capex", r * .03), ("total_liabilities", rev * (.3 if m > .1 else 1.8)), ("equity", rev * .4)):
                con.execute("INSERT INTO financials VALUES (?,?,?,?,'sec_verified')", (c, y, k, v * M))
            for line in ("revenue", "operating income", "net income"):
                lib.execute("INSERT INTO reasons VALUES (?,?,'f',?,'',1,'up',?,'',31,'31','Item 7')", (c, y, line, f"{n}'s {line} moved in {y} primarily due to a strike and higher material costs."))
    for x in (con, lib):
        x.commit()
        x.close()
    monkeypatch.setattr(RS, "DB", tmp_path / "reasons.db")

    def own(db, company, year):
        out = [{"concept": "IncomeTaxExpenseBenefit", "now": 397 * M, "before": 381 * M}]
        return out + ([{"concept": "GainLossOnDispositionOfAssets1", "now": 9566 * M, "before": None}] if (company, year) == ("Boeing", 2025) else [])
    monkeypatch.setattr(C.AY, "own_figures", own)
    return AG.Agent(str(tmp_path / "facts.db"))


def ask(agent, q, model=None):
    return T.answer(q, Search(), object(), model or Model(), Cache(), agent, log=lambda m: None)


ASKED = {"compare": "Boeing aur Apple ka 5 saal ka muqabla", "why": "2025 mein Boeing ka munafa kyun barha?", "sector": "Top 5 technology companies", "measure": "Average net margin of the technology sector", "invest": "Boeing mein invest karun ya nahi?"}


@pytest.mark.parametrize("kind", ASKED)
def test_each_question_gets_its_own_report_and_page(agent, kind):
    e = ask(agent, ASKED[kind])
    r = e["report"]
    assert r["kind"] == kind and r["headline"] and r["hero"]["kind"] == {"compare": "faces", "why": "steps", "sector": "map", "measure": "strip", "invest": "scales"}[kind]
    assert r["blocks"][-1]["type"] == "view" and not e["removed"] and len(e["answer"].split()) > 100
    text = P.page(e)
    data = json.loads(text.split('id="data">')[1].split("</script>")[0].replace("<\\/", "</"))
    assert len(data["trail"]) == 4 and data["blocks"] and data["sign"]


def test_routes(agent):
    kind = lambda q: (ask(agent, q) or {}).get("kind")
    assert kind("Should I invest in Apple or Dell?") == "compare_report" and kind("transportation: kis ko nuqsan ho raha hai") == "sector_report" and kind("Which sector grows fastest?") == "measure_report"
    assert kind("Is Apple above the sector average?") == "measure_report" and kind("What was Boeing's revenue in 2024?") is None and kind("dividends of computers") is None
    assert kind("tell me any five companies whose revenue increases recent year") == "sector_report" and kind("Why did Dell's revenue rise?") == "why_report"


def test_the_rule_behind_the_view(agent):
    f = {c: C.figures(agent, c) for c in ("Boeing", "Dell", "Nvidia")}
    assert [C.verdict(f[c]["checks"]) for c in ("Boeing", "Nvidia")] == ["no", "yes"] and f["Boeing"]["checks"][0][0] == "loss_without"
    assert C.verdict([("loss", -1, {})] + [("x", 1, {})] * 6) == "no" and C.verdict([("profit", 1, {}), ("growth", -1, {})]) == "wait"
    steps = dict(f["Boeing"]["steps"])
    assert steps["gain on selling a business or assets"] == 9566 * M and sum(steps.values()) == pytest.approx(f["Boeing"]["rows"][-1]["net_income"] - f["Boeing"]["before"])
    e = ask(agent, ASKED["invest"])
    assert e["report"]["blocks"][-1]["title"] == "Abhi invest na karein" and "aik dafa wala faida" in e["answer"]


def test_top_and_lowest(agent):
    e = ask(agent, ASKED["sector"])
    b = {x["id"]: x for x in e["report"]["blocks"]}
    top, low = [x["title"] for x in b["top"]["items"]], [x["title"] for x in b["low"]["items"]]
    assert "Nvidia" in top and "Intel" in low and len(top) == len(low) == 5 and not set(top) & set(low) and len(b["all"]["rows"]) == 12
    lost = {x["id"]: x for x in ask(agent, "transportation: kis ko nuqsan ho raha hai")["report"]["blocks"]}
    assert [x["title"] for x in lost["top"]["items"]] == ["Delta Air Lines"] and lost["top"]["title"] == "Kis ko nuqsan ho raha hai"
    grows = ask(agent, "whose earnings grow in transportation")["report"]["blocks"]
    assert "net income rose" in next(x for x in grows if x["id"] == "top")["note"]


def test_wrong_sentences_go(agent):
    e = ask(agent, ASKED["compare"], Model("Is par 77.77 billion lage. Munafa kisi aur wajah se barha [S99]. Dell deserves a Hold rating."))
    assert len(e["removed"]) > 10 and not re.search(r"77\.77|S99|Hold", e["answer"])
    other = ask(agent, ASKED["sector"], Model("Strike hui [S1]."))
    assert any("another company" in x for x in other["removed"])


def test_roman_urdu_slips_and_english_titles(agent):
    check = C.Check("$4 billion $66 billion $89 billion 8", "", [])
    assert check("Sales $4 billion se barhi.") == "Sales $4 billion barhi." and check("Sales $66 billion se barh kar $89 billion hui.") == "Sales $66 billion se barh kar $89 billion hui."
    assert check("Sales 8% se kam hui.") == "Sales 8% kam hui." and check("Sales $66 billion se kam hai.") == "Sales $66 billion se kam hai."
    assert check("Revenue $4 billion barhi.", change={"revenue": (1, 2)}) == "" and check("Revenue $4 billion gir gayi.", change={"revenue": (1, 2)})
    assert C.in_english({"years": [{"title": "Revenue surge and one-off profit"}, {"title": "Losses driven by program setbacks"}, {"title": "Hartal ka saal"}]})
    assert not C.in_english({"years": [{"title": "Wapsi, magar aik farokht se"}, {"title": "Global Services segment"}, {"title": "Hadsa aur hartal"}]})


def test_the_second_reading_mends_the_draft(agent):
    bad = "Sales strike ki wajah se barhi [S1]."
    m = Model(bad)
    m.wrong = [{"n": n, "why": "the source says fell"} for n in range(1, 91)]
    e = ask(agent, ASKED["why"], m)
    mend = [p for s, p in m.helpers if s == C.MENDER]
    assert mend and "the source says fell" in mend[0] and bad[:20] not in e["answer"] and any("the source says fell" in x for x in e["removed"])


def test_faults_that_python_sees():
    assert C.not_near("It owes 3.9x, close to the median of 0.9x") and not C.not_near("Its margin of 7.6% is close to the median of 7.5%") and not C.not_near("A margin of 5% ranks near the bottom, the median is close to 20%")
    assert T._assumes_other("Why did profit fall?", 1, 2) and not T._assumes_other("Why did profit rise?", 1, 2)


def test_other_words_find_the_saved_report(agent):
    cache, m = Cache(), Model()
    say = lambda q, model: T.answer(q, Search(), object(), model, cache, agent, log=lambda x: None)
    say("Boeing mein invest karun ya nahi?", m)
    again = Model()
    assert say("Kya mujhe Boeing mein invest karna chahiye?", again)["cached"] and again.prompts == []


def test_a_profit_is_no_loss(agent):
    e = ask(agent, ASKED["sector"], Model("The company posted a loss."))
    items = [x for b in e["report"]["blocks"] if b["id"] in ("top", "low") for x in b["items"]]
    assert all(("posted a loss" in x["text"]) == (x["title"] == "Intel") for x in items)


def test_a_short_break_of_the_line_loses_nothing(agent, monkeypatch):
    naps = []
    monkeypatch.setattr(C.time, "sleep", naps.append)

    class Shaky(Model):
        n = 0

        def generate(self, *a, **k):
            self.n += 1
            if self.n % 2:
                raise C.A.NetworkDown("x")
            return super().generate(*a, **k)
    assert ask(agent, ASKED["compare"], Shaky())["report"] and 3 in naps

    class Down(Model):
        def generate(self, *a, **k):
            raise C.A.NetworkDown("x")
    assert ask(agent, ASKED["compare"], Down())["error"] == "network"


def test_the_text_of_a_year_does_not_repeat_its_figures():
    assert C.without_opening("Revenue grew to $47.94 billion (+2%) and net income to $13.11 billion. A new price list helped [S1].") == "A new price list helped [S1]."
    assert C.without_opening("Sales rose 2% to $5 billion because of prices [S1]. Costs fell.").startswith("Sales rose") and C.FALSE_LOSS.search("A write-down contributed to the loss.")


def test_what_a_translation_may_not_do():
    bad = C.lost_in_translation
    en = "Profit fell to $2.4 billion because interest costs rose [S3]."
    assert bad(en, "Munafa kam ho kar $2.4 billion reh gaya, kyunke sood barh gaya [S3].") == (False, "")
    assert "nuqsan" in bad(en, "Company ko $2.4 billion ka nuqsan hua [S3].")[1] and bad(en, "Munafa kam hua [S3].") == (False, "a figure of the original is missing; keep it as digits") and "figures" in bad(en, "Munafa $3 billion reh gaya [S3].")[1] and "addresses" in bad(en, "Aap dekhein ke munafa $2.4 billion reh gaya [S3].")[1] and "tags" in bad(en, "Munafa $2.4 billion reh gaya.")[1]
    assert bad(en, en)[0] and bad(en, "Munafa $2.4 billion reh gaya jo ample hai [S3].") == (False, "these words are English: ample; say them in Roman Urdu")
    rep = {"a": C.Said(en), "b": ["Sales", C.Said("iPhone")], "n": 3}
    assert C.said_in(rep) == [en, "iPhone"] and C.put_in(rep, {en: "x"}) == {"a": "x", "b": ["Sales", "iPhone"], "n": 3}


def test_errors_of_the_first_seventeen_answers():
    rows = [{"year": 2022, "net_income": 5.56}, {"year": 2023, "net_income": 2.44}]
    srcs = [{"tag": "S1", "year": 2023, "company": "Dell", "company_key": "Dell"}]
    c = C.Check("56 2.44 6 17.2 8.7 4.85 2023", "", srcs, {"Dell": rows}, tax=-1, growth=("6.4", "17.2"))
    for wrong in ("Dell posted a loss of $2.44 billion in 2023.", "Revenue growth of 6% lags the sector's 17.2% average.", "A strong dollar lifted product gross margin.", "A lower tax rate also helped.", "The provision for income taxes fell to $4.85 billion."):
        assert c(wrong, own=True) == "", wrong
    for right in ("Profit fell to $2.44 billion in 2023.", "Growth of 8.7% a year stays below the median of 17.2%.", "It avoided a loss in 2023.", "Higher taxes cut into the profit.", "A stronger dollar cut foreign sales."):
        assert c(right, own=True) == right, right
    assert c("Profit rose [facts].", own=True) == "Profit rose." and c.items([{"title": "Lower effective tax rate", "text": "It directly lifted net income."}], own=True) == []
    assert T.W.CRYPTIC.search("The lower benefits in 2025 were primarily due to lower expected return on plan assets.")


def test_what_the_model_would_get_is_free(agent):
    for q in ASKED.values():
        text = T.answer(q, Search(), None, None, None, agent)
        assert isinstance(text, str) and "FACTS" in text and "[S1]" in text


def test_no_model(agent):
    class Off(Model):
        def generate(self, *a, **k):
            raise C.A.DailyQuota("x")
    e = ask(agent, ASKED["why"], Off())
    assert e["error"] == "no_model" and e["citations"] == [] and P.TEXT[True].keys() == P.TEXT[False].keys()


def test_the_newest_cheap_model_of_each_family():
    import try_models as M
    m = lambda i, a, b, t: {"id": i, "created": t, "pricing": {"prompt": str(a / 1e6), "completion": str(b / 1e6)}}
    got = M.candidates([m("openai/gpt-oss-120b", .1, .5, 1), m("openai/gpt-oss-120b:free", 0, 0, 2), m("anthropic/claude-haiku-4.5", 1, 5, 3), m("anthropic/claude-haiku-5.5", .1, .5, 4), m("google/gemini-9-pro", 4, 20, 9),
                        m("google/gemini-4-flash", .25, 1, 5), m("google/gemini-3-flash", .2, 1, 4), m("google/gemini-4-flash-image", .2, 1, 9)])
    assert [x[0] for x in got] == ["openai/gpt-oss-120b", "anthropic/claude-haiku-5.5", "google/gemini-4-flash"]


def test_the_writers_of_the_reports(monkeypatch):
    monkeypatch.delenv("REPORT_MODELS", raising=False)
    chain = C.writers(C.A.Clients(groq_key="g", openrouter_key="o"))
    assert chain.models[0].startswith("or:deepseek/") and len(chain.models) == 3 and C.writers(C.A.Clients(groq_key="g")) is None
    monkeypatch.delenv("REPORT_MODELS", raising=False)


def test_no_example_names_a_real_company():
    assert "Dell" not in C.STYLE and "AI" not in C.STYLE.split("Not like this")[1]


def test_translation_groups_at_the_same_time_and_titles_without_a_dot():
    class Pen:
        max_tokens = timeout = None
        models = ["x"]

        def generate(self, client, prompt, system=None, log=None):
            return "x", json.dumps({k: "Ye hai " + v + "." for k, v in json.loads(prompt).items()})
    rep = {"t": [C.Said(f"Title {i}") for i in range(3)], "x": [C.Said(f"The customers of shop {i} " + "bought very many good things there. " * 40) for i in range(5)]}
    got, left = C.in_roman_urdu(rep, None, Pen(), Cache(), lambda m: None)
    assert left == 0 and got["t"][0] == "Ye hai Title 0" and all(x.startswith("Ye hai The customers") for x in got["x"])


def test_the_finished_report_speaks_one_language_and_not_about_itself():
    s = C.smoothed({"a": C.Said("Profit rose. The text does not say why. Sales grew pichle saal."), "b": "pichle saal"}, False)
    assert s == {"a": "Profit rose. Sales grew last year.", "b": "pichle saal"}
    assert C.smoothed(C.Said("The rule that decides this view looks at cash. In the pichle saal it rose. Pichle"), False).startswith("This view rests on cash. ")
    assert C.smoothed(C.Said("Haan, main paisa lagaunga."), True) == "Haan, numbers invest karne ke haq mein hain."
    assert C.W.tidy("Sales grew last year.") == "Sales grew last year."


def test_translating_thinks_little_and_the_price_is_counted():
    A = C.A
    body = lambda: json.loads(A._groq_request("k", "deepseek/x", "p", "s", False, A.OPENROUTER_URL).data)
    assert "reasoning" not in body() and body()["usage"] == {"include": True}
    seen = []

    class Pen:
        def generate(self, *a, **k):
            seen.append(body()["reasoning"]["effort"])
            return "x", "{}"
    C.lightly(Pen(), None, "p")
    assert seen == ["low"] and "reasoning" not in body()


def test_every_year_must_be_every_year():
    rows = [{"year": y, "revenue": r, "net_income": 1.0, "fcf": 1.0} for y, r in ((2020, 10.6), (2021, 12.5), (2022, 14.9), (2023, 14.7), (2024, 14.5), (2025, 14.1))]
    c = C.Check("", "", [{"tag": "S1", "year": 2025, "company": "CSX", "company_key": "CSX"}], {"CSX": rows, "Delta_Air_Lines": rows})
    bad = lambda s, who=None: c.not_every_year(s, who)
    assert bad("CSX's sales fell in each of the last four years.") and not bad("CSX's sales fell in each of the last three years.")
    assert not bad("CSX's sales have fallen every year since 2022.") and bad("CSX's sales have fallen every year since 2021.")
    assert not bad("Sales fell in each of the last four years.") and bad("Sales fell in each of the last four years.", "CSX")
    assert not bad("CSX's sales grew 5.9% a year over five years.") and not bad("CSX's sales fell almost every year for four years.")
    assert bad("CSX's sales fell every year for five years.") and not bad("Profit from sales fell for four years at CSX.")


def test_a_busy_first_writer_is_asked_again(monkeypatch):
    A, seen = C.A, []

    def call(key, model, *a):
        seen.append(model)
        if len(seen) < 3:
            raise A.Busy(model, 5)
        return "text"
    monkeypatch.setattr(A, "call_groq", call)
    monkeypatch.setattr(A.time, "sleep", lambda s: None)
    chain = A.ModelChain(["or:cheap", "or:dear"])
    chain.patient = 3
    client = type("X", (), {"openrouter_key": "k"})()
    assert chain.generate(client, "p", log=lambda m: None) == ("or:cheap", "text") and seen == ["cheap"] * 3


def test_a_ranking_text_agrees_with_its_table():
    c = C.Check("5.2 4.8 2.5 13.2 12.4", "", [{"tag": "S1", "year": 2025, "company": "Boeing", "company_key": "Boeing"}])
    c.table = [{"company": "Dollar_General", "name": "Dollar General", "growth": .048, "last": .052, "margin": .035}, {"company": "Amazon", "name": "Amazon", "growth": .132, "last": .124, "margin": .108},
               {"company": "Costco", "name": "Costco", "growth": .105, "last": .082, "margin": .029}]
    assert c("Growth has slowed from 5.2% a year to 4.8%.", company="Dollar_General", own=True) == ""
    assert c("Amazon and Costco both grew faster last year than over the five years.", own=True) == ""
    assert c("It has the thinnest margin in the group.", company="Dollar_General", own=True) == "" and c("It has the thinnest margin in the group.", company="Costco", own=True)
    assert c("Its profit margin is the thinnest in this group.", company="Amazon", own=True) == "" and c("Amazon has the highest margin in the group.", own=True)
    assert c("Growth is slowing.", company="Amazon", own=True) and c("Cloud growth has slowed.", company="Dollar_General", own=True)
    change = {"revenue": (95.0, 100.0)}
    assert c("Sales grew 4.8% a year, but fell last year.", change=change, own=True) and not c("Sales grew last year.", change=change, own=True)
    assert c("Best Buy sells electronics.", own=True) and not c("We say Buy here.", own=True)


def test_an_unreadable_draft_goes_on_with_little_thinking_and_then_the_next_writer():
    import threading
    import check_all as K
    A, seen = C.A, []

    class Pen(A.ModelChain):
        def generate(self, client, prompt, **k):
            seen.append((self.models[0], getattr(A.LIGHT, "on", False), self.max_tokens))
            return self.models[0], '{"lead": "Fine."}' if self.models[0] == "or:b" else '{"lead": "Fi'
    lock = threading.Lock()
    for chain in (Pen(["or:a", "or:b"]), K.Turns(Pen(["or:a", "or:b"]), lock)):
        seen.clear()
        with lock:
            got, used, _, _ = C.write(None, chain, type("N", (), {"get": lambda s, k: None, "put": lambda s, k, v: None})(), "s", "p", lambda m: None, False, lambda: C.Check("", "", []), [], "")
        assert got["lead"] == "Fine." and used == "or:b" and chain.models == ["or:a", "or:b"]
        assert seen[:3] == [("or:a", True, 20000), ("or:a", False, 20000), ("or:b", False, 20000)]


def test_a_question_about_sectors_is_answered_with_every_sector(agent):
    r = ask(agent, "Which sector grows fastest?")["report"]
    b = {x["id"]: x for x in r["blocks"]}
    rows = [row[0]["t"] for row in b["all"]["rows"]]
    assert len(rows) >= 2 and [x["title"] for x in b["top"]["items"]] == rows and r["headline"].startswith(rows[0])
    assert [x["id"] for x in r["blocks"]][:4] == ["summary", "average", "all", "top"] and all(len(x["figures"]) == 2 for x in b["top"]["items"])
    slow = ask(agent, "Which sector grows slowest?")["report"]
    assert slow["headline"].startswith(rows[-1]) and T.sector_headline("margin", "A", "B", 10, False, False) == "A keeps the most of each sale"
    assert T.sector_headline("growth", "A", "B", 2, False, False) == "A grows faster than B" and T.sector_headline("growth", "A", "B", 9, False, False) == "A is the fastest-growing sector"


def test_the_first_words_answer_the_question(agent):
    e = ask(agent, "Is Apple's net margin above the sector average?")
    first = e["report"]["blocks"][0]["lead"]
    assert re.match(r"(Yes|No)\. Apple's net margin is .*(above|below) the Technology average of", first)
    flipped = ask(agent, "Is Apple's net margin below the sector average?")["report"]["blocks"][0]["lead"]
    assert first[:3].strip(". ") != flipped[:3].strip(". ")
    assert "Why it stands there" in e["answer"]
    lost = ask(agent, "Which transportation companies are losing money?")["report"]
    assert lost["headline"] == "Delta Air Lines is the only one losing money" and lost["blocks"][0]["lead"].startswith("Delta Air Lines had a loss")
    row = lambda n, v: {"name": n, "net_income": v}
    head, first = T.ranking_answer("loss", "Energy", [row("A", 1e9)] * 10, [row("A", 1e9)], [])
    assert head == "None of these companies is losing money" and first.endswith("A made the smallest profit, $1.00 billion.")
    assert T.ranking_answer("growth", "Energy", [row(c, 1) for c in "ABCDEF"], [row(c, 1) for c in "ABCDE"], [])[0] == "A, B and C grow fastest"
    assert "average net margin" in ask(agent, ASKED["measure"])["report"]["headline"]


def test_amounts_have_units_and_the_slowest_is_the_slowest():
    c = C.Check("5,103 6,656.4 14.3", "", [])
    assert c("Costs were $5,103 in 2025.", own=True) == "" and c("Sales rose to $6,656.4 million.", own=True) and c("Costs were $5,103 million.", own=True)
    c.table = [{"company": "Salesforce", "name": "Salesforce", "growth": .143, "last": .096, "margin": .18}, {"company": "Dell", "name": "Dell", "growth": .055, "last": .188, "margin": .05}, {"company": "Intel", "name": "Intel", "growth": -.075, "last": -.005, "margin": -.005}]
    assert c("Its sales grew 14.3% a year, the slowest among the profitable companies here.", company="Salesforce", own=True) == "" and c("It is the slowest in the group.", company="Intel", own=True)
    assert c("Dell's growth slowed sharply last year.", own=True) == "" and c("It is among the slowest in the group.", company="Salesforce", own=True)


def test_a_long_run_writes_again_what_a_substitute_wrote():
    A, store = C.A, {}

    class Pen(A.ModelChain):
        def generate(self, client, prompt, **k):
            return self.models[0], '{"lead": "New."}'
    cache = type("N", (), {"get": lambda s, k: store.get(k), "put": lambda s, k, v: store.update({k: v})})()
    go = lambda chain: C.write(None, chain, cache, "s", "p", lambda m: None, False, lambda: C.Check("", "", []), [], "")
    chain = Pen(["or:a", "or:b"])
    assert go(chain)[0]["lead"] == "New."
    key = next(iter(store))
    store[key] = {"text": '{"lead": "Old."}', "model": "or:b"}
    assert go(chain)[0]["lead"] == "Old."
    chain.patient = 3
    assert go(chain)[0]["lead"] == "New." and store[key]["model"] == "or:a"
    store[key] = {"text": '{"lead": "Old."}', "model": "or:b", "last_try": True}
    assert go(chain)[0]["lead"] == "Old."
    assert C.smoothed(C.Said("The verdict follows a fixed checklist. Costco passes."), False) == "Costco passes."


def test_a_margin_that_moved_without_the_daily_business():
    row = lambda rev, op, net: {"revenue": rev, "operating_income": op, "net_income": net}
    carlisle = {2024: row(100, 22.9, 26.2), 2025: row(100, 20.0, 14.8)}
    assert "26.2% to 14.8%" in T.below_the_line(carlisle, [2024, 2025])[0]
    assert "about as high" in T.below_the_line({2024: row(100, 18.8, 15.0), 2025: row(100, 16.7, 16.2)}, [2024, 2025])[0]
    assert T.below_the_line({2024: row(100, 12, 9.3), 2025: row(100, 11, 8.6)}, [2024, 2025]) == []
    hershey = {2024: row(100, 25.9, 19.8), 2025: row(100, 12.3, 7.6)}
    assert T.below_the_line(hershey, [2024, 2025]) == [] and T.below_the_line({2024: {"revenue": 1, "net_income": 1}, 2025: row(1, 1, 1)}, [2024, 2025]) == []


def test_small_amounts_need_units_and_nothing_is_said_twice():
    c = C.Check("6.5 45.6 1.53 20.50", "", [])
    assert c("Better prices added $6.5 to profit.", own=True) == "" and c("It took a $45.6 charge.", own=True) == ""
    assert c("It added $6.5 million.", own=True) and c("It earned $1.53 per share.", own=True) and c("It keeps $20.50 of each sale.", own=True)
    S = C.Said
    line = "It spent more on new products because of more staff and related costs [S1]."
    got = C.no_repeats({"a": S("Apple sells phones. " + line), "b": [S(line + " Watch whether those costs keep rising."), S(line)], "c": "x"})
    assert got == {"a": "Apple sells phones. " + line, "b": ["Watch whether those costs keep rising.", line], "c": "x"}
    assert C.smoothed(S("The profit is thin. No filing identifies the item."), False) == "The profit is thin."


def test_only_the_gain_itself_is_a_gain():
    M = 1e6
    row = {"year": 2026, "net_income": 16050 * M, "revenue": 87030 * M}
    said = lambda t, r=row: [o["amount"] / M for o in C.said_one_off([{"year": 2026, "text": t}], r, 4000 * M)]
    assert said("a gain on the sale of the Argentina business, and operating income of $19.5 billion") == [] == said("Gains on the sale of brands offset costs; net sales were $19,500 million.")
    assert said("a gain on the sale of the unit for cash proceeds of $19.5 billion") == [] == said("a gain of $9,400 million in 2025 on the sale of Hulu")
    assert said("a pre-tax gain of $9,400 million related to the sale of our interest in Hulu") == [9400] == said("a $9.4 billion gain on the sale of Hulu")
    assert said("We recorded a gain on aircraft sale-leaseback transactions of $9.4 billion") == []
    assert said("Sales fell. Upon closing, we expect to recognize an estimated pre-tax gain of $9.4 billion on the sale of the unit.") == []


def test_small_slips_of_the_long_reading():
    c = C.Check("405.6 6.5 414.3", "", [], {"Texas_Roadhouse": [{"year": 2024, "net_income": 444.1e6, "revenue": 5e9}, {"year": 2025, "net_income": 414.3e6, "revenue": 5.9e9}]})
    assert c("Profit fell 6.5% to $405.6 million last year.", own=True) == "" and c("Profit fell 6.5% to $414.3 million last year.", own=True) and c("Profit from the daily business fell 6.5% to $405.6 million.", own=True)
    c = C.Check("", "", [])
    assert c("It owes 77.7 times the money. So a downturn would be easier to survive.", own=True) == "A downturn would be easier to survive."
    assert C.smoothed(C.Said("It made a profit. The sources here do not say why that matters."), False) == "It made a profit."
    A = C.A
    assert A.clean_answer("It was **$2.22 billion ($2,215,543,000 thousand ($2,215.54 billion))** [D1].") == "It was **$2.22 billion ($2,215,543,000)** [D1]."
    assert "$39,000,966 thousand" in A.clean_answer("It was $39,000,966 thousand [D1].")
    src = [{"tag": "D1", "rows": [{"company": "Home Depot", "metric": "revenue", "fiscal_year": 2024, "value": 152669e6}]}]
    assert "$152.67 billion" in A.known_number("What was Home Depot's revenue in fiscal 2024?", A.NOT_STATED, src)
    assert A.known_number("What was Home Depot's revenue from Pro customers in fiscal 2024?", A.NOT_STATED, src) == A.NOT_STATED


def test_advice_begins_with_yes_no_or_not_yet(agent):
    lead = ask(agent, "Should I invest in Boeing?")["report"]["blocks"][0]["lead"]
    assert lead.startswith("No, do not invest now.")


def test_the_list_of_gains_names_its_source(agent, monkeypatch, capsys):
    import check_all as K
    monkeypatch.setattr(K.R, "Retriever", lambda *a: Search())
    K.gains(agent)
    assert "Boeing, FY2025: $9.57 billion in the SEC data -> gain" in capsys.readouterr().out


def test_what_the_reading_of_all_why_answers_found():
    """1 Jan 2027: last year's gains counted in this year, losses on a sale shown as gains, and true sentences about last year's tax taken out."""
    M = 1e6
    row = {"year": 2019, "net_income": 136.9 * M, "revenue": 1709 * M}
    said = lambda t: [o["amount"] / M for o in C.said_one_off([{"year": 2019, "text": t}], row, 34.6 * M)]
    assert said("It fell due to the prior year $450.0 million gain recorded on the sale of our interest in Inspire Brands.") == []
    assert said("In 2015, the Company sold the business. Income included the pre-tax gain on sale of the unit of $150 million.") == []
    assert said("In 2019 the Company sold the business. Income included the pre-tax gain on sale of the unit of $150 million.") == [150]
    gain = {"what": "gain on selling a business or assets", "amount": 240 * M, "before_tax": 360 * M, "without": 120 * M}
    lost = C.signed([gain], [{"year": 2025, "text": "The loss on divestiture of $240 in fiscal year 2024 reflected the loss on the divestiture of the Argentina business"}], 2024)
    assert lost[0]["amount"] == -240 * M and lost[0]["without"] == 600 * M and lost[0]["what"].startswith("loss")
    assert C.signed([gain], [{"year": 2024, "text": "a loss on the sale of the Russian business"}], 2024) == []
    assert C.signed([gain], [{"year": 2024, "text": "a gain on the sale of the unit"}], 2024) == [gain] == C.signed([gain], [], 2024, True) and C.signed([gain], [], 2024) == []
    c = C.Check("", "", [], tax=-1)
    c.prior = 2020
    for kept in ("Net income fell due to a one-time tax benefit that did not repeat.", "The one-time tax benefit in 2020 is gone.", "Profit before tax fell only a little.", "Income tax took $1.75 billion more than the year before."):
        assert not c.against_tax(kept), kept
    for gone in ("A lower tax rate helped the gain.", "Tax fell compared with the year before and lifted profit.", "The tax rate was lower than in 2020, which helped."):
        assert c.against_tax(gone), gone
    assert C.smoothed(C.Said("The figure is smaller; the filing does not name it here."), False) == "The figure is smaller."
    assert C.A.clean_answer("It was **$2.22 billion ($2,215,543,000 (thousand))** [D1].") == "It was **$2.22 billion ($2,215,543,000)** [D1]."


def test_what_the_reading_of_38_company_reports_found(monkeypatch):
    """1 Jan 2027: whole dollars of D1 called thousands, a debt text without its figure, sentences about the evidence instead of the company."""
    monkeypatch.setattr(C.A, "_filing_unit_of", lambda s: "thousands")
    assert C.A.fix_filing_units("It was $2.22 billion ($2,215,543,000) [D1].", []) == "It was $2.22 billion ($2,215,543,000) [D1]."
    assert C.A.fix_filing_units("It was $5,238,726 [S1].", []) == "It was $5,238,726 thousand ($5.24 billion) [S1]."
    checks = [("debt", 1, {"a": 0.7, "b": 1.2})]
    items = C.debt_text([{"title": "Low debt", "text": C.Said("That gives it room.")}, {"title": "Cash", "text": C.Said("That helps.")}], checks)
    assert items[0]["text"] == "It owes 0.7 times the owners' money, while the company in the middle of its sector owes 1.2 times. That gives it room." and items[1]["text"] == "That helps."
    say = lambda t: str(C.smoothed(C.Said(t), False))
    assert say("It fell by 200 hundredths of a percentage point.") == "It fell by 2 percentage points."
    assert say("The fixed view is yes.") == "The view is yes." and say("Sales fell in FY2020-and profit grew.") == "Sales fell in FY2020, and profit grew."
    assert say("It sells gas. The source excerpt does not describe its customers.") == "It sells gas."
    assert say("It turns sales into cash; the available facts do not support saying it owes less.") == "It turns sales into cash."
    c = C.Check("", "", [], tax=-1)
    c.prior = 2024
    assert c.against_tax("Tax took less from profit than the year before, mainly because of the sale in the prior year.")


def test_what_the_reading_of_the_next_company_reports_found(monkeypatch):
    """1 Jan 2027: a loss sentence of the next year, amounts of a table in thousands, "the fixed test", a business sold as the reason of a year."""
    monkeypatch.setattr(C.A, "filing_units", lambda: {("NORDSON", 2020): "thousands"})
    src = [{"tag": "S1", "year": 2020, "company_key": "NORDSON", "text": "a charge of $87,371 and $25,000"}]
    c = C.Check("87,371 25,000 200", "", src)
    assert c("Profit fell because of a charge of $87,371 [S1].") == "Profit fell because of a charge of $87.4 million [S1]."
    assert c("It paid a grant of $25,000 [S1].") == "" and c("It had a total loss of $200 on an investment [S1].") == ""
    say = lambda t: str(C.smoothed(C.Said(t), False))
    assert say("The fixed test gives Carlisle a yes. It passes all of those tests.") == "The figures give Carlisle a yes. It does well on the figures."
    assert say("Good. this view looks at profit. The figures says wait.") == "Good. This view looks at profit. The figures say wait."
    assert say("Nothing in the test counts against it.") == "Nothing in the figures counts against it."
    assert say("It fell. The drop is explained by the factors in the FACTS bridge.") == "It fell."
    raw = {2021: {"net_income": 1.15e9, "revenue": 5.8e9}, 2022: {"net_income": 4.54e9, "revenue": 5.4e9}}
    monkeypatch.setattr(C.W, "sold_business", lambda *a: (0.28e9, 3.56e9))
    assert C.sold_step("", "Roper", 2022, raw) == pytest.approx(3.28e9)
    monkeypatch.setattr(C.W, "sold_business", lambda *a: (0, -0.5e9))
    assert C.sold_step("", "Roper", 2022, raw) is None


def test_a_minus_under_gain_is_a_loss(monkeypatch):
    """The list of gains (1 Jan 2027) had no Clorox, Global Payments or Darden in it: their figures are negative, and the report printed the amount under the word gain."""
    rows = {2024: {"net_income": 280e6, "revenue": 7093e6}}
    monkeypatch.setattr(C.W, "income_tax", lambda *a: (0, 80e6))
    figure = lambda concept, v: monkeypatch.setattr(C.AY, "own_figures", lambda *a: [{"concept": concept, "now": v}])
    figure("GainLossOnSaleOfBusiness", -240e6)
    o = C.one_offs("", "Clorox", 2024, rows)[0]
    assert o["what"].startswith("loss") and o["without"] == pytest.approx(600e6)
    figure("GainLossOnSaleOfBusiness", 240e6)
    assert C.one_offs("", "Clorox", 2024, rows)[0]["what"].startswith("gain")
    gain = {"what": "gain on selling a business or assets", "amount": 1.9e9, "before_tax": 1e9, "without": -0.9e9}
    words = [{"year": 2023, "text": "a gain on the sale of a small unit. The Company recorded a loss on the assets held for sale of Worldpay"}]
    assert C.signed([gain], words, 2023) == [] and C.signed([gain], words, 2023, True) == [gain]


def test_what_the_reading_of_the_comparisons_found():
    """1 Jan 2027, evening: a name cut in two, sentences that hang on a removed one, a true loss on investments taken out."""
    assert C.sentences("Costs rose on the Delbert D. Black destroyer [S1]. Sales fell.") == ["Costs rose on the Delbert D. Black destroyer [S1].", "Sales fell."]
    hangs = "Revenue fell to $334 billion and net income to $36 billion. So profit fell faster than revenue."
    assert C.without_opening(hangs) == hangs
    c = C.Check("3.8", "", [], rows={"Walmart": [{"year": 2021, "net_income": 13.5e9, "revenue": 559e9}, {"year": 2022, "net_income": 13.7e9, "revenue": 573e9}]})
    assert not c.false_loss("The company made a profit that year, even though falling stock prices caused a loss of $3.8 billion.", 2022, "Walmart")
    assert not c.false_loss("Falling prices of its investments led to a net loss of $3.8 billion on them.", 2022, "Walmart")
    assert c.false_loss("Walmart reported a loss of $2.4 billion.", 2022, "Walmart")
    assert C.smoothed(C.Said("Technology comes first, and Energy comes next and last."), False) == "Technology comes first, and Energy comes second."


def test_what_the_reading_of_all_659_answers_found(monkeypatch):
    """1 Jan 2027, after the first run in which every company has an answer from every tool."""
    say = lambda t: str(C.smoothed(C.Said(t), False))
    assert say("A figures decides the answer: profit. But the figures still says no for it.") == "The figures decide the answer: profit. But the figures still say no for it."
    assert say("Nothing in the figures weighs against it.") == "Nothing in the figures weighs against it."
    assert say("The verdict follows a fixed test: profit and growth. The fixed decision test asks for more.") == "The verdict rests on these points: profit and growth. This view asks for more."
    assert say("Sales shrink -7.5% a year, and eBay keeps $18.30 of every sale.") == "Sales shrink 7.5% a year, and eBay keeps $18.30 of every $100 of sales."
    assert say("Its free cash flow was a loss of $4.95 billion. It added $1,214 million [S3][26].") == "Its free cash flow was a shortfall of $4.95 billion. It added $1.21 billion [S3]."
    assert say("It kept 23.6%. That gap is there.") == "It kept 23.6%." and say("Sales grew 1.1% a year, second lowest.") == "Sales grew 1.1% a year."
    monkeypatch.setattr(C.A, "filing_units", lambda: {})
    src = [{"tag": "S1", "year": 2025, "company_key": "Marathon Petroleum", "text": "costs decreased $6.69 billion, fully depreciated, 7.0 18.3"}]
    c = C.Check("6.69 7.0 18.3", "", src)
    c.table = [{"company": k, "name": n, "growth": g, "last": g, "margin": m} for k, n, g, m in (("Amazon", "Amazon", 13.2, 10.8), ("Ebay", "eBay", 4.5, 18.3), ("Target", "Target", 2.3, 3.5))]
    assert c("Costs fell by $6.69 billion, largely because some refining equipment was fully depreciated [S1].") == ""
    assert c("The average is 7.0% because Amazon's very large profit pulls it up.", own=True) == ""
    assert c("The average is 7.0% because eBay's margin of 18.3% pulls it up.", own=True) != ""
    assert c("The average growth is higher because Amazon grew so fast that it lifts it.", own=True) != ""
    assert c("profit fell [1].", own=True) == "Profit fell [S1]."


def test_the_result_before_tax_counts_the_part_of_outside_owners(monkeypatch):
    """Comcast FY2022: $5.37 billion of its own and a loss of $0.45 billion of outside owners, tax $4.36 billion: $9.28 billion before tax, not $9.73."""
    figures = [{"concept": k, "now": v, "before": v} for k, v in (("ProfitLoss", 4.925e9), ("NetIncomeLoss", 5.370e9), (C.AY.TAX, 4.359e9), ("GoodwillImpairmentLoss", 8.583e9))]
    monkeypatch.setattr(C.AY, "own_figures", lambda *a: figures)
    o = C.one_offs("", "Comcast", 2022, {2022: {"net_income": 5.370e9, "revenue": 121.4e9}})[0]
    assert round(o["before_tax"] / 1e9, 2) == 9.28 and round(o["without"] / 1e9, 2) == 17.87
    figures[0]["now"] = 5.369e9
    assert round(C.one_offs("", "Comcast", 2022, {2022: {"net_income": 5.370e9, "revenue": 121.4e9}})[0]["before_tax"] / 1e9, 2) == 9.73


def test_remarks_about_the_filing_are_taken_out_and_the_rest_stays():
    """Found while reading all comparisons (1 Jan 2027)."""
    say = lambda s: str(C.smoothed(C.Said(s), False))
    assert say("Sales grew 5% [S1]. The available filing text does not explain that drop.") == "Sales grew 5% [S1]."
    assert say("ConocoPhillips also moved from a loss to a profit that year, though the excerpt gives no reason.") == "ConocoPhillips also moved from a loss to a profit that year."
    assert say("Costs rose, and the account does not name a sales driver [S1]. Cash fell.") == "Costs rose [S1]. Cash fell."
    assert say("Carlisle owes 2.5 times the owners' money. No debt figure is given for the company in the middle of their sector.") == "Carlisle owes 2.5 times the owners' money."
    assert say("The verdict comes from a figures: profit and cash.") == "The verdict comes from the figures: profit and cash."
    assert say("The decided call on both is yes.") == "This view on both is yes."
    assert say("No figure in the report weighs against it.") == "No figure in the report weighs against it."


def test_a_sentence_about_one_company_does_not_stand_on_the_filing_of_another():
    """Ametek got the licence fees of Graco in the Industrials average (1 Jan 2027)."""
    srcs = [{"tag": "S1", "company": "Ametek", "company_key": "ametek", "year": 2025, "text": "sales"}, {"tag": "S2", "company": "Graco", "company_key": "graco", "year": 2025, "text": "license fees"}]
    check = C.Check("", "", srcs)
    assert check("Ametek's segment gain came from upfront license fees [S2].", own=True) == ""
    assert "another company" in check.gone[0]
    assert check("Graco's segment gain came from upfront license fees [S2].", own=True)
    assert check("Ametek and Graco both bought businesses [S1][S2].", own=True)
    assert check("Higher demand at Ametek helped [S2].", own=True)      # a customer may be named inside the sentence


def test_an_amount_that_lost_its_million():
    check = C.Check("costs were $5.10 billion, $39 less; a barrel cost $12 less", "", [{"tag": "S1", "company": "Emerson Electric", "company_key": "emerson", "year": 2025, "text": ""}])
    assert check("Selling costs were $5.10 billion, $39 less than in 2024 [S1].", own=True) == ""
    assert check("Profit was $12 less than before per barrel [S1].", own=True)


def test_both_above_the_middle_must_be_true_of_both():
    """Meta owes 0.7 times, the middle company 0.9 (1 Jan 2027)."""
    check = C.Check("", "", [])
    check.against_middle = {"debt": [(0.91, 0.9), (0.7, 0.9)], "margin": [(0.21, 0.196), (0.30, 0.196)]}
    said = "Both are above the middle company in their sector."
    assert not check.items([{"title": "Debt and safety", "text": said}], own=True)
    assert check.items([{"title": "Profit", "text": said}], own=True)


def test_what_the_comparison_with_the_sources_found(monkeypatch):
    """Every sourced sentence of the 549 reports was laid beside its source (2 Jan 2027)."""
    monkeypatch.setattr(C.A, "fiscal_naming_info", lambda: ({"depot"}, {}))
    src = lambda tag, year, text, co="cola": {"tag": tag, "company": co.title(), "company_key": co, "year": year, "text": text}
    check = C.Check("", "fell 2% 11% 9% 5%", [
        src("S1", 2024, "The decrease in operating income was primarily driven by higher commodity costs and an unfavorable foreign currency exchange rate impact of 11%."),
        src("S2", 2024, "Net sales fell due to an unfavorable foreign currency exchange rate impact of 5%."),
        src("S3", 2025, "The increase in net sales for fiscal 2024 was driven by an extra week.", "depot"),
        src("S4", 2025, "Net sales for fiscal 2025 rose more than in fiscal 2024.", "depot")])
    check.given |= {2.0, 11.0, 9.0, 5.0, 2024.0, 2025.0}
    assert check("A stronger dollar took 11% off the value of foreign sales [S1].") == ""
    assert check("A stronger dollar took 11% off profit from the daily business [S1].")
    assert check("A stronger dollar took 5% off the value of foreign sales [S2].")
    assert "fiscal 2025" in check("In fiscal 2024, sales increased because an extra week helped [S3].")
    assert "fiscal 2024" in check("In fiscal 2024, sales were lower [S4].")
    monkeypatch.setattr(C.A, "fiscal_naming_info", lambda: (set(), {}))
    check = C.Check("2024", "", [src("S3", 2025, "The plan of fiscal 2024 cut costs.", "taketwo")])      # Take-Two names a year by its end, like us
    assert "fiscal 2024" in check("The plan started in fiscal 2024 [S3].")
    check.table = [{"company": "nike", "name": "Nike", "growth": .008, "last": .002, "margin": .067}]
    assert check.other_growth("Last year revenue fell 2% as Greater China weakened.", "nike")
    assert not check.other_growth("Without currency moves, revenue fell 2%.", "nike")
    assert not check.other_growth("Sales grew just 0.8% a year.", "nike")


def test_an_example_must_hold_for_both_companies():
    """Ametek shared the licence fees of Graco in one sentence (2 Jan 2027)."""
    srcs = [{"tag": "S1", "company": "Graco", "company_key": "graco", "year": 2025, "text": "upfront license fees and acquisitions"},
            {"tag": "S2", "company": "Ametek", "company_key": "ametek", "year": 2025, "text": "sales rose on acquisitions"}]
    check = C.Check("", "", srcs)
    assert check("Graco and Ametek both got help from items such as license fees [S1][S2].", own=True) == ""
    assert check("Graco and Ametek both got help from deals such as acquisitions [S1][S2].", own=True)
