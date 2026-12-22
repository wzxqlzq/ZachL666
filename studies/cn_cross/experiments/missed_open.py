"""Isolate one missed opening auction order. Re-evaluate later entries and cash from scratch."""

import csv
import sys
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


def run(root, data, archive):
    parent = ROOT / "041"
    sig, hashes = seal(parent)
    assert sig == CHECK and digest(archive) == PIN and __debug__
    write_json(root / "parent.json", dict(parent="041", pin=sig, files=hashes))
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
        # For this unheld symbol suppress only the triggering close signal.
        # Every other day's eligibility, including the next close, is unmodified.
        vv = copy(v)
        vv.pools = dict(v.pools)
        w = list(v.pools[REFS["B"]])
        w[i] = w[i].difference({s})
        vv.pools[REFS["B"]] = w
        for tag, context in [("control", env), ("miss", (h, vv, cal, signals, base))]:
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
            method="miss one opening buy by suppressing only its prior close trigger",
        ),
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
