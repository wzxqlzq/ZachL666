"""CSI300 fixed candidate search. Every sleeve uses its actual cash allocation."""

from pathlib import Path
from collections import defaultdict
from zipfile import ZipFile
from io import BytesIO
from math import fsum
import json
import csv
import sys
import shutil
import gzip
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.dual import frozen
from studies.cn_cross.experiments.replay import ROOT, CODE, REF, PIT_SHA, history
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.experiments.drawdown import write, INITIAL
from studies.cn_cross.strategies.pursuit import PLANS, portfolios, AccountBook
from studies.cn_cross.validation.pursuit_audit import audit
from studies.cn_cross.validation.refill import Inputs
from studies.cn_cross.validation.metrics import performance, rolling
from vnpy_research.config import parse_config
from vnpy_research.data.pit import verify as verify_pit
from vnpy_research.reporting import write_json

PIN25 = "f195acc7208f85d87388cbcd727d1d71667be409cafdb200a135c718cd0925ce"
CHECK = {
    "N": "N110",
    "F05": "G101001",
    "L05": "G111101",
    "U05": "UH22",
    "C20R100": "US",
}
REFS = dict(B="cap_v1", D="r4_v1", F="tw_v1")


def prepare(root, data):
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    pack = ROOT / "025/CSI300_split.zip"
    assert digest(pack) == PIN25
    with ZipFile(pack) as z:
        inputs = json.loads(z.read("inputs.json"))
        parent = json.loads(z.read("design.json"))
    raw = parent["config"]
    assert digest(data / "manifest.json") == PIT_SHA and raw == json.loads(
        (CODE / "experiments/config.json").read_bytes()
    )
    for folder in ("experiments", "strategies", "validation", "references"):
        shutil.copytree(
            CODE / folder,
            root / "source" / folder,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    write_json(
        root / "design.json",
        dict(
            pin=PIN25,
            pools=REFS,
            policies=PLANS,
            strategies=portfolios(),
            config=raw,
            argv=sys.argv,
            python=sys.version,
            numpy=np.__version__,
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

    return h, v, calendar


def check_old(k, m, b, controls):
    if m == "FS":
        with frozen("016") as z:
            data = z.read(f"audit/FS100_{k}.npz")
        mapping = dict(
            nav="nav",
            cash="cash",
            names="names",
            effective="effective",
            gross="gross",
            largest="top1",
        )
        parent = "016"
    elif CHECK.get(m):
        with ZipFile(ROOT / "025/CSI300_split.zip") as z:
            data = z.read(f"daily/{k}_{CHECK[m]}.npz")
        mapping = dict(nav="nav")
        parent = "025"
    else:
        return
    with np.load(BytesIO(data)) as a:
        for field, old in mapping.items():
            error = float(
                np.max(np.abs(a[old] - np.array([x[field] for x in b.daily])))
            )
            assert error < 1.0e-5, (k, m, field, error)
            controls.append(
                dict(
                    case=k,
                    mode=m,
                    source=parent,
                    field=field,
                    max_error=error,
                    days=len(b.daily),
                )
            )


def sleeve(
    env, k, m, n, tickets, checks, controls, scene="normal", drop=(), double=False
):
    h, v, calendar = env
    rate = 0.001 if double else 0.0005
    policy = dict(PLANS[m], initial=INITIAL / n, fee=rate, slip=rate)
    pool = v.pools[REFS[k]]
    if drop:
        pool = [x.difference(drop) for x in pool]
    assert abs(n * policy["initial"] - INITIAL) < 1e-6
    b = AccountBook(h, v, policy, pool).run(calendar)
    result = audit(v, k, policy, pool, b.daily, b.fills)
    assert not result["actual_over"]
    checks.append(
        dict(
            scene=scene,
            case=k,
            mode=m,
            n=n,
            removed="|".join(drop),
            cost=rate,
            **result,
        )
    )
    if n == 1 and scene == "normal":
        check_old(k, m, b, controls)
    profit = defaultdict(float)
    for x in b.done:
        profit[x["symbol"]] += x["net"]
    assert not set(profit).intersection(drop)
    for x in b.fills:
        tickets.writerow(
            [
                scene,
                k,
                m,
                n,
                x["day"],
                x["symbol"],
                x["layer"],
                x["side"],
                x["qty"],
                x["price"],
                x["signal"],
                x["reason"],
            ]
        )
    return dict(
        nav=np.array([x["nav"] for x in b.daily]),
        marked=b.marked,
        pnl=profit,
        entries=len(b.done),
        adds=sum(x["layers"] > 1 for x in b.done),
        fees=fsum(x["fee"] for x in b.fills),
        firstpnl=fsum(x["first"] for x in b.done),
        addpnl=fsum(x["adds"] for x in b.done),
        offered=sum(x["offered"] for x in b.daily),
        rejected=sum(x["rejected"] for x in b.daily),
    )


def merge(key, books, days):
    nav = np.r_[INITIAL, sum(x["nav"] for x in books)]
    r = np.diff(nav) / nav[:-1]
    total = defaultdict(float)
    for account in books:
        for s, g in account["pnl"].items():
            total[s] += g
    assert abs(sum(total.values()) - nav[-1] + INITIAL) < 1.0e-5
    contrib = sorted(total.items(), key=lambda x: (-x[1], x[0]))
    assert len(contrib) > 3 and contrib[2][1] > 0
    row = dict(strategy=key, **performance(nav, r))
    for label, i, j in [("pre", 0, 1217), ("post", 1217, len(days))]:
        stage = performance(nav[i : j + 1], r[i:j])
        for f in ("sharpe", "annual", "drawdown"):
            row[label + "_" + f] = stage[f]
    cols = "entries adds firstpnl addpnl offered rejected fees".split()
    for c in cols:
        row[c] = sum(b[c] for b in books)
    assert abs(row["firstpnl"] + row["addpnl"] - nav[-1] + INITIAL) < 1.0e-5
    row["reject"] = row["rejected"] / row["offered"]
    row["added"] = row["adds"] / row["entries"]
    windows = rolling(days, r)
    holding = []
    usage = []
    peak = 0.0
    names = []
    for i, legs in enumerate(zip(*(x["marked"] for x in books), strict=True), 1):
        same = defaultdict(float)
        for leg in legs:
            for s, w in leg.items():
                same[s] += w
        value = fsum(same.values())
        usage.append(value / nav[i])
        names.append(len(same))
        if value:
            holding.append(value**2 / fsum(x * x for x in same.values()))
            peak = max(peak, max(same.values()) / nav[i])
    row.update(
        windows=len(windows),
        rate=sum(v > 1 for _, v in windows) / len(windows),
        peak=peak,
        usage=np.mean(usage),
        names=np.mean(names),
        effective=np.mean(holding),
        winner=contrib[0][0],
        top3="|".join(s for s, _ in contrib[:3]),
        max_profit=contrib[0][1],
        sum_top3=fsum(x[1] for x in contrib[:3]),
        eligible=int(row["drawdown"] >= -0.30),
    )
    return row, nav[1:], contrib


def writer(stream):
    w = csv.writer(stream)
    w.writerow(
        "scene case mode accounts day symbol layer side qty price signal reason".split()
    )
    return w


def run(root, data):
    env = prepare(root, data)
    days = env[1].days[120:]
    checks = []
    controls = []
    scores = []
    cache = {}
    winners = []
    dest = root / "daily"
    dest.mkdir()
    seq = portfolios()
    with gzip.open(root / "fills.csv.gz", "xt", newline="", compresslevel=2) as stream:
        tickets = writer(stream)
        for i, (key, parts) in enumerate(seq.items(), 1):
            with exclusive():
                books = []
                for k, m in parts:
                    idx = k, m, len(parts)
                    if len(parts) > 1 and idx in cache:
                        b = cache[idx]
                    else:
                        b = sleeve(env, k, m, len(parts), tickets, checks, controls)
                        if len(parts) > 1:
                            cache[idx] = b
                    books.append(b)
                row, nav, contrib = merge(key, books, days)
                scores.append(row)
                np.savez_compressed(dest / (key + ".npz"), nav=nav)
                winners.extend(
                    dict(strategy=key, rank=j, symbol=s, net=g)
                    for j, (s, g) in enumerate(contrib[:10], 1)
                )
            if i % 10 == 0 or i == 1 or i == len(seq):
                print(i, key, len(checks), len(controls), flush=True)
    assert len(controls) == 33 and len(scores) == 242 and len(checks) == 234
    for name, rows in [
        ("checks", checks),
        ("controls", controls),
        ("scores", scores),
        ("winners", winners),
    ]:
        write(root / (name + ".csv"), rows)


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
