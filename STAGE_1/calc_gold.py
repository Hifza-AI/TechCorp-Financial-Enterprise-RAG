"""
calc_gold.py - gold answers for the calculation test set (STAGE_1/eval/calc_questions.csv), from SEC XBRL.

Independent of the answer layer: it reads the raw `xbrl_facts` table in facts.db and uses only the filing
selection of validate_xbrl.py (the 10-K whose current period is that fiscal year, with each company's own
fiscal-year rule). Every input is printed with its XBRL concept and filing, so each gold value can be checked by
hand against the PDF.

    python STAGE_1/calc_gold.py                  # prints every input and result, writes eval/calc_gold.csv

Rules (fixed in eval/CALC_SET.md before the first run):
  - each year's figure comes from that year's own 10-K (as originally reported);
  - an "average" balance is the mean of the opening and closing balance in that 10-K's balance sheet.
"""
import argparse
import csv
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from validate_xbrl import CONCEPTS, accession_map, d, load_offsets, pick_accn   # noqa: E402

GOLD_CONCEPTS = {
    **CONCEPTS,
    "cost_of_revenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"],
    "inventory": ["InventoryNet", "InventoryFinishedGoodsNetOfReserves", "InventoryFinishedGoods"],  # Nike
    "receivables": ["AccountsReceivableNetCurrent", "ReceivablesNetCurrent"],
    "payables": ["AccountsPayableCurrent", "AccountsPayableTradeCurrent"],
    "current_assets": ["AssetsCurrent"],
    "current_liabilities": ["LiabilitiesCurrent"],
    "depreciation": ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization",
                     "DepreciationAmortizationAndAccretionNet", "Depreciation"],   # Union Pacific: Depreciation
}
BALANCE = {"total_assets", "total_liabilities", "equity", "cash", "inventory", "receivables", "payables",
           "current_assets", "current_liabilities"}


class Facts:
    def __init__(self, db):
        self.con = sqlite3.connect(db)
        self.acc = accession_map(self.con)
        self.off = load_offsets(self.con)
        self.names = [r[0] for r in self.con.execute("SELECT DISTINCT company FROM xbrl_facts")]
        self.log = []

    def company(self, name):
        key = name.lower().replace("-", " ").split()[0]
        hits = [c for c in self.names if c.lower().replace("-", " ").replace("_", " ").startswith(key)]
        if len(hits) != 1:
            raise SystemExit(f"Company '{name}': {hits or 'not found'} in xbrl_facts")
        return hits[0]

    def _values(self, comp, accn, metric):
        cs = GOLD_CONCEPTS[metric]
        rows = self.con.execute(
            f"SELECT concept, value, start, end FROM xbrl_facts WHERE company=? AND accn=? AND unit='USD' "
            f"AND concept IN ({','.join('?' * len(cs))})", (comp, accn, *cs)).fetchall()
        out = []
        for concept, value, start, end in rows:
            e = d(end)
            if not e:
                continue
            if metric in BALANCE:
                if start:
                    continue
            else:
                s = d(start)
                if not s or not (300 <= (e - s).days <= 380):
                    continue
            out.append((cs.index(concept), -e.toordinal(), concept, value, e))
        return sorted(out)

    def get(self, name, fy, metric, opening=False):
        """Value for the fiscal year from its own 10-K; opening=True -> the prior year-end in the same filing."""
        comp = self.company(name)
        a = pick_accn(self.acc.get(comp, []), fy, self.off.get(comp, 0))
        if not a:
            raise SystemExit(f"{comp} FY{fy}: no 10-K in the SEC data")
        accn, end = a[0], a[3]
        vals = self._values(comp, accn, metric)
        if opening:
            vals = [v for v in vals if 330 <= (end - v[4]).days <= 400]
        else:
            vals = [v for v in vals if abs((end - v[4]).days) <= 7]
        if not vals:
            raise SystemExit(f"{comp} FY{fy} {metric}{' (opening)' if opening else ''}: no value in {accn}")
        _, _, concept, value, e = vals[0]
        self.log.append(f"    {comp} FY{fy} {metric}{' opening' if opening else ''} = {value:,.0f} "
                        f"({concept}, period end {e}, filing {accn})")
        return value

    def avg(self, name, fy, metric):
        return (self.get(name, fy, metric) + self.get(name, fy, metric, opening=True)) / 2


def usd(v):
    a = abs(v)
    s = f"${a / 1e9:,.2f} billion" if a >= 1e9 else f"${a / 1e6:,.1f} million"
    return ("-" if v < 0 else "") + s


def pct(x):
    return f"{100 * x:.1f}%"


def gold(f):
    """Each question's result, by the formula in its notes column."""
    g, avg = f.get, f.avg

    def fcf(c, y):
        return g(c, y, "operating_cash_flow") - abs(g(c, y, "capex"))

    def turnover(c, y):
        return g(c, y, "cost_of_revenue") / avg(c, y, "inventory")

    def op_margin(c, y):
        return g(c, y, "operating_income") / g(c, y, "revenue")

    return {
        "C01": lambda: usd(g("Graco", 2022, "current_assets") - g("Graco", 2022, "current_liabilities")),
        "C02": lambda: f"{g('Kimberly', 2023, 'current_assets') / g('Kimberly', 2023, 'current_liabilities'):.2f}",
        "C03": lambda: f"{(g('Nordson', 2021, 'current_assets') - g('Nordson', 2021, 'inventory'))
                          / g('Nordson', 2021, 'current_liabilities'):.2f}",
        "C04": lambda: f"{turnover('Pentair', 2022):.2f}",
        "C05": lambda: f"{365 * avg('Donaldson', 2024, 'payables') / g('Donaldson', 2024, 'cost_of_revenue'):.1f} days",
        "C06": lambda: pct((g("Xylem", 2023, "operating_income") + g("Xylem", 2023, "depreciation"))
                           / g("Xylem", 2023, "revenue")),
        "C07": lambda: usd(g("Union", 2021, "operating_income") + g("Union", 2021, "depreciation")),
        "C08": lambda: pct(fcf("Intuit", 2024) / g("Intuit", 2024, "net_income")),
        "C09": lambda: pct(abs(g("Southwest", 2023, "capex")) / g("Southwest", 2023, "revenue")),
        "C10": lambda: usd(sum(g("Emerson", y, "revenue") for y in (2022, 2023, 2024)) / 3),
        "C11": lambda: pct((g("Starbucks", 2023, "revenue") / g("Starbucks", 2019, "revenue")) ** (1 / 4) - 1),
        "C12": lambda: pct(sum(op_margin("Parker", y) for y in (2022, 2023, 2024)) / 3),
        "C13": lambda: pct((g("Caterpillar", 2023, "revenue") - g("Caterpillar", 2023, "cost_of_revenue"))
                           / g("Caterpillar", 2023, "revenue")),
        "C14": lambda: usd(g("Ametek", 2023, "current_assets") - g("Ametek", 2023, "current_liabilities")),
        "C15": lambda: f"{g('Woodward', 2023, 'current_assets') / g('Woodward', 2023, 'current_liabilities'):.2f}",
        "C16": lambda: f"Graco {turnover('Graco', 2023):.2f} | Nordson {turnover('Nordson', 2023):.2f}",
        "C17": lambda: f"eBay {usd(fcf('eBay', 2022))} | Intel {usd(fcf('Intel', 2022))}",
        "C18": lambda: f"{100 * (op_margin('Northrop', 2023) - op_margin('Northrop', 2022)):+.1f} percentage points "
                       f"({pct(op_margin('Northrop', 2022))} -> {pct(op_margin('Northrop', 2023))})",
        "C19": lambda: f"{365 * avg('Franklin', 2023, 'receivables') / g('Franklin', 2023, 'revenue'):.1f} days",
        "C20": lambda: pct((g("Chipotle", 2024, "revenue") / g("Chipotle", 2020, "revenue")) ** (1 / 4) - 1),
    }


NOTES = {
    "C10": "FY2022 as originally reported includes Climate Technologies, later a discontinued operation; "
           "later 10-Ks show a smaller restated FY2022",
}


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", default="STAGE_1/facts.db")
    ap.add_argument("--out", default="STAGE_1/eval/calc_gold.csv")
    a = ap.parse_args()
    f = Facts(a.db)
    rows = []
    for qid, fn in gold(f).items():
        f.log = []
        try:
            res = fn()
        except SystemExit as e:
            res = f"NOT COMPUTED: {e}"
        print(f"{qid}  {res}")
        print("\n".join(dict.fromkeys(f.log)))
        if qid in NOTES:
            print(f"    note: {NOTES[qid]}")
        rows.append({"id": qid, "gold": res, "inputs": " ; ".join(x.strip() for x in dict.fromkeys(f.log)),
                     "note": NOTES.get(qid, "")})
    with open(a.out, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["id", "gold", "inputs", "note"])
        w.writeheader()
        w.writerows(rows)
    print(f"\nWritten: {a.out}")


if __name__ == "__main__":
    main()
