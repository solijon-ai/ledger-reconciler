"""Match a bank export against an internal ledger and report every difference.

Usage:
    python reconcile.py bank.csv ledger.csv --out report.csv

Exit code is 1 when unresolved discrepancies remain, so this drops into a
nightly job without extra glue.

Both files need the columns: date, description, amount.
Amounts are signed (negative = money out).
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATE_WINDOW_DAYS = 3          # settlement lag tolerated when matching
AMOUNT_TOLERANCE = Decimal("0.05")   # rounding noise, not a real difference


@dataclass
class Row:
    source: str
    line: int
    date: date
    description: str
    amount: Decimal
    matched: bool = False

    @property
    def key(self) -> tuple:
        return (self.date, self.amount)


@dataclass
class Finding:
    kind: str
    detail: str
    bank: Row | None = None
    ledger: Row | None = None


@dataclass
class Result:
    matched: int = 0
    findings: list[Finding] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not self.findings


def parse_amount(raw: str) -> Decimal:
    cleaned = raw.strip().replace(",", "").replace("$", "")
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = "-" + cleaned[1:-1]
    try:
        return Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"cannot read amount: {raw!r}") from exc


def parse_date(raw: str) -> date:
    raw = raw.strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"cannot read date: {raw!r}")


def load(path: Path, source: str) -> list[Row]:
    rows: list[Row] = []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        missing = {"date", "description", "amount"} - set(
            h.strip().lower() for h in (reader.fieldnames or []))
        if missing:
            raise ValueError(f"{path.name} is missing column(s): "
                             f"{', '.join(sorted(missing))}")
        for i, raw in enumerate(reader, start=2):
            norm = {k.strip().lower(): (v or "") for k, v in raw.items()}
            if not norm["date"].strip():
                continue
            rows.append(Row(source=source, line=i,
                            date=parse_date(norm["date"]),
                            description=norm["description"].strip(),
                            amount=parse_amount(norm["amount"])))
    return rows


def find_duplicates(rows: list[Row], result: Result) -> None:
    """Same date, amount and description more than once in one file."""
    seen: dict[tuple, list[Row]] = defaultdict(list)
    for r in rows:
        seen[(r.date, r.amount, r.description.lower())].append(r)
    for group in seen.values():
        if len(group) > 1:
            for dup in group[1:]:
                dup.matched = True      # counted once, not chased as missing
                result.findings.append(Finding(
                    kind="duplicate",
                    detail=f"{dup.source} line {dup.line} repeats "
                           f"line {group[0].line}",
                    **{dup.source: dup}))


def pass_exact(bank: list[Row], ledger: list[Row], result: Result) -> None:
    index: dict[tuple, list[Row]] = defaultdict(list)
    for l in ledger:
        if not l.matched:
            index[l.key].append(l)
    for b in bank:
        if b.matched:
            continue
        bucket = index.get(b.key)
        if bucket:
            partner = bucket.pop(0)
            b.matched = partner.matched = True
            result.matched += 1


def pass_date_window(bank: list[Row], ledger: list[Row],
                     result: Result) -> None:
    """Same amount, date off by a few days — settlement lag, not an error."""
    for b in bank:
        if b.matched:
            continue
        for l in ledger:
            if l.matched or l.amount != b.amount:
                continue
            gap = abs((l.date - b.date).days)
            if gap <= DATE_WINDOW_DAYS:
                b.matched = l.matched = True
                result.matched += 1
                break


def pass_amount_mismatch(bank: list[Row], ledger: list[Row],
                         result: Result) -> None:
    """Same day, close description, different amount — a real discrepancy."""
    for b in bank:
        if b.matched:
            continue
        for l in ledger:
            if l.matched or l.date != b.date:
                continue
            if l.description.lower()[:12] != b.description.lower()[:12]:
                continue
            b.matched = l.matched = True
            delta = l.amount - b.amount
            if delta.copy_abs() <= AMOUNT_TOLERANCE:
                result.matched += 1
            else:
                result.findings.append(Finding(
                    kind="amount mismatch",
                    detail=f"bank {b.amount} vs ledger {l.amount} "
                           f"(off by {delta})",
                    bank=b, ledger=l))
            break


def sweep_unmatched(rows: list[Row], other_name: str,
                    result: Result) -> None:
    for r in rows:
        if r.matched:
            continue
        result.findings.append(Finding(
            kind=f"missing in {other_name}",
            detail=f"{r.date} {r.description} {r.amount}",
            **{r.source: r}))


def reconcile(bank: list[Row], ledger: list[Row]) -> Result:
    result = Result()
    find_duplicates(bank, result)
    find_duplicates(ledger, result)
    pass_exact(bank, ledger, result)
    pass_date_window(bank, ledger, result)
    pass_amount_mismatch(bank, ledger, result)
    sweep_unmatched(bank, "ledger", result)
    sweep_unmatched(ledger, "bank", result)
    result.findings.sort(key=lambda f: (
        (f.bank or f.ledger).date, f.kind))
    return result


def write_report(result: Result, path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["kind", "date", "description", "bank_amount",
                    "ledger_amount", "detail"])
        for f in result.findings:
            row = f.bank or f.ledger
            w.writerow([f.kind, row.date, row.description,
                        f.bank.amount if f.bank else "",
                        f.ledger.amount if f.ledger else "",
                        f.detail])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("bank", type=Path)
    ap.add_argument("ledger", type=Path)
    ap.add_argument("--out", type=Path, default=Path("report.csv"))
    args = ap.parse_args()

    try:
        bank = load(args.bank, "bank")
        ledger = load(args.ledger, "ledger")
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    result = reconcile(bank, ledger)
    write_report(result, args.out)

    print(f"  bank rows     : {len(bank)}")
    print(f"  ledger rows   : {len(ledger)}")
    print(f"  matched       : {result.matched}")
    print(f"  discrepancies : {len(result.findings)}")
    if result.findings:
        print()
        counts: dict[str, int] = defaultdict(int)
        for f in result.findings:
            counts[f.kind] += 1
        for kind, n in sorted(counts.items()):
            print(f"    {kind:<20} {n}")
        print()
        for f in result.findings:
            row = f.bank or f.ledger
            print(f"    {row.date}  {f.kind:<18} {f.detail}")
    print(f"\n  written       : {args.out}")
    return 0 if result.clean else 1


if __name__ == "__main__":
    raise SystemExit(main())
