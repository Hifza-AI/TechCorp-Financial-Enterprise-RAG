"""Numbers the PDF parser lost are given to the model as they are printed (Domino's 2021, page 36, found on 29 Dec 2026)."""
import json
import sqlite3

import pytest

import answer as A
import printed_tables as P

pymupdf = pytest.importorskip("pymupdf")
PARSED = ("The following table shows Revenues data for Dominos Pizza 2021:\nColumns: 2021, 2020\nU.S. Company-owned stores -- 2021: 479.0\n"
          "U.S. franchise royalties and fees -- 2021: 539.9\nSupply Chain\nTotal revenues")
ROWS = [("U.S. Company-owned stores", "479.0", "11.0%", "485.6", "11.8%"), ("U.S. franchise royalties and fees", "539.9", "12.4%", "503.2", "12.2%"),
        ("Supply Chain", "2,561.0", "58.8%", "2,416.7", "58.7%"), ("Total revenues", "4,357.4", "100.0%", "4,117.4", "100.0%")]


def page_36(doc):
    page = doc.new_page()
    page.insert_text((60, 90), "Revenues are shown in the table below and are explained in the paragraphs that follow it on the next page.", fontsize=9)
    for x, t in ((330, "2021"), (450, "2020")):
        page.insert_text((x, 130), t, fontsize=10)
    for i, (label, *nums) in enumerate(ROWS):
        y = 150 + 15 * i
        page.insert_text((60, y), label, fontsize=10)
        for right, n in zip((340, 395, 460, 515), nums):
            page.insert_text((right - pymupdf.get_text_length(n, fontsize=10), y), n, fontsize=10)
    return page


@pytest.fixture
def filing(tmp_path):
    pdf, chunks = tmp_path / "pdfs" / "Dominos Pizza", tmp_path / "chunks" / "Dominos Pizza"
    pdf.mkdir(parents=True)
    chunks.mkdir(parents=True)
    doc = pymupdf.open()
    page_36(doc)
    doc.save(pdf / "Dominos Pizza_2021_10K.pdf")
    (chunks / "Dominos Pizza_2021_10K_chunks.json").write_text(json.dumps(
        [{"company": "Dominos Pizza", "year": 2021, "page_numbers": [1], "chunk_type": "table", "text": PARSED}]), encoding="utf-8")
    db = tmp_path / "p.db"
    P.build(tmp_path / "chunks", tmp_path / "pdfs", db, 1)
    return db


def test_every_number_of_the_page_is_found(filing, capsys):
    con = sqlite3.connect(filing)
    assert con.execute("SELECT numbers, missing, given FROM filings").fetchone() == (16, 14, 14)
    (page, table), = P.for_passage("Dominos Pizza", 2021, [1], PARSED, filing)
    assert page == 1 and "Revenues are shown" not in table
    for row in ROWS:
        line = next(x for x in table.split("\n") if x.startswith(row[0]))
        assert line.split()[-4:] == list(row[1:])
    P.report(filing)
    said = capsys.readouterr().out
    assert "14   87.5%" in said and "100.0% of the missing" in said and "0   0.00% of all" in said


def test_a_row_that_no_passage_has_is_not_counted_as_given():
    table = (None, None, 1, "Supply Chain  2,561.0\nTotal revenues  4,357.4", json.dumps(["supplychain", "totalrevenues"]), 2)
    chunks = [{"page_numbers": [1], "text": "Total revenues"}]
    assert P.given_back([(1, "supplychain", ["2561.0"]), (1, "totalrevenues", ["4357.4"])], [table], chunks) == 1


def test_an_older_file_asks_for_a_new_build(tmp_path):
    con = sqlite3.connect(tmp_path / "old.db")
    con.execute("CREATE TABLE filings (company TEXT, year INT, numbers INT, missing INT)")
    con.close()
    with pytest.raises(SystemExit, match="build"):
        P.report(tmp_path / "old.db")


def test_columns_stand_under_their_heading(filing):
    _, table = P.for_passage("Dominos Pizza", 2021, [1], PARSED, filing)[0]
    lines = table.split("\n")
    head = next(x for x in lines if "2021" in x and "2020" in x)
    total = next(x for x in lines if x.startswith("Total"))
    assert abs(head.index("2020") + 4 - total.index("4,117.4") - 7) <= 4 and total.index("4,357.4") < head.index("2020") - 4


def test_nothing_is_added_when_nothing_is_missing(filing, tmp_path):
    whole = PARSED + " ".join(" ".join(r) for r in ROWS) + " 2020"
    assert P.for_passage("Dominos Pizza", 2021, [1], whole, filing) == []
    assert P.for_passage("Dominos Pizza", 2020, [1], PARSED, filing) == [] and P.for_passage("Dominos Pizza", 2021, [2], PARSED, filing) == []
    assert P.for_passage("Dominos Pizza", 2021, [1], "Dividends declared -- 2021: 3.76", filing) == []       # another table of the page
    assert P.for_passage("Dominos Pizza", 2021, [1], PARSED, tmp_path / "not_built.db") == []


def test_the_model_reads_the_printed_table(filing, monkeypatch):
    monkeypatch.setattr(P, "DB", filing)
    monkeypatch.setattr(A, "_FILING_UNITS", {("Dominos Pizza", 2021): "thousands"})
    s = {"tag": "S1", "company": "Dominos Pizza", "company_key": "Dominos Pizza", "year": 2021, "section": "Item 7 > Revenues", "pages": [1],
         "type": "table", "text": PARSED}
    prompt = A.build_prompt("What was supply chain revenue in 2020?", [s])
    assert "AS PRINTED ON PDF PAGE 1" in prompt and "2,416.7" in prompt and "in thousands" not in prompt
    assert "in millions of USD" in prompt                                                      # 4,357.4 in a filing in thousands
    assert A.clean_answer("It was $539.9 thousand [S1].", [s]) == "It was $539.9 million [S1]."
    assert s["text"] == PARSED                                                                 # what the reader sees does not change


def line(*words):
    out, x = [], 50
    for w in words:
        if isinstance(w, int):
            x = w
            continue
        out.append((w, x, x + 5 * len(w)))
        x += 5 * len(w) + 3
    return out


def test_what_is_a_table_row():
    assert P.row_of(line("Net", "sales", 300, "$", "1,498.4", 400, "(36.0)%")) == ("Net sales", ["1498.4", "36.0"])
    assert P.row_of(line("Sales", "rose", "to", "539")) is None                                # a sentence has no gap
    assert P.row_of(line("Total", 300, "\u2014", 400, "62.0")) == ("Total", ["62.0"])
    assert P.digits("$(1,498.4)") == "1498.4" and P.digits(".25") == ".25"
    contents = [(60 + 12 * i, line("Item", f"{i}.", "Business", 400, str(i))) for i in range(1, 9)]
    words = [(x0, y, x1, y + 8, t) for y, l in contents for t, x0, x1 in l]
    assert P.incomplete_tables(words, ["nothing"]) == ([], 0, 0)
