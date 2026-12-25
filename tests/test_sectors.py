"""Every company has a sector, user words find the right sector, and the facts.db table answers companies_in."""
import csv
import sqlite3

import sectors as S
import xbrl_db as X


def test_every_ticker_has_a_sector():
    for name, tickers in X.TICKERS.items():
        assert any(S.sector_for_ticker(t) for t in tickers), f"{name} ({tickers}) has no sector"


def test_fifty_companies_in_ten_sectors():
    seen = {}
    for name, tickers in X.TICKERS.items():
        seen[tickers[0]] = S.sector_for_ticker(tickers[0])     # aliases (google/alphabet) share a ticker
    assert len(seen) == 50
    assert len(set(seen.values())) == 10


def test_every_sector_has_aliases():
    assert set(S.ALIASES) == set(S.all_sectors())


def test_find_sectors_from_questions():
    assert S.find_sectors("Top 5 tech companies by revenue growth") == ["Technology"]
    assert S.find_sectors("who is losing money in the transportation sector?") == ["Transportation"]
    assert S.find_sectors("compare airlines and railroads") == ["Transportation"]
    assert S.find_sectors("Retail vs restaurants margins") == ["Retail & E-commerce", "Restaurants"]
    assert S.find_sectors("How is the IT sector doing") == ["Technology"]


def test_find_sectors_ignores_lookalike_words():
    assert S.find_sectors("did it grow in 2024?") == []
    assert S.find_sectors("What was Apple's revenue?") == []
    assert S.find_sectors("Kitchen items") == []                # 'it' inside a word is not 'IT'


def test_load_and_companies_in(tmp_path, monkeypatch):
    path = tmp_path / "sectors.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["company", "ticker", "cik", "sector", "sic", "industry"])
        w.writeheader()
        w.writerow({"company": "Apple", "ticker": "AAPL", "cik": 320193, "sector": "Technology", "sic": "3571",
                    "industry": "Electronic Computers"})
        w.writerow({"company": "Union Pacific", "ticker": "UNP", "cik": 100885, "sector": "Transportation",
                    "sic": "4011", "industry": "Railroads, Line-Haul Operating"})
        w.writerow({"company": "Microsoft", "ticker": "MSFT", "cik": 789019, "sector": "Technology", "sic": "7372",
                    "industry": "Services-Prepackaged Software"})
    monkeypatch.setattr(S, "CSV_PATH", path)
    db = tmp_path / "facts.db"
    sqlite3.connect(db).close()
    S.cmd_load(str(db))
    assert S.companies_in("Technology", str(db)) == ["Apple", "Microsoft"]
    assert S.companies_in("Transportation", str(db)) == ["Union Pacific"]
    assert S.companies_in("Energy", str(db)) == []
