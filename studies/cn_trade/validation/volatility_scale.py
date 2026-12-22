"""Measure the width of the unchanged F10 exit. Do not fit or simulate new rules."""

import json
from pathlib import Path
from statistics import stdev
import sys

import numpy as np
from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.strategies.round3 import Exit
from studies.cn_trade.validation.replay_round2 import SingleFill, read_fills, audit
from studies.cn_trade.validation.round1 import save, same, rows
from studies.manage import digest


class Probe(Exit):
    entry_obs = None
    binding = None

    def measure(self, c, high):
        bars = c.daily[-21:]
        assert len(bars) == 21 and bars[-1].datetime.date() < c.closed_at.date()
        ret = [
            b.close_price / a.close_price - 1
            for a, b in zip(bars[:-1], bars[1:], strict=True)
        ]
        sigma = stdev(ret)
        same(sigma, float(np.std(ret, ddof=1)))
        atr = self.atr(bars)
        assert atr > 0 and sigma > 0
        return dict(
            day=c.closed_at.date(),
            high=high,
            fixed=c.stop,
            atr=atr,
            normalized_atr=atr / high,
            sigma=sigma,
            atr_multiple=0.10 * high / atr,
            sigma_multiple=0.10 / sigma,
        )

    def on_bar(self, c):
        if c.shares and self.entry_obs is None:
            self.entry_obs = self.measure(c, c.bar.high_price)
        return super().on_bar(c)

    def trigger(self, daily, c):
        signal = super().trigger(daily, c)
        if c.shares and self.binding is None:
            t = self.trails[c.bar.vt_symbol]
            if t.floor > c.stop:
                self.binding = self.measure(c, t.high)
        return signal


class Replay(SingleFill):
    rule = Probe

    @staticmethod
    def diagnostics(model, sym):
        return {"first": model.entry_obs, "binding": model.binding}


def main(run):
    h, _ = load(run)
    ref = run.parent / "006"
    folder = ref / "accounts/base/F10"
    assert digest(run / "inputs.json") == digest(ref / "inputs.json")
    checks = json.loads((ref / "controls.json").read_bytes())["F10"]
    assert all(digest(folder / f) == v for f, v in checks.items())
    replay = Replay(h)
    buys, trades, cash = read_fills(folder)
    assert len(buys) == 243
    obs = []
    for b in buys:
        r = replay.play(b, "F10", cash[b["time"][:10]])
        audit(trades[b["symbol"], b["time"]], r)
        assert r["first"]["day"] == r["entry"]
        if r["reason"] == "percent_trail":
            assert r["binding"]
        for tag in ("first", "binding"):
            x = r[tag]
            if x:
                obs.append(
                    dict(
                        sample=tag,
                        symbol=r["symbol"],
                        entry=r["entry"],
                        price=r["price"],
                        initial_pct=1 - float(b["stop"]) / r["price"],
                        exit_reason=r["reason"] or "open",
                        **x,
                    )
                )
    summary = []
    for p, start in (("all", "2017"), ("post", "2022")):
        for tag in ("first", "binding"):
            group = [x for x in obs if x["sample"] == tag and str(x["entry"]) >= start]
            for f in (
                "atr_multiple",
                "sigma_multiple",
                "normalized_atr",
                "sigma",
                "initial_pct",
            ):
                numbers = [r[f] for r in group]
                q = np.quantile(numbers, [0.1, 0.5, 0.9])
                summary.append(
                    dict(
                        period=p,
                        sample=tag,
                        measure=f,
                        n=len(group),
                        p10=q[0],
                        median=q[1],
                        p90=q[2],
                    )
                )
                print(p, tag, f, len(group), q)
    prior = ref.parent / "004/metrics/accounts.csv"
    exits = [
        r
        for r in rows(prior)
        if r["case"] in ("S3", "S4", "S5") and r["period"] in ("all", "post")
    ]
    assert len(exits) == 6
    save(run / "comparators.csv", exits)
    save(run / "observations.csv", obs)
    save(run / "scales.csv", summary)
    snap(
        run,
        "validation/round1.py",
        "validation/replay_round2.py",
        "validation/volatility_scale.py",
        "strategies/round2.py",
        "strategies/round3.py",
        "experiments/round2.py",
    )
    with (run / "method.json").open("x") as out:
        json.dump(
            dict(
                source="006/accounts/base/F10",
                checks=checks,
                prior_metrics=digest(prior),
                window=20,
                returns="simple, trailing adjusted close, sample SD, not annualized",
                first="entry day's high",
                binding="first observed trailing floor above fixed stop after fixed stop priority",
                period="by entry date",
                width="10% of running high",
                account_changes=False,
            ),
            out,
            indent=2,
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
