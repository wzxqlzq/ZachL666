"""Check historical breakout conditioning and the 10-day publication boundary."""

from types import SimpleNamespace
from random import Random
from picker import history_features
import math


def bar(close):
    return SimpleNamespace(
        close_price=close, high_price=close + 0.2, low_price=close - 0.2
    )


def oracle(bars):
    signals = {}
    for t in range(55, len(bars)):
        level = max(q.high_price for q in bars[t - 55 : t])
        if bars[t].close_price > level:
            signals[t] = level
    eligible = [
        t
        for t in signals
        if 65 <= t < len(bars) - 10 and not any(u in signals for u in range(t - 10, t))
    ]
    held = sum(bars[t + 10].close_price > signals[t] for t in eligible)
    v = []
    for j in range(max(1, len(bars) - 100), len(bars) - 20):
        prev = bars[j - 1].close_price
        v.append((max(bars[j].high_price, prev) - min(bars[j].low_price, prev)) / prev)
    return len(eligible), held, sum(v) / len(v)


def run():
    rng = Random(17)
    batch = []
    for length in range(100, 328):
        seq = [bar(100)]
        for _ in range(length - 1):
            seq.append(bar(seq[-1].close_price * (1 + rng.uniform(-0.025, 0.025))))
        batch.append(seq)
    before = [bar(10)] * 100 + [bar(12)] + [bar(11)] * 9
    batch.extend([before, before + [bar(11)], before + [bar(10)]])
    features = history_features(batch)
    for i, seq in enumerate(batch):
        n, held, v = oracle(seq)
        assert (
            n == features["observed"][i]
            and held == features["held"][i]
            and math.isclose(v, features["v80"][i])
        )
    assert features["observed"][-3:].tolist() == [0, 1, 1]
    assert features["held"][-3:].tolist() == [0, 1, 0]
    print(
        "231 reference sequences passed including unobservable, successful and failed breakouts"
    )


if __name__ == "__main__":
    run()
