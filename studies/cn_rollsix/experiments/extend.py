"""Build ABC inputs without altering either frozen 2020–25 window."""

import argparse
import csv
import json
from pathlib import Path
import duckdb
from studies.manage import digest
from .data import ENDS


def build(root, refs, pit):
    raw = refs / "abc_extension_v1"
    con = duckdb.connect(config={"threads": 1, "temp_directory": str(root / "tmp")})
    con.read_parquet(str(raw / "601288.parquet")).create_view("minute")
    con.read_parquet(str(pit / "CN.parquet")).create_view("daily")
    daily = con.sql(
        """select d::varchar, o,h,l,c,v from daily where symbol='601288.SSE' and d between '2016-10-01' and '2026-12-16' order by d"""
    ).fetchall()
    days = {r[0]: r[1:] for r in daily}
    output = root / "bars"
    output.mkdir()
    con.execute("""create temp table abc as select timestamp::date as dt,
                  hour(timestamp)*60+minute(timestamp) as t, symbol, exchange,
                  round(open,2) as o,round(high,2) as h,round(low,2) as l, round(close,2) as c, volume, turnover
                  from minute where timestamp>='2016-10-01' and timestamp<'2021-01-01'""")
    bad = con.sql("""select dt from abc group by dt having count(*)<>241 or count(distinct t)<>241 or
                   bool_or(not (t between 570 and 690 or t between 781 and 900) or symbol<>'601288' or exchange<>'SH' or
                   volume<0 or l<=0 or l>least(o,c) or h<greatest(o,c))""").fetchall()
    if bad:
        raise ValueError(bad[:4])
    if con.sql("select dt::varchar from abc group by dt order by dt").fetchall() != [
        (d,) for d in days if d < "2021"
    ]:
        raise ValueError("Calendar")
    report = {}
    for m in (5, 30):
        rows = con.sql(f"""with b as (select *, case when t<=690 then 570+ceil(greatest(t-570,1)/{m})*{m}
                else 780+ceil((t-780)/{m})*{m} end as finish from abc)
                select dt::varchar,finish::int,first(o order by t),max(h),min(l),last(c order by t),sum(volume),round(sum(turnover),4)
                from b group by dt,finish order by dt,finish""").fetchall()
        name = f"sh.601288_{m}m.csv"
        history = {}
        for day, t, *q in rows:
            stamp = day.replace("-", "") + f"{t // 60:02}{t % 60:02}00000"
            history[day, stamp] = [day, stamp, "sh.601288", *q]
        bars = {k: r for k, r in history.items() if k[0] < "2020"}
        n = diff = maxchg = 0
        for folder, start, end in (
            ("abc_early_v1", "2020", "2023"),
            ("abc_v1", "2023", "2026"),
            ("abc_extension_v1", "2026", "2027"),
        ):
            with (refs / folder / name).open(encoding="utf-8-sig") as f:
                reader = csv.reader(f)
                header = next(reader)
                for r in reader:
                    if not start <= r[0] < end:
                        continue
                    k = r[0], r[1]
                    if k in bars:
                        raise ValueError("Duplicate minute")
                    if r[0] < "2021":
                        n += 1
                        move = max(
                            round(abs(x - float(y)) * 100)
                            for x, y in zip(history[k][3:7], r[3:7], strict=True)
                        )
                        maxchg = max(maxchg, move)
                        diff += move > 0
                    bars[k] = r
        if (
            list(dict.fromkeys(k[0] for k in bars)) != list(days)
            or len(bars) != len(days) * 240 // m
        ):
            raise ValueError("Coverage")
        with (output / name).open("x", newline="") as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(bars.values())
        report[m] = dict(
            rows=len(bars),
            overlap2020=n,
            ohlc_differences=diff,
            max_fen=maxchg,
            sha256=digest(output / name),
        )
        if m == 30:
            db = {}
            for (d, _t), r in bars.items():
                db.setdefault(d, []).append(r)
            with (root / "comparison.csv").open("x") as f:
                w = csv.writer(f)
                w.writerow(["day", "open", "high", "low", "close", "volume_relative"])
                for d, group in db.items():
                    if [x[1][8:12] for x in group] != [
                        e.replace(":", "") for e in ENDS
                    ]:
                        raise ValueError(d)
                    o, h, low, c, v = days[d]
                    w.writerow(
                        [
                            d,
                            round(float(group[0][3]) - o, 2),
                            round(max(float(x[4]) for x in group) - h, 2),
                            round(min(float(x[5]) for x in group) - low, 2),
                            round(float(group[-1][6]) - c, 2),
                            round(sum(int(x[7]) for x in group) / v - 1, 7),
                        ]
                    )
    with (output / "warm.csv").open("x", newline="") as f:
        w = csv.writer(f)
        w.writerow(["day", "close"])
        w.writerows((d, v[3]) for d, v in days.items() if d < "2017")
    report["sources"] = json.loads((root / "run.json").read_bytes())["references"]
    report["builder"] = digest(Path(__file__))
    with (output / "layout.json").open("x") as f:
        json.dump(report, f, indent=2)
    print(report)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    for k in ("root", "refs", "pit"):
        cli.add_argument("--" + k, required=True, type=Path)
    build(**vars(cli.parse_args()))
