"""Validate each individual exit and price the original Turtle entries across all arms."""

from pathlib import Path
import sys

from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.strategies.round3 import CASES, Exit
from studies.cn_trade.validation.round1 import save
from studies.cn_trade.validation.replay_round2 import SingleFill, audit, read_fills


class RoundThreeFill(SingleFill):
    rule = Exit

    @staticmethod
    def diagnostics(model, sym):
        return {"activated": model.activation.get(sym)}


def main(run):
    h, _ = load(run)
    replay = RoundThreeFill(h)
    folder = run / "single"
    folder.mkdir()
    snap(
        run,
        "validation/replay_round2.py",
        "validation/replay_round3.py",
        "validation/round1.py",
    )
    base, _, base_cash = read_fills(run / "accounts/S0")
    assert len(base) == 256
    for key in CASES:
        buys, trades, cash = read_fills(run / "accounts" / key)
        actual = []
        for order in buys:
            r = replay.play(order, key, cash[order["time"][:10]])
            audit(trades[order["symbol"], order["time"]], r)
            actual.append(r)
        save(folder / f"{key}_actual.csv", actual)
        fixed = (
            actual
            if key == "S0"
            else [replay.play(b, key, base_cash[b["time"][:10]]) for b in base]
        )
        save(folder / f"{key}_fixed.csv", fixed)
        print(
            key,
            "matched actual buys",
            len(actual),
            "fixed",
            len(fixed),
            "rights",
            sum(t["rights"] != 0 for t in actual + fixed),
            flush=True,
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
