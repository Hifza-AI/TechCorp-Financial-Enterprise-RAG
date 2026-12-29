"""
answer_math.py  -  the arithmetic a model writes in an answer, recomputed in Python and corrected when it is wrong.

Hand-written question M026 (29 Dec 2026): "the quarterly dividends were $1.38, $1.38, $1.38 and $1.52, which sum to
$6.08" -- they sum to $5.66, the right answer. The figures came from the filing; only the sum was the model's own.

Two forms are checked, nothing else is touched:
  a sum in words     "$1.38, $1.38, $1.38 and $1.52, which sum to $6.08"
  a written formula  "(46,710 - 44,538) / 44,538 = 4.9%", "4 x $0.445 = $1.78", "four quarters of $0.445 = $1.78"
A result is left alone when it is right within its own rounding, when the formula mixes units (million with
billion), or when it cannot be read as plain arithmetic.
"""
import ast
import re

NUM = r"\$?\s?\d[\d,]*(?:\.\d+)?"
LIST_SUM = re.compile(
    r"((?:" + NUM + r"\s*(?:,\s*and\s+|,\s*|\s+and\s+|\s*\+\s*))+" + NUM + r")"
    r"(\s*,?\s*(?:which|that|and)?\s*(?:together\s+)?(?:sums?(?: up)? to|adds? up to|total(?:s|ling|ing)?|sum\s*=)\s*(?:about |approximately )?\**\s*)"
    r"(\$?\s?)(\d[\d,]*(?:\.\d+)?)", re.I)
TIMES = r"\b(two|three|four)\s+(?:equal\s+)?(?:quarters?|quarterly dividends?|payments?)\s+of\b"
FORMULA = re.compile(r"((?:" + TIMES.replace("(two", "(?:two") + r"\s*)?[-−(\[]*\$?\s?\(?\d[^=≈\n|;:]{2,160}?)[ \t]*(=|≈)[ \t]*(\**[ \t]*[-−+]?\$?[ \t]?)(\d[\d,]*(?:\.\d+)?)(\s*%)?")
WORDS = {"two": 2, "three": 3, "four": 4}
UNIT = re.compile(r"\b(thousand|million|billion|bn|m|k)\b", re.I)


def _num(s):
    return float(re.sub(r"[^\d.]", "", s))


def _dec(raw):
    return len(raw.split(".")[1]) if "." in raw else 0


def _show(value, raw):
    """value in the form of raw: same decimals, thousands separators if it had them."""
    text = f"{abs(value):,.{_dec(raw)}f}"
    return text if "," in raw or abs(value) < 1000 else text.replace(",", "")


def _evaluate(expr):
    """A plain arithmetic expression -> number, else None. Only digits, + - * / and brackets are accepted."""
    t = expr.replace("−", "-").replace("–", "-").replace("×", "*").replace("÷", "/").replace("$", "")
    t = re.sub(TIMES, lambda m: f"{WORDS[m.group(1).lower()]} *", t, flags=re.I)
    t = re.sub(r"(?<=[\d)\s])x(?=[\s(\d])", "*", t)
    units = {u.lower() for u in UNIT.findall(t)}
    if len(units) > 1:
        return None
    t = UNIT.sub("", t).replace(",", "").replace("[", "(").replace("]", ")")
    if not re.fullmatch(r"[\d.\s+\-*/()]+", t) or not re.search(r"\d\s*\)*\s*[+\-*/]\s*[-(]*\s*\d", t):
        return None
    t = t.strip()
    if t.count("(") != t.count(")"):
        t = t.lstrip("(") if t.count("(") > t.count(")") else t
        if t.count("(") != t.count(")"):
            return None
    try:
        tree = ast.parse(t, mode="eval")
        ok = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.USub,
              ast.UAdd)
        if not all(isinstance(n, ok) for n in ast.walk(tree)):
            return None
        return float(eval(compile(tree, "formula", "eval"), {"__builtins__": {}}))     # noqa: S307  (checked above)
    except (SyntaxError, ValueError, ZeroDivisionError, TypeError, OverflowError):
        return None


def check(text):
    """(text with wrong results corrected, ["6.08 -> 5.66", ...])"""
    fixes, swaps = [], []

    def in_words(m):
        items, said = [_num(x) for x in re.findall(NUM, m.group(1))], m.group(4)
        total = sum(items)
        if len(items) < 2 or abs(total - _num(said)) <= 0.51 * 10 ** -_dec(said) + 1e-9 * total:
            return m.group(0)
        if any(1990 <= x <= 2100 for x in items) or total <= 0:
            return m.group(0)
        new = _show(total, said)
        fixes.append(f"{said} -> {new}")
        swaps.append((m.group(3).strip() + said, m.group(3).strip() + new))
        return m.group(1) + m.group(2) + m.group(3) + new

    def formula(m):
        value, said = _evaluate(m.group(1)), m.group(4)
        if value is None:
            return m.group(0)
        got, step = _num(said), 10 ** -_dec(said)
        want = [abs(value) * 100] if m.group(5) else [abs(value), abs(value) * 100]
        if m.group(5) and re.search(r"(?:\*|×|x)\s*100\b", m.group(1)):
            want = [abs(value)]
        slack = 0.51 * step if m.group(2) == "=" else 1.01 * step
        if any(abs(w - got) <= slack + 0.0006 * w for w in want):          # inputs are rounded too
            return m.group(0)
        if not m.group(5) and any(got and abs(w * s - got) <= 0.006 * got for w in want for s in (1e3, 1e-3, 1e6, 1e-6)):
            return m.group(0)                                                 # the same figure in another unit
        new = _show(want[0], said)
        fixes.append(f"{said}{(m.group(5) or '').strip()} -> {new}{(m.group(5) or '').strip()}")
        swaps.append(((m.group(3).strip(" *+-−") + said, m.group(3).strip(" *+-−") + new)))
        return m.group(0)[:m.start(4) - m.start(0)] + new + (m.group(5) or "")

    out = FORMULA.sub(formula, LIST_SUM.sub(in_words, text or ""))
    for old, new in swaps:                      # the same wrong figure in the headline
        out = re.sub(r"(?<![\d.,])" + re.escape(old) + r"(?![\d]|[.,]\d)", lambda _: new, out)
    return out, fixes
