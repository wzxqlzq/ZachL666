"""Entry-based diagnostics. This module is not imported in the ranking/replay step."""

from statistics import mean, median


def subset(rows, period):
    return [
        r
        for r in rows
        if period == "full" or ((r["entry"] >= "2022") == (period == "2022+"))
    ]


def tag(q):
    if not q["exit"]:
        return dict(low="", low_loss="", fast="", loss="")
    low = float(q["peak_pct"]) < 10 - 1e-9
    loss = float(q["net_pct"]) < 0
    return dict(
        low=int(low),
        low_loss=int(low and loss),
        fast=int(low and int(q["sessions"]) <= 20 and q["reason"] == "fixed_stop"),
        loss=int(loss),
    )


def stats(rows):
    t = [q for q in rows if q["exit"]]
    n = len(t)

    def pct(x):
        return 100 * x / n if n else ""

    ret = [float(q["net_pct"]) for q in t]
    bad = [x for x in ret if x < 0]
    m = dict(
        closed=n,
        open=len(rows) - n,
        win_pct=pct(sum(x > 0 for x in ret)),
        mean_net_pct=mean(ret) if t else "",
        median_net_pct=median(ret) if t else "",
        mean_loss_pct=mean(bad) if bad else "",
        pnl=sum(float(q["pnl"]) for q in t),
        losses=sum(min(0, float(q["pnl"])) for q in t),
        low_losses=sum(float(q["pnl"]) for q in t if int(q["low_loss"])),
        low_pnl=sum(float(q["pnl"]) for q in t if int(q["low"])),
    )
    for k in ["low", "low_loss", "fast", "loss"]:
        count = sum(int(q[k]) for q in t)
        m[k] = count
        m[k + "_pct"] = pct(count)
    m["low_loss_share"] = 100 * m["low_losses"] / m["losses"] if m["losses"] else ""
    for v in (30, 50, 100):
        for k, count in [
            ("peak", sum(bool(q["day" + str(v)]) for q in t)),
            ("net", sum(x >= v for x in ret)),
        ]:
            m[f"{k}{v}"] = count
            m[f"{k}{v}_pct"] = pct(count)
    return m
