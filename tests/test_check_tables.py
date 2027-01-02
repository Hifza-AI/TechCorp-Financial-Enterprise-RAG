"""Tables that lost the names of their parts are counted."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "STAGE_1"))
import check_tables as T  # noqa: E402


def test_count():
    row = lambda text, sec="Segments": json.dumps({"file": "f", "company": "Amazon", "year": 2022, "section_path": sec, "page_numbers": [84], "text": text})
    bad, good = "Net sales -- 2022: 5\nNet sales -- 2022: 7", "Net sales -- 2022: 5\nCosts -- 2022: 7"
    tables, n, segments = T.count([row(bad), row(bad), row(good), row("words"), row(bad, "Leases")])
    assert (tables, n, len(segments)) == (3, 2, 1) and segments[0]["pages"] == [84]
