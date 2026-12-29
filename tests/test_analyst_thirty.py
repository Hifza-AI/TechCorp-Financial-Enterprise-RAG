"""What reading the 30 answers of the first run on every sector showed (29 Dec 2026). Each wrong sentence below stood in an
answer and no check had seen it; next to it stand true sentences that must pass."""
import sqlite3

import pytest

import agent as AG
import analysis as AN
import analyst as AY
import sec_facts as SF
import sectors as S
import xbrl_db
from test_analyst_all_sectors import correct_answer, world   # noqa: F401
import query_understanding as Q


def rows(name, **years):
    keys = ("revenue", "net_income", "net_margin", "fcf", "fcf_margin", "leverage")
    return [{"company": name, "fiscal_year": int(y[1:]), **dict(zip(keys, v))} for y, v in years.items()]


BOEING = rows("Boeing", y2020=(58.16e9, -11.87e9, -.204, -19.71e9, -.339, None), y2024=(66.52e9, -11.82e9, -.178, -14.31e9, -.215, None),
              y2025=(89.46e9, 2.23e9, .025, -1.88e9, -.021, 29.8))
CSX = rows("CSX", y2020=(10.58e9, 2.77e9, .261, 2.64e9, .249, 2.0), y2024=(14.54e9, 3.47e9, .239, 2.72e9, .187, 2.4),
           y2025=(14.09e9, 2.89e9, .205, 1.71e9, .121, 2.3))


@pytest.mark.parametrize("trend, name, wrong, right", [
    (BOEING, "Boeing", "Free cash flow remained negative at -$1.88 billion in FY2025, worsening the -2.1% free-cash-flow margin [F].",
     "Free cash flow stayed negative but improved to -$1.88 billion [F]."),
    (CSX, "CSX", "Its leverage rose to 2.3x [F].", "Its leverage rose to 2.3x from 2.0x in FY2020 [F]."),
    (CSX, "CSX", "Free cash flow climbed to $1.71 billion [F].", "Free cash flow fell to $1.71 billion [F]."),
    (CSX, "CSX", "Liabilities-to-equity climbed to 2.3x [F].", "Leverage improved to 2.3x [F]."),
])
def test_the_direction_of_every_measure(trend, name, wrong, right):
    assert AY.went_to(wrong, name, trend), wrong
    assert AY.went_to(right, name, trend) == [], right


def test_points_of_a_margin_are_no_dollars():
    basis = ("- NextEra Energy FY2025: net income $6.83 billion\n- Reason for the net margin change, NextEra Energy FY2025: net margin -3.1 "
             "points = interest, investments and other items -7.9 points (-8.7% of revenue after -0.8%)\n\nSOURCES:\n\nTotal 1,243 and 969")
    money = AY.amounts(basis)
    assert "no such dollar amount" in AY.wrong_money("Other items reduced it by $7.9 million [F].", money)[0]
    for ok in ("Net income was $6.8 billion [F].", "Revenue rose by $1.243 billion [S1].", "Salaries rose $969 million [S1]."):
        assert AY.wrong_money(ok, money) == [], ok
    assert AY.wrong_money("Net income was $6.83 million [F].", money)


def test_a_passage_counts_for_its_own_company_only():
    rx, who = AY.name_rx(["Woodward", "Northrop Grumman"])
    tags = {"S4": ("Woodward", ""), "S16": ("Northrop Grumman", "")}
    s = "Revenue rose 2%, helped by a rebound after a Boeing work stoppage [S4]."
    assert "passage of Woodward" in AY.wrong_source(s, "Northrop Grumman", rx, who, tags)[0]
    assert AY.wrong_source(s, "Woodward", rx, who, tags) == AY.wrong_source(s.replace("S4", "S16"), "Northrop Grumman", rx, who, tags) == []


def test_reasons_that_are_none():
    assert "not paid in cash" in AY.cash_reason("The reduction in cash flow reflects higher costs, including depreciation and amortization [S2].")[0]
    assert "no passage" in AY.cash_reason("Free cash flow fell to $4.30 billion, reflecting weaker cash generation [F].")[0]
    for ok in ("Free cash flow fell 9% to $98.77 billion [F].", "Cash flow fell due to higher tax payments [S2].",
               "Free cash flow rose because net income grew and depreciation was added back [S1].", "Net margin fell because of taxes [F]."):
        assert AY.cash_reason(ok) == [], ok
    tags = {"S1": ("Visa", "Net revenue increased primarily due to payments volume, partially offset by higher client incentives.")}
    assert AY.offset_turned("Revenue rose, driven by payments volume and higher client incentives [S1].", tags)
    assert AY.offset_turned("Revenue rose, driven by payments volume, despite higher client incentives [S1].", tags) == []


def test_numbers_against_the_word_between_them():
    assert AY.than_number("Liabilities-to-equity was 2.7x in FY2026, modestly lower than 2.5x in FY2021.")
    assert AY.than_number("Leverage is 7.0x, down from 2.7x in FY2020.")
    for ok in ("It is 2.7x in FY2026, higher than 2.5x in FY2021.", "The margin is 6.6%, up from 5.0%.", "Revenue rose 8%, up from $5 billion."):
        assert AY.than_number(ok) == [], ok
    assert AY.from_to("Liabilities-to-equity is improving from 1.1x in FY2020 to 0.9x.") == []        # lower leverage is better
    assert AY.from_to("Liabilities-to-equity improved from 2.0x in FY2020 to 2.3x.")


def test_runs_old_figures_and_places_in_the_group():
    t = rows("X", y2021=(5, -1, 0, 9e9, .2, 1), y2022=(4, -1, 0, 18.16e9, .231, 1), y2023=(3, 1, 0, None, None, 1), y2024=(6, 1, 0, None, None, 1))
    assert "2 in a row at most" in AY.in_a_row("Three consecutive net losses hurt.", "X", t)[0]
    assert AY.in_a_row("Two consecutive net losses hurt.", "X", t) == AY.in_a_row("Two straight years of revenue decline.", "X", t) == []
    assert "FY2022" in AY.old_cash_flow("Free cash flow remains robust at $18.16 billion [F].", "X", t)[0]
    assert AY.old_cash_flow("Free cash flow reached $18.16 billion in FY2022 [F].", "X", t) == []
    t[-1]["inside"] = {"average net margin": 3, "overall": 2}
    assert "third on average net margin" in AY.group_place("Its average net margin is 12.7%, placing it second in the Energy group.", "X", t)[0]
    assert AY.group_place("Its average net margin is third in the Energy group.", "X", t) == []


class Chain:
    def __init__(self, reply=""):
        self.reply = reply

    def generate(self, client, prompt, system=None, log=None):
        return "m", self.reply


def test_a_sentence_with_several_mistakes_is_taken_out_once():
    """The first version cut at the same place once per mistake and swallowed the right sentences behind it: the parts on
    McDonald's, Lowe's and J.B. Hunt were ruined."""
    own = "A, first: x 11.1% 22.2% 33.3%"
    places = {"latest net margin": [("Visa", "51.2%"), ("Mastercard", "45.6%")], "revenue growth per year": [("Mastercard", "16.5%"), ("Visa", "13.7%")]}
    wrong = "It has a net margin of 45.6% and growth of 16.5%, the lowest net margin."
    keep = "Payments volume rose. The network is large. Rivals are strong."
    text = f"## Analysis\n### Visa\nIt grew. {wrong} {keep}\n### Mastercard\nIt grew too. Volume rose. Rivals are strong."
    out, found, left, _ = AY.checked(text, own + " 45.6 16.5", places, None, Chain(), lambda m: None)
    assert len(found) >= 2 and len(left) >= 2
    assert out == text.replace(" " + wrong, "")


# ---------- the figures behind the answer ----------
DB = "CREATE TABLE financials(company TEXT, fiscal_year INTEGER, metric TEXT, value REAL, status TEXT)"


@pytest.fixture()
def energy(tmp_path, monkeypatch):
    """ConocoPhillips changes the name of its capital spending line after FY2022; Kimberly sells a business in FY2025."""
    db = tmp_path / "e.db"
    con = sqlite3.connect(db)
    con.execute(DB)
    con.executescript(xbrl_db.SCHEMA)

    def fact(c, year, concept, now, before):
        for v, y in ((now, year), (before, year - 1)):
            con.execute("INSERT INTO xbrl_facts VALUES (?,'us-gaap',?,?,'USD',?,?,?,?,'FY','10-K',?,?,NULL)",
                        (c, concept, concept, v, f"{y}-01-01", f"{y}-12-31", year, f"{year + 1}-02-01", f"{c}{year}"))
    names = ["ConocoPhillips", "NextEra Energy", "Kimberly", "Merger", "Duke Energy", "Chevron"]
    for i, c in enumerate(names):
        for y in range(2019, 2026):
            rev = 50e9 + 1e9 * (y - 2019)
            if c == "Merger" and y >= 2022:
                rev += 60e9
            if c == "Kimberly" and y == 2025:
                rev = 45e9
            if c == "ConocoPhillips" and y == 2020:
                rev = 20e9                                                     # the dip
            vals = {"revenue": rev, "net_income": rev * (.3 - .03 * i), "operating_income": rev * .35, "operating_cash_flow": rev * .4,
                    "capex": 5e9 + y - 2019, "total_liabilities": 9e9, "equity": 10e9, "cash": 1e9}
            if c == "ConocoPhillips" and y > 2022:
                del vals["capex"]
            for k, v in vals.items():
                con.execute("INSERT INTO financials VALUES (?,?,?,?,'sec_verified')", (c, y, k, v))
            for k in range(20):
                fact(c, y, f"Filler{k}", 1.0 + k, 1.0)
            fact(c, y, "Revenues", rev, 46e9 if c == "Kimberly" and y == 2025 else 1.0 if y == 2019 else rev)
            fact(c, y, "PaymentsToAcquireProductiveAssets" if y > 2022 else "PaymentsToAcquirePropertyPlantAndEquipment", 5e9 + y - 2019, 5e9 + y - 2020)
            fact(c, y, "PaymentsToAcquireInvestments", 7e9, 6e9)
            fact(c, y, "Goodwill", 30e9 if c == "Merger" and y == 2022 else 5e9, 5e9)
            fact(c, y, AY.TAX, rev * .05, 1.0)
    con.commit()
    con.close()
    monkeypatch.setattr(S, "all_sectors", lambda *a, **k: ["Energy"])
    monkeypatch.setattr(S, "companies_in", lambda s, *a, **k: names)
    monkeypatch.setattr(AY.A, "_NAMING", (set(), {}))
    monkeypatch.setattr(SF, "load_offsets", lambda con: {})
    return AG.Agent(str(db))


def look(agent, company):
    AY.complete(agent)
    plan = Q.rules_plan("Should I invest in Apple?")
    plan.intent, plan.companies = "advice", [company]
    res = agent.run("q", plan=plan)[1]
    st, lines, trend, _ = AY.enrich(agent, res, 5)
    return res.table[0], AY.spell(AY.facts_text(res, plan, 5, st, lines)), trend


def test_a_line_that_changed_its_name_is_followed(energy):
    assert energy.panel()["ConocoPhillips"][2023].get("capex") is None
    row, facts, _ = look(energy, "ConocoPhillips")
    assert [energy.panel()["ConocoPhillips"][y]["capex"] for y in (2023, 2024, 2025)] == [5e9 + 4, 5e9 + 5, 5e9 + 6]
    assert row["fcf_year"] == 2025 and "Old figure" not in facts
    assert "Change, ConocoPhillips FY2025 against FY2019" in facts and "against FY2020" not in facts      # not from the dip


def test_a_partial_figure_is_no_figure_and_gives_no_buy(energy):
    row, facts, _ = look(energy, "NextEra Energy")
    assert row["fcf_margin"] is None and "No free cash flow, NextEra Energy" in facts and "free cash flow $" not in facts.split("Method")[0]
    assert row["stance"] != "Buy"
    row.update(sector_score=80, flags=[], stance="Hold")
    assert AY.held_back(row) and "free cash flow figure makes it a Buy" in AY.what_changes(row)
    assert "no red flag, but no current free cash flow figure, so Hold" in AY.method_text([row], 5)


def test_last_year_like_for_like(energy):
    row, facts, trend = look(energy, "Kimberly")
    assert "Not like for like, Kimberly: the FY2024 10-K showed revenue of $55.00 billion, but the FY2025 10-K shows $46.00 billion" in facts
    assert row["restated"] and round(100 * row["last_year_growth"], 1) == -2.2 and "last-year growth -2.2% like for like" in facts
    assert "The two years are not like for like: the FY2025 10-K shows only $46.00 billion for FY2024" in row["growth_text"]
    assert "On the same basis revenue fell from $46.00 billion to $45.00 billion (-2%)" in row["growth_text"]


def test_a_merger_is_named(energy):
    row, facts, _ = look(energy, "Merger")
    assert "One big step, Merger: revenue rose 117% in FY2022 alone" in facts and "merger or acquisition" in facts and row["bought"] == [2022]
    table = AY.side_by_side([row, {**row, "name": "B", "bought": []}, {**row, "name": "C", "bought": []}])
    assert "% (b) |" in table and "Merger in FY2022" in table


def test_python_writes_the_red_flags():
    p = {"red_flags": ["Revenue fell 3 years in a row", "Net losses in 2 of the last 6 years", "High leverage: liabilities are 7.0x equity",
                       "Net margin dropped from 16.7% to 13.0%", "Cash fell 3 years in a row", "Negative free cash flow in FY2025"],
         "last_year": 2025, "first_year": 2020, "loss_years": [2021, 2023], "fcf_year": 2025, "rows": {
             y: {"revenue": (30 - y + 2020) * 1e9, "net_income": n * 1e9, "leverage": lev, "cash": (9 - y + 2020) * 1e9, "fcf": -1e9}
             for y, n, lev in ((2020, 5, 2.7), (2021, -1, 3), (2022, 4, 3), (2023, -7, 9), (2024, 4, 9.4), (2025, 3, 7.0))}}
    text = " ".join(AY.flag_details(p, [["interest, investments and other items", -.03]]))
    for part in ("Revenue fell 3 years in a row: from $28.00 billion in FY2022 to $25.00 billion in FY2025", "(FY2021, FY2023); the largest was "
                 "-$7.00 billion in FY2023", "7.0x equity (9.4x in FY2024, 2.7x in FY2020)", "from 16.7% in FY2020 to 13.0% in FY2025. Main reason",
                 "from $7.00 billion in FY2022 to $4.00 billion in FY2025", "Negative free cash flow in FY2025: -$1.00 billion"):
        assert part in text, (part, text)
    shown = AY.red_flag_text([{"name": "EOG", "flag_details": ["Revenue fell."]}, {"name": "Costco", "flag_details": []}])
    assert shown == "## Red flags\n- **EOG:** Revenue fell.\n- **Costco:** none."
    draft = ("## Verdict\nx [F]\n## Analysis\ny\n## Red flags\nEOG: none.\n## Recommendation\n- **The New York Times - Buy:** It grows.")
    out = AY.assemble(draft, [{"name": "New York Times", "stance": "Buy", "flags": [], "flag_details": []}], 5)
    assert "EOG: none" not in out and out.count("- **New York Times - Buy:**") == 1 and "It grows." in out


def test_small_things_a_reader_sees():
    t = AY.clean("Margin 15.8 % % [F] and risk (S3) [Why it moved, Visa FY2025].\n**Block** Recorded revenue.")
    assert t == "Margin 15.8% [F] and risk [S3].\n**Block** recorded revenue."
    assert AY.share(-0.0002) == "0.0%" and AY.points(.1981, .0756) == -12.2
    assert AY.moved("revenue", 123.73e9, 123.71e9, AN.money) == "revenue was flat at $123.71B (after $123.73B)"
    assert AY.part_words("income tax", -.063, .016) == "tax took 1.6% of revenue; in the year compared with it was a benefit of 6.3% of revenue"
    assert AY.NOTES.search("the “big move” noted in the data") and not AY.NOTES.search("a big step forward in data centers")


def test_new_mistakes_in_every_sector(world):                                                                    # noqa: F811
    """The same plants in all ten sectors: a foreign passage, points as dollars, the opposite direction of leverage."""
    db, agent, questions, names = world
    planted = missed = 0
    for row in questions:
        plan, res = agent.run(row["question"], plan=Q.rules_plan(row["question"], names))
        st, extra, trend, places = AY.enrich(agent, res, 5)
        basis = AY.facts_text(res, plan, 5, st, extra) + "\n\nSOURCES:\n\n(none found)"
        shown = [AY.R.display_name(c) for c in res.companies]
        tags = {f"S{i}": (n, "") for i, n in enumerate(shown, 1)}
        base = correct_answer(shown, res, trend, places, st)
        last = {n: max((r for r in trend if r["company"] == n), key=lambda r: r["fiscal_year"]) for n in shown}
        for i, n in enumerate(shown, 1):
            before = next(r for r in trend if r["company"] == n and r["fiscal_year"] == last[n]["fiscal_year"] - 1)
            a, b = before["leverage"], last[n]["leverage"]
            true = [f"Volume grew [S{i}]."]
            wrong = [f"Volume grew [S{i % len(shown) + 1}]."] if len(shown) > 1 else []
            if last[n].get("why"):
                wrong.append(f"This cost ${abs(100 * last[n]['why'][0][1]) + .037:.3f} million.")
            if a and b and f"{a:.1f}" != f"{b:.1f}":
                true.append(f"Leverage {'rose' if b > a else 'fell'} to {b:.1f}x.")
                wrong.append(f"Leverage {'fell' if b > a else 'rose'} to {b:.1f}x.")
            for x in true + wrong:
                text = base.replace("A rise in inventory", x + " A rise in inventory", i).replace(x + " A rise", "A rise", i - 1)
                hits = AY.rule_checks(text, basis + " 1.0", places, trend, {}, (), tags)
                if x in true:
                    assert hits == [], (row["question"], x, hits)
                else:
                    planted, missed = planted + 1, missed + (not hits)
    assert planted > 150 and missed == 0


def test_best_buy_is_a_company_and_no_advice():
    names = Q.company_aliases()
    assert Q.rules_plan("Compare Target and Best Buy", names).intent == "compare"
    assert Q.rules_plan("Should I buy Best Buy?", names).intent == Q.rules_plan("Should I buy Target?", names).intent == "advice"
