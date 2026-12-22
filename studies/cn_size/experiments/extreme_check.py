"""Check P&L in security space from raw fills, independent of daily cash accounting."""

from collections import defaultdict
from math import fsum

import numpy as np
from common import args, close, dump, history, read, save, setup
from extreme_replay import SPECS


def rebuild(path, h, dates):
    ix = {v: i for i, v in enumerate(dates)}
    ex = {
        (r["symbol"], r["day"]): r
        for r in read(path / "entitlements.csv")
        if r["kind"] == "ex"
    }
    factors = {
        (v.symbol, str(d)): v.multiplier for d, rows in h.actions.items() for v in rows
    }
    n = len(dates)
    values = defaultdict(lambda: np.zeros(n))
    holdings = defaultdict(lambda: np.zeros(n, dtype=np.int64))
    for t in read(path / "trades.csv"):
        s = t["symbol"]
        i = ix[t["entry_time"][:10]]
        j = ix[t["exit_time"][:10]] if t["exit_time"] else n
        qty = int(t["entry_shares"])
        paid = qty * float(t["entry_price"]) * 1.0005
        assert float(t["rights_cost"]) == 0
        div = 0.0
        mark = None
        for k in range(i, min(j + 1, n)):
            key = (s, dates[k])
            if k > i and key in ex:
                ev = ex.pop(key)
                qty += int(ev["shares_added"])
                div += float(ev["dividend"])
                mark = round(mark * factors[key], 10)
            if k == j:
                break
            row = h.daily[s].data[k + 120]
            if row[4] > 0:
                mark = row[3]
            assert not holdings[s][k]
            holdings[s][k] = qty
            values[s][k] += mark * qty + div - paid
        if j < n:
            realised = float(t["exit_price"]) * qty * 0.9995 + div - paid
            close(realised, float(t["net_pnl"]))
            values[s][j:] += realised
        else:
            close(mark * qty + div - paid, float(t["net_pnl"]))
    assert not ex
    return values, holdings


def main():
    a = args()
    out = a.run
    cfg, m, ts, plan = setup(a)
    h = history(a, cfg, m, plan)
    d = [str(day) for day in h.dates[120:]]
    buys = read(out / "buys.csv")
    names = {r["symbol"]: r["name"] for r in buys}
    begin = d.index("2019-04-08")
    end = d.index("2020-03-27")
    jan = max(x for x in d if x.startswith("2022-01"))
    cases = [
        ("spring", "2019-04-08", "2020-03-27"),
        ("include_first", d[begin - 1], "2020-03-27"),
        ("january", "2021-12-31", jan),
        ("bank", "2022-01-05", "2022-03-10"),
        ("second_cut", "2022-11-25", "2023-10-31"),
        ("recent", "2021-12-31", d[-1]),
    ]
    summary = []
    attribution = []
    checks = {}
    figures = {(r["account"], r["period"]): r for r in read(out / "metrics.csv")}
    for r in read(out / "confidence.csv"):
        key = r["metric"]
        x = float(figures[r["account"], r["period"]][key])
        if r["comparison"] == "vs_base":
            x -= float(figures["base", r["period"]][key])
        close(x, float(r["estimate"]))
    for tag in SPECS:
        path = out / "accounts" / tag
        val, holdings = rebuild(path, h, d)
        curve = read(path / "equity_curve.csv")
        assert [r["time"][:10] for r in curve] == d
        eq = np.array([float(r["equity"]) for r in curve])
        err = float(np.max(np.abs(m.initial_cash + sum(val.values()) - eq)))
        assert err < 1e-5, err
        holdings_all = np.stack([holdings[s] for s in sorted(h.daily)])
        assert np.array_equal(
            (holdings_all > 0).sum(axis=0), [int(r["positions"]) for r in curve]
        )
        if tag == "base":
            first = curve
            held = holdings_all
        same = (held == holdings_all).all(axis=0) & np.array(
            [v == w for v, w in zip(curve, first, strict=True)]
        )
        checks[tag] = dict(
            max_error_yuan=err,
            first_diff=next((d[i] for i, b in enumerate(same) if not b), None),
            identical_spring=int(same[begin : end + 1].sum()),
            spring_sessions=end - begin + 1,
        )
        if tag == "cap50":
            assert same[begin : end + 1].all()
        for name, start, stop in cases:
            i = d.index(start)
            j = d.index(stop)
            part = eq[i : j + 1]
            dd = part / np.maximum.accumulate(part) - 1
            trough = int(dd.argmin())
            peak = int(part[: trough + 1].argmax())
            obs = [
                r
                for r in buys
                if r["account"] == tag and start < r["execution"] <= stop
            ]
            summary.append(
                dict(
                    account=tag,
                    case=name,
                    start=start,
                    end=stop,
                    sessions=j - i,
                    initial=eq[i],
                    final=eq[j],
                    pnl=eq[j] - eq[i],
                    pct=100 * (eq[j] / eq[i] - 1),
                    peak=d[i + peak],
                    trough=d[i + trough],
                    dd=100 * dd[trough],
                    clipped=sum(int(x["clipped"]) for x in obs),
                    cuts=sum(int(x["effective_cut"]) for x in obs),
                )
            )
            for key, l, r in [("range", i, j), ("drawdown", i + peak, i + trough)]:
                contrib = {s: series[r] - series[l] for s, series in val.items()}
                close(fsum(contrib.values()), eq[r] - eq[l])
                for s, amt in sorted(contrib.items(), key=lambda row: row[1]):
                    if abs(amt) > 1e-6:
                        attribution.append(
                            dict(
                                account=tag,
                                case=name,
                                part=key,
                                start=d[l],
                                end=d[r],
                                symbol=s,
                                name=names[s],
                                pnl=amt,
                                pp=100 * amt / eq[l],
                            )
                        )
        print(tag, checks[tag], flush=True)
    save(out / "case_summary.csv", summary)
    save(out / "case_symbols.csv", attribution)
    dump(out / "independent.json", checks)


if __name__ == "__main__":
    main()
