"""Descriptive comparisons on the same invested dates. Reuse only verified account tables."""

from statistics import mean

from common import args, read, save


def main():
    out = args().run
    checks = []
    for pair in read(out / "pairs.csv"):
        cut = "2017" if pair["period"] == "full" else "2022"
        left, right = pair["scheme"], pair["control"]

        def active(tag):
            return {
                r["day"]: r
                for r in read(out / "accounts" / tag / "daily.csv")
                if int(r["names"]) and r["day"] >= cut
            }

        x, y = active(left), active(right)
        common = sorted(x.keys() & y.keys())
        delta = lambda d, k: float(x[d][k]) - float(y[d][k])
        a = dict(
            scheme=left,
            control=right,
            period=pair["period"],
            joint_days=len(common),
            only_ladder=len(x) - len(common),
            only_control=len(y) - len(common),
        )
        for k in (
            "names",
            "effective",
            "stock_top1",
            "stock_top3",
            "usage",
            "top1",
            "top3",
        ):
            a["delta_" + k] = mean(delta(d, k) for d in common)
        a["effective_lower_pct"] = (
            100 * sum(delta(d, "effective") < -1e-7 for d in common) / len(common)
        )
        checks.append(a)
    save(out / "joint_days.csv", checks)
    fills = read(out / "fills.csv")

    def keys(tag):
        return [
            (r["date"], r["symbol"], r["layer"]) for r in fills if r["scheme"] == tag
        ]

    assert keys("U0250L") == keys("U0500L")
    for suffix in ["L", "0"]:

        def trades(tag):
            return [
                (r["entry"], r["symbol"], r["exit"], r["layer_count"])
                for r in read(out / "accounts" / (tag + suffix) / "positions.csv")
            ]

        assert trades("U0250") == trades("U0500")
    print(
        "Matched borrowing accounts by stock, trade dates and layer, across",
        len(keys("U0250L")),
        "additional buys per ladder.",
    )
    print(
        "On jointly invested days, difference in average effective names, top stock pp and mean exposure pp"
    )
    for a in checks:
        print(
            a["scheme"],
            a["period"],
            a["joint_days"],
            *(round(a["delta_" + k], 4) for k in ("effective", "stock_top1", "usage")),
        )


if __name__ == "__main__":
    main()
