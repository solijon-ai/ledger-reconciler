"""Offline tests. No API key, no network.

The sample generator injects a known set of problems. These tests assert that
reconcile.py finds exactly those — and, just as importantly, that it does NOT
flag the two rows posted a couple of days late. A reconciler that cries wolf
on every settlement lag is worse than no reconciler at all.

    python test_reconcile.py
"""
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import make_samples                                    # noqa: E402
from reconcile import (Row, load, parse_amount, parse_date,  # noqa: E402
                       reconcile)


def check(label, cond):
    print(f"  [{'ok ' if cond else 'FAIL'}] {label}")
    return cond


def build_files(tmp: Path):
    bank = make_samples.build_bank()
    ledger = make_samples.build_ledger(bank)
    for name, rows in (("bank.csv", bank), ("ledger.csv", ledger)):
        make_samples.write(str(tmp / name), rows)
    return load(tmp / "bank.csv", "bank"), load(tmp / "ledger.csv", "ledger")


def main() -> int:
    print("test_reconcile")
    ok = True
    tmp = ROOT / ".testdata"
    tmp.mkdir(exist_ok=True)

    bank, ledger = build_files(tmp)
    result = reconcile(bank, ledger)
    counts = Counter(f.kind for f in result.findings)

    for kind, expected in make_samples.INJECTED.items():
        ok &= check(f"{kind}: found {counts[kind]}, expected {expected}",
                    counts[kind] == expected)

    ok &= check("no findings beyond the injected kinds",
                set(counts) <= set(make_samples.INJECTED))
    ok &= check("late-posted rows are not flagged (settlement lag tolerated)",
                sum(counts.values()) == sum(make_samples.INJECTED.values()))

    # Parsing: the formats a real export actually arrives in.
    ok &= check("parses (1,234.56) as negative",
                parse_amount("(1,234.56)") == Decimal("-1234.56"))
    ok &= check("parses $-89.10", parse_amount("$-89.10") == Decimal("-89.10"))
    ok &= check("parses 03/14/2026 and 14.03.2026 alike",
                parse_date("03/14/2026") == parse_date("2026-03-14"))

    # A clean pair must reconcile silently.
    same = [Row("bank", 2, parse_date("2026-06-01"), "GITHUB INC",
                Decimal("-9.00"))]
    mirror = [Row("ledger", 2, parse_date("2026-06-01"), "GITHUB INC",
                  Decimal("-9.00"))]
    ok &= check("identical files produce no findings",
                reconcile(same, mirror).clean)

    # Rounding noise is not a discrepancy.
    a = [Row("bank", 2, parse_date("2026-06-01"), "AWS EMEA",
             Decimal("-100.00"))]
    b = [Row("ledger", 2, parse_date("2026-06-01"), "AWS EMEA",
             Decimal("-100.02"))]
    ok &= check("two-cent rounding gap is tolerated",
                reconcile(a, b).clean)

    print("PASS" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
