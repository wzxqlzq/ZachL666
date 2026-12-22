"""Tail contributions on identical shares. One row per changed stop type and layer."""

from math import fsum
from pathlib import Path
import sys
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round14 import verify, BASE, read_gz
from studies.cn_trade.validation.round1 import save


def main(run):
    verify(run)
    snap(run, "validation/locked_round14.py")
    out = []
    for rule in ("S0", "F10"):
        pairs = read_gz(run, rule + "_" + BASE, "fixed")
        for scheme, layer in [("G111111", "1"), ("G111100", "2")]:
            for period, field in [("all", "delta"), ("post", "post_delta")]:
                sample = [
                    x
                    for x in pairs
                    if x["scheme"] == scheme
                    and x["layer"] == layer
                    and x["moved"] == "1"
                    and (
                        period == "all"
                        or max(x["base_exit"] or "9999", x["changed_exit"] or "9999")
                        >= "2022"
                    )
                ]
                sample.sort(key=lambda x: float(x[field]))
                amounts = [float(x[field]) for x in sample]
                gain = fsum(y for y in amounts if y > 0)
                lost = fsum(y for y in amounts if y < 0)
                worst = sample[0]
                out.append(
                    dict(
                        exit=rule,
                        scheme=scheme,
                        layer=layer,
                        period=period,
                        changed=len(amounts),
                        better=sum(y > 1e-6 for y in amounts),
                        worse=sum(y < -1e-6 for y in amounts),
                        gains=gain,
                        losses=lost,
                        net=fsum(amounts),
                        worst_symbol=worst["symbol"],
                        worst_entry=worst["entry"],
                        worst=amounts[0],
                        worst3=fsum(amounts[:3]),
                        without_worst=fsum(amounts[1:]),
                        big_before_loss=fsum(
                            float(x[field])
                            for x in sample
                            if x["big_before"] == "1" and float(x[field]) < 0
                        ),
                        big_before=sum(x["big_before"] == "1" for x in sample),
                    )
                )
    save(run / "locked_effects.csv", out)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
