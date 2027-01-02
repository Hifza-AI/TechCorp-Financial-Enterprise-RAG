"""The sources of the answers against the pages of the filings, and the reasons against the SEC figures (2 Jan 2027)."""
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "STAGE_1"))
fitz = pytest.importorskip("pymupdf")
import check_sources as S                                    # noqa: E402
import company_report as C                                   # noqa: E402

PAGE = "Americas net sales increased during 2025 compared to 2024 primarily due to higher net sales of iPhone and Services."
TABLE = "The following table shows Results data for Apple 2025:\nColumns: 2025, 2024\nTotal net sales -- 2025: $416,161, 2024: $391,035"
DELTA = {"2023": dict(operating_income=5521e6, net_income=4609e6), "2024": dict(operating_income=5995e6, net_income=3457e6), "2025": dict(operating_income=5822e6, net_income=5005e6)}


def filing(folder):
    doc = fitz.open()
    for text in ("Cover", "Total net sales   $ 416,161   $ 391,035", PAGE, "Nothing here"):
        doc.new_page().insert_textbox(fitz.Rect(50, 50, 400, 700), text)
    doc.save(folder / "Apple_2025_10K.pdf")


def test_passages_are_looked_up_on_their_page(tmp_path):
    filing(tmp_path)
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE financials(company, fiscal_year, metric, value, file_name)")
    con.execute("INSERT INTO financials VALUES('Apple', 2025, 'revenue', 1, 'Apple_2025_10K.pdf')")
    src = lambda text, *pages: dict(tag="S1", company="Apple", year=2025, pages=list(pages), text=text)
    answers = [dict(id=str(i), companies=["Apple"], sources=[s]) for i, s in enumerate(
        [src(PAGE, 3), src(TABLE, 2), src(PAGE, 1), src("The company opened forty new stores in Brazil and closed its plant in Texas during the year.", 3)])]
    count, bad = S.on_the_page(answers, con, S.P.PdfLibrary(tmp_path))
    assert count == {"on its page": 3, "not found": 1}
    assert len(bad) == 1


def test_the_page_next_to_the_named_one(tmp_path):
    filing(tmp_path)
    pdf = tmp_path / "Apple_2025_10K.pdf"
    assert S.P.true_pages(PAGE, [1], pdf) == [3] and S.P.true_pages(PAGE, [3], pdf) == [3]
    assert S.P.true_pages(TABLE, [3], pdf) == [2] and S.P.true_pages(TABLE + "\n" + PAGE, [2], pdf) == [2, 3]
    assert S.P.true_pages("Words that stand nowhere in the whole filing at all.", [1], pdf) == [1]
    entry = dict(sources=[dict(tag="S1", company="Apple", year=2025, pages=[1], text=PAGE)], citations=[dict(tag="S1", page="1")])
    assert S.P.correct(entry, S.P.PdfLibrary(tmp_path))["citations"][0]["page"] == "3"


def test_the_true_sentence_takes_the_place():
    src = dict(tag="S1", company="Delta Air Lines", company_key="Delta Air Lines", year=2025, text="Revenue increased on premium demand.")
    rows = [dict(year=int(y), **r) for y, r in DELTA.items()]
    check = C.Check("2025 5.00", "", [src], {"Delta Air Lines": rows})
    said = str(check("In 2025 Delta's profit rose to $5.00 billion as more flying added sales [S1].", company="Delta Air Lines"))
    assert said.startswith("In FY2025 Delta Air Lines' net income rose") and "daily business fell" in said and "more flying" not in said


@pytest.mark.parametrize("year, said, wrong", [
    (2025, "In 2025 profit rose to $5.00 billion as more flying and premium demand added sales, while cost increases partly offset the gain.", True),
    (2024, "In 2024 profit fell because costs rose, including pay increases and the CrowdStrike outage.", True),
    (2025, "In 2025 profit rose because gains on investments were larger.", False),
    (2025, "Profit from the daily business fell because costs rose.", False),
    (2025, "Profit rose although costs rose.", False),
    (2025, "Ticketing profit rose because more flights were sold.", False),
    (2024, "Profit was uneven: it fell in FY2024 as pay rose, then rose again.", True),
    (2025, "Delta made a profit of $5.00 billion last year, up from $3.46 billion, as more flying helped.", True)])
def test_the_reason_must_fit_the_daily_business(year, said, wrong):
    assert C.other_line(said, DELTA, None if "uneven" in said else year, ["deltaairlines"]) == (str(year) if wrong else None)


def test_the_currency_helped():
    text = "In 2025, total Franchised revenues and Company-owned and operated sales increased 3% (1% in constant currencies)."
    assert C.dollar_helped("A stronger dollar lowered the reported value of those foreign sales.", text)
    assert not C.dollar_helped("A stronger dollar lowered the foreign sales.", text.replace("3% (1%", "1% (3%"))
    assert not C.dollar_helped("Sales rose 3% last year.", text)


@pytest.mark.parametrize("said, gone", [
    ("Media expenses fell because marketing for networks was lower [S1].", "the year before"),
    ("Media expenses rose on content for the new service [S2].", ""),
    ("Profit jumped as marketing and rewards costs rose with spending [S1].", "higher costs"),
    ("Profit rose because sales grew faster than costs [S2].", ""),
    ("The new game added sales but the older ones took more away [S2].", "sales rose")])
def test_reasons_found_by_reading(said, gone):
    text = {"S1": "Expenses decreased in 2020 primarily due to lower spending on marketing related to our networks.", "S2": "Expenses increased in 2021 due to content for the new service, and sales grew."}
    srcs = [dict(tag=t, company="Comcast", company_key="Comcast", year=2021, text=x) for t, x in text.items()]
    rows = [dict(year=2020, revenue=103e9, net_income=10e9, operating_income=17e9), dict(year=2021, revenue=116e9, net_income=14e9, operating_income=20e9)]
    check = C.Check("2021", "", srcs, {"Comcast": rows})
    assert bool(str(check(said, year=2021))) is not bool(gone)
    assert gone in " ".join(check.gone)


def test_the_dollar_in_the_sentence_after():
    src = dict(tag="S1", company="McDonald's", company_key="McDonalds", year=2025, text="In 2025, sales increased 3% (1% in constant currencies) on positive results.")
    check = C.Check("3 1 2025", "", [src], {})
    assert "rising dollar" not in str(check("Last year total sales rose 3% [S1]. A rising dollar holds back the reported growth."))


def test_two_years_and_a_cause_in_front():
    rows = {"2022": dict(operating_income=6245e6, net_income=3826e6), "2023": dict(operating_income=4912e6, net_income=3972e6), "2024": dict(operating_income=5559e6, net_income=4331e6)}
    assert C.other_line("Cost cuts lifted profit in FY2023 and FY2024 even as sales fell.", rows, None, ["fedex"]) == "2023"
    assert C.other_line("Cost cuts lifted profit in FY2024 even as sales fell.", rows, None, ["fedex"]) is None


@pytest.mark.parametrize("said, source, gone", [
    ("North America earned less as office and advertising costs did not fall enough [S1].", "Reported EBIT decreased 26%, reflecting lower revenues and higher selling and administrative expense.", "these costs rose"),
    ("Inflation raised costs faster than prices could follow [S1].", "Margin expansion was offset by 360 basis points, driven by inflation.", "the margin grew"),
    ("Profit rose, but only because it stopped depreciating assets [S1].", "Operating income increased primarily due to the cessation of depreciation and higher revenues.", "more than one reason"),
    ("Costs rose faster than prices [S1].", "Operating margin decreased primarily due to inflation.", "")])
def test_what_the_source_says_against_it(said, source, gone):
    check = C.Check("26 360", "", [dict(tag="S1", company="Nike", company_key="Nike", year=2020, text=source)], {})
    assert bool(str(check(said))) is not bool(gone) and gone in " ".join(check.gone)


def test_every_source_stands_behind_its_own_sentence():
    """Found by Hifza on the page of Block: three sources behind the bitcoin loss, one about marketing, one about revenue, one that explains a line (2 Jan 2027)."""
    texts = {"S1": "Sales and marketing expenses increased by $288.8 million, driven by marketing and advertising costs.",
             "S2": "Remeasurement loss (gain) on bitcoin investment is the result of gains or losses arising from remeasurements of our bitcoin investment.",
             "S3": "This increase in revenue was driven by growth in Square processing and Afterpay.",
             "S4": "Cash provided by operating activities was $2.6 billion, adjusted for share-based compensation; and losses on bitcoin remeasurement."}
    check = C.Check("2025", "", [dict(tag=t, company="Block", company_key="Block", year=2025, text=x) for t, x in texts.items()], {})
    said = str(check("Block is still profitable and its sales grow. Running costs went up, including spending on marketing and advertising. A bitcoin investment also lost money [S1][S2][S3].", own=True))
    assert said == "Block is still profitable and its sales grow [S3]. Running costs went up, including spending on marketing and advertising [S1]. A bitcoin investment also lost money [S4]."


def test_a_headline_with_a_wrong_reason():
    rows = {"2024": dict(operating_income=892e6, net_income=2897e6), "2025": dict(operating_income=1708e6, net_income=1306e6)}
    assert str(C.honest_title("Profit falls as marketing costs rise", rows, 2025, "Block")) == "Profit fell for reasons outside the daily business"
    assert C.honest_title("Profit falls as the tax bill returns", rows, 2025, "Block") == "Profit falls as the tax bill returns"
