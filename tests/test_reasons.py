"""The library of reasons: management's own sentences, each with the result it is about, its direction and its page. The sentences are from real 10-Ks."""
import json

import pytest

import reasons as RS


def got(*texts, year=2025, sec="Item 7 > Results of Operations"):
    return RS.reasons_of([([34], sec, t) for t in texts], year)


@pytest.mark.parametrize("text, line, way, whole", [
    ("Net sales were $20,382 in 2025, up 1.4% from 2024, driven by net selling price increases of 2.1%.", "revenue", "up", 1),
    ("Sales and marketing expenses increased $282 million in 2025 due primarily to higher spend on brand advertising.", "expense", "up", 1),
    ("The decrease in income tax expense in 2025 was primarily due to the decrease in total income before tax.", "tax", "down", 1),
    ("Interest expense in 2025 increased primarily due to higher weighted-average borrowings.", "interest and other", "up", 1),
    ("Excluding these items in both periods, as applicable, Operating profit margin decreased primarily due to a decrease in Gross profit.", "operating income", "down", 1),
    ("This decrease in Gross profit margin was due to significantly higher raw and packaging material costs (420 bps).", "cost", "down", 1),
    ("Net cash provided by operating activities increased $2.1 billion, primarily due to lower working capital requirements.", "cash flow", "up", 1),
    ("Reported EBIT increased 10% for fiscal 2025 driven by higher revenues.", "operating income", "up", 1),
    ("BCA revenues increased by $18,633 million primarily due to higher deliveries.", "revenue", "up", 0),
    ("In EAME, sales declined 14 percent, primarily due to the unfavorable impact of currency.", "revenue", "down", 0),
    ("Net sales in the Hill's Pet Nutrition segment were up 2.9% from 2024, driven by net selling price increases of 3.0%.", "revenue", "up", 0)])
def test_the_result_its_direction_and_whose_it_is(text, line, way, whole):
    r, = got(text)
    assert (r["line"], r["direction"], r["whole"], r["pages"]) == (line, way, whole, [34]) and r["sentence"] == text


@pytest.mark.parametrize("text", [
    "Net sales increased 5% in 2025 compared with 2024.",                                                  # no reason
    "Net sales in 2024 decreased 3% compared with 2023, primarily due to lower volumes.",                   # two earlier years
    "Net sales in the fourth quarter of 2025 increased due to higher prices.",                             # a quarter
    "We expect net sales to increase in 2026 due to higher prices.",                                       # a forecast
    "Damage to our brands may negatively impact net sales because of lower member trust and growth.",      # a risk
    "Organic sales growth is defined as net sales growth excluding the impact because of currency."])       # a definition
def test_what_is_no_reason_of_this_year(text):
    assert got("Revenue rose in 2025 due to higher prices across all our products.", text)[1:] == []


def test_the_increase_is_about_the_sentence_before():
    a, b = got("Operating income of $448.1 million increased by $57.7 million, or 14.8%, in 2025 compared to 2024. This increase was primarily driven by "
               "favorable price. The increase was partially offset by inflation and tariffs.")
    assert a["line"] == b["line"] == "operating income" and a["before"].startswith("Operating income of $448.1") and a["direction"] == "up"
    # the year stands in the sentence before: this decrease is last year's
    assert got("Revenue rose in 2025 due to higher prices.", "Net sales fell 3% in 2024 compared to 2023. The decrease was due to lower volumes.")[1:] == []


def test_the_filings_own_name_for_its_year():
    # the filing of our year 2020 calls it fiscal 2021, or fiscal 2019: the latest year that it explains is "this year"
    for own in (2019, 2020, 2021):
        texts = [f"Net sales increased in fiscal {own} due to {x}." for x in ("higher prices", "new stores", "more traffic")]
        old = f"Net sales increased in fiscal {own - 1} due to acquisitions."
        assert len(got(*texts, old, year=2020)) == 3


def chunk(sec, text, pages):
    return {"company": "Acme", "year": 2025, "section_path": sec, "page_numbers": pages, "chunk_type": "text", "text": text}


def test_build_report_and_show(tmp_path):
    why = "Net sales increased 5% in 2025 due to higher prices across all products."
    chunks = [chunk("PART II > Item 7 > Net sales", why, [30]), chunk("Overview", why, [3]), chunk("PART I > Item 1A. Risk Factors", why.replace("5%", "6%"), [12]),
              chunk("Item 8 > Note 14 Income taxes", "Revenue is recognised as sales increase because of a new rule on assets.", [80]),
              chunk("PART II > Item 7 > Fourth quarter", "Net sales increased 9% due to a new product line.", [40])]
    f = tmp_path / "Acme_2025_10K_chunks.json"
    f.write_text(json.dumps(chunks), encoding="utf-8")
    said = []
    assert RS.build(tmp_path / "r.db", [f], log=said.append) == 1                         # the same sentence once; no risks, notes or quarters
    RS.report(tmp_path / "r.db", log=said.append)
    RS.show("acme", 2025, db=tmp_path / "r.db", log=said.append)
    text = "\n".join(said)
    assert "1 filings, 1 reasons" in text and f"p. 30 up   {why}" in text and not list(tmp_path.glob("*.part"))


def test_a_discussion_that_hangs_under_the_notes_is_read():
    # PepsiCo, FedEx, RTX, Estee Lauder: "Report of Independent Registered Public Accounting Firm > PBNA"
    sec = "Item 8 > Report of Independent Registered Public Accounting Firm > PBNA"
    assert len(got("Net revenue increased 4%, primarily driven by effective net pricing.", sec=sec)) == 1
    assert got("Net revenue increases are recorded because of the passing of control.", sec=sec) == []


def test_an_outlook_year_is_not_the_filings_own_year():
    # Dollar General 2021 calls its year 2020 and gives plans for 2021
    past = [f"Net sales increased in 2020 due to {x}." for x in ("new stores", "higher prices", "more traffic", "larger baskets")]
    assert len(got(*past, "Costs of sales increased for 2021 due to new wages.", year=2021)) == 5
