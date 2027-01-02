"""The model that reads what a question means: Python checks its reading and chooses the tool. No network: the readings are written here, as the model gives them."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "STAGE_1"))
import answer as A  # noqa: E402
import filing_agent as FA  # noqa: E402
import query_understanding as Q  # noqa: E402
import question_reader as QR  # noqa: E402
import reports as RP  # noqa: E402
import test_company_report as TC  # noqa: E402
import test_filing_agent as TF  # noqa: E402
import test_reports as TR  # noqa: E402

agent, firms = TC.agent, TR.agent
ALIASES = Q.company_aliases()
KEY = type("C", (), {"openrouter_key": "k", "groq_key": None})()


def reading(tool, companies=(), **more):
    got = QR.checked({"tool": tool, "meaning": "What is meant", "companies": list(companies), **more}, " ".join(["q", *companies]), ALIASES)
    assert got, (tool, companies)
    return got


@pytest.mark.parametrize("read, way, kind", [
    (("number", ["Costco"]), "ordinary", ""), (("rank", [], {"sectors": ["Energy"], "about": "debt", "order": "lowest"}), "report", "order"), (("steady", []), "report", "stable"),
    (("invest", ["Adobe"]), "report", "invest"), (("invest", []), "report", "sector"), (("outside", ["Microsoft"]), "outside", ""), (("story", ["Intel"]), "agents", "story"),
    (("open", ["Amazon"], {"years": [2022]}), "agents", "open"), (("story", ["Walmart", "Target"]), "report", "compare"), (("rank", ["Chipotle", "Starbucks"], {"about": "profit"}), "report", "compare"),
    (("rank", [], {"about": "overall"}), "report", "sector"), (("rank", [], {"about": "loss"}), "report", "sector"), (("sectors", []), "report", "sectors"), (("place", ["Apple"], {"about": "margin"}), "report", "company"),
    (("compare", ["Apple"]), "report", "company"), (("company", ["Nike"]), "report", "whole")])
def test_the_tool(read, way, kind):
    tool, names, *more = read
    names = [next(iter(Q.find_companies(n, ALIASES)), n) for n in names]
    to = QR.choose(reading(tool, names, **(more[0] if more else {})), None)
    assert (to["way"], to["kind"]) == (way, kind) and to["plan"].companies == names


def test_why_without_a_year_looks_at_the_way_it_went(monkeypatch):
    """"Why did Dollar General's profit fall so much recently?" got "it did not fall": the last year rose, the two before it fell (2 Jan 2027)."""
    c = next(iter(Q.find_companies("Dollar General", ALIASES)))
    monkeypatch.setattr(QR, "last_moves", lambda agent, company, metric: [(2026, 1.13, 1.51), (2025, 1.66, 1.13), (2024, 2.42, 1.66)])
    assert QR.choose(reading("why", [c], about="profit", assumes="fell"), None)["way"] == "agents"
    assert QR.choose(reading("why", [c], about="profit", assumes="rose"), None)["kind"] == "why"
    one = QR.choose(reading("why", [c], about="profit", assumes="rose", years=[2024]), None)
    assert one["kind"] == "why" and one["plan"].years == [2024]
    many = QR.choose(reading("why", [c], about="sales", since=2019), None)
    assert many["way"] == "agents" and many["kind"] == "story" and many["plan"].metrics == ["revenue"]
    assert QR.choose(reading("why", [c], about="debt"), None)["way"] == "agents"


def test_only_what_exists():
    ok = QR.checked({"tool": "invest", "companies": ["Adobee", "Acme"], "sectors": ["Energy", "Farming"], "years": [2022, 1850, "x"], "since": "soon", "about": "beauty", "order": 3, "assumes": "sank"}, "Adobe ya Acme?", ALIASES)
    assert ok["companies"] == ["Adobe"] and ok["sectors"] == ["Energy"] and ok["years"] == [2022] and ok["since"] is None and ok["about"] == "" and ok["order"] == "highest" and ok["assumes"] is None
    assert QR.checked({"tool": "fly"}, "q", ALIASES) is None and QR.checked([1], "q", ALIASES) is None and QR.checked({"tool": "story"}, "q", ALIASES) is None
    assert QR.checked({"tool": "number", "companies": []}, "Boeing ki sales?", ALIASES)["companies"] == ["Boeing"]          # a name in the question is never lost
    assert QR.checked({"tool": "outside", "companies": [], "unknown": ["Toyota"]}, "Toyota?", ALIASES)["unknown"] == ["Toyota"]


def test_one_call_then_from_the_cache_and_silence(monkeypatch, tmp_path):
    cache, model = A.Cache(tmp_path / "c.json"), TF.Model("I think", json.dumps({"tool": "steady", "meaning": "Which company grows steadily?"}))
    monkeypatch.setattr(FA, "Talk", lambda client, names=None: model)
    q = "Koi ek naam dedo jo lambi race ka ghora ho"
    assert QR.read(q, KEY, cache)["tool"] == "steady" and QR.read(q, KEY, cache)["tool"] == "steady" and len(model.prompts) == 2
    assert QR.read("another", KEY, cache) is None


def report(firms, read, q, model=None):
    to = QR.choose(read, firms)
    return RP.answer(q, TR.Search(), object(), model or TR.Model(), TR.Cache(), firms, plan=to["plan"], log=lambda m: None, kind=to["kind"], asked=to["asked"], assumes=read["assumes"])


def test_the_least_debt(firms):
    """"Energy companies mein kis par karza sab se kam hai?" got the strongest companies (2 Jan 2027)."""
    e = report(firms, reading("rank", sectors=["Technology"], about="debt", order="lowest"), "Technology mein kis par karza sab se kam hai?")
    table = next(b for b in e["report"]["blocks"] if b["id"] == "all")["rows"]
    vals = [float(r[2]["t"].rstrip("x")) for r in table]
    assert vals == sorted(vals) and len(vals) > 5 and e["report"]["hero"]["me"] == table[0][1]["t"] and e["report"]["hero"]["times"] and e["tool"] == "measure"


def test_the_largest_sales_and_the_steadiest(firms):
    e = report(firms, reading("rank", about="sales"), "sab se zyada sales kis ki?")
    top = next(b for b in e["report"]["blocks"] if b["id"] == "all")["rows"]
    assert top[0][1]["t"] == "Apple" and top[1][1]["t"] == "Microsoft" and top[1][2]["t"] == "$281.70 billion" and e["report"]["hero"]["dollars"]
    e = report(firms, reading("steady"), "lambi race ka ghora?")
    assert e["tool"] == "measure" and e["report"]["hero"]["me"]


def test_the_agents_get_the_meaning(agent, tmp_path, monkeypatch):
    talks = [TF.Model(TF.PLAN, TF.SEARCH, "DONE"), TF.Model(TF.READ), TF.Model(TF.GOOD), TF.Model('{"wrong": []}')]
    first, writer = talks[0], talks[2]
    monkeypatch.setattr(FA, "Talk", lambda client, names=None: talks.pop(0))
    to = QR.choose(reading("story", ["Boeing"], about="profit"), agent)
    e = FA.answer("Boeing ka kya bana?", TF.Search(), KEY, A.Cache(tmp_path / "c.json"), agent, plan=to["plan"], many=True, meaning="What became of Boeing over the years?", chosen=True)
    assert "What became of Boeing" in first.prompts[0] and "What became of Boeing" in writer.prompts[0] and e["answer"]


def test_the_live_path(firms, tmp_path, monkeypatch):
    import api
    b = api.Backend.__new__(api.Backend)
    import threading
    b.lock, b.agent, b.client, b.cache, b.writers, b.chain, b.retriever, b.failed = threading.Lock(), firms, KEY, A.Cache(tmp_path / "c.json"), TR.Model(), TR.Model(), TR.Search(), ""
    b._log = lambda q, e: None
    says = {"price": {"tool": "outside", "companies": ["Microsoft"]}, "steady": {"tool": "steady"}, "number": {"tool": "number", "companies": ["Apple"]}}
    monkeypatch.setattr(FA, "Talk", lambda client, names=None: type("T", (TF.Model,), {"__call__": lambda s, m, t, choice="auto", budget=0: next(({"content": json.dumps(v)} for k, v in says.items() if k in m[-1]["content"] and "ONE JSON" in m[0]["content"]), None)})())
    e = b.ask("What will be the price of Microsoft?")
    assert "annual reports" in e["answer"] and len(e["answer"].split()) < 80 and b.to["way"] == "outside" and not b.failed and api.to_response(e)
    assert "salana reports" in b.ask("Microsoft ke share ki price agle saal kya hogi?")["answer"]
    assert b.ask("steady wali company batao")["tool"] == "measure" and not b.failed
    asked = []
    monkeypatch.setattr(api.A, "answer_one", lambda r, c, k, ch, q, n: asked.append(q) or {"question": q, "answer": "x", "model": "m"})
    assert b.ask("aple ka number")["question"] == "aple ka number" and "Apple" in asked[0]
    monkeypatch.setenv("READER", "0")
    assert b.understood("steady wali company batao") == (None, None, None)


def test_the_check_of_the_understanding(firms, tmp_path, monkeypatch, capsys):
    (tmp_path / "u.txt").write_text("# a note\nreport stable | Lambi race ka ghora?\nordinary / outside | Aur kal kya hoga?\n", encoding="utf-8")
    model = TF.Model('{"tool": "steady"}', '{"tool": "steady"}')
    monkeypatch.setattr(FA, "Talk", lambda client, names=None: model)
    assert QR.check(tmp_path / "u.txt", KEY, firms) == 0.5 and "1 of 2 understood" in capsys.readouterr().out
    kinds = {"ordinary", "outside"} | {f"agents {k}" for k in ("story", "open")} | {f"report {k}" for k in ("order", "stable", "sectors", "company", "whole", "why", "compare", "invest", "sector")}
    lines = [x for x in (Path(QR.__file__).parent / "understanding.txt").read_text(encoding="utf-8").splitlines() if "|" in x]
    assert len(lines) == 37 and all(w.strip() in kinds for x in lines for w in x.split("|")[0].split("/"))


def test_a_company_that_is_not_there():
    got = QR.checked({"tool": "compare", "meaning": "Compare them", "companies": ["Apple"], "unknown": ["Tesla"]}, "Apple ya Tesla?", ALIASES)
    assert "Tesla" in got["meaning"] and QR.choose(got, None)["plan"].companies == ["Apple"]
    assert QR.choose(QR.checked({"tool": "number", "unknown": ["Tesla"]}, "Tesla?", ALIASES), None)["way"] == "ordinary"


def test_a_company_that_the_user_never_named():
    """2 Jan 2027: the model put its own answer, Microsoft, into "Koi ek naam dedo"; and the whole sector into a question on American Express."""
    q = "Koi ek naam dedo jo lambi race ka ghora ho, beech mein girta na ho, data dekh ke batao"
    got = QR.checked({"tool": "steady", "companies": ["Microsoft"]}, q, ALIASES)
    assert got["companies"] == [] and QR.choose(got, None)["kind"] == "stable"
    got = QR.checked({"tool": "compare", "companies": ["American Express", "Visa", "Mastercard", "Fiserv"], "about": "debt"}, "American Express par karza zyada hai ya theek hai? Baqi financial companies se compare karo", ALIASES)
    assert got["companies"] == ["American Express"] and QR.choose(got, None)["kind"] == "company"
    for name, q in (("Adobe", "Adobee mein invest"), ("McDonalds", "mcdonlds ka 2020"), ("3M", "3M ke paas"), ("Lowes", "Home Depot aur Lowe's"), ("Southwest", "Southwest Airlines ko"), ("Amazon", "amzon ka 2022"), ("CHEVRON", "Chevron aur"),
                    ("Lockheed Martin", "lockheed ka kya bana")):
        assert QR.named(name, q, ALIASES), name
    assert not QR.named("Microsoft", "koi ek naam", ALIASES) and not QR.named("American Express", "american companies", ALIASES)
    assert QR.checked({"tool": "open", "companies": ["Apple"]}, "the maker of the iPhone: what are its risks?", ALIASES)["companies"] == ["Apple"]


def test_every_company_of_ours_is_recognised_by_its_name():
    assert [c for c in sorted(set(ALIASES.values())) if not QR.named(c, f"{QR.R.display_name(c)} ka profit", ALIASES)] == []


def test_why_over_several_years(agent, monkeypatch):
    monkeypatch.setattr(QR, "last_moves", lambda agent, company, metric: [(2025, 5, 4), (2024, 6, 5)])
    swing = QR.checked({"tool": "why", "companies": ["Lockheed Martin"], "about": "sales", "span": "many"}, "Lockheed Martin ruk ruk ke kyun chalti hai?", ALIASES)
    after = QR.checked({"tool": "why", "companies": ["Southwest"], "about": "profit", "span": "one", "assumes": "fell"}, "Southwest Airlines ko 2022 ke baad kya hua, profit kyun gir gaya?", ALIASES)
    once = QR.checked({"tool": "why", "companies": ["META"], "about": "profit", "span": "one", "years": [2022], "assumes": "rose"}, "Meta ka profit 2022 mein kyun barh gaya?", ALIASES)
    assert [QR.choose(r, agent)["kind"] for r in (swing, after)] == ["story", "story"] and once["span"] == "one"


def test_a_reply_that_is_no_form(monkeypatch, tmp_path):
    assert QR.form('Set {a, b}. {"meaning": "x", "tool": "steady"} done')["tool"] == "steady" and QR.form(None) is None
    said, model = [], TF.Model("", "hm", '{"tool": "steady"}')
    monkeypatch.setattr(FA, "Talk", lambda client, names=None: model)
    assert QR.read("x", KEY, A.Cache(tmp_path / "c.json"), said.append)["tool"] == "steady" and model.switched == 1 and len(said) == 2


def test_the_answer_to_which_one_is_written_by_python(firms, tmp_path):
    """"Koi ek naam dedo" began with "Walmart ki net sales fiscal 2026 mein 4.7% barhi", and 1.5 points were told as the distance between 2.4% and 6.7% (2 Jan 2027)."""
    e = report(firms, reading("steady"), "Koi ek naam dedo jo lambi race ka ghora ho")
    name = next(b for b in e["report"]["blocks"] if b["id"] == "all")["rows"][0][1]["t"]
    got = FA.with_direct(e["question"], e, KEY, A.Cache(tmp_path / "c.json"), firms)
    assert got["direct"].startswith(f"{name}. ") and "sab se hamwar" in got["direct"] and "munafa" in got["direct"].lower() and got["answer"].startswith("## Seedha jawab\n" + name)
    e = report(firms, reading("rank", sectors=["Technology"], about="debt", order="lowest"), "Technology mein kis par karza sab se kam hai?")
    assert "malikon ke har dollar" in e["first"] and "sab se kam hai: " in e["first"] and e["first"].count("[D1]") == 3
    e = report(firms, reading("rank", about="sales"), "Who has the largest sales?")
    assert e["first"].startswith("Apple. Of the ") and "the highest sales: $" in e["first"] and "Microsoft ($281.70 billion)" in e["first"]


def test_a_cut_connection_is_no_reason_to_guess(firms, monkeypatch, tmp_path):
    def cut(client, names=None):
        raise A.NetworkDown("gone")
    monkeypatch.setattr(FA, "Talk", cut)
    b = type("B", (), {"client": KEY, "cache": A.Cache(tmp_path / "c.json"), "agent": firms})()
    entry, r, to = QR.answer("Disney ki halat kharab kyun hui?", b)
    assert entry["error"] == "network" and entry["answer"] == A.NO_NET and to is None
    import urllib.error
    import urllib.request

    def reset(*a, **k):
        raise urllib.error.URLError(ConnectionResetError(10054, "closed by the remote host"))
    monkeypatch.setattr(urllib.request, "urlopen", reset)
    with pytest.raises(A.Busy):                              # asked again; only a missing internet connection is NetworkDown
        A._groq_open("k", "m", "p", "s", False)
