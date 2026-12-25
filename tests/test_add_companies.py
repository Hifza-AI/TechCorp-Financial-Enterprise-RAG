"""The 60 added companies bring every sector to 10, and the right ten 10-K filings are picked for each."""
import add_companies as AC
import sectors as S


def test_sixty_new_companies_unique():
    tickers = [t for _, t, _ in AC.NEW_COMPANIES]
    assert len(AC.NEW_COMPANIES) == 60 and len(set(tickers)) == 60
    assert all(s in S.all_sectors() for _, _, s in AC.NEW_COMPANIES)


def test_only_original_10k_forms():
    sub = {"form": ["10-K", "10-K/A", "10-Q", "8-K", "10-K"],
           "reportDate": ["2025-12-31", "2025-12-31", "2025-09-30", "", "2024-12-31"],
           "accessionNumber": ["a1", "a2", "a3", "a4", "a5"],
           "primaryDocument": ["k25.htm", "ka.htm", "q.htm", "8k.htm", "k24.htm"]}
    assert AC.ten_k_rows(sub, 7) == [("2025-12-31", "a1", "k25.htm", 7), ("2024-12-31", "a5", "k24.htm", 7)]


def test_pick_the_ten_latest_years_by_year_end():
    rows = [(f"{y}-12-31", f"a{y}", f"k{y}.htm", 1) for y in range(2010, 2026)]
    rows.append(("2026-01-30", "a2026", "k2026.htm", 2))        # a January year end counts as 2026 (like Dell)
    rows.append(("2027-01-29", "a2027", "k2027.htm", 2))        # beyond FY2026: left out
    picked = AC.pick_years(rows)
    assert sorted(picked) == list(range(2017, 2027))
    assert picked[2026] == ("a2026", "k2026.htm", 2)            # the CIK of each filing is kept (Disney: two CIKs)


def test_companies_with_several_ciks():
    assert AC.CIKS["DIS"] == [1001039, 1744489]
    assert {"EA", "WBD", "XOM"} <= set(AC.CIKS)


def test_doc_url_and_pdf_name():
    assert AC.doc_url(1234, "0000123456-25-000001", "x-20251231.htm") == \
        "https://www.sec.gov/Archives/edgar/data/1234/000012345625000001/x-20251231.htm"
    assert AC.pdf_path("Procter & Gamble", 2025).name == "Procter & Gamble_2025_10K.pdf"


def test_early_january_year_end_belongs_to_the_year_before():
    assert AC.fiscal_label("2017-01-01") == 2016        # Domino's 52/53-week year
    assert AC.fiscal_label("2017-12-31") == 2017
    assert AC.fiscal_label("2026-01-30") == 2026        # Dell / Walmart: late January keeps its year
    rows = [("2017-01-01", "a16", "d16", 1), ("2017-12-31", "a17", "d17", 1), ("2018-12-30", "a18", "d18", 1)]
    assert sorted(AC.pick_years(rows)) == [2016, 2017, 2018]
