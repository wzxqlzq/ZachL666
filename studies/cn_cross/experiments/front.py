"""Reproduce fixed ATR limits, verify fills twice and seal each replay."""

from pathlib import Path
from zipfile import ZipFile
from io import BytesIO
import json
import sys
import csv
import gzip
import shutil
import numpy as np
import duckdb

from studies.manage import digest, verify
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.experiments.replay import ROOT, CODE, REF, history, PIT_SHA
from studies.cn_cross.experiments.drawdown import write
from studies.cn_cross.strategies.front import MODES, Book, policy
from studies.cn_cross.validation.refill import Inputs
from studies.cn_cross.validation.front_audit import audit
from vnpy_research.config import parse_config
from vnpy_research.data.pit import verify as verify_pit
from vnpy_research.reporting import write_json

PIN = "a5f1597841678e9fe6284f511b189f35718c09fc8870f0641f96fcfde918a2fb"
CHECK = {
    "UE": "equal",
    "UT": "decay",
    "US": "single",
    "FUE": "D",
    "QUE": "Q50",
    "FLE": None,
}


def old():
    file = ROOT / "018/CSI300_dual.zip"
    assert digest(file) == PIN
    return ZipFile(file)


def put(path, rows):
    with gzip.open(path, "xt", encoding="utf-8", newline="", compresslevel=2) as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def run(root, data):
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    with old() as z:
        inputs = json.loads(z.read("inputs.json"))
        parent = json.loads(z.read("design.json"))
    raw = parent["config"]
    pools = parent["pools"]
    assert digest(data / "manifest.json") == PIT_SHA and raw == json.loads(
        (CODE / "experiments/config.json").read_bytes()
    )
    for folder in ("experiments", "references", "validation", "strategies"):
        shutil.copytree(
            CODE / folder,
            root / "source" / folder,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    write_json(
        root / "design.json",
        dict(
            parent=PIN,
            pools=pools,
            config=raw,
            policies={m: policy(m) for m in MODES},
            plan=digest(root / "plan.md"),
            argv=sys.argv,
            python=sys.version,
            numpy=np.__version__,
            duckdb=duckdb.__version__,
            drawdown=0.30,
        ),
    )
    with exclusive():
        verify_pit(data, json.loads((data / "manifest.json").read_bytes()))
        h, _ = history(
            data,
            root,
            parse_config(raw),
            extra_schedules={"tw_v1": REF / "tw_v1/TW8.csv"},
        )
        assert digest(root / "bars.npy") == inputs["bar_sha"]
        assert (
            json.loads((root / "inputs.json").read_bytes())["schedules"]
            == inputs["schedules"]
        )
        v = Inputs(root, data)
        v.ready = {s: (np.cumsum(a[:, 4] > 0) > 55) for s, a in v.px.items()}
        # Restrict the open/high/close quote cache to pool members and possible holdovers.
        calendar = []
        seen = set()
        for i, d in enumerate(sorted(h.sessions), 120):
            for pool in v.pools.values():
                seen.update(pool[i])
            day = v.days[i]
            assert str(d) == day
            q = {
                s: tuple(map(float, (v.px[s][i, 0], v.px[s][i, 1], v.px[s][i, 3])))
                for s in seen
                if v.px[s][i, 4]
            }
            calendar.append((i, day, d, h.sessions[d][0].start, q))
    dest = root / "accounts"
    dest.mkdir()
    tests = []
    controls = []
    order = ["UE", "UT", "US", "FUE", "QUE", "FLE"] + [
        m for m in MODES if m not in CHECK
    ]
    assert len(set(order)) == len(order) == 27
    with old() as z:
        for m in order:
            with exclusive():
                for k, ref in pools.items():
                    folder = dest / m / k
                    folder.mkdir(parents=True)
                    pool = v.pools[ref]
                    acc = Book(h, v, k, m, pool).run(calendar)
                    stats = audit(v, k, policy(m), pool, acc.daily, acc.fills)
                    tests.append(dict(mode=m, case=k, **stats))
                    if CHECK.get(m):
                        name = CHECK[m]
                        with np.load(
                            BytesIO(z.read("audit/" + name + "_" + k + ".npz"))
                        ) as a:
                            for field, current in [
                                ("nav", "nav"),
                                ("cash", "cash"),
                                ("names", "names"),
                                ("effective", "effective"),
                            ]:
                                error = np.max(
                                    np.abs(
                                        a[field]
                                        - np.array([r[current] for r in acc.daily])
                                    )
                                )
                                assert error < 1e-5, (m, k, field, error)
                                controls.append(
                                    dict(
                                        mode=m,
                                        case=k,
                                        source=name,
                                        field=field,
                                        error=error,
                                    )
                                )
                    put(folder / "daily.csv.gz", acc.daily)
                    put(folder / "fills.csv.gz", acc.fills)
                    put(folder / "trades.csv.gz", acc.done)
                    del acc
            print(
                m,
                len(tests),
                sum(r["partials"] for r in tests[-6:]),
                max(r["peak_error"] for r in tests),
            )
    assert len(controls) == 120 and len(tests) == 162
    write(root / "checks.csv", tests)
    write(root / "controls.csv", controls)
    print(
        {
            k: sum(x[k] for x in tests)
            for k in ("days", "buys", "sells", "partials", "actions")
        }
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
