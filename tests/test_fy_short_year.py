"""Two-digit fiscal years ("FY22") are read as years (FinanceBench AMD questions)."""
import pytest

pytest.importorskip("faiss", exc_type=ImportError)
from retriever import Retriever


def years(q):
    return ({int(y) for y in Retriever.YEAR_PATTERN.findall(q)}
            | {2000 + int(y) for y in Retriever.FY_SHORT.findall(q)})


@pytest.mark.parametrize("q, want", [
    ("What drove revenue change as of the FY22 for AMD?", {2022}),
    ("From FY21 to FY22, excluding Embedded, which segment grew most?", {2021, 2022}),
    ("How much money did Apple bring in during FY24?", {2024}),
    ("AMD FY'22 revenue", {2022}),
    ("FY2022 revenue for AMD", {2022}),            # four digits: unchanged
    ("What was Nike's net income?", set()),
])
def test_fiscal_years_are_read(q, want):
    assert years(q) == want
