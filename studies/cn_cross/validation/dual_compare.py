"""Reconcile the three independent workstreams against signed local ledger snapshots."""

from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
from io import StringIO
from zipfile import ZipFile
import sys
from hashlib import sha256
from studies.manage import digest, verify
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.replay import ROOT, REF
from studies.cn_cross.experiments.dual import frozen
from studies.cn_cross.experiments.dual_report import LABEL, PORTFOLIO

SIZE = {
    "F0500L": "FP050",
    "R050_C050": "D",
    "R050_C025": "H25",
    "R050_C075": "H75",
    "R050_C100": "H10",
    "R025_C050": "Q50",
}
OTHER = {
    "FI": "行业过滤",
    "FR": "相关性过滤",
    "FIR": "行业与相关性过滤",
    "Layer": "分层止损",
}
TITLES = {**LABEL, **OTHER}
TEAM = {"size": "仓位管理", "trade": "退出机制", "select": "选股机制"}


def key(team, x):
    if team == "size":
        alias = x["scheme"]
        return "C", SIZE[alias], alias
    if team == "trade":
        alias = x["case"]
        exit_name, s = alias.split("_", 1)
        k = {"S0": "A", "F10": "B"}[exit_name]
    else:
        alias = x["scheme"]
        k = {"R4_long": "C", "TW8": "E"}[x["key"]]
        s = x["arm"]
    return k, {"C": "FP050", "F": "D", "Dual": "D"}.get(s, s), alias


def stats(team, x):
    if team == "trade":
        a, b, d, n = x["opening"], x["closing"], float(x["drawdown"]), int(x["n"])
    else:
        a, b, d, n = (
            x["start_equity"],
            x["final_equity"],
            float(x["max_drawdown_pct"]) / 100,
            int(x["days"]),
        )
    return dict(
        opening=float(a),
        end=float(b),
        annual=(float(b) / float(a)) ** (252 / n) - 1,
        drawdown=d,
        sharpe=float(x["sharpe"]),
    )


def table(z, name):
    return csv.DictReader(StringIO(z.read(name).decode("utf-8-sig")))


def run(root, pin):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    bundle = ROOT / "018/CSI300_dual.zip"
    assert digest(bundle) == pin
    local = defaultdict(Counter)
    with ZipFile(bundle) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            sha, p = line.split("  ", 1)
            assert sha256(z.read(p)).hexdigest() == sha
        scores = {
            (r["case"], r["mode"], r["period"]): r
            for r in table(z, "tables/metrics.csv")
        }
        for r in table(z, "audit/legs.csv"):
            if int(r["layer"]) > 1:
                local[r["case"], r["mode"]][
                    r["day"], r["symbol"], int(r["layer"]), int(r["qty"])
                ] += 1
    with frozen("016") as z:
        for r in table(z, "audit/legs.csv"):
            if r["mode"] == "FP050" and int(r["layer"]) > 1:
                local[r["case"], r["mode"]][
                    r["day"], r["symbol"], int(r["layer"]), int(r["qty"])
                ] += 1
    root.joinpath("tables").mkdir()
    accounts = []
    fills = []
    extra = []
    differences = []
    totals = []
    distinct = set()
    for study, num in [("size", 6), ("trade", 4), ("select", 4)]:
        saved = REF / ("dual_" + study + "_v1")
        other = defaultdict(Counter)
        for x in read(saved / "add_fills.csv"):
            k, m, label = key(study, x)
            if study == "select":
                row = (x["day"], x["symbol"], int(x["level"]), int(x["filled"]))
            else:
                row = (x["date"], x["symbol"], int(x["layer"]), int(x["shares"]))
            other[k, m][row] += 1
        visited = set()
        remote = {}
        for x in read(saved / "summary.csv"):
            k, m, label = key(study, x)
            p = {"2022+": "post", "full": "all", "all": "all", "post": "post"}[
                x["period"]
            ]
            s = stats(study, x)
            assert (k, m, p) not in remote
            remote[k, m, p] = s
            row = dict(
                team=TEAM[study], portfolio=PORTFOLIO[k], plan=TITLES[m], alias=label
            )
            if m in OTHER or m == "D":
                extra.append(dict(**row, case=k, mode=m, period=p, **s))
            if m in OTHER:
                continue
            visited.add((k, m, p))
            distinct.add((k, m))
            y = scores[k, m, p]
            error = {f: abs(s[f] - float(y[f])) for f in s}
            ok = int(
                max(error["opening"], error["end"]) < 1e-4
                and max(error[f] for f in ("drawdown", "sharpe", "annual")) < 1e-9
            )
            accounts.append(dict(**row, period=p, **error, ok=ok))
            if p == "all":
                a, b = local[k, m], other[k, m]
                assert a.total() == int(y["fills"])
                fills.append(
                    dict(
                        **row,
                        master=a.total(),
                        branch=b.total(),
                        matched=(a & b).total(),
                        left=(a - b).total(),
                        right=(b - a).total(),
                    )
                )
                for side, delta in [("cn_cross", a - b), (study, b - a)]:
                    for (day, symbol, layer, qty), count in delta.items():
                        differences.append(
                            dict(
                                **row,
                                side=side,
                                day=day,
                                symbol=symbol,
                                layer=layer,
                                qty=qty,
                                count=count,
                            )
                        )
        assert len(visited) == 2 * num and all(
            (k, m, "all") in remote for k, m in other
        )
        for r in extra:
            if r["team"] == TEAM[study]:
                x = remote[r["case"], "D", r["period"]]
                for f in ["annual", "drawdown", "sharpe"]:
                    r["diff" + f] = r[f] - x[f]
        totals.append(
            dict(
                team=TEAM[study],
                books=num,
                records=len(visited),
                passed=sum(x["ok"] for x in accounts if x["team"] == TEAM[study]),
                **{
                    f: sum(x[f] for x in fills if x["team"] == TEAM[study])
                    for f in ("master", "branch", "matched")
                },
            )
        )
    for name, values in [
        ("overview", totals),
        ("performance", accounts),
        ("fills", fills),
        ("extended", extra),
        ("differences", differences),
    ]:
        if values:
            write(root / "tables" / (name + ".csv"), values)
    print(totals)
    print("distinct", len(distinct), "differences", len(differences))
    print({f: max(x[f] for x in accounts) for f in error})
    with (root / "design.json").open("x") as f:
        json.dump(
            dict(
                bundle=pin,
                plan=digest(root / "plan.md"),
                argv=sys.argv,
                python=sys.version,
            ),
            f,
        )


if __name__ == "__main__":
    run(Path(sys.argv[1]), sys.argv[2])
