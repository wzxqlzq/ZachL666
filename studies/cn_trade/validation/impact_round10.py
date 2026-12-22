"""Account for the terminal wealth difference, including marked open positions."""

from pathlib import Path
import sys

from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round10 import verify
from studies.cn_trade.validation.round1 import rows, save, same


def key(x):
    return x["symbol"], x["entry"]


def main(run):
    verify(run)
    trades = rows(run / "positions.csv")
    changes = rows(run / "stop_changes.csv")
    layers = rows(run / "layer_pnl.csv")
    final = {
        x["case"]: float(x["closing"])
        for x in rows(run / "summary.csv")
        if x["period"] == "all"
    }
    paths = []
    totals = []
    for rule in ("S0", "F10"):
        left, right = rule + "_C_flat", rule + "_C"
        a, b = [
            {key(x): x for x in trades if x["case"] == case} for case in (left, right)
        ]
        z = {key(x): x for x in changes if x["exit_rule"] == rule}
        assert z.keys() <= a.keys()
        for k in sorted(a.keys() | b.keys(), key=lambda v: (v[1], v[0])):
            old = float(a[k]["net"]) if k in a else 0.0
            new = float(b[k]["net"]) if k in b else 0.0
            locked = float(z[k]["alt_net"]) if k in z else old
            category = (
                "both" if k in a and k in b else "only_C" if k in b else "only_flat"
            )
            paths.append(
                dict(
                    exit_rule=rule,
                    symbol=k[0],
                    entry=k[1],
                    presence=category,
                    flat_exit=a.get(k, {}).get("exit"),
                    locked_exit=z.get(k, {}).get("earlier", a.get(k, {}).get("exit")),
                    C_exit=b.get(k, {}).get("exit"),
                    flat_net=old,
                    locked_net=locked,
                    C_net=new,
                    fixed_effect=locked - old,
                    path_effect=new - locked,
                    total_effect=new - old,
                )
            )
        part = [r for r in paths if r["exit_rule"] == rule]
        closed = [x for x in z.values() if x["old_exit"]]
        affected = [x for x in closed if x["old_peak30"] == "True"]
        stable = min(float(x["delta"]) for x in closed)

        def money(case):
            by_lot = {key(x): x for x in layers if x["case"] == case}
            orig = {key(x): x for x in trades if x["case"] == case}
            assert by_lot.keys() == {k for k, x in orig.items() if int(x["layers"]) > 1}
            for k, x in by_lot.items():
                assert (
                    abs(
                        float(x["first_net"])
                        + float(x["add_net"])
                        - float(orig[k]["net"])
                    )
                    < 1e-6
                )
            return sum(float(x["add_net"]) for x in by_lot.values())

        summary = dict(
            exit_rule=rule,
            delta=final[right] - final[left],
            fixed_closed=sum(float(x["delta"]) for x in closed),
            fixed_open=sum(float(x["delta"]) for x in z.values() if not x["old_exit"]),
            other_path=sum(x["path_effect"] for x in part),
            matched_path=sum(x["path_effect"] for x in part if x["presence"] == "both"),
            only_C=sum(x["path_effect"] for x in part if x["presence"] == "only_C"),
            only_flat=sum(
                x["path_effect"] for x in part if x["presence"] == "only_flat"
            ),
            flat_add_net=money(left),
            C_add_net=money(right),
            fixed_big=len(affected),
            big_worse=sum(float(x["delta"]) < 0 for x in affected),
            big_now_loss=sum(float(x["alt_net"]) < 0 for x in affected),
            fixed_ex_worst=sum(float(x["delta"]) for x in closed) - stable,
        )
        same(
            summary["delta"],
            summary["fixed_closed"] + summary["fixed_open"] + summary["other_path"],
        )
        same(summary["delta"], sum(x["total_effect"] for x in part))
        same(
            summary["other_path"],
            summary["matched_path"] + summary["only_C"] + summary["only_flat"],
        )
        print(summary, flush=True)
        totals.append(summary)
    save(run / "paths.csv", paths)
    save(run / "bridge.csv", totals)
    snap(run, "validation/impact_round10.py")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
