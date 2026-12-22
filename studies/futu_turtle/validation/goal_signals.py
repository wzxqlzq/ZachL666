"""Independent feature reconstruction & execution diagnostic for selected 16861 only."""

from collections import defaultdict, deque
from pathlib import Path
import sys, shutil, json, math
from ..experiments.ndx_split import load, stats, rows, save
from ..experiments.report import table
from ..experiments.fees import fees
from studies.manage import verify


def reconstruct(h, pools):
    seq = defaultdict(lambda: deque(maxlen=251))
    ended = set()
    valid = set(h.sessions)
    for day in sorted(valid.union(*(a.rows.keys() for a in h.daily.values()))):
        ended.update(h.terminals.get(day, ()))
        for event in h.actions.get(day, ()):
            s = event.symbol
            if seq[s]:
                seq[s] = deque(
                    [tuple(x * event.multiplier for x in v) for v in seq[s]], maxlen=251
                )
        ranked = {}
        n = 0
        above = 0
        info = {}
        for s, ds in h.daily.items():
            if s in ended or day not in ds.rows:
                continue
            op, hi, lo, close, v = ds.rows[day]
            z = seq[s]
            if day in valid and len(z) >= 88:
                last = list(z)[-49:]
                sma = (sum(x[2] for x in last) + close) / 50
                floor = min(x[1] for x in last[-20:])
                a = last[-14:] + [(hi, lo, close)]
                atr = round(
                    sum(max(x[2], y[0]) - min(x[2], y[1]) for x, y in zip(a, a[1:]))
                    / 14,
                    8,
                )
                info[s] = (floor, atr)
                if s in pools[day] and atr > 0:
                    n += 1
                    above += int(close > sma)
                    if len(z) >= 250:
                        ranked[s] = (
                            close / z[-250][2] - 1,
                            close > z[-120][2] and lo < floor,
                        )
            z.append((hi, lo, close))
        if day in valid:
            top = sorted(ranked, key=lambda s: (-ranked[s][0], s))[:4]
            picks = [s for s in top if ranked[s][1] and above * 2 < n]
            yield (
                day,
                dict(
                    date=day,
                    above=above,
                    universe=n,
                    weak=above * 2 < n,
                    top=" ".join(top),
                    picks=" ".join(picks),
                ),
                info,
            )


def run(h, pools, phase, out):
    z = table(phase / "daily.csv")
    watch = {r["signal"]: r["eligible"] for r in table(phase / "signals.csv")}
    sessions = sorted(h.sessions)
    trace = []
    states = []
    for day, r, info in reconstruct(h, pools):
        if day != sessions[-1]:
            assert (str(day) in watch) == r["weak"], (day, r, watch.get(str(day)))
            assert watch.get(str(day), "") == r["picks"], (day, r, watch.get(str(day)))
        trace.append(r)
        states.append((r["picks"].split(), info))
    rows(out / (phase.name + "_ranks.csv"), trace)

    def test(no_rebuy):
        pos = {}
        cash = 60000.0
        v = []
        err = 0
        trips = 0
        count = 0
        for i, d in enumerate(sessions):
            sold = set()
            for a in h.actions.get(d, ()):
                if a.symbol in pos:
                    cash += a.cash * pos[a.symbol][0]
            for s in list(pos):
                q, mark, stop, sell = pos[s]
                if s in h.settlements.get(d, {}):
                    cash += h.settlements[d][s][0] * q
                    del pos[s]
                    continue
                if sell and d in h.daily[s].rows:
                    p = h.daily[s].rows[d][0] * 0.9995
                    cash += q * p - sum(fees(d, q, q * p, "SELL").values())
                    del pos[s]
                    sold.add(s)
                    count += 1
            if i > 0:
                picks, info = states[i - 1]
                for s in picks:
                    if (
                        len(pos) == 4
                        or s in pos
                        or s not in pools[d]
                        or d not in h.daily[s].rows
                    ):
                        continue
                    if s in sold and no_rebuy:
                        continue
                    c = h.daily[s].rows[sessions[i - 1]][3]
                    atr = info[s][1]
                    qty = math.floor(min(0.33, 0.0075 * c / (2 * atr)) * v[-1] / c)
                    if qty <= 0:
                        continue
                    p = h.daily[s].rows[d][0] * 1.0005
                    amount = qty * p + sum(fees(d, qty, qty * p, "BUY").values())
                    if amount > cash:
                        continue
                    if s in sold:
                        trips += 1
                    cash -= amount
                    pos[s] = [qty, p, p - 2 * atr, False]
                    count += 1
            for s, p in pos.items():
                if d not in h.daily[s].rows:
                    continue
                op, hi, lo, c, vol = h.daily[s].rows[d]
                p[1] = c
                p[3] = p[3] or lo < max(p[2], states[i][1][s][0])
            v.append(cash + sum(p[0] * p[1] for p in pos.values()))
            err = max(err, abs(v[-1] - float(z[i]["equity"])))
            if not no_rebuy:
                assert err < 1e-5, (d, v[-1], z[i])
        if no_rebuy:
            rows(
                out / (phase.name + "_no_rebuy.csv"),
                [dict(date=d, equity=w) for d, w in zip(sessions, v)],
            )
        return dict(
            **stats(v, v, 60000.0),
            fills=count,
            rebuys=trips,
            max_error=err if not no_rebuy else None,
        )

    return dict(standard=test(False), no_rebuy=test(True))


def main():
    root, old, audit, out = map(Path, sys.argv[1:])
    assert json.loads((out / "run.json").read_text())["references"] == verify(
        "futu_turtle"
    )
    assert json.loads((audit / "checks.json").read_text())["win"]["train"]["cfg"] == [
        "mom250",
        "dip20",
        4,
        "weak",
        "low20",
        2.0,
        0.0075,
    ]
    res = {}
    for phase in ("train", "validation"):
        h, pools = load(root, old, phase == "train")
        res[phase] = run(h, pools, audit / phase, out)
        print(phase, res[phase], flush=True)
        del h, pools
    save(out / "recheck.json", res)
    shutil.copyfile(Path(__file__), out / "check_source.py")


if __name__ == "__main__":
    main()
