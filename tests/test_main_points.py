"""What the story of a year has to say: the part that decided the net income, the reason behind the sales. Python finds what is missing, the model tells it, Python makes sure. No network."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "STAGE_1"))
import company_report as C  # noqa: E402
import main_points as MP  # noqa: E402
import reasons as RS  # noqa: E402
import reports as RP  # noqa: E402
import test_company_report as TC  # noqa: E402

agent, B, M = TC.agent, 1e9, 1e6


def year(y, revenue, net, old_revenue, old_net, parts, item=None, **more):
    return {"year": y, "revenue": revenue, "net_income": net, "old": {"revenue": old_revenue, "net_income": old_net, "operating_income": None}, "parts": parts, "item": item, **more}


AMAZON = year(2022, 514 * B, -2.72 * B, 470 * B, 33.36 * B, [("operating costs", 1, 1, -56.63 * B), ("sales", 470 * B, 514 * B, 44 * B), (MP.OTHER, None, None, -31.46 * B), (MP.TAX, 4.79 * B, -3.22 * B, 8.01 * B)],
              {"words": "gains and losses on its investments", "about": r"invest\w*|shares? (?:in|of)", "sign": 1, "before": 11.53 * B, "now": -16.81 * B})
SALESFORCE = year(2020, 17.1 * B, 126 * M, 13.28 * B, 1110 * M, [("sales", 1, 1, 3.82 * B), ("operating costs", 1, 1, -4.058 * B), (MP.TAX, -127 * M, 580 * M, -707 * M), (MP.OTHER, None, None, -39 * M)])
NIKE = year(2021, 44 * B, 5.7 * B, 37 * B, 2.5 * B, [("sales", 1, 1, 7 * B), ("costs and other items before tax", None, None, -3.2 * B), (MP.TAX, 348 * M, 934 * M, -586 * M)])


def test_what_decided_a_year():
    d = MP.deciding(AMAZON)
    assert d["part"] == MP.OTHER and d["daily"] == pytest.approx(-12.63 * B) and MP.deciding(NIKE) is None
    assert MP.sentence(AMAZON) == ("What pulled the result down most came from outside the daily business: gains and losses on its investments turned from a gain of $11.53 billion into a loss of $16.81 billion [D1]. "
                                   "The daily business itself earned $12.63 billion less than the year before [D1].")
    assert MP.sentence(SALESFORCE).startswith("What pulled the profit down most was the income tax: a tax benefit of $127.0 million the year before was gone, and the tax bill was $580.0 million [D1].")
    assert "MAIN REASON: the daily business itself" not in MP.effects(NIKE) and "before tax the company earned $3.80 billion more than the year before" in MP.effects(NIKE)      # no operating income: nothing is said of the daily business
    assert MP.deciding({**AMAZON, "net_income": 33 * B}) is None and MP.deciding({"net_income": 1}) is None      # it hardly moved; nothing known


def test_a_second_large_reason():
    intel = year(2024, 53 * B, -18.8 * B, 54 * B, 1.7 * B, [("sales", 1, 1, -1.1 * B), ("operating costs", 1, 1, -10.67 * B), (MP.TAX, -913 * M, 8.02 * B, -8.94 * B)])
    assert MP.deciding(intel) is None and MP.outside_part(intel)["part"] == MP.TAX and "MAIN REASON: the daily business itself. ALSO LARGE: a tax benefit of $913.0 million" in MP.effects(intel)
    told = "Intel cut jobs and wrote down factories [S1]."
    assert MP.finished(told, intel, C.sentences) == told + " Something outside the daily business pulled down the result as well: a tax benefit of $913.0 million the year before was gone, and the tax bill was $8.02 billion [D1]."
    assert MP.finished(told + " The tax bill rose as well.", intel, C.sentences).endswith("as well.") and MP.outside_part({**intel, "parts": intel["parts"][:2] + [(MP.TAX, 1, 2, -3 * B)]}) is None


def test_every_way_a_tax_can_move():
    say = lambda a, b: MP.clause({**SALESFORCE, "net_income": 1110 * M + (a - b), "parts": [("sales", 1, 1, 0), ("operating costs", 1, 1, 0), (MP.TAX, a, b, a - b)]})
    assert say(200 * M, 900 * M) == "the tax bill rose to $900.0 million from $200.0 million the year before"
    assert say(900 * M, 200 * M).startswith("the tax bill fell to $200.0 million") and say(100 * M, -900 * M) == "a tax benefit of $900.0 million came in, after a tax bill of $100.0 million the year before"
    assert say(-100 * M, -900 * M).startswith("the tax benefit grew") and say(-900 * M, -100 * M).startswith("the tax benefit shrank")


def test_a_line_of_the_sec_data_is_named_only_when_it_explains_the_effect():
    f = lambda c, before, now: {"concept": c, "before": before, "now": now}
    stake = f("EquitySecuritiesFvNiGainLoss", 11.5 * B, -16.8 * B)
    assert MP.item_of([stake, f("InterestExpenseNonoperating", 1.8 * B, 2.4 * B)], -31 * B)["words"] == "gains and losses on its investments"
    assert MP.item_of([f("InterestExpenseNonoperating", 1.8 * B, 2.4 * B)], -31 * B) is None and MP.item_of([stake], 31 * B) is None      # too small; the other direction
    assert MP.item_of([f("InterestExpense", 1 * B, 2 * B)], -1 * B)["words"] == "interest on its debt" and MP.item_of([f("InterestIncomeExpenseNet", -1 * B, -2 * B)], -1 * B)["sign"] == 1
    assert MP.item_of([f("AccountsPayableCurrent", 1 * B, 2 * B)], -1 * B) is None
    x = {"words": "interest on its debt", "about": "interest", "sign": -1, "before": 1 * B, "now": 2 * B}
    assert "interest on its debt cost $2.00 billion after $1.00 billion the year before" == MP.clause({**AMAZON, "item": x})


def test_does_a_story_say_it():
    says = lambda r, t: MP.says(r, t, C.sentences)
    assert not says(AMAZON, "The North American retail business lost money as shipping costs and wages rose [S17].")
    assert says(AMAZON, "Its shares in Rivian lost value, and investments turned from a gain of $11.53 billion into a loss of $16.81 billion [D1].")
    assert not says(AMAZON, "A $554 million write-down of some investments hurt other income [S1].")         # true, and far too small
    assert not says(SALESFORCE, "Employee costs rose, so profit fell 89%.") and says(SALESFORCE, "The tax benefit of the year before did not repeat.")
    assert not says(SALESFORCE, "Profit before tax fell.") and says(SALESFORCE, "The tax bill took far more than the year before.")
    up = {**AMAZON, "net_income": 60 * B, "item": None, "parts": [("sales", 1, 1, 1 * B), ("operating costs", 1, 1, 0), (MP.OTHER, None, None, 25 * B)]}
    assert says(up, "Gains on investments added most of it.") and says(up, "Last year's write-down did not repeat.") and not says(up, "It booked a charge that will not repeat.")
    assert says(NIKE, "Anything.") and not says(up, "It sold more, and customers paid more.")


def library(tmp_path, monkeypatch, rows, company="Block", y=2021):
    db = tmp_path / "r.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE reasons (company TEXT, year INTEGER, file TEXT, line TEXT, scope TEXT, whole INTEGER, direction TEXT, sentence TEXT, before TEXT, page INTEGER, pages TEXT, section TEXT)")
    for line, before, s in rows:
        con.execute("INSERT INTO reasons VALUES (?,?,'f.pdf',?,'',0,'up',?,?,31,'31','Item 7')", (company, y, line, s, before))
    con.commit()
    con.close()
    monkeypatch.setattr(RS, "DB", db)


BITCOIN = "We saw a significant increase in total Cash App revenue, primarily from bitcoin revenue which contributed 48% of the total increase in consolidated net revenues in 2021."
BLOCK = [("revenue", "", "Excluding bitcoin revenue, Cash App revenue increased $906.0 million or 65% due to the growth in numbers of active Cash App customers."),
         ("revenue", "", "Cash App customer acquisition costs increased by $167.1 million as a result of increased volumes of activity with our Cash App service."),
         ("revenue", "", "Revenue increased $2.0 billion in the fourth quarter due to higher volumes."), ("revenue", "", "Hardware revenue decreased by $1.0 billion due to lower prices."), ("revenue", "", BITCOIN),
         ("expense", "", "Cash App marketing costs increased $272.3 million due to advertising."), ("cost", "", "Cash App cost of revenue increased $181.4 million due to Cash Card."),
         ("interest and other", "", "Interest expense, net, increased by $230.0 million primarily due to a loss on our bitcoin investment.")]
R21 = year(2021, 17.66 * B, 166 * M, 9.5 * B, 213 * M, [("sales", 1, 1, 8.16 * B), ("operating costs", 1, 1, -7.98 * B), (MP.OTHER, None, None, -231 * M), (MP.TAX, 3 * M, -1 * M, 4 * M)])


def test_the_biggest_reason_for_the_sales_comes_first(tmp_path, monkeypatch):
    library(tmp_path, monkeypatch, BLOCK)
    got = MP.sales_reasons("Block", R21)
    assert [x["size"] for x in got] == [4, 2] and "bitcoin revenue which" in got[0]["sentence"]            # no cost, no quarter, nothing that fell
    assert MP._moved_by("increased by $5.4 billion, or 57%, to $10.0 billion") == [5.4 * B] and MP._moved_by("Online revenue of $18.7 billion increased 144%") == []


def test_a_story_has_to_name_it(tmp_path, monkeypatch):
    library(tmp_path, monkeypatch, BLOCK)
    src = {"S15": "Sales and marketing expenses increased. Cash App revenue grew with customers."}
    f = {"company": "Block", "name": "Block", "rows": [R21]}
    told = "Cash App customers handled more volume, and the company spent more on Cash App marketing [S15]. Sales grew fast, but profit fell."
    assert MP.gaps(f, {2021: told}, src, C.sentences) == {2021: {"profit", "sales"}}
    good = "Bitcoin trading brought almost half of the growth of sales [S16]. A loss on its bitcoin investment, outside the daily business, took $231.0 million [D1]."
    assert MP.gaps(f, {2021: good}, {**src, "S16": BITCOIN}, C.sentences) == {}


def test_the_passages_for_a_gap(tmp_path, monkeypatch):
    library(tmp_path, monkeypatch, BLOCK)

    class Search:
        asked = []

        def search(self, q, top_k=5):
            self.asked.append(q)
            return {"matched": False}
    f = {"company": "Block", "name": "Block", "rows": [R21]}
    new, on = MP.passages(f, R21, {"profit", "sales"}, Search(), [{"tag": "S3", "text": BLOCK[0][2], "year": 2021}])
    assert Search.asked == [] and len(new) == 2 and BITCOIN in new[0]["text"] and on["sales"][0] is new[0] and on["sales"][1]["tag"] == "S3" and "$230.0 million" in on["profit"][0]["text"]
    (tmp_path / "empty").mkdir()
    library(tmp_path / "empty", monkeypatch, [])
    assert MP.passages(f, R21, {"profit", "sales"}, Search(), []) == ([], {"sales": [], "profit": []}) and len(Search.asked) == 3 and "revenues increased" in Search.asked[0] and "realizations" in Search.asked[1]


def test_the_search_when_the_library_has_nothing(tmp_path, monkeypatch):
    library(tmp_path, monkeypatch, [])
    far = "The company opened many stores. " * 20 + "Other income (expense), net was a loss of $16.8 billion in 2022, primarily from our equity investment in Rivian."

    class Search:
        def search(self, q, top_k=5):
            hit = lambda text, y: {"company": "Amazon", "company_display": "Amazon", "year": y, "section_path": "Item 7", "page_numbers": [33], "chunk_type": "text", "text": text}
            return {"matched": True, "results": [hit("Nothing about it.", 2022), hit(far, 2022), hit(far + " ", 2021)]}
    new, on = MP.passages({"company": "Amazon", "name": "Amazon", "rows": [AMAZON]}, AMAZON, {"profit"}, Search(), [])
    assert len(new) == 1 and new[0]["text"].startswith("Other income (expense), net was a loss") and on == {"profit": new}      # of this year, and from the place where it speaks of it


def test_small_repairs_of_a_year_told_once_more():
    r, src = {**AMAZON, "operating_income": 12.25 * B}, {"S17": "Shipping costs increased due to higher wages and warehouses.", "S51": "We recorded gains of $386 million due to exchange rates.",
                                                         "S52": "Included is a marketable equity securities valuation loss of $(12.7) billion from our equity investment in Rivian."}
    fix = lambda t: MP.tidy_year(t, r, src, C.sentences)
    assert fix("Its investments turned into a loss of $16.81 billion [D1][S51]. The daily business also lost money as shipping and wages cost more [S17].") == \
        "Its investments turned into a loss of $16.81 billion [D1]. The daily business also earned less than the year before as shipping and wages cost more [S17]."
    assert fix("That is why net income fell [D1]. Shipping cost more [S17].") == "Shipping cost more [S17]." and "lost money" in MP.tidy_year("The daily business lost money.", {**r, "operating_income": -1 * B}, src, C.sentences)
    assert "the daily business earned $12.63 billion less than the year before and made a profit of $12.25 billion" in MP.effects(r) and "and lost $1.00 billion" in MP.effects({**r, "operating_income": -1 * B})


def test_the_price_of_oil():
    src = [{"tag": "S9", "text": "Nothing."}, {"tag": "S44", "text": "Price - Higher realizations increased earnings by $14,960 million. Volume - Unfavorable."}]
    assert MP.price_sentence(src) == "Higher prices for the oil and gas that it sold added $14.96 billion to the earnings of that business [S44]." and MP.price_sentence(src[:1]) == ""


def test_the_names_of_the_lines():
    f = lambda c, before, now: {"concept": c, "before": before, "now": now}
    assert MP.item_of([f("InvestmentIncomeNet", -5.14 * B, 4.48 * B)], 9.6 * B)["words"] == "income from investments and other items"        # UPS: its pension plans, no interest
    x = {"words": "its pension plans", "about": "pensions?", "sign": -1, "before": 0, "now": 54.9 * M}
    assert MP.clause({**AMAZON, "item": x}) == "its pension plans cost $54.9 million after almost nothing the year before"
    assert MP.says({**AMAZON, "item": {**x, "words": "write-downs", "about": "write-downs?", "before": .2 * B, "now": 3 * B}}, "It cut the value of what it owns by $3.00 billion.", C.sentences)


class Finisher(TC.Chain):
    """The fake writer, which also answers the last look at the years."""

    def __init__(self, reply, *says):
        super().__init__(*says)
        self.reply, self.asked = reply, []

    def generate(self, client, prompt, system=None, log=None):
        if system and system.startswith(MP.COMPLETE[:90]):
            self.asked.append(prompt)
            if isinstance(self.reply, Exception):
                raise self.reply
            return "or:openai/fake", json.dumps(self.reply)
        return super().generate(client, prompt, system, log)


def test_the_report_tells_it_and_python_makes_sure(agent):
    cache = TC.Cache()
    better = {"years": [{"year": 2024, "title": "A strike and a tax bill", "text": "Workers went on strike and fewer airplanes reached the customers, so sales fell in that year and the loss grew a lot [S2]. The tax bill of $397.0 million came on top, after a tax benefit [D1]."}],
              "numbers": "Six losses in a row, and the strike of 2024 made the biggest one."}
    chain = Finisher(better, TC.YEARS, TC.REST)
    e = TC.ask(agent, chain, cache=cache)
    r = {y["year"]: y for y in e["report"]["years"]}
    assert "YEARS AS WRITTEN" in chain.asked[0] and "MAIN REASON" in chain.asked[0] and "FY2024: Strike. Workers went on strike [S2]." in chain.asked[0]
    assert r[2024]["title"] == "A strike and a tax bill" and "fewer airplanes" in r[2024]["text"] and e["report"]["numbers"].startswith("Six losses in a row, and the strike")
    assert not set(MP.INNER) & set(r[2024]) and "what moved net income" in e["sources"][0]["text"] and e["sources"][0]["tag"] == "D1"
    again = TC.ask(agent, Finisher(better), cache=cache)
    assert again["cached"] and again["answer"] == e["answer"]
    saved = MP.saved_years(cache, {"company": "Boeing", "last": 2025})
    assert [y["year"] for y in saved["years"]][0] == 2025 and {s["tag"] for s in saved["sources"]} == {"S1", "S2"} and MP.saved_years(None, {"company": "x", "last": 1}) is None


def test_without_the_model_the_figures_still_speak(agent):
    e = TC.ask(agent, Finisher(C.A.DailyQuota("x"), TC.YEARS, TC.REST))
    text = {y["year"]: y["text"] for y in e["report"]["years"]}
    rows = {r["year"]: r for r in C.figures(agent, "Boeing")["rows"]}
    decided = [y for y, r in rows.items() if MP.deciding(r)]
    assert not e.get("error") and decided and all(MP.says(rows[y], text[y], C.sentences) for y in decided) and not e["cached"]


def test_a_comparison_uses_the_finished_years(agent, monkeypatch):
    cache = TC.Cache()
    boeing, lockheed = (C.figures(agent, c) for c in ("Boeing", "Lockheed Martin"))
    for f, word in ((boeing, "airplanes"), (lockheed, "missiles")):
        MP.save_years(cache, f, f"It builds {word}.", [{"year": r["year"], "title": f"More {word}", "text": f"More {word} were sold in {r['year']} [S4]."} for r in reversed(f["rows"])],
                      [{"tag": "S4", "company": f["name"], "company_key": f["company"], "year": 2025, "section": "Item 7", "pages": [31], "type": "text", "text": f"Sales of {word} rose."}, {"tag": "S9", "text": "not cited"}])
    two = {"headline": "One builds airplanes", "lead": "They differ.", "summary": "Airplanes and missiles [S1][S2].", "points": [{"title": "Sales", "text": "Both grew."}], "turning": "The strike.", "learn": "Build more.", "view": "Wait.", "change": "Profit."}
    chain = TC.Chain(two)                                    # one call, where three were needed before
    e = RP.answer("Compare Boeing and Lockheed Martin", TC.Search(), None, chain, cache, agent, log=lambda m: None)
    assert len(chain.prompts) == 1 and "More missiles were sold in 2025 [S2]." in chain.prompts[0][1] and "More airplanes were sold in 2025 [S1]." in e["answer"]
    assert [s["tag"] for s in e["sources"]] == ["D1", "S1", "S2"] and "was" not in e["sources"][1]


def test_a_reason_of_the_daily_business_is_replaced_when_something_else_decided():
    rows = {"2019": {"year": 2019, "net_income": 1110 * M, "operating_income": 535 * M}, "2020": {**SALESFORCE, "operating_income": 297 * M}}
    check = C.Check("126 1110 127 580", "", [{"tag": "S1", "year": 2020, "company": "Salesforce", "company_key": "SalesForce", "text": "Employee costs rose."}], {"SalesForce": list(rows.values())})
    got = check("Net income fell because employee costs grew faster than sales [S1].", year=2020, company="SalesForce")
    assert got == "In FY2020 Salesforce's net income fell to $126.0 million, mainly because a tax benefit of $127.0 million the year before was gone, and the tax bill was $580.0 million [D1]."
