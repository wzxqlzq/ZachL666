"""Only completed returns enter volatility. Today's high can tighten an exit."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from studies.cn_trade.experiments.prepare_round2 import calendar
from studies.cn_trade.strategies.round2 import Trail
from studies.cn_trade.strategies.round4 import SCENARIOS as PRIOR_SCENARIOS
from vnpy_research.strategies import Turtle

NAMES = {
    "V0": "原海龟",
    "V1": "固定回撤 10%",
    "V2": "相对 ATR",
    "V3": "相对日收益标准差",
    "V4": "相对 EWMA",
    "V5": "相对下行波动",
    "V6": "5 倍日收益标准差",
}
SCENARIOS = dict(PRIOR_SCENARIOS)
CONTROLS = {"V0": "S0", "V1": "F10"}
DECAY = 0.94
FACTOR = 5


def lagged(raw, adjust, positions):
    """Split/dividend factors affect prices only from the ex date. Skip suspensions."""
    valid = np.flatnonzero(raw[:, 4] > 0)
    result = np.full((len(positions), 4), np.nan)
    if len(valid) < 21:
        return result
    adjusted = raw[valid, 1:4] / np.cumprod(adjust)[valid, None]
    high, low, close = adjusted.T
    tr = np.maximum(high[1:], close[:-1]) - np.minimum(low[1:], close[:-1])
    ret = close[1:] / close[:-1] - 1.0
    win = sliding_window_view(ret, 20)
    vols = np.full((len(valid), 4), np.nan)
    vols[20:, 0] = sliding_window_view(tr, 20).mean(axis=1) / close[20:]
    vols[20:, 1] = win.std(ddof=1, axis=1)
    v = (ret[:20] ** 2).mean()
    vols[20, 2] = np.sqrt(v)
    for i, r in enumerate(ret[20:], 21):
        v = DECAY * v + (1 - DECAY) * r * r
        vols[i, 2] = np.sqrt(v)
    vols[20:, 3] = np.sqrt(np.mean(np.minimum(win, 0) ** 2, axis=1))
    before = np.searchsorted(valid, positions, side="left") - 1
    mask = before >= 20
    result[mask] = vols[before[mask]]
    return result


def width(key, v, med):
    if key == "V1":
        return 0.1
    if key == "V6":
        return FACTOR * float(v[1])
    i = int(key[1]) - 2
    if not np.isfinite(med[i]) or med[i] <= 0:
        return 0.1
    return 0.1 * float(v[i]) / float(med[i])


@dataclass
class Panel:
    day: dict
    sym: dict
    values: np.ndarray
    medians: np.ndarray
    ranks: dict

    def gap(self, key, day, sym):
        i = self.day[day]
        v = self.values[i, self.sym[sym]]
        assert np.isfinite(v).all()
        return width(key, v, self.medians[i])


def build_panel(run, h, schedule):
    _, _, idx, stocks = calendar()
    syms = {s: i for i, s in enumerate(stocks)}
    days = {d: i for i, d in enumerate(sorted(h.sessions))}
    raw = np.load(run / "cache/daily.npy", mmap_mode="r", allow_pickle=False)
    factors = np.ones(raw.shape[:2])
    for day, events in h.actions.items():
        for a in events:
            if day in idx:
                factors[syms[a.symbol], idx[day]] *= a.multiplier
    positions = [idx[d] for d in days]
    values = np.stack(
        [lagged(x, k, positions) for x, k in zip(raw, factors, strict=True)], axis=1
    )
    ranks = {}
    medians = []
    pool = ()
    for d, i in days.items():
        if d in schedule:
            pool = schedule[d].symbols
        assert len(pool) == 10
        batch = values[i, [syms[x] for x in pool]]
        assert np.isfinite(batch).all()
        medians.append(np.median(batch, axis=0))
        order = sorted(pool, key=lambda s: (values[i, syms[s], 1], s))
        ranks[d] = {s: j for j, s in enumerate(order, 1)}
    return Panel(days, syms, values, np.array(medians), ranks)


def load_panel(run):
    _, sessions, index, stocks = calendar()
    del index
    path = Path(run) / "volatility.npz"
    with np.load(path, allow_pickle=False) as f:
        days = {d: i for i, d in enumerate(sorted(sessions))}
        syms = {s: i for i, s in enumerate(stocks)}
        assert list(f["stocks"]) == stocks and list(f["dates"]) == [
            str(d) for d in days
        ]
        ranks = {
            d: {stocks[j]: rank for rank, j in enumerate(row, 1)}
            for d, row in zip(days, f["order"], strict=True)
        }
        return Panel(days, syms, f["values"], f["medians"], ranks)


def save_panel(run, p):
    order = [[p.sym[s] for s in p.ranks[d]] for d in p.day]
    with (run / "volatility.npz").open("xb") as f:
        np.savez_compressed(
            f,
            values=p.values,
            medians=p.medians,
            stocks=list(p.sym),
            dates=list(map(str, p.day)),
            order=order,
        )


class Exit(Turtle):
    def __init__(self, fixed, key, actions, slippage_bps, panel):
        super().__init__(fixed)
        self.key = key
        self.actions = actions
        self.panel = panel
        self.factor = 1 + slippage_bps / 10000
        self.trails = {}
        self.observations = []

    def on_bar(self, c):
        s = c.bar.vt_symbol
        if not c.shares:
            self.trails.pop(s, None)
        signal = super().on_bar(c)
        if signal and signal.side == "SELL":
            self.trails.pop(s, None)
        return signal

    def trigger(self, daily, c):
        if self.key == "V0" or not c.shares:
            return super().trigger(daily, c)
        d = c.closed_at.date()
        s = c.bar.vt_symbol
        if s not in self.trails:
            self.trails[s] = Trail(d, c.bar.open_price * self.factor)
        t = self.trails[s]
        t.advance(c.bar, self.actions.get(s, ()))
        gap = self.panel.gap(self.key, d, s)
        level = t.high * (1 - gap)
        t.floor = max(t.floor, level)
        self.observations.append((d, s, gap, 1 - t.floor / t.high, t.floor > c.stop))
        if c.bar.close_price <= t.floor:
            return (
                "percent_trail" if self.key == "V1" else "volatility_trail",
                t.floor,
            )
        return None
