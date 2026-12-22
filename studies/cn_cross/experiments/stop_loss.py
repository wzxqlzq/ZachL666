"""Audit actual fills and attribute booked losses using the signal's original budget."""

from collections import defaultdict
from math import fsum, isclose
import json
from pathlib import Path
import shutil
import sys
from zipfile import ZipFile
import numpy as np

from studies.manage import digest, verify
from studies.cn_cross.experiments.drawdown import read, write, PIN

PARTS = "distance adjustment line breach gap slip fees".split()


def eq(a, b):
    assert isclose(float(a), float(b), rel_tol=1e-10, abs_tol=1e-5), (a, b)


def checked(trade, orders, eqty, prices, indices, events, bp):
    s = trade["symbol"]
    buy = trade["entry_time"][:10]
    end = trade["exit_time"][:10]
    q0, q = int(trade["entry_shares"]), int(trade["shares"])
    x, xb = orders.pop((s, buy, "BUY"))
    y, ys = orders.pop((s, end, "SELL"))
    assert int(x["filled"]) == q0 and int(y["filled"]) == q
    assert ys["reason"] == trade["exit_reason"]
    signal = ys["time"][:10]
    entry_signal = xb["time"][:10]
    budget = float(xb["risk"])
    eq(eqty[entry_signal] * bp / 10000, budget)
    raw = prices[s]
    entry = float(trade["entry_price"])
    fill = float(trade["exit_price"])
    op = float(y["open_price"])
    eq(op, raw[indices[end], 0])
    eq(entry, raw[indices[buy], 0] * 1.0005)
    eq(fill, op * 0.9995)
    initial = float(x["stop"])
    stop = initial
    price = float(ys["price"])
    eq(price, raw[indices[signal], 3])
    threshold = float(ys["channel"])
    assert price <= threshold + 1e-8
    assert not raw[indices[signal] + 1 : indices[end], 4].any()
    for ex, factor in events[s]:
        if buy < ex <= end:
            stop = round(stop * factor, 10)
        if signal < ex <= end:
            threshold = round(threshold * factor, 10)
            price = round(price * factor, 10)
    eq(stop, trade["stop"])
    if ys["reason"] == "fixed_stop":
        eq(threshold, stop)
    fees = float(y["commission"]) + float(x["commission"])
    eq(fees, trade["commission"])
    eq(fees, (entry * q0 + fill * q) * 0.0005)
    parts = dict(
        distance=(entry - initial) * q0,
        adjustment=initial * q0
        - stop * q
        - float(trade["dividends"])
        + float(trade["rights_cost"]),
        line=(stop - threshold) * q,
        breach=(threshold - price) * q,
        gap=(price - op) * q,
        slip=(op - fill) * q,
        fees=fees,
    )
    loss = -float(trade["net_pnl"])
    eq(fsum(parts.values()), loss)
    eq(
        loss,
        entry * q0
        - fill * q
        - float(trade["dividends"])
        + float(trade["rights_cost"])
        + fees,
    )
    return dict(
        symbol=s,
        entry_signal=entry_signal,
        buy=buy,
        signal=signal,
        exit=end,
        reason=ys["reason"],
        units=q0,
        shares=q,
        entry=entry,
        stop=stop,
        trigger=threshold,
        close=price,
        open=op,
        sell=fill,
        budget=budget,
        actual=loss,
        multiple=loss / budget,
        weight=entry * q0 / eqty[entry_signal],
        **parts,
    )


def summarize(rows):
    fixed = [r for r in rows if r["reason"] == "fixed_stop"]
    severe = [r for r in rows if r["multiple"] > 2]
    worst = max(rows, key=lambda r: r["multiple"])
    return dict(
        n=len(rows),
        fixed=len(fixed),
        over=sum(r["multiple"] > 1 for r in rows),
        over2=len(severe),
        over2_fixed=sum(r["reason"] == "fixed_stop" for r in severe),
        over2_dates=len({r["exit"] for r in severe}),
        worst=worst["multiple"],
        ticker=worst["symbol"],
        day=worst["exit"],
        actual=fsum(r["actual"] for r in fixed),
        budget=fsum(r["budget"] for r in fixed),
        **{k: fsum(r[k] for r in fixed) for k in PARTS},
    )


def run(src, out, data):
    assert (
        __debug__
        and out.resolve().parent
        == src.resolve().parent
        == Path("results/cn_cross").resolve()
    )
    assert (
        src == Path("results/cn_cross/004")
        and out.resolve() != src.resolve()
        and not out.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((out / "run.json").read_bytes())["references"]
    )
    target = src / "CSI300_cross_risk.zip"
    assert digest(target) == PIN
    with ZipFile(target) as z:
        for row in z.read("SHA256SUMS").decode().splitlines():
            sha, name = row.split("  ", 1)
            assert digest(Path(name)) == sha
    inputs = json.loads((src / "inputs.json").read_bytes())
    assert digest(src / "bars.npy") == inputs["bar_sha"]
    assert (
        data == Path(inputs["data"])
        and digest(data / "manifest.json") == inputs["manifest"]
    )
    for name in ("drawdown.py", "stop_loss.py"):
        shutil.copyfile(Path(__file__).with_name(name), out / "source" / name)
    bars = np.load(src / "bars.npy", mmap_mode="r")
    idx = {d: i for i, d in enumerate(inputs["days"])}
    prices = {s: bars[j] for j, s in enumerate(inputs["symbols"])}
    events = defaultdict(list)
    for row in read(data / "cn_actions.csv"):
        events[row["symbol"]].append((row["ex"], float(row["multiplier"])))
    for items in events.values():
        items.sort()
    full, summary, cluster, dates = [], [], [], []
    for tag, bp in (("base", 100), ("r050", 50)):
        for k in "ABCD":
            rows = []
            folder = src / "accounts" / tag / k
            eqty = {
                r["time"][:10]: float(r["equity"])
                for r in read(folder / "equity_curve.csv")
            }
            orders = {}
            for order, sig in zip(
                read(folder / "orders.csv"), read(folder / "signals.csv"), strict=True
            ):
                assert (
                    order["signal_time"] == sig["time"]
                    and order["symbol"] == sig["symbol"]
                    and order["side"] == sig["side"]
                )
                if order["status"] == "FILLED":
                    orders[order["symbol"], order["time"][:10], order["side"]] = (
                        order,
                        sig,
                    )
            for r in read(folder / "trades.csv"):
                if r["status"] == "CLOSED":
                    rows.append(
                        dict(
                            bp=bp,
                            case=k,
                            **checked(r, orders, eqty, prices, idx, events, bp),
                        )
                    )
            assert all(key[-1] == "BUY" for key in orders)
            full.extend(rows)
            for term, start in [("all", "2017"), ("post", "2022")]:
                stats = summarize([r for r in rows if r["exit"] >= start])
                eq(stats["actual"], fsum(stats[x] for x in PARTS))
                summary.append(dict(bp=bp, case=k, period=term, **stats))
            for d in sorted({r["exit"] for r in rows if r["multiple"] > 2}):
                g = [r for r in rows if r["exit"] == d and r["multiple"] > 2]
                dates.append(
                    dict(
                        bp=bp,
                        case=k,
                        day=d,
                        count=len(g),
                        amount=sum(r["actual"] for r in g),
                        symbols=" / ".join(x["symbol"] for x in g),
                    )
                )
            if bp == 100 and k in "BD":
                subset = [r for r in rows if "2020-02-03" <= r["exit"] <= "2020-03-13"]
                assert len(subset) == 7 and all(r["actual"] > 0 for r in subset)
                for r in subset:
                    cluster.append(
                        dict(
                            **r,
                            peak=eqty["2019-04-08"],
                            fraction=r["actual"] / eqty["2019-04-08"],
                        )
                    )
    tables = out / "tables"
    tables.mkdir()
    for name, rows in [
        ("closed", full),
        ("summary", summary),
        ("cluster", cluster),
        ("severe_days", dates),
    ]:
        write(tables / (name + ".csv"), rows)
    print(
        json.dumps(
            dict(
                source=PIN,
                argv=sys.argv,
                code=digest(Path(__file__)),
                plan=digest(out / "plan.md"),
                pit=inputs["manifest"],
                bars=inputs["bar_sha"],
                python=sys.version,
                numpy=np.__version__,
                verified_exits=len(full),
                max_error=max(
                    abs(fsum(r[x] for x in PARTS) - r["actual"]) for r in full
                ),
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
