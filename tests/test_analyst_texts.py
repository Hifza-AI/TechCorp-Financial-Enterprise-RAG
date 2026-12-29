"""The sentences with figures are written by Python, the reasons and risks by the model (29 Dec 2026: in 30 real answers
nearly every wrong statement was a sentence of the model with a margin, a cash flow, a ratio or a period in it)."""
import pytest

import agent as AG
import analyst as AY
import sectors as S
from test_analyst import DATA, GOOD, FakeCache, FakeChain, agent, run                                              # noqa: F401
from test_analyst_all_sectors import world                                                                         # noqa: F401
from test_analyst_thirty import energy, look                                                                       # noqa: F401
import query_understanding as Q


def year(revenue, margin, fcf=1.0, leverage=1.0, operating=None):
    return {"revenue": revenue * 1e9, "net_income": revenue * margin * 1e9, "net_margin": margin, "operating_margin": operating,
            "fcf": None if fcf is None else fcf * 1e9, "fcf_margin": None if fcf is None else fcf / revenue, "leverage": leverage,
            "negative_equity": leverage is None}


def profile(rows, flags=(), ranks=None, name="Visa", **more):
    first, last = min(rows), max(rows)
    fcf = max((y for y in rows if rows[y]["fcf"] is not None), default=None)
    return {"company": name, "rows": rows, "last_year": last, "first_year": first, "red_flags": list(flags), "ranks": ranks or {},
            "revenue_cagr": (rows[last]["revenue"] / rows[first]["revenue"]) ** (1 / (last - first)) - 1, "fcf_year": fcf,
            "avg_net_margin": sum(r["net_margin"] for r in rows.values()) / len(rows), "latest": rows[last], **more}


def test_growth_in_words():
    p = profile({2020: year(10, .1), 2024: year(18, .1), 2025: year(20, .1)}, ranks={"growth": (2, 10)})
    assert AY.growth_text(p, [], []) == (
        "Revenue rose from $18.00 billion in FY2024 to $20.00 billion in FY2025 (+11%) [F]. Since FY2020 it went from $10.00 billion to "
        "$20.00 billion (+100%), or +14.9% per year, second of 10 in its sector [F].")
    flat = AY.growth_text(profile({2020: year(10, .1), 2024: year(20.02, .1), 2025: year(20, .1)}), [], [])
    assert flat.startswith("Revenue was flat at $20.00 billion in FY2025 after $20.02 billion in FY2024 [F].")
    sold = AY.growth_text(p, [(2021, 12e9, 9e9)], [(2021, 10e9, 16e9, None, None)])
    assert "the FY2021 10-K showed $12.00 billion and the next one $9.00 billion for the same year, usually because a business was sold" in sold
    assert "One year stands out and lifts the growth per year: FY2021 (+60%) [F]." in sold
    assert "stand out" not in AY.growth_text(p, [], [(y, 1e9, 2e9, None, None) for y in (2021, 2022, 2023)])        # Nvidia: no exception
    assert AY.change(26e6, 794e6) == " (31 times as much)" and AY.change(-1, 5) == "" and AY.change(10, 8) == " (-20%)"


def test_profit_names_the_real_reason():
    rows = {2020: year(10, .339, operating=.38), 2024: year(18, .379, operating=.422), 2025: year(20, .301, operating=.414)}
    tax = [("income tax", -.077, .05, .127), ("operations", -.008, .422, .414), ("interest, investments and other items", .006, .007, .013)]
    t = AY.profit_text(profile(rows, ranks={"margin": (3, 14)}), tax, [("income tax", -.08, .047, .127)])
    assert t == ("The net margin fell from 37.9% in FY2024 to 30.1% in FY2025 (-7.8 points), mainly because income tax took a larger part of "
                 "revenue (12.7% after 5.0%) [F]. It also hurt that the operating margin fell from 42.2% to 41.4% [F]. Working the other way, "
                 "interest, investments and other items added 0.6 points compared with FY2024 [F]. Over the whole period since FY2020 it fell by "
                 "3.8 points, from 33.9%, mainly because income tax took a larger part of revenue (12.7% after 4.7%) [F]. The average of these "
                 "years is 34.0%, third of 14 in its sector [F].")
    same = {2020: year(10, .30), 2024: year(18, .20), 2025: year(20, .20)}
    assert AY.profit_text(profile(same), None, None).startswith("The net margin was 20.0% in FY2025, the same as in FY2024 [F].")
    even = AY.profit_text(profile({**same, 2025: year(20, .201)}), [("operations", .023, .553, .576), ("income tax", -.026, .084, .11)], None)
    assert "Below the surface two things balanced each other: the operating margin rose from 55.3% to 57.6%, while income tax took a larger part" in even
    # a benefit that goes, comes or changes its size (Disney, NextEra Energy, AMD)
    assert AY.because("income tax", -.05, -.015, .035, "FY2025") == "the tax benefit of FY2025 (1.5% of revenue) was gone and tax took 3.5%"
    assert AY.because("income tax", .045, .014, -.031, "FY2024") == "tax turned into a benefit of 3.1% of revenue after taking 1.4% in FY2024"
    assert AY.because("income tax", -.121, -.124, -.003, "FY2020") == "the tax benefit was smaller (0.3% of revenue after 12.4%)"


def test_cash_and_debt_in_words():
    def t(*years, **more):
        return AY.cash_text(profile(dict(zip((2020, 2024, 2025), years)), **more))
    up = t(year(10, .1, 1), year(20, .1, 2), year(20, .1, 3, .8))
    assert up == ("Free cash flow rose from $2.00 billion in FY2024 to $3.00 billion in FY2025 (+50%), 15.0% of revenue [F]. Free cash flow of "
                  "FY2020 was $1.00 billion [F]. Liabilities are 0.8x equity, after 1.0x in FY2024 and 1.0x in FY2020, a low level [F].")
    assert "turned negative: -$1.00 billion in FY2025, -5.0% of revenue after $2.00 billion in FY2024" in t(year(10, .1), year(20, .1, 2), year(20, .1, -1))
    worse = t(year(10, .1), year(20, .1, -1), year(20, .1, -2, 6.0))
    assert "stayed negative" in worse and "so more cash flowed out than the year before" in worse and "6.0x equity, after" in worse and "a high level" in worse
    old = t(year(10, .1), year(20, .1, 2), year(20, .1, None, None))
    assert "The latest trusted free cash flow is that of FY2024" in old and "FY2025 is not judged here" in old and "equity is negative" in old
    assert "splits capital spending into several lines" in t(*[year(10, .1, None)] * 3, name="NextEra Energy")


def test_what_moved_the_cash_flow():
    """Duke Energy, 29 Dec 2026: the model blamed "competition risks" for a negative cash flow. The two parts are known."""
    rows = {2020: year(10, .1), 2024: year(20, .1, .05), 2025: year(20, .1, -1.7)}
    t = AY.cash_text(profile(rows, spent={2024: (12.33e9, 12.28e9), 2025: (12.3e9, 14e9)}))
    assert ("Cash from operations fell from $12.33 billion to $12.30 billion, and capital spending rose from $12.28 billion to $14.00 billion; the "
            "spending of FY2025 was higher than the cash that came in [F].") in t
    assert "Cash from operations" not in AY.cash_text(profile(rows, spent={2025: (12.3e9, 14e9)}))


def test_companies_without_an_operating_income_line():
    """Chevron and ConocoPhillips print none: then profit before tax and tax give the reason."""
    rows = {2024: year(54.745, .169), 2025: year(58.944, .136)}
    parts = AY.margin_bridge(rows, {2024: .081, 2025: .062})
    assert [(n, round(100 * d, 1)) for n, d, _, _ in parts] == [("profit before tax", -5.2), ("income tax", 1.9)]
    t = AY.profit_text(profile(rows), parts, None)
    assert "(-3.3 points), mainly because the profit before tax fell from about 25.0% to 19.8% of revenue [F]. Working the other way, income tax took" in t
    assert "Main reason: profit before tax" in AY.bridge_line("Chevron", rows, parts) and AY.BEFORE_TAX in AY.LOOK_FOR


def test_places_in_debt_and_an_old_cash_flow():
    """"eighth lowest of 10" is the third highest, and the cash flow of FY2022 is no praise in FY2025 (ConocoPhillips)."""
    p = profile({2020: year(10, .3), 2024: year(18, .3, 4), 2025: year(20, .3, None, 2.7)}, ranks={"cash": (1, 9), "debt": (8, 10), "growth": (5, 10)})
    assert AY.for_and_against(p) == ([], ["liabilities of 2.7x equity (third highest of 10)"])
    p["ranks"]["debt"] = (10, 10)
    assert "(highest of 10)" in AY.for_and_against(p)[1][0]
    p["ranks"]["debt"] = (1, 10)
    assert "liabilities of 2.7x equity (lowest of 10)" in AY.for_and_against(p)[0]


def test_for_and_against_and_the_verdict():
    rows = {2020: year(10, .30), 2024: year(18, .30, 10), 2025: year(20, .25, 2)}
    pros, cons = AY.for_and_against(profile(rows, ["Cash fell 3 years in a row"], {"growth": (1, 10), "margin": (9, 10)}))
    assert pros == ["revenue growth of +14.9% per year (first of 10)"]
    assert cons == ["cash on hand fell 3 years in a row", "a net margin that fell 5.0 points in FY2025", "free cash flow that fell 80% in FY2025",
                    "an average net margin of 28.3% (ninth of 10)"]
    calm = {2020: year(10, .30), 2024: year(18, .30), 2025: year(20, .30)}
    assert AY.for_and_against(profile(calm, ranks={"growth": (1, 10), "margin": (5, 10)}))[1] == [
        "no red flag; its weakest point is an average net margin of 30.0% (fifth of 10)"]
    assert AY.for_and_against(profile(calm, ranks={"growth": (1, 10), "margin": (2, 10)}))[1] == ["no red flag and no weak place in its sector"]

    def row(name, stance, score, place, flags=(), sector="Retail"):
        return {"name": name, "stance": stance, "sector_score": score, "place": (place, 10), "sector": sector, "flags": list(flags),
                "pros": [], "cons": ["x"]}
    walmart, depot = row("Walmart", "Hold", 40, 8), row("Home Depot", "Hold, watch closely", 56.1, 5, ["High leverage"])
    t = AY.verdict_text([depot, walmart])
    assert t.startswith("**Walmart (Hold) has the stronger case than Home Depot (Hold, watch closely).** Home Depot has the higher score, but its "
                        "red flag counts more.\n\n**Walmart** (score 40 of 100, eighth of 10 in Retail). Nothing puts it in the top third")
    late = AY.verdict_text([row("A", "Buy", 66, 2), row("B", "Hold", 80, 1)])
    assert "B has the higher score, but it has no current free cash flow figure." in late
    assert AY.verdict_text([walmart, row("Target", "Hold", 40, 9)]).startswith("**Both are Hold, with the same score.**")
    assert "Target has the higher score.**" in AY.verdict_text([walmart, row("Target", "Hold", 41, 7)])
    assert "different sectors, so their scores are not compared" in AY.verdict_text([walmart, row("Visa", "Hold", 80, 1, sector="Payments")])
    assert AY.verdict_text([walmart]).startswith("**Walmart: Hold.** Its score is 40 of 100, eighth of 10 in Retail. ")
    five = AY.verdict_text([walmart, depot, row("Visa", "Buy", 80, 1)])
    assert "By our score, the 3 strongest companies in Retail are:" in five and "3. **Visa - Buy** (score 80)." in five


def test_only_a_real_purchase_is_called_a_merger(energy):                                                         # noqa: F811
    """Nvidia's goodwill rose by $15 billion while its revenue grew by $85 billion: that growth was not bought."""
    row, _, _ = look(energy, "Merger")
    assert "goodwill jumped in FY2022, so part of that growth came with a merger or acquisition" in row["growth_text"]
    AY._FIGURES.clear()
    import sqlite3
    con = sqlite3.connect(energy.db)
    con.execute("UPDATE xbrl_facts SET value = 9e9 WHERE company = 'Merger' AND concept = 'Goodwill' AND value = 30e9")
    con.commit()
    con.close()
    row, _, _ = look(energy, "Merger")
    assert "FY2022 (+117%)" in row["growth_text"] and "goodwill" not in row["growth_text"] and row["bought"] == []


# ---------- the model's part ----------
DRAFT = ("## Analysis\n### Visa Inc.\n**Risks:** Rivals cut prices [S2].\nLaws may change [S2].\n- Investor: Steady.\n**Mastercard**\nRisks:\n"
         "Rules may change [S4].\n## Recommendation\n- **Visa - Hold:** Steady.")


def test_the_parts_of_the_model_are_read():
    p = AY.written(DRAFT, ["Visa", "Mastercard"])
    assert p["Visa"] == {"Risks": "Rivals cut prices [S2]. Laws may change [S2].", "Investor": "Steady."}
    assert AY.unwritten(DRAFT, ["Visa", "Mastercard"]) == ["Mastercard"]                       # no word for an investor
    one = AY.written("## Analysis\nRisks: Rivals [S2].\nInvestor: Fine.\n## Recommendation\n", ["Visa"])
    assert set(one["Visa"]) == {"Risks", "Investor"}                                           # one company: the heading may be missing


def test_figures_of_the_model_without_a_passage_are_left_out():
    t = ("### Visa\nRisks: Revenue rose 15% to $45.90 billion. Volume may fall 8% [S1]. Laws change.\nInvestor: Growth of 13.7% per year.\n"
         "- **Visa - Hold:** Leads with 51.2% margin. It is steady.")
    assert AY.without_own_figures(t) == ("### Visa\nRisks: Volume may fall 8% [S1]. Laws change.\nInvestor: Growth of 13.7% per year.\n"
                                         "- **Visa - Hold:** It is steady.")                   # a part is never emptied: the checks see it


def test_a_sentence_said_twice_goes():
    a = "The company faces strong competition from rivals and private labels in every market."
    assert AY.without_repeats(f"Risks: {a} Costs may rise. {a[:-1]} too.") == f"Risks: {a} Costs may rise."


def test_python_and_the_model_side_by_side(agent):                                                                # noqa: F811
    a = run(agent, FakeChain(GOOD))["answer"]
    visa = a[a.index("### Visa"):a.index("### Side by side")]
    for part in ("**Growth.** Revenue rose from", "**Profitability.** The net margin", "**Cash and balance sheet.** Free cash flow",
                 "**Risks.** It faces price competition [S4].", "**For an investor.** A steady business."):
        assert part in visa, part
    assert "- **Mastercard - Hold, watch closely:** Against it: high leverage: liabilities are 6.0x equity. What would change it:" in a
    assert a.startswith("## Verdict\n**Visa (Hold) has the stronger case than Mastercard")


TAGS = {"S1": ("Visa", "Merchant segment sales rose 12.4% to $3,204 million because of volume."), "S2": ("Visa", "Rivals cut prices.")}
T = [{"company": "Visa", "fiscal_year": y, "revenue": r * 1e9, "net_margin": m, "operating_margin": o, "fcf": f * 1e9, "leverage": 0.7}
     for y, r, m, o, f in ((2023, 9, .08, .10, 5), (2024, 10, .10, .12, 4), (2025, 11, .12, .14, 3))]


def test_a_number_stands_in_the_passage_that_is_cited():
    for ok in ("Merchant segment sales rose 12.4% [S1].", "Merchant segment sales reached $3.2 billion [S1].", "It has 2 segments [S1].", "Rivals cut prices [S2]."):
        assert AY.not_in_passage(ok, TAGS) == [], ok
    assert '"12.4" stands in none of the cited passages (S2)' in AY.not_in_passage("Sales rose 12.4% [S2].", TAGS)[0]
    soft = AY.not_in_passage("Revenue of $45.90 billion came from volume [S1].", TAGS, {45.9})[0]
    assert soft.startswith("the figure 45.90") and not AY.must_go(AY.Problem(soft, 0, 9))      # a right figure is no reason to lose the sentence


@pytest.mark.parametrize("check, wrong, right", [
    (AY.segment_margin, "Operating income margin remained at 5.2% [S1].", "Operating margin of the U.S. segment was 5.2% [S1]."),
    (AY.segment_margin, "Its operating margin was 9.0%.", "Its operating margin was 14.0%."),
    (AY.debt_words, "Elevated leverage of 0.7x limits it.", "Low leverage leaves room."),
    (AY.cash_run, "Its cash flow fell four years in a row.", "Its cash flow fell two years in a row."),
    (AY.wrong_way, "Investors face margin pressure and rivals.", "Margin pressure could follow if prices fall."),
    (AY.wrong_way, "Declining sales weigh on it.", "It needs sales growth in Europe."),
    (AY.wrong_way, "Growing cash flow funds dividends.", "Higher margins than Mastercard help it."),
    (AY.wrong_way, "Margin pressure stemmed from storm costs [S1].", "Merchant margin pressure stemmed from storm costs [S1]."),
])
def test_words_that_do_not_fit_the_figures(check, wrong, right):
    assert len(check(wrong, "Visa", T)) == 1 and check(right, "Visa", T) == []


def test_a_direction_is_that_of_the_latest_year():
    """Chevron FY2025: "despite revenue growth" with revenue down 7% in the year and up 29% since FY2019."""
    t = [{"company": "Chevron", "fiscal_year": y, "revenue": r, "net_margin": .07, "operating_margin": None, "fcf": 1} for y, r in ((2019, 146), (2024, 203), (2025, 189))]
    assert AY.wrong_way("Volatile prices are a risk despite revenue growth.", "Chevron", t)
    assert not AY.wrong_way("It has shown revenue growth over the years.", "Chevron", t) and not AY.wrong_way("Falling revenue hurts.", "Chevron", t)


def test_no_reason_is_better_than_a_wrong_one():
    """Two sentences my own correction had made wrong in the first answer of version 9 (ConocoPhillips and Duke Energy)."""
    assert '"did not drive"' in AY.empty_reasons("Lower prices reduced revenue but did not drive the margin decline [S1].")[0]
    assert '"was not driven"' in AY.empty_reasons("Margin pressure was not driven by higher costs [S1].")[0]
    assert "keep cash flow negative" in AY.empty_reasons("Higher costs and competition risks keep cash flow negative.")[0]
    assert AY.empty_reasons("Higher prices drove revenue; free cash flow is negative.") == []
    tags = {"S1": ("ConocoPhillips", "Revenues increased $4,200 million due to higher volumes. This was partially offset by lower realized crude prices.")}
    assert AY.offset_turned("Revenue increased because of lower realized crude prices [S1].", tags)
    assert AY.offset_turned("The net margin declined because of lower realized crude prices [S1].", tags) == []        # the other direction: it fits


def test_notes_to_us_are_not_shown_to_the_reader():
    t = ("### X\nRisks: *(No passage directly names a risk; therefore omitted.)*\nRisks: Rivals [S2]. "
         "The company does not disclose more. Laws may change [S2].\nInvestor: N/A")
    assert AY.without_excuses(t) == "### X\nRisks: Rivals [S2]. Laws may change [S2]."
    assert AY.written("### Visa\nRisks: rivals cut prices [S2].", ["Visa"])["Visa"]["Risks"] == "Rivals cut prices [S2]."


def test_a_quotation_with_dots_counts_piece_by_piece():
    basis = "higher rates in 2025 and more storms than before"
    assert AY.unknown_quotes("It cites \u201chigher rates\u2026 and more storms\u201d.", basis) == []
    assert len(AY.unknown_quotes("It cites \u201chigher rates\u2026 and fewer storms\u201d.", basis)) == 1


def test_the_search_follows_the_direction_and_looks_again(agent):                                                 # noqa: F811
    """Chevron's first hits were tables of the statements, so the answer could not say why its revenue fell."""
    asked = []

    class Tables:
        def search(self, q, top_k=5):
            asked.append(q)
            why = "Sales decreased mainly due to lower crude oil prices." if "compared with" in q else "Consolidated statement of income."
            section = "Item 1A. Risk Factors" if "risk factors" in q else "Item 7 > Results"
            return {"matched": True, "results": [{"company": "Visa", "company_display": "Visa", "year": 2025, "section_path": section, "page_numbers": [3],
                                                  "chunk_type": "text", "text": why, "_m": {}}]}
    plan, res = agent.run("Should I invest in Visa?")
    trend = [{"company": "Visa", "fiscal_year": y, "revenue": r, "net_margin": m} for y, r, m in ((2024, 10, .10), (2025, 9, .10))]
    got = AY.passages(Tables(), res, plan, trend)
    assert "revenue decreased due to" in asked[0] and "earnings decreased mainly due to" in asked[1]
    assert [s["text"] for s in got][0] == "Sales decreased mainly due to lower crude oil prices."


def test_the_companys_own_name_of_a_year(monkeypatch):
    """Lowe's calls the year that ended in January 2026 "fiscal 2025"; here it is FY2026."""
    monkeypatch.setattr(AY.A, "fiscal_naming_info", lambda: ({"Lowes"}, {}))
    t = [{"company": "Lowes", "fiscal_year": 2026}]
    tags = {"S1": ("Lowes", "x")}
    assert "is FY2026 in this report" in AY.old_year_name("Sales rose in fiscal 2025 [S1].", t, tags)[0]
    assert AY.old_year_name("Sales rose in FY2026 [S1].", t, tags) == AY.old_year_name("Sales rose in fiscal 2025 [S1].", t, {"S1": ("Visa", "x")}) == []


def test_no_internet_during_the_check_is_an_error(agent):                                                         # noqa: F811
    """A25 and A26 were saved without any check when the internet stopped: now such an answer is an error and is made again."""
    class Down(FakeChain):
        def generate(self, client, prompt, system=None, log=None):
            if system == AY.REVIEW_SYSTEM:
                raise AY.A.NetworkDown("no internet")
            return super().generate(client, prompt, system, log)
    cache = FakeCache()
    assert run(agent, Down(GOOD), cache)["error"] == "network" and not cache


# ---------- Python's sentences against Python's own checks ----------
def test_what_python_writes_is_right_in_all_sectors(world):                                                       # noqa: F811
    """The checks were written for the model and know nothing of the writer: they must find nothing in his text."""
    db, agent_, questions, names = world
    seen = 0
    for row in questions:
        plan, res = agent_.run(row["question"], plan=Q.rules_plan(row["question"], names))
        st, extra, trend, places = AY.enrich(agent_, res, 5)
        basis = AY.facts_text(res, plan, 5, st, extra)
        text = "## Verdict\n" + AY.verdict_text(res.table) + "\n## Analysis\n" + "\n".join(
            f"### {r['name']}\n{r['growth_text']}\n{r['profit_text']}\n{r['cash_text']}" for r in res.table)
        assert AY.rule_checks(text, basis + text, places, trend) == [], row["question"]
        seen += text.count("[F]")
    assert seen > 500


# ---------- the reasons, word for word ----------
Y = [{"company": "Visa", "fiscal_year": y, "revenue": r * 1e9, "operating_margin": o, "net_margin": .1} for y, r, o in ((2024, 100, .20), (2025, 108, .18))]


def src(text, section="Item 7 > Results of Operations", company="Visa", tag="S1"):
    return {"tag": tag, "company": company, "section": section, "text": text, "type": "text"}


def said(*srcs, trend=Y, kind="revenue"):
    return [(rank, q, where) for rank, q, where, _ in AY.management_says("Visa", list(srcs), trend)[kind]]


def test_the_filing_gives_the_reason_itself():
    whole = "Net revenue increased $8.0 billion, or 8%, in 2025 compared with 2024 primarily due to higher payments volume."
    part = "Processing revenue increased 12% in 2025 driven by growth in transactions."
    assert said(src("Overview. " + part + " " + whole)) == [(0, whole, ""), (2, part, "")]
    text = AY.said_text(AY.management_says("Visa", [src(whole + " " + part)], Y)["revenue"])
    assert text == f"The 10-K gives the reason: \u201c{whole[:-1]}\u201d [S1]. It adds: \u201c{part[:-1]}\u201d [S1]."


@pytest.mark.parametrize("text, section", [
    ("Net revenue increased 3% in 2025 due to higher prices for our cards.", "Item 7 > Results of Operations"),              # not the company's 8%
    ("Net revenue decreased in 2025 due to lower prices for our cards in general.", "Item 7 > Results of Operations"),       # it rose
    ("Net revenue increased 8% in 2024 compared with 2023 due to higher prices.", "Item 7 > Results of Operations"),         # an older year
    ("Net revenue increased 8% due to higher prices for our cards.", "Item 7 > Full-Year 2024 Results"),
    ("Net revenue could increase 8% due to higher prices for our cards.", "Item 7 > Results of Operations"),
    ("Sales and marketing expenses increased 8% in 2025 due to higher pay of our staff.", "Item 7 > Results of Operations"),  # ServiceNow, A26
    ("Cost of revenue increased 8% in 2025 due to higher volumes of our cards.", "Item 7 > Results of Operations"),
    ("The segment revenue increased 8% in 2025 due to higher prices in the segment.", "Item 7 > Results of Operations"),     # which segment?
    ("Net revenue increased 8% in 2025 due to higher prices for our cards.", "Item 1A. Risk Factors"),
])
def test_sentences_that_are_no_reason_for_the_company(text, section):
    assert said(src(text, section)) == [], text


def test_a_part_of_the_company_is_named():
    """Church & Dwight, A04: the reason of its smallest segment was told as the reason of the whole company."""
    t = "Net revenue increased 21% in 2025 due to higher prices."
    assert said(src(t, "Item 7 > Europe")) == [(3, t, "Europe")] and said(src(t, "Item 7 > Net Sales")) == []
    assert "On Europe the 10-K says: " in AY.said_text(AY.management_says("Visa", [src(t, "Item 7 > Europe")], Y)["revenue"])
    named = "Net sales in Europe increased 7.0% in 2025 driven by volume growth of 0.5%."
    text = AY.said_text(AY.management_says("Visa", [src(named, "Item 7 > Europe")], Y)["revenue"])
    assert text.startswith("On a part of the business the 10-K says: \u201cNet sales in Europe")
    assert said(src(named, company="Mastercard")) == []
    assert said(src("Total revenue within SCS increased in 2025 primarily due to growth in our other businesses."))[0][0] == 2          # UPS, A29


def test_what_ends_an_avoid():
    def change(*flags):
        return AY.what_changes({"stance": "Avoid", "flags": list(flags)}).split(": ")[1]
    assert change("Revenue fell 3 years in a row", "Cash fell 5 years in a row", "Net margin dropped") == "fewer than three red flags."     # CSX earns well
    assert change("Net loss in FY2025") == "a profit." and change("Net loss in FY2025", "a", "b") == "a profit and fewer than three red flags."


def test_a_margin_goes_its_own_way():
    """Revenue and operating income can rise while the margin falls: a sentence on a rising margin of a part explains nothing."""
    down = "Gross margin decreased in 2025 primarily due to higher raw material costs."
    assert said(src(down), kind="profit") == [(1, down, "")]
    assert said(src(down.replace("decreased", "increased")), kind="profit") == []
    tax = "Our effective tax rate increased in 2025 primarily due to a new tax law in our home market."
    assert said(src(tax), kind="profit") == []                                                   # shown only when tax is the main reason
    with_tax = [Y[0], {**Y[1], "why": [["income tax", -.05]]}]
    assert said(src(tax), trend=with_tax, kind="profit") == [(1, tax, "")]


def test_every_quotation_is_in_the_passage(world):                                                                # noqa: F811
    text = ("- Fiscal 2025 compared with 2024. - Total sales increased 8 percent to $108.0 billion in 2025, driven by digital- only products "
            "(up 9%).\nMargins fell.")
    (_, q, _), = said(src(text))
    assert q == "Total sales increased 8 percent to $108.0 billion in 2025, driven by digital-only products (up 9%)."
    assert AY.unknown_quotes(f'It says "{q}"', text) == []


def test_a_heading_is_no_part_of_the_sentence():
    t = "Net sales were $108,000 in 2025, up 8% from 2024, driven by net selling price increases of 2.1%."
    for front in ("Net Sales Worldwide ", "Net Sales ", ""):                                      # Colgate-Palmolive
        assert said(src(front + t))[0][1] == t


def test_small_slips():
    t = [{"company": "Target", "fiscal_year": 2026, "flags": 1, "leverage": 1.8}]
    assert "it has one red flag" in AY.small_slips("Multiple red flags weigh on it.", "Target", t)[0]
    assert AY.small_slips("Multiple red flags weigh on it.", "Target", [{**t[0], "flags": 3}]) == []
    assert AY.small_slips("Costs pose upside risk.", "Target", t)
    assert "a moderate level" in AY.debt_words("Its leverage remains elevated.", "Target", t)[0]
    assert AY.clean("[Fact] (reason for net margin change) Cash fell.") == "Cash fell."
