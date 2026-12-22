"""Separate the number of layers from the capital available to the initial entry."""

import json
import gzip
import shutil
import sys
from pathlib import Path
from math import isclose
from zipfile import ZipFile
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.replay import ROOT, CODE, REF, PIT_SHA, history
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.experiments.front import put
from studies.cn_cross.experiments.drawdown import write
from studies.cn_cross.strategies.front import Book, policy
from studies.cn_cross.validation.front_audit import audit
from studies.cn_cross.validation.refill import Inputs
from vnpy_research.config import parse_config
from vnpy_research.data.pit import verify as verify_pit
from vnpy_research.reporting import write_json

PIN = "ee8092eb144f27b583bfa219f87c768a1167588a0d6752f8d183b4f02a3ef0dd"
CONTROL = dict(U405="UE", L405="LE", U215="UB", L215="LB")


def shape(mode):
    if mode in CONTROL:
        return policy(CONTROL[mode])
    count = int(mode[1])
    pct = int(mode[2:])
    parts = [pct / 20] + [(20 - pct) / (20 * (count - 1))] * (count - 1)
    return dict(
        layered=mode[0] == "L",
        anchor=True,
        risks=[x * 0.01 for x in parts],
        caps=[x * 0.2 for x in parts],
    )


def run(root, data):
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    pack = ROOT / "020/CSI300_front.zip"
    assert digest(pack) == PIN
    with ZipFile(pack) as z:
        inputs = json.loads(z.read("inputs.json"))
        parent = json.loads(z.read("design.json"))
        for f in [
            "strategies/front.py",
            "validation/front_audit.py",
            "experiments/front.py",
        ]:
            assert (CODE / f).read_bytes() == z.read("source/" + f)
    raw = parent["config"]
    pools = parent["pools"]
    assert digest(data / "manifest.json") == PIT_SHA
    modes = {
        f"{stop}{count}{pct:02d}": shape(f"{stop}{count}{pct:02d}")
        for stop in "UL"
        for count in (2, 4)
        for pct in [5, 10, 12, 15, 18]
    }
    for mode, plan in modes.items():
        assert plan["anchor"] and plan["layered"] == (mode[0] == "L")
        assert len(plan["caps"]) == int(mode[1]) and len(set(plan["caps"][1:])) == 1
        assert isclose(sum(plan["caps"]), 0.20) and isclose(
            plan["caps"][0], int(mode[2:]) / 100
        )
        assert all(
            isclose(w, 20 * r) for w, r in zip(plan["caps"], plan["risks"], strict=True)
        )
    for name in ("experiments", "strategies", "validation", "references"):
        shutil.copytree(
            CODE / name,
            root / "source" / name,
            ignore=shutil.ignore_patterns("__pycache__", "front_shape.py"),
        )
    write_json(
        root / "design.json",
        dict(
            parent=PIN,
            pools=pools,
            policies=modes,
            config=raw,
            argv=sys.argv,
            python=sys.version,
            plan=digest(root / "plan.md"),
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

    with ZipFile(pack) as z:
        for m in list(CONTROL) + [i for i in modes if i not in CONTROL]:
            with exclusive():
                for k, ref in pools.items():
                    folder = dest / m / k
                    folder.mkdir(parents=True)
                    pool = v.pools[ref]
                    acc = Book(h, v, k, "UE", pool)
                    acc.p = modes[m]
                    acc.run(calendar)
                    tests.append(
                        dict(
                            mode=m,
                            case=k,
                            **audit(v, k, modes[m], pool, acc.daily, acc.fills),
                        )
                    )
                    for name, rows in [
                        ("daily", acc.daily),
                        ("fills", acc.fills),
                        ("trades", acc.done),
                    ]:
                        f = folder / (name + ".csv.gz")
                        put(f, rows)
                        if m in CONTROL:
                            assert gzip.decompress(f.read_bytes()) == gzip.decompress(
                                z.read(f"accounts/{CONTROL[m]}/{k}/{name}.csv.gz")
                            )
                            controls.append(
                                dict(
                                    mode=m,
                                    case=k,
                                    account=CONTROL[m],
                                    table=name,
                                    rows=len(rows),
                                    equal=1,
                                )
                            )
                    del acc
            print(m, len(tests), len(controls), flush=True)
    assert len(controls) == 72 and len(tests) == 120
    write(root / "controls.csv", controls)
    write(root / "checks.csv", tests)


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
