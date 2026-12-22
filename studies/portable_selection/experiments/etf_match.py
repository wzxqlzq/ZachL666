"""Retrospective passive benchmark. No editing the live strategy or its accounts."""

from pathlib import Path
import os
import sys
import duckdb
import numpy as np
from studies.manage import digest
from .common import seal, guard, write, dump, load, read, ROOT, DB_SHA, LIMIT
from .cn_analysis import metrics, MODES
from .paper_stress import KEY
from .paper_feed import LAUNCH

PINS = {
    "063": "905ec9b182aee320d74a41cd3548759d0ea96705c317d9d050933152691dd41e",
    "070": "bbeeea8295569cb961c0c29ab94399f50676f469fada36771e238101b7372627",
    "075": "76f18b653ed23da71fb7a60c0f1af5f2aca9ed9370a0fc222cd17d4b2f58d9fc",
    "077": "4ee32c3f9fec31bdd9f23b9d0c295d7d026f19d6a3f20bd3cd069d9a757577ba",
}
SPLIT = "2022-08-29"
FACTOR = 1.14539
CASH = {
    "2024-05-17": (0.087, "2024-05-22"),
    "2025-01-16": (0.091, "2025-01-21"),
    "2026-01-16": (0.062, "2026-01-21"),
    "2026-07-15": (0.149, "2026-07-20"),
}
BASE = 10_000_000


def tape(root, storage, db, days):
    assert digest(db) == DB_SHA
    raw = storage / "077/tape"
    html = (raw / "fund.html").read_text(encoding="utf-8")
    for d, (c, p) in CASH.items():
        assert f"{d}</td><td>每10份派现金{c * 10:.4f}元</td><td>{p}" in html
    series = {
        q["day"]: [float(q[k]) for k in ("open", "high", "low", "close")]
        for q in load(raw / "sina.json")
        if days[0] <= q["day"] <= days[-1]
    }
    assert list(series) == days, (len(series), len(days), set(days) - set(series))
    with duckdb.connect(
        str(db),
        read_only=True,
        config={
            "threads": 1,
            "temp_directory": os.environ["TMPDIR"],
            "memory_limit": "100MB",
        },
    ) as con:
        local = con.execute(
            """select cast(trade_date as varchar),open,high,low,close from etf_daily where symbol='510500' and trade_date between ? and ? order by trade_date""",
            [days[0], LIMIT],
        ).fetchall()
    assert [x[0] for x in local] == days[:2364]
    conflict = [
        dict(day=d, local=str(list(x)), sina=str(series[d]))
        for d, *x in local
        if list(x) != series[d]
    ]
    if conflict:
        write(root / "conflicts.csv", conflict)
    print("paired OHLC", len(local), "differences", len(conflict), "latest", days[-1])
    assert all(x[0] == series[d][0] and x[3] == series[d][3] for d, *x in local)
    bars = np.array([series[d] for d in days])
    assert (
        np.all(np.isfinite(bars))
        and bars.min() > 0
        and np.all(bars[:, 2] <= bars[:, 3])
        and np.all(bars[:, 1] >= bars[:, 3])
    )
    assert days[days.index(SPLIT) - 1] == "2022-08-26"
    return bars


def hold(days, bars):
    # Frictionless total return at market prices. Fractions are allowed.
    price = bars[:, 3]
    prev = np.r_[bars[0, 0], price[:-1]]
    div = np.array([CASH.get(d, (0, ""))[0] for d in days])
    units = np.array([FACTOR if d == SPLIT else 1 for d in days])
    nav = BASE * np.r_[1.0, np.cumprod(units * (price + div) / prev)]
    count = BASE / bars[0, 0]
    for j in range(len(days)):
        count *= units[j]
        count += count * div[j] / price[j]
        assert abs(nav[j + 1] - count * price[j]) < 1e-4
    return nav


def account(days, bars):
    # Sensitivity: buy 100-unit lots, fees and slippage. Cash available after pay date.
    cash = BASE
    qty = 0
    nav = [BASE]
    due = {}
    for i, d in enumerate(days):
        if d == SPLIT:
            qty = int(qty * FACTOR)
        if d in CASH:
            c, pay = CASH[d]
            due[pay] = round(c * qty, 2)
        paid = sum(due.pop(k) for k in list(due) if k < d)
        cash += paid
        if not i or paid:
            op = bars[i, 0]
            n = int(cash / (op * 1.001 * 100)) * 100
            while n:
                cost = op * n * 1.0005 + max(5.0, op * n * 0.0005)
                if cost <= cash:
                    break
                n -= 100
            if n:
                qty += n
                cash -= cost
        assert cash >= 0
        nav.append(cash + sum(due.values()) + qty * bars[i, 3])
    return np.array(nav)


def period(days, nav, group, lo=0, hi=None):
    if hi is None:
        hi = len(days)
    rows = []
    for k, series in nav.items():
        sub = series[lo : hi + 1]
        assert len(series) == len(days) + 1 and len(sub) > 1
        q = metrics(sub)
        for f in ["peak", "valley"]:
            j = lo + q[f]
            q[f] = days[j - 1] if j else "INITIAL"
        diff = (
            np.diff(sub) / sub[:-1]
            - np.diff(nav["510500"][lo : hi + 1]) / nav["510500"][lo:hi]
        )
        te = float(np.std(diff, ddof=1) * np.sqrt(252))
        rows.append(
            dict(
                period=group,
                first=days[lo],
                last=days[hi - 1],
                n=hi - lo,
                asset=k,
                **q,
                te=te,
                ir=diff.mean() * 252 / te if te else "",
            )
        )
    for x in rows:
        x["edge"] = x["total"] - rows[0]["total"]
        x["annual_points"] = x["cagr"] - rows[0]["cagr"]
    return rows


def run(root, storage, db):
    guard(root)
    assert storage.resolve() == ROOT.resolve()
    for k, v in PINS.items():
        assert seal(storage / k) == v
    common = load(storage / "063/sessions.json")
    tail = read(storage / "070/2026-09-25_guard02_daily.csv")
    days = common + [r["day"] for r in tail]
    assert len(days) == 2420 and sorted(set(days)) == days and days[-1] == LAUNCH
    bars = tape(root, storage, db, days)
    dump(
        root / "benchmark.json",
        dict(
            ETF="510500.SSE",
            pins=PINS,
            db=DB_SHA,
            split=SPLIT,
            ratio=FACTOR,
            cash=CASH,
            source="077/tape",
            first_open=bars[0, 0],
            end_close=bars[2363, 3],
            last_close=bars[-1, 3],
        ),
    )
    np.save(root / "etf.npy", bars)
    n = len(common)
    nav = {"510500": hold(common, bars[:n]), "510500_cost": account(common, bars[:n])}
    with np.load(storage / "063/curves.npz") as z:
        for mode in MODES:
            nav[mode] = z[f"base_0_CSI_{KEY}_{mode}"]
    rows = period(common, nav, "main")
    for year in range(2017, 2027):
        j = [i for i, d in enumerate(common) if d.startswith(str(year))]
        rows += period(common, nav, str(year), j[0], j[-1] + 1)
    for year in [2022, 2025]:
        rows += period(
            common,
            nav,
            "since" + str(year),
            next(i for i, d in enumerate(common) if d.startswith(str(year))),
        )
    for start in ["2026-01-05", "2026-09-25"]:
        lo = next(i for i, d in enumerate(days) if d >= start)
        book = {
            "510500": hold(days[lo:], bars[lo:]),
            "510500_cost": account(days[lo:], bars[lo:]),
        }
        for mode in MODES:
            raw = read(storage / "070" / (start + "_" + mode + "_daily.csv"))
            assert [x["day"] for x in raw] == days[lo:]
            book[mode] = np.array([BASE] + [float(x["nav"]) for x in raw])
        rows += period(days[lo:], book, "restart" + start)
    write(root / "metrics.csv", rows)
    write(
        root / "curves.csv",
        [
            dict(day=d, **{k: v[i + 1] for k, v in nav.items()})
            for i, d in enumerate(common)
        ],
    )
    print(
        "matched",
        len(rows),
        "initial pairs",
        [(t["asset"], round(float(t["total"]), 5)) for t in rows[:4]],
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
