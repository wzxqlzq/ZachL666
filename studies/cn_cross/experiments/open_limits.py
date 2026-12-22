"""Compare saved opening fills with estimated daily limits, using the raw preclose field."""

from pathlib import Path
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from zipfile import ZipFile
import json
import sys
import csv
import lzma
import shutil
import io
import os
import duckdb
from studies.cn_cross.experiments.drawdown import write
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.volume_audit import PIN
from studies.manage import digest, verify

KEYS = ["30A-26-VH", "22N-25-FR", "24A-25-FR"]


def price(p, k):
    return float(
        (Decimal(str(p)) * Decimal(k) / 100).quantize(
            Decimal(".01"), rounding=ROUND_HALF_UP
        )
    )


def query(root, archive, release, dbfile, sources):
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    assert digest(archive) == PIN
    with ZipFile(archive) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            h, n = line.split("  ", 1)
            assert sha256(z.read(n)).hexdigest() == h
        design = json.loads(z.read("038/design.json"))
        assert digest(release / "manifest.json") == design["manifest"]
        days = json.loads(z.read("038/days.json"))
        ix = {d: i for i, d in enumerate(days)}
        fills = [
            x
            for x in csv.DictReader(
                io.StringIO(lzma.decompress(z.read("038/reset_orders.csv.xz")).decode())
            )
            if x["strategy"] in KEYS and x["scenario"] == "from2017"
        ]
    assert len(fills) == 824 + 575 + 769
    inp = json.loads((release / "inputs.json").read_bytes())
    assert digest(dbfile) == inp["offline"]["cn/ashare_pit.duckdb"]
    keys = sorted({(x["symbol"], x[col]) for x in fills for col in ("day", "signal")})
    conn = duckdb.connect(
        str(dbfile),
        read_only=True,
        config={
            "threads": "1",
            "memory_limit": "512MB",
            "temp_directory": os.environ["TMPDIR"],
        },
    )
    conn.execute(
        "create temp table wanted as select unnest(?) as symbol, unnest(?)::date as d",
        [[s for s, d in keys], [d for s, d in keys]],
    )
    data = conn.execute(
        """
    select w.symbol,cast(w.d as varchar),m.name,m.baostock_code,q.o,q.h,q.l,q.c,q.v,q.st,q.source,q.quality,
    b.open,b.high,b.low,b.close,b.volume,b.preclose,b.adjustflag,b.tradestatus,b.isST,cast(m.list_date as varchar)
    from wanted w join read_parquet(?) q using(symbol,d)
    join security_master m on w.symbol=m.symbol||'.'||m.exchange
    left join bars b on m.security_id=b.security_id and b.trade_date=w.d order by 1,2""",
        [str(release / "CN.parquet")],
    ).fetchall()
    conn.close()
    assert len(data) == len(keys)
    bars = {}
    tails = {}
    files = {}
    for (
        s,
        d,
        name,
        code,
        o,
        h,
        low,
        c,
        v,
        st,
        src,
        status,
        op,
        hi,
        lo,
        cl,
        vol,
        prev,
        flag,
        active,
        is_st,
        listed,
    ) in data:
        if d > "2026-09-24":
            filename = "tail/" + code + ".csv"
            if code not in tails:
                file = sources / filename
                files[filename] = digest(file)
                assert files[filename] == inp["sources"][filename]
                with file.open(encoding="utf-8-sig") as f:
                    tails[code] = {r["date"]: r for r in csv.DictReader(f)}
            x = tails[code][d]
            op, hi, lo, cl, vol, prev = [
                float(x[k])
                for k in ["open", "high", "low", "close", "volume", "preclose"]
            ]
            flag = x["adjustflag"]
            active = int(x["tradestatus"])
            is_st = int(x["isST"])
        assert (
            (op, hi, lo, cl, vol, flag, active, is_st) == (o, h, low, c, v, "3", 1, st)
            and src == "BaoStock"
            and status == "traded"
        )
        assert v > 0 and prev > 0 and s.startswith(("00", "30", "60", "68"))
        wide = s.startswith("68") or (s.startswith("30") and d >= "2020-08-24")
        change = 20 if wide else (5 if st and d < "2026-07-06" else 10)
        up = price(prev, 100 + change)
        down = price(prev, 100 - change)
        bars[s, d] = dict(
            symbol=s,
            day=d,
            name=name,
            listed=listed,
            st=st,
            preclose=prev,
            open=o,
            high=h,
            low=low,
            close=c,
            volume=v,
            pct=change,
            upper=up,
            lower=down,
            outside=int(low < down or h > up),
        )
    assert keys == sorted(bars)
    print(
        "unique",
        len(bars),
        "ST",
        sum(x["st"] for x in bars.values()),
        "outside",
        sum(x["outside"] for x in bars.values()),
    )
    for r in bars.values():
        if r["st"] or r["outside"]:
            print(r)
    records = []
    for fill in fills:
        s = fill["symbol"]
        d = fill["day"]
        f = bars[s, d]
        sig = bars[s, fill["signal"]]
        buy = fill["side"] == "BUY"
        px = float(fill["price"])
        op = f["open"]
        assert abs(px - op * (1.0005 if buy else 0.9995)) < 1e-8
        level = f["upper" if buy else "lower"]
        at = op == level
        row = dict(
            **fill,
            name=f["name"],
            delay=ix[d] - ix[fill["signal"]],
            prev=f["preclose"],
            open=op,
            high=f["high"],
            low=f["low"],
            close=f["close"],
            volume=f["volume"],
            change=op / f["preclose"] - 1,
            upper=f["upper"],
            lower=f["lower"],
            signal_close=sig["close"],
            signal_upper=sig["upper"],
            signal_lower=sig["lower"],
            signal_at=int(sig["close"] == sig["upper" if buy else "lower"]),
            open_at=int(at),
            locked=int(at and f["high"] == f["low"]),
            touch=int(f["high" if buy else "low"] == level),
            opposite=int(op == f["lower" if buy else "upper"]),
            outside_bar=int(px > f["high"] or px < f["low"]),
            outside_limit=int(px > f["upper"] or px < f["lower"]),
        )
        records.append(row)
        if (at or row["outside_limit"] or row["delay"] > 1) and fill[
            "strategy"
        ] == KEYS[0]:
            print("check", row)
    stats = []
    for k in KEYS:
        for side in ("BUY", "SELL"):
            rows = [r for r in records if r["strategy"] == k and r["side"] == side]
            info = dict(
                strategy=k,
                side=side,
                fills=len(rows),
                delayed=sum(r["delay"] != 1 for r in rows),
                **{
                    n: sum(r[n] for r in rows)
                    for n in [
                        "signal_at",
                        "open_at",
                        "locked",
                        "touch",
                        "opposite",
                        "outside_bar",
                        "outside_limit",
                    ]
                },
            )
            stats.append(info)
            print(info)
    write(root / "bars.csv", list(bars.values()))
    write(root / "audit.csv", records)
    write(root / "summary.csv", stats)
    for srcfile in [Path(__file__), Path(__file__).with_name("volume_audit.py")]:
        dest = root / srcfile.name
        assert not dest.exists()
        shutil.copyfile(srcfile, dest)
    assert price(10.05, 110) == 11.06 and price(10.05, 90) == 9.05
    with (root / "inputs.json").open("x") as f:
        json.dump(
            dict(
                argv=sys.argv,
                python=sys.version,
                duckdb=duckdb.__version__,
                archive=PIN,
                release=design["manifest"],
                db=inp["offline"]["cn/ashare_pit.duckdb"],
                tail=files,
                source={x.name: digest(x) for x in root.glob("*.py")},
            ),
            f,
            indent=2,
        )


if __name__ == "__main__":
    query(*map(Path, sys.argv[1:]))
