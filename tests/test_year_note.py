"""Companies that name a fiscal year by the year it starts (fiscal_naming.py): each of their sources says how its
years map to this system's years, so "fiscal 2020" finds Target's "2019" column (number_cards.py, 28 Dec 2026)."""
import answer as A


def src(comp="Target", year=2020, text="", typ="table"):
    return {"tag": "S1", "company": comp, "company_key": comp, "year": year, "section": "Item 8", "pages": [37],
            "type": typ, "text": text}


def setup(monkeypatch):
    monkeypatch.setattr(A, "_FILING_UNITS", {})
    monkeypatch.setattr(A, "_NAMING", ({"Target", "Lowes"}, {("Target", 2020): "2020-02-01",
                                                           ("Lowes", 2021): "2021-01-29"}))


TARGET_IS = ("The following table shows Consolidated Statements of Operations data for Target 2020: Columns: 2019, "
             "2018, 2017 Selling, general and administrative expenses -- 2019: 16,233, 2018: 15,723, 2017: 15,140")
LOWES_CF = ("The following table shows Consolidated Statements of Cash Flows data for Lowes 2021: Columns: 2021, 2020, "
            "2019 Net earnings -- 2021: 5,835, 2020: 4,281, 2019: 2,314")


def test_table_with_company_names(monkeypatch):
    setup(monkeypatch)
    note = A.year_note(src(text=TARGET_IS))
    assert "Target's fiscal 2019 (the year ended February 1, 2020) = this system's fiscal year 2020" in note
    assert "column 2019 = this system's 2020" in note


def test_table_with_dated_columns(monkeypatch):
    setup(monkeypatch)
    note = A.year_note(src("Lowes", 2021, LOWES_CF))
    assert "come from dates and already are this system's years (column 2021 (the year ended January 29, 2021))" in note


def test_text_passage(monkeypatch):
    setup(monkeypatch)
    note = A.year_note(src(text="SG&A rose in 2019 because of wage increases.", typ="text"))
    assert "a plain year such as 2019 or fiscal 2019 is Target's name (= this system's 2020)" in note


def test_other_companies_and_unbuilt_table(monkeypatch):
    setup(monkeypatch)
    assert A.year_note(src("TJX Companies", 2020, TARGET_IS)) == ""
    monkeypatch.setattr(A, "_NAMING", (set(), {}))
    assert A.year_note(src(text=TARGET_IS)) == ""


def test_prompt_carries_the_note_and_rule(monkeypatch):
    setup(monkeypatch)
    p = A.build_prompt("What was Target's SG&A in fiscal 2020?", [src(text=TARGET_IS)])
    assert "[S1] Target | fiscal year 2020 (year ended February 1, 2020) | table" in p and "column 2019 = this system's 2020" in p
    assert "16. A fiscal year in the question" in A.SYSTEM_PROMPT and "see rule 16" in A.SYSTEM_PROMPT


def test_table_years():
    assert A.table_years(TARGET_IS) == [2019, 2018, 2017]
    assert A.table_years("Net sales -- 2020: 5, 2019: 4") == [2020, 2019]
    assert A.table_years("no years here") == []
