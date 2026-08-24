"""Generate a synthetic bank export and internal ledger with known,
deliberately injected discrepancies.

The ledger starts as a copy of the bank file, then eight specific problems are
introduced. tests/ assert that reconcile.py finds exactly those eight and
invents nothing extra.

No real account data is used anywhere in this project.
"""
import csv
import random
from datetime import date, timedelta
from decimal import Decimal

random.seed(11)

VENDORS = [
    "STRIPE PAYOUT", "AWS EMEA", "WHOLEFDS MKT 10238", "UBER TRIP 8821",
    "GITHUB INC", "VERIZON WIRELESS PMT", "SQ *BLUE BOTTLE", "DELTA AIR 006",
    "ADOBE INC", "PAYROLL RUN", "OFFICEMAX 4417", "CLOUDFLARE INC",
]

INJECTED = {
    "missing in ledger": 2,
    "missing in bank": 1,
    "amount mismatch": 2,
    "duplicate": 1,
}
DATE_SHIFTS = 2          # settlement lag: must NOT be reported as a problem


def build_bank(n: int = 48) -> list[dict]:
    rows, day = [], date(2026, 6, 1)
    for _ in range(n):
        day += timedelta(days=random.randint(0, 2))
        desc = random.choice(VENDORS)
        if "PAYOUT" in desc or "PAYROLL" in desc:
            amt = Decimal(random.randint(90000, 480000)) / 100
        else:
            amt = -Decimal(random.randint(800, 74000)) / 100
        rows.append({"date": day.isoformat(), "description": desc,
                     "amount": f"{amt:.2f}"})
    return rows


def build_ledger(bank: list[dict]) -> list[dict]:
    ledger = [dict(r) for r in bank]
    pool = [i for i in range(len(ledger))]
    random.shuffle(pool)

    # 2 rows the bookkeeper never entered
    for i in sorted(pool[:2], reverse=True):
        del ledger[i]
    pool = pool[2:]

    # 2 typo'd amounts (transposed digits)
    for i in pool[:2]:
        digits = ledger[i]["amount"].replace("-", "").replace(".", "")
        if len(digits) > 3:
            swapped = digits[:-3] + digits[-2] + digits[-3] + digits[-1]
            sign = "-" if ledger[i]["amount"].startswith("-") else ""
            ledger[i]["amount"] = f"{sign}{swapped[:-2]}.{swapped[-2:]}"
    pool = pool[2:]

    # 2 rows posted a day or two late — legitimate, must not be flagged
    for i in pool[:DATE_SHIFTS]:
        d = date.fromisoformat(ledger[i]["date"]) + timedelta(days=2)
        ledger[i]["date"] = d.isoformat()
    pool = pool[DATE_SHIFTS:]

    # 1 row entered twice
    ledger.append(dict(ledger[pool[0]]))

    # 1 ledger-only row the bank never saw
    ledger.append({"date": "2026-06-19", "description": "PETTY CASH ADJ",
                   "amount": "-42.00"})

    ledger.sort(key=lambda r: r["date"])
    return ledger


def write(path: str, rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["date", "description", "amount"])
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {path} ({len(rows)} rows)")


if __name__ == "__main__":
    bank = build_bank()
    ledger = build_ledger(bank)
    write("bank.csv", bank)
    write("ledger.csv", ledger)
    print("injected:", ", ".join(f"{k} x{v}" for k, v in INJECTED.items()),
          f"| date shifts x{DATE_SHIFTS} (should NOT be flagged)")
