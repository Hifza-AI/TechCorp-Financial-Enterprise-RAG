"""Questions about whole sectors: the numbers come from Python, the median stands next to the average, differences are in points,
a sold business is no fall, and a reason may only come from the company's own filing. No network: a fake model replies."""
import sqlite3

import pytest

import agent as AG
import analyst as AY
import query_understanding as Q
import reasons as RS
import sector_math as X

B = 1e9
# revenue FY2020-FY2025 and net income of FY2025 (billions)
DATA = {"Technology": {"Nvidia": ([10, 16, 27, 28, 61, 130], 73), "Microsoft": ([143, 160, 180, 202, 226, 253], 100), "Apple": ([274, 290, 300, 290, 310, 320], 90),
                       "Intel": ([78, 79, 63, 54, 53, 52], -1), "Adobe": ([12, 14, 16, 18, 20, 22], 7)},
        "Energy": {"CHEVRON": ([140, 162, 200, 190, 170, 150], 15), "Exxon Mobil": ([250, 280, 390, 340, 335, 320], 30), "Duke Energy": ([24, 25, 26, 27, 28, 29], 4)}}
SAID = """**Reasons**
- **Nvidia:** Data center demand lifted revenue in FY2025 [S1].
- **Microsoft:** Data center demand lifted its revenue, too [S1].

**What it means**
The lead hangs on one kind of customer. Watch it."""


class Chain:
    max_tokens = timeout = None

    def __init__(self, says=SAID):
        self.says, self.prompts = says, []

    def generate(self, client, prompt, system=None, log=None):
        self.prompts.append(prompt)
        if isinstance(self.says, Exception):
            raise self.says
        return "fake", self.says


class Cache(dict):
    def put(self, k, v):
        self[k] = v


@pytest.fixture
def agent(tmp_path, monkeypatch):
    db = tmp_path / "facts.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE financials(company TEXT, fiscal_year INTEGER, metric TEXT, value REAL, status TEXT)")
    con.execute("CREATE TABLE company_sectors(company TEXT, ticker TEXT, cik INTEGER, sector TEXT, sic TEXT, industry TEXT)")
    for sector, companies in DATA.items():
        for c, (rev, ni) in companies.items():
            con.execute("INSERT INTO company_sectors VALUES (?,'',0,?,'','')", (c, sector))
            for i, r in enumerate(rev):
                for m, v in (("revenue", r), ("net_income", ni), ("total_liabilities", 50), ("equity", 50)):
                    con.execute("INSERT INTO financials VALUES (?,?,?,?,'sec_verified')", (c, 2020 + i, m, v * B))
    con.commit()
    con.close()
    lib = sqlite3.connect(tmp_path / "reasons.db")
    lib.execute("CREATE TABLE reasons (company TEXT, year INTEGER, file TEXT, line TEXT, scope TEXT, whole INTEGER, direction TEXT, sentence TEXT, before TEXT, page INTEGER, pages TEXT, section TEXT)")
    lib.execute("INSERT INTO reasons VALUES ('Nvidia',2025,'f','revenue','',1,'up','Revenue increased due to data center demand.','',30,'30','Item 7')")
    lib.commit()
    lib.close()
    monkeypatch.setattr(RS, "DB", tmp_path / "reasons.db")
    return AG.Agent(str(db))


def ask(agent, q, chain=None):
    return X.answer(q, None, chain or Chain(), Cache(), agent, log=lambda m: None)


@pytest.mark.parametrize("question, kind", [
    ("Which sector grows fastest?", "sectors"), ("kaun sa sector sab se tez barh raha hai?", "sectors"), ("Compare the technology and energy sectors", "sectors"),
    ("sab se zyada munafa kis sector mein hai", "sectors"), ("Average net margin of the technology sector", "average"), ("tech sector ka ausat margin kitna hai", "average"),
    ("Is Apple's net margin above the sector average?", "company"), ("Apple ka margin sector average se zyada hai?", "company"),
    ("Kis company ki growth sab se stable hai?", "stable"), ("most stable growth in the energy sector", "stable"),
    ("top 5 companies in the technology sector", None), ("How is Apple doing?", None), ("What was Apple's revenue in 2024?", None), ("Compare Apple and Intel", None),
    ("Average revenue of Apple in the last 5 years", None), ("who has losses in transportation", None), ("beverages: who is going up most and how", None),
    ("top companies in the healthcare sector", None), ("weather today", None), ("Which companies are growing in energy?", None)])
def test_which_question(question, kind):
    assert X.question_kind(question, Q.rules_plan(question)) == kind


def test_fastest_sector_by_the_median(agent):
    e = ask(agent, "Which sector grows fastest?")
    assert e["answer"].startswith("**Technology** has the highest revenue growth per year of the 2 sectors: 12.1%")
    assert "| Technology | 5 |" in e["answer"] and "Nvidia (67.0%)" in e["answer"] and "Intel (-7.8%)" in e["answer"]
    assert "median describes a normal company better" in e["answer"]
    low = ask(agent, "Which sector grows slowest?")["answer"]
    assert low.startswith("**Energy** has the lowest revenue growth per year")


def test_a_reason_needs_the_companys_own_filing(agent):
    e = ask(agent, "Which sector grows fastest?")
    assert "- **Nvidia:** Data center demand" in e["answer"] and "**Microsoft:**" not in e["answer"]
    assert any("another company" in x for x in e["removed"]) and [c["tag"] for c in e["citations"]] == ["D1", "S1"]


def test_numbers_come_without_a_model(agent):
    e = ask(agent, "Which sector grows fastest?", Chain(X.A.DailyQuota("empty")))
    assert "**Technology**" in e["answer"] and "| Energy | 3 |" in e["answer"] and e["model"] is None and "**Reasons**" not in e["answer"]


def test_average_and_median_of_a_sector(agent):
    e = ask(agent, "What is the average net margin of the technology sector?")
    # 56.2, 39.5, 31.8, 28.1, -1.9
    assert "average net margin is **30.7%** and the median is **31.8%** (5 companies)" in e["answer"]
    assert "| 5 | Intel | FY2025 | -1.9% | -33.7 points |" in e["answer"]


def test_company_against_its_sector_in_points(agent):
    e = ask(agent, "Is Apple's net margin above the sector average?")
    assert "**28.1%**: below the Technology average of 30.7% and below the median of 31.8%. It is number 4 of 5" in e["answer"]
    assert "| Net margin | 28.1% | 30.7% | 31.8% | -3.7 points | 4 of 5 |" in e["answer"]


def test_stable_means_growing_too(agent):
    e = ask(agent, "Kis company ki growth sab se stable hai?")
    assert e["answer"].startswith("**Duke Energy** has the most stable growth of all 8 companies") and "fell in no year" in e["answer"]
    assert "| 2 | Microsoft |" in e["answer"] and "| Intel |" not in e["answer"] and "The opposite is Nvidia" in e["answer"]
    assert "| Nvidia |" not in e["answer"] and "companies pass." in e["answer"]          # no fall, but a swing of 41 points


def test_almost_no_change_is_no_fall(agent):
    con = sqlite3.connect(agent.db)
    con.execute("UPDATE financials SET value = 159.99e9 WHERE company = 'Microsoft' AND fiscal_year = 2022 AND metric = 'revenue'")
    con.commit()
    assert X.numbers(agent, "Microsoft")["falls"] == []


def test_growth_that_was_bought_is_named(agent, monkeypatch):
    monkeypatch.setattr(X.AY, "jumps", lambda a, c, p: [(2022, 1, 2, 5, 9)] if c == "Nvidia" else [])
    assert "Part of this growth was bought: a large acquisition lifted the revenue of Nvidia (FY2022)." in ask(agent, "Which sector grows fastest?")["answer"]
    assert "bought" not in ask(agent, "Which sector is the most profitable?")["answer"] and "grew" not in ask(agent, "Which sector is the most profitable?")["answer"]


def test_a_sold_business_is_no_fall(agent, monkeypatch):
    """Microsoft reports 180 for FY2022, but its FY2023 filing shows 140 for the same year: 140 -> 202 counts, not 180 -> 202."""
    real = X.WY.like_for_like
    monkeypatch.setattr(X.WY, "like_for_like", lambda db, c, rows, y: {**real(db, c, rows, y), **({"revenue": 140 * B} if (c, y) == ("Microsoft", 2023) else {})})
    assert X.yearly(agent, "Microsoft", 2020, 2025)[2023] == pytest.approx(202 / 140 - 1)


def test_one_year_asked(agent):
    assert "| Nvidia | FY2023 |" in ask(agent, "Average net margin of the technology sector in 2023")["answer"]


def test_beverages_are_two_companies():
    p = Q.rules_plan("beverages: who is going up most and how")
    assert p.companies == ["Coca-Cola", "PepsiCo"] and p.sectors == [] and p.intent == "compare" and AG.route(p) == "compare"
    assert Q.rules_plan("tell me about coffee").companies == ["Starbucks"] and AG.route(Q.rules_plan("tell me about coffee")) == "company_analysis"
    d = Q.rules_plan("dividends of computers")
    assert d.companies == ["Apple", "Dell"] and AG.route(d) == "rag" and Q.with_names("dividends of computers") == "dividends of computers (Apple, Dell)"
    assert Q.rules_plan("compare airlines and railroads").group == "" and Q.with_names("Apple revenue") == "Apple revenue"
    llm = Q.QueryPlan(intent="sector_rank", sectors=["Consumer Goods"], metrics=["revenue"], source="llm")
    assert Q.merge(llm, p).companies == ["Coca-Cola", "PepsiCo"] and Q.merge(llm, p).sectors == []


def test_report(agent, monkeypatch):
    monkeypatch.setattr(X.S, "all_sectors", lambda: ["Energy", "Technology"])
    text = X.report(agent)
    assert text.count("### ") == 9 and "NO ANSWER" not in text and AY.share(0.121) == "12.1%"
