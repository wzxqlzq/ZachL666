"""Compare the breadth of the two position sizes on identical market dates."""

from collections import defaultdict
from pathlib import Path
from statistics import mean
import csv
import sys
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round11 import verify
from studies.cn_trade.validation.round1 import rows, save


def main(run):
    verify(run)
    snap(run, "validation/mix_round11.py")
    history = defaultdict(dict)
    lots = defaultdict(list)
    fills = defaultdict(list)
    for r in rows(run / "add_fills.csv"):
        fills[r["case"]].append((r["date"], r["symbol"], r["layer"]))
    for rule in ("S0", "F10"):
        for x in rows(run / f"positions_{rule}.csv"):
            lots[x["case"]].append((x["entry"], x["symbol"], x["exit"]))
        with (run / f"daily_{rule}.csv").open(encoding="utf-8-sig") as f:
            for x in csv.DictReader(f):
                history[x["case"]][x["date"]] = tuple(
                    float(x[k]) for k in ("positions", "effective", "top3", "usage")
                )
    out = []
    for rule in ("S0", "F10"):
        for suffix in ("", "_U"):
            for small, large in (("D", "C"), ("Quarter", "Half")):
                low = rule + "_" + small + suffix
                high = rule + "_" + large + suffix
                a, b = history[low], history[high]
                assert len(a) == len(b) == 2417 and a.keys() == b.keys()
                for tag in ("all", "post", *map(str, range(2017, 2027))):
                    left, right = (
                        ("2017", "2027")
                        if tag == "all"
                        else ("2022", "2027")
                        if tag == "post"
                        else (tag, str(int(tag) + 1))
                    )
                    dates = [d for d in a if left <= d < right]

                    def diff(k, a=a, b=b, dates=dates):
                        return [a[d][k] - b[d][k] for d in dates]

                    def buckets(source, low=low, high=high, left=left, right=right):
                        return [
                            {r for r in source[t] if left <= r[0] < right}
                            for t in (low, high)
                        ]

                    ll, hh = buckets(lots)
                    lf, hf = buckets(fills)
                    active = [d for d in dates if a[d][0] > 0 and b[d][0] > 0]
                    out.append(
                        dict(
                            case=low,
                            base=high,
                            period=tag,
                            days=len(dates),
                            positions_diff=mean(diff(0)),
                            effective_diff=mean(diff(1)),
                            top3_diff=mean(diff(2)),
                            usage_diff=mean(diff(3)),
                            more_names=mean(x > 0 for x in diff(0)),
                            more_effective=mean(x > 0 for x in diff(1)),
                            fewer_top3=mean(x < 0 for x in diff(2)),
                            active_both=len(active),
                            effective_active_diff=mean(
                                a[d][1] - b[d][1] for d in active
                            ),
                            same_buys_and_exits=len(ll & hh),
                            trades_low=len(ll),
                            trades_high=len(hh),
                            same_add_slots=len(lf & hf),
                            adds_low=len(lf),
                            adds_high=len(hf),
                        )
                    )
    save(run / "diversification.csv", out)
    print(len(out), "paired breadth rows")
    for x in out:
        if x["period"] == "all" and "_D" in x["case"]:
            print(x)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
