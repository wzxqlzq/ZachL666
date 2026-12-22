"""Reconcile sealed outputs against daily quotes, recorded fees and daily wealth."""

import sys
from pathlib import Path
from collections import defaultdict
from math import fsum
import json
import gzip
import numpy as np
from .common import ROOT, market, seal, read, load, dump, write

PINS = {
    "001": "6f5c617ef106178fe290eed4f303df0ffcbc2d0911123f9f047313bba57fb91a",
    "002": "a07569978c76c1002e26586991c4020e5c89bfeef49c3475deb122d8dcf81fd5",
    "003": "aa1927532583ea44843d6ab6c69dbd002b4f93a98d675dc21cdfee288cc3bff2",
    "004": "a84b5537c341e99e300e08ed6f95f76491d796f56b520f048200926a1aa39c4a",
}
SAMPLES = {
    ("main_2_covered_guard02", "600886.SSE", "2018-12-19"),
    ("main_2_both_guard02", "601288.SSE", "2017-05-24"),
}


def run(root, ref, data):
    for k, v in PINS.items():
        assert seal(ROOT / k) == v
    with market(root, ref, data) as (m, p):
        from cnfreeze.ashare.book import fee

        dump(root / "pins.json", PINS)
        diagnoses, cases = [], []
        count = 0
        for run_id in ("002", "003", "004"):
            path = ROOT / run_id
            ds = load(path / "days.json")
            groups = defaultdict(list)
            for z in read(path / "probes.csv"):
                if int(z["added"]):
                    groups[
                        "_".join(z[x] for x in ("case", "init", "variant", "mode"))
                    ].append(z)
            with np.load(path / "nav.npz") as nav:
                for a in read(path / "accounts.csv"):
                    k = a["tag"]
                    wealth = nav[k][ds.index(a["start"]) :]
                    r = wealth[1:] / wealth[:-1] - 1
                    for name, score in dict(
                        total=np.prod(1 + r) - 1,
                        cagr=np.expm1(np.log1p(r).mean() * 252),
                        sharpe=np.sqrt(252) * r.mean() / np.std(r, ddof=1),
                        dd=np.max(
                            (np.maximum.accumulate(wealth) - wealth)
                            / np.maximum.accumulate(wealth)
                        ),
                    ).items():
                        assert abs(float(a[name]) - score) < 1e-10, (k, name)
                    rows = groups[k]
                    assert len(rows) == int(a["added"])
                    with gzip.open(path / "books" / (k + ".json.gz")) as f:
                        orders = json.load(f)["orders"]
                    filled = {}
                    slip = 0.001 if a["scenario"] == "slip" else 0.0005
                    for x in orders:
                        if not x["qty"]:
                            continue
                        s, d = x["symbol"], x["day"]
                        count += 1
                        assert (
                            x["signal"] < d
                            and abs(x["price"] - m.v.px[s][m.v.ix[d], 0]) < 1e-7
                        ), (k, x)
                        assert abs(x["price"] * x["qty"] - x["amount"]) < 1e-5
                        charges = fee(s, d, x["side"], x["qty"], x["price"], slip)
                        assert all(
                            abs(x[name] - cost) < 1e-6 for name, cost in charges.items()
                        ), (x, charges)
                        if x["reason"] == "add":
                            assert (s, d) not in filled
                            filled[s, d] = x["qty"]
                    assert filled == {
                        (z["symbol"], z["day"]): int(z["added"]) for z in rows
                    }
                    ratios, legs = [], []
                    up = exact = 0
                    for z in rows:
                        qty = int(z["added"])
                        ratios.append(qty / int(z["initial_qty"]))
                        exact += 2 * qty == int(z["initial_qty"])
                        old = int(z["held"]) * max(
                            0, float(z["open"]) - float(z["prior_stop"])
                        )
                        up += float(z["risk_after"]) > old + 1e-6
                        if not z["exit"]:
                            continue
                        legs.append(10000 * float(z["extra_net"]) / float(z["equity"]))
                        s = z["symbol"]
                        if (k, s, z["entry"]) in SAMPLES:
                            value = 0
                            for x in orders:
                                if (
                                    x["symbol"] != s
                                    or not z["entry"] <= x["day"] <= z["exit"]
                                    or not x["qty"]
                                ):
                                    continue
                                cost = fsum(
                                    x[name]
                                    for name in [
                                        "commission",
                                        "stamp",
                                        "transfer",
                                        "slippage",
                                    ]
                                )
                                value += (1 if x["side"] == "SELL" else -1) * x[
                                    "amount"
                                ] - cost
                                cases.append(
                                    dict(
                                        tag=k,
                                        symbol=s,
                                        date=x["day"],
                                        signal=x["signal"],
                                        signal_close=m.v.px[s][m.v.ix[x["signal"]], 3],
                                        side=x["side"],
                                        qty=x["qty"],
                                        price=x["price"],
                                        fees=cost,
                                        net_cash=value,
                                        stop_on_add=z["after_stop"],
                                        ideal_on_add=z["ideal"],
                                        actual_net=z["net"],
                                    )
                                )
                            assert abs(value - float(z["net"])) < 1e-5
                    assert len(legs) == int(a["closed"]) and sum(
                        x < 0 for x in legs
                    ) == int(a["extra_loss"])
                    diagnoses.append(
                        dict(
                            run=run_id,
                            tag=k,
                            filled=len(rows),
                            same_open_risk_up=up,
                            exact_half=exact,
                            median_fraction=np.median(ratios) if ratios else "",
                            leg_bps_mean=np.mean(legs) if legs else "",
                            leg_bps_median=np.median(legs) if legs else "",
                            leg_bps_ex_top3=np.mean(sorted(legs)[:-3])
                            if len(legs) > 3
                            else "",
                        )
                    )
        assert len(cases) == 6 and len(diagnoses) == 152
        write(root / "cases.csv", cases)
        write(root / "checks.csv", diagnoses)
        dump(
            root / "verified.json",
            dict(accounts=len(diagnoses), orders_filled=count, examples=len(SAMPLES)),
        )
        print("reconciled", len(diagnoses), count)


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
