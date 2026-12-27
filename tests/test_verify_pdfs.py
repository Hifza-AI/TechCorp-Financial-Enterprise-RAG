"""The PDF check reads the cover: the fiscal-year end date and the company word."""
import pytest

fitz = pytest.importorskip("fitz")
import verify_pdfs as V   # noqa: E402


def make_pdf(path, text, pages=70):
    doc = fitz.open()
    for i in range(pages):
        doc.new_page().insert_text((50, 72), text if i == 0 else f"page {i}")
    doc.save(path)


def test_right_cover_is_ok(tmp_path):
    p = tmp_path / "Textron_2025_10K.pdf"
    make_pdf(p, "UNITED STATES FORM 10-K For the fiscal year ended January 3, 2026 TEXTRON INC.")
    status, info = V.check("Textron", 2025, p)                  # early January -> FY2025
    assert status == "ok", info


def test_wrong_year_and_company_are_flagged(tmp_path):
    p = tmp_path / "Visa_2020_10K.pdf"
    make_pdf(p, "FORM 10-K For the fiscal year ended September 30, 2019 MASTERCARD INCORPORATED")
    status, info = V.check("Visa", 2020, p)
    assert status == "CHECK"
    assert any("file name says 2020" in x for x in info["problems"])
    assert any("'visa' not on" in x for x in info["problems"])


def test_short_file_is_flagged(tmp_path):
    p = tmp_path / "Visa_2020_10K.pdf"
    make_pdf(p, "FORM 10-K For the fiscal year ended September 30, 2020 VISA INC.", pages=5)
    status, info = V.check("Visa", 2020, p)
    assert status == "CHECK" and any("only 5 pages" in x for x in info["problems"])


def test_name_words():
    assert V.name_word("McDonalds") == "mcdonald" and V.name_word("Visa") == "visa"
    assert V.parse_date("Sept. 30, 2020") is None or V.parse_date("September 30, 2020").year == 2020
