"""Raw-bar checks and entry-matched accounting for the single profit overlay."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from statistics import mean
import json
import sys
import numpy as np
from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.experiments.round9 import verify
from studies.cn_trade.strategies.round9 import CASES, Exit, PROTECT
from studies.cn_trade.validation.round1 import rows, save, same, REF
from studies.cn_trade.validation.round4 import validate_orders
from studies.cn_trade.validation.round8 import nav, summarize
from studies.cn_trade.validation.replay_round2 import read_fills, audit
from studies.cn_trade.validation.replay_round3 import RoundThreeFill
from studies.cn_trade.validation.replay_round5 import after_sale
from studies.cn_trade.validation.replay_round6 import ledger, verify_curve
from studies.cn_trade.validation.stability_round4 import sample_scores, sr


def check_trade(sim, t, buy):
    # Compute the stop and net liquidation peaks directly from raw OHLC and dated actions.
    s = t["symbol"]
    raw = sim.h.daily[s].rows
    dates = sim.dates[s]
    events = sim.events[s]
    start = t["entry"]
    previous = start
    basis = t["price"]
    stop = float(buy["stop"])
    qty = t["shares"]
    assert t["rights"] == 0
    total = qty * basis + float(buy["commission"])
    same(t["cost"], total)
    line = high = div = 0.0
    peak = close_peak = 0.0
    intraday = confirmed = signal = sold = lock = None
    why = ""
    binding = 0
    for i in range(bisect_left(dates, start), len(dates)):
        d = dates[i]
        for a in events:
            if previous < a.ex <= d:
                m = a.multiplier
                basis, stop, high, line = [
                    round(x * m, 10) for x in (basis, stop, high, line)
                ]
                div += float(
                    (qty * Decimal(str(a.cash))).quantize(
                        Decimal(".01"), rounding=ROUND_HALF_UP
                    )
                )
                bonus = int(qty * (Decimal(str(a.bonus)) + Decimal(str(a.transfer))))
                qty += bonus
                if bonus and a.listing:
                    lock = max(lock or a.listing, a.listing)
        previous = d
        if signal:
            if lock and d < lock:
                continue
            sold = d
            break
        _, h, _, c, _ = raw[d]
        peak = max(peak, h * qty * (1 - 0.0005) ** 2 + div - total)
        close_peak = max(close_peak, c * qty * (1 - 0.0005) ** 2 + div - total)
        high = max(high, h)
        if not intraday and h >= round(basis * 1.3, 10):
            intraday = d
        if not confirmed and c >= round(basis * 1.3, 10):
            confirmed = d
        standard = 0.9 * high
        if confirmed and t["case"] == "P80":
            protected = round((4 * high + basis) / 5, 10)
            line = max(line, protected)
            binding += int(line > standard + 1e-9)
        line = max(line, standard)
        if c <= stop:
            why = "fixed_stop"
        elif c <= standard:
            why = "percent_trail"
        elif c <= line:
            why = PROTECT if t["case"] == "P80" else "percent_trail"
        if why:
            signal = d
    assert (t["signal"], t["exit"]) == (signal, sold), (t, signal, sold)
    if t["case"] == "P80":
        assert confirmed == t["activated"]
    if sold:
        assert t["reason"] == why
        same(t["exit_price"], raw[sold][0] * 0.9995)
        net = qty * raw[sold][0] * (1 - 0.0005) ** 2 + div - total
        peak, close_peak = max(peak, net), max(close_peak, net)
        assert abs(net - t["net"]) < 1e-5
    assert abs(peak - t["peak"]) < 1e-5 and abs(close_peak - t["close_peak"]) < 1e-5
    same(div, t["dividends"])
    assert int(buy["filled"]) == qty or qty > int(buy["filled"])
    req = int(buy["requested"])
    assert 0 < t["shares"] <= req
    partial = t["shares"] < req
    assert partial == (buy["reason"] == "cash_limited")
    t.update(
        fill="partial" if partial else "full",
        requested=req,
        fill_fraction=t["shares"] / req,
        intraday30=intraday,
        close30=confirmed,
        binding_days=binding,
        net_close_ret=t["close_peak"] / total,
    )
    # The legacy follow-up helper only accepts its original exit labels.
    mapped = {**t, "reason": "percent_trail"} if t["reason"] == PROTECT else t
    t["post_max"], t["post_end"] = after_sale(sim, mapped)
    t["sold_early"] = (
        None if t["post_max"] is None else int(t["post_max"] >= 0.10 - 1e-12)
    )


def replay(sim, k, orders, cash, original=None):
    trades = []
    for b in orders:
        t = sim.play(b, k, cash[b["time"][:10]])
        if original is not None:
            audit(original[b["symbol"], b["time"]], t)
        check_trade(sim, t, b)
        trades.append(t)
    return trades


def ratio(x, y):
    return x / y if y else None


def report(group):
    done = [x for x in group if x["exit"]]
    high = [x for x in done if x["peak_ret"] >= 0.3]
    obs = [x for x in done if x["sold_early"] is not None]

    def total(seq, field):
        return sum(t[field] for t in seq)

    hits = total(obs, "sold_early")
    return dict(
        n=len(group),
        closed=len(done),
        open=len(group) - len(done),
        intraday30=sum(bool(x["intraday30"]) for x in group),
        close30=sum(bool(x["close30"]) for x in group),
        extra_exits=sum(x["reason"] == PROTECT for x in done),
        first_bound=sum(x["binding_days"] > 0 for x in group),
        cost=total(group, "cost"),
        net=total(group, "net"),
        avg_ret=mean(x["ret"] for x in group) if group else None,
        high30=len(high),
        net_close30=sum(x["net_close_ret"] >= 0.3 for x in done),
        kept=sum(x["ret"] >= 0.3 for x in done),
        positive=sum(x["net"] > 0 for x in done),
        peak_net=total(done, "peak"),
        lost=total(done, "lost"),
        ratio=ratio(total(done, "lost"), total(done, "peak")),
        close_ratio=ratio(total(done, "close_lost"), total(done, "close_peak")),
        hits=hits,
        observed=len(obs),
        rate=ratio(hits, len(obs)),
    )


def compare(items, tag, group, fill):
    x = [p[0] for p in items]
    y = [p[1] for p in items]
    changed = [(u, v) for u, v in items if u["exit"] != v["exit"]]
    both = [
        (u, v)
        for u, v in items
        if u["sold_early"] is not None and v["sold_early"] is not None
    ]
    gains = [v["net"] - u["net"] for u, v in items]
    common = [(u, v) for u, v in items if u["exit"] and v["exit"]]
    peak = sum(u["peak"] for u, v in common)
    captured = sum(min(u["peak"], max(v["net"], 0)) for u, v in common)
    data = dict(
        period=tag,
        group=group,
        fill=fill,
        changed=len(changed),
        better=sum(g > 1e-6 for g in gains),
        worse=sum(g < -1e-6 for g in gains),
        gained=sum(max(g, 0) for g in gains),
        missed=sum(max(-g, 0) for g in gains),
        delta=sum(gains),
        without_top=sum(gains) - max(gains, key=abs, default=0),
        paired_obs=len(both),
        paired_F10_hits=sum(u["sold_early"] for u, v in both),
        paired_P80_hits=sum(v["sold_early"] for u, v in both),
        original_peak_lost=ratio(peak - captured, peak),
    )
    for k, ts in zip(CASES, (x, y), strict=True):
        for f, val in report(ts).items():
            data[k + "_" + f] = val
    return data


def main(run):
    verify(run)
    h, _ = load(run)
    sim = RoundThreeFill(h)
    sim.rule = Exit
    sim.day_idx = {d: i for i, d in enumerate(sim.days)}
    days = list(map(str, sim.days))
    assert len(days) == 2417 and days[1216:1218] == ["2021-12-31", "2022-01-04"]
    periods = {"all": (0, len(days)), "post": (1217, len(days))}
    plan = json.loads((run / "design.json").read_bytes())
    picks = rows(REF / "selections.csv")
    weeks = [r["effective"] for r in picks]
    pools = [set(r["symbols"].split(",")) for r in picks]

    def eligible(day):
        return pools[bisect_right(weeks, day) - 1]

    actions = defaultdict(list)
    for s, events in sim.events.items():
        actions[s] = [(str(a.ex), a.multiplier) for a in events]
    archive = []
    independent = []
    account_stats = []
    paths = {}
    fixed = {}
    for k in CASES:
        src = run / "accounts" / k
        eq = rows(src / "equity_curve.csv")
        assert [r["time"][:10] for r in eq] == days
        orders = validate_orders(src, eq, eligible, 0.0005, actions)
        buys, trades, cash = read_fills(src)
        actual = replay(sim, k, buys, cash, trades)
        verify_curve(src, ledger(sim, actual))
        if k == "F10":
            original, original_cash = buys, cash
            assert len(buys) == 243
        fixed[k] = actual if k == "F10" else replay(sim, k, original, original_cash)
        shadow = ledger(sim, fixed[k])
        for mode, curve, items in [("actual", eq, actual), ("fixed", shadow, fixed[k])]:
            paths[mode, k] = nav(curve)
            archive.extend(dict(mode=mode, **t) for t in items)
            summaries = summarize(mode, k, curve, items, orders, days, periods)
            for item in summaries:
                tag = item["period"]
                start, end = periods[tag]
                done = [
                    x
                    for x in items
                    if x["exit"] and days[start] <= str(x["exit"]) <= days[end - 1]
                ]
                out = report(done)
                for f in ("ratio", "close_ratio", "closed"):
                    same(item[f], out[f])
                for f in (
                    "hits",
                    "observed",
                    "rate",
                    "extra_exits",
                    "net_close30",
                    "intraday30",
                    "close30",
                ):
                    item[f] = out[f]
                item["partial_buys"] = sum(
                    t["fill"] == "partial"
                    and days[start] <= str(t["entry"]) <= days[end - 1]
                    for t in items
                )
                if mode == "actual":
                    for name, sub in (
                        ("closed", done),
                        ("winner", [t for t in done if t["peak_ret"] >= 0.3]),
                        ("confirmed", [t for t in done if t["close30"]]),
                    ):
                        for fill in ("all", "full", "partial"):
                            group = [
                                t for t in sub if fill == "all" or t["fill"] == fill
                            ]
                            independent.append(
                                dict(
                                    period=tag,
                                    case=k,
                                    group=name,
                                    fill=fill,
                                    **report(group),
                                )
                            )
            account_stats.extend(summaries)
            if mode == "actual":
                info = json.loads((src / "summary.json").read_bytes())
                for source, field, scale in (
                    ("annualized_pct", "annual", 100),
                    ("sharpe", "sharpe", 1),
                    ("max_drawdown_pct", "drawdown", 100),
                    ("commission", "commission", 1),
                ):
                    same(info[source], summaries[0][field] * scale)
        print(
            k,
            len(actual),
            "entries verified, independent levels and daily accounting matched",
            flush=True,
        )
    assert np.allclose(
        paths["fixed", "F10"], paths["actual", "F10"], rtol=0, atol=0.0001
    )
    pairs = list(zip(fixed["F10"], fixed["P80"], strict=True))
    changes = []
    for a, b in pairs:
        for f in (
            "symbol",
            "entry",
            "price",
            "shares",
            "cost",
            "requested",
            "fill",
            "intraday30",
            "close30",
        ):
            assert a[f] == b[f], (f, a, b)
        if a["exit"] == b["exit"]:
            same(a["net"], b["net"])
        else:
            assert (
                b["reason"] == PROTECT
                and b["exit"]
                and (not a["exit"] or b["exit"] < a["exit"])
            )
            changes.append(
                dict(
                    symbol=a["symbol"],
                    entry=a["entry"],
                    fill=a["fill"],
                    shares=a["shares"],
                    requested=a["requested"],
                    high30=a["intraday30"],
                    close30=a["close30"],
                    winner=bool(a["exit"] and a["peak_ret"] >= 0.3),
                    base_peak=a["peak_ret"],
                    base_close_peak=a["net_close_ret"],
                    base_exit=a["exit"],
                    new_exit=b["exit"],
                    base_ret=a["ret"],
                    new_ret=b["ret"],
                    base_net=a["net"],
                    new_net=b["net"],
                    delta=b["net"] - a["net"],
                    base_post_max=a["post_max"],
                    new_post_max=b["post_max"],
                )
            )
    matched = []
    concentration = []
    effects = []
    uncertainty = []
    for tag, (i, j) in periods.items():
        sub = [p for p in pairs if days[i] <= str(p[0]["entry"]) <= days[j - 1]]
        big = [p for p in sub if p[0]["exit"] and p[0]["peak_ret"] >= 0.3]
        selections = dict(
            all=sub,
            closed=[p for p in sub if p[0]["exit"]],
            open=[p for p in sub if not p[0]["exit"]],
            winner=big,
            net_close=[p for p in big if p[0]["net_close_ret"] >= 0.3],
            net_intraday_only=[p for p in big if p[0]["net_close_ret"] < 0.3],
            price_high=[p for p in sub if p[0]["intraday30"]],
            price_close=[p for p in sub if p[0]["close30"]],
            price_intraday_only=[
                p for p in sub if p[0]["intraday30"] and not p[0]["close30"]
            ],
            changed=[p for p in sub if p[0]["exit"] != p[1]["exit"]],
        )
        for g, items in selections.items():
            for fill in ("all", "full", "partial"):
                kept = [p for p in items if fill == "all" or p[0]["fill"] == fill]
                matched.append(compare(kept, tag, g, fill))
            if g in ("winner", "all"):
                by_sym = defaultdict(list)
                for a, b in items:
                    if a["exit"] != b["exit"]:
                        by_sym[a["symbol"]].append(b["net"] - a["net"])
                for s, gains in by_sym.items():
                    concentration.append(
                        dict(
                            period=tag,
                            group=g,
                            symbol=s,
                            changes=len(gains),
                            delta=sum(gains),
                        )
                    )

        def pnl(mode, k, i=i, j=j):
            v = paths[mode, k]
            return v[j] - v[i]

        delta = pnl("actual", "P80") - pnl("actual", "F10")
        direct = pnl("fixed", "P80") - pnl("fixed", "F10")
        f = "net" if tag == "all" else "post_pnl"
        assert abs(direct - sum(b[f] - a[f] for a, b in pairs)) < 1e-4
        effects.append(
            dict(period=tag, whole=delta, exit_only=direct, later=delta - direct)
        )
        for mode in ("actual", "fixed"):
            v = np.stack([paths[mode, k][i : j + 1] for k in CASES], axis=1)
            r = np.diff(v, axis=0) / v[:-1]
            scores = sr(r)
            sample = sample_scores(r, plan["block"], plan)
            lo, hi = np.quantile(sample[:, 1] - sample[:, 0], [0.025, 0.975])
            uncertainty.append(
                dict(mode=mode, period=tag, diff=scores[1] - scores[0], low=lo, high=hi)
            )
    daily = [
        dict(day=d, **{f"{mode}_{k}": v[j] for (mode, k), v in paths.items()})
        for j, d in enumerate(days, 1)
    ]
    snap(
        run,
        "validation/round9.py",
        "validation/test_round9.py",
        "validation/test_round2.py",
        "validation/test_round8.py",
        "experiments/round8.py",
        *[f"validation/round{v}.py" for v in (1, 2, 4, 8)],
        *[f"validation/replay_round{v}.py" for v in (2, 3, 5, 6)],
        "validation/stability_round4.py",
        *[f"strategies/round{v}.py" for v in (3, 4, 5, 6, 8)],
    )
    for f, table in [
        ("accounts", account_stats),
        ("actual_groups", independent),
        ("matched", matched),
        ("fixed_changes", changes),
        ("attribution", effects),
        ("by_symbol", concentration),
        ("intervals", uncertainty),
        ("daily", daily),
        ("trades", archive),
    ]:
        save(run / f"{f}.csv", table)
    print(
        len(pairs),
        "matched buys,",
        len(changes),
        "changed exits,",
        len(matched),
        "group summaries",
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
