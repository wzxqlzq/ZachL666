"""Machine-readable files and fully self-contained HTML."""

import csv
from dataclasses import asdict, fields
import json
from pathlib import Path

from ..engine import Result
from ..execution import Order
from ..strategies import Signal


def write_csv(path: Path, rows: list[dict], columns: list[str] | None = None) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns or list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, obj: dict) -> None:
    path.write_text(
        json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )


def export_market(directory: Path, result: Result, summary: dict) -> None:
    directory.mkdir()
    write_json(directory / "summary.json", summary)
    write_csv(directory / "equity_curve.csv", result.account.curve)
    write_csv(
        directory / "trades.csv",
        result.account.trades,
        "symbol status shares entry_shares rights_cost entry_time entry_price stop exit_time exit_price last_price exit_reason dividends commission gross_pnl net_pnl return_pct".split(),
    )
    if result.account.ledger:
        write_csv(directory / "entitlements.csv", result.account.ledger)
    for name, events, kind in (
        ("orders", result.orders, Order),
        ("signals", result.signals, Signal),
    ):
        write_csv(
            directory / f"{name}.csv",
            [asdict(e) for e in events],
            [f.name for f in fields(kind)],
        )
