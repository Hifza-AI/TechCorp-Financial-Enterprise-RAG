"""PDF page viewer: file lookup by name, highlight, and the API endpoints (a tiny PDF made in the test)."""
import pytest

pages = pytest.importorskip("pages")
fitz = pages.fitz


@pytest.fixture()
def pdf_dir(tmp_path):
    d = tmp_path / "pdfs" / "Costco"
    d.mkdir(parents=True)
    doc = fitz.open()
    for i in range(3):
        p = doc.new_page()
        p.insert_text((72, 100), f"Page {i + 1}")
        if i == 1:
            p.insert_text((72, 140), "NET INCOME   $ 8,099   $ 7,367")
    doc.save(d / "Costco_2025_10K.pdf")
    return tmp_path / "pdfs"


def test_library_finds_a_pdf_by_file_name(pdf_dir):
    lib = pages.PdfLibrary(pdf_dir)
    assert lib.path("Costco_2025_10K.pdf").name == "Costco_2025_10K.pdf"
    assert lib.path("costco 2025 10k") is not None            # spacing and case do not matter
    assert lib.path("Costco_2025_10K_chunks.json") is not None   # the chunk file of that PDF
    assert lib.path("../../etc/passwd") is None
    assert lib.page_count("Costco_2025_10K.pdf") == 3


def test_render_highlights_the_figure(pdf_dir):
    path = str(pages.PdfLibrary(pdf_dir).path("Costco_2025_10K.pdf"))
    page = fitz.open(path)[1]
    assert pages.find_rects(page, ["99,999", "8,099"])         # first term missing, second found
    png = pages.render_png(path, 2, ("8,099",), 400)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert pages.render_png(path, 9, (), 400) is None


def test_snippet_terms():
    assert pages.snippet_terms("Net income attributable to Costco was $8,099 million in 2025") == \
        ["Net income attributable to Costco was $8,099"]
    assert pages.snippet_terms("ok") == []


def test_page_endpoint(pdf_dir, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    import api
    monkeypatch.setattr(api, "LIBRARY", pages.PdfLibrary(pdf_dir))
    api.app.state.backend = object()
    client = TestClient(api.app)
    r = client.get("/page", params={"file": "Costco_2025_10K.pdf", "page": 2, "hl": "8,099", "width": 300})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert client.get("/page", params={"file": "Nope.pdf", "page": 1}).status_code == 404
    assert client.get("/page", params={"file": "Costco_2025_10K.pdf", "page": 7}).status_code == 404
    assert client.get("/pdf", params={"file": "Costco_2025_10K.pdf"}).headers["content-type"] == "application/pdf"
    api.app.state.backend = None


def test_render_reports_where_the_highlight_is(pdf_dir):
    path = str(pages.PdfLibrary(pdf_dir).path("Costco_2025_10K.pdf"))
    png, (y, x) = pages.render(path, 2, ("8,099",), 300)
    assert png[:4] == b"\x89PNG" and 0.1 < y < 0.3 and 0.2 < x < 0.6     # near the top, left of centre
    assert pages.render(path, 2, ("not on page",), 300)[1] is None


def test_find_by_company_and_year(tmp_path):
    d = tmp_path / "pdfs"
    for rel in ["NORDSON/NORDSON_2016_10K.pdf", "NORDSON/NORDSON_2017_10K.pdf", "Graco/Graco inc_2025_10K.pdf",
                "Graco/Graco inc_2024_10K.pdf"]:
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_bytes(b"%PDF-1.4\n")
    lib = pages.PdfLibrary(d)
    assert lib.find("NORDSON", 2017).name == "NORDSON_2017_10K.pdf"
    assert lib.find("Graco", 2025).name == "Graco inc_2025_10K.pdf"
    assert lib.find("Graco", 2019) is None and lib.find("Nope", 2025) is None and lib.find("Graco", None) is None


def test_short_names_match_whole_words_only(tmp_path):
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Cloud data platform for buyers.", fontsize=11)
    page.insert_text((72, 400), "DAT - electronic marketplaces", fontsize=11)
    path = tmp_path / "short.pdf"
    doc.save(path)
    y, _ = pages.render(str(path), 1, ("DAT",), 300)[1]
    assert y > 0.4                                      # the "DAT" line, not the "data" one near the top
    assert pages.render(str(path), 1, ("MHA",), 300)[1] is None


def test_context_marks_the_sentence_the_answer_used(tmp_path):
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    page = doc.new_page()
    page.insert_textbox(fitz.Rect(72, 80, 520, 200), "Critical audit matters are matters arising from the current "
                        "period audit that were communicated to the audit committee.", fontsize=10)
    page.insert_textbox(fitz.Rect(72, 500, 520, 640), "Our RF Technology segment provides radio frequency "
                        "identification communication technology and software used in toll and traffic systems, "
                        "security and access control and campus card systems.", fontsize=10)
    path = tmp_path / "ctx.pdf"
    doc.save(path)
    ctx = "Radio-frequency identification (RFID) technology for toll and traffic systems and campus card systems."
    y, _ = pages.render(str(path), 1, (), 300, ctx)[1]
    assert y > 0.55                                     # the RF Technology sentence, not the audit one
    assert pages.render(str(path), 1, (), 300, "")[1] is None
    assert pages.render(str(path), 1, (), 300, "weather forecast tomorrow")[1] is None
