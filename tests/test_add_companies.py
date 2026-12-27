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


def test_exhibit_13_is_found():
    idx = {"directory": {"item": [{"name": "utx-12312018x10k.htm"}, {"name": "utx-12312018xex13.htm"},
                                  {"name": "utx-12312018xex21.htm"}, {"name": "R1.htm"}]}}
    assert AC.exhibit13(idx) == "utx-12312018xex13.htm"
    assert AC.exhibit13({"directory": {"item": [{"name": "a-10k.htm"}, {"name": "a-ex131.htm"}]}}) is None
    assert AC.exhibit13({}) is None
    assert AC.exhibit13({"directory": {"item": [{"name": "a2019-12x3110xkexh13.htm"}]}}) == "a2019-12x3110xkexh13.htm"


def test_exhibit_99_only_for_listed_companies():
    idx = {"directory": {"item": [{"name": "clx-10k.htm"}, {"name": "clx-ex991.htm"}]}}
    assert AC.exhibit13(idx, "Clorox") == "clx-ex991.htm"
    assert AC.exhibit13(idx, "Target") is None


INDEX_UTX_2019 = """<table class="tableFile" summary="Document Format Files">
<tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
<tr><td>1</td><td>10-K</td><td><a href="/ix?doc=/Archives/edgar/data/101829/000010182920000013/utx-20191231_d2.htm">utx-20191231_d2.htm</a> <span>iXBRL</span></td><td>10-K</td><td>696490</td></tr>
<tr><td>7</td><td>EX-13</td><td><a href="/ix?doc=/Archives/edgar/data/101829/000010182920000013/utx-20191231.htm">utx-20191231.htm</a></td><td>EX-13</td><td>5712013</td></tr>
<tr><td>8</td><td>EX-21</td><td><a href="/Archives/edgar/data/101829/000010182920000013/a2019-12x3110xkexhibit3.htm">a2019-12x3110xkexhibit3.htm</a></td><td>EX-21</td><td>135809</td></tr>
</table>"""

INDEX_CLX_2022 = """<table><tr><td>1</td><td>10-K</td><td><a href="/ix?doc=/Archives/edgar/data/21076/000002107622000026/clx-20220630.htm">x</a></td><td>10-K</td></tr>
<tr><td>7</td><td>EX-99.1</td><td><a href="/ix?doc=/Archives/edgar/data/21076/000002107622000026/clx-20220630_d2.htm">x</a></td><td>EX-99.1</td></tr>
<tr><td>8</td><td>EX-99.2</td><td><a href="/Archives/edgar/data/21076/000002107622000026/fy22clxex992reconofeconomi.htm">x</a></td><td>EX-99.2</td></tr></table>"""


def test_exhibits_found_by_type():
    assert AC.exhibits_by_type(INDEX_UTX_2019, "RTX") == ["utx-20191231.htm"]
    assert AC.exhibits_by_type(INDEX_CLX_2022, "Clorox") == ["clx-20220630_d2.htm"]
    assert AC.exhibits_by_type(INDEX_CLX_2022, "Visa") == []            # Exhibit 99.1 only for EX99_COMPANIES


def test_accession_index_url():
    base = "https://www.sec.gov/Archives/edgar/data/21076/000002107622000026"
    assert AC.accession_index_url(base) == base + "/0000021076-22-000026-index.htm"


def test_exhibit_99_name_rule_takes_99_1_only():
    assert AC.EX99.search("fy19clxex991annualreport.htm")
    assert not AC.EX99.search("fy22clxex992reconofeconomi.htm")
