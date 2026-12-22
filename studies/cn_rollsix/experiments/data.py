"""Read only fixed, raw Shanghai/Shenzhen intervals. Timestamps denote bar ends."""

from dataclasses import dataclass
from datetime import datetime, timedelta
import csv
import json

from studies.manage import digest
import duckdb
from vnpy.trader.constant import Interval
from vnpy.trader.object import BarData
from vnpy.trader.utility import extract_vt_symbol

ENDS = ("10:00", "10:30", "11:00", "11:30", "13:30", "14:00", "14:30", "15:00")


@dataclass(frozen=True)
class Session:
    ref: float
    lower: float
    upper: float
    close: float
    dividend: float
    high: float = 0
    low: float = 0


def read_bars(path, vt, minutes, days):
    symbol, exchange = extract_vt_symbol(vt)
    code = ("sh." if vt.endswith(".SSE") else "sz.") + symbol
    expected = []
    for day in days:
        for end in ENDS:
            dt = datetime.fromisoformat(f"{day} {end}")
            expected.extend(
                dt - timedelta(minutes=i) for i in range(30 - minutes, -1, -minutes)
            )
    bars = []
    with path.open(encoding="utf-8-sig") as f:
        rows = (r for r in csv.DictReader(f) if days[0] <= r["date"] <= days[-1])
        for row, dt in zip(rows, expected, strict=True):
            if (
                row["code"] != code
                or row["date"] != dt.date().isoformat()
                or row["time"] != dt.strftime("%Y%m%d%H%M00000")
            ):
                raise ValueError((dt, row))
            o, h, low, c = [float(row[k]) for k in ("open", "high", "low", "close")]
            v = int(row["volume"])
            if (
                not 0 < low <= min(o, c) <= max(o, c) <= h < 1e6
                or v < 0
                or any(round(p, 2) != p for p in (o, h, low, c))
            ):
                raise ValueError(row)
            bars.append(
                BarData(
                    gateway_name="BaoStock",
                    symbol=symbol,
                    exchange=exchange,
                    datetime=dt,
                    interval=Interval.MINUTE,
                    volume=v,
                    open_price=o,
                    high_price=h,
                    low_price=low,
                    close_price=c,
                    turnover=float(row["amount"]),
                )
            )
    return bars


def aggregate(bars):
    return (
        bars[0].open_price,
        max(b.high_price for b in bars),
        min(b.low_price for b in bars),
        bars[-1].close_price,
        sum(b.volume for b in bars),
    )


def load(args, rules, dbhash, *, archive_close=False):
    vt, start, end = args.symbol, args.warmup, args.end
    inputs = json.loads((args.data / "inputs.json").read_bytes())
    if dbhash != inputs["offline"]["cn/ashare_pit.duckdb"]:
        raise ValueError("Unexpected PIT database version")
    with (args.data / "CN_sessions.csv").open(encoding="utf-8-sig") as f:
        days = [r["day"] for r in csv.DictReader(f) if start <= r["day"] <= end]
    with duckdb.connect(
        str(args.db),
        read_only=True,
        config={"threads": 1, "temp_directory": str(args.root / "tmp")},
    ) as con:
        rows = con.execute(
            """
            select d::varchar, o,h,l,c,v,b.preclose,b.isST,b.tradestatus
            from read_parquet(?) p join security_master m
            on m.symbol || '.' || m.exchange = p.symbol
            join bars b on b.security_id=m.security_id and b.trade_date=d
            where p.symbol=? and d between ? and ? order by d
        """,
            [str(args.data / "CN.parquet"), vt, start, end],
        ).fetchall()
        if archive_close and end > "2026-09-24":
            raw = "tail/sh.601288.csv"
            path = args.data.parent / "pit_sources_20261216" / raw
            if vt != "601288.SSE" or digest(path) != inputs["sources"][raw]:
                raise ValueError("Wrong daily tail version")
            tail = con.execute(
                """
            select d::varchar,o,h,l,c,v,b.preclose,b.isST,b.tradestatus
            from read_parquet(?) p join read_csv_auto(?) b on b.date=p.d
            where p.symbol=? and b.code='sh.601288' and b.adjustflag=3
              and d between ? and ? and d>='2026-09-24'
              and (p.o,p.h,p.l,p.c,p.v)=(b.open,b.high,b.low,b.close,b.volume)
              order by d""",
                [str(args.data / "CN.parquet"), str(path), vt, start, end],
            ).fetchall()
            if not rows or not tail or rows[-1] != tail[0]:
                raise ValueError("Daily sources incompatible at seam")
            rows.extend(tail[1:])
    if not days or days != [r[0] for r in rows]:
        raise ValueError("Missing sessions or ambiguous listing")
    dividends = {}
    with (args.data / "cn_actions.csv").open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["symbol"] != vt or not start <= r["ex"] <= end:
                continue
            i = days.index(r["ex"])
            if (
                any(float(r[k]) for k in ("bonus", "transfer", "rights"))
                or r["ex"] != r["payment"]
                or (i and r["record"] != days[i - 1])
            ):
                raise ValueError(f"Unsupported corporate action {r}")
            dividends[r["ex"]] = dividends.get(r["ex"], 0) + round(float(r["cash"]), 8)
    bars = read_bars(args.bars, vt, 30, days)
    fine = read_bars(args.fine, vt, 5, days)
    sessions, sub = {}, {}
    with (args.root / "quality.csv").open("x", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "day",
                "open_diff",
                "high_diff",
                "low_diff",
                "close_diff",
                "volume_pct_diff",
                "sub_ohlc_diff_count",
                "sub_volume_diff_count",
                "preclose",
                "dividend",
                "mark",
            ]
        )
        for i, (day, o, h, low, c, v, ref, st, trading) in enumerate(rows):
            lo, hi = rules.limit_prices(vt, day, ref, st)
            if st or not trading or not v:
                raise ValueError(f"Only trading, non-ST sessions supported: {day}")
            sessions[day] = Session(ref, lo, hi, c, dividends.get(day, 0), h, low)
            if i and ref != rows[i - 1][4] and day not in dividends:
                raise ValueError(f"Unexplained ex-date {day}")
            group = bars[i * 8 : i * 8 + 8]
            px_errors = vol_errors = 0
            for j, b in enumerate(group):
                k = i * 48 + j * 6
                children = fine[k : k + 6]
                if any(
                    not lo <= t.low_price <= t.high_price <= hi for t in [b, *children]
                ):
                    raise ValueError(f"Outside daily limits {day}")
                sub[b.datetime] = children
                a, z = aggregate(children), aggregate([b])
                px_errors += a[:4] != z[:4]
                vol_errors += a[-1] != z[-1]
            agg = aggregate(group)
            diff = [
                round(x - y, 2) for x, y in zip(agg[:4], (o, h, low, c), strict=True)
            ]
            w.writerow(
                [
                    day,
                    *diff,
                    round(100 * (agg[-1] / v - 1), 6),
                    px_errors,
                    vol_errors,
                    ref,
                    dividends.get(day, 0),
                    c,
                ]
            )
            # The archived final minute can differ from the official daily close.
            tol = 0.03 if archive_close and day < "2019" else 0.02
            if (
                max(map(abs, diff[:3])) > 0.02
                or abs(diff[3]) > tol
                or diff[0]
                or px_errors
            ):
                raise ValueError(
                    f"Review price discrepancy at {day}: {diff}, {px_errors}"
                )
    return bars, sub, sessions
