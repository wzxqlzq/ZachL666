"""Calendar-paired price diagnostics. No portfolio returns are inferred."""

from pathlib import Path
import sys
import runpy
import numpy as np
from .common import read, write, seal, load, dump, guard, LIMIT, PIT_SHA
from .panel import presence, opening
from studies.manage import digest

PIN = "559fa8de01d5549e36c976f0af8d9e1ff8807e7e7fa27a82dd4de08d0b5eac18"
SEED = 20261221


def bands(ref):
    old = runpy.run_path(str(ref / "cn_bands_v1/rules.py"))
    n = 0
    for s in ["600000.SSE", "000001.SZSE", "300010.SZSE", "688001.SSE", "302132.SZSE"]:
        for cut, day in [(1, "2020-08-21"), (0, "2020-08-24")]:
            for p in (31, 50, 146, 255, 312, 999, 1000, 19999):
                alias = s if s != "302132.SZSE" else "300114.SZSE"
                lo, hi = old["limit_prices"](alias, day, p / 100)
                a, b = round(lo * 100), round(hi * 100)
                cap = min(b, p * 102 // 100)
                q = np.array([a - 1, a, cap, cap + 1, b - 1, b, b + 1])
                flags = opening(s, np.zeros(len(q), int), q, p, 0, cut)
                assert flags.tolist() == [
                    int(a <= v < b) + int(a <= v < b and v <= cap) for v in q
                ]
                n += len(q)
    return n


def paired_ci(diff, weight, block):
    x = np.array(diff)
    w = np.array(weight)
    n = len(w)
    assert len(x) == n and np.isfinite(x).all() and w.sum() > 0
    k = (n + block - 1) // block
    starts = np.random.default_rng([SEED, block, n]).integers(n, size=(5000, k))

    def sums(z):
        cum = np.r_[0, np.cumsum(np.tile(z, 2))]
        windows = starts + block
        windows[:, -1] = starts[:, -1] + n - (k - 1) * block
        return (cum[windows] - cum[starts]).sum(axis=1)

    den = sums(w)
    assert np.all(den > 0)
    return np.quantile(sums(x * w) / den, [0.025, 0.975])


def analysis(p, group, universe, code, calendar, meta):
    eligible = p[universe + "_eligible"]
    picks = p[universe + "_pick"]
    tops = p[universe + "_top"]
    names = p["names"]
    days = p["days"]
    limit = np.searchsorted(days, LIMIT, side="right")
    rows = []
    for i, pick in enumerate(picks):
        d = p["starts"][i]
        week = days[d]
        assert days[d - 1] == meta[i]["asof"] and week == meta[i]["week"]
        assert ",".join(names[pick]) == meta[i]["selected"] and eligible[i, pick].all()
        assert eligible[i].sum() == int(meta[i]["size"]) and set(pick) <= set(tops[i])
        ok = np.flatnonzero(eligible[i])
        if universe in ("CSI", "NDX", "bridge"):
            assert set(names[ok]) <= calendar[d]
        if universe in ("outside", "exliq"):
            assert not set(names[ok]) & calendar[d]
        vol = p["vol"][i]
        assert np.isfinite(vol[ok]).all()
        quintile = np.full(len(names), -1)
        quintile[ok[np.argsort(vol[ok], kind="stable")]] = (
            np.arange(len(ok)) * 5 // len(ok)
        )
        assert np.all(p["flags"][1, i] <= p["flags"][0, i])
        selected = np.zeros(len(names), bool)
        selected[pick] = True
        sig = p["breakout"][i]
        live = eligible[i].copy()
        if universe in ("NDX", "CSI", "bridge", "outside", "exliq"):
            for j in range(d + 1, p["nxt"][i]):
                if calendar[j] != calendar[d]:
                    still = np.isin(names, list(calendar[j]))
                    if universe in ("outside", "exliq"):
                        still = ~still
                    live[(sig >= j) & ~still] = False
        for kind, measure in enumerate(["open20", "open60", "break20"]):
            end = p["nxt"][i] - 1 if kind == 2 else d
            h = 60 if kind == 1 else 20
            if end + h > limit:
                continue
            trigger = kind == 2
            v = p["returns"][kind, i]
            avail = (p["flags"][kind, i] >= code) & (live if trigger else eligible[i])
            assert np.isfinite(v[avail]).all()
            stopped = p["stopped"][kind, i]
            stress = np.where(stopped, -1.0, v)
            new = avail & selected
            possible = (live & (sig >= 0) if trigger else eligible[i]) & selected
            r = dict(
                universe=universe,
                market=group,
                execution="local"
                if group == "NDX"
                else ("auction" if code == 1 else "guard02"),
                measure=measure,
                week=week,
                last=days[end + h - 1],
                n=int(possible.sum()),
                available=int(new.sum()),
                pool_available=int(avail.sum()),
                stale=int((new & p["stale"][kind, i]).sum()),
                terminated=int((new & stopped).sum()),
                pool_stopped=int((avail & stopped).sum()),
            )
            pairs = []
            if trigger:
                for t in np.unique(sig[new]):
                    mask = avail & (sig == t)
                    controls = mask & ~selected
                    if not controls.any():
                        continue
                    samples = mask & selected
                    pairs.append(
                        [
                            samples.sum(),
                            v[samples].mean(),
                            v[controls].mean(),
                            stress[samples].mean() - stress[controls].mean(),
                        ]
                    )
            elif new.any():
                pairs.append(
                    [
                        1,
                        v[new].mean(),
                        v[avail].mean(),
                        stress[new].mean() - stress[avail].mean(),
                    ]
                )
            if pairs:
                w, a, b, z = np.array(pairs).T
                total = w.sum()
                own, other, worst = [np.average(x, weights=w) for x in (a, b, z)]
            else:
                total = own = other = worst = 0
            r.update(
                weight=int(total),
                selected=own,
                baseline=other,
                diff=own - other,
                stress=worst,
            )
            if not trigger and total:
                matched = (
                    sum(
                        np.count_nonzero(new & (quintile == q))
                        * v[avail & (quintile == q)].mean()
                        for q in np.unique(quintile[new])
                    )
                    / new.sum()
                )
                r["vol_peer"] = own - matched
                for width in (10, 30):
                    alt = tops[i, :width]
                    alt = alt[avail[alt]]
                    r["r" + str(width)] = (
                        float(v[alt].mean() - other) if len(alt) else np.nan
                    )
            else:
                r.update(vol_peer=0, r10=0, r30=0)
            rows.append(r)
    return rows


def calc(rows, tag, ci):
    def vals(k):
        return np.array([x[k] for x in rows], float)

    w = vals("weight")
    assert w.sum() > 0
    d = vals("diff")

    def mu(k):
        v = vals(k)
        mask = np.isfinite(v) & (w > 0)
        return np.average(v[mask], weights=w[mask])

    r = rows[0]
    out = dict(
        universe=r["universe"],
        execution=r["execution"],
        measure=r["measure"],
        period=tag,
        weeks=len(rows),
        matched_weeks=int((w > 0).sum()),
        observations=int(w.sum()),
        opportunities=int(vals("n").sum()),
        available=int(vals("available").sum()),
        picked=mu("selected"),
        base=mu("baseline"),
        adv=mu("diff"),
        win=float((d[w > 0] > 0).mean()),
        median=float(np.median(d[w > 0])),
        stress=mu("stress"),
        stale=int(vals("stale").sum()),
        terminated=int(vals("terminated").sum()),
        stopped_pool=int(vals("pool_stopped").sum()),
        base_count=int(vals("pool_available").sum()),
    )
    assert abs(out["picked"] - out["base"] - out["adv"]) < 1e-10
    if r["measure"] != "break20":
        for key in ["r10", "r30", "vol_peer"]:
            out[key] = mu(key)
    else:
        out.update(r10="", r30="", vol_peer="")
    if ci:
        for size in (13, 26):
            a, b = paired_ci(d, w, size)
            out["lo" + str(size)] = a
            out["hi" + str(size)] = b
    return out


def main(root, src, data, ref):
    guard(root)
    assert seal(src) == PIN and digest(data / "manifest.json") == PIT_SHA
    assert ref.resolve() == (root.parent / "reference").resolve()
    checks = bands(ref)
    print("whole-fen buy screen boundary checks", checks)
    outputs = []
    selection = []
    full = []
    byyear = []
    profile = []
    for area, universes in load(src / "panels.json")["sets"].items():
        with np.load(src / (area + ".npz")) as z:
            p = dict(z)
        members = presence(data, "US" if area == "NDX" else "CN", p["days"])
        labels = read(src / (area + "_choices.csv"))
        selection += labels
        print("market", area, len(labels))
        for key in universes:
            rows = [x for x in labels if x["universe"] == key]
            assert len({r["week"] for r in rows}) == len(rows)

            def average(label, rows=rows):
                return np.mean([float(r[label]) for r in rows if r[label] != ""])

            profile.append(
                dict(
                    universe=key,
                    weeks=len(rows),
                    size=average("size"),
                    unique=len({v for r in rows for v in r["selected"].split(",")}),
                    retention=average("retained") / 10,
                    relaxed=sum(int(r["relaxed"]) for r in rows),
                    overlap=average("original_overlap") / 10 if area != "NDX" else "",
                    atr=average("atr"),
                    raw_atr=average("universe_atr"),
                    rank_overlap=np.mean(
                        [
                            len(
                                set(r["rank10"].split(","))
                                & set(r["selected"].split(","))
                            )
                            / 10
                            for r in rows
                        ]
                    ),
                )
            )
            for code in [1] if area == "NDX" else [1, 2]:
                a = analysis(p, area, key, code, members, rows)
                outputs += a
                for measure in ("open20", "open60", "break20"):
                    seq = [r for r in a if r["measure"] == measure]
                    for tag, sub in [
                        ("full", seq),
                        ("late", [r for r in seq if r["week"] >= "2022"]),
                        ("early", [r for r in seq if r["last"] < "2022"]),
                    ]:
                        full.append(calc(sub, tag, True))
                    for yr in sorted({r["week"][:4] for r in seq}):
                        sub = [r for r in seq if r["week"].startswith(yr)]
                        if any(r["weight"] for r in sub):
                            byyear.append(calc(sub, yr, False))
        del p
    write(root / "weekly.csv", outputs)
    write(root / "picks.csv", selection)
    write(root / "profile.csv", profile)
    write(root / "summary.csv", full)
    write(root / "annual.csv", byyear)
    assert len(full) == 13 * 3 * 3
    dump(
        root / "tests.json",
        dict(
            panels=PIN,
            whole_fen_checks=checks,
            bootstrap_seed=SEED,
            repetitions=5000,
            units=len(outputs),
            selections=len(selection),
        ),
    )
    print("verified", len(full), len(outputs), len(selection))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
