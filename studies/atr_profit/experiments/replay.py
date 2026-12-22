"""Pre-specified factorial comparison. Keep each pair and a complete trade ledger."""

from bisect import bisect_left
from pathlib import Path
from math import fsum
import gzip
import json
import sys
from dataclasses import replace
import numpy as np
from .common import market, verify_book, write, dump, MODES, seal, ROOT
from .paired_stats import VARIANTS, analyze
from ..strategies.profit import make_class

SCENARIOS = ("main", "small", "room", "wide", "slip", "cold")


def metrics(nav):
    r = np.diff(nav) / nav[:-1]
    sigma = r.std(ddof=1)
    return dict(
        total=nav[-1] / nav[0] - 1,
        cagr=(nav[-1] / nav[0]) ** (252 / len(r)) - 1,
        sharpe=np.sqrt(252) * r.mean() / sigma,
        dd=1 - min(nav / np.maximum.accumulate(nav)),
        vol=sigma * np.sqrt(252),
    )


def account(root, p, m, b, case, mode, init, v, start, days, curves, events):
    initial = b.p["initial"]
    base = mode if (case, init, v) == ("main", 2, "plain") else False
    check = verify_book(p, m, b, initial, base)
    nav = np.array([initial] + [x["nav"] for x in b.daily])
    lo = bisect_left(days, start)
    assert np.all(nav[: lo + 1] == initial)
    k = (case, init, v, mode)
    assert k not in curves
    curves[k] = nav
    tag = "_".join(map(str, k))
    trades = {(x["symbol"], x["entry"]): x for x in b.done}
    assert len(trades) == len(b.done)
    assert len(
        [
            x
            for x in b.orders
            if x["side"] == "BUY" and x["qty"] and x["reason"] != "add"
        ]
    ) == len(trades)
    assert abs(fsum(x["net"] for x in b.done) - (nav[-1] - initial)) < 1e-5
    assert len(set((x["symbol"], x["entry"]) for x in b.probes)) == len(b.probes)
    subset = []
    for z in b.probes:
        key = z["symbol"], z["entry"]
        tr = trades[key]
        assert z["mark"] + 1e-10 >= z["base"] + 2 * z["n"]
        assert (
            z["entry"] <= z["signal"] < z["day"]
            and z["added"] <= z["submitted"] <= z["wanted"] <= z["initial_qty"] / 2
        )
        assert (tr["layers"] == 2) == bool(z["added"])
        if z["added"]:
            assert abs(tr["adds"] + tr["first"] - tr["net"]) < 1e-5
        sub = dict(
            case=case,
            init=init,
            variant=v,
            mode=mode,
            **z,
            exit=tr["exit"],
            net=tr["net"],
            extra_net=tr["adds"],
            final_px=b.exit_prices.get(key, ("", ""))[0],
            exit_kind=b.exit_prices.get(key, ("", ""))[1],
        )
        events.append(sub)
        subset.append(sub)
    with gzip.open(
        root / "books" / (tag + ".json.gz"), "xt", encoding="utf8", compresslevel=3
    ) as f:
        json.dump(dict(orders=b.orders, trades=b.done), f, separators=(",", ":"))
    filled = [x for x in subset if x["added"]]
    closed = [x for x in filled if x["exit"]]
    assert sum(x["reason"] == "add" and x["qty"] > 0 for x in b.orders) == len(filled)
    assert fsum(x["possible"] > 0 for x in subset) == b.guard_hits
    return dict(
        scenario=case,
        init=init,
        strategy=v,
        case=mode,
        variant=f"{case}_{init}",
        tag=tag,
        start=days[lo],
        end=days[-1],
        **metrics(nav[lo:]),
        mv=np.mean([x["mv"] / x["nav"] for x in b.daily[lo:]]),
        trades=len(trades),
        eligible=len(subset),
        cap=sum(x["status"] == "cap" for x in subset),
        cash=sum(x["status"] == "cash" for x in subset),
        budget=sum(x["status"] == "budget" for x in subset),
        lot=sum(x["status"] == "lot" for x in subset),
        sent=sum(x["submitted"] > 0 for x in subset),
        possible=b.guard_hits,
        added=len(filled),
        full=sum(x["added"] == x["wanted"] for x in filled),
        ratio=np.mean([x["added"] / x["initial_qty"] for x in filled])
        if filled
        else 0.0,
        closed=len(closed),
        loss=sum(x["net"] < 0 for x in closed),
        ideal_loss=sum(x["ideal"] < 0 for x in closed),
        broken=sum(x["ideal"] >= 0 and x["net"] < 0 for x in closed),
        extra_loss=sum(x["extra_net"] < 0 for x in closed),
        extra_net=fsum(x["extra_net"] for x in closed),
        worst=min([x["net"] / x["equity"] for x in closed] + [0.0]),
        mean_add_bps=np.mean([x["extra_net"] / x["equity"] * 1e4 for x in closed])
        if closed
        else 0.0,
        max_error=check["max_error"],
        actions=check["actions"],
        fees=fsum(
            fsum(x[k] for k in ("stamp", "commission", "transfer", "slippage"))
            for x in b.orders
        ),
    )


def run(root, ref, data, group):
    with market(root, ref, data) as (m, p):
        cls = make_class(p)
        days = m.v.days[120:]
        dump(root / "days.json", days)
        (root / "books").mkdir()
        curves, events, summary = {}, [], []
        variants = VARIANTS
        if group == "main":
            cases = SCENARIOS[:1]
        elif group == "stress":
            cases = SCENARIOS[1:]
        elif group == "target":
            cases = ("main", "small")
            cls.require_target = True
            pins = {
                "002": "a07569978c76c1002e26586991c4020e5c89bfeef49c3475deb122d8dcf81fd5",
                "003": "aa1927532583ea44843d6ab6c69dbd002b4f93a98d675dc21cdfee288cc3bff2",
            }
            for k, h in pins.items():
                assert seal(ROOT / k) == h
            dump(root / "prior.json", pins)
        elif group == "cost":
            cases = ("main", "small")
            variants = ("plain", "raw", "covered", "cost")
            pins = {
                "002": "a07569978c76c1002e26586991c4020e5c89bfeef49c3475deb122d8dcf81fd5",
                "003": "aa1927532583ea44843d6ab6c69dbd002b4f93a98d675dc21cdfee288cc3bff2",
            }
            for k, h in pins.items():
                assert seal(ROOT / k) == h
            dump(root / "prior.json", pins)
        else:
            raise ValueError(group)
        dump(
            root / "plan.json",
            dict(
                scenarios=cases,
                variants=variants,
                initial=[1, 2],
                modes=MODES,
                require_target=cls.require_target,
                policy=m.policy,
            ),
        )
        for scenario in cases:
            start = "2022-01-01" if scenario == "cold" else days[0]
            for init in (2, 1):
                for variant in variants:
                    for mode in MODES:
                        ex = p.executions("CN")[mode]
                        if scenario == "slip":
                            ex = replace(ex, slip=0.001)
                        b = cls(m, ex, init, variant, scenario, start).run(m.cal)
                        row = account(
                            root,
                            p,
                            m,
                            b,
                            scenario,
                            mode,
                            init,
                            variant,
                            start,
                            days,
                            curves,
                            events,
                        )
                        summary.append(row)
                    print(
                        row["tag"], round(row["sharpe"], 4), row["added"], row["loss"]
                    )
        assert len(p.validate_pairs(summary, set(variants))) == 2 * len(cases)
        assert len(curves) == len(cases) * 4 * len(variants)
        if group == "target":
            for z in events:
                assert z["submitted"] in (0, z["wanted"])
                assert z["possible"] in (0, z["wanted"])
            for k, case in zip(("002", "003"), cases, strict=True):
                with np.load(ROOT / k / "nav.npz") as old:
                    for key, nav in curves.items():
                        if key[0] == case and key[2] == "plain":
                            assert np.array_equal(old["_".join(map(str, key))], nav)
        if group == "cost":
            for k, case in zip(["002", "003"], cases, strict=True):
                with np.load(ROOT / k / "nav.npz") as old:
                    for key, nav in curves.items():
                        if key[0] == case and key[2] in ("plain", "raw"):
                            assert np.array_equal(old["_".join(map(str, key))], nav)
        write(root / "accounts.csv", summary)
        write(root / "probes.csv", events)
        np.savez_compressed(
            root / "nav.npz", **{"_".join(map(str, k)): v for k, v in curves.items()}
        )
        if group == "main":
            write(root / "paired.csv", analyze(curves, days))
        print(
            "finished", len(summary), len(events), max(x["max_error"] for x in summary)
        )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:4]), sys.argv[4])
