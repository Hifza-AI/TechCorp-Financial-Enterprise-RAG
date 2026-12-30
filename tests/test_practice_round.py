"""What the ten practice questions of 30 Dec 2026 found: a wrong company from the word "new", $15 thousand for $15 million,
12 shares for 12 thousand, "± 1 point" without a direction, and "more than doubled" for +92%."""
import csv
from pathlib import Path

import pytest

import answer as A
import company_names as CN
import retriever as R

NAMES = [r["company"] for r in csv.DictReader(open(Path(A.__file__).parent / "sectors.csv", encoding="utf-8"))]


@pytest.fixture(scope="module")
def names():
    r = R.Retriever.__new__(R.Retriever)
    r.features, r.known_companies = {"tickers": True}, set(NAMES)
    r._build_aliases()
    return lambda q: sorted(r._detect_companies(q))


@pytest.mark.parametrize("question, company", [
    ("When did Darden plan to adopt the new revenue recognition standard?", ["Darden Restaurants"]),
    ("How many days did Donaldson take to pay its suppliers?", ["Donaldson"]),
    ("What are Estee Lauder's best selling brands?", ["Estee Lauder"]),
    ("Which company is the best investment?", []),
    ("How does a stronger dollar hurt Coca-Cola's global business?", ["Coca-Cola"]),
    ("What is the target asset allocation of Donaldson's pension plan?", ["Donaldson"]),
])
def test_ordinary_words_are_not_companies(names, question, company):
    assert names(question) == company


@pytest.mark.parametrize("question, company", [
    ("New York Times revenue 2017", ["New York Times"]), ("Best Buy's margin in 2021", ["Best Buy"]), ("take two bookings", ["Take-Two Interactive"]),
    ("old dominion revenue 2020", ["Old Dominion Freight Line"]), ("target revenue 2022", ["Target"]), ("Target's debt", ["Target"]),
    ("compare walmart and target revenue", ["Target", "Walmart"]), ("nike vs target", ["Target"]), ("western union fees", ["Western Union"]),
    ("Church and Dwight's sales", ["Church & Dwight"]), ("dollar general sales", ["Dollar General"])])
def test_the_companies_are_still_found(names, question, company):
    assert names(question) == company


def test_every_company_is_found_by_its_own_name(names):
    assert [n for n in NAMES if n not in names(f"What was the revenue of {R.display_name(n)} in 2021?")] == []


def source(company, year, text):
    return {"tag": "S1", "company": company, "company_key": company, "year": year, "section": "Stock Options", "pages": [94], "type": "text", "text": text}


def test_in_thousands_is_the_number_of_shares(monkeypatch):
    monkeypatch.setattr(A, "_FILING_UNITS", {("Clorox", 2018): "millions"})
    s = source("Clorox", 2018, "Number of Shares (In thousands) Options outstanding 7,080. As of June 30, 2018, there was $15 of unrecognized cost.")
    assert A.source_unit(s) == ("millions", "counts")
    assert "$15 means $15 million" in A.build_prompt("How much is not recognized yet?", [s])
    assert A.clean_answer("The unrecognized cost was $15 thousand [S1].", [s]) == "The unrecognized cost was $15 million [S1]."


def test_twelve_shares_are_twelve_thousand(monkeypatch):
    monkeypatch.setattr(A, "_FILING_UNITS", {("Jack Henry", 2022): "thousands"})
    table = ("There were 10 options exercised in 2022 at $87.27.\n" +
             "\n".join(f"Outstanding July 1, {y} -- Number of Shares: {n}, Weighted Average Exercise Price: 87.27" for y, n in ((2019, 32), (2020, "(22)"), (2021, 12))))
    text = A.passage_text(source("Jack Henry", 2022, table))
    assert "Number of Shares: 12 thousand, Weighted Average Exercise Price: 87.27" in text and "Shares: (22) thousand," in text
    assert "There were 10 thousand options exercised in 2022 at $87.27." in text
    big = table.replace(": 32,", ": 1,250,000,")
    assert A.passage_text(source("Jack Henry", 2022, big)) == big


def test_both_directions_are_asked_for():
    asks = lambda q: "Never merge two directions" in A.build_prompt(q, [source("Donaldson", 2026, "Rate of return | (4.0) | 4.0")])
    assert asks("By how much would the cost change if the rate of return were one percentage point higher or lower?")
    assert asks("How sensitive is the pension cost to the discount rate, what if it changes?")
    assert not asks("Did Boeing's cash go up or down between 2016 and 2017?")
    assert not asks("By how many percentage points did the operating margin change from 2022 to 2023?")


@pytest.mark.parametrize("said, right", [
    ("cash more than doubled, rising from $580 million at the end of 2019 to $1.11 billion in 2020", "cash nearly doubled, rising from $580 million at the end of 2019 to $1.11 billion in 2020"),
    ("sales doubled from $5.0 billion to $7.0 billion", "sales rose by 40% from $5.0 billion to $7.0 billion"),
    ("profit more than doubled from $100 million to $250 million", None), ("profit nearly doubled from $51 million to $100 million", None),
    ("costs doubled, from $2 million to $4.0 million", None), ("cash more than doubled in 2020", None)])
def test_doubled_is_checked(said, right):
    assert A.fix_doubled(said) == (right or said)


def test_a_dash_is_no_number():
    text = ("The following table shows Alternative Assumptions data for Donaldson 2026:\n+1% | (1)%\nRate of return | (4.0) | $ | 4.0\n"
            "Discount rate | 0.1 | $ | -")
    assert A.name_cells(text).split("\n")[1:] == ["Rate of return -- +1%: (4.0), -1%: 4.0",
                                                  "Discount rate -- +1%: 0.1, -1%: none (a dash in the table)"]
    for other in ("The following table shows Awards data for Clorox 2018:\nFair Value | per Share\nGranted | 155 | 135\nTotal | 156",
                  "The following table shows Notes data for X 2018:\n2025 | 2024 | Other Benefits", "a | b"):
        assert A.name_cells(other) == other


def test_the_number_of_a_standard_is_no_year():
    years = lambda q: {int(y) for y in R.Retriever.YEAR_PATTERN.findall(CN.no_standard_numbers(q))}
    assert years("According to Darden's 2017 10-K, the new standard (ASU 2014-09)") == {2017}
    assert years("What effect had ASU No. 2016-13 and 2016-02 in fiscal 2020?") == {2020}
    assert years("revenue in 2019-20 and 2021") == {2019, 2021}


def test_the_unit_is_written_once(monkeypatch):
    monkeypatch.setattr(A, "_FILING_UNITS", {("Jack Henry", 2022): "thousands"})
    assert A.clean_answer("It was $1,084 (thousand) [S1].", [source("Jack Henry", 2022, "Value: 1,084")]) == "It was $1,084 thousand ($1.08 million) [S1]."


def test_table_values_in_brackets_are_no_citations():
    assert A.clean_answer("It falls by $4.0 million [(4.0)] [S1], then no effect [-] [S1].") == "It falls by $4.0 million [S1], then no effect [S1]."


def test_the_introduction_names_the_real_number_of_companies():
    assert f"{A.N_COMPANIES} US public companies" in A.ABOUT_TEXT and "60 questions about the first 50 companies" in A.ABOUT_TEXT
