"""Five exits, one pre-specified reciprocal pair per volatility measure."""

from dataclasses import dataclass
import numpy as np
from studies.cn_trade.strategies.round5 import Exit as PercentExit
from studies.cn_trade.experiments.prepare_round2 import calendar
from studies.manage import digest
import json

NAMES = {
    "B": "固定 10%",
    "SW": "普通 · 放宽",
    "ST": "普通 · 收紧",
    "DW": "下行 · 放宽",
    "DT": "下行 · 收紧",
}
PAIRS = (("SW", "ST"), ("DW", "DT"))
FIELDS = ("sigma", "up", "down", "sigma120", "up120", "down120")


def ratio(x, j):
    a, b = x[j], x[j + 3]
    return float(a / b) if a > 0 and b > 0 and np.isfinite(a + b) else None


def width(key, x):
    if key == "B":
        return 0.1
    r = ratio(x, 0 if key[0] == "S" else 2)
    if r is None:
        return 0.1
    return 0.1 * r if key[-1] == "W" else 0.1 / r


@dataclass
class Panel:
    day: dict
    sym: dict
    values: np.ndarray

    def at(self, d, s):
        return self.values[self.day[d], self.sym[s]]

    def gap(self, key, d, s):
        return width(key, self.at(d, s))

    @classmethod
    def read(cls, run):
        target = run / "cache/lagged.npy"
        assert (
            digest(target) == json.loads((run / "features.json").read_bytes())["lagged"]
        )
        _, sessions, _, stocks = calendar()
        vals = np.load(target, mmap_mode="r", allow_pickle=False)
        assert vals.shape == (len(sessions), len(stocks), 6)
        return cls(
            {d: i for i, d in enumerate(sorted(sessions))},
            {s: j for j, s in enumerate(stocks)},
            vals,
        )


class Exit(PercentExit):
    def __init__(self, fixed, key, actions, slippage_bps, panel):
        assert key in NAMES
        super().__init__(fixed, key, actions, slippage_bps, panel)

    def trigger(self, daily, c):
        event = super().trigger(daily, c)
        if event and self.key == "B" and c.shares:
            return "percent_trail", event[1]
        return event
