"""The agent picks the right tool for each kind of question, ranks with the numbers asked about, and is honest about
small sectors, unknown sectors and missing data. Runs on a small sample database (no LLM, no network)."""
import sqlite3

import pytest

import agent as AG
import query_understanding as Q

B = 1e9
SECTOR = {"Apple": "Technology", "Microsoft": "Technology", "Nvidia": "Technology", "Intel": "Technology",
          "CHEVRON": "Energy", "Union Pacific": "Transportation", "Southwest": "Transportation"}
# revenue, net income per year FY2020-FY2025 (billions); ocf, capex, liabilities, equity constant
DATA = {
    "Nvidia": ([10, 16, 27, 27, 61, 130], [3, 4, 10, 4, 30, 73], 60, -3, 30, 70),
    "Microsoft": ([143, 168, 198, 212, 245, 282], [44, 61, 73, 72, 88, 102], 120, -40, 240, 300),
    "Apple": ([274, 366, 394, 383, 391, 416], [57, 95, 100, 97, 94, 112], 110, -11, 290, 70),
    "Intel": ([78, 79, 63, 54, 53, 53], [21, 20, 8, 2, -19, -1], 10, -20, 90, 100),
    "CHEVRON": ([95, 162, 246, 200, 195, 190], [-5, 16, 36, 21, 18, 15], 30, -15, 100, 160),
    "Union Pacific": ([19, 22, 25, 24, 24, 25], [5, 6, 7, 6, 7, 7], 9, -3, 50, 17),
    "Southwest": ([9, 16, 24, 26, 27, 28], [-3, 1, 0.5, 0.5, 0.4, -0.2], 1, -3, 25, 10),
}


@pytest.fixture
def agent(tmp_path):
    db = tmp_path / "facts.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE financials(company TEXT, fiscal_year INTEGER, metric TEXT, value REAL, status TEXT)")
    con.execute("CREATE TABLE company_sectors(company TEXT, ticker TEXT, cik INTEGER, sector TEXT, sic TEXT, "
                "industry TEXT)")
    rows = []
    for c, (rev, ni, ocf, capex, liab, eq) in DATA.items():
        for i in range(6):
            fy = 2020 + i
            for m, v in (("revenue", rev[i]), ("net_income", ni[i]), ("operating_cash_flow", ocf),
                         ("capex", capex), ("total_liabilities", liab), ("equity", eq), ("cash", 5)):
                rows.append((c, fy, m, v * B, "sec_verified"))
        con.execute("INSERT INTO company_sectors VALUES (?,?,?,?,?,?)", (c, "", 0, SECTOR[c], "", ""))
    con.executemany("INSERT INTO financials VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return AG.Agent(str(db))


def run(agent, q):
    return agent.run(q, llm=None)


def test_routes():
    P = Q.QueryPlan
    assert AG.route(P(intent="sector_rank")) == "sector_rank"
    assert AG.route(P(intent="company_analysis", companies=["Apple"])) == "company_analysis"
    assert AG.route(P(intent="compare", companies=["Apple", "Intel"])) == "compare"
    assert AG.route(P(intent="compare", companies=["Apple", "Intel"], metrics=["net_income"], years=[2025])) == "rag"
    assert AG.route(P(intent="advice")) == "sector_rank"
    for intent in ("lookup", "why", "trend", "about", "out_of_scope"):
        assert AG.route(P(intent=intent)) == "rag"


def test_top_n():
    assert AG.top_n("top 3 tech companies") == 3
    assert AG.top_n("any five companies") == 5
    assert AG.top_n("tech mein kaun si paanch companies") == 5
    assert AG.top_n("best tech companies") == 5


def test_tech_ranking(agent):
    plan, res = run(agent, "tech mein top 3 companies kaun si hain")
    assert res.tool == "sector_rank" and len(res.companies) == 3
    assert res.companies[0] == "Nvidia" and "Intel" not in res.companies
    assert "Companies in the group: 4." in res.lines


def test_who_is_losing_money(agent):
    plan, res = run(agent, "tech sector mein kis ko loss chal raha hai")
    assert res.companies == ["Intel"]


def test_recent_year_revenue_growth_across_all(agent):
    plan, res = run(agent, "Tell me about any five companies whose revenue increases recent year")
    assert plan.sectors == [] and res.tool == "sector_rank" and len(res.companies) == 5
    assert res.companies[0] == "Nvidia"                     # 61 -> 130 is the biggest last-year jump


def test_small_sector_is_honest(agent):
    plan, res = run(agent, "energy sector ki top companies batao")
    assert res.companies == ["CHEVRON"]
    assert any("only 1 of our 7 companies" in n for n in res.notes)
    assert "Rank among all 7 companies" in res.lines[0]


def test_unknown_sector_ranks_all(agent):
    plan, res = run(agent, "top 5 companies in crypto sector")
    assert res.tool == "sector_rank" and len(res.companies) == 5
    assert any("No 'crypto' sector" in n for n in res.notes)


def test_company_analysis(agent):
    plan, res = run(agent, "Apple mein aajkal kya chal raha hai")
    assert res.tool == "company_analysis" and res.companies == ["Apple"]
    assert "Rank in Technology:" in res.lines[0] and "Rank among all 7 companies" in res.lines[0]


def test_compare_two(agent):
    plan, res = run(agent, "Microsoft aur Intel ka muqabla karo")
    assert res.tool == "compare" and set(res.companies) == {"Microsoft", "Intel"}
    assert "Microsoft scores higher" in res.lines[-1]


def test_advice_for_a_weak_company(agent):
    plan, res = run(agent, "Intel mein invest karun?")
    assert res.tool == "advice" and res.table[0]["signal"].startswith("weak")
    assert any("annual reports" in n for n in res.notes) and not any("share price" in n for n in res.notes)


def test_advice_across_a_sector(agent):
    plan, res = run(agent, "tech company mein invest karna hai, kaun si behtar hai")
    assert res.tool == "advice" and res.companies[0] == "Nvidia"
    assert all("signal" in r for r in res.table)


def test_number_questions_go_to_the_existing_pipeline(agent):
    plan, res = run(agent, "What was Microsoft's revenue in 2025?")
    assert res.tool == "rag" and res.question
