"""Cross-check C equity, fees, fills, previous-day signals and individual trades from the frozen choice."""

import json, math, shutil, sys, statistics
from pathlib import Path
from types import SimpleNamespace as NS
import numpy as np
from ..experiments.goal import (
    ROOT,
    BASE,
    Sim,
    load,
    baseinfo,
    matrix,
    RANK,
    SIGNAL,
    EXIT,
    RESULTS,
)
from ..experiments.market import rows, save
from ..experiments.ndx_v9 import sha
from ..experiments.fees import fees
from ..experiments.engine import stats
from ..experiments.report import table


def replay(m, cfg, out, sim, h):
    rank, entry, top, reg, ex, sl, risk = cfg
    prices = m["tape"]
    days = m["days"]
    syms = m["syms"]
    signal = m["signals"][SIGNAL.index(entry)]
    rr = m["ranks"][RANK.index(rank)]
    market = m["markets"][reg]
    book = {}
    cash = 60000.0
    nav = []
    orders = []
    rounds = []
    ledger = []
    divs = []
    watch = []
    peak = 60000.0
    max_error = 0.0
    recycle = 0
    check = sim.run(cfg).copy()

    def finish(s, d, p, flow, reason):
        rounds.append(
            dict(
                symbol=syms[s],
                opened=days[p.i],
                end=d,
                reason=reason,
                qty=p.q,
                days=(d - days[p.i]).days,
                pnl=flow - p.cost + p.div,
            )
        )

    def fill(s, p, i, side, why, sd, q, op):
        price = op * (1.0005 if side == "BUY" else 0.9995)
        charge = sum(fees(days[i], q, q * price, side).values())
        flow = (-1 if side == "BUY" else 1) * price * q - charge
        if side == "BUY" and -flow > cash:
            return None
        assert sd < i and q > 0
        orders.append(
            dict(
                date=days[i],
                symbol=syms[s],
                side=side,
                signal=days[sd],
                reason=why,
                qty=q,
                price=price,
                fee=charge,
                slippage=q * abs(price - op),
                flow=flow,
            )
        )
        return flow

    for i, d in enumerate(days):
        sold = set()
        for s in list(book):
            p = book[s]
            b = prices[i, s]
            if b[4]:
                amt = p.q * b[4]
                divs.append(dict(date=d, symbol=syms[s], amount=amt, reason="dividend"))
                p.div += amt
                cash += amt
            if b[6] >= 0:
                assert b[7] != 2 and syms[s] != "YHOO.NASDAQ"
                amount = p.q * b[6]
                cash += amount
                divs.append(
                    dict(date=d, symbol=syms[s], amount=amount, reason="settlement")
                )
                finish(s, d, p, amount, "settlement")
                del book[s]
            elif b[0] > 0 and not b[5] and p.exit:
                flow = fill(s, p, i, "SELL", p.exit, p.sd, p.q, b[0])
                finish(s, d, p, flow, p.exit)
                cash += flow
                del book[s]
                sold.add(s)
        if i > 0 and market[i - 1] > 0:
            prev = i - 1
            by = sorted(
                [s for s in range(len(syms)) if math.isfinite(rr[prev, s])],
                key=lambda s: -float(rr[prev, s]),
            )[:top]
            picks = [s for s in by if signal[prev, s]][:8]
            watch.append(
                dict(
                    signal=days[prev],
                    execution=d,
                    regime=market[prev],
                    eligible=" ".join(syms[s] for s in picks),
                )
            )
            for s in picks:
                if len(book) == 4:
                    break
                f = prices[prev, s]
                b = prices[i, s]
                if s in book or b[0] <= 0 or b[5] or b[7] != 1:
                    continue
                assert f[7] == 1 and f[8] > 0
                w = -risk if risk < 0 else min(0.33, risk * f[3] / (2 * f[8]))
                q = math.floor(w * nav[-1] / f[3])
                if q == 0:
                    continue
                flow = fill(s, None, i, "BUY", entry, prev, q, b[0])
                if flow is None:
                    continue
                if s in sold:
                    recycle += 1
                book[s] = NS(
                    q=q,
                    mark=b[0],
                    price=orders[-1]["price"],
                    i=i,
                    peak=orders[-1]["price"],
                    stop=orders[-1]["price"] - sl * f[8],
                    exit=None,
                    div=0.0,
                    cost=-flow,
                )
                cash += flow
        assert cash >= 0 and len(book) <= 4
        for s, p in book.items():
            b = prices[i, s]
            if b[0] == 0 or b[5]:
                continue
            p.mark = b[3]
            p.peak = max(p.mark, p.peak)
            if ex.startswith("low"):
                hit = b[2] < b[9 + EXIT.index(ex)]
            elif ex.startswith("ma"):
                hit = b[3] < b[9 + EXIT.index(ex)]
            elif ex.startswith("trail"):
                hit = b[3] < p.peak - float(ex[5:]) * b[8]
            else:
                hit = b[3] > b[17 + EXIT.index(ex) - 11]
            if not p.exit:
                p.exit = (
                    "stop"
                    if b[2] < p.stop
                    else "market"
                    if market[i] < 0
                    else ex
                    if hit
                    else None
                )
                p.sd = i
        eq = cash + sum(p.q * p.mark for p in book.values())
        nav.append(eq)
        peak = max(peak, eq)
        max_error = max(max_error, abs(eq - sim.nav[i]))
        assert max_error < 0.00001, (d, eq, sim.nav[i])
        ledger.append(
            dict(
                date=d,
                equity=eq,
                cash=cash,
                gross=1 - cash / eq,
                drawdown=eq / peak - 1,
                names=len(book),
                held=" ".join(syms[s] for s in book),
                ndx=m["ndx"][i],
            )
        )
    for s, p in book.items():
        finish(s, d, p, p.q * p.mark, "open")
    assert abs(sum(r["pnl"] for r in rounds) + 60000 - nav[-1]) < 0.00001
    closed = [r for r in rounds if r["reason"] != "open"]
    assert len(closed) == int(check[9])
    x = stats(nav, nav, 60000.0)
    assert abs(check[0] - x["sharpe"]) < 1e-9 and abs(check[1] - x["mdd"]) < 1e-9
    assert x["sharpe"] > 1 and x["mdd"] >= -0.3
    important = sorted(closed, key=lambda r: -r["pnl"])[:5]
    for name, a in [
        ("orders", orders),
        ("trades", rounds),
        ("daily", ledger),
        ("income", divs),
        ("signals", watch),
    ]:
        rows(out / (name + ".csv"), a)
    costs = sum(t["fee"] for t in orders)
    slippage = sum(t["slippage"] for t in orders)
    diag = dict(
        start=days[0],
        end_date=days[-1],
        days=len(days),
        **x,
        closed=len(closed),
        fills=len(orders),
        wins=sum(t["pnl"] > 0 for t in closed),
        exposure=statistics.mean(r["gross"] for r in ledger),
        peak_exposure=max(r["gross"] for r in ledger),
        max_names=max(r["names"] for r in ledger),
        fees=costs,
        slip=slippage,
        income=sum(a["amount"] for a in divs),
        max_error=max_error,
        roundtrips=recycle,
        top5=important,
    )
    for key, slip, delay in [
        ("standard", 5, 0),
        ("double", 10, 0),
        ("buy_lag", 5, 1),
        ("ndx", 0, 0),
    ]:
        if key == "ndx":
            arr = m["ndx"].tolist()
        else:
            sim.run(cfg, slip, delay)
            arr = sim.nav.tolist()
        diag[key] = stats(arr, arr, 60000.0)
    for count in [252, 756]:
        ratios = np.array(nav[count:]) / nav[:-count] - 1
        ix = m["ndx"][count:] / m["ndx"][:-count] - 1
        diag["rolling" + str(count)] = dict(
            n=len(ix),
            worst=float(min(ratios)),
            best=float(max(ratios)),
            wins=int(sum(ratios > 0)),
            beat=int(sum(ratios > ix)),
        )
    annual = []
    for y in sorted({v.year for v in days}):
        ids = [j for j, v in enumerate(days) if v.year == y]
        w = [nav[j] for j in ids]
        start = nav[ids[0] - 1] if ids[0] else 60000.0
        ix = m["ndx"][ids[0] - 1] if ids[0] else 60000.0
        annual.append(
            dict(
                year=y,
                days=len(w),
                **stats(w, w, start),
                index=m["ndx"][ids[-1]] / ix - 1,
            )
        )
    rows(out / "years.csv", annual)
    save(out / "stats.json", diag)
    print(out.name, x, diag["double"], diag["buy_lag"], max_error, flush=True)


def main():
    root, old, training, test, out = map(Path, sys.argv[1:])
    assert out.parent.resolve() == ROOT / "results/futu_turtle"
    win = json.loads((test / "winner.json").read_text())
    lock = json.loads((training / "lock.json").read_text())
    assert (
        lock["source"]
        == baseinfo()
        == json.loads((test / "params.json").read_text())["source"]
    )
    assert sha(training / "lock.json") in (test / "command.txt").read_text()
    assert win["train"] == lock["queue"][win["attempt"] - 1]
    tested = table(test / "tested.csv")
    assert len(tested) == win["attempt"]
    for idx, r in enumerate(tested):
        assert int(r["id"]) == lock["queue"][idx]["id"]
        assert (float(r["sharpe"]) > 1 and float(r["mdd"]) >= -0.3) == (
            idx == len(tested) - 1
        )
    cfg = win["train"]["cfg"]
    shutil.copytree(BASE, out / "code")
    save(
        out / "checks.json",
        dict(
            sources=baseinfo(),
            lock_sha=sha(training / "lock.json"),
            grid_sha=sha(training / "grid.csv.gz"),
            tried=lock["tried"],
            passed=lock["passed"],
            eligible=lock["eligible"],
            validation_comparisons=len(tested),
            win=win,
        ),
    )
    for phase in ("train", "validation"):
        folder = out / phase
        folder.mkdir()
        h, pools = load(root, old, phase == "train")
        m = matrix(h, pools)
        sim = Sim(folder, m)
        result = sim.run(cfg)
        expected = win["train"]["metrics"] if phase == "train" else win["validation"]
        for a, k in zip(result, RESULTS):
            assert abs(a - expected[k]) < 1e-9
        replay(m, cfg, folder, sim, h)
        del sim, m, h, pools


if __name__ == "__main__":
    main()
