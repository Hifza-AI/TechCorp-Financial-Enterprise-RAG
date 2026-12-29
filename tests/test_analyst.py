"""analyst: comparisons computed in Python, passages for reasons and risks, a fixed stance, a checked answer. No live
calls: a small financials table, fake retriever and fake model."""
import re
import sqlite3

import pytest

import agent as AG
import analyst as AY
import sectors as S

DATA = {   # revenue, net income, operating cash flow, capex, liabilities, equity (billions), first and last year
    "Visa": [(24.1, 12.3, 15.2, 0.7, 45.0, 37.0), (45.9, 23.5, 23.0, 1.0, 60.0, 37.5)],
    "Mastercard": [(15.3, 6.4, 7.2, 0.7, 27.0, 6.5), (32.8, 15.0, 17.6, 0.5, 46.5, 7.7)],
    "Paypal": [(21.5, 4.2, 5.8, 0.9, 50.0, 20.0), (33.2, 5.2, 6.4, 0.9, 61.0, 20.2)],
    "Block": [(9.5, 0.2, 0.4, 0.1, 7.0, 2.7), (24.2, 1.3, 1.6, 0.2, 18.0, 21.0)],
}
NAMES = ("revenue", "net_income", "operating_cash_flow", "capex", "total_liabilities", "equity")


@pytest.fixture()
def agent(tmp_path, monkeypatch):
    db = tmp_path / "f.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE financials(company TEXT, fiscal_year INTEGER, metric TEXT, value REAL, status TEXT)")
    for comp, (a, b) in DATA.items():
        for y in range(2020, 2026):
            t = (y - 2020) / 5
            for name, x0, x1 in zip(NAMES, a, b):
                con.execute("INSERT INTO financials VALUES (?,?,?,?,'sec_verified')",
                            (comp, y, name, (x0 + (x1 - x0) * t) * 1e9))
    con.commit()
    con.close()
    monkeypatch.setattr(S, "all_sectors", lambda *a, **k: ["Finance"])
    monkeypatch.setattr(S, "companies_in", lambda s, *a, **k: sorted(DATA))
    monkeypatch.setattr(AY.A, "_NAMING", (set(), {}))
    return AG.Agent(str(db))


class FakeChain:
    max_tokens = None

    def __init__(self, *drafts, reviews=("OK | all",), repairs=()):
        self.drafts, self.reviews, self.repairs = list(drafts), list(reviews), list(repairs)
        self.prompts, self.budgets, self.asked = [], [], []

    def generate(self, client, prompt, system=None, log=None):
        self.budgets.append(self.max_tokens)
        if system == AY.REVIEW_SYSTEM:
            return "or:test", self.reviews.pop(0) if self.reviews else "OK | all"
        if system == AY.REPAIR_SYSTEM:
            self.asked.append(prompt)
            return "or:test", self.repairs.pop(0) if self.repairs else ""
        self.prompts.append(prompt)
        return "or:test", self.drafts.pop(0) if len(self.drafts) > 1 else self.drafts[0]


class FakeCache(dict):
    def put(self, k, v):
        self[k] = v


class FakeRetriever:
    def search(self, q, top_k=5):
        comp = "Visa" if q.startswith("Visa") else "Mastercard"

        def r(c, year, section, text):
            return {"company": c, "company_display": c, "year": year, "section_path": section, "page_numbers": [30],
                    "chunk_type": "text", "text": text, "_m": {}}
        return {"matched": True, "results": [
            r(comp, 2025, "Item 7 > Results", f"{comp} revenue grew on cross-border volume."),
            r(comp, 2025, "Item 1A. Risk Factors", f"{comp} faces price competition."),
            r(comp, 2021, "Item 7 > Results", "an old year"), r("Paypal", 2025, "Item 7", "unrelated")]}


MC = "\n### Mastercard\nRisks: It faces price competition [S2].\nInvestor: A fast grower with much debt.\n"
GOOD = ("## Analysis\n### Visa\nRisks: It faces price competition [S4].\n"
        "Investor: A steady business." + MC + "## Recommendation\n- **Visa - Hold:** It earns more on every dollar.")


def run(agent, chain, cache=None, q="Compare Visa and Mastercard"):
    return AY.answer(q, FakeRetriever(), None, chain, FakeCache() if cache is None else cache, agent,
                     log=lambda m: None)


def test_stance_from_signal():
    assert AY.stance("strong: among the best in its group") == "Buy"
    assert AY.stance("weak: avoid for now") == "Avoid"
    assert AY.stance("mixed: be careful") == "Hold, watch closely"
    assert AY.stance("steady") == "Hold"


def test_facts_say_who_leads_and_which_way_things_moved(agent):
    chain = FakeChain(GOOD)
    e = run(agent, chain)
    p = chain.prompts[0]
    assert "Who leads, revenue growth per year: first Mastercard 16.5%, second Visa 13.8%" in p
    assert "Who leads, lowest liabilities/equity: first Visa 1.6x, second Mastercard 6.0x" in p
    assert "Fiscal years used: Mastercard FY2020-FY2025; Visa FY2020-FY2025" in p
    assert re.search(r"Visa: score [\d.]+/100, \w+ of 4 in our Finance group \(revenue growth per year \w+", p)
    assert "Change, Visa FY2025 against last year: revenue rose from" in p
    assert "average net margin FY2020-FY2025" in p and "within this comparison" not in p
    assert "liabilities/equity rose from 4.2x to 6.0x" in p and "Write exactly this and nothing else:" in p
    assert "score_in_pair" not in e["table"][0] and e["table"][0]["sector_score"] is not None
    assert {t["fiscal_year"] for t in e["trend"]} == set(range(2020, 2026))


def test_a_company_keeps_its_stance_whatever_it_is_compared_with(agent):
    pair = run(agent, FakeChain(GOOD))["stances"]
    alone = run(agent, FakeChain(GOOD), q="Should I invest in Visa?")["stances"]
    assert alone["Visa"] == pair["Visa"]
    assert pair["Mastercard"] == "Hold, watch closely"                  # liabilities are 6x equity


def test_passages_give_reasons_and_risks_of_the_latest_year(agent):
    p = (c := FakeChain(GOOD)) and run(agent, c) and c.prompts[0]
    assert "Visa revenue grew on cross-border volume." in p and "Visa faces price competition." in p
    assert "an old year" not in p and "unrelated" not in p


def test_only_the_wrong_sentence_is_written_again(agent):
    draft = GOOD.replace("A steady business.", "A steady business. It grows faster than Mastercard.")
    chain = FakeChain(draft, reviews=["OK | Visa volume\nWRONG | It grows faster than Mastercard | Mastercard 16.5%, Visa 13.7%"],
                      repairs=["1. Its margin is higher than that of Mastercard."])
    cache = FakeCache()
    e = run(agent, chain, cache)
    assert "**For an investor.** A steady business. Its margin is higher than that of Mastercard." in e["answer"]
    assert e["check"]["tested"] == 2 and len(e["check"]["found"]) == 1 and e["check"]["left"] == []
    assert "1. SENTENCE: It grows faster than Mastercard.\n   WRONG: It grows faster than Mastercard -> Mastercard 16.5%" in chain.asked[0]
    assert "A steady business." not in chain.asked[0].split("SENTENCES TO CORRECT:")[1] and len(chain.prompts) == 1
    assert set(chain.budgets) == {AY.ANSWER_TOKENS} and chain.max_tokens is None
    assert run(agent, chain, cache)["cached"] and len(chain.prompts) == 1


def test_a_company_left_out_is_asked_for_once_more(agent):
    chain = FakeChain(GOOD.replace(MC, "\n"), GOOD)
    e = run(agent, chain)
    assert len(chain.prompts) == 2 and "write a block for every company: Mastercard, Visa" in chain.prompts[1] and e["check"]["left"] == []
    assert run(agent, FakeChain(GOOD.replace(MC, "\n")))["check"]["left"] == ["no full analysis of Mastercard"]


def test_a_sentence_that_stays_wrong_is_taken_out(agent):
    """29 Dec 2026: the check found "more than doubling" for +90%, and the answer still said it."""
    wrong = "Revenue more than doubled over the five years, which few payment networks of this size have done [S3]."
    draft = GOOD.replace("price competition [S4].", f"price competition in every market of the world [S4]. {wrong} Its cards are used everywhere.")
    chain = FakeChain(draft, repairs=[f"1. {wrong}"] * 3)
    e = run(agent, chain)
    assert "doubled" not in e["answer"] and "every market of the world [S4]. Its cards are used everywhere." in e["answer"]
    assert e["check"]["left"][0].startswith("sentence taken out: ")
    fixed = FakeChain(draft, repairs=["1. Revenue rose steadily over the five years [S3]."])
    assert "Revenue rose steadily over the five years [S3]." in run(agent, fixed)["answer"] and len(fixed.asked) == 1


def test_unknown_numbers():
    basis = "- Apple: revenue $416.16B, 26.9% margin\n[S1] net sales 416,161 and services 109,158"
    assert AY.unknown_numbers("In FY2025 revenue was $416.2 billion, margin 26.9% [F]. 1. Services $109.2 billion.",
                              basis) == []
    assert len(AY.unknown_numbers("A margin of 23.7% [F].", basis)) == 1


def test_clean_brackets_and_disclaimer():
    t = AY.clean("Growth 16.5%【F】 and【S3†L1】 [F, S2].\nThis is not financial advice; consult a financial advisor.")
    assert t == "Growth 16.5%[F] and[S3] [F][S2]."
    assert AY.clean("Costs rose [ S1 ].") == "Costs rose [S1]."


def test_ordinary_questions_go_back_to_the_pipeline(agent):
    chain = FakeChain("x")
    assert run(agent, chain, q="What was Visa's revenue in 2025?") is None and chain.prompts == []


def test_review_lines_and_an_unreadable_review(agent):
    assert AY.read_review("1. OK | a\n- **WRONG** | Meta second on margin | Microsoft 40.3% is second\nhello") == \
        (2, ["Meta second on margin -> Microsoft 40.3% is second"])
    assert run(agent, FakeChain(GOOD, reviews=["Looks fine to me."]))["check"]["tested"] == 0


def test_python_writes_the_table_the_method_and_what_changes_a_stance(agent):
    a = run(agent, FakeChain(GOOD + "\n## How we reached this\nThree equally weighted parts."))["answer"]
    heads = [x for x in a.split("\n") if x.startswith("## ")]
    assert heads == ["## Verdict", "## Analysis", "## How we reached this", "## Red flags", "## Recommendation"]
    assert "| Net margin | 45.7% | 51.2% | Visa |" in a and "| Liabilities/equity (lower is better) | 6.0x | 1.6x | Visa |" in a
    assert "equally weighted" not in a and "Revenue growth per year is 40% of the score" in a
    assert "Mastercard: a score of 61.7 and one red flag, so Hold, watch closely." in a
    assert "What would change it: without its red flag (high leverage: liabilities are 6.0x equity) it is a Hold." in a
    alone = run(agent, FakeChain(GOOD), q="Should I invest in Visa?")["answer"]
    assert "Side by side" not in alone and "Visa 63.3 of 100, first of 4 in Finance" in alone


def test_the_stance_and_what_changes_it_come_from_the_rule():
    row = {"name": "Visa", "sector": "P", "sector_score": 82.8, "stance": "Buy", "flags": [], "place": (1, 10), "years": [2021, 2026]}
    t = "## Verdict\nv\n## Analysis\na\n## Recommendation\n- **Visa - Hold** - strong margin; a rise in leverage would prompt a downgrade."
    last = AY.assemble(t, [row], 5).split("\n")[-1]
    assert last == "- **Visa - Buy:** Strong margin. What would change it: a red flag or a score under 65 ends the Buy, and a net " \
                   "loss makes it Avoid."
    para = AY.assemble(t[:t.index("- **Visa")] + "**Buy** - the score is high.", [row], 5).split("\n")[-1]        # a line without a name
    assert para.startswith("- **Visa - Buy:** The score is high. What would change it:")
    assert "a score of 35 or more" in AY.what_changes({"stance": "Hold, watch closely", "sector_score": 20, "flags": []})


TECH = {"revenue growth per year": [("Nvidia", "66.9%"), ("AMD", "28.8%"), ("Meta Platforms", "18.5%"),
                                    ("Intuit", "17.4%"), ("Microsoft", "14.6%")],
        "last-year revenue growth": [("Nvidia", "65.5%"), ("AMD", "34.3%"), ("Meta Platforms", "22.2%"),
                                     ("Microsoft", "17.8%"), ("Intuit", "13.9%")],
        "latest net margin": [("Nvidia", "55.6%"), ("Microsoft", "40.3%"), ("Meta Platforms", "30.1%"),
                              ("Intuit", "21.3%"), ("AMD", "12.5%")],
        "latest free-cash-flow margin": [("Nvidia", "44.8%"), ("Intuit", "40.4%"), ("Meta Platforms", "22.9%"),
                                         ("Microsoft", "20.2%"), ("AMD", "19.4%")]}


def test_wrong_places_from_the_real_runs():
    wrong = ["**Meta Platforms** - Ranks second on growth (+18.5% per year) [F].",
             "**AMD** - Third on growth (+28.8% per year) [F].",
             "Nvidia leads on growth, followed by AMD on growth (28.8%) and Meta on profitability (30.1%) [F].",
             "**Microsoft** - it has the highest net margin of the five [F]."]
    for w in wrong:
        assert len(AY.wrong_places(w, TECH)) == 1, w
    right = ["**Nvidia** - Leads on growth (+66.9% per year) and posts the highest free-cash-flow margin [F].",
             "**Meta Platforms** - third on profitability (30.1%).", "**Intuit** - the second-best free-cash-flow margin.",
             "**Intuit** - Fourth on growth (+17.4% per year).", "**AMD** has the lowest net margin (12.5%).",
             "**Microsoft** - Fifth on growth but posts the second-highest net margin (40.3%).",
             "**Visa** is first of 10 on net margin in our group.", "Risks are described in the second paragraph."]
    for r in right:
        assert AY.wrong_places(r, TECH) == [], r


def test_wrong_comparison_with_than():
    pair = {"revenue growth per year": [("Mastercard", "16.5%"), ("Visa", "13.7%")],
            "last-year revenue growth": [("Mastercard", "16.4%"), ("Visa", "14.8%")],
            "latest net margin": [("Visa", "51.2%"), ("Mastercard", "45.6%")]}
    bad = AY.wrong_places("Visa shows stronger revenue growth, higher net margins and a healthier balance sheet than "
                          "Mastercard.", pair)
    assert bad == ['"stronger revenue growth than Mastercard" said of Visa -> on revenue growth per year Visa has 13.7% '
                   "and Mastercard 16.5%"]
    assert AY.wrong_places("Mastercard shows faster revenue growth than Visa.", pair) == []


def test_cash_sign():
    assert AY.cash_sign("Operating cash was boosted by a $2.2 B inventory increase and higher receivables [S5].")
    assert AY.cash_sign("Inflows were supported by a $2.2 B inventory build, which contributed to cash generation "
                        "despite margin pressure.")
    for ok in ("A $2.2 B rise in inventory reduced cash from operations.", "Inventory rose 12% on strong demand.",
               "Higher receivables used cash, partly offset by higher net income."):
        assert AY.cash_sign(ok) == []


def test_quotes_and_boasts():
    basis = "[S1] Revenue rose due to growth in nominal cross-border volume, processed transactions and payments."
    good = 'It cites "growth in nominal cross-border volume, processed transactions".'
    bad = 'It cites "record demand from every region of the world".'
    assert AY.unknown_quotes(good, basis) == [] and len(AY.unknown_quotes(bad, basis)) == 1
    assert AY.unquote(bad, basis) == "It cites record demand from every region of the world."
    assert any("industry-leading" in x for x in AY.rule_checks("Its industry-leading margin [F].", basis, {}))


def test_a_margin_move_adds_a_search_for_its_reason():
    trend = [{"company": "Meta Platforms", "fiscal_year": 2024, "net_margin": 0.379},
             {"company": "Meta Platforms", "fiscal_year": 2025, "net_margin": 0.301},
             {"company": "Visa", "fiscal_year": 2024, "net_margin": 0.549},
             {"company": "Visa", "fiscal_year": 2025, "net_margin": 0.540}]
    assert AY.margin_moved(trend, "META", 2025) and not AY.margin_moved(trend, "Visa", 2025)


def test_analyst_thinks_longer_and_resets(agent):
    seen = []

    class Chain(FakeChain):
        def generate(self, *a, **k):
            seen.append(AY.A.effort())
            return super().generate(*a, **k)
    run(agent, Chain(GOOD))
    assert set(seen) == {"medium"} and AY.A.EFFORT is None


TECH["lowest liabilities/equity"] = [("AMD", "0.2x"), ("Nvidia", "0.3x"), ("Microsoft", "0.7x"), ("Meta Platforms", "0.7x"),
                                     ("Intuit", "0.9x")]


def rows(name, **years):
    return [{"company": name, "fiscal_year": int(y[2:]), "revenue": r * 1e9, "net_income": n * 1e9, "net_margin": n / r,
             "fcf": None} for y, (r, n) in years.items()]


TREND = (rows("Visa", FY2021=(24.105, 12.311), FY2025=(40.0, 20.058), FY2026=(45.903, 23.504))
         + rows("AMD", FY2020=(9.763, 2.490), FY2024=(25.785, 1.641), FY2025=(34.639, 4.335))
         + rows("Meta Platforms", FY2020=(85.965, 29.146), FY2024=(164.501, 62.360), FY2025=(200.966, 60.458)))


def test_lowest_leverage_is_checked_too():
    bad = AY.wrong_places("**Nvidia** - Leads on growth (66.9%), and has the lowest liabilities-to-equity (0.3x) [F].", TECH)
    assert bad == ['"lowest liabilities-to-equity" said of Nvidia -> Nvidia is second on lowest liabilities/equity (0.3x); '
                   "first is AMD (0.2x)"]
    for ok in ("**AMD** has the lowest liabilities-to-equity (0.2x).", "**Nvidia** has the second-lowest leverage (0.3x).",
               "**Intuit** carries the highest leverage of the five (0.9x).", "**Meta Platforms** is third on leverage."):
        assert AY.wrong_places(ok, TECH) == [], ok


@pytest.mark.parametrize("sent, wrong", [
    ("Revenue climbed from $24.11 billion in FY2021 to $45.90 billion in FY2026, more than doubling over five years.", True),
    ("Revenue nearly doubled, from $24.11 billion to $45.90 billion.", False), ("Net income almost doubled [F].", False),
    ("Compared with Visa, AMD more than tripled its revenue.", False), ("Visa tripled its revenue.", True)])
def test_growth_words(sent, wrong):
    assert bool(AY.growth_words(sent, "Visa", TREND)) == wrong


def test_the_direction_of_a_margin_names_its_year():
    assert "above last year's 6.4% and below FY2020's 25.5%" in \
        AY.margin_direction("Its net-margin fell to 12.5% [F].", "AMD", TREND)[0]
    assert AY.margin_direction("Net margin fell from 25.5% in FY2020 to 12.5% [F].", "AMD", TREND) == []
    assert AY.margin_direction("Net margin improved to 12.5% from last year's 6.4% [F].", "AMD", TREND) == []
    assert AY.margin_direction("Net margin rose to 30.1% [F].", "Meta Platforms", TREND)


def test_inventory_never_helps_a_profit():
    assert AY.cash_sign("Net income climbed to $4.33 billion, helped by a $2.2 billion inventory build [S6].")
    assert AY.cash_sign("Revenue rose, helped by strong data-center demand; inventory rose too.") == []


def test_a_changed_stance_is_found_and_its_label_stays():
    t = "## Recommendation\n- **Visa - Hold:** strong growth."
    p = AY.rule_problems(t, "", {}, TREND, {"Visa": "Buy"})
    assert [x.what for x in p] == ['"Hold" for Visa -> the stance is "Buy"']
    assert AY.rule_checks(t.replace("Hold", "BUY"), "", {}, TREND, {"Visa": "Buy"}) == []
    ok = "## Recommendation\n* **Visa - HOLD, WATCH CLOSELY** - growth."
    assert AY.rule_checks(ok, "", {}, TREND, {"Visa": "Hold, watch closely"}) == []


def test_sentences_keep_their_labels_and_numbers():
    t = "### Visa\n- **Growth:** Revenue rose 1.5% vs. last year [F]. It was $45.9 billion ([F]). **Net** margin fell.\n## End\nVisa Inc. leads."
    assert [(u[2], u[3]) for u in AY.units(t, ["Visa", "AMD"])] == [
        ("Revenue rose 1.5% vs. last year [F].", "Visa"), ("It was $45.9 billion ([F]).", "Visa"), ("**Net** margin fell.", "Visa"),
        ("Visa Inc. leads.", "Visa")]
    assert [t[a:b] for a, b, *_ in AY.units(t, ["Visa"])][0] == "Revenue rose 1.5% vs. last year [F]."


def test_answer_reads_like_a_report():
    t = AY.clean("Margin 66.9 %[F], revenue $215.94 B ([F]), 1.6 \u00d7 and 0.3 x[F], as the FACTS table shows ([S2], [S3]).")
    assert t == "Margin 66.9%[F], revenue $215.94 billion [F], 1.6x and 0.3x[F], as the SEC-checked figures shows [S2][S3]."


def test_facts_give_sizes_and_both_directions():
    p = {"company": "AMD", "last_year": 2025, "avg_net_margin": 0.15, "rows": {
        y: {"revenue": r * 1e9, "net_income": n * 1e9, "net_margin": n / r, "fcf": None, "fcf_margin": None,
            "negative_equity": False, "leverage": 0.2}
        for y, (r, n) in {2020: (9.763, 2.490), 2024: (25.785, 1.641), 2025: (34.639, 4.335)}.items()}}
    f = AY.spell("\n".join(AY.company_facts(p)))
    assert "revenue rose from $9.76 billion to $34.64 billion (+255%)" in f
    assert "Large change, AMD: net margin rose from 6.4% to 12.5% (+6.1 points) between FY2024 and FY2025" in f
    assert "Two directions, AMD: the FY2025 net margin of 12.5% is above last year's 6.4% but below FY2020's 25.5%" in f


def test_the_passage_that_explains_revenue_comes_first(agent):
    class Two(FakeRetriever):
        def search(self, q, top_k=5):
            r = super().search(q, top_k)
            first = dict(r["results"][0], text="Operating expenses rose on higher compensation.")
            why = dict(r["results"][0], text="Data center revenue grew 68% from a year ago, driven by demand for AI computing.")
            return {"matched": True, "results": [first, why] + r["results"][1:]}
    chain = FakeChain(GOOD)
    AY.answer("Compare Visa and Mastercard", Two(), None, chain, FakeCache(), agent, log=lambda m: None)
    p = chain.prompts[0]
    assert p.index("driven by demand for AI computing") < p.index("Operating expenses rose")


def test_a_figure_of_another_company_or_year():
    own = {"Visa": {51.2, 45.90}, "Mastercard": {45.6, 32.79}}
    assert AY.wrong_company("The net margin was 45.6% [F].", "Visa", own) == \
        ['"45.6%" said of Visa -> that figure belongs to Mastercard']
    assert AY.wrong_company("Visa earned 51.2%, Mastercard 45.6% [F].", "Visa", own) == []
    assert AY.wrong_year("FY2025 net income was $62.36 billion [F].", "Meta Platforms", TREND) == \
        ['"$62.36 billion" given for FY2025 -> it is Meta Platforms\'s figure of FY2024']
    for ok in ("FY2025 net income was $60.46 billion [F].", "FY2025 net income fell from $62.36 billion to $60.46 billion [F]."):
        assert AY.wrong_year(ok, "Meta Platforms", TREND) == [], ok


def test_two_numbers_and_the_word_between_them():
    for wrong in ("Net margin fell from 27.2% in FY2025 to 29.5% in FY2026.", "Revenue rose from $24.1 billion to $950 million.",
                  "Free cash flow improved from $5.2 billion to $4.9 billion."):
        assert len(AY.from_to(wrong)) == 1, wrong
    for ok in ("Net margin fell from 37.9% to 30.1%.", "Revenue rose from $950 million to $1.2 billion.",
               "Margin rose from 2.0% to 2.0%.", "Growth came from 12 new stores and prices rose to 5%."):
        assert AY.from_to(ok) == [], ok


def test_a_name_that_starts_with_a_digit():
    t = "**3M** - Leads on growth [F].\n1. **Carlisle** grew.\n2) 3M fell."
    assert [(u[2], u[3]) for u in AY.units(t, ["3M", "Carlisle"])] == [("Leads on growth [F].", "3M"), ("grew.", "Carlisle"),
                                                                       ("3M fell.", "3M")]


def test_names_in_brackets_or_after_vs_are_not_the_subject():
    """This true sentence was taken out of the answer of 29 Dec 2026 as a wrong claim about Mastercard."""
    pair = {"latest net margin": [("Visa", "51.2%"), ("Mastercard", "45.6%")],
            "lowest liabilities/equity": [("Visa", "1.6x"), ("Mastercard", "6.0x")]}
    t = "Visa leads on latest net margin (51.2% vs. Mastercard's 45.6%) and has the lowest leverage (1.6x vs. 6.0x) [F]."
    assert AY.wrong_places(t, pair) == []
    assert len(AY.wrong_places(t.replace("Visa", "X").replace("Mastercard", "Visa").replace("X", "Mastercard"), pair)) >= 1


def test_a_risk_factor_is_no_cause_of_a_past_change():
    t = "The slight decline reflects higher expenses [S2] and intensifying pricing pressure described in the risk factors [S4]."
    assert "[S4] is a risk factor" in AY.risk_as_cause(t, {"S4"})[0] and AY.risk_as_cause(t, {"S9"}) == []
    for ok in ("Revenue grew due to volume [S1], but competition is a risk [S4].", "Margins fell because of taxes [S1]. ",
               "Pricing pressure could erode margins if discounts rise [S4].", "Revenue rose on volume [S1]; rivals pose a threat [S4]."):
        assert AY.risk_as_cause(ok, {"S4"}) == [], ok


def test_why_a_margin_moved_alphabet_2017(tmp_path):
    """-10.2 points, 7.9 of them the one-time tax of the 2017 tax law, and not "higher costs"."""
    r = {2016: {"net_margin": .2158, "operating_margin": .2627}, 2017: {"net_margin": .1142, "operating_margin": .2359}}
    parts = AY.margin_bridge(r, {2016: .0518, 2017: .1311})
    assert [(n, round(100 * d, 1)) for n, d, _, _ in parts] == [
        ("income tax", -7.9), ("operations", -2.7), ("interest, investments and other items", 0.4)]
    assert AY.bridge_line("Alphabet", r, parts) == (
        "Reason for the net margin change, Alphabet FY2017: net margin -10.2 points = income tax -7.9 points (tax took 13.1% of "
        "revenue after 5.2%), operations -2.7 points (operating margin 23.6% after 26.3%), interest, investments and other items "
        "+0.4 points (0.9% of revenue after 0.5%). Main reason: income tax")
    assert AY.margin_bridge(r, {2017: .13}) is None and AY.tax_shares(str(tmp_path / "none.db"), "X", r) == {}


def test_bold_figures_and_doubled_names_go():
    t = AY.clean("**AMD** AMD reported **$34.64 billion** in FY 2025, **+16%**; **Visa - Buy** stays.")
    assert t == "**AMD** reported $34.64 billion in FY2025, +16%; **Visa - Buy** stays."
