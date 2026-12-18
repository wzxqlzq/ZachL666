"""Frozen 2017–2026 start-of-session membership. Never derive membership from bars."""

import csv
from datetime import date, timedelta
from pathlib import Path
import re

from python_calamine import CalamineWorkbook
import yaml

from ..reporting import write_csv
from .us import AS_OF, members

START = date(2017, 1, 1)
PRELOAD = date(2016, 1, 1)
Snapshots = dict[
    date, dict[str, str]
]  # effective -> internal symbol -> as-traded ticker

# BaoStock first *observed* snapshot -> reconstructed first effective session.
# Regular reviews use the first session after the second Friday. Exceptional
# changes use the outgoing security's exchange termination date.
CSI_DATES = {
    "2017-02-20": "2017-02-14",
    "2021-07-19": "2021-06-15",
    "2022-01-17": "2021-12-13",
    "2023-03-20": "2022-12-12",
    "2025-03-10": "2025-03-04",
    "2025-09-08": "2025-09-05",
}


def mainland(code: str) -> str:
    if not re.fullmatch(r"(sh\.6|sz\.[03])\d{5}", code):
        raise ValueError(f"Unknown mainland symbol {code}")
    return code[3:] + (".SSE" if code.startswith("sh") else ".SZSE")


def csi(root: Path) -> Snapshots:
    snapshots: Snapshots = {}
    query = AS_OF
    previous: set[str] | None = None
    while True:
        path = root / "hs300" / f"{query}.csv"
        with path.open(encoding="utf8") as stream:
            rows = list(csv.DictReader(stream))
        stamps = {row["updateDate"] for row in rows}
        current = {row["code"] for row in rows}
        if len(stamps) != 1 or len(rows) != 300 or len(current) != 300:
            raise ValueError(f"Invalid CSI snapshot {path}")
        stamp = stamps.pop()
        observed = date.fromisoformat(stamp)
        if observed > query:
            raise ValueError(f"Future snapshot {observed}")
        # Spurious one-week reversal in the archive before the actual ship merger.
        if stamp == "2025-08-18":
            current.remove("sh.601298")
            current.add("sh.601989")
        if previous is not None and len(current - previous) > 30:
            raise ValueError(f"Unexpected rotation {observed}")
        effective = max(START, date.fromisoformat(CSI_DATES.get(stamp, stamp)))
        snapshots[effective] = {mainland(code): code[3:] for code in current}
        if observed <= START:
            break
        previous = current
        query = observed - timedelta(days=1)
    result: Snapshots = {}
    last: dict[str, str] = {}
    for day, snapshot in sorted(snapshots.items()):
        if snapshot != last:
            result[day] = last = snapshot
    sheet = (
        CalamineWorkbook.from_path(str(root / "000300cons.xls"))
        .get_sheet_by_index(0)
        .to_python()[1:]
    )
    if (
        len(sheet) != 300
        or {str(row[0]) for row in sheet} != {"20261217"}
        or {str(row[4]) for row in sheet} != set(last.values())
        or len(result) != 25
    ):
        raise ValueError("CSI anchor or number of reviews changed")
    return result


# Same share through a ticker rename. IDs are storage keys, not historical quotes.
ALIASES = {
    "FB": "META",
    "PCLN": "BKNG",
    "CTRP": "TCOM",
    "SYMC": "NLOK",
    "QVCA": "QRTEA",
}
FOX_CHANGE = date(2019, 3, 19)


def identity(ticker: str, day: date) -> str:
    if ticker in {"FOX", "FOXA"} and day < FOX_CHANGE:
        return ("TFCF" if ticker == "FOX" else "TFCFA") + ".NASDAQ"
    return ALIASES.get(ticker, ticker) + ".NASDAQ"


def ndx(root: Path, offline: Path) -> Snapshots:
    snapshots: Snapshots = {}
    pool: set[str] = set()
    for year in range(START.year, AS_OF.year + 1):
        # YAML 1.1 interprets the valid ticker ON as True with SafeLoader.
        cfg = yaml.load(
            (root / f"{year}.yaml").read_text("utf8"), Loader=yaml.BaseLoader
        )
        initial = cfg["tickers_on_Jan_1"]
        if (
            int(cfg["year"]) != year
            or len(initial) != len(set(initial))
            or (pool and set(initial) != pool)
        ):
            raise ValueError(f"NDX annual anchor mismatch {year}")
        pool = set(initial)
        changes = {str(date(year, 1, 1)): {}, **cfg.get("changes", {})}
        if year == 2018:
            # Liberty's SEC exhibit 99.1 (000110465918017857): same issuer.
            changes["2018-03-12"] = changes.pop("2018-04-09")
        if year == 2019:
            changes[str(FOX_CHANGE)] = {}
        for stamp, change in sorted(changes.items()):
            day = date.fromisoformat(stamp)
            if day.year != year or day > AS_OF:
                raise ValueError(f"Unexpected NDX date {day}")
            added, removed = (change.get(k, []) for k in ("union", "difference"))
            if (
                not set(removed) <= pool
                or set(added) & pool
                or len(set(added + removed)) != len(added + removed)
            ):
                raise ValueError(f"Invalid NDX change {day}")
            pool = pool - set(removed) | set(added)
            mapping = {identity(s, day): s for s in pool}
            if (
                not 100 <= len(pool) <= 105
                or len(mapping) != len(pool)
                or not all(re.fullmatch("[A-Z]+", s) for s in pool)
            ):
                raise ValueError(f"Invalid NDX identity/count {day}")
            if not snapshots or mapping != snapshots[max(snapshots)]:
                snapshots[day] = mapping
    if pool != set(members(offline)):
        raise ValueError("NDX final snapshot mismatch")
    return snapshots


def publish_membership(
    out: Path, code: str, snapshots: Snapshots, days: list[date]
) -> list[dict]:
    if min(snapshots) != START or (snapshots.keys() - {START}) - set(days):
        raise ValueError(f"Off-calendar change: {code}")
    lot = 100 if code == "CN" else 1
    records = []
    periods = []
    changes = []
    stamps = sorted(snapshots)
    for i, d in enumerate(stamps):
        current = snapshots[d]
        before = snapshots[stamps[i - 1]] if i else {}
        changes.append(
            dict(
                effective=d,
                count=len(current),
                additions=" ".join(sorted(current.keys() - before.keys())),
                removals=" ".join(sorted(before.keys() - current.keys())),
                renames=" ".join(
                    f"{before[s]}:{current[s]}"
                    for s in sorted(current.keys() & before.keys())
                    if before[s] != current[s]
                ),
            )
        )
        for s, ticker in sorted(current.items()):
            records.append(dict(effective=d, symbol=s, lot_size=lot, ticker=ticker))
            if before.get(s) == ticker:
                continue
            # Exclusive upper bound, censored at the release horizon.
            stop = next(
                (t for t in stamps[i + 1 :] if snapshots[t].get(s) != ticker),
                AS_OF + timedelta(days=1),
            )
            periods.append(
                dict(
                    symbol=s, ticker=ticker, entry=d, until=stop, censored=stop > AS_OF
                )
            )
    write_csv(out / f"{code}_membership.csv", records)
    write_csv(out / f"{code}_changes.csv", changes)
    write_csv(out / f"{code}_intervals.csv", periods)
    return periods
