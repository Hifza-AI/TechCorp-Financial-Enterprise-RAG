"""
details.py  -  the second part of an answer: what the same passages say about the question and the answer left out.

Why a step of its own (30 Dec 2026). The answers were right but thin. Asking the model for "the answer, then the details" in
one go made it say the same twice: 20 of 48 points in ten answers were repetitions, and facts that the short answer had
before were lost. So the work is split, and Python does the part that a program does better:

  1. answer.py gives the short, direct answer. Nothing about it changes, so every earlier test of it stays valid.
  2. unused()   Python lists the sentences of the passages the answer cites that the answer does not use.
  3. the model writes up to five points from these sentences only.
  4. checked()  Python removes a point that has no citation, a figure or words that these sentences do not have, or that
                only repeats the answer.

ANSWER_STYLE=short switches the second part off (for example for the long automatic test sets).
"""
import os
import re

MAX_SENTENCES, MAX_CHARS, MAX_POINTS = 30, 12000, 5
HEADING = "\n\n**Details**\n"

SYSTEM = """You complete an answer about a company's annual report (Form 10-K). You get the question, the answer already given, and
the passages it came from, one sentence per line. Lines with "+" are not in the answer yet; lines with "=" are, and stand there
only so that you see what "this update" or "the plan" means. Write, from the "+" lines, the points a reader of this answer would also want to
know about the SAME subject: amounts, dates, conditions, exceptions, reasons, what offset a change, what was still open, the
year before.
Rules:
1. One point per line, starting with "- ": one plain sentence that ends with the tag of its passage, for example [S1].
2. Say only what a "+" line says and stay close to its words: you may shorten it and write the company's name for "we", but do not
   explain it in words of your own. No calculation, opinion or general knowledge. Copy every number exactly, with the unit that
   the passage line gives.
3. Never repeat what the answer already says, not in other words either. If a "+" line has a new fact next to known ones,
   give the new fact. Name the thing a sentence is about instead of "this" or "it".
4. Leave out sentences about another subject: another award, standard, person, product or year than the question is about, and
   general text that would stand in any company's report (what a standard requires, how a valuation model works, customary terms).
5. Two or three points are usually enough, five at most, the most useful first. If no "+" line belongs to the question, write exactly NONE.
6. Write in the language of the answer already given, in the Latin alphabet."""

_PLAIN = set("which their there these those where while would could about after before other under fiscal company year years ended also "
             "total amount million billion thousand increased decreased increase decrease reported compared approximately".split())
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_TAG = re.compile(r"\[([SD]\d+)\]")
# words that change what a sentence says: a point may use one only if its sentence does. "requires revenue to be recognized WHEN the
# transfer ... reflects" was wrong; the filing says "to depict the transfer ... at an amount that reflects" (Darden, 30 Dec 2026)
_TURNING = {"when": "when", "if": "if", "unless": "unless", "because": "because", "only": "only", "every": "all", "all": "all", "always": "all",
            "no": "not", "not": "not", "never": "not", "none": "not", "without": "not", "nor": "not", "cannot": "not"}
_FURNITURE = re.compile(r"\bNOTE \d+\b|\(Continued\)")        # a page heading inside a sentence: the parser joined two pages there
_ABBREVIATION = re.compile(r"(?:\b(?:Mr|Ms|Mrs|Dr|Inc|Corp|Co|Ltd|No|Nos|vs|approx|U\.S|St|Jr|Sr)|\b[A-Z])\.$")


def style():
    return os.environ.get("ANSWER_STYLE", "full")


def stems(text):
    return {w[:5] for w in re.findall(r"[a-z]{5,}", text.lower()) if w not in _PLAIN}


def figures(text):
    """The numbers that carry a fact, without citations: 2 or more digits, or a decimal."""
    found = [x.rstrip(",") for x in _NUMBER.findall(_TAG.sub(" ", text))]
    return [x for x in found if len(re.sub(r"\D", "", x)) >= 2]


def _value(x):
    return float(x.replace(",", ""))


def is_given(figure, given):
    """Is it one of the given figures, also when written in another unit (1,084 thousand = 1.08 million)?"""
    v, dec = _value(figure), len(figure.split(".")[1]) if "." in figure else 0
    return v in given or any(abs(g / k - v) <= 0.5 * 10 ** -dec + 1e-9 for g in given if g for k in (1e3, 1e6, 1e9) if g / k >= 0.95 * v)          # 2,925 million is $2.93 billion, round() says 2.92


def says_nothing_new(sentence, text, share=0.7):
    """Are the figures of a sentence and most of its words already in the text?"""
    given, mine = {_value(x) for x in figures(text)}, stems(_TAG.sub(" ", sentence))
    return all(is_given(x, given) for x in figures(sentence)) and len(mine & stems(text)) >= share * len(mine)


def sentences(text):
    """The prose of a passage as sentences. Tables, cut-off pieces at its ends and headings are left out."""
    out = []
    for line in (text or "").split("\n"):
        if " -- " in line or " | " in line or line.startswith(("Columns:", "===", "The following table shows")):
            continue
        parts = []
        for x in re.split(r"(?<=[.!?])\s+(?=[A-Z\"\u201c(])", line.strip()):
            if parts and _ABBREVIATION.search(parts[-1]):
                parts[-1] += " " + x
            else:
                parts.append(x)
        out += [x for x in parts if 30 <= len(x) <= 900 and re.match(r"[A-Z\"\u201c(]", x) and x.rstrip()[-1] in ".!?)\"\u201d"
                and not x.rstrip().endswith("...") and not _FURNITURE.search(x)]
    return out


def unused(answer, sources, text_of):
    """[(source, [(sentence, new)])] of the passages the answer cites, and of other parts of the same section; new = the answer
    does not use it. Passages without a new sentence are left out."""
    tags = [t for t in dict.fromkeys(_TAG.findall(answer)) if t[0] == "S"]
    cited = [s for t in tags for s in sources if s["tag"] == t]
    same = {(s["company"], s["year"], s.get("section")) for s in cited}
    cited += [s for s in sources if s["tag"][0] == "S" and s not in cited and (s["company"], s["year"], s.get("section")) in same]
    out, seen, room, count = [], answer, MAX_CHARS, 0
    for s in cited:
        mine = []
        for x in sentences(text_of(s)):
            if len(x) > room:
                break
            new = count < MAX_SENTENCES and not says_nothing_new(x, seen, 0.8)
            mine.append((x, new))
            room, count = room - len(x), count + new
            seen += "\n" + x if new else ""
        if any(new for _, new in mine):
            out.append((s, mine))
    return out


def prompt(question, answer, picked, head_of):
    blocks = [head_of(s) + "\n" + "\n".join(("+ " if new else "= ") + x for x, new in xs) for s, xs in picked]
    return (f"QUESTION: {question}\n\nANSWER ALREADY GIVEN:\n{answer}\n\nPASSAGES (+ not in the answer yet, = already in it):\n\n"
            + "\n\n".join(blocks) + "\n\nPOINTS:")


def turns(point, lines):
    """Does a point use a word such as "when", "only" or "not" that the sentences it comes from do not have?"""
    has = lambda text: {_TURNING[w] for w in re.findall(r"[a-z]+", text.lower().replace("n't", " not")) if w in _TURNING}
    mine = stems(_TAG.sub(" ", point))
    nearest = sorted(lines, key=lambda x: -len(stems(x) & mine))
    nearest = nearest[:1 if nearest and len(stems(nearest[0]) & mine) >= 0.6 * len(mine) else 2]
    return bool(has(_TAG.sub(" ", point)) - has(" ".join(nearest)))


def checked(points, answer, question, picked):
    """(points that may stay, points that were removed). Every point is looked at alone."""
    listed = {s["tag"]: "\n".join(x for x, _ in xs) for s, xs in picked}
    everything = "\n".join(listed.values())
    given = {_value(x) for x in _NUMBER.findall(everything + "\n" + answer + "\n" + question) if re.sub(r"\D", "", x)}
    words = stems(everything) | stems(answer) | stems(question)
    kept, removed = [], []
    for line in points.split("\n"):
        m = re.match(r"\s*(?:[-*\u2022]|\d+[.)])\s+(.*\S)", line)
        if not m:
            continue
        p = m[1]
        mine = stems(_TAG.sub(" ", p))
        ok = (set(_TAG.findall(p)) & set(listed) and all(is_given(x, given) for x in figures(p))
              and len(mine & words) >= 0.65 * len(mine) and not turns(p, [x for _, xs in picked for x, _ in xs])
              and not says_nothing_new(p, "\n".join([answer, *kept])))
        (kept if ok and len(kept) < MAX_POINTS else removed).append(p)
    return kept, removed


def add(entry, generate, cache_get, cache_put, text_of, head_of, clean):
    """The entry with its second part. generate(prompt) -> text or None; without a new fact, a model or a cited passage the
    entry stays as it is. entry["direct"] keeps the short answer: the automatic tests look only at that."""
    entry["direct"] = entry["answer"]
    if style() == "short" or entry.get("error") or entry.get("not_stated") or not entry.get("sources"):
        return entry
    picked = unused(entry["answer"], entry["sources"], text_of)
    if not picked:
        return entry
    ask = prompt(entry["question"], entry["answer"], picked, head_of)
    points = cache_get(ask)
    if points is None:
        points = generate(ask)
        if points is None:
            return entry
        cache_put(ask, points)
    kept, removed = checked(clean(points), entry["answer"], entry["question"], picked)
    entry["details_removed"] = removed
    if kept:
        entry["answer"] += HEADING + "\n".join("- " + p for p in kept)
    return entry
