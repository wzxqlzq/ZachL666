"""Isolate the very profitable trades on which the ATR rule can have an effect."""

from pathlib import Path
import sys
from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.strategies.round4 import CASES, Exit
from studies.cn_trade.validation.round1 import save, same
from studies.cn_trade.validation.replay_round2 import SingleFill, read_fills, audit


class TestFill(SingleFill):
    rule = Exit

    @staticmethod
    def diagnostics(model, sym):
        return {"final_stage": model.final_stage.get(sym)}


def main(run):
    h, _ = load(run)
    sim = TestFill(h)
    out = run / "single"
    out.mkdir()
    snap(
        run,
        "validation/replay_round4.py",
        "validation/replay_round2.py",
        "validation/round1.py",
    )
    changes = []
    for key in CASES:
        buys, actual, cash = read_fills(run / "accounts/base" / key)
        records = []
        for buy in buys:
            start = buy["time"][:10]
            r = sim.play(buy, key, cash[start])
            audit(actual[buy["symbol"], buy["time"]], r)
            records.append(r)
            if key != "G3C":
                continue
            other = sim.play(buy, "V3", cash[start])
            assert r["final_stage"] == other["final_stage"]
            if not r["final_stage"]:
                same(r["net"], other["net"])
                assert r["exit"] == other["exit"]
            changes.append(
                dict(
                    symbol=buy["symbol"],
                    entry=start,
                    stage=r["final_stage"],
                    g_exit=r["exit"],
                    v_exit=other["exit"],
                    g_ret=r["ret"],
                    v_ret=other["ret"],
                    diff=other["ret"] - r["ret"],
                    g_lost=r["lost"],
                    v_lost=other["lost"],
                    g_peak=r["peak"],
                    v_peak=other["peak"],
                )
            )
        save(out / (key + ".csv"), records)
        print(key, len(records), "trades verified", flush=True)
    save(out / "G3C_to_V3.csv", changes)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
