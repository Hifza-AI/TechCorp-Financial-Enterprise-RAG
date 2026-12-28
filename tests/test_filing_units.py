"""Amounts that lost the filing's unit (number_cards.py, 28 Dec 2026): sources get the filing's unit, and bare
thousands are repaired."""
import answer as A


def src(comp="Ametek", year=2021, text="| Goodwill | 5,238,726 |", typ="table"):
    return {"tag": "S1", "company": comp, "company_key": comp, "year": year, "section": "Notes", "pages": [60],
            "type": typ, "text": text}


def setup(monkeypatch, units):
    monkeypatch.setattr(A, "_FILING_UNITS", units)


def test_prompt_names_the_filing_unit(monkeypatch):
    setup(monkeypatch, {("Ametek", 2021): "thousands"})
    p = A.build_prompt("What was Ametek's goodwill?", [src()])
    assert "this filing reports amounts in thousands of USD" in p and "$6,355 thousand" in p


def test_heading_unit_wins_over_filing(monkeypatch):
    setup(monkeypatch, {("Ametek", 2021): "thousands"})
    p = A.build_prompt("q", [src(text="(in millions) | Goodwill | 5,239 |")])
    assert "figures in millions of USD" in p and "this filing reports" not in p


def test_bare_thousands_repaired(monkeypatch):
    setup(monkeypatch, {("Ametek", 2021): "thousands"})
    out = A.fix_filing_units("Goodwill was **$5,238,726** in fiscal 2021[S1].", [src()])
    assert "$5,238,726 thousand ($5.24 billion)" in out


def test_big_million_from_thousands_filing(monkeypatch):
    setup(monkeypatch, {("Cracker Barrel", 2022): "thousands"})
    out = A.fix_filing_units("debt was $423,249 million [S1]", [src("Cracker Barrel", 2022)])
    assert "$423,249 thousand ($423.25 million)" in out


def test_small_thousand_from_millions_filing(monkeypatch):
    setup(monkeypatch, {("Carlisle", 2018): "millions"})
    out = A.fix_filing_units("SG&A was $625.4 thousand [S4]", [src("Carlisle", 2018)])
    assert out == "SG&A was $625.4 million [S4]"


def test_left_alone_when_units_mix_or_unknown(monkeypatch):
    setup(monkeypatch, {("Ametek", 2021): "thousands", ("Apple", 2021): "millions"})
    t = "Goodwill was $5,238,726 [S1]."
    assert A.fix_filing_units(t, [src(), src("Apple")]) == t
    assert A.fix_filing_units(t, [src("Nobody")]) == t
    assert A.fix_filing_units("$1.55 per share and $12,000 shares", [src()]) == "$1.55 per share and $12,000 shares"


def test_already_marked_amounts_untouched(monkeypatch):
    setup(monkeypatch, {("Ametek", 2021): "thousands"})
    t = "Goodwill was $5,238,726 thousand ($5.24 billion) [S1]."
    assert A.fix_filing_units(t, [src()]) == t


def test_rules_ask_for_annual_per_share():
    assert "add the quarters" in A.SYSTEM_PROMPT


class _Fin:
    def __init__(self, con):
        self.con = con


def _db(rows, sec=()):
    """tables rows (company, year, unit, unit_src); sec rows (company, fiscal_year, metric, filing_year, scale)."""
    import sqlite3
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE tables(company TEXT, year INTEGER, unit TEXT, unit_src TEXT, statement INTEGER)")
    con.executemany("INSERT INTO tables VALUES (?,?,?,?,1)", rows)
    con.execute("CREATE TABLE metrics(company TEXT, fiscal_year INTEGER, metric TEXT, filing_year INTEGER)")
    con.execute("CREATE TABLE validation(company TEXT, fiscal_year INTEGER, metric TEXT, result TEXT, scale_unit TEXT)")
    for comp, fy, metric, filing, scale in sec:
        con.execute("INSERT INTO metrics VALUES (?,?,?,?)", (comp, fy, metric, filing))
        con.execute("INSERT INTO validation VALUES (?,?,?,'match',?)", (comp, fy, metric, scale))
    return con


def test_guessed_units_are_not_trusted(monkeypatch):
    # Target writes "(millions, except per share data)": facts.db guessed thousands from the document
    con = _db([("Target", 2020, "thousands", "document ka aam unit")] * 5 + [("TJX", 2020, "thousands", "table")] * 3)
    monkeypatch.setattr(A, "_FILING_UNITS", None)
    monkeypatch.setattr(A, "financial_data", lambda: _Fin(con))
    units = A.filing_units()
    assert ("Target", 2020) not in units and units[("TJX", 2020)] == "thousands"
    assert A.fix_filing_units("SG&A was $16,233 [S1].", [src("Target", 2020)]) == "SG&A was $16,233 [S1]."


def test_sec_confirmed_unit_comes_first(monkeypatch):
    # Dollar General: only a guess in the tables, but the SEC confirms thousands; Colgate: tables misread
    con = _db([("Dollar General", 2018, "thousands", "document ka aam unit"), ("Colgate", 2021, "thousands", "table")],
              sec=[("Dollar General", 2018, "revenue", 2018, "thousands"), ("Dollar General", 2018, "net_income", 2018,
                    "thousands"), ("Colgate", 2021, "revenue", 2021, "millions"), ("Colgate", 2020, "revenue", 2021,
                                                                                    "millions"),
                   ("Target", 2020, "revenue", 2020, "millions"), ("Target", 2020, "eps_diluted", 2020, None)])
    units = A.units_from(con)
    assert units == {("Dollar General", 2018): "thousands", ("Colgate", 2021): "millions",
                     ("Target", 2020): "millions"}


def test_billions_is_never_a_filing_unit():
    con = _db([("Duke Energy", 2018, "millions", "table")],
              sec=[("Duke Energy", 2018, "revenue", 2018, "billions"), ("Duke Energy", 2018, "net_income", 2018,
                                                                       "billions")])
    assert A.units_from(con) == {("Duke Energy", 2018): "millions"}


def test_parenthesis_unit_heading():
    assert A.table_unit("Consolidated Statements of Operations (millions, except per share data)") == "millions"
    assert A.table_unit("($ thousands)") == "thousands"
    assert A.table_unit("(in millions)") == "millions"
    assert A.table_unit("Weighted average shares (2019)") is None
    assert A.table_unit("Weighted average shares outstanding (thousands of shares)") is None


def test_check_units_report():
    import check_units as CU
    con = _db([("Target", 2020, "thousands", "document ka aam unit"), ("Apple", 2020, "millions", "table"),
               ("Apple", 2020, "thousands", "document ka aam unit"), ("Ametek", 2021, "thousands", "table"),
               ("Nobody", 2019, "millions", "document ka aam unit")],
              sec=[("Target", 2020, "revenue", 2020, "millions"), ("Apple", 2020, "revenue", 2020, "millions")])
    cover, agree, none, wrong = CU.report(CU.read(con))
    assert cover == {"SEC": 2, "tables": 1, "none": 1}
    assert agree == {"tables": [1, 0], "guess": [0, 2]}
    assert none == [("Nobody", 2019)]
    assert ("Target", 2020, "guess", "thousands", "millions") in wrong
