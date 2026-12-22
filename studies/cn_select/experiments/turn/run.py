"""Only the weekly schedule changes. Use the project's unmodified shared-cash Turtle engine."""

import json
from collections import defaultdict
from vnpy_research.breadth import digest, project
from vnpy_research.random_control import lockstep
from vnpy_research.analytics import summarize
from vnpy_research.reporting import export_market, write_csv
from settings import SRC, OUT, ROOT, context, specs, write
from returns import load, aligned
from picker import build, schedules


def replay(ctx, ranks, roles, stage):
    m, strategy, h, cal = ctx
    sched = {k: project(cal, v, 10) for k, v in ranks.items()}
    assert all(
        len(ss) == 510
        and all(
            sel.as_of < d
            and len(sel.symbols) == 10
            and set(sel.symbols) <= set(m.eligible(d))
            for d, sel in ss.items()
        )
        for ss in sched.values()
    )
    dest = OUT / stage
    dest.mkdir()
    meta = []
    mix = []
    omit = {}
    diagnostics = []
    for k, res in zip(
        sched, lockstep(m, strategy, h, list(sched.values())), strict=True
    ):
        st = summarize(res)
        p = dest / k
        export_market(p, res, st)
        write_csv(
            p / "selections.csv",
            [
                dict(
                    effective=v.effective,
                    as_of=v.as_of,
                    count=len(v.symbols),
                    symbols=",".join(v.symbols),
                )
                for v in sched[k].values()
            ],
        )
        if stage == "cases" and k == "R4_long":
            for f in (
                SRC / name
                for name in [
                    "entitlements.csv",
                    "orders.csv",
                    "signals.csv",
                    "trades.csv",
                    "selections.csv",
                    "equity_curve.csv",
                ]
            ):
                assert (p / f.name).read_bytes() == f.read_bytes(), f
            print("Reference matches six source exports", flush=True)
        print(stage, k, st["closed"], round(st["sharpe"], 5), flush=True)
        if stage != "cases":
            continue
        daily = {}
        for d in sorted(h.sessions):
            if d in roles[k]:
                anchor = d
            daily[d] = anchor
        tag = {}
        for order in res.orders:
            if order.side != "BUY":
                continue
            a = order.signal_time.date()
            s = order.symbol
            week = daily[a]
            label = roles[k][week][s]
            meta.append(
                dict(
                    key=k,
                    week=week,
                    role=label,
                    symbol=s,
                    signal=a,
                    decision=order.time.date() if order.time else "",
                    status=order.status,
                    reason=order.reason,
                    filled=order.filled,
                )
            )
            if order.status == "FILLED":
                tag[s, order.time.date()] = (label, week)
        assert len(tag) == len(res.account.trades)
        totals = defaultdict(float)

        for q in res.account.trades:
            s = q["symbol"]
            d = q["entry_time"].date()
            label, week = tag[s, d]
            mix.append(dict(key=k, symbol=s, entry=d, role=label, week=week))
            if d.year >= 2022:
                totals[s] += q["net_pnl"]
        winner = max(totals, key=totals.get)
        omit[k + "_overall"] = (specs[k], winner)
        diagnostics.append(
            dict(key=k, test="overall", symbol=winner, pnl=totals[winner])
        )
        pair = "600089.SSE,600938.SSE"
        omit[k + "_pair"] = (specs[k], pair)
        diagnostics.append(dict(key=k, test="pair", symbol=pair, pnl=""))
    if meta:
        write("buy_orders.csv", meta)
        write("entry_roles.csv", mix)
        write("omitted.csv", diagnostics)
    return omit


def run():
    files = {
        str(p.relative_to(ROOT)): digest(p)
        for p in [ROOT / "plan.json", *sorted(SRC.rglob("*"))]
        if p.is_file()
    }
    (OUT / "inputs.json").write_text(json.dumps(files, indent=2))
    load()
    ret = aligned()
    ctx = context()
    print("PIT and CN_10 control verified", flush=True)
    panels = build(ctx)
    print("510 point-in-time weekly score panels ready", flush=True)
    ranks, roles = schedules(
        panels, ret, {k: (v, "") for k, v in specs.items()}, "cases"
    )
    omit = replay(ctx, ranks, roles, "cases")
    ranks, roles = schedules(panels, ret, omit, "exclude")
    replay(ctx, ranks, roles, "exclude")


if __name__ == "__main__":
    run()
