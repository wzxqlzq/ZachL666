"""Check whether omitting one execution cap would have changed any whole lots."""

from collections import defaultdict
from pathlib import Path
from math import fsum
import sys
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.validation.round1 import rows, save
from studies.cn_trade.validation.audit_round10 import equal


def main(run):
    snap(run, "validation/limits_round12.py")
    data = defaultdict(list)
    for x in rows(run / "buy_orders.csv"):
        if not x["case"].endswith("_C") and x["binding"]:
            data[x["case"], "first" if x["layer"] == "1" else "add"].append(x)
    result = []
    for (case, kind), table in sorted(data.items()):
        filled = [x for x in table if int(x["shares"])]
        risk_effect = funding_effect = changed_first = raw_short = 0
        for x in table:
            q = int(x["shares"])
            other = int(x["cash_cap"])
            if kind == "first":
                other = min(other, int(x["first_cap"]))
                changed_first += int(x["first_cap"]) != int(x["signal_request"])
                raw_short += q > int(x["signal_request"])
            assert q == min(other, int(x["risk_cap"]), int(x["funding_cap"]))
            risk_effect += q < min(other, int(x["funding_cap"]))
            funding_effect += q < min(other, int(x["risk_cap"]))
        result.append(
            dict(
                case=case,
                kind=kind,
                priced=len(table),
                filled=len(filled),
                risk_effect=risk_effect,
                funding_effect=funding_effect,
                adjusted_pending=changed_first,
                above_unadjusted_request=raw_short,
                risk_tighter=sum(float(x["atr_pct"]) > 0.05 for x in filled),
                max_atr=max(float(x["atr_pct"]) for x in filled),
                above_first_fill=sum(
                    int(x["shares"]) > int(x["first_filled"]) for x in filled
                ),
                above_first_cap=sum(
                    int(x["shares"]) > int(x["first_cap"]) for x in filled
                ),
            )
        )
    for k in ("S0_C", "F10_C"):
        old = rows(run.parent / "018/summary.csv")
        for tag in ("all", "post"):
            a = next(r for r in old if r["case"] == k and r["period"] == tag)
            b = next(
                r
                for r in rows(run / "summary.csv")
                if r["case"] == k and r["period"] == tag
            )
            for name in (
                "opening",
                "closing",
                "sharpe",
                "annual",
                "drawdown",
                "commission",
                "slippage",
                "buys",
                "adds",
            ):
                equal(a[name], b[name], 0.0001)
    for r in rows(run / "attribution.csv"):
        equal(
            fsum(
                [float(r["first_gain"]), float(r["add_gain"]), float(r["other_path"])]
            ),
            r["pnl_delta"],
        )
    save(run / "limits.csv", result)
    print("Verified execution limits, 018 fees and paired exit differences")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
