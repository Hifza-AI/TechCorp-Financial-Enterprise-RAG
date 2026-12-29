import random

import pytest

import pick_pages as P

COMPANIES = [(f"Co{i}", f"T{i}", "A" if i % 2 else "B") for i in range(40)]


def fake(**kw):
    return P.pick(companies=COMPANIES, years_of=lambda c: [2019, 2020, 2021],
                  pages_of=lambda c, y: 100, **kw)


def test_counts_and_types():
    kinds = [r["type"] for r in fake()]
    assert len(kinds) == 30
    assert kinds.count("text") == 12 and kinds.count("number") == 12 and kinds.count("compare") == 6


def test_each_company_once_and_blank_questions():
    rows = fake()
    assert len({r["company"] for r in rows}) == 30
    assert all(r["question"] == "" and r["answer"] == "" for r in rows)


def test_no_company_repeats_even_as_peer():
    names = []
    for r in fake():
        names.append(r["company"])
        if r["type"] == "compare":
            names.append(r["notes"].split("vs ")[1].split(" ")[0])
    assert len(names) == len(set(names))


def test_pages_in_body():
    rng = random.Random(1)
    pages = [P.body_page(100, rng) for _ in range(2000)]
    assert min(pages) >= 4 and max(pages) <= 85


def test_same_seed_same_rows_other_seed_differs():
    assert fake(seed=5) == fake(seed=5)
    assert fake(seed=5) != fake(seed=6)


def test_compare_peer_same_sector_and_year():
    sector = {c: s for c, _, s in COMPANIES}
    for r in fake():
        if r["type"] == "compare":
            other = r["notes"].split("vs ")[1].split(" ")[0]
            assert other != r["company"] and sector[other] == sector[r["company"]]
            assert f" {r['year']} " in r["notes"]


def test_too_many_rows():
    with pytest.raises(ValueError):
        P.pick(n_text=50, companies=COMPANIES, years_of=lambda c: [2020], pages_of=lambda c, y: 100)


def test_a_final_set_uses_no_company_of_the_first(tmp_path):
    f = tmp_path / "first.csv"
    f.write_text("id,company,notes\nM001,Co1,A; random page\nM002,Co3,A; vs Best Buy 2018 page 58; seed 2027\n", encoding="utf-8")
    assert P.used_in(f) == {"Co1", "Co3", "Best Buy"}
    left = [c for c in COMPANIES if c[0] not in P.used_in(f)]
    rows = P.pick(companies=left, years_of=lambda c: [2020], pages_of=lambda c, y: 100, prefix="F", seed=2030)
    assert len(rows) == 30 and rows[0]["id"] == "F001" and not {"Co1", "Co3"} & {r["company"] for r in rows}
