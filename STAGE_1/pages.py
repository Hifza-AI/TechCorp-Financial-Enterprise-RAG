"""
pages.py  -  render a page of a 10-K PDF as an image, with the cited figure or passage highlighted.

Used by the web app's document viewer: GET /page?file=...&page=38&hl=8,099
The PDF is found by its file name (as stored in the chunks and the SQL track), never by a path from the request.
"""
import os
import re
from functools import lru_cache
from pathlib import Path

try:
    import pymupdf as fitz                     # PyMuPDF >= 1.24
except ImportError:                            # pragma: no cover
    import fitz

HERE = Path(__file__).resolve().parent
HIGHLIGHT = (0.99, 0.88, 0.28)                 # yellow marker
MAX_WIDTH = 1400


def _key(name):
    """'Costco_2025_10K.pdf', 'Costco 2025 10K' and the chunk file 'Costco_2025_10K_chunks.json' -> one key."""
    if not name:
        return ""
    stem = re.sub(r"\.(pdf|json)$", "", Path(str(name)).name, flags=re.I)
    stem = re.sub(r"[_ -]?chunks$", "", stem, flags=re.I)
    return re.sub(r"[^a-z0-9]", "", stem.lower())


class PdfLibrary:
    """File name -> PDF path, built once from the PDF folder (PDF_DIR, default STAGE_1/data/pdfs)."""

    def __init__(self, pdf_dir=None):
        self.dir = Path(pdf_dir or os.environ.get("PDF_DIR") or HERE / "data" / "pdfs")
        self._index = None

    @property
    def index(self):
        if self._index is None:
            self._index = {_key(p.name): p for p in self.dir.rglob("*.pdf")} if self.dir.is_dir() else {}
        return self._index

    def path(self, file_name):
        return self.index.get(_key(file_name))

    def find(self, company, year):
        """The PDF of one company's 10-K for one year, by file name: 'NORDSON_2016_10K.pdf', 'Graco inc_2025_10K.pdf'.
        The company part may be longer than the index name ('Graco' -> 'Graco inc'), so the best match is the
        shortest name that starts with the company and contains the year."""
        comp = _key(company)
        try:
            year = int(year)
        except (TypeError, ValueError):
            return None
        if not comp:
            return None
        hits = [(len(k), p) for k, p in self.index.items()
                if k.startswith(comp) and re.search(rf"(?<!\d){year}(?!\d)", p.stem)]
        return min(hits)[1] if hits else None

    def page_count(self, file_name):
        p = self.path(file_name)
        if not p:
            return 0
        with fitz.open(p) as doc:
            return doc.page_count


def snippet_terms(text, n=7):
    """A passage's first few words (enough to find it on the page)."""
    words = re.findall(r"[A-Za-z0-9$%,.()'-]+", text or "")
    return [" ".join(words[:n])] if len(words) >= 3 else []


def find_rects(page, terms):
    """Rectangles of the first term found on the page (terms in priority order)."""
    for t in terms:
        t = (t or "").strip()
        if len(t) < 2:
            continue
        rects = page.search_for(t)
        if rects:
            return rects
    return []


def row_rect(page, rect):
    """The whole line (table row) that holds `rect`: from the first to the last word on the same baseline."""
    words = [fitz.Rect(w[:4]) for w in page.get_text("words")]
    mid = (rect.y0 + rect.y1) / 2
    same = [w for w in words if w.y0 - 1 <= mid <= w.y1 + 1]
    if not same:
        return rect
    return fitz.Rect(min(w.x0 for w in same), min(w.y0 for w in same), max(w.x1 for w in same), max(w.y1 for w in same))


STOP = set("""about after also and are being both company could each from have into its more other over such than
that their them then there these they this those through under were what when which while with will would years year
fiscal provides provided including such during within upon""".split())


def _words(text):
    return {w for w in re.findall(r"[a-z][a-z-]{3,}", str(text).lower()) if w not in STOP}


def sentence_rects(page, context, top=2):
    """Rects (one per printed line) of the `top` sentences on the page that share the most words with `context`
    (what the answer said from this passage). Works on the PDF's own text, so it does not depend on how the
    chunk was cut. Empty when no sentence shares at least three words."""
    want = _words(context)
    if not want:
        return []
    sents, cur = [], []
    for w in page.get_text("words", sort=True):         # x0, y0, x1, y1, word, block, line, word_no
        if cur:
            prev = cur[-1]
            gap = w[1] - prev[3]                          # space between this line and the previous one
            # a paragraph gap ends a sentence; block numbers are not used, since printed 10-Ks often
            # put every line (or every span) in a block of its own
            if gap > 0.8 * (prev[3] - prev[1]) or len(cur) >= 90:
                sents.append(cur); cur = []
        cur.append(w)
        if re.search(r"[.;:]$", w[4]) and not re.fullmatch(r"(?:[A-Z]|[0-9.,]+|Inc|Co|No|U\.S|e\.g|i\.e)\.", w[4]):
            sents.append(cur); cur = []
    if cur:
        sents.append(cur)
    scored = []
    for i, sent in enumerate(sents):
        k = len(_words(" ".join(w[4] for w in sent)) & want)
        if k >= 3:
            scored.append((k / max(len(sent), 6) ** 0.5, i))
    rects = []
    for _, i in sorted(scored, reverse=True)[:top]:
        lines = {}
        for w in sents[i]:
            r = fitz.Rect(w[:4])
            key = (w[5], w[6])
            lines[key] = lines[key] | r if key in lines else r
        rects.append(sorted(lines.values(), key=lambda r: (r.y0, r.x0)))
    return rects


@lru_cache(maxsize=256)
def render(pdf_path, page_no, terms=(), width=900, context=""):
    """(PNG bytes, (y, x) centre of the first highlight as page fractions, or None) for page `page_no` (1-based).
    Every term found on the page is marked (figures cited in the answer, then passage snippets); the row of the
    first one gets a light band. None if the page does not exist."""
    with fitz.open(pdf_path) as doc:
        if not 1 <= page_no <= doc.page_count:
            return None
        page = doc[page_no - 1]
        first, marked = None, 0
        for t in terms:
            t = (t or "").strip()
            if len(t) < 2:
                continue
            hits = page.search_for(t)
            if len(t) <= 4 and t.isalpha():
                # short names (DAT, MHA, SHP): exact case and a whole word, so "DAT" never marks "data"
                words = {w[4].strip(".,;:()") for w in page.get_text("words")}
                hits = [r for r in hits if t in words and t in page.get_textbox(r + (-1, -1, 1, 1))]
            for r in hits[:3]:
                if first is None:
                    first = r
                    row = row_rect(page, r)
                    page.draw_rect(fitz.Rect(row.x0 - 4, row.y0 - 2, row.x1 + 4, row.y1 + 2), color=None,
                                   fill=HIGHLIGHT, fill_opacity=0.28, overlay=True)
                page.draw_rect(fitz.Rect(r.x0 - 2, r.y0 - 1.5, r.x1 + 2, r.y1 + 1.5), color=(0.85, 0.55, 0.0),
                               fill=HIGHLIGHT, fill_opacity=0.5, width=0.8, overlay=True)
                marked += 1
            if marked >= 8:
                break
        if context:
            # also mark the sentences the answer drew on (whole sentences, not just the names in them)
            for sentence in sentence_rects(page, context):
                for r in sentence:
                    if first is None:
                        first = r
                    page.draw_rect(fitz.Rect(r.x0 - 1.5, r.y0 - 1, r.x1 + 1.5, r.y1 + 1), color=None,
                                   fill=HIGHLIGHT, fill_opacity=0.45, overlay=True)
        ypos = None
        if first is not None:
            ypos = (round(((first.y0 + first.y1) / 2) / page.rect.height, 4),
                    round(((first.x0 + first.x1) / 2) / page.rect.width, 4))
        zoom = max(0.2, min(width, MAX_WIDTH) / page.rect.width)
        return page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False).tobytes("png"), ypos


def render_png(pdf_path, page_no, terms=(), width=900):
    out = render(pdf_path, page_no, terms, width)
    return out[0] if out else None
