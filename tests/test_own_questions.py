"""Questions written by a person: what is saved, what is checked, and the page with the answers."""
import json

import pytest

import own_questions as O

pymupdf = pytest.importorskip("pymupdf")


def typed(monkeypatch, *lines):
    it = iter(lines)
    monkeypatch.setattr("builtins.input", lambda _="": next(it))


@pytest.fixture
def nike(tmp_path, monkeypatch):
    doc = pymupdf.open()
    for text in ("Cover", "Demand creation expense was 3,031 in fiscal 2018"):
        doc.new_page().insert_text((60, 90), text)
    doc.save(tmp_path / "nike.pdf")
    monkeypatch.setattr(O, "pdf_path", lambda c, y: tmp_path / "nike.pdf")
    monkeypatch.setattr(O.Q, "company_aliases", lambda: {"nike": "Nike", "adobe": "Adobe"})
    return tmp_path


def test_a_question_is_saved_with_the_page_corrected(nike, monkeypatch, capsys):
    q = nike / "eval" / "q.csv"
    typed(monkeypatch, "How much did Nike spend on", "demand creation in 2018?", "", "Nikke Shoes Ltd", "Nike", "18", "2018", "5",
          "$3,031 million", "", "2", "")
    O.add(q, "P", 10)
    (row,) = O.load(q)
    assert row["id"] == "P01" and row["question"] == "How much did Nike spend on demand creation in 2018?"
    assert (row["company"], row["year"], row["page"], row["type"]) == ("Nike", "2018", "2", "number")
    said = capsys.readouterr().out
    assert "not in the data" in said and "It is on page 2." in said and "1 of 10" in said
    typed(monkeypatch, "What does it say about risk?", "", "Nike, Adobe", "2018", "9", "Nothing much", "", "")
    O.add(q, "P", 10)
    assert [r["id"] for r in O.load(q)] == ["P01", "P02"] and O.load(q)[1]["company"] == "Nike | Adobe" and O.load(q)[1]["type"] == "text"
    assert "does not say the year" in capsys.readouterr().out


def test_a_file_saved_by_excel_is_read(tmp_path):
    f = tmp_path / "q.csv"
    f.write_bytes("id;question;company;year;answer;type;page;notes\r\nP01;What is Nike\u2019s margin?;Nike;2018;43.8%;number;9;\r\n".encode("cp1252"))
    assert O.load(f)[0]["question"] == "What is Nike\u2019s margin?"


ROW = {"id": "P01", "question": "Supply chain revenue <2020>?", "company": "Dominos Pizza", "year": "2021", "answer": "$2,416.7 million", "page": "36"}
SRC = {"tag": "S1", "company": "Dominos Pizza", "year": 2021, "pages": [36], "section": "Item 7", "type": "table", "text": "Supply Chain"}


def test_checks_look_into_the_printed_table():
    d = {"id": "P01", "answer": "It was **$2,416.7 million** [S1].", "sources": [SRC | {"printed": [[36, "Supply Chain   2,416.7"]]}]}
    assert [ok for ok, _ in O.checks(ROW, d)] == [True, True, True]
    d = {"id": "P01", "answer": "Not stated.", "sources": [SRC | {"pages": [40]}]}
    assert [ok for ok, _ in O.checks(ROW, d)] == [False, None, None]
    assert O.found_page(ROW, [SRC | {"year": 2020}]) == [] and O.found_page(ROW, [SRC | {"company": "Nike"}]) == []


def test_250_and_250_00_are_the_same_number():
    assert O.key_numbers("an exercise price of $250.00") == ["250"] and "<mark>250.00</mark>" in O.mark("$250.00", ["250"])


def test_the_page(tmp_path):
    d = {"id": "P01", "category": "correct", "answer": "It was **$2,416.7 million** [S1].\n| Year | Value |\n|---|---|\n| 2020 | 2,416.7 |\n- one",
         "sources": [SRC | {"printed": [[36, "Supply Chain   2,416.7"]]}]}
    O.make_page([ROW, ROW | {"id": "P02"}], [d], tmp_path / "p.html", "Practice questions")
    page = (tmp_path / "p.html").read_text(encoding="utf-8")
    assert "1 of 2 questions answered" in page and "Not answered yet" in page and "&lt;2020&gt;" in page
    assert "<b>$<mark>2,416.7</mark> million</b> <sup>S1</sup>" in page and "<td><mark>2,416.7</mark></td>" in page
    assert "The table as printed on page 36" in page


def test_the_final_test_needs_a_commit_and_practice_forgets_changed_questions(tmp_path, monkeypatch):
    calls = []
    q, j = tmp_path / "q.csv", tmp_path / "a.json"
    O.save(q, [ROW | {"type": "number", "notes": ""}])
    monkeypatch.setattr(O, "committed", lambda p: False)
    monkeypatch.setattr(O.subprocess, "run", lambda *a, **k: calls.append((a[0], k["env"])))
    with pytest.raises(SystemExit, match="Commit"):
        O.run(q, j, True)
    j.write_text(json.dumps([{"id": "P01", "question": "an older question"}]), encoding="utf-8")
    monkeypatch.delenv("LLM_MODELS", raising=False)
    O.run(q, j, False)
    assert json.loads(j.read_text(encoding="utf-8")) == [] and calls[0][1]["LLM_MODELS"].startswith("or:openai/gpt-oss-120b")


def test_earlier_answers_are_kept(tmp_path):
    for n in (1, 2):
        (tmp_path / "answers_practice.json").write_text(str(n), encoding="utf-8")
        assert O.keep(tmp_path / "answers_practice.json").name == f"answers_practice_{n}.json"
    assert O.last_kept(tmp_path / "answers_practice.json") == 2 and O.last_kept(tmp_path / "answers_final.json") == []


def test_the_answer_before_is_on_the_page(tmp_path):
    new = {"id": "P01", "question": ROW["question"], "answer": "Now with details [S1].", "sources": [SRC]}
    O.make_page([ROW], [new], tmp_path / "p.html", "Practice questions", [new | {"answer": "Short [S1]."}])
    page = (tmp_path / "p.html").read_text(encoding="utf-8")
    assert "The answer before this change" in page and "Short" in page
    O.make_page([ROW], [new], tmp_path / "p.html", "Practice questions", [new])
    assert "before this change" not in (tmp_path / "p.html").read_text(encoding="utf-8")
