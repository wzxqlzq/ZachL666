"""Test two successive missed opening orders, then check the entire resulting ledger. Re-evaluate later entries and cash from scratch."""

import csv
import sys
import json
import os
import duckdb
import shutil
from copy import copy
from pathlib import Path
from io import StringIO, BytesIO
from zipfile import ZipFile
import numpy as np
from studies.cn_cross.experiments.adaptive import inputs, grid, trial, REFS
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.open_limits import PIN
from studies.manage import digest
from vnpy_research.reporting import write_json

CHECK = "25f04d3cb4167b138a1f3083c2368edbc803da0f907b81cfae85cd9f06de4f94"
FOLLOWUP = "c3909cab2fa0de34630fc15d6d230962c35b1b3c4c5a7efd3da7984109034d86"


def run(root, data, archive, dbfile):
    prior = ROOT / "042"
    assert seal(prior)[0] == FOLLOWUP
    extra = read(prior / "delta.csv")
    assert [
        (x["day"], x["symbol"])
        for x in extra
        if x["delta"] == "added" and x["side"] == "BUY"
    ] == [("2025-07-23", "601868.SSE")] * 2
    dbsha = digest(dbfile)
    assert (
        dbsha
        == json.loads((data / "inputs.json").read_bytes())["offline"][
            "cn/ashare_pit.duckdb"
        ]
    )
    db = duckdb.connect(
        str(dbfile),
        read_only=True,
        config={"threads": "1", "temp_directory": os.environ["TMPDIR"]},
    )
    result = db.execute(
        """select cast(trade_date as varchar) as day,preclose,open,high,low,close from bars where security_id='CN:SSE:601868' and trade_date between '2025-07-18' and '2025-07-29' order by 1"""
    )
    quotes = [
        dict(zip([x[0] for x in result.description], r, strict=True))
        for r in result.fetchall()
    ]
    db.close()
    write(root / "prices.csv", quotes)
    from studies.cn_cross.experiments.open_limits import price

    assert [x["day"] for x in quotes if x["open"] == price(x["preclose"], 110)] == [
        "2025-07-21",
        "2025-07-22",
        "2025-07-23",
    ]
    assert quotes[3]["close"] < quotes[3]["high"]
    print(quotes[3])

    parent = ROOT / "041"
    sig, hashes = seal(parent)
    assert sig == CHECK and digest(archive) == PIN and __debug__
    write_json(
        root / "parent.json",
        dict(parent="041", pin=sig, files=hashes, followup=FOLLOWUP, db=dbsha),
    )
    rows = read(parent / "audit.csv")
    hit = [x for x in rows if x["open_at"] == "1" and x["side"] == "BUY"]
    assert len(hit) == 2 and all(x["locked"] == "1" for x in hit)
    assert {(x["signal"], x["day"], x["symbol"], x["qty"]) for x in hit} == {
        ("2025-07-21", "2025-07-22", "601868.SSE", "100")
    }
    design = grid()
    with ZipFile(archive) as z:
        with np.load(BytesIO(z.read("038/reset_nav.npz"))) as nv:
            old = {x["strategy"]: nv["2017_" + x["strategy"]] for x in hit}
    env = inputs(root, data, design)
    h, v, cal, signals, base = env
    out = []
    checks = []
    paths = {}
    orders = []
    diff = []
    fields = (
        "scenario strategy day symbol entry signal side layer qty price reason".split()
    )
    for event in hit:
        k = event["strategy"]
        sigday, s, day = event["signal"], event["symbol"], event["day"]
        i = v.ix[sigday]
        cut = v.ix[day] - 120
        assert i + 1 == v.ix[day] and v.px[s][i, 4] > 0 and v.px[s][i + 1, 4] > 0
        assert s in v.pools[REFS["B"]][i] and s in v.pools[REFS["B"]][i + 1]
        expected = [[r[n] for n in fields[2:]] for r in rows if r["strategy"] == k]
        assert all(x[0] != sigday or x[1] != s for x in expected)
        # Remove exactly the two preceding triggers for the unheld stock.
        # The second trigger was confirmed independently in 042.
        vv = copy(v)
        vv.pools = dict(v.pools)
        w = list(v.pools[REFS["B"]])
        w[i] = w[i].difference({s})
        w[i + 1] = w[i + 1].difference({s})
        vv.pools[REFS["B"]] = w
        for tag, context in [
            ("control", env),
            ("two_missed", (h, vv, cal, signals, base)),
        ]:
            buffer = StringIO()
            stats, check, _, nav, _, _ = trial(
                context, k, design[k], tag, (), csv.writer(buffer)
            )
            trades = list(csv.reader(StringIO(buffer.getvalue())))
            orders.extend(dict(zip(fields, x, strict=True)) for x in trades)
            checks.append(check)
            actual = [x[2:] for x in trades]
            changed_before = [x for x in actual if x[0] < day]
            assert changed_before == [x for x in expected if x[0] < day]
            assert np.array_equal(nav[:cut], old[k][:cut])
            if tag == "control":
                assert np.array_equal(nav, old[k]) and actual == expected
            else:
                assert [x for x in actual if x[0] == day] == [
                    x for x in expected if x[0] == day and x[1] != s
                ]
                for side, first, second in [
                    ("removed", expected, actual),
                    ("added", actual, expected),
                ]:
                    for x in first:
                        if x not in second:
                            diff.append(
                                dict(
                                    strategy=k,
                                    delta=side,
                                    **dict(zip(fields[2:], x, strict=True)),
                                )
                            )
            paths[tag + "_" + k] = nav
            out.append(
                dict(
                    strategy=k,
                    scenario=tag,
                    **{n: stats[n] for n in ["annual", "drawdown", "sharpe"]},
                    nav=nav[-1],
                    orders=len(trades),
                    diff=nav[-1] - old[k][-1],
                )
            )
            print(out[-1])
    write(root / "compare.csv", out)
    write(root / "orders.csv", orders)
    verified = {
        (r["strategy"], r["day"], r["symbol"], r["side"])
        for r in rows
        if r["open_at"] == "0"
    }
    unknown = [
        x
        for x in orders
        if x["scenario"] == "two_missed"
        and (x["strategy"], x["day"], x["symbol"], x["side"]) not in verified
    ]
    if unknown:
        write(root / "additional.csv", unknown)
    print("unchecked executions", len(unknown))
    write(root / "delta.csv", diff)
    write(root / "audit.csv", checks)
    with (root / "nav.npz").open("xb") as f:
        np.savez_compressed(f, **paths)
    dst = root / "source/experiments" / Path(__file__).name
    assert not dst.exists()
    shutil.copyfile(__file__, dst)
    write_json(
        root / "case.json",
        dict(
            archive=PIN,
            args=sys.argv,
            source=digest(dst),
            order=hit,
            method="miss both auction entries by suppressing the two prior close triggers for an unheld stock",
        ),
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
