"""Attribute matched calendar losses and gains using frozen, unmodified books."""

from collections import defaultdict
import csv
import json
from math import ceil
from pathlib import Path
import shutil
import sys
from zipfile import ZipFile

import numpy as np

from studies.manage import verify, digest

PIN = "1825a1166b65d356ba5f3ec73fe10e4a763dcdba5c1330293d644c6060158a21"
ROOT = Path("results/cn_cross")
INITIAL = 10_000_000.0


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write(path, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        w = csv.DictWriter(stream, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def check_inputs(src, run, data):
    assert (
        __debug__
        and run.resolve().parent == ROOT.resolve()
        and run.name.isdigit()
        and not run.is_symlink()
    )
    assert src.resolve() == (ROOT / "004").resolve() and run.resolve() != src.resolve()
    info = json.loads((run / "run.json").read_bytes())
    assert info["study"] == "cn_cross" and info["run"] == run.name
    assert (
        verify("cn_cross")
        == info["references"]
        == json.loads((src / "run.json").read_bytes())["references"]
    )
    bundle = src / "CSI300_cross_risk.zip"
    assert digest(bundle) == PIN
    with ZipFile(bundle) as z:
        entries = z.read("SHA256SUMS").decode().splitlines()
    for line in entries:
        sha, path = line.split("  ", 1)
        assert digest(Path(path)) == sha, path
    inputs = json.loads((src / "inputs.json").read_bytes())
    assert digest(src / "bars.npy") == inputs["bar_sha"]
    assert (
        data == Path(inputs["data"])
        and digest(data / "manifest.json") == inputs["manifest"]
    )
    plan = json.loads((src / "design.json").read_bytes())
    assert len(plan["risk_bp"]) == 5
    stamps = dict(
        argv=sys.argv,
        source_run=src.name,
        archive=PIN,
        files=len(entries),
        python=sys.version,
        numpy=np.__version__,
        plan_sha=digest(run / "plan.md"),
        bars=inputs["bar_sha"],
        pit=inputs["manifest"],
        code=digest(Path(__file__)),
        risk_bp=plan["risk_bp"],
    )
    (run / "inputs.json").write_text(json.dumps(stamps, indent=2))
    return inputs, plan["risk_bp"]


def book(folder, days, raw, actions):
    curve = read(folder / "equity_curve.csv")
    assert days[1:] == [r["time"][:10] for r in curve]
    eq = np.array([INITIAL] + [float(r["equity"]) for r in curve])
    mv = np.array([0.0] + [float(r["market_value"]) for r in curve])
    cash = np.array(
        [INITIAL] + [float(r["cash"]) + float(r["receivable"]) for r in curve]
    )
    holdings = np.array([0] + [int(r["positions"]) for r in curve])
    idx = {d: i for i, d in enumerate(days)}
    ex = read(folder / "entitlements.csv")
    assert all(a["kind"] == "ex" and a["day"] == a["ex"] for a in ex)
    events = {(r["symbol"], idx[r["day"]]): r for r in ex}
    assert len(events) == len(ex)
    trades = read(folder / "trades.csv")
    profits = np.zeros((len(trades), len(days)))
    values = np.zeros_like(profits)
    loc = {}
    basis = {}
    exits = {}
    for j, t in enumerate(trades):
        s = t["symbol"]
        a = idx[t["entry_time"][:10]]
        b = idx[t["exit_time"][:10]] if t["status"] == "CLOSED" else len(days)
        key = (s, a)
        assert key not in loc and a < b and float(t["rights_cost"]) == 0
        loc[key] = j
        exits[key] = b
        units = int(t["entry_shares"])
        mark = float(t["entry_price"])
        cost = units * mark * 1.0005
        basis[key] = cost
        div = 0.0
        for i in range(a, min(b + 1, len(days))):
            event = events.pop((s, i), None)
            if event:
                assert i > a
                mark = round(mark * actions[s, days[i]], 10)
                units += int(event["shares_added"])
                div += float(event["dividend"])
            if i == b:
                profits[j, i:] = units * float(t["exit_price"]) * 0.9995 + div - cost
                break
            quote = raw[s][i]
            if quote[4] > 0:
                mark = float(quote[3])
            values[j, i] = units * mark
            profits[j, i] = values[j, i] + div - cost
        assert units == int(t["shares"]) and abs(div - float(t["dividends"])) < 1e-6
        assert abs(profits[j, -1] - float(t["net_pnl"])) < 1e-6, (key, t)
    assert not events
    positions = (values > 0).sum(axis=0)
    assert np.array_equal(positions, holdings)
    equity = INITIAL + profits.sum(axis=0)
    market = values.sum(axis=0)
    err = max(
        abs(equity - eq).max(),
        abs(market - mv).max(),
        abs(equity - market - cash).max(),
    )
    assert err < 1e-5, err
    return dict(
        eq=eq,
        pnl=profits,
        values=values,
        loc=loc,
        basis=basis,
        exits=exits,
        error=float(err),
    )


def worst(levels, start, stop):
    """Start is the baseline close. Drawdown spans (peak, trough]."""
    x = levels[start : stop + 1]
    dd = x / np.maximum.accumulate(x) - 1
    trough = int(dd.argmin())
    peak = int(np.flatnonzero(x[: trough + 1] == x[: trough + 1].max())[-1])
    return start + peak, start + trough, dd


def profile(levels, days, start, stop):
    i, j, dd = worst(levels, start, stop)
    rec = np.flatnonzero(levels[j + 1 :] >= levels[i])
    recovery = j + 1 + rec[0] if len(rec) else None
    rates = levels[start + 1 : stop + 1] / levels[start:stop] - 1
    tail = np.sort(rates)[: ceil(len(rates) * 0.05)]
    old = levels / np.maximum.accumulate(levels) - 1
    return dict(
        peak=days[i],
        trough=days[j],
        recovered=days[recovery] if recovery is not None else "",
        peak_to_low=j - i,
        low_to_recovery=int(recovery - j) if recovery is not None else "",
        mdd=dd.min(),
        carried=old[start + 1 : stop + 1].min(),
        rms=np.sqrt(np.mean(dd[1:] ** 2)),
        tail5=tail.mean(),
        worst20=(levels[start + 20 : stop + 1] / levels[start : stop - 19] - 1).min(),
        total=levels[stop] / levels[start] - 1,
    )


def split_contributions(x, y, days, i, j, meta):
    info = []
    sums = defaultdict(float)
    for key in sorted(x["loc"].keys() | y["loc"].keys()):
        s, entry = key
        if entry > j:
            continue
        ax, bx = x["loc"].get(key), y["loc"].get(key)

        def data(book, ix, key=key):
            if ix is None:
                return 0.0, 0.0, 0.0, ""
            v = book["pnl"][ix]
            cost = book["basis"][key]
            end = book["exits"][key]
            return (
                cost / book["eq"][i],
                (v[j] - v[i]) / cost,
                book["values"][ix, i] / book["eq"][i],
                days[end] if end < len(days) else "open",
            )

        wx, rx, vx, dx = data(x, ax)
        wy, ry, vy, dy = data(y, bx)
        a, b = wx * rx, wy * ry
        if a == b == vx == vy == 0:
            continue
        timing = size = new_x = new_y = 0.0
        if ax is not None and bx is not None:
            timing = (wx + wy) / 2 * (rx - ry)
            size = (wx - wy) / 2 * (rx + ry)
        elif ax is not None:
            new_x = a
        else:
            new_y = b
        assert abs(timing + size + new_x - new_y - a + b) < 1e-11
        sums["timing"] += timing
        sums["size"] += size
        sums["only_f"] += new_x
        sums["only_t"] += new_y
        sums["initial_f" if entry <= i else "later_f"] += a
        sums["initial_t" if entry <= i else "later_t"] += b
        info.append(
            dict(
                **meta,
                symbol=s,
                buy=days[entry],
                f_exit=dx,
                t_exit=dy,
                weight_f=vx,
                weight_t=vy,
                profit_f=a,
                profit_t=b,
                delta=a - b,
                timing=timing,
                size=size,
                only_f=new_x,
                only_t=new_y,
            )
        )
    left, right = [q["eq"][j] / q["eq"][i] - 1 for q in (x, y)]
    assert abs(sums["initial_f"] + sums["later_f"] - left) < 1e-10
    assert abs(sums["initial_t"] + sums["later_t"] - right) < 1e-10
    assert (
        abs(
            sums["timing"]
            + sums["size"]
            + sums["only_f"]
            - sums["only_t"]
            - left
            + right
        )
        < 1e-10
    )

    def top3(q):
        return np.sort(q["values"][:, i])[-3:].sum() / q["eq"][i]

    return dict(
        **meta,
        fixed=left,
        turtle=right,
        delta=left - right,
        top3_f=top3(x),
        top3_t=top3(y),
        **{
            k: sums[k]
            for k in (
                "initial_f",
                "later_f",
                "initial_t",
                "later_t",
                "timing",
                "size",
                "only_f",
                "only_t",
            )
        },
    ), info


def main(src, run, data):
    inputs, risks = check_inputs(src, run, data)
    shutil.copyfile(__file__, run / "source/drawdown.py")
    out = run / "tables"
    out.mkdir()
    actions = {
        (r["symbol"], r["ex"]): float(r["multiplier"])
        for r in read(data / "cn_actions.csv")
    }
    days = inputs["days"][-2418:]
    assert len(days) == 2418 and days[0] == "2016-12-30" and days[-1201] == "2021-12-31"
    bars = np.load(src / "bars.npy", mmap_mode="r")
    raw = {s: bars[i, -len(days) :, :] for i, s in enumerate(inputs["symbols"])}
    check = {
        (r["scenario"], r["case"], r["period"]): float(r["drawdown"])
        for r in read(src / "metrics/periods.csv")
    }
    spans = {"all": (0, 2417), "pre": (0, 1217), "post": (1217, 2417)}
    annual = {}
    for y in sorted({d[:4] for d in days[1:]}):
        indices = [i for i, d in enumerate(days) if d.startswith(y)]
        annual[y] = (min(indices) - 1, max(indices))
    profiles, checks, episodes, details, pooled, windows, tracks = (
        [],
        [],
        [],
        [],
        [],
        [],
        [],
    )
    for tag, bp in risks.items():
        for f, t in [("B", "A"), ("D", "C")]:
            pair = f + "-" + t
            x, y = [
                book(src / "accounts" / tag / k, days, raw, actions) for k in (f, t)
            ]
            for k, q in [(f, x), (t, y)]:
                checks.append(
                    dict(
                        bp=bp,
                        case=k,
                        days=len(days) - 1,
                        trades=len(q["loc"]),
                        error=q["error"],
                    )
                )
                for p, (start, stop) in {**spans, **annual}.items():
                    row = profile(q["eq"], days, start, stop)
                    if p in spans:
                        assert abs(row["mdd"] - check[tag, k, p]) < 1e-10
                    profiles.append(dict(bp=bp, case=k, period=p, **row))
                if bp == 100:
                    for p, (start, stop) in spans.items():
                        _, _, dd = worst(q["eq"], start, stop)
                        tracks.extend(
                            dict(case=k, period=p, day=days[i], dd=dd[i - start])
                            for i in range(start, stop + 1)
                        )
            for p, (start, stop) in spans.items():
                for k, q in ((f, x), (t, y)):
                    i, j, _ = worst(q["eq"], start, stop)
                    meta = dict(
                        bp=bp,
                        pair=pair,
                        period=p,
                        anchor=k,
                        peak=days[i],
                        trough=days[j],
                    )
                    result, rows = split_contributions(x, y, days, i, j, meta)
                    episodes.append(result)
                    details.extend(rows)
                for length in (252, 756):
                    gaps = []
                    for end in range(start + length, stop + 1):
                        if end != stop and days[end][:7] == days[end + 1][:7]:
                            continue
                        a, b = [
                            worst(q["eq"], end - length, end)[2].min() for q in (x, y)
                        ]
                        gaps.append(a - b)
                        windows.append(
                            dict(
                                bp=bp,
                                pair=pair,
                                period=p,
                                window=length,
                                end=days[end],
                                fixed=a,
                                turtle=b,
                                gap=a - b,
                            )
                        )
                    gaps = np.array(gaps)
                    pooled.append(
                        dict(
                            bp=bp,
                            pair=pair,
                            period=p,
                            window=length,
                            n=len(gaps),
                            better=int((gaps > 1e-10).sum()),
                            equal=int((abs(gaps) <= 1e-10).sum()),
                            lower=int((gaps < -1e-10).sum()),
                            median=np.median(gaps),
                            average=np.mean(gaps),
                        )
                    )
            del x, y, q
        print("Verified", tag, flush=True)
    for name, rows in [
        ("risk", profiles),
        ("audit", checks),
        ("episodes", episodes),
        ("contributions", details),
        ("pooled", pooled),
        ("windows", windows),
        ("drawdowns", tracks),
    ]:
        write(out / (name + ".csv"), rows)
    print(
        sum(r["trades"] for r in checks),
        sum(r["days"] for r in checks),
        max(r["error"] for r in checks),
    )


if __name__ == "__main__":
    main(*(Path(v) for v in sys.argv[1:]))
