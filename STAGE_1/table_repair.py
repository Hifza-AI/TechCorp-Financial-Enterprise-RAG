"""
table_repair.py  -  makes a table passage readable for the model: which YEAR each row belongs to, and three things
the PDF parser gets wrong in column names. Pure text -> text, used when a prompt is built (answer.py, analyst.py),
so nothing is embedded or indexed again and the passage the user sees stays as it is.

Why (hand-written 30 questions, 29 Dec 2026): in 5 of the 10 wrong answers the right table was in the sources and
the model read the wrong year. A statement of equity stacks its years: "Dividends declared", "Net income" ...
appear once per year, and only a "Balance at December 31, 2021" line between them tells the years apart. The model
took the first block, the oldest year: McDonald's 2020 dividends for 2022, TransDigm's 2019 net income for 2021.

    before   Balance at December 31, 2021 -- Total: (4,601.0)
             Common stock cash dividends ($5.66 per share) -- Total: (4,168.2)
             Balance at December 31, 2022 -- ...
    after    Balance at December 31, 2021 -- Total: (4,601.0)
             === YEAR ENDED December 31, 2022 (fiscal year 2022) ===
             Common stock cash dividends ($5.66 per share) -- Total: (4,168.2)
             Balance at December 31, 2022 -- ...

How a row's year is found, in this order:
  periods    a row label starts with "Year ended <date>": that row and the ones below it
  balances   "Balance at <date>", "Outstanding as of <date>", or a row that is only a date: the rows between two
             year-end balances belong to the year that ends at the second one
  as of      "<date> Long-lived assets ...": a table that lists the same lines for two dates
  net income the balance lines lost their year in the PDF (Walmart, Starbucks, Lockheed): the block whose net income
             equals the SEC-checked net income of a fiscal year is that year. No match, no heading.
A gap that is not about a year (opening adjustments, a transition period) is named as such, never as a year. When a
dated heading and the SEC's net income disagree, the net income decides; without a match the table gets no heading.

Column names: a first row swallowed into them ("United States 6,551, International 15,248"), and a second header
further down that replaces the years ("2023: Current, 2022: Deferred, 2021: Total" in Electronic Arts' tax table).

check_table_years.py tests the headings on every filing against the SEC-checked net income.
"""
import re
from collections import Counter

import year_audit as Y

MARK = "==="
_D = Y.MONTHS + r"\.?\s+\d{1,2}\s*,?\s*(?:19|20)\d\d"
DATE = re.compile(_D, re.I)
BALANCE = re.compile(r"^(?:(?:beginning|ending|opening|closing)\s+)?(?:balances?|outstanding|unvested|non-?vested|"
                     r"(?:shares|options|awards|units)\s+outstanding)\b[^0-9]{0,45}?(" + _D + r")", re.I)
ONLY_DATE = re.compile(r"^(?:as of |at )?(" + _D + r")\s*[*:.]*\s*(?:\([^)]{0,25}\))?$", re.I)
PERIOD = re.compile(r"^(?:for (?:the )?)?(?:(?:fiscal\s+)?years?|twelve months|5[23] weeks|fifty-(?:two|three) weeks)"
                    r"\s+ended\s+(" + _D + r")", re.I)
AS_OF = re.compile(r"^(?:as of |at )?(" + _D + r")\s+(?=[A-Za-z(])", re.I)
ANY_BALANCE = re.compile(r"^(?:(?:beginning|ending|opening|closing)\s+)?balances?\b", re.I)
NET_INCOME = re.compile(r"^(?:consolidated )?net\s+(?:\(?(?:income|earnings|loss)\)?)(?!.*per\b)", re.I)
PLAIN_YEAR = re.compile(r"^(?:FY ?)?(?:19|20)\d\d(?: \(col \d+\))?$")
AMOUNT = r"\(?-?\$?\s?\d{1,3}(?:,\d{3})+(?:\.\d+)?\)?|\(?-?\$?\s?\d+\.\d+\)?|\(\d+\)"
WORDS_ONLY = re.compile(r"^[A-Za-z][^0-9]*$")


def long(d):
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def _year_later(d, n):
    try:
        return d.replace(year=d.year + n)
    except ValueError:                               # February 29
        return d.replace(year=d.year + n, day=28)


def _parse(s):
    try:
        return Y.parse_date(s)
    except ValueError:
        return None


def _plain(label):
    """A row label for comparing blocks: no dates, amounts or brackets ("Dividends declared ($1.55 per share)")."""
    t = re.sub(r"\([^)]*\)|[^A-Za-z ]", " ", DATE.sub("", PERIOD.sub("", label)))
    return " ".join(t.lower().split())[:40]


def columns_of(line):
    return [c.strip() for c in re.split(r", (?!\d{3}\b)", line[len("Columns:"):].strip())]


def rows_of(lines):
    """[(first line, last line, label)] of a table's rows. A label can run over several lines before its " -- "."""
    out, first = [], 1 if lines and lines[0].startswith("Columns:") else 0
    for i in range(first, len(lines)):
        if " -- " in " " + lines[i]:
            own = (" " + lines[i]).split(" -- ")[0].strip()
            label = " ".join(x.strip() for x in lines[first:i] + [own]).strip()
            if i - first > 4:                        # not a wrapped label: a note between two parts of the table
                first, label = i, own
            out.append((first, i, label))
            first = i + 1
    return out


def _values(line):
    return (" " + line).split(" -- ", 1)[1] if " -- " in " " + line else ""


# ---------- which year a row belongs to ----------

def _heading(d, extra=""):
    return f"{MARK} YEAR ENDED {long(d)} (fiscal year {Y.fiscal_label(d)}){extra} {MARK}"


def _by_balances(rows, filing_year):
    """{row index: heading that goes before it} for a table with dated balances between the years."""
    pos = []
    for i, (_, _, label) in enumerate(rows):
        m = BALANCE.match(label) or ONLY_DATE.match(label)
        d = _parse(m.group(1)) if m else None
        if d:
            pos.append((i, d))
    if not pos:
        return {}
    plain = [_plain(x[2]) for x in rows]
    count = Counter(p for p in plain if p)
    if len(pos) == 1 and sum(1 for n in count.values() if n > 1) < 2:
        return {}
    # a balance line without its date between the dated ones: the blocks cannot be told apart by dates alone
    undated = [i for i, (_, _, x) in enumerate(rows) if ANY_BALANCE.match(x) and not DATE.search(x)]
    if any(pos[0][0] < i < pos[-1][0] for i in undated) or (undated and len(pos) == 1):
        return {}
    marks = {}
    first, d0 = pos[0]
    if first > 0:
        repeated = sum(1 for p in {x for x in plain[:first] if x} if count[p] > 1)
        if repeated >= 2 or (rows[0][2] == "" and repeated):
            marks[1 if rows[0][2] == "" and first > 1 else 0] = _heading(d0)
    for (a, da), (b, db) in zip(pos, pos[1:]):
        if b - a < 2:
            continue
        gap = (db - da).days
        if 340 <= gap <= 390:
            marks[a + 1] = _heading(db)
        elif 0 <= gap <= 14:
            marks[a + 1] = f"{MARK} opening adjustments at {long(db)}, not a year's activity {MARK}"
        elif gap > 14:
            marks[a + 1] = f"{MARK} from {long(da)} to {long(db)}, not a normal fiscal year {MARK}"
        else:
            marks[a + 1] = f"{MARK} the table starts again, with an earlier date below {MARK}"
    last, dn = pos[-1]
    after = {p for p in plain[last + 1:] if p}
    year = Y.fiscal_label(dn) + 1
    if after and (filing_year is None or year <= filing_year) and \
            sum(1 for p in after if p in set(plain[:last])) >= 2:
        marks[last + 1] = f"{MARK} FISCAL YEAR {year} (the year after the balance at {long(dn)}) {MARK}"
    return marks


def _by_labels(rows, filing_year, rx, year_blocks):
    """Headings for blocks that start with a dated row label ("Year ended ...", "June 30, 2019 Money market ...")."""
    pos = []
    for i, (_, _, label) in enumerate(rows):
        m = rx.match(label)
        d = _parse(m.group(1)) if m else None
        if d:
            pos.append((i, d))
    if not pos or (not year_blocks and len({d for _, d in pos}) < 2):
        return {}

    def head(d, extra=""):
        return _heading(d, extra) if year_blocks else \
            f"{MARK} AT {long(d)} (fiscal year {Y.fiscal_label(d)}){extra} {MARK}"
    marks, last = {}, None
    for i, d in pos:
        if d != last:
            marks[i] = head(d)
            last = d
    first, d1 = pos[0]
    if first > 0:
        plain = [_plain(x[2]) for x in rows]
        later = {p for p in plain[first:] if p}
        if sum(1 for p in plain[:first] if p in later) >= min(2, first):
            dates = [d for _, d in pos]
            step = next((1 if b > a else -1 for a, b in zip(dates, dates[1:]) if a != b), None) if year_blocks else None
            if step is None and filing_year is not None and Y.fiscal_label(d1) == filing_year - 1:
                step = -1
            if step:
                d0 = _year_later(d1, -step)
                if filing_year is None or Y.fiscal_label(d0) <= filing_year:
                    marks[0] = head(d0, ", heading lost in the PDF, inferred from the order of the dates")
    return marks


def income_year(values, net_income, years=None):
    """The fiscal year whose SEC-checked net income stands among a row's amounts, or None (or if two years fit)."""
    hit = set()
    for raw in re.findall(r"\d[\d,]*(?:\.\d+)?", values or ""):
        x = float(raw.replace(",", ""))
        if len(raw.replace(",", "").replace(".", "").lstrip("0")) < 3 or (1990 <= x <= 2100 and "," not in raw):
            continue
        dec = len(raw.split(".")[1]) if "." in raw else 0
        for y, v in (net_income or {}).items():
            if v and (years is None or y in years) and any(
                    abs(x * s - abs(v)) <= max(0.51 * s * 10 ** -dec, 0.0002 * abs(v)) for s in (1.0, 1e3, 1e6)):
                hit.add(y)
    return hit.pop() if len(hit) == 1 else None


def _by_income(rows, lines, filing_year, net_income):
    """Headings from net income, for a table whose balance lines carry no usable year."""
    if not net_income:
        return {}
    edge = [i for i, (_, b, label) in enumerate(rows)
            if ANY_BALANCE.match(label) or BALANCE.match(label) or ONLY_DATE.match(label)
            or (label == "" and len(re.findall(r"\d", _values(lines[b]))) >= 4)]
    income = [i for i, (_, _, label) in enumerate(rows) if NET_INCOME.match(label)]
    if not edge or not income:
        return {}
    years = range(filing_year - 3, filing_year + 1) if filing_year else None
    marks, found = {}, []
    for i in income:
        y = income_year(_values(lines[rows[i][1]]), net_income, years)
        start = max((e for e in edge if e < i), default=-1) + 1
        if y and start not in marks:
            found.append(y)
            marks[start] = f"{MARK} FISCAL YEAR {y} (found by its net income, which matches the SEC data) {MARK}"
    return marks if found == sorted(set(found)) else {}


def _contradicted(marks, rows, lines, filing_year, net_income):
    """A dated heading whose block holds the SEC net income of ANOTHER recent year is wrong (Starbucks 2022, United
    Airlines 2018: a balance line lost in the PDF moved every block by a year). Only years a 10-K can show count:
    Church & Dwight earned the same amount in 2014 and in 2022, and a 2016 filing cannot hold the latter."""
    if not net_income or not filing_year:
        return False
    starts = sorted(marks)
    for a, b in zip(starts, starts[1:] + [len(rows)]):
        m = re.search(r"\(fiscal year (\d{4})\)|FISCAL YEAR (\d{4})", marks[a])
        row = next((r for r in rows[a:b] if NET_INCOME.match(r[2])), None)
        if m and row:
            y = income_year(_values(lines[row[1]]), net_income, range(filing_year - 4, filing_year + 1))
            if y and y != int(m.group(1) or m.group(2)):
                return True
    return False


def _mark_table(lines, filing_year, net_income):
    rows = rows_of(lines)
    if len(rows) < 3 or (lines[0].startswith("Columns:")
                         and sum(bool(PLAIN_YEAR.match(c)) for c in columns_of(lines[0])) >= 2):
        return lines
    marks = _by_labels(rows, filing_year, PERIOD, True) or _by_balances(rows, filing_year)
    if marks and _contradicted(marks, rows, lines, filing_year, net_income):
        marks = {}
    marks = marks or _by_income(rows, lines, filing_year, net_income) or _by_labels(rows, filing_year, AS_OF, False)
    at = {rows[i][0]: h for i, h in marks.items() if i < len(rows)}
    out = []
    for i, line in enumerate(lines):
        if i in at:
            out.append(at[i])
        out.append(line)
    return out


# ---------- column names ----------

def _swallowed_row(lines):
    """"Columns: United States 6,551, International 15,248, 21,799 Total" -> the names, and the numbers as a first
    row. Only when at least two columns, and more than half of them, hold an amount."""
    if not lines or not lines[0].startswith("Columns:"):
        return lines
    cols, names, values = columns_of(lines[0]), [], []
    for c in cols:
        n = re.search(r"(?<![\w.,])(" + AMOUNT + r")(?![\w,])", DATE.sub("", c))
        name = " ".join(c.replace(n.group(1), " ", 1).split()) if n else c
        names.append(name.strip(" $"))
        values.append(n.group(1).strip() if n else None)
    hit = sum(v is not None for v in values)
    if hit < 2 or hit * 2 <= len(cols) or any(not n for n in names) or len(set(names)) != len(names):
        return lines
    body = [_rename(x, dict(zip(cols, names))) for x in lines[1:]]
    row = f"{_lost_label(body)} -- " + ", ".join(f"{n}: {v}" for n, v in zip(names, values) if v is not None)
    return ["Columns: " + ", ".join(names), row] + body


def _rename(line, names):
    if " -- " not in " " + line:
        return line
    label, rest = (" " + line).split(" -- ", 1)
    rx = re.compile(r"(^|, )(" + "|".join(re.escape(c) for c in sorted(names, key=len, reverse=True)) + r"): ")
    return f"{label.strip()} -- " + rx.sub(lambda m: f"{m.group(1)}{names[m.group(2)]}: ", rest)


def _lost_label(body):
    """The swallowed row's label, from the next block of the table when both blocks list the same lines."""
    labels = [x[2] for x in rows_of(body)]
    for i, lab in enumerate(labels):
        if i and PERIOD.match(lab):
            block = [_plain(x) for x in labels[:i]]
            if [_plain(x) for x in labels[i:i + 1 + len(block)]][1:] == block:
                return PERIOD.sub("", lab).strip() + " (row label lost in the PDF, taken from the next block)"
            break
    return "(first row of the table; its label was lost in the PDF)"


def _second_header(lines):
    """Rows of words only under year columns ("2023: Current, 2022: Deferred, 2021: Total") are a new header: the
    rows below are not years. The names must differ from each other; "Total, Total, Total" only adds to the years."""
    if not lines or not lines[0].startswith("Columns:"):
        return lines
    cols = columns_of(lines[0])
    if len(cols) < 2 or not all(PLAIN_YEAR.match(c) for c in cols):
        return lines
    rx = re.compile(r"(?:^|, )(" + "|".join(re.escape(c) for c in sorted(cols, key=len, reverse=True)) + r"): ")
    out, i = [lines[0]], 1
    while i < len(lines):
        names, j = {}, i
        while j < len(lines) and " -- " in " " + lines[j]:
            parts = rx.split(_values(lines[j]))
            cells = {c: v.strip(" ,") for c, v in zip(parts[1::2], parts[2::2])}
            if not cells or not all(WORDS_ONLY.match(v) for v in cells.values()):
                break
            for c, v in cells.items():
                names[c] = (names.get(c, "") + " " + v).strip()
            j += 1
        if len(names) >= 2 and len(set(names.values())) == len(names) and j < len(lines):
            full = {c: names.get(c, c) for c in cols}
            rest = [_rename(x, full) for x in lines[j:]]
            return out + ["Columns: " + ", ".join(full[c] for c in cols)] + rest
        out.append(lines[i])
        i += 1
    return lines


# ---------- the passage ----------

def _tables(lines):
    """The passage cut before each "Columns:" line; the first piece is the text before the first table."""
    cuts = [i for i, x in enumerate(lines) if x.startswith("Columns:")]
    return [lines[:cuts[0]]] + [lines[a:b] for a, b in zip(cuts, cuts[1:] + [len(lines)])] if cuts else [lines]


def readable(text, filing_year=None, net_income=None):
    """A table passage ready for a prompt. net_income: {fiscal year: SEC-checked net income in USD} of the company,
    used only where the table lost its dates. An odd table is returned as it was."""
    if not text or "Columns:" not in text or MARK in text:
        return text or ""
    try:
        first, *tables = _tables(text.split("\n"))
        fixed = []
        for t in tables:
            fixed += _second_header(_swallowed_row(t))
        out = list(first)
        for t in _tables(fixed)[1:]:
            out += _mark_table(t, filing_year, net_income)
        return "\n".join(out)
    except (ValueError, IndexError, AttributeError, KeyError):
        return text


def blocks(text):
    """[(fiscal year, how, [row lines])] of a marked passage; how = "dates" or "net income"."""
    out = []
    for line in (text or "").split("\n"):
        if line.startswith(MARK):
            m = re.search(r"(?:YEAR ENDED .*\(fiscal year|FISCAL YEAR) (\d{4})", line)
            out.append((int(m.group(1)) if m else None, "net income" if "by its net income" in line else "dates", []))
        elif line.startswith("Columns:"):
            out.append((None, "", []))
        elif out:
            out[-1][2].append(line)
    return [b for b in out if b[0]]
