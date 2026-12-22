"""Post-study diagnostic. One predeclared deletion of the volatility component."""

from pathlib import Path
import sys
import numpy as np
from .common import seal, read, load, write, guard, dump, PIT_SHA
from studies.manage import digest
from .panel import raw, build
from .rank import groups
from .compare import PIN, analysis, calc
from ..strategies.cap import choose

BASE = "65d5d22f4169ed2c75adcfef4f726b95a599d964980769a147e252218ada607d"


def main(root, source, panels, base, data):
    guard(root)
    assert (
        seal(panels) == PIN
        and seal(base) == BASE
        and digest(data / "manifest.json") == PIT_SHA
    )
    meta, grid = raw(source)
    out = []
    alternate = []
    diagnostics = []
    with_count = 0
    for area, sets in load(panels / "panels.json")["sets"].items():
        p = build(data, area, meta, grid)
        rows = read(panels / (area + "_choices.csv"))
        with np.load(panels / (area + ".npz")) as cache:
            assert np.array_equal(cache["vol"], p.scores[:, :, 0], equal_nan=True)
            for key in ("returns", "flags", "stale", "breakout", "stopped"):
                assert np.array_equal(cache[key], getattr(p, key), equal_nan=True)
            candidates = {k: cache[k + "_pick"] for k in sets}
            top = {k: cache[k + "_top"] for k in sets}
            eligible = {k: cache[k + "_eligible"] for k in sets}
        labels = {g: [x.copy() for x in rows if x["universe"] == g] for g in sets}
        for i, t in enumerate(p.starts[: len(labels[sets[0]])]):
            for g, ix in groups(p, area, i, t).items():
                assert np.array_equal(np.flatnonzero(eligible[g][i]), ix)
                sc, hist = p.scores[i, ix], p.ret[ix, t - 60 : t]
                old, ranking, _, _ = choose(sc, hist)
                assert np.array_equal(candidates[g][i], ix[old]) and np.array_equal(
                    top[g][i], ix[ranking[:30]]
                )
                with_count += 1
                revised, order, _, relaxed = choose(sc, hist, omit_atr=True)
                candidates[g][i] = ix[revised]
                top[g][i] = ix[order[:30]]
                new = ",".join(p.names[ix[revised]])
                orig = labels[g][i]["selected"]
                assert orig == ",".join(p.names[ix[old]])
                labels[g][i]["selected"] = new
                alternate.append(
                    dict(
                        universe=g,
                        week=p.days[t],
                        selected=new,
                        relaxed=relaxed,
                        overlap=len(set(old) & set(revised)) / 10,
                        in_index=len(set(orig.split(",")) & p.member[t]) / 10,
                        eligible=len(ix),
                        pool_in_index=len(set(p.names[ix]) & p.member[t]) / len(ix),
                        atr=np.mean(sc[revised, 0]),
                    )
                )
        common = vars(p)
        common["vol"] = p.scores[:, :, 0]
        for g in sets:
            common[g + "_pick"] = candidates[g]
            common[g + "_top"] = top[g]
            common[g + "_eligible"] = eligible[g]
            subset = [r for r in alternate if r["universe"] == g]
            diagnostics.append(
                dict(
                    universe=g,
                    **{
                        c: np.mean([z[c] for z in subset])
                        for c in ("overlap", "in_index", "pool_in_index", "atr")
                    },
                )
            )
            for code in [1] if area == "NDX" else [1, 2]:
                x = analysis(common, area, g, code, p.member, labels[g])
                for measure in ("open20", "open60", "break20"):
                    y = [r for r in x if r["measure"] == measure]
                    for tag, u in [
                        ("full", y),
                        ("late", [r for r in y if r["week"] >= "2022"]),
                    ]:
                        out.append(calc(u, tag, True))
        print("paired", area, with_count)
        del common, p, eligible, candidates, top
    assert with_count == 3496 and len(out) == 78
    write(root / "attribution.csv", diagnostics)
    write(root / "no_atr.csv", out)
    write(root / "selections.csv", alternate)
    dump(root / "sources.json", dict(panels=PIN, main=BASE, checks=with_count))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
