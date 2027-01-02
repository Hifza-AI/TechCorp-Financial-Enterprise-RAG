"""The agents: one chooses the tools, one reads, one writes, Python checks. No network: every model is a list of messages."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "STAGE_1"))
import filing_agent as FA  # noqa: E402
import test_company_report as TC  # noqa: E402

agent = TC.agent
GOOD = "The tax bill of $397.0 million took the place of a tax benefit, and that made the loss larger [D1]. It came from a valuation allowance [S1]."


class Model:
    def __init__(self, *says):
        self.says, self.prompts, self.switched = list(says), [], 0

    def next(self):
        self.switched += 1

    def name(self):
        return "a model"

    def __call__(self, messages, tools, choice="auto", budget=0):
        self.prompts.append("\n".join(str(m["content"]) for m in messages))
        m = self.says.pop(0) if self.says else None
        return {"content": m} if isinstance(m, str) else m


class Search:
    def __init__(self):
        self.asked = []

    def search(self, q, top_k=8):
        self.asked.append(q)
        hit = lambda text, y: {"company": "Boeing", "company_display": "Boeing", "year": y, "section_path": "Item 7", "page_numbers": [41], "chunk_type": "text", "text": text}
        return {"matched": True, "results": [hit("The income tax expense was due to a valuation allowance. Deliveries rose by 69 airplanes.", 2022), hit("Another year.", 2021)]}


def call(tool, why="", **args):
    return {"content": None, "tool_calls": [{"id": "c1", "function": {"name": tool, "arguments": json.dumps({"why": why, **args})}}]}


def points(*xs):
    return json.dumps({"points": [{"tag": t, "point": p, "weight": w} for t, p, w in xs]})


PLAN = call("plan", asked="what happened", needs=["the result", "the reason"], depth="full")
FIGURES = call("figures", "the figures first", company="Boeing", years=[2022])
SEARCH = call("search", "the tax decided it", query="income tax valuation allowance", company="Boeing", year=2022)
READ = points(("S1", "The tax expense came from a valuation allowance.", "high"), ("S1", "Deliveries rose by 69 airplanes.", "medium"), ("S1", "Costs rose by $55 million.", "high"), ("S7", "No such passage.", "high"))


def run(agent, moves, reads=(), writes=(), search=None, q="What happened to Boeing in 2022?"):
    talk, reader, writer, said = Model(*moves), Model(*reads), Model(*writes), []
    r = FA.FilingAgent(search or Search(), talk, agent, reader, writer, log=said.append).run(q)
    return r, talk, reader, writer, "\n".join(said)


def test_plan_look_up_read_write(agent):
    search = Search()
    r, talk, reader, writer, said = run(agent, [PLAN, FIGURES, SEARCH, "DONE"], [READ], [GOOD], search)
    assert search.asked[-1] == "Boeing fiscal 2022 income tax valuation allowance" and [s["tool"] for s in r["steps"]] == ["plan", "figures", "search", "answer"] and r["plan"]["needs"] == ["the result", "the reason"]
    assert "MAIN REASON" in talk.prompts[2] and "(high) The tax expense came from" in talk.prompts[3] and "Another year" not in reader.prompts[0] and "- the reason" in reader.prompts[0]
    assert [p["point"] for p in r["points"]] == ["The tax expense came from a valuation allowance.", "Deliveries rose by 69 airplanes."] and len(r["dropped"]) == 1        # $55 million is not in the passage
    assert "Deliveries rose by 69 airplanes. [S1]" in writer.prompts[0] and r["answer"] == GOOD and [s["tag"] for s in r["sources"]] == ["S1"] and "nothing wrong, nothing missing" in said


def test_faults_go_back_to_the_writer(agent):
    bad = "Airplanes cost $12 billion more, so the loss grew."
    r, _, _, writer, _ = run(agent, [PLAN, FIGURES, SEARCH, "DONE"], [READ], [bad, GOOD])
    sent = writer.prompts[1]
    assert "Wrong or without support" in sent and "What weighed most is missing" in sent and "An important point is missing: The tax expense came from" in sent and r["answer"] == GOOD
    r, _, _, writer, _ = run(agent, [PLAN, FIGURES, "DONE"], [], [bad + " Sales rose in 2022 [D1]."] * 3)
    assert len(writer.prompts) == 3 and "$12 billion" not in r["answer"] and r["answer"].startswith("What pulled the result down most was the income tax") and "Sales rose" in r["answer"]


def test_nobody_writes_without_the_figures(agent):
    """2 Jan 2027: one search, and an answer in Roman Urdu that never said that Amazon lost money."""
    other = json.dumps({"points": []})

    class Costs(Search):
        def search(self, q, top_k=8):
            r = super().search(q, top_k)
            return r if "tax" in q else {"matched": True, "results": [{**r["results"][0], "text": "Shipping was expensive."}]}
    r, talk, _, writer, said = run(agent, [call("search", query="costs", company="Boeing", year=2022), "DONE", SEARCH, "DONE", "DONE"], [other, READ], [GOOD], Costs())
    assert "Python brings the figures" in said and "MAIN REASON" in writer.prompts[0] and "LANGUAGE OF THE ANSWER: English" in writer.prompts[0]
    assert "Still open" in talk.prompts[2] and "a tax benefit of $381.0 million" in talk.prompts[2] and "sales rose 7%. Why?" in talk.prompts[2] and r["answer"] == GOOD
    _, talk, _, writer, _ = run(agent, [PLAN, FIGURES, None], [], [GOOD.replace("[S1]", "[D1]")], q="Boeing ko 2022 mein kya hua tha?")
    assert "LANGUAGE OF THE ANSWER: Roman Urdu" in writer.prompts[0]


def test_the_checker_reads_the_answer_beside_its_passages(agent):
    """2 Jan 2027: "a $62 million income" of Amazon stood in the statement as an expense."""
    bad = GOOD + " Deliveries fell by 69 airplanes [S1]. The charge was $1,263 million [D1]."
    checker = Model('{"wrong": [{"n": 3, "why": "the passage says that they rose"}]}', '{"wrong": []}')
    talk, writer = Model(PLAN, FIGURES, SEARCH, "DONE"), Model(bad, GOOD)
    a = FA.FilingAgent(Search(), talk, agent, Model(READ), writer, checker)
    r = a.run("What happened to Boeing in 2022?")
    assert "3. Deliveries fell by 69 airplanes [S1]." in checker.prompts[0] and "the passage says that they rose" in writer.prompts[1] and r["answer"] == GOOD
    a.facts.append("The charge was $1,263 million")
    clean, wrong = a.faults("The charge was $1,263 million [D1]. Other income (expense), net rose [D1].")
    assert "$1.26 billion" in clean and any("everyday words" in w for w in wrong)


def test_a_reply_that_breaks_off_is_no_answer(agent):
    """2 Jan 2027: Amazon's answer ended with "[S", and Boeing got one line of figures, because the thinking had used up the room of the reply."""
    cut = {"content": GOOD + " Sales rose because of the [S", "finish": "length"}
    r, _, _, writer, said = run(agent, [PLAN, SEARCH, "DONE"], [READ], [cut, "", GOOD])
    assert r["answer"] == GOOD and writer.switched == 2 and r["trouble"] == ["a model: cut off", "a model: empty"] and "the next model" in said
    r, _, _, _, _ = run(agent, [PLAN, SEARCH, "DONE"], [READ], [cut])
    assert r["answer"].startswith("What pulled the result down most") and "- The tax expense came from a valuation allowance. [S1]" in r["answer"] and [s["tag"] for s in r["sources"]] == ["S1"]


def test_what_hangs_on_a_lost_sentence_goes_with_it(agent):
    a = FA.FilingAgent(Search(), Model(), agent)
    text = "The daily business made a profit. Investments lost $16.8 billion. That loss included Rivian.\n\n## Parts\nSales rose."
    assert a.without(text, {"Investments lost $16.8 billion."}) == "The daily business made a profit.\n\n## Parts\nSales rose."
    assert a.without(text, {"Sales rose."}).endswith("Rivian.")
    a.srcs, a.facts, a.known, a.years, a.planned = [], ["sales $513.98 billion, a loss of $2.72 billion"], {}, set(), {"depth": "full", "kind": "result"}
    a.points = [{"tag": "S1", "point": "Net sales were $513,983 million.", "weight": "high"}, {"tag": "S2", "point": "AWS sales grew to $80,096 million.", "weight": "high"}]
    assert [w[:45] for w in a.faults("Sales rose.")[1]] == ["An important point is missing: AWS sales grew"]


def test_rows_without_the_name_of_their_part_are_not_read():
    """2 Jan 2027: "AWS recorded an operating loss of $2.85 billion". It was North America; the table of the index had lost the names."""
    table = ("AWS data for Amazon 2022:\nColumns: 2021, 2022\nNet sales -- 2021: 279,833, 2022: 315,880\nOperating income (loss) -- 2021: 7,271, 2022: (2,847)\n"
             "Net sales -- 2021: 62,202, 2022: 80,096\nOperating income -- 2021: 18,532, 2022: 22,841\nNet income (loss) -- 2021: 33,364, 2022: (2,722)")
    got = FA.named_rows(table)
    assert "2,847" not in got and "22,841" not in got and "Net income (loss) -- 2021" in got and "left out" in got
    named = "Columns: 2021\nNorth America\nNet sales -- 2021: 5\nAWS\nNet sales -- 2021: 7\nTotal -- 2021: 12\nTotal -- 2021: 12"
    assert FA.named_rows(named) == named
    # 2 Jan 2027, Intel: 6.52 billion, the operating income of Client Computing, was told as its sales, because only some rows of the block said whose they were
    block = ("Columns: 2023\nOperating income\nDesktop -- 2023: 10\nNotebook -- 2023: 20\nClient Computing -- 2023: 30\nTotal operating income -- 2023: 60\n"
             "Notebook -- 2023: 4\nTotal revenue of clients -- 2023: 4")
    got = FA.named_rows(block)
    assert got.count("(part of: Total operating income)") == 3 and "Client Computing (part of: Total operating income) -- 2023: 30" in got


def test_the_main_reason_goes_to_the_writer_word_for_word(agent):
    """The reader had overlooked Rivian at Amazon and put a wrong tag on the 777X charge of Boeing."""
    a = FA.FilingAgent(Search(), Model(), agent)
    src = lambda c, y, t: {"tag": "S1", "company": c, "company_key": c, "year": y, "text": t}
    other = {"year": 2022, "net_income": -2.72e9, "operating_income": 12.25e9, "old": {"net_income": 33.36e9}, "item": {"about": "investments?|equity securities", "now": -13.87e9, "before": 11.53e9, "sign": 1, "words": "gains and losses on its investments"},
             "parts": [["sales", 0, 0, 44.16e9], ["operating costs", 0, 0, -56.79e9], [FA.MP.OTHER, 13.27e9, -18.18e9, -31.46e9], [FA.MP.TAX, -4.79e9, 3.22e9, 8.01e9]]}
    a.srcs = [src("Amazon", 2022, "Other income (expense), net was $14.6 billion and $(16.8) billion during 2021 and 2022. Included in other income is a marketable equity securities valuation gain (loss) of "
                                  "$11.8 billion and $(12.7) billion from our equity investment in Rivian. Our tax rate varies.")]
    got = a.must("Amazon", other)
    assert len(got) == 1 and "Rivian" in got[0]["point"] and got[0]["keys"] == [12.7e9]
    own = {"year": 2020, "net_income": -11.87e9, "operating_income": -12.77e9, "old": {"net_income": -0.64e9}, "parts": [["sales", 0, 0, -18.4e9], ["operating costs", 0, 0, 7.6e9], [FA.MP.OTHER, 0, 0, -1.36e9]]}
    a.srcs = [src("Boeing", 2020, "Loss from operations at BCA increased by $7,190 million in 2020 compared with 2019 reflecting a $6,493 million reach-forward loss on the 777X program. "
                                  "BCA results decreased by $14,487 million due to lower 737 deliveries and charges of $8,259 million.")]
    got = a.must("Boeing", own)
    assert len(got) == 1 and "777X" in got[0]["point"] and 6493e6 in got[0]["keys"]
    a.facts, a.known, a.years, a.planned, a.points = ["x"], {}, set(), {"depth": "full", "kind": "result"}, got
    assert any("777X" in w for w in a.faults("Boeing lost money [S1].")[1]) and not any("777X" in w for w in a.faults("The 777X charge was $6.49 billion, and the loss grew by $7.19 billion in 2020 [S1].")[1])


def test_a_point_gets_the_tag_of_the_passage_that_has_its_figures(agent):
    a = FA.FilingAgent(Search(), Model(), agent, Model(points(("S2", "A charge of $6,493 million.", "high"), ("S2", "A rise of $77 million.", "high"))))
    a.question, a.planned, a.facts, a.dropped = "q", {"needs": ["x"]}, [], []
    new = [{"tag": "S1", "company": "B", "year": 2020, "pages": [1], "text": "a charge of $6,493 million"}, {"tag": "S2", "company": "B", "year": 2020, "pages": [1], "text": "nothing"}]
    assert [(p["tag"], p["point"]) for p in a.read(new)] == [("S1", "A charge of $6,493 million.")] and len(a.dropped) == 1


def test_a_loss_is_not_a_gain():
    """2 Jan 2027: "a foreign currency transaction loss of $386 million" (it was a gain) and, in the first run, "a $62 million income" (it was an expense)."""
    got = FA.signs("We recorded gains (losses) of $(118) million, $19 million, and $386 million in 2020, 2021, and 2022. Other.\nOther operating expense (income), net -- 2020: (75), 2021: 62, 2022: 1,263\n"
                   "We recorded a provision (benefit) for income taxes of $4.8 billion and $(3.2) billion in 2021 and 2022.")
    assert got[386_000_000] == {"gain"} and got[118_000_000] == {"loss"} and got[62_000_000] == {"loss"} and got[75_000_000] == {"gain"} and got[3_200_000_000] == {"gain"}
    for bad in ("A foreign currency transaction loss of $386 million also ran through it.", "It swung from a $62 million income.", "The tax provision of $3.2 billion added to the loss.", "Is mein $386 million ka nuqsan tha."):
        assert FA.wrong_sign(bad, got), bad
    for good in ("A currency gain of $386 million helped.", "A tax benefit of $3.2 billion softened the blow.", "The $62 million expense.", "It lost $400 million."):
        assert not FA.wrong_sign(good, got), good


def test_a_total_names_the_rows_above_it():
    table = "Columns: 2020\nUnited States -- 2020: 40,114\nCanada -- 2020: 3,125\nTotal revenue from customers -- 2020: 43,239\nUnited States -- 2020: 2,150\nCanada -- 2020: 140\nTotal property and equipment -- 2020: 2,290"
    got = FA.named_rows(table)
    assert "Canada (part of: Total property and equipment) -- 2020: 140" in got and "Canada (part of: Total revenue from customers) -- 2020: 3,125" in got and "left out" not in got


def test_only_the_wrong_sentence_is_written_anew(agent):
    """A new version of the whole answer cost 20 seconds and brought new faults; the first sentence of Nvidia's answer was taken out and it began with "Within those"."""
    bad = GOOD + " Deliveries fell by 69 airplanes [S1]. That was a record."
    fixed = json.dumps({"1": "Deliveries rose by 69 airplanes [S1]."})
    checker = Model('{"wrong": [{"n": 3, "why": "they rose"}]}', '{"wrong": []}')
    writer = Model(bad, fixed)
    r = FA.FilingAgent(Search(), Model(PLAN, SEARCH, "DONE"), agent, Model(READ), writer, checker).run("What happened to Boeing in 2022?")
    assert r["answer"] == GOOD + " Deliveries rose by 69 airplanes [S1]. That was a record." and "WRONG: they rose" in writer.prompts[1] and "Deliveries rose by 69" in writer.prompts[1]
    checker = Model('{"wrong": [{"n": 3, "why": "they rose"}]}', '{"wrong": [{"n": 1, "why": "still wrong"}]}')
    r = FA.FilingAgent(Search(), Model(PLAN, SEARCH, "DONE"), agent, Model(READ), Model(bad, fixed), checker).run("What happened to Boeing in 2022?")
    assert r["answer"] == GOOD
    a = FA.FilingAgent(Search(), Model(), agent)
    assert a.without("Two groups lead the list. Within those, cyber-attacks matter. Costs rose.", {"Two groups lead the list."}) == "Costs rose."


def test_points_that_say_nothing_or_sit_on_the_wrong_passage(agent):
    got = points(("S1", "No material legal proceedings were reported for 2022.", "medium"), ("S1", "Trade restrictions of other countries could prevent sales to customers and harm financial condition.", "high"),
                 ("S2", "Risks Related to Demand and Supply", "high"))
    a = FA.FilingAgent(Search(), Model(), agent, Model(got))
    a.question, a.planned, a.facts, a.dropped = "q", {"needs": ["x"]}, [], []
    src = lambda tag, text: {"tag": tag, "company": "B", "year": 2022, "pages": [1], "text": text}
    new = [src("S1", "See Item 8, Legal Proceedings. Not applicable."), src("S2", "Our inability to sell to customers due to trade restrictions of other countries would harm our financial condition.")]
    assert [(p["tag"], p["point"][:18]) for p in a.read(new)] == [("S2", "Trade restrictions")] and len(a.dropped) == 1


def test_a_question_on_risks_is_answered_in_full(agent):
    """2 Jan 2027: four sentences from a list of headings, without the export controls."""
    look = lambda q: call("search", query=q, company="Boeing", year=2022)

    class Many(Search):
        def search(self, q, top_k=8):
            r = super().search(q, top_k)
            return {"matched": True, "results": [{**r["results"][0], "text": f"On {q}: a strike could stop the work in our plants."}]}
    plan = call("plan", asked="risks", needs=["the risks"], depth="short", kind="other")
    r, talk, _, writer, said = run(agent, [plan, look("risk factors"), "DONE", look("strike"), look("suppliers"), "DONE"], [], ["A strike could stop the work [S1]."], Many(), "What risks does Boeing talk about in 2022?")
    assert r["plan"]["depth"] == "full" and r["facts"] == [] and "one or two places only" in talk.prompts[3] and r["answer"] == "A strike could stop the work [S1]." and len(writer.prompts) == 1


def test_a_short_question_needs_no_more(agent):
    short = call("plan", asked="one figure", needs=["sales"], depth="short")
    r, _, _, writer, _ = run(agent, [short, FIGURES, "DONE"], [], ["Boeing sold for $66.61 billion in 2022 [D1]."], q="What were Boeing's sales in 2022?")
    assert r["answer"].startswith("Boeing sold for") and r["steps"][-1]["faults"] == [] and len(writer.prompts) == 1


def test_wrong_calls_and_repeats(agent):
    r, talk, _, _, _ = run(agent, [call("dance"), call("figures", company="Nobody Inc", years=[]), call("reasons", company="Boeing", year=2024, about="x"), call("rank", sector="Aerospace", by="margin"), FIGURES, FIGURES, "DONE"], [],
                           [GOOD.replace("[S1]", "[D1]")])
    p = talk.prompts
    assert "There is no tool" in p[1] and "No figures for 'Nobody Inc'" in p[2] and "needs a company" in p[3] and "1. " in p[4] and "exactly this before" in p[6]
    r, talk, _, _, _ = run(agent, [call("figures", company="Boeing", years=[y]) for y in range(2000, 2040)], [], [GOOD])
    assert len(talk.prompts) == FA.STEPS                     # it cannot run for ever


def test_empty_replies_and_no_model(agent):
    """2 Jan 2027: seven of eleven replies were empty, because a tool call of the model carries no text."""
    r, talk, _, _, _ = run(agent, ["", "", "", FIGURES, "DONE"], [], [GOOD.replace("[S1]", "[D1]")])
    assert talk.switched == 1 and "Your reply was empty" in talk.prompts[1] and "tax bill" in r["answer"]
    r, talk, _, _, _ = run(agent, ["Amazon did well, I think.", FIGURES, SEARCH, None], [], [])
    assert "nothing has been looked up" in talk.prompts[1] and "valuation allowance" in talk.prompts[3] and r["answer"].startswith("What pulled the result down most was the income tax")


def test_a_tool_call_reaches_the_agent(monkeypatch):
    sent = []

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"usage": {"cost": 0.001}, "choices": [{"message": {"content": "", "tool_calls": [{"id": "a", "function": {"name": "rank", "arguments": "{}"}}]}}]}).encode()
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: sent.append(json.loads(req.data)) or Reply())
    talk = FA.Talk(type("Client", (), {"openrouter_key": "k", "groq_key": None})(), "or:openai/gpt-oss-120b,groq:x")
    assert talk([{"role": "user", "content": "hi"}], FA.TOOLS)["tool_calls"][0]["function"]["name"] == "rank" and talk([{"role": "user", "content": "read"}], None)
    assert sent[0]["messages"] == [{"role": "user", "content": "hi"}] and len(sent[0]["tools"]) == 5 and "tools" not in sent[1] and len(talk.models) == 1


def test_a_part_is_not_the_whole_company():
    """2 Jan 2027: Nike's digital sales "fell 19%" (North America), Intel's cost of sales "rose to $25.6 billion" (its factories)."""
    for sec, want in (("NORTH AMERICA > FISCAL 2025 COMPARED TO FISCAL 2024", "NORTH AMERICA"), ("Intel Foundry", "Intel Foundry"), ("CONVERSE", "CONVERSE"), ("Network and Edge", "Network and Edge"),
                      ("CONSOLIDATED OPERATING RESULTS > FISCAL 2025 COMPARED TO FISCAL 2024", ""), ("Consolidated Gross Margin", ""), ("Note 8 : > Income Taxes > Effective tax rate", ""), ("", ""),
                      ("ITEM 7. Management's Discussion and Analysis of Financial Condition and Results of Operations > COVID-19", "")):
        assert FA.part_of(sec) == want, sec
    s = {"tag": "S1", "company": "Nike", "company_key": "Nike", "year": 2025, "pages": [43], "section": "NORTH AMERICA", "text": "Digital sales fell 19%."}
    assert "UNDER THE HEADING: NORTH AMERICA" in FA.FilingAgent.head(s)
    a = FA.FilingAgent(Search(), Model(), None, Model(points(("S1", "Digital sales fell 19% in the year.", "high"))))
    a.question, a.planned, a.facts, a.dropped = "q", {"needs": []}, [], []
    assert a.read_some([s])[0]["point"].endswith("(said under the heading NORTH AMERICA)")


def test_the_years_of_a_company_that_names_them_by_their_start(monkeypatch):
    """Dollar General's "2023" is our FY2024: one rise of its interest was told as two (2 Jan 2027)."""
    monkeypatch.setattr(FA.A, "_NAMING", ({"Dollar General"}, {}))
    say = lambda t, y=2024: FA.our_years(t, "Dollar General", y)
    assert say("Interest rose by $115.5 million in 2023 compared to 2022.") == "Interest rose by $115.5 million in FY2024 compared to FY2023."
    assert say("The year ended February 2, 2024, and since March 2023 wages rose.") == "The year ended February 2, 2024, and since March 2023 wages rose."
    assert say("It fell in FY2024.") == "It fell in FY2024." and FA.our_years("in 2023", "Boeing", 2024) == "in 2023"


def test_many_years_in_one_line(agent):
    a = FA.FilingAgent(Search(), Model(), agent, Model())
    a.srcs, a.facts, a.points, a.known, a.years, a.dropped = [], [], [], {}, set(), []
    a.question, a.many, a.assumes = "Boeing ka kya bana?", True, "fell"
    a.plan("x", ["y"], "full")
    line = next(f for f in a.facts if f.startswith("THE YEARS TOGETHER, Boeing: sales fell in "))
    assert "Net income fell in " in line
    assert any("no figure" in w for w in a.faults("Boeing had a hard time.\n\n## Why\nSales were $66.61 billion [D1].")[1])
    assert not any("no figure" in w for w in a.faults("Sales fell to $66.61 billion [D1].")[1])


def test_the_year_of_the_table_is_not_always_the_year_of_the_filing(monkeypatch):
    """Disney's filing of 2023 also compares 2022 with 2021: "parks earned $7.41 billion more in 2023" (2 Jan 2027)."""
    s = {"tag": "S1", "company": "Walt Disney", "company_key": "Walt Disney", "year": 2023, "pages": [62], "section": "Segment Operating Income (loss)",
         "text": "Segment operating results increased $7,405 million, to income of $7,285 million.\nThe following table shows Segment data for Walt Disney 2023:\nColumns: 2022, 2021\nincome: 1"}
    assert FA.told_year(s) == 2022 and "IT IS ABOUT FY2022, NOT FY2023" in FA.FilingAgent.head(s)
    assert FA.told_year({**s, "text": s["text"].replace("2022, 2021", "2023, 2022")}) is None and FA.told_year({**s, "text": "Nothing of years."}) is None
    assert FA.told_year({**s, "section": "RESULTS > 2022 vs. 2021 > Parks"}) == 2022 and FA.told_year({**s, "section": "RESULTS > 2023 vs. 2022 > Parks"}) is None
    monkeypatch.setattr(FA.A, "_NAMING", ({"Dollar General"}, {}))
    d = {**s, "company_key": "Dollar General", "year": 2024}
    assert FA.told_year({**d, "text": "Columns: 2023, 2022"}) is None and FA.told_year({**d, "text": "Columns: 2022, 2021"}) == 2023


def test_what_python_sees_in_one_sentence():
    a = FA.FilingAgent(Search(), Model(), None)
    a.question, a.facts = "Disney ki halat kaisi hai?", ["- FY2026: income tax took $4.99 billion compared with the year before (a tax bill of $3.56 billion after a tax benefit of $1.43 billion)"]
    a.srcs = [{"tag": "S1", "company": "Walt Disney", "company_key": "Walt Disney", "year": 2023, "section": "x", "text": "Results rose.\nColumns: 2022, 2021"}]
    assert "the change" in a.mixed_up("Fiscal 2026 mein yeh benefit khatam ho gaya aur tax bill $4.99 billion ho gayi [D1].")
    assert not a.mixed_up("Tax ne pichle saal se $4.99 billion zyada liya [D1].") and not a.mixed_up("Tax bill $3.56 billion ho gaya [D1].")
    assert "FY2022" in a.mixed_up("Fiscal 2023 mein parks ka munafa barha [S1].") and not a.mixed_up("FY2022 mein parks ka munafa barha [S1].")
    a.question = "Why did it fall?"
    assert "voice" in a.mixed_up("Certain of our operating expenses rose [S1].") and not a.mixed_up("Its expenses rose [S1].")
    twice = "The company books its sales as the work on a contract goes on [S1]."
    assert a.once(f"{twice} Sales fell 2% [D1].\n\n## Why\n{twice} Sales rose 3% in the year after that one, by $2.1 billion [D1].").count("books its sales") == 1
    assert a.once("Sales in the first of the two years rose by 3% [D1]. Sales in the first of the two years rose by 5% [D1].").count("rose") == 2


def test_an_answer_over_many_years_opens_with_them(agent):
    talk, off = Model(PLAN, FIGURES, SEARCH, "DONE"), "Backlog means work that is ordered and not yet done [S1]."
    a = FA.FilingAgent(Search(), talk, agent, Model(READ), Model(off, off, '{"1": ""}', off))
    a.many = True
    first = a.run("What became of Boeing over the years?")["answer"].split(" [D1]")[0]
    assert first.startswith("From FY") and " Boeing's profit fell in " in first
    a.question = "Boeing ka kya bana?"
    assert "Boeing ka munafa FY" in a.opening() and " saal gira: FY" in a.opening()


def test_the_checker_gets_a_few_sentences_at_a_time(agent):
    checker = Model('{"places": [], "wrong": [{"n": 7, "why": "no"}]}', '{"places": [], "wrong": [{"n": 7, "why": "no"}]}')
    a = FA.FilingAgent(Search(), Model(), agent, Model(), Model(), checker)
    a.srcs, a.facts = [], ["x"]
    got = a.second_look(" ".join(f"This is the sentence with the number {i}." for i in range(1, 9)))
    assert len(checker.prompts) == 2 and list(got) == ["This is the sentence with the number 7."]


def test_the_tax_bill_beside_its_change():
    r = {"parts": [("income tax", -1.43e9, 3.56e9, -4.99e9)]}
    assert FA.real_tax("FY2026: income tax took $4.99 billion; x", r) == "FY2026: income tax took $4.99 billion compared with the year before (a tax bill of $3.56 billion after a tax benefit of $1.43 billion); x"
