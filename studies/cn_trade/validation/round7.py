"""Separate daily accounts, matched entry outcomes, and qualified re-entries."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date
from functools import partial
import json
from pathlib import Path
import sys

import numpy as np
from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.experiments.round7 import verify
from studies.cn_trade.strategies.round7 import CASES, PAIRS, FAIL, Exit
from studies.cn_trade.validation.round1 import (
    START,
    REF,
    activity,
    metrics,
    rows,
    same,
    save,
)
from studies.cn_trade.validation.round4 import validate_orders
from studies.cn_trade.validation.replay_round2 import SingleFill, read_fills, audit
from studies.cn_trade.validation.replay_round6 import ledger, verify_curve
from studies.manage import digest

PERIODS = {"all": (2017, 2027), "pre": (2017, 2022), "post": (2022, 2027)}


def account(run, k, days, eligible, actions):
    src = run / "accounts" / k
    curve = rows(src / "equity_curve.csv")
    assert [x["time"][:10] for x in curve] == days
    orders = validate_orders(src, curve, eligible, 0.0005, actions)
    info = json.loads((src / "summary.json").read_bytes())
    net = np.array([float(START)] + [float(x["equity"]) for x in curve])
    signals = rows(src / "signals.csv")
    fills = [
        (s, o) for s, o in zip(signals, orders, strict=True) if o["status"] == "FILLED"
    ]
    items = []
    for tag, (lo, hi) in PERIODS.items():
        i, j = bisect_left(days, str(lo)), bisect_left(days, str(hi))
        nav = net[i : j + 1]
        perf = metrics(nav, days[i:j])
        activity_data = activity(orders, curve[i:j], days[i], days[j - 1])
        rate = 252 / (j - i)
        turn = fees = cost = slip = 0.0
        early = 0
        for signal, o in fills:
            t = bisect_left(days, o["time"][:10])
            if not i <= t < j:
                continue
            vol = int(o["filled"])
            cash = float(o["fill_price"]) * vol
            drag = float(o["commission"]) + abs(cash - float(o["open_price"]) * vol)
            fees += cash * 0.0005
            slip += float(o["open_price"]) * vol * 0.0005
            turn += 0.5 * cash / net[t]
            cost += drag / net[t]
            early += int(signal["reason"] == FAIL)
        same(fees, activity_data["commission"])
        same(slip, activity_data["slippage"])
        if tag == "all":
            same(perf["annual"] * 100, info["annualized_pct"])
            same(perf["sharpe"], info["sharpe"])
            same(perf["drawdown"] * 100, info["max_drawdown_pct"])
            same(fees, info["commission"])
        items.append(
            dict(
                case=k,
                period=tag,
                **perf,
                **activity_data,
                early=early,
                turnover=turn * rate,
                annual_cost=cost * rate,
                cost=fees + slip,
            )
        )
    same(items[0]["cost"], sum(r["cost"] for r in items[1:]))
    return items


def revalue(sim, s, level, start, end):
    for a in sim.events[s]:
        if start < a.ex <= end:
            level = round(level * a.multiplier, 10)
    return level


def channel(sim, s, idx):
    # Independent check from raw OHLC. Only prior highs, in the signal day's units.
    dates = sim.dates[s]
    raw = sim.h.daily[s].rows
    assert idx >= 55
    return max(revalue(sim, s, raw[d][1], d, dates[idx]) for d in dates[idx - 55 : idx])


def play(sim, k, b, cash, upper):
    sym = b["symbol"]
    ds = sim.dates[sym]
    signal = date.fromisoformat(b["signal_time"][:10])
    day = date.fromisoformat(b["time"][:10])
    idx = bisect_left(ds, signal)
    assert ds[idx] == signal and ds[idx + 1] == day
    level = channel(sim, sym, idx)
    same(level, upper)
    assert sim.h.daily[sym].rows[signal][3] > level
    sim.rule = partial(Exit, seed=(sym, signal, upper))
    u = sim.play(b, k, cash[str(day)])
    assert not u["rights"]
    u.update(buy_signal=signal, channel=upper, fail_day=None, adjusted=None, close=None)
    if k.endswith("E"):
        for age, d in enumerate(ds[idx + 1 : idx + 6], 1):
            adjusted = revalue(sim, sym, upper, signal, d)
            close = sim.h.daily[sym].rows[d][3]
            if u["signal"] is not None and u["signal"] <= d:
                if u["reason"] == FAIL:
                    assert (
                        d == u["signal"]
                        and close < adjusted
                        and ds[idx + age + 1] == u["exit"]
                    )
                    u.update(fail_day=age, adjusted=adjusted, close=close)
                break
            assert close >= adjusted
        assert (u["fail_day"] is not None) == (u["reason"] == FAIL)
    return u


def reentry(sim, s, start, end, eligible, weeks):
    ds = sim.dates[s]
    raw = sim.h.daily[s].rows
    first = bisect_left(ds, start)
    last = bisect_left(ds, end)
    for idx in range(first, last - 1):
        d, fill = ds[idx], ds[idx + 1]
        if s not in eligible(str(d)) or s not in eligible(str(fill)):
            continue
        if any(
            s not in eligible(w)
            for w in weeks[bisect_right(weeks, str(d)) : bisect_right(weeks, str(fill))]
        ):
            continue
        if raw[d][3] > channel(sim, s, idx):
            return d, fill
    return None, None


def compare(sim, base, orig, early, other, eligible, weeks):
    s = orig["symbol"]
    for field in (
        "entry",
        "shares",
        "price",
        "cost",
        "symbol",
        "channel",
        "buy_signal",
    ):
        assert orig[field] == early[field]
    limit = orig["exit"] or date.max
    assert early["reason"] == FAIL and early["exit"] < limit
    opportunity, open_day = reentry(sim, s, early["exit"], limit, eligible, weeks)
    aligned = other.get((s, orig["entry"]))
    rebuy = None
    if aligned:
        assert aligned["exit"] == early["exit"] and aligned["reason"] == FAIL
        rebuy = min(
            (d for sym, d in other if sym == s and early["exit"] < d < limit),
            default=None,
        )
        if rebuy:
            assert open_day and open_day <= rebuy
    return dict(
        base=base,
        symbol=s,
        entry=orig["entry"],
        buy_signal=orig["buy_signal"],
        shares=orig["shares"],
        channel=orig["channel"],
        age=early["fail_day"],
        adjusted=early["adjusted"],
        close=early["close"],
        trigger=early["signal"],
        early_exit=early["exit"],
        base_exit=orig["exit"],
        base_reason=orig["reason"],
        base_net=orig["net"],
        early_net=early["net"],
        delta=early["net"] - orig["net"],
        base_ret=orig["ret"],
        early_ret=early["ret"],
        next_signal=opportunity,
        next_open=open_day,
        aligned=bool(aligned),
        actual_rebuy=rebuy,
    )


def summarize(base, p, baseline, records):
    lo, hi = PERIODS[p]
    n = sum(lo <= t["entry"].year < hi for t in baseline)
    sub = [x for x in records if lo <= x["entry"].year < hi]
    wins = [x for x in sub if x["base_exit"] and x["base_net"] > 0]
    loss = [x for x in sub if x["base_exit"] and x["base_net"] <= 0]
    opened = [x for x in sub if not x["base_exit"]]
    paired = [x for x in sub if x["aligned"]]
    gone = [x for x in wins if x["early_net"] <= 0]

    def total(group, field="delta"):
        return sum(x[field] for x in group)

    counts = {}
    for label, group in [("all", sub), ("winner", wins), ("missed", gone)]:
        for field in ("next_open", "aligned", "actual_rebuy"):
            counts[label + "_" + field] = sum(bool(x[field]) for x in group)
    assert len(loss) + len(wins) + len(opened) == len(sub)
    return dict(
        base=base,
        period=p,
        buys=n,
        early=len(sub),
        loss=len(loss),
        loss_improved=sum(x["delta"] > 0 for x in loss),
        loss_base=total(loss, "base_net"),
        loss_early=total(loss, "early_net"),
        loss_delta=total(loss),
        winners=len(wins),
        missed=len(gone),
        winner_base=total(wins, "base_net"),
        winner_early=total(wins, "early_net"),
        winner_delta=total(wins),
        opened=len(opened),
        open_delta=total(opened),
        delta=total(sub),
        **counts,
        paired_opportunity=sum(bool(x["next_open"]) for x in paired),
    )


def main(run):
    verify(run)
    h, _ = load(run)
    sim = SingleFill(h)
    sim.day_idx = {d: i for i, d in enumerate(sim.days)}
    days = list(map(str, sim.days))
    assert len(days) == 2417 and days[1216:1218] == ["2021-12-31", "2022-01-04"]
    picks = rows(REF / "selections.csv")
    weeks = [r["effective"] for r in picks]
    pools = [set(r["symbols"].split(",")) for r in picks]

    def eligible(d):
        return pools[bisect_right(weeks, d) - 1]

    actions = defaultdict(list)
    for s, events in sim.events.items():
        actions[s] = [(str(a.ex), a.multiplier) for a in events]
    metrics_out = []
    fixed = []
    affected = []
    actual = {}
    for k in CASES:
        folder = run / "accounts" / k
        metrics_out += account(run, k, days, eligible, actions)
        buys, trades, cash = read_fills(folder)
        signals = rows(folder / "signals.csv")
        levels = {
            (s["symbol"], s["time"]): float(s["channel"])
            for s in signals
            if s["side"] == "BUY"
        }
        sales = {
            (s["symbol"], s["time"][:10]): float(s["channel"])
            for s in signals
            if s["reason"] == FAIL
        }
        items = []
        for b in buys:
            t = play(sim, k, b, cash, levels[b["symbol"], b["signal_time"]])
            audit(trades[b["symbol"], b["time"]], t)
            if t["reason"] == FAIL:
                same(sales[t["symbol"], str(t["signal"])], t["adjusted"])
            items.append(t)
        verify_curve(folder, ledger(sim, items))
        actual[k] = {(r["symbol"], r["entry"]): r for r in items}
        assert len(actual[k]) == len(buys)
        print(k, len(buys), "entries and daily ledger verified", flush=True)
    for base, alt in PAIRS:
        buys, _, cash = read_fills(run / "accounts" / base)
        baseline = list(actual[base].values())
        assert len(buys) == (256 if base == "S0" else 243)
        records = []
        for b in buys:
            orig = actual[base][b["symbol"], date.fromisoformat(b["time"][:10])]
            test = play(sim, alt, b, cash, orig["channel"])
            if test["reason"] == FAIL:
                records.append(
                    compare(sim, base, orig, test, actual[alt], eligible, weeks)
                )
            else:
                assert test["exit"] == orig["exit"] and test["reason"] == orig["reason"]
                same(test["net"], orig["net"])
        affected += records
        fixed.extend(summarize(base, p, baseline, records) for p in PERIODS)
        print(
            base,
            len(baseline),
            "matched,",
            len(records),
            "early,",
            sum(bool(r["actual_rebuy"]) for r in records),
            "repurchased",
            flush=True,
        )
    snap(
        run,
        "validation/round7.py",
        "validation/test_round7.py",
        "validation/round1.py",
        "validation/round4.py",
        "validation/replay_round2.py",
        "validation/replay_round6.py",
        "validation/test_round2.py",
        "validation/round2.py",
        "validation/replay_round5.py",
        *[f"strategies/round{j}.py" for j in (3, 4, 5, 6)],
    )
    for path in (run / "source").rglob("*.py"):
        assert digest(path) == digest(
            Path("studies/cn_trade") / path.relative_to(run / "source")
        )
    save(run / "accounts.csv", metrics_out)
    save(run / "fixed.csv", fixed)
    save(run / "early.csv", affected)
    print(len(metrics_out), "account periods;", len(affected), "matched exits")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
