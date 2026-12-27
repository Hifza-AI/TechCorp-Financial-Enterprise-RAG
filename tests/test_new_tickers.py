"""The 60 companies added in v2 are found by their tickers, in capitals only (LOW, UPS, MA are also words)."""
import pytest

pytest.importorskip("faiss", exc_type=ImportError)
from retriever import Retriever, new_company_tickers   # noqa: E402


def fake(names):
    r = Retriever.__new__(Retriever)            # no index needed: only the company detection
    r.known_companies = sorted(names)
    r.features = {"tickers": True}
    r._build_aliases()
    return r


R = None


def setup_module():
    global R
    R = fake(["Lowes", "United Parcel Service", "General Dynamics", "Mastercard", "Walt Disney", "Hershey",
              "Apple", "Fiserv"])


@pytest.mark.parametrize("q, want", [
    ("Which firm audited LOW in 2022?", {"Lowes"}),
    ("Which firm audited UPS in 2018?", {"United Parcel Service"}),
    ("GD net income FY2021", {"General Dynamics"}),
    ("MA cash and equivalents FY2025", {"Mastercard"}),
    ("DIS total assets FY2018", {"Walt Disney"}),
    ("HSY auditor 2018", {"Hershey"}),
    ("FISV revenue 2020", {"Fiserv"}),
    ("FI revenue 2024", {"Fiserv"}),
])
def test_new_tickers_found(q, want):
    assert R._detect_companies(q) == want


@pytest.mark.parametrize("q", ["low cost carriers 2022", "ups and downs of revenue", "a ma in finance"])
def test_lower_case_words_are_not_tickers(q):
    assert R._detect_companies(q) == set()


def test_every_new_company_has_a_ticker():
    assert len({v for v in new_company_tickers().values()}) == 60
