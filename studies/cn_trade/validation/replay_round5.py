"""Replay the frozen entries and measure later price behaviour outside the engine."""

from datetime import date
from functools import partial
from pathlib import Path
import sys
import json
from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.strategies.round5 import NAMES, Exit, load_panel
from studies.cn_trade.validation.replay_round2 import SingleFill, read_fills, audit
from studies.cn_trade.validation.round1 import save, same
from studies.manage import digest


def after_sale(replay, r):
    day = r["exit"]
    if day is None or r["net"] <= 0:
        return None, None
    s = r["symbol"]
    stream = replay.h.daily[s]
    if r["reason"] not in (
        "fixed_stop",
        "breakdown",
        "percent_trail",
        "volatility_trail",
    ):
        return None, None
    start = replay.day_idx[day] + 1
    window = replay.days[start : start + 20]
    if len(window) != 20 or window[-1] not in stream:
        return None, None
    ref = stream[day].open_price
    same(ref * 0.9995, r["exit_price"])
    values = []
    for d in window:
        for event in replay.h.actions.get(d, ()):
            if event.symbol == s:
                ref = round(ref * event.multiplier, 10)
        if d in stream:
            values.append(stream[d].close_price / ref - 1)
    return max(values), values[-1]


def observe(sim, panel, buy, k, cash):
    r = sim.play(buy, k, cash[buy["time"][:10]])
    d = date.fromisoformat(buy["signal_time"][:10])
    rank = panel.ranks[d][buy["symbol"]]
    group = "low" if rank <= 3 else "mid" if rank <= 7 else "high"
    r.update(
        buy_signal=d,
        rank=rank,
        group=group,
        sigma=panel.values[panel.day[d], panel.sym[buy["symbol"]], 1],
    )
    r["post_max"], r["post_end"] = after_sale(sim, r)
    return r


def main(run):
    h, _ = load(run)
    assert (
        digest(run / "volatility.npz")
        == json.loads((run / "features.json").read_bytes())["sha256"]
    )
    p = load_panel(run)
    sim = SingleFill(h)
    sim.rule = partial(Exit, panel=p)
    sim.day_idx = {d: i for i, d in enumerate(sim.days)}
    folder = run / "single"
    folder.mkdir()
    snap(
        run,
        "validation/replay_round2.py",
        "validation/replay_round5.py",
        "validation/round1.py",
    )
    originals = {}
    for k in NAMES:
        buys, trades, cash = read_fills(run / "accounts/base" / k)
        actual = []
        for b in buys:
            r = observe(sim, p, b, k, cash)
            audit(trades[b["symbol"], b["time"]], r)
            actual.append(r)
        save(folder / f"{k}.csv", actual)
        if k in ("V0", "V1"):
            originals[k] = (buys, cash, actual)
        print(k, len(actual), "actual purchases verified", flush=True)
    for base, (buys, cash, actual) in originals.items():
        assert len(buys) == (256 if base == "V0" else 243)
        for k in NAMES:
            subset = (
                actual if base == k else [observe(sim, p, b, k, cash) for b in buys]
            )
            save(folder / f"{base}_fixed_{k}.csv", subset)
            print(base, k, "matched", len(subset), flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
