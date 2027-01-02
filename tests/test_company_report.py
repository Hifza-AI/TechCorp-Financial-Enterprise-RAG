"""The report on one company: Python finds the one-off item and the place in the sector, the model writes JSON, wrong sentences go. No network."""
import json
import sqlite3

import pytest

import agent as AG
import company_report as C
import reasons as RS
import report_page as P

M = 1e6
BOEING = {2019: (76559, -636), 2020: (58158, -11873), 2021: (62286, -4202), 2022: (66608, -4935), 2023: (77794, -2222), 2024: (66517, -11817), 2025: (89463, 2235)}
YEARS = {"years": [{"year": 2025, "title": "Profit from a sale", "text": "Deliveries rose [S1]. A gain of $9.57 billion came from selling a business and will not repeat [S1]. Costs were $44 billion. It rose because of luck."},
                   {"year": 2024, "title": "Strike", "text": "Workers went on strike [S2]. Something from another year [S1]."}]}
REST = {"headline": "Back in profit, but not from airplanes", "lead": "Boeing made a profit again.", "summary": "Without the sale there would be a loss.", "business": "Boeing builds airplanes.",
        "parts": [{"name": "Commercial Airplanes", "text": "Jets for airlines."}, {"name": "Services", "text": "Spare parts."}], "numbers": "Six losses in a row.",
        "strengths": [{"title": "Orders", "text": "Many orders."}], "risks": [{"title": "Debt", "text": "Debt is 999 billion."}, {"title": "Delay", "text": "New models are late."}],
        "view_title": "Do not invest now", "view": "The work itself does not earn yet because costs are high.", "change": "Airplanes must earn money."}


def urdu(prompt):
    """A translator that keeps figures and tags: every text gets "ye hai" in front."""
    got = json.loads(prompt.split("\n\nYour last")[0])
    return json.dumps({k: "Ye hai: " + v for k, v in got.items()})


class Chain:
    max_tokens = timeout = None

    def __init__(self, *says):
        self.says, self.prompts = list(says), []

    def generate(self, client, prompt, system=None, log=None):
        if system == C.CRITIC:
            return "or:openai/fake", '{"wrong": []}'
        if system == C.TRANSLATE:
            return "or:openai/fake", urdu(prompt)
        if system in (C.MENDER,):         # nothing new
            return "or:openai/fake", "no"
        if system.startswith(C.MP.COMPLETE[:90]):            # the last look at the years (main_points.py): nothing to add
            return "or:openai/fake", '{"years": []}'
        self.prompts.append((system, prompt))
        x = self.says.pop(0)
        if isinstance(x, Exception):
            raise x
        return "or:openai/fake", x if isinstance(x, str) else "Here it is: " + json.dumps(x)


class Cache(dict):
    def put(self, k, v):
        self[k] = v


class Search:
    def search(self, q, top_k=5):
        return {"matched": False}


@pytest.fixture
def agent(tmp_path, monkeypatch):
    db = tmp_path / "facts.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE financials(company TEXT, fiscal_year INTEGER, metric TEXT, value REAL, status TEXT)")
    con.execute("CREATE TABLE company_sectors(company TEXT, ticker TEXT, cik INTEGER, sector TEXT, sic TEXT, industry TEXT)")
    for c, k in (("Boeing", 1), ("Lockheed Martin", .8), ("Textron", .2), ("RTX", .9)):
        con.execute("INSERT INTO company_sectors VALUES (?,'',0,'Aerospace & Defense','','')", (c,))
        for y, (rev, ni) in BOEING.items():
            for m, v in (("revenue", rev * k), ("net_income", ni if c == "Boeing" else rev * k * .08), ("operating_cash_flow", 1000), ("capex", 2900)):
                con.execute("INSERT INTO financials VALUES (?,?,?,?,'sec_verified')", (c, y, m, v * M))
    con.commit()
    con.close()
    lib = sqlite3.connect(tmp_path / "reasons.db")
    lib.execute("CREATE TABLE reasons (company TEXT, year INTEGER, file TEXT, line TEXT, scope TEXT, whole INTEGER, direction TEXT, sentence TEXT, before TEXT, page INTEGER, pages TEXT, section TEXT)")
    for y, s in ((2025, "Earnings increased due to a gain of $9,566 million on the divestiture."), (2024, "The loss increased due to a work stoppage.")):
        lib.execute("INSERT INTO reasons VALUES ('Boeing',?,'f','operating income','',1,'up',?,'',31,'31','Item 7')", (y, s))
    lib.commit()
    lib.close()
    monkeypatch.setattr(RS, "DB", tmp_path / "reasons.db")

    def own(db, company, year):
        out = [{"concept": "IncomeTaxExpenseBenefit", "now": 397 * M, "before": -381 * M}, {"concept": "RestructuringCharges", "now": 20 * M, "before": 0}]
        return out + ([{"concept": "GainLossOnDispositionOfAssets1", "now": 9566 * M, "before": None}] if (company, year) == ("Boeing", 2025) else [])
    monkeypatch.setattr(C.AY, "own_figures", own)
    return AG.Agent(str(db))


def ask(agent, chain, q="How is Boeing doing?", cache=None):
    return C.answer(q, Search(), None, chain, Cache() if cache is None else cache, agent, log=lambda m: None)


def test_a_one_off_gain_is_found_and_small_items_are_not(agent):
    f = C.figures(agent, "Boeing")
    one = f["rows"][-1]["one_off"]
    assert [o["what"] for o in one] == ["gain on selling a business or assets"] and one[0]["without"] == pytest.approx((2235 + 397 - 9566) * M)
    assert "without the item it would have been roughly a loss of $6.93 billion" in C.prompt_facts(f) and "Loss years: FY2019, FY2020, FY2021, FY2022, FY2023, FY2024" in C.prompt_facts(f)
    assert f["place"]["margin"] == (4, 4) and sum(d for _, d in f["steps"]) == pytest.approx(f["rows"][-1]["net_income"] - f["before"])


def test_the_one_off_in_words_and_the_way_a_loss_moves(agent, monkeypatch):
    row = {"year": 2025, "net_income": 2235 * M, "revenue": 89463 * M}
    said = lambda t, y=2025: C.said_one_off([{"year": y, "text": t}], row, 397 * M)
    assert said("primarily due to a 2025 gain on the Digital Aviation Solutions Divestiture of $9,566 million.")[0]["without"] == pytest.approx(-6934 * M)
    assert said("a gain of $9,566 million on the sale of marketable securities") == [] == said("a gain on the sale of a plant of $20 million") == said("gain on the sale of a unit of $9,566 million", 2024)
    names = lambda c: any(rx.search(c) for rx, *_ in C.ONE_OFF[:1])
    assert names("GainLossOnSaleOfBusiness") and names("GainLossOnDispositionOfAssets1") and not names("GainLossOnSaleOfInvestments") and not names("ProceedsFromDivestitureOfBusinesses")
    text = C.prompt_facts(C.figures(agent, "Boeing"))
    assert "the loss shrank from $4.93 billion to $2.22 billion" in text and "it went from a loss of $11.82 billion to a profit of $2.23 billion" in text and "rose from -$" not in text


def test_the_report(agent):
    e = ask(agent, Chain(YEARS, REST))
    r = e["report"]
    assert [y["year"] for y in r["years"]] == list(range(2025, 2018, -1)) and r["years"][0]["title"] == "Profit from a sale"
    assert "9.57 billion" in r["years"][0]["text"] and "44 billion" not in r["years"][0]["text"]
    assert r["years"][1]["text"] == "Workers went on strike [S2]." and "do not give the reason" in r["years"][2]["text"]
    assert [x["title"] for x in r["risks"]] == ["Delay"] and "costs are high" in r["view"]
    assert len(e["removed"]) == 3 and {c["tag"] for c in e["citations"]} == {"D1", "S1", "S2"} and "## Risks" in e["answer"] and not r["urdu"]


def test_language_cache_and_broken_json(agent):
    cache, chain = Cache(), Chain("no json", YEARS, REST)
    e = ask(agent, chain, "Boeing ka kya haal chal raha hai?", cache)
    assert e["report"]["urdu"] and "Write in English" in chain.prompts[0][0] and e["report"]["headline"].startswith("Ye hai") and "## Khatre" in e["answer"] and any("wajah filings" in y["text"] for y in e["report"]["years"])
    assert ask(agent, Chain(), "Boeing ka kya haal chal raha hai?", cache)["cached"] and not ask(agent, Chain(), "How is Boeing doing?", cache)["report"]["urdu"]     # one draft, two languages
    assert ask(agent, Chain(C.A.DailyQuota("x")))["error"] == "no_model" and ask(agent, Chain(), "What was Boeing's revenue in 2024?") is None


def test_the_page_holds_everything_and_no_open_script(agent):
    text = P.page(ask(agent, Chain({**YEARS}, {**REST, "headline": "</script><b>x"})))
    data = json.loads(text.split('id="data">')[1].split("</script>")[0].replace("<\\/", "</"))
    assert data["name"] == "Boeing" and data["ticker"] == "BA" and set(data["sources"]) == {"D1", "S1", "S2"} and data["sources"]["D1"]["label"] == "SEC figures" and data["sources"]["S1"]["label"] == "2025, p. 31" and data["sign_rule"] == "nonzero"
    assert set(P.SIGNS) == set(C.S.all_sectors()) and P.WORDS[True].keys() == P.WORDS[False].keys()
