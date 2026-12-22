"""Extra credit paths and a separate, exploratory capped risk comparison."""

from collections import defaultdict
from pathlib import Path
import json
import sys
from zipfile import ZipFile

import numpy as np
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.experiments.replay import ROOT, REF, history, PIT_SHA
from studies.cn_cross.strategies.funding import Budget, Credit
from studies.cn_cross.validation.metrics import performance, rolling
from studies.cn_cross.validation.funding import weights
from studies.cn_cross.validation.pyramid import Inputs, audit
from studies.cn_cross.validation.pyramid_stats import PERIODS
from studies.manage import verify, digest
from vnpy_research.config import parse_config
from vnpy_research.analytics import summarize
from vnpy_research.data.pit import verify as verify_pit
from vnpy_research.reporting import export_market, write_csv, write_json


def run(root, data, previous, pin):
    meta = json.loads((root / "run.json").read_bytes())
    assert (
        __debug__
        and root.resolve().parent == ROOT.resolve()
        and meta["references"] == verify("cn_cross")
    )
    bundle = ROOT / previous / "CSI300_funding.zip"
    assert previous.isdigit() and digest(bundle) == pin
    with ZipFile(bundle) as z:
        spec = json.loads(z.read("design.json"))
        orig = json.loads(z.read("inputs.json"))
    assert digest(data / "manifest.json") == PIT_SHA
    verify_pit(data, json.loads((data / "manifest.json").read_bytes()))
    raw = spec["config"]
    raw["strategy"]["risk_per_trade"] = 0.005
    cfg = parse_config(raw)
    h, schedules = history(
        data, root, cfg, extra_schedules={"tw_v1": REF / "tw_v1/TW8.csv"}
    )
    assert digest(root / "bars.npy") == orig["bar_sha"]
    assert (
        json.loads((root / "inputs.json").read_bytes())["schedules"]
        == orig["schedules"]
    )
    events = defaultdict(list)
    for d in sorted(h.actions):
        for event in h.actions[d]:
            events[event.symbol].append(event)
    cases = {"A": "late", "B": "late", "C": "freepool", "E": "freepool"}
    write_json(
        root / "design.json",
        dict(
            parent=previous,
            pin=pin,
            config=raw,
            pools=spec["pools"],
            credit=cases,
            capped={"050": 0.005, "025": 0.0025},
            argv=sys.argv,
            plan=digest(root / "plan.md"),
        ),
    )
    accounts = {}
    for k, mode in cases.items():
        a = Budget(cfg, h, schedules[spec["pools"][k]], events, k, mode)
        a.credit = True
        a.b = Credit(a.market, a.a, mode)
        accounts[k, "U" + mode, 0.005] = a
    for tag, rate in [("050", 0.005), ("025", 0.0025)]:
        cfg2 = parse_config(
            dict(raw, strategy=dict(raw["strategy"], risk_per_trade=rate))
        )
        for k, ref in spec["pools"].items():
            accounts[k, "limit" + tag, rate] = Budget(
                cfg2, h, schedules[ref], events, k, "cap20"
            )
    past = h.completed(55)
    for d in sorted(h.sessions):
        h.rebase(past, d)
        bars = {s: daily[d] for s, daily in h.daily.items() if d in daily}
        for a in accounts.values():
            a.step(d, bars, past)
            assert a.a.equity > 0
        for s, b in bars.items():
            past[s].append(b)
            del past[s][:-55]
    v = Inputs(root, data)
    (root / "accounts").mkdir()
    extra = []
    checks = []
    capped = []
    for (k, m, rate), a in accounts.items():
        folder = root / "accounts" / (k if a.credit else m + k)
        result = a.finish()
        stats = summarize(result)
        stats["all_commission"] = stats["commission"] + sum(r["fee"] for r in a.log)
        export_market(folder, result, stats)
        write_csv(folder / "adds.csv", a.log)
        holdings = [[] for _ in range(2417)]
        t, legs, c = audit(
            folder,
            m if a.credit else "cap20",
            k,
            v,
            v.pools[spec["pools"][k]],
            rate,
            0.5,
            holdings=holdings,
        )
        c["mode"] = m
        if a.credit:
            assert not c["cash"] and not c["part"] and not any(r["partial"] for r in t)
        write(folder / "audit_legs.csv", legs)
        checks.append(c)
        nav = np.array(
            [INITIAL] + [float(r["equity"]) for r in read(folder / "equity_curve.csv")]
        )
        rr = np.diff(nav) / nav[:-1]
        arr = np.array(
            [weights(row, value) for row, value in zip(holdings, nav[1:], strict=True)]
        )
        for p, i in PERIODS:
            row = dict(case=k, mode=m, period=p, **performance(nav[i:], rr[i:]))
            if a.credit:
                extra.append(row)
            else:
                win = rolling(v.days[120 + i :], rr[i:])
                block = arr[i:]
                active = block[block[:, 0] > 0]
                capped.append(
                    dict(
                        **row,
                        rate=np.mean([val > 1 for _, val in win]),
                        names=block[:, 0].mean(),
                        usage=block[:, 1].mean(),
                        largest=max(block[:, 2]),
                        effective=active[:, 6].mean(),
                        weight=active[:, 4].mean(),
                        weight3=active[:, 5].mean(),
                        fills=sum(
                            r["layer"] > 1 and r["day"] >= v.days[120 + i] for r in legs
                        ),
                    )
                )
        print(k, m, c["fills"], c["max_error"])
    write(root / "checks.csv", checks)
    write(root / "extra.csv", extra)
    write(root / "capped.csv", capped)


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:])
