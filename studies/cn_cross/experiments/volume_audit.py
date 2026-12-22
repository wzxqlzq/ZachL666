"""Reconcile simulated stock-day participation with raw A-share volume and cash turnover."""

from pathlib import Path
import sys
import os
import shutil
import json
import csv
import io
import lzma
from zipfile import ZipFile
from collections import defaultdict
from hashlib import sha256
import duckdb
import numpy as np
from studies.cn_cross.experiments.drawdown import write
from studies.cn_cross.experiments.replay import ROOT
from studies.manage import digest, verify

PIN = "fb7f3a75c61ce56aee284c192877127a984077ca4835f8c30dc55a539d0180e4"
FOCUS = "30A-26-VH"


def audit(root, archive, release, dbfile, source):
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
        old = list(
            csv.DictReader(io.StringIO(z.read("038/fills.csv").decode("utf-8-sig")))
        )
        orders = [
            x
            for x in csv.DictReader(
                io.StringIO(lzma.decompress(z.read("038/reset_orders.csv.xz")).decode())
            )
            if x["strategy"] == FOCUS
        ]
        with np.load(io.BytesIO(z.read("038/reset_nav.npz"))) as curves:
            nav = {}
            for scenario in {x["scenario"] for x in orders}:
                nav[scenario] = np.r_[1e7, curves[scenario[4:] + "_" + FOCUS]]
    assert len(old) == 824 and len(nav) == 8
    inp = json.loads((release / "inputs.json").read_bytes())
    assert digest(dbfile) == inp["offline"]["cn/ashare_pit.duckdb"]
    conn = duckdb.connect(
        str(dbfile),
        read_only=True,
        config={
            "threads": "1",
            "memory_limit": "512MB",
            "temp_directory": os.environ["TMPDIR"],
        },
    )
    keys = sorted({(x["symbol"], x["day"]) for x in orders})
    conn.execute("create temp table wanted (symbol varchar,d date)")
    conn.executemany("insert into wanted values (?,?)", keys)
    data = conn.execute(
        """
    select w.symbol,cast(w.d as varchar),m.name,m.baostock_code,q.o,q.h,q.l,q.c,q.v,q.source,q.quality,
    b.open,b.high,b.low,b.close,b.volume,b.amount,b.adjustflag,b.tradestatus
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
        day_low,
        c,
        v,
        src,
        status,
        op,
        hi,
        lo,
        cl,
        vol,
        amt,
        flag,
        active,
    ) in data:
        if d > "2026-09-24":
            filename = "tail/" + code + ".csv"
            if code not in tails:
                file = source / filename
                files[filename] = digest(file)
                assert files[filename] == inp["sources"][filename]
                with file.open(encoding="utf-8-sig") as f:
                    tails[code] = {r["date"]: r for r in csv.DictReader(f)}
            x = tails[code][d]
            op, hi, lo, cl, vol, amt = [
                float(x[k])
                for k in ["open", "high", "low", "close", "volume", "amount"]
            ]
            flag = x["adjustflag"]
            active = int(x["tradestatus"])
        assert (
            (op, hi, lo, cl, vol, flag, active) == (o, h, day_low, c, v, "3", 1)
            and src == "BaoStock"
            and status == "traded"
        )
        assert v > 0 and amt > 0
        bars[s, d] = dict(
            name=name,
            open=o,
            low=day_low,
            high=h,
            close=c,
            volume=v,
            amount=amt,
            vwap=amt / v,
            in_range=int(day_low - 1e-6 <= amt / v <= h + 1e-6),
        )
    assert sorted(keys) == sorted(bars)
    groups = defaultdict(list)
    detail = []
    for x in orders:
        g = x["scenario"]
        s = x["symbol"]
        d = x["day"]
        b = bars[s, d]
        q = int(x["qty"])
        px = float(x["price"])
        assert abs(px - b["open"] * (1.0005 if x["side"] == "BUY" else 0.9995)) < 1e-8
        n = nav[g][ix[d]]
        row = dict(
            **x,
            prev_equity=n,
            order_value=q * px,
            weight=q * px / n,
            participation=q / b["volume"],
            turnover_ratio=q * px / b["amount"],
            **b,
        )
        groups[g, s, d].append(row)
        if g == "from2017":
            detail.append(row)
    assert len(detail) == 824
    for x, y in zip(
        sorted(detail, key=lambda r: -r["participation"]), old, strict=True
    ):
        assert (
            all(x[k] == y[k] for k in orders[0])
            and x["volume"] == float(y["day_volume"])
            and abs(x["participation"] - float(y["share"])) < 1e-12
        )
    totals = []
    for (g, s, d), rows in groups.items():
        b = bars[s, d]
        n = nav[g][ix[d]]
        q = sum(int(x["qty"]) for x in rows)
        a = sum(x["order_value"] for x in rows)
        totals.append(
            dict(
                scenario=g,
                day=d,
                symbol=s,
                side="+".join(sorted(set(x["side"] for x in rows))),
                legs=len(rows),
                prev_equity=n,
                qty=q,
                order_value=a,
                weight=a / n,
                participation=q / b["volume"],
                turnover_ratio=a / b["amount"],
                at_10m=q / b["volume"] * 1e7 / n,
                **b,
            )
        )
    totals.sort(key=lambda r: -r["participation"])
    main = [r for r in totals if r["scenario"] == "from2017"]
    heavy = [r for r in main if r["participation"] > 0.10]
    assert sum(x["participation"] > 0.1 for x in detail) == 7 and all(
        r["in_range"] for r in heavy
    )
    print(
        "bars",
        len(bars),
        "main",
        len(main),
        "outside range",
        sum(1 - x["in_range"] for x in main),
        "split",
        sum(r["legs"] > 1 for r in main),
    )
    for x in heavy:
        print(
            x["day"],
            x["symbol"],
            x["name"],
            x["side"],
            x["legs"],
            *[
                round(x[k], 6)
                for k in "prev_equity qty order_value weight volume amount vwap participation turnover_ratio at_10m".split()
            ],
        )
    for x in sorted(totals, key=lambda x: x["day"]):
        if (
            x["symbol"] == "601298.SSE"
            and x["day"].startswith("2026")
            and x["scenario"] in ("from2017", "from2026", "from2025")
        ):
            print(
                x["scenario"],
                x["day"],
                x["qty"],
                round(x["prev_equity"], 2),
                x["volume"],
                round(x["participation"], 6),
                round(x["order_value"], 2),
            )
    for g in sorted(nav):
        a = [x for x in totals if x["scenario"] == g]
        print(
            g,
            len(a),
            sum(x["participation"] > 0.10 for x in a),
            round(a[0]["participation"], 5),
            a[0]["symbol"],
            a[0]["day"],
        )
    print(
        "same exposure at 10m",
        sum(x["at_10m"] > 0.1 for x in main),
        max(x["at_10m"] for x in main),
        "peak",
        max(nav["from2017"]),
    )
    print("median, p95", np.quantile([x["participation"] for x in main], [0.50, 0.95]))
    write(root / "details.csv", detail)
    write(root / "stockdays.csv", totals)
    write(root / "over10.csv", heavy)
    target = root / Path(__file__).name
    assert not target.exists()
    shutil.copyfile(__file__, target)
    with (root / "inputs.json").open("x") as f:
        json.dump(
            dict(
                archive=PIN,
                db=inp["offline"]["cn/ashare_pit.duckdb"],
                tail=files,
                release=design["manifest"],
                args=sys.argv,
                code=digest(target),
                python=sys.version,
                duckdb=duckdb.__version__,
                numpy=np.__version__,
            ),
            f,
            indent=2,
        )


if __name__ == "__main__":
    audit(*map(Path, sys.argv[1:]))
