"""The revenue of a lender or a utility is the total, not the part from contracts with customers; a rebuild lists what changed and can be taken back."""
import sqlite3
from datetime import date

import pytest

import financials_db as F
import validate_xbrl as V


@pytest.mark.parametrize("total", ["RevenuesNetOfInterestExpense", "RegulatedAndUnregulatedOperatingRevenue"])
def test_the_total_comes_before_a_part(total):
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE xbrl_facts(company, accn, unit, concept, value, start, end)")
    for concept, v in (("RevenueFromContractWithCustomerExcludingAssessedTax", 41e9), (total, 72e9)):
        con.execute("INSERT INTO xbrl_facts VALUES ('American Express','a','USD',?,?,'2025-01-01','2025-12-31')", (concept, v))
    assert V.xbrl_values(con, "American Express", "a", date(2025, 12, 31), "revenue")[0] == (total, 72e9)


def test_differences_undo_and_look(tmp_path, capsys):
    db = str(tmp_path / "facts.db")
    con = sqlite3.connect(db)
    cols = "company, fiscal_year, metric, value, status, xbrl_concept, note, pdf_value_text, pdf_unit, page, file_name"
    for t, v in (("financials", 72e9), ("financials_old", 41e9)):
        con.execute(f"CREATE TABLE {t}({cols})")
        con.executemany(f"INSERT INTO {t} VALUES (?,?,?,?,?,?,?,NULL,NULL,NULL,NULL)", [("Amex", 2025, "revenue", v, "sec_only", "R", None), ("Amex", 2025, "net_income", 10e9, "sec_only", "N", None)])
    con.execute("CREATE TABLE xbrl_facts(company, accn, unit, concept, value, start, end)")
    con.execute("INSERT INTO xbrl_facts VALUES ('Amex','a','USD','Revenues',72e9,'2025-01-01','2025-12-31')")
    con.commit()
    con.close()
    assert F.differences(db) == [("Amex", 2025, "revenue")]
    F.look(db, "Amex", 2025)
    assert "$41.00 billion [sec_only] -> $72.00 billion" in (out := capsys.readouterr().out) and "2025-12-31" in out
    F.undo(db)
    assert sqlite3.connect(db).execute("SELECT value FROM financials WHERE metric = 'revenue'").fetchone()[0] == 41e9


def test_a_figure_read_by_a_person(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(F, "HAND", tmp_path / "hand.csv")
    db = str(tmp_path / "facts.db")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE financials(company, fiscal_year, metric, value, status, pdf_value_text, note)")
    con.execute("INSERT INTO financials VALUES ('L3Harris',2025,'revenue',21865e6,'pdf_unchecked','21,865',NULL)")
    con.commit()
    with pytest.raises(SystemExit, match="Not the same"):
        F.confirm(db, "L3Harris", 2025, "revenue", "20,000", "45")
    F.confirm(db, "L3Harris", 2025, "revenue", "21,865", "45")
    assert con.execute("SELECT status FROM financials").fetchone() == ("pdf_verified",) and F.hand_checked() == {("L3Harris", 2025, "revenue"): (21865e6, "45")}


def test_a_stopped_build_does_not_lose_the_old_table(tmp_path, monkeypatch):
    db = str(tmp_path / "facts.db")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE financials(company, fiscal_year, metric, value, status)")
    con.execute("CREATE TABLE financials_old(company, fiscal_year, metric, value, status)")
    con.execute("INSERT INTO financials_old VALUES ('A',2025,'revenue',1,'sec_only')")
    con.commit()
    for name in ("build", "differences", "doubts"):
        monkeypatch.setattr(F, name, lambda db: None)
    monkeypatch.setattr(V, "run", lambda db: None)
    F.rebuild(db)
    assert con.execute("SELECT COUNT(*) FROM financials_old").fetchone()[0] == 1
