"""How people really ask: the tool that each question reaches, without a model."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "STAGE_1"))
import answer as A  # noqa: E402
import filing_agent as FA  # noqa: E402
import query_understanding as Q  # noqa: E402
import reports as RP  # noqa: E402
import sector_math as X  # noqa: E402
import test_company_report as TC  # noqa: E402
import test_filing_agent as TF  # noqa: E402
import try_questions as T  # noqa: E402

agent = TC.agent


@pytest.mark.parametrize("question, tool, companies", [
    ("FedEx ka profit kabhi upar kabhi neeche kyun hota rehta hai, 2016 se ab tak dekho", "agents", ["FedEx"]),                       # was: the one year 2016
    ("yar ye Boeing ka scene kya hai, har saal loss loss, kab se chal raha hai ye?", "agents", ["Boeing"]),
    ("American Express par karza zyada hai ya theek hai? Baqi financial companies se compare karo", "measure", ["American Express"]),    # was: the ordinary pipeline
    ("Agar mujhe ek aisi company chahiye jo har saal thora thora barhti ho, zyada drama na ho, to in mein se konsi suggest karo ge aur kyun?", "measure", []),       # was: out of scope
    ("In sab companies mein se kis ki growth sab se stable rahi hai?", "measure", []),
    ("Chevron aur ExxonMobil mein se 2020 ke baad kis ne zyada achi recovery ki aur kyun?", "compare", ["CHEVRON", "Exxon Mobil"]),
    ("amzon ka 2022 kesa tha", "agents", ["Amazon"]), ("mcdonlds ki sale kitni hai", "ordinary", ["McDonalds"]), ("walmrt grow kar raha hai", "company", ["Walmart"]),
    ("What did Home Depot buy in 2024 and why?", "agents", ["Home Depot"]), ("Should I buy Home Depot?", "invest", ["Home Depot"]),
    ("Apple ki 2023 mein revenue kitni thi?", "ordinary", ["Apple"]), ("Who is the CEO of Apple?", "ordinary", ["Apple"]), ("What happened to Amazon in 2022?", "agents", ["Amazon"])])
def test_the_tool(question, tool, companies):
    assert T.route(question)[1:] == (tool, companies)


def test_spelling_touches_only_names():
    for q in ("nikle hue log kon hain", "What is the intent of this?", "Which companies cut costs?", "How is Amazon doing?", "Top 5 companies of the technology sector"):
        assert Q.spelled(q) == q
    assert Q.spelled("microsft 2024 mein kya hua") == "Microsoft 2024 mein kya hua"


def test_since_a_year():
    assert Q.rules_plan("Chevron aur ExxonMobil 2020 ke baad").period_years == 5 and Q.rules_plan("Apple ki 2023 mein revenue kitni thi?").period_years is None
    assert X.question_kind("Most stable growth?", Q.rules_plan("Most stable growth?")) is None


def test_a_wrong_premise():
    assert RP.assumes_other("Meta ka profit 2022 mein itna zyada kyun barh gaya tha?", 39e9, 23e9) and not RP.assumes_other("profit kyun nahi barh raha?", 5, 4)


def test_the_agents_see_ten_years_and_a_wrong_premise(agent):
    a = FA.FilingAgent(TF.Search(), TF.Model(), agent, TF.Model())
    a.srcs, a.facts, a.points, a.known, a.years, a.dropped = [], [], [], {}, set(), []
    a.question = "Boeing ka profit 2022 mein itna zyada kyun barh gaya?"
    assert "WRONG WAY ROUND" in a.plan("x", ["y"], "full")
    a.facts, a.known, a.years = [], {}, set()
    a.question = "Boeing har saal loss kyun, kab se chal raha hai?"
    a.plan("x", ["y"], "full")
    assert len({y for _, y in a.years}) >= 3 and not any("WRONG WAY" in f for f in a.facts)


def test_an_entry_for_the_website(agent, tmp_path, monkeypatch):
    talks = [TF.Model(TF.PLAN, TF.SEARCH, "DONE"), TF.Model(TF.READ), TF.Model(TF.GOOD), TF.Model('{"wrong": []}')]
    monkeypatch.setattr(FA, "Talk", lambda client, names=None: talks.pop(0))
    client, cache = type("C", (), {"openrouter_key": "k", "groq_key": None})(), A.Cache(tmp_path / "c.json")
    e = FA.answer("What happened to Boeing in 2022?", TF.Search(), client, cache, agent)
    assert e["answer"] == TF.GOOD and [s["tag"] for s in e["sources"]] == ["D1", "S1"] and {c["tag"] for c in e["citations"]} == {"D1", "S1"} and [t["step"] for t in e["trail"]][:2] == ["plan", "search"]
    assert FA.answer("What happened to Boeing in 2022?", TF.Search(), client, cache, agent)["cached"] and FA.answer("What was Boeing's revenue in 2022?", TF.Search(), client, cache, agent) is None
    import api
    assert api.to_response(e).answer == TF.GOOD and json.dumps(T.short(e, "q", "agents", 1, 0))


REPORT = {"report": {"blocks": [{"id": "summary", "type": "text", "title": "Khulasa", "lead": "x", "text": []}]}, "answer": "Boeing ships fewer airplanes [S1].", "kind": "compare_report", "citations": [], "model": "m",
          "sources": [{"tag": "D1", "company": "Boeing", "year": "", "section": "", "pages": [], "type": "structured", "text": "- FY2022: revenue $66.61 billion"},
                      {"tag": "S1", "company": "Boeing", "company_key": "Boeing", "year": 2022, "section": "Item 7", "pages": [41], "type": "text", "text": "Deliveries of airplanes rose by 69."}]}


def direct(agent, tmp_path, monkeypatch, question, *says, checker=('{"wrong": []}',)):
    talks = [TF.Model(), TF.Model(*says), TF.Model(*checker)]
    monkeypatch.setattr(FA, "Talk", lambda client, names=None: talks.pop(0))
    client = type("C", (), {"openrouter_key": "k", "groq_key": None})()
    writer = talks[1]
    return FA.with_direct(question, {**REPORT, "question": question}, client, A.Cache(tmp_path / "c.json"), agent), writer


def test_the_question_is_answered_first(agent, tmp_path, monkeypatch):
    """2 Jan 2027: 2,100 words on "whose sales are larger?", and not one that said whose."""
    e, writer = direct(agent, tmp_path, monkeypatch, "How did Boeing do in 2022?", "Sales were $66.61 billion [D1]. Deliveries rose by 69 airplanes [S1].")
    assert e["answer"].startswith("## The short answer\nSales were $66.61 billion [D1].") and e["answer"].endswith(REPORT["answer"]) and e["report"]["blocks"][0]["id"] == "direct" and e["report"]["blocks"][1]["id"] == "summary"
    assert {c["tag"] for c in e["citations"]} == {"D1", "S1"} and "Boeing FY2022: sales $66.61 billion" in writer.prompts[0] and REPORT["report"]["blocks"][0]["id"] == "summary"
    (tmp_path / "b").mkdir()
    e, _ = direct(agent, tmp_path / "b", monkeypatch, "How did Boeing do in 2022?", "Sales were $99 billion [D1].", '{"1": ""}')
    assert e["answer"] == REPORT["answer"]                       # a false figure: no short answer rather than a wrong one


def test_two_companies_side_by_side(agent):
    names = [c for c in agent.panel() if FA.C.figures(agent, c, 10)][:2]
    plan = Q.QueryPlan(companies=names, period_years=3)
    known, lines = FA.side_by_side(agent, plan, "q")
    text = "\n".join(lines)
    assert len(known) == len(names) and "years with a loss since" in text and (len(names) < 2 or "LARGEST SALES in the latest year: " in text)


def test_the_answer_comes_in_the_language_of_the_question(monkeypatch):
    client = type("C", (), {"openrouter_key": "k", "groq_key": None})()
    entry = {"answer": "Apple's revenue for fiscal 2023 was $383.29 billion [S1][D1]."}
    for says, want in (("Apple ki fiscal 2023 mein kamai $383.29 billion thi, pahunch gayi [S1][D1].", "Apple ki fiscal 2023 mein kamai $383.29 billion thi, pohanch gayi [S1][D1]."), ("Apple ki kamai $383.30 billion thi [S1][D1].", entry["answer"])):
        monkeypatch.setattr(FA, "Talk", lambda c, names=None, says=says: TF.Model(says))
        assert FA.in_their_language("Apple ki 2023 mein revenue kitni thi?", entry, client)["answer"] == want
    assert FA.in_their_language("What was Apple's revenue in 2023?", entry, client) == entry
    twice = TF.Model("Apple ki kamai $383.30 billion thi [S1][D1].", "Apple ki 2023 mein kamai $383.29 billion thi [S1][D1].")
    monkeypatch.setattr(FA, "Talk", lambda c, names=None: twice)
    assert "383.29" in FA.in_their_language("Apple ki 2023 mein revenue kitni thi?", entry, client)["answer"] and len(twice.prompts) == 2
    said = []
    monkeypatch.setattr(FA, "Talk", lambda c, names=None: TF.Model("It was $383.29 billion [S1][D1].", "It was $383.29 billion [S1][D1]."))
    assert FA.in_their_language("Apple ki 2023 mein revenue kitni thi?", entry, client, log=said.append) == entry and "Roman Urdu" in said[-1]


def test_a_short_answer_that_lost_its_answer_is_tried_again(agent, tmp_path, monkeypatch):
    """Lockheed Martin: the first sentence was taken out, and a stray second one stood there as the answer (2 Jan 2027)."""
    bad, good = "Sales were $99 billion [D1]. Deliveries rose by 69 airplanes [S1].", "Sales were $66.61 billion [D1]."
    e, writer = direct(agent, tmp_path, monkeypatch, "How did Boeing do in 2022?", bad, '{"1": ""}', good, checker=('{"wrong": []}',) * 4)
    assert e["direct"] == good
    (tmp_path / "b").mkdir()
    e, _ = direct(agent, tmp_path / "b", monkeypatch, "How did Boeing do in 2022?", bad, '{"1": ""}', bad, '{"1": ""}', checker=('{"wrong": []}',) * 4)
    assert "direct" not in e and e["answer"] == REPORT["answer"]


def test_no_loss_of_a_business_that_earned():
    said = FA.MP.LOST_URDU.sub("X", "Rozmarra ke karobar mein bhi nuqsan hua kyunke shipping mehngi thi.")
    assert said == "X kyunke shipping mehngi thi."
    row = {"year": 2022, "net_income": -1.27e9, "operating_income": 2.35e9, "old": {"net_income": 13.61e9}, "parts": [["sales", 0, 0, -0.6e9], ["operating costs", 0, 0, 0.03e9], [FA.MP.SOLD, 13.3e9, 0.0, -13.3e9]]}
    assert "brought nothing after a gain of $13.30 billion the year before" in FA.MP.effects(row)


def test_many_years_get_the_reasons_of_two(agent):
    a = FA.FilingAgent(TF.Search(), TF.Model(), agent, TF.Model(TF.READ))
    a.srcs, a.facts, a.points, a.known, a.years, a.dropped = [], [], [], {}, set(), []
    a.question = "Boeing har saal loss kyun, kab se chal raha hai?"
    assert "PASSAGES ON THESE REASONS" in a.plan("x", ["y"], "full")


def test_the_report_on_one_company_gets_it_too(agent, tmp_path, monkeypatch):
    """Netflix and eBay: KeyError 'blocks', because that report is built differently. So the real one is used here."""
    import test_company_report as TCR
    import report_page
    e = TCR.ask(agent, TCR.Chain(TCR.YEARS, TCR.REST))
    monkeypatch.setitem(REPORT, "report", e["report"])
    monkeypatch.setitem(REPORT, "sources", e["sources"])
    got, _ = direct(agent, tmp_path, monkeypatch, "Is Boeing still growing or slowing down?", "Boeing is growing: sales were $89.46 billion [D1].")
    assert "blocks" not in got["report"] and got["report"]["direct"].startswith("Boeing is growing") and got["answer"].startswith("## The short answer")
    assert report_page.data_of({**got, "citations": e["citations"]})["direct"].startswith("Boeing is growing")


@pytest.mark.parametrize("question, bad, good", [
    ("Caterpillar ki halat achi hai ya kharab?", "Caterpillar ki sales 3.9% barhin.", "Caterpillar ki halat apne sector mein kamzor hai."),
    ("Netflix ki growth slow hui hai ya tez ja rahi hai?", "Netflix acha kar raha hai.", "Growth pehle slow hui, ab phir tez hai."),
    ("PepsiCo aur McDonald's mein se kis ki sales zyada hain?", "Har sale par zyada munafa bacha.", "PepsiCo ki sales zyada hain.")])
def test_the_first_sentence_answers(question, bad, good):
    assert FA.unanswered(question, bad, ["PepsiCo", "McDonalds"]) and not FA.unanswered(question, good, ["PepsiCo", "McDonalds"])


def test_a_first_sentence_that_does_not_answer_is_sent_back(agent, tmp_path, monkeypatch):
    e, writer = direct(agent, tmp_path, monkeypatch, "Is Boeing in a good or bad state?", "Sales were $66.61 billion [D1].", "Boeing is weak: sales were $66.61 billion [D1].")
    assert e["direct"].startswith("Boeing is weak") and "good, weak or mixed" in writer.prompts[1] and "CHECKS by a fixed rule" in writer.prompts[0]


def test_a_repair_stays_in_the_language(agent):
    a = FA.FilingAgent(None, None, agent, None, TF.Model('{"1": "Income fell because of higher costs [S1]."}'))
    a.question, a.facts, a.srcs = "Boeing ka munafa kyun gira?", [], [{"tag": "S1", "company": "Boeing", "year": 2022, "pages": [1], "text": "Income fell because of higher costs."}]
    assert a.repair({"Munafa is liye gira [S1].": "wrong"}) == {}
