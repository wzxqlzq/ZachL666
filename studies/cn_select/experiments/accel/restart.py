"""Sensitivity only. Start every account from cash on the first 2022 trading day using the same weekly schedule."""

from datetime import date
import numpy as np
from settings import OUT, context, specs, read, write
from vnpy_research.random_control import lockstep
from vnpy_research.selectors import Selection
from vnpy_research.analytics import summarize
from vnpy_research.reporting import export_market
from study import interval, sharpe


def run():
    m, strategy, h, cal = context()
    schedules = []
    for k in specs:
        schedule = {}
        for r in read(OUT / "cases" / k / "selections.csv"):
            d = date.fromisoformat(r["effective"])
            if d.year >= 2022:
                schedule[d] = Selection(
                    d, date.fromisoformat(r["as_of"]), tuple(r["symbols"].split(","))
                )
        assert len(schedule) == 253 and min(schedule) == date(2022, 1, 4)
        schedules.append(schedule)
    dst = OUT / "restart"
    dst.mkdir()
    results = []
    for k, res in zip(specs, lockstep(m, strategy, h, schedules), strict=True):
        runs = res.account.curve
        assert all(r["equity"] == 1e7 and r["positions"] == 0 for r in runs[:1217])
        assert str(runs[1217]["time"])[:10] == "2022-01-04"
        nav = np.array([1e7] + [r["equity"] for r in runs[1217:]])
        days = [str(r["time"])[:10] for r in runs[1217:]]
        x = np.diff(nav) / nav[:-1]
        s = interval(x[:, None])
        last = [
            sharpe(x[i - 755 : i + 1])
            for i in range(755, len(x))
            if i == len(x) - 1 or days[i][:7] != days[i + 1][:7]
        ]
        summary = summarize(res)
        export_market(dst / k, res, summary)
        results.append(
            dict(
                key=k,
                **{field: v[0] for field, v in s.items()},
                amount=nav[-1] - nav[0],
                hits=sum(z > 1 for z in last),
                n=len(last),
                minimum=min(last),
            )
        )
    write("restart.csv", results)
    print("Same opening amount, no carried positions or orders, 1200 return days")


if __name__ == "__main__":
    run()
