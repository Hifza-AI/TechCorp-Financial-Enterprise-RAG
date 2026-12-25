"""A filing whose tables were parsed but gave no curated metric still gets a fiscal year (and so SEC numbers)."""
import sqlite3

from financials_db import filings_without_metrics


def make(rows_metrics, rows_tables):
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE metrics(company TEXT, fiscal_year INTEGER, metric TEXT, file_name TEXT)")
    con.execute("CREATE TABLE tables(company TEXT, year INTEGER, file_name TEXT)")
    con.executemany("INSERT INTO metrics VALUES (?,?,?,?)", rows_metrics)
    con.executemany("INSERT INTO tables VALUES (?,?,?)", rows_tables)
    return con


def test_missing_years_are_found():
    con = make([("PANW", 2021, "revenue", "P_2021"), ("PANW", 2022, "revenue", "P_2022")],
               [("PANW", 2021, "P_2021"), ("PANW", 2022, "P_2022"), ("PANW", 2023, "P_2023"),
                ("PANW", 2024, "P_2024")])
    assert filings_without_metrics(con) == {("PANW", 2023): "P_2023", ("PANW", 2024): "P_2024"}


def test_company_fiscal_year_shift_is_kept():
    # this company's fiscal year is one less than the year in its file names
    con = make([("Shift", 2020, "revenue", "S_2021"), ("Shift", 2021, "revenue", "S_2022")],
               [("Shift", 2021, "S_2021"), ("Shift", 2022, "S_2022"), ("Shift", 2023, "S_2023")])
    assert filings_without_metrics(con) == {("Shift", 2022): "S_2023"}


def test_company_without_any_curated_file_is_skipped():
    con = make([], [("Ghost", 2023, "G_2023")])
    assert filings_without_metrics(con) == {}
