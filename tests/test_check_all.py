"""Every company meets every tool, the questions reach the right tool, a run goes on after a stop, and the page is safe to open."""
import json
import threading

import pytest

import answers_page as P
import check_all as C
import query_understanding as Q
import sectors as S

SECTOR = {}
for _t, _s in S.SECTORS.items():
    if _t in Q.company_caps():
        SECTOR[Q.company_caps()[_t]] = _s
PANEL = {c: {2024: {"revenue": 100e9, "net_income": 9e9}, 2025: {"revenue": 110e9, "net_income": 2e9}} for c in SECTOR}


def test_every_company_meets_every_tool():
    qs = C.questions(PANEL, SECTOR)
    assert len(SECTOR) == 110 and len({q["id"] for q in qs}) == len(qs)
    for tool in ("number", "company", "advice", "place", "why", "pair"):
        assert {c for q in qs if q["tool"] == tool for c in q["companies"]} == set(SECTOR), tool
    assert {q["sector"] for q in qs if q["tool"] == "sector"} - {""} == set(SECTOR.values())


def test_every_question_reaches_its_tool():
    wrong = [(q["question"], C.route(q["question"]), q["want"]) for q in C.questions(PANEL, SECTOR)
             if C.route(q["question"])[0] != q["want"] or (q["companies"] and set(C.route(q["question"])[1]) != set(q["companies"]))]
    assert wrong == []


class Agent:
    def panel(self):
        return PANEL


def test_marks_find_a_wrong_number_and_a_wrong_tool():
    q = {"id": "number: Apple", "tool": "number", "companies": ["Apple"], "question": "?", "want": "", "year": 2025}
    assert C.marks(q, {"answer": "Revenue was $110.0 billion.", "companies": []}, Agent()) == []
    assert C.marks(q, {"answer": "Revenue was $90 billion."}, Agent()) == ["the SEC says $110.00 billion"]
    assert C.marks({**q, "tool": "place", "want": "measure"}, {"answer": "x", "kind": "why"}, Agent()) == ["answered by the ordinary pipeline, not by measure"]
    rep = {"kind": "why", "urdu": False, "headline": "x", "blocks": [{"id": "summary", "type": "text", "lead": ""}]}
    got = C.marks({**q, "tool": "why", "want": "why"}, {"answer": "Apple x", "tool": "why", "report": rep, "citations": []}, Agent())
    assert got[0] == "missing: causes, meaning, once, summary without text" and "short: 2 words" in got and "only 0 sources" in got
    assert C.marks(q, {"answer": "", "error": "no_model"}, Agent()) == ["no answer (no_model)"]


def test_turns_open_the_lock_only_while_the_model_works():
    lock, seen = threading.Lock(), []

    class Chain:
        max_tokens, models = None, ["m"]

        def generate(self, *a, **k):
            seen.append((lock.locked(), self.max_tokens))
            return "m", "x"
    chain = Chain()
    t = C.Turns(chain, lock)
    with lock:
        t.max_tokens = 7
        assert t.generate() == ("m", "x") and lock.locked() and t.models == ["m"]
    assert seen == [(False, 7)] and chain.max_tokens is None       # the other questions keep their own budget


def test_page(tmp_path):
    row = {"id": "a", "tool": "pair", "sector": "Energy", "companies": ["X"], "question": "Compare </script> A & B", "marks": ["short answer"], "model": "or:openai/m", "seconds": 3,
           "answer": "## Verdict\n**A** leads [S1].\n\n| Name | Margin |\n|---|---|\n| A | 5% |\n\n- one\n- two", "sources": [{"tag": "S1", "company": "A", "year": 2025, "pages": [3], "section": "x > Risks", "text": "<b>"}]}
    text = P.write([row], tmp_path / "p.html", 9).read_text(encoding="utf-8")
    data = json.loads(text.split('id="data">')[1].split("</script>")[0].replace("<\\/", "</"))
    got = data["rows"][0]
    assert "<h3>Verdict</h3>" in got["html"] and '<td class=num>5%</td>' in got["html"] and got["html"].count("<li>") == 2 and 'data-tag="S1"' in got["html"]
    assert got["sources"][0]["head"] == "A 2025 PDF page 3 Risks" and data["total"] == 9


@pytest.mark.parametrize("bad", ["<img src=x onerror=1>"])
def test_text_is_never_html(bad):
    assert "<img" not in P.rendered(bad)


def test_new_questions_are_english_and_old_answers_stay():
    import check_all as K
    every = [{"id": "why: Dell", "tool": "why", "sector": "Technology", "companies": ["Dell"], "question": "Dell ka net income 2024 mein kyun barha?", "year": 2024},
             {"id": "pair: Apple + Dell", "tool": "pair", "sector": "Technology", "companies": ["Apple", "Dell"], "question": "Apple aur Dell ka muqabla karo"},
             {"id": "sir: 08", "tool": "sir", "sector": "", "companies": [], "question": "Top 5 companies in Technology"}]
    got = K.in_english(every, {})
    assert [q["question"] for q in got] == ["Why did Dell's net income rise in 2024?", "Compare Apple and Dell", "Top 5 companies in Technology"]
    assert K.in_english(every, {q["id"]: {**q, "error": None} for q in every}) == every


def test_an_error_does_not_replace_a_good_answer():
    good, bad = {"question": "?", "answer": "x", "error": None}, {"question": "?", "answer": "", "error": "no_model"}
    assert C.better(good, bad) == (good, True) and C.better(None, bad) == (bad, False) and C.better(bad, good) == (good, False) and C.better(good, dict(good, answer="y"))[0]["answer"] == "y"


def test_a_run_of_everything_leaves_out_the_questions_of_sir(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(C.A, "load_env", lambda *a: None)
    monkeypatch.setattr(C.AG, "Agent", lambda p: type("X", (Agent,), {"db": ""})())
    monkeypatch.setattr(C.S, "all_sectors", lambda: sorted(set(SECTOR.values())))
    monkeypatch.setattr(C.S, "companies_in", lambda s, db=None: [c for c in SECTOR if SECTOR[c] == s])
    monkeypatch.setattr(C, "OUT", tmp_path / "all.json")
    monkeypatch.setattr(C, "run", lambda todo, done, agent, a: asked.extend(todo))
    monkeypatch.setattr(C, "summary", lambda *a: None)
    monkeypatch.setattr(C.webbrowser, "open", lambda u: None)
    monkeypatch.setattr(C.sys, "argv", ["check_all.py", "run"])
    C.main()
    assert asked and not [q for q in asked if q["tool"] == "sir"]
    asked.clear()
    monkeypatch.setattr(C.sys, "argv", ["check_all.py", "run", "--tool", "sir"])
    C.main()
    assert len(asked) == 13 and {q["tool"] for q in asked} == {"sir"}
    monkeypatch.setattr(C.sys, "argv", ["check_all.py", "run", "--fresh"])
    with pytest.raises(SystemExit):
        C.main()
