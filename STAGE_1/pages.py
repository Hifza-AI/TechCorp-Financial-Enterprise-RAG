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


@lru_cache(maxsize=256)
def render(pdf_path, page_no, terms=(), width=900):
    """(PNG bytes, highlight centre as (y, x) fractions of the page, or None) for page `page_no` (1-based),
    with the row holding the first matching term lightly marked and the term itself strongly marked.
    None if the page does not exist."""
    with fitz.open(pdf_path) as doc:
        if not 1 <= page_no <= doc.page_count:
            return None
        page = doc[page_no - 1]
        rects = find_rects(page, list(terms))
        ypos = None
        if rects:
            row = row_rect(page, rects[0])
            page.draw_rect(fitz.Rect(row.x0 - 4, row.y0 - 2, row.x1 + 4, row.y1 + 2), color=None, fill=HIGHLIGHT,
                           fill_opacity=0.28, overlay=True)
            for r in rects[:3]:
                page.draw_rect(fitz.Rect(r.x0 - 2, r.y0 - 1.5, r.x1 + 2, r.y1 + 1.5), color=(0.85, 0.55, 0.0),
                               fill=HIGHLIGHT, fill_opacity=0.5, width=0.8, overlay=True)
            ypos = (round(((rects[0].y0 + rects[0].y1) / 2) / page.rect.height, 4),
                    round(((rects[0].x0 + rects[0].x1) / 2) / page.rect.width, 4))
        zoom = max(0.2, min(width, MAX_WIDTH) / page.rect.width)
        return page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False).tobytes("png"), ypos


def render_png(pdf_path, page_no, terms=(), width=900):
    out = render(pdf_path, page_no, terms, width)
    return out[0] if out else None