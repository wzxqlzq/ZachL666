"""Historical Nasdaq 100 shares. Never look up an expired symbol as today's ticker."""

import csv
from dataclasses import asdict
from datetime import date, datetime
import json
from pathlib import Path
import duckdb
from ..data.actions import Action
from ..reporting import write_csv
from .membership import AS_OF, FOX_CHANGE
from .us import US, classify, BOUNDARIES

# Last regular session, NOT index removal or formal Form 25 date.
# Cash-only mergers: USD/share and Nasdaq Trader alert number.
ENDS = {
    "YHOO": "2019-10-02",
    "CA": "2018-11-02",
    "ESRX": "2018-12-20",
    "SHPG": "2019-01-04",
    "TFCF": "2019-03-19",
    "TFCFA": "2019-03-19",
    "CELG": "2019-11-20",
    "VIAB": "2019-12-04",
    "MYL": "2020-11-16",
    "ALXN": "2021-07-20",
    "MXIM": "2021-08-25",
    "XLNX": "2022-02-11",
    "DISCA": "2022-04-08",
    "DISCK": "2022-04-08",
    "CERN": "2022-06-07",
    "CTXS": "2022-09-29",
    "ATVI": "2023-10-12",
    "SGEN": "2023-12-13",
    "DISH": "2023-12-29",
    "SPLK": "2024-03-15",
    "ANSS": "2025-07-16",
    "WBA": "2025-08-27",
    "HOLX": "2026-04-06",
    "QRTEA": "2026-04-23",
    "EA": "2026-08-04",
    "WBD": "2026-10-05",
}
CASH = {
    "CA": (44.50, "ECA2018-153"),
    "CERN": (95.0, "ECA2022-127"),
    "CTXS": (104.0, "ECA2022-262"),
    "ATVI": (95.0, "ECA2023-588"),
    "SGEN": (229.0, "ECA2023-721"),
    "SPLK": (157.0, "ECA2024-132"),
    "EA": (210.0, "ECA2026-545"),
    "WBD": (31.01666668, "ECA2026-710"),
}
# Use the continuing issuer's complete series only for verified symbol changes.
CONTINUING = {"NLOK": "GEN", "WLTW": "WTW"}
# Non-ordinary distributions in the extended historical pool are approximate
# in the Yahoo share unit. Label separately from the more restrictive v3.
SPECIAL = {
    "HON",
    "WDC",
    "EXC",
    "TRI",
    "CMCSA",
    "HSIC",
    "LBTYA",
    "LBTYK",
    "ILMN",
    "MTCH",
}
Bar = tuple[float, ...]
Bars = dict[date, Bar]


def historical(root: Path, s: str) -> tuple[Bars, Bars, dict[date, float]]:
    bars: Bars = {}
    check: Bars = {}
    cash: dict[date, float] = {}
    parts = [(s, "2016-01-01", ENDS[s])]
    if s == "QRTEA":
        parts = [
            ("QVCA", "2016-01-01", "2018-03-09"),
            ("QRTEA", "2018-03-12", "2025-02-21"),
            ("QVCGA", "2025-02-24", ENDS[s]),
        ]
    if s == "YHOO":
        parts = [("YHOO", "2016-01-01", "2017-06-16"), ("AABA", "2017-06-19", ENDS[s])]
        cash[date(2019, 9, 24)] = 51.50  # Nasdaq ECA2019-184
    for ticker, begin, end in parts:
        for path in sorted((root / "tencent").glob(f"{ticker}-*.json")):
            for row in json.loads(path.read_text("utf8"))["data"][f"us{ticker}.OQ"][
                "day"
            ]:
                if begin <= row[0] <= end:
                    d = date.fromisoformat(row[0])
                    if d in bars:
                        raise ValueError(f"Duplicate Tencent {ticker} {d}")
                    bars[d] = tuple(float(row[i]) for i in (1, 3, 4, 2, 5))
        with (root / "daily" / f"{ticker}.csv").open() as stream:
            for r in csv.DictReader(stream):
                if begin <= r["d"] <= end:
                    d = date.fromisoformat(r["d"])
                    if d in check:
                        raise ValueError(f"Duplicate Sina {ticker} {d}")
                    check[d] = tuple(float(r[k]) for k in ("o", "h", "l", "c", "v"))
        factor = root / "factor" / f"{ticker}.js"
        if not factor.exists():
            if ticker not in ("YHOO", "TFCF", "TFCFA"):
                raise ValueError(f"Missing actions {ticker}")
            continue
        rows = json.loads(factor.read_text("utf8").split("=", 1)[1].splitlines()[0])[
            "data"
        ]
        for new, old in zip(rows, rows[1:], strict=False):
            if begin <= new["d"] <= end:
                amount = round((float(new["c"]) - float(old["c"])) / float(new["f"]), 6)
                if amount > 0:
                    cash[date.fromisoformat(new["d"])] = amount
    if s == "CTXS":
        # Spin-off 2017-02-01, Nasdaq ETA2017-7. Sina already in ex units.
        for d, b in bars.items():
            if d < date(2017, 2, 1):
                bars[d] = (*(x * 0.79630514413123 for x in b[:4]), b[4])
    if s == "QRTEA":
        # 1:50 reverse split on 2025-05-23. Compare sub-dollar quotes in original cents.
        for feed in (bars, check):
            for d, b in feed.items():
                if d < date(2025, 5, 23):
                    feed[d] = (*(x * 50 for x in b[:4]), b[4] / 50)
        cash = {d: x * 50 for d, x in cash.items()}
    return bars, check, cash


def yahoo(path: Path, ticker: str) -> tuple[Bars, dict[date, float]]:
    result = json.loads(path.read_text("utf8"))["chart"]["result"][0]
    if result["meta"]["symbol"] != ticker or result["meta"]["currency"] != "USD":
        raise ValueError(f"Wrong Yahoo identity {ticker}")
    prices = result["indicators"]["quote"][0]
    bars: Bars = {}
    for i, t in enumerate(result["timestamp"]):
        d = datetime.fromtimestamp(t, US.tz).date()
        if d in bars:
            raise ValueError(f"Duplicate {ticker} {d}")
        bars[d] = tuple(
            prices[k][i] for k in ("open", "high", "low", "close", "volume")
        )
    cash = {}
    for event in result.get("events", {}).get("dividends", {}).values():
        day = datetime.fromtimestamp(event["date"], US.tz).date()
        if day in cash:
            raise ValueError(f"Duplicate dividend {ticker} {day}")
        cash[day] = event["amount"]
    return bars, cash


def feed(
    db: duckdb.DuckDBPyConnection, root: Path, offline: Path, s: str
) -> tuple[Bars, Bars, dict[date, float]]:
    if s in ENDS:
        return historical(root, s)
    ticker = CONTINUING.get(s, s)
    primary = offline / "ndx/quotes" / f"{ticker}.json"
    current = primary.exists()
    bars, divs = yahoo(
        primary if current else root / "yahoo" / f"{ticker}.json", ticker
    )
    reference = "ndx_official" if current else "ndx_former_tickers_unverified"
    secondary = {
        d: tuple(b)
        for d, *b in db.execute(
            "select d,o,h,l,c,v from read_parquet(?) where id=?",
            [str(offline / f"{reference}.parquet"), ticker],
        ).fetchall()
    }
    return bars, secondary, divs


def prices(
    db: duckdb.DuckDBPyConnection,
    root: Path,
    offline: Path,
    out: Path,
    symbols: set[str],
    days: list[date],
    index_reference: Path,
) -> dict[str, date]:
    actions = []
    exceptions = []
    ends = {}
    missing: tuple = (None,) * 5
    tmp = out / "us.tmp"
    with tmp.open("x") as f:
        writer = csv.writer(f)
        for vt in sorted(symbols):
            s = vt.split(".")[0]
            a, b, div = feed(db, root, offline, s)
            first = max(days[0], min(a))
            if s in BOUNDARIES and s not in SPECIAL:
                first = max(first, date.fromisoformat(BOUNDARIES[s]))
            if s in ("FOXA", "FOX"):
                first = FOX_CHANGE
            if s == "WBD":
                first = date(2022, 4, 11)
            if s == "VSNT":
                first = date(2026, 1, 5)
            last = date.fromisoformat(ENDS.get(s, str(AS_OF)))
            if s in ENDS:
                ends[vt] = next(day for day in days if day > last)
            previous = None
            previous_day = None
            for d in days:
                if not first <= d <= last:
                    continue
                x = a.get(d, missing)
                y = b.get(d, missing)
                status = classify(x, y)
                origin = "Tencent" if s in ENDS else "Yahoo"
                if status == "nasdaq_only":
                    origin = "Sina" if s in ENDS else "Nasdaq"
                    status = "single"
                    bar = y
                else:
                    bar = x
                    if status == "yahoo_only":
                        status = "single"
                    if status == "quarantined":
                        if (
                            s == "QRTEA"
                            and d < date(2025, 5, 23)
                            and abs(x[3] - y[3]) <= 0.255
                        ):
                            status = "rounding_watch"
                        elif s in SPECIAL or s in ("BIIB", "AZN"):
                            # Different units after distributions, ADR and consolidation.
                            # Keep ONE series; no fallback across price regimes.
                            status = "basis_watch"
                if status in (
                    "quarantined",
                    "missing",
                    "basis_watch",
                    "rounding_watch",
                ):
                    exceptions.append(
                        dict(
                            symbol=vt, d=d, reason=status, primary=x[3], reference=y[3]
                        )
                    )
                if status in ("quarantined", "missing"):
                    if d in div:
                        raise ValueError(f"Conflict on dividend {vt} {d}")
                    previous = None
                    continue
                if d in div and d > first:
                    if previous is None or previous_day is None:
                        raise ValueError(f"No dividend reference {vt} {d}")
                    event = Action(
                        vt,
                        previous_day,
                        d,
                        1 - div[d] / previous,
                        cash=div[d],
                        payment=d,
                    )
                    actions.append(
                        dict(**asdict(event), source="Sina" if s in ENDS else "Yahoo")
                    )
                previous = bar[3]
                previous_day = d
                writer.writerow([vt, d, *bar, origin, status])
            if previous_day != last:
                raise ValueError(
                    f"Unverified final quote {vt} {previous_day} vs {last}"
                )
    db.execute(
        """create temp table quotes as select *,0 st from read_csv(?,header=false,
        columns={'symbol':'varchar','d':'date','o':'double','h':'double','l':'double',
                 'c':'double','v':'double','source':'varchar','quality':'varchar'})""",
        [str(tmp)],
    )
    tmp.unlink()
    from .us import index_quotes

    db.execute(
        "create temp table ndx as from read_parquet(?)",
        [str(offline / "ndx_index.parquet")],
    )
    index = index_quotes(db, index_reference, [d for d in days if d.year >= 2017], out)
    db.executemany(
        "insert into quotes values ('NDX',?,?,?,?,?,0,?,'index',0)",
        [(q.stamp.date(), q.open, q.high, q.low, q.close, q.source) for q in index],
    )
    write_csv(out / "us_actions.csv", actions)
    write_csv(out / "US_review.csv", exceptions)
    return ends
