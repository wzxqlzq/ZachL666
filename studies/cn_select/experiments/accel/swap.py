"""Post-hoc paired diagnostic. Exchange a single weekly selection with the other model."""

from datetime import date
import numpy as np
from settings import OUT, context, read, write
from study import interval
from vnpy_research.random_control import lockstep
from vnpy_research.selectors import Selection
from vnpy_research.analytics import summarize
from vnpy_research.reporting import export_market, write_csv


def run():
    m, strategy, h, _ = context()
    d = date(2025, 10, 13)
    anchor = date(2025, 10, 17)
    keys = ["R4_long", "A4"]
    old = {}
    for k in keys:
        old[k] = {
            date.fromisoformat(q["effective"]): Selection(
                date.fromisoformat(q["effective"]),
                date.fromisoformat(q["as_of"]),
                tuple(q["symbols"].split(",")),
            )
            for q in read(OUT / "cases" / k / "selections.csv")
        }
    assert set(old["A4"][d].symbols) - set(old["R4_long"][d].symbols) == {"600025.SSE"}
    assert set(old["R4_long"][d].symbols) - set(old["A4"][d].symbols) == {"600941.SSE"}
    schedules = [
        {**old[k], d: old[other][d]} for k, other in zip(keys, keys[::-1], strict=True)
    ]
    dest = OUT / "swap"
    dest.mkdir()
    rows = []
    for k, sch, res in zip(
        keys, schedules, lockstep(m, strategy, h, schedules), strict=True
    ):
        assert len(sch) == 510 and [j for j in sch if sch[j] != old[k][j]] == [d]
        folder = dest / k
        export_market(folder, res, summarize(res))
        write_csv(
            folder / "selections.csv",
            [
                dict(
                    effective=v.effective,
                    as_of=v.as_of,
                    count=len(v.symbols),
                    symbols=",".join(v.symbols),
                )
                for v in sch.values()
            ],
        )
        prev = read(OUT / "cases" / k / "equity_curve.csv")
        assert all(
            float(q["equity"]) == x["equity"]
            for q, x in zip(prev, res.account.curve, strict=True)
            if x["time"].date() < anchor
        )
        for tag, p in [("original", OUT / "cases" / k), ("swap", folder)]:
            eq = read(p / "equity_curve.csv")
            tr = read(p / "trades.csv")
            nav = np.array([float(t["equity"]) for t in eq[1216:]])
            assert len(nav) == 1201 and eq[1217]["time"][:10] == "2022-01-04"
            r = np.diff(nav) / nav[:-1]
            z = interval(r[:, None])
            row = dict(key=k, scenario=tag, week=d, **{f: x[0] for f, x in z.items()})
            for code, entry in [
                ("600025.SSE", "2025-10-17"),
                ("600938.SSE", "2025-10-23"),
            ]:
                trades = [
                    q
                    for q in tr
                    if q["symbol"] == code and q["entry_time"][:10] == entry
                ]
                assert len(trades) <= 1
                for name in ["entry_shares", "net_pnl", "return_pct"]:
                    row[code[:6] + "_" + name] = trades[0][name] if trades else 0
            rows.append(row)
    write("swap_week.csv", rows)
    print("Matched 509 unmodified weeks, verified equity before trade divergence")
    for r in rows:
        print(r)


if __name__ == "__main__":
    run()
