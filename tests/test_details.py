"""The second part of an answer (details.py): new facts of the same passages, nothing twice, nothing without a source."""
import answer as A
import details as D

TEXT = ("In May 2014, the FASB issued ASU 2014-09, Revenue from Contracts with Customers. This update is effective for us in the first quarter "
        "of fiscal 2019, which is when we plan to adopt these provisions. This update permits the use of either the retrospective or cumulative "
        "effect transition method, however we have not yet selected a transition method. Upon initial evaluation, we do not believe this guidance "
        "will impact our recognition of revenue from company-owned restaurants, which is our primary source of revenue. We are continuing to "
        "evaluate the effect on franchises and consumer packaged goods. Interest expense was $1,084 on borrowings of Mr. Smith Inc. in 2017.\n"
        "Columns: 2017, 2016\nRevenue -- 2017: 7,170, 2016: 6,933\nand a cut-off piece of")
DIRECT = ("Darden planned to adopt the update in the first quarter of fiscal 2019 and does not believe that the guidance will impact the recognition "
          "of revenue from company-owned restaurants, its primary source of revenue [S1].")
QUESTION = "When did Darden plan to adopt the new revenue standard?"


def src(tag="S1", text=TEXT, section="Note 1", **more):
    return {"tag": tag, "company": "Darden Restaurants", "company_key": "Darden Restaurants", "year": 2017, "section": section, "pages": [60],
            "type": "text", "text": text} | more


def test_python_finds_what_the_answer_left_out():
    (s, xs), = D.unused(DIRECT, [src(), src("S2", "Something else entirely stands on this page.", "Item 2")], A.passage_text)
    new = [x for x, is_new in xs if is_new]
    assert s["tag"] == "S1" and [x.split()[0] for x in new] == ["In", "This", "This", "We", "Interest"]
    assert "transition method" in new[2] and new[4].endswith("Mr. Smith Inc. in 2017.")
    assert not any("Columns" in x or "7,170" in x or "cut-off" in x for x, _ in xs)
    ask = D.prompt(QUESTION, DIRECT, [(s, xs)], A.source_head)
    assert "\n+ We are continuing" in ask and "\n= Upon initial evaluation" in ask and "PDF page 60" in ask


def test_other_parts_of_the_same_section_are_read_too():
    more = src("S3", "The new method was selected in the fourth quarter of the following year.")
    assert [s["tag"] for s, _ in D.unused(DIRECT, [src(), src("S2", section="Item 2"), more], A.passage_text)] == ["S1", "S3"]
    assert D.unused("Revenue was $7.17 billion [D1].", [src("D1", type="structured"), src()], A.passage_text) == []


def test_a_point_stays_only_with_a_source_and_something_new():
    picked = D.unused(DIRECT, [src()], A.passage_text)
    good = ["The transition method had not been selected yet [S1].", "The effect on franchises and consumer packaged goods was still being evaluated [S1].",
            "Interest expense on borrowings was $1.08 million [S1]."]
    bad = ["The change costs $45 million [S1].", "The transition method had not been selected.", "The transition method had not been selected [S7].",
           "Shareholders welcomed improved transparency across global markets [S1].",
           "Darden planned to adopt the update in the first quarter of fiscal 2019 [S1].", "The transition method had not been selected yet by Darden [S1]."]
    kept, removed = D.checked("\n".join("- " + p for p in good + bad), DIRECT, QUESTION, picked)
    assert kept == good and removed == bad
    assert D.checked("NONE", DIRECT, QUESTION, picked) == ([], [])


class Chain:
    models = ["m"]

    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def generate(self, client, prompt, **k):
        self.calls.append((prompt, k["system"]))
        if self.reply is None:
            raise A.DailyQuota("limit")
        return "m", self.reply


def entry(**more):
    return {"question": QUESTION, "answer": DIRECT, "model": "m", "sources": [src()], "seconds": 1.0, "not_stated": False, "citations": []} | more


def test_the_entry_gets_a_second_part_once(tmp_path, monkeypatch):
    monkeypatch.delenv("ANSWER_STYLE", raising=False)
    cache, chain = A.Cache(tmp_path / "c.json"), Chain("- The transition method had not been selected yet [S1].\n- It costs $45 million [S1].")
    e = A.with_details(entry(), None, cache, chain)
    assert e["answer"] == DIRECT + "\n\n**Details**\n- The transition method had not been selected yet [S1]." and e["direct"] == DIRECT
    assert e["details_removed"] == ["It costs $45 million [S1]."] and e["citations"][0]["page"] == "60" and chain.calls[0][1] == D.SYSTEM
    assert A.with_details(entry(), None, cache, None)["answer"] == e["answer"] and len(chain.calls) == 1            # from the cache, without a model


def test_the_answer_never_suffers(tmp_path, monkeypatch):
    cache = A.Cache(tmp_path / "c.json")
    assert A.with_details(entry(), None, cache, Chain(None))["answer"] == DIRECT                                 # the model is at its limit
    assert A.with_details(entry(), None, cache, Chain("NONE"))["answer"] == DIRECT
    never = Chain("- x [S1].")
    for e in (entry(not_stated=True), entry(error="no_model"), entry(sources=[]), entry(model="front door"), entry(answer="No tag.")):
        A.with_details(e, None, cache, never)
    monkeypatch.setenv("ANSWER_STYLE", "short")
    A.with_details(entry(question="another"), None, cache, never)
    assert never.calls == []


def test_the_rules_of_the_direct_answer_did_not_change():
    assert "7. Be concise: 1-4 sentences" in A.SYSTEM_PROMPT


def test_a_point_may_not_turn_the_sentence():
    text = ("This update requires a company to recognize revenue to depict the transfer of goods or services to a customer at an amount that reflects "
            "the consideration it expects to receive. The plan takes effect when the update is adopted by the company in the first quarter.")
    picked = D.unused("It was adopted [S1].", [src(text=text)], A.passage_text)
    bad = "The update requires revenue to be recognized when the transfer of goods or services reflects the consideration it expects to receive [S1]."
    good = "The update requires a company to recognize revenue at an amount that reflects the consideration it expects to receive [S1]."
    assert D.checked(f"- {bad}\n- {good}", "It was adopted [S1].", QUESTION, picked) == ([good], [bad])


def test_a_page_heading_inside_a_sentence_is_left_out():
    text = "The fair value of each option was estimated using the NOTE 15. STOCK-BASED COMPENSATION PLANS (Continued) The expected life is based on history."
    assert D.sentences(text) == [] and len(D.sentences("The expected life of the options is based on historical patterns (see Note 15).")) == 1
