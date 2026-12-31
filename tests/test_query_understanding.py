"""Question -> query plan: Sir's real questions (English and Roman Urdu) get the right intent, sectors, companies
and metrics; the LLM layer only adds allowed values and falls back to the rules when it fails."""
import json

import pytest

import query_understanding as Q


@pytest.fixture(scope="module")
def aliases():
    a = Q.company_aliases()
    assert a, "sectors.csv is needed"
    return a


def plan(q, aliases):
    return Q.rules_plan(q, aliases)


def test_company_names_and_aliases(aliases):
    assert Q.find_companies("Compare Lockheed Martin and Northrop", aliases) == ["Lockheed Martin", "NORTHROP"]
    assert Q.find_companies("What did Facebook earn?", aliases) == ["META"]
    assert Q.find_companies("Palo Alto Networks revenue", aliases) == ["Palo Alto Networks"]
    assert Q.find_companies("Apple's net income", aliases) == ["Apple"]


# Sir's questions from the demo
def test_tech_top_five(aliases):
    p = plan("Technology sector mein top 5 companies kaun si chal rahi hain", aliases)
    assert p.intent == "sector_rank" and p.sectors == ["Technology"] and p.companies == []


def test_transport_losing_money(aliases):
    p = plan("transportation sector mein kis ko loss chal raha hai, kis ki kamai barh rahi hai", aliases)
    assert p.intent == "sector_rank" and p.sectors == ["Transportation"]
    assert "net_income" in p.metrics and "revenue" in p.metrics


def test_invest_in_tech(aliases):
    p = plan("mujhe tech company mein invest karna hai, kaun si behtar hai", aliases)
    assert p.intent == "advice" and p.sectors == ["Technology"]


def test_apple_whats_going_on(aliases):
    p = plan("Apple mein aajkal kya chal raha hai, trend kya hai", aliases)
    assert p.intent == "company_analysis" and p.companies == ["Apple"]


def test_apple_vs_boeing(aliases):
    p = plan("Apple aur Boeing ka pichhle 5 saal ka muqabla karo", aliases)
    assert p.intent == "compare" and p.companies == ["Apple", "Boeing"] and p.period_years == 5


def test_why_question(aliases):
    p = plan("Boeing ka cash 2018 mein kyun gira?", aliases)
    assert p.intent == "why" and p.companies == ["Boeing"] and p.years == [2018] and "cash" in p.metrics


def test_plain_lookup_and_out_of_scope(aliases):
    assert plan("What was Microsoft's revenue in 2026?", aliases).intent == "lookup"
    assert plan("What is the weather today?", aliases).intent == "out_of_scope"


def test_no_false_advice_from_buybacks(aliases):
    assert plan("How much did Apple spend on share buybacks in 2024?", aliases).intent != "advice"


# ---------- LLM layer ----------

def fake_llm(reply):
    return lambda prompt, system: json.dumps(reply) if isinstance(reply, dict) else reply


def test_llm_plan_is_used_and_cleaned(aliases):
    reply = {"intent": "sector_rank", "companies": ["Tesla", "apple"], "sectors": ["Technology", "Crypto"],
             "metrics": ["revenue", "vibes"], "years": [2025, "abc"], "period_years": "5",
             "rewritten": "Which Technology companies grew revenue fastest over the last 5 years?"}
    p = Q.understand("tech mein sab se tez kaun barha", llm=fake_llm(reply), aliases=aliases)
    assert p.intent == "sector_rank"
    assert p.companies == ["Apple"] and p.sectors == ["Technology"] and p.metrics == ["revenue"]
    assert p.years == [2025] and p.period_years == 5
    assert p.rewritten.startswith("Which Technology")


def test_rules_fill_what_the_llm_missed(aliases):
    reply = {"intent": "compare", "companies": ["Apple"], "sectors": [], "metrics": [], "years": [],
             "period_years": None, "rewritten": "Compare Apple and Boeing"}
    p = Q.understand("Apple aur Boeing ka muqabla 2024", llm=fake_llm(reply), aliases=aliases)
    assert p.companies == ["Apple", "Boeing"] and p.years == [2024] and p.source == "llm+rules"


def test_named_company_is_never_out_of_scope(aliases):
    reply = {"intent": "out_of_scope", "companies": ["Boeing"], "rewritten": "x"}
    assert Q.understand("Boeing ka haal", llm=fake_llm(reply), aliases=aliases).intent != "out_of_scope"


@pytest.mark.parametrize("bad", ["not json at all", "```json\n[1, 2]\n```", '{"intent": 5, "companies": "Apple"'])
def test_broken_llm_reply_falls_back_to_rules(aliases, bad):
    p = Q.understand("Apple aur Boeing ka muqabla", llm=fake_llm(bad), aliases=aliases)
    assert p.source == "rules" and p.intent == "compare"


def test_llm_error_falls_back_to_rules(aliases):
    def boom(prompt, system):
        raise RuntimeError("no model")
    assert Q.understand("tech top 5", llm=boom, aliases=aliases).source == "rules"


# ---------- Sir's questions from the demo log (23 Dec) ----------

@pytest.mark.parametrize("q", ["Who are you and ho built you and from here do yu guve ansrer",
                               "From where do you answer", "who built you", "Who are you"])
def test_questions_about_the_assistant(aliases, q):
    assert plan(q, aliases).intent == "about"


def test_any_five_companies_screen_all_fifty(aliases):
    p = plan("Tell me about any five companies whose revenue increases recent year", aliases)
    assert p.intent == "sector_rank" and p.sectors == [] and "revenue" in p.metrics


def test_any_five_in_technology(aliases):
    p = plan("Tell me about any five companies whose revenue increases recent year in technology sector", aliases)
    assert p.intent == "sector_rank" and p.sectors == ["Technology"]


def test_sector_we_do_not_cover_is_named(aliases):
    p = plan("Tell me about any five companies whose revenue increases recent year in crypto sector", aliases)
    assert p.intent == "sector_rank" and p.unknown_sectors == ["crypto"]
    assert any("No 'crypto' sector" in n for n in p.notes)


def test_dividends_of_computers(aliases):
    p = plan("tell me about the Dividends of computers", aliases)
    assert p.companies == ["Apple", "Dell"] and p.group == "Computers" and "dividends" in p.metrics      # the computer makers, not all of Technology


def test_company_details_is_an_analysis(aliases):
    assert plan("Give me the company details of Dell", aliases).intent == "company_analysis"
    assert plan("Tell me about the revenue of Apple in 2022", aliases).intent == "lookup"


def test_year_outside_our_filings_is_noted(aliases):
    p = plan("mughy carlisle ka cash equialveent batao 2028 ka", aliases)
    assert p.companies == ["Carlisle"] and "cash" in p.metrics
    assert p.notes == ["FY2028 is outside the filings we have (FY2016-FY2026)"]


def test_roman_urdu_comparison(aliases):
    p = plan("Mughy apple ke sath dell ka comparison karke do financial terms aur technology ma", aliases)
    assert p.intent == "compare" and p.companies == ["Apple", "Dell"]


def test_ai_only_in_capitals(aliases):
    assert plan("Apple ki revenue kam ai 2024 mein", aliases).sectors == []
    assert plan("Which AI companies grew fastest", aliases).sectors == ["Technology"]


def test_llm_closest_sector_is_marked(aliases):
    reply = {"intent": "sector_rank", "sectors": ["Energy"], "metrics": ["revenue"], "rewritten": "Energy"}
    p = Q.understand("any five companies in crypto sector", llm=fake_llm(reply), aliases=aliases)
    assert p.sectors == ["Energy"] and p.unknown_sectors == ["crypto"] and p.source == "llm+rules"
    assert any(n.startswith("Closest sector we have: Energy") for n in p.notes)
