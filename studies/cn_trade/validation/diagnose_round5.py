"""Same-entry outcomes and subsequent returns. None enter order generation."""

from pathlib import Path
from statistics import mean, median
import sys

from studies.cn_trade.experiments.prepare_round2 import check, snap
from studies.cn_trade.strategies.round5 import NAMES
from studies.cn_trade.validation.round1 import rows, save, same
from studies.cn_trade.validation.round2 import stats


def follow(group):
    observed = [r for r in group if r["post_max"]]
    assert all(r["status"] == "CLOSED" and float(r["net"]) > 0 for r in observed)
    n = len(observed)
    hit = sum(float(r["post_max"]) >= 0.1 - 1e-12 for r in observed)
    return dict(
        wins=len(group),
        observed=n,
        excluded=len(group) - n,
        hit=hit,
        rate=hit / n if n else None,
        still_up=mean(float(r["post_end"]) > 0 for r in observed) if n else None,
        end_median=median(float(r["post_end"]) for r in observed) if n else None,
        end_mean=mean(float(r["post_end"]) for r in observed) if n else None,
    )


def main(run):
    check(run)
    path = run / "single"
    matched = []
    later = []
    for p, start in (("all", "2017"), ("post", "2022")):
        for k in NAMES:
            f = [
                x
                for x in rows(path / f"{k}.csv")
                if x["exit"] >= start and float(x["net"]) > 0
            ]
            later.append(dict(cohort="actual", case=k, period=p, **follow(f)))
        for base in ("V1", "V0"):
            fixed = {k: rows(path / f"{base}_fixed_{k}.csv") for k in NAMES}
            ref = fixed[base]
            for x in fixed.values():
                for t, r in zip(x, ref, strict=True):
                    assert all(
                        t[f] == r[f]
                        for f in (
                            "symbol",
                            "entry",
                            "price",
                            "shares",
                            "group",
                            "buy_signal",
                            "rank",
                        )
                    )
            ids = [i for i, t in enumerate(ref) if t["entry"] >= start]
            closed = {
                i
                for i in ids
                if all(x[i]["status"] == "CLOSED" for x in fixed.values())
            }
            green = [i for i in ids if all(x[i]["post_end"] for x in fixed.values())]
            for k, v in fixed.items():
                later.append(
                    dict(cohort=base, case=k, period=p, **follow([v[i] for i in green]))
                )
                for group in ("all", "low", "mid", "high"):
                    ix = [i for i in ids if group == "all" or ref[i]["group"] == group]
                    assert ix
                    ret = [float(v[i]["ret"]) for i in ix]
                    gain = [float(v[i]["ret"]) - float(ref[i]["ret"]) for i in ix]
                    sub = [v[i] for i in ix if i in closed]
                    st = stats(sub)
                    matched.append(
                        dict(
                            cohort=base,
                            case=k,
                            period=p,
                            group=group,
                            n=len(ix),
                            marked=mean(ret),
                            median=median(ret),
                            advantage=mean(gain),
                            better=sum(g > 1e-10 for g in gain),
                            worse=sum(g < -1e-10 for g in gain),
                            changed=sum(v[i]["exit"] != ref[i]["exit"] for i in ix),
                            open=sum(not v[i]["exit"] for i in ix),
                            days=mean(int(v[i]["days"]) for i in ix),
                            common=len(sub),
                            avg_ret=st["avg_ret"],
                            ratio=st["ratio"],
                            avg_lost=st["avg_lost"],
                        )
                    )
    for r in matched:
        if r["group"] != "all":
            continue
        sub = [
            x
            for x in matched
            if x["cohort"] == r["cohort"]
            and x["period"] == r["period"]
            and x["case"] == r["case"]
            and x["group"] != "all"
        ]
        assert sum(x["n"] for x in sub) == r["n"]
        same(sum(x["n"] * x["marked"] for x in sub) / r["n"], r["marked"])
    save(run / "metrics/matched.csv", matched)
    save(run / "metrics/follow.csv", later)
    snap(run, "validation/diagnose_round5.py")
    print(len(matched), "matched groups", len(later), "follow-up groups")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
