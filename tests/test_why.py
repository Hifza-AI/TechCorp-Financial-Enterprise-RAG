"""The long "why" answer: Python says what moved the result, management says why, wrong lines go. No network: a fake model replies."""
import sqlite3

import pytest

import agent as AG
import query_understanding as Q
import reasons as RS
import why as W

M = 1e6
# Boeing FY2018 and FY2019, as reported (USD millions)
DATA = {2018: {"revenue": 101127, "operating_income": 11987, "net_income": 10460}, 2019: {"revenue": 76559, "operating_income": -1975, "net_income": -636}}
SAID = "Commercial Airplanes revenues decreased by $25,249 million primarily due to lower 737 MAX deliveries."
GOOD = f"""**Short answer**
Boeing made a loss in FY2019 because deliveries of the 737 MAX stopped [S1].

**Reasons**
- **737 MAX deliveries:** Commercial Airplanes revenue fell by $25,249 million [S1].
- **Wrong number:** Costs were $99 billion [S1].
- **No source:** Boeing had bad luck.
- **Wrong source:** Pilots went on strike [S9].

**What it means**
Net income rose in the end. The loss hangs on one aircraft, so its return is what to watch."""


class Chain:
    max_tokens = timeout = None

    def __init__(self, says=GOOD):
        self.says, self.prompts = says, []

    def generate(self, client, prompt, system=None, log=None):
        self.prompts.append(prompt)
        return "fake", self.says


class Cache(dict):
    def put(self, k, v):
        self[k] = v


class Empty:
    def search(self, q, top_k=5):
        return {"matched": False}


@pytest.fixture
def agent(tmp_path, monkeypatch):
    db = tmp_path / "facts.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE financials(company TEXT, fiscal_year INTEGER, metric TEXT, value REAL, status TEXT)")
    con.execute("CREATE TABLE company_sectors(company TEXT, ticker TEXT, cik INTEGER, sector TEXT, sic TEXT, industry TEXT)")
    con.executemany("INSERT INTO financials VALUES ('Boeing',?,?,?,'sec_verified')", [(y, m, v * M) for y, r in DATA.items() for m, v in r.items()])
    con.execute("INSERT INTO company_sectors VALUES ('Boeing','BA',1,'Aerospace & Defense','','')")
    con.commit()
    con.close()
    lib = sqlite3.connect(tmp_path / "reasons.db")
    lib.execute("CREATE TABLE reasons (company TEXT, year INTEGER, file TEXT, line TEXT, scope TEXT, whole INTEGER, direction TEXT, sentence TEXT, before TEXT, page INTEGER, pages TEXT, section TEXT)")
    lib.execute("INSERT INTO reasons VALUES ('Boeing',2019,'Boeing_2019_10K','revenue','',0,'down',?,'',30,'30','Item 7 > Revenues')", (SAID,))
    lib.commit()
    lib.close()
    monkeypatch.setattr(RS, "DB", tmp_path / "reasons.db")
    return AG.Agent(str(db))


def ask(agent, q="Boeing ko 2019 mein loss kyun hua?", chain=None, cache=None):
    return W.answer(q, Empty(), None, chain or Chain(), Cache() if cache is None else cache, agent, log=lambda m: None)


def test_the_effects_add_up_to_the_change():
    old, new = ({k: v * M for k, v in DATA[y].items()} for y in (2018, 2019))
    for tax in (None, (1144 * M, -1623 * M)):
        parts = W.parts_of(old, new, tax)
        assert sum(p[3] for p in parts) == pytest.approx(-11096 * M) and parts[0][0] == "sales"
    assert dict((p, d / M) for p, _, _, d in parts)["income tax"] == 2767 and W.parts_of({}, new, None) == []
    # without operating income (oil companies) the rest has another name
    del old["operating_income"]
    assert [p[0] for p in W.parts_of(old, new, None)] == ["sales", "costs and other items before tax"]


def test_a_long_answer_with_table_reasons_and_meaning(agent):
    chain = Chain()
    e = ask(agent, chain=chain)
    text = e["answer"]
    assert text.startswith("Boeing's net income fell from $10.46 billion to -$636.0 million") or text.startswith("Boeing's net income fell")
    assert text.index("**Short answer**") < text.index("| What moved profit |") < text.index("**Reasons**") < text.index("**What it means**")
    assert "$25,249 million [S1]" in text and SAID in chain.prompts[0]
    for wrong in ("$99 billion", "bad luck", "Pilots", "Net income rose"):
        assert wrong not in text
    assert "its return is what to watch" in text and len(e["removed"]) == 4
    assert [c["tag"] for c in e["citations"]] == ["D1", "S1"] and e["citations"][1]["page"] == "30" and e["sources"][1]["file_name"] == "Boeing_2019_10K"


def test_second_time_from_the_cache(agent):
    chain, cache = Chain(), Cache()
    assert not ask(agent, chain=chain, cache=cache)["cached"] and ask(agent, chain=chain, cache=cache)["cached"] and len(chain.prompts) == 1


def test_a_story_of_several_years(agent):
    e = ask(agent, "Boeing ke sath pichhle 5 saal mein kya hua?", Chain("**Short answer**\nA bad turn.\n\n**Year by year**\n- **FY2019:** Deliveries stopped [S1].\n\n**What it means**\nWatch it."))
    assert e["kind"] == "story" and "| FY2019 | $76.56 billion |" in e["answer"] and "**FY2019:** Deliveries stopped [S1]" in e["answer"]


def test_other_questions_go_on_to_the_ordinary_answer(agent):
    for q in ("What was Boeing's revenue in 2019?", "Boeing ka cash 2019 mein kyun gira?", "Why did Boeing lose money in 2030?", "Compare Boeing and Apple", "Why is the sky blue?"):
        chain = Chain()
        assert ask(agent, q, chain) is None and chain.prompts == [], q


def test_sirs_questions_come_here():
    kind = lambda q: (W.question_kind(Q.rules_plan(q)) or [None])[0]
    assert kind("Why did Boeing's profit fall in 2019?") == "why" and kind("3M ke sath pichhle 5 saal mein kya hua?") == "story"
    assert kind("How has Adobe changed over the last 10 years?") == "story" and kind("Apple ki revenue 2023 mein kitni thi?") is None


def test_a_business_that_left_is_not_a_fall_of_sales(agent, monkeypatch):
    # 3M 2024: health care was spun off; the new report shows FY2023 without it
    rows = {2023: {"revenue": 32681 * M, "net_income": -6995 * M}, 2024: {"revenue": 24575 * M, "net_income": 4173 * M}}
    own = [{"concept": "Revenues", "now": 24575 * M, "before": 24610 * M}, {"concept": "NetIncomeLoss", "now": 4173 * M, "before": -6995 * M}]
    monkeypatch.setattr(W.AY, "own_figures", lambda db, c, y: own if y == 2024 else [])
    old = W.like_for_like("", "3M", rows, 2024)
    assert old["revenue"] == 24610 * M and old["restated"] and rows[2023]["revenue"] == 32681 * M
    own[0]["before"] = 32600 * M                                    # a small correction is no spin-off
    assert "restated" not in W.like_for_like("", "3M", rows, 2024)
    # in the story of several years the reader is told
    monkeypatch.setattr(W.AY, "own_figures", lambda db, c, y: [{"concept": "Revenues", "now": 76559 * M, "before": 80000 * M}] if y == 2019 else [])
    e = ask(agent, "Boeing ke sath pichhle 5 saal mein kya hua?", Chain("**Short answer**\nA turn.\n\n**Year by year**\n- **FY2019:** Deliveries stopped [S1]."))
    assert "the FY2019 report shows FY2018 revenue as $80.00 billion, not $101.13 billion" in e["answer"]


def test_the_answer_stays_in_the_year_of_the_question(agent):
    says = GOOD.replace("Net income rose in the end.", "The FY2020 loss came from one aircraft [FACTS].")
    e = ask(agent, chain=Chain(says))
    assert "The FY2019 loss came from one aircraft [D1]." in e["answer"] and any("another year" in x for x in e["removed"])


def test_what_decides_when_operating_income_goes_the_other_way():
    # Adobe FY2022: higher costs were paid for by higher sales; the tax turned net income down
    old = {"revenue": 15785 * M, "operating_income": 5802 * M, "net_income": 4822 * M}
    new = {"revenue": 17606 * M, "operating_income": 6098 * M, "net_income": 4756 * M}
    change = {m: (new[m], old[m]) for m in old}
    said = W.decisive(W.parts_of(old, new, (883 * M, 1252 * M)), change)
    assert said.startswith("Operating income rose") and "net income down is income tax (-$369.0 million)" in said
    boeing = {m: (DATA[2019][m] * M, DATA[2018][m] * M) for m in DATA[2018]}
    assert W.decisive(W.parts_of({k: v[1] for k, v in boeing.items()}, {k: v[0] for k, v in boeing.items()}, None), boeing) is None


def test_one_wrong_sentence_does_not_take_the_paragraph_with_it(agent):
    # 3M: the next sentence began with a year, so five sentences went for one sum of the model's own
    says = GOOD.replace("Net income rose in the end. The loss", "Charges came to $14.5 billion. 2019 was a one-off ke kaaran. The loss")
    text = ask(agent, chain=Chain(says))["answer"]
    assert "14.5" not in text and "2019 was a one-off ki wajah se. The loss hangs" in text
