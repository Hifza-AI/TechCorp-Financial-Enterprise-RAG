"""The v2 golden-set writer builds compare / calc / latest / out-of-scope questions from verified figures."""
import csv
import sqlite3

import make_golden_v2 as G


def test_questions_from_verified_figures(tmp_path, monkeypatch):
    db = tmp_path / "facts.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE financials(company, fiscal_year, metric, value, status, pdf_value_text, page)")
    rows = []
    for comp in ("Visa", "Mastercard", "Fiserv"):
        for fy in range(2017, 2026):
            for m in ("revenue", "net_income", "total_assets", "operating_cash_flow", "cash"):
                rows.append((comp, fy, m, 1.0, "sec_verified", f"{fy}{len(comp)}", "50"))
    rows.append(("Visa", 2025, "cash", 1.0, "sec_only", "999", None))       # not verified: never a gold answer
    con.executemany("INSERT INTO financials VALUES (?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()
    monkeypatch.setattr(G, "DB", db)
    monkeypatch.setattr(G, "OUT", tmp_path / "out.csv")
    monkeypatch.setattr(G, "NEW_COMPANIES", [("Visa", "V", "Payments"), ("Mastercard", "MA", "Payments"),
                                            ("Fiserv", "FISV", "Payments")])
    G.main()
    out = list(csv.DictReader(open(tmp_path / "out.csv", encoding="utf-8")))
    types = {r["type"] for r in out}
    assert {"compare", "calc", "latest", "out_of_scope"} <= types
    cmp_ = next(r for r in out if r["type"] == "compare")
    assert "|" in cmp_["company"] and len(cmp_["answer"].split("|")) == 2
    assert all("999" not in r["answer"] for r in out)
    assert G.possessive("Visa") == "Visa's" and G.possessive("McDonalds") == "McDonalds'"
