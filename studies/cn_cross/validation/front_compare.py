"""Match fixed outputs from three teams to the sealed front experiment."""

from collections import Counter, defaultdict
import csv
import gzip
import sys
import json
import shutil
from pathlib import Path
from io import StringIO
from zipfile import ZipFile
from hashlib import sha256
from studies.manage import digest, verify
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.replay import ROOT, REF, CODE
from studies.cn_cross.experiments.shape import PIN
from studies.cn_cross.strategies.front import PRIMARY
from studies.cn_cross.experiments.front_report import LABEL

PREVIOUS = "bc295d1dab00258eece9daa6c5ca12ba92f5f8b36690c606a8551d3f83daad4a"
TEAM = {"size": "仓位管理", "trade": "退出机制", "select": "选股机制"}
EXT = {"LK_I": "仅行业", "LK_R": "仅相关性", "LK_IR": "行业及相关性"}


def case(t, x):
    if t == "size":
        return "C"
    if t == "trade":
        return {"S0": "A", "F10": "B"}[x["exit"]]
    return {"R4_long": "C", "TW8": "E"}[x["key"]]


def rows(z, name):
    data = z.read(name)
    if name.endswith(".gz"):
        data = gzip.decompress(data)
    return csv.DictReader(StringIO(data.decode("utf-8-sig")))


def error(x, y):
    fields = "opening end annual sharpe drawdown".split()
    e = {f: abs(float(x[f]) - float(y[f])) for f in fields}
    e["ok"] = int(
        max(e["opening"], e["end"]) < 1e-4 and max(e[f] for f in fields[2:]) < 1e-9
    )
    return e


def run(root):
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    src = root / "source"
    for f in ["experiments", "validation", "strategies", "references"]:
        shutil.copytree(CODE / f, src / f, ignore=shutil.ignore_patterns("__pycache__"))
    tables = root / "tables"
    tables.mkdir()
    bundle = ROOT / "020/CSI300_front.zip"
    old = ROOT / "019/CSI300_dual_compare.zip"
    assert digest(bundle) == PIN and digest(old) == PREVIOUS
    local = defaultdict(Counter)
    with ZipFile(bundle) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            value, p = line.split("  ", 1)
            assert sha256(z.read(p)).hexdigest() == value
        scores = {
            (r["case"], r["mode"], r["period"]): r
            for r in rows(z, "tables/metrics.csv")
        }
        trades = {(r["case"], r["mode"]): r for r in rows(z, "tables/trades.csv")}
        for k in "ABCE":
            for m in PRIMARY:
                for r in rows(z, f"accounts/{m}/{k}/fills.csv.gz"):
                    if r["side"] == "BUY" and int(r["layer"]) > 1:
                        local[k, m][
                            r["day"], r["symbol"], int(r["layer"]), int(r["qty"])
                        ] += 1
                assert local[k, m].total() == int(trades[k, m]["fills"])
    with ZipFile(old) as z:
        check = [
            dict(
                case=x["case"],
                period=x["period"],
                **error(x, scores[x["case"], "FLE", x["period"]]),
            )
            for x in rows(z, "tables/extended.csv")
            if x["mode"] == "Layer"
        ]
    assert len(check) == 4
    write(tables / "previous.csv", check)
    accounts = []
    fills = []
    diff = []
    extra = []
    totals = []
    for team, keys in [("size", "C"), ("trade", "AB"), ("select", "CE")]:
        folder = REF / f"front_{team}_v1"
        # Combined and per-pool tables in the manifest may share a basename.
        source = json.loads((folder / "source.json").read_bytes())
        paths = list(map(Path, source["source"]))
        base = next(p.parent for p in paths if p.name == "SHA256SUMS")
        manifest = {}
        for line in (
            (folder / "SHA256SUMS").read_text(encoding="utf-8-sig").splitlines()
        ):
            h, p = line.split("  ", 1)
            assert p not in manifest
            manifest[p] = h
        for path in paths:
            if path.name != "SHA256SUMS":
                assert (
                    digest(folder / path.name) == manifest[str(path.relative_to(base))]
                )
        remote = defaultdict(Counter)
        for x in read(folder / "add_fills.csv"):
            k = case(team, x)
            m = x["scheme"]
            assert k in keys and (m in PRIMARY or (team == "select" and m in EXT))
            remote[k, m][x["date"], x["symbol"], int(x["layer"]), int(x["shares"])] += 1
        visited = set()
        for x in read(folder / "summary.csv"):
            k = case(team, x)
            m = x["scheme"]
            p = x["period"]
            assert p in ("all", "post") and k in keys
            x["end"] = x["closing"]
            if team == "select" and m in [*EXT, "LK"]:
                b = scores[k, "LK", p]
                extra.append(
                    dict(
                        case=k,
                        plan=EXT.get(m, "原始12/4/2/2"),
                        period=p,
                        scheme=m,
                        **{f: float(x[f]) for f in ["annual", "sharpe", "drawdown"]},
                        delta=float(x["sharpe"]) - float(b["sharpe"]),
                    )
                )
                if m in EXT:
                    continue
            assert m in PRIMARY and (k, m, p) not in visited
            visited.add((k, m, p))
            key = dict(team=TEAM[team], case=k, scheme=m, plan=LABEL[m])
            accounts.append(dict(**key, period=p, **error(x, scores[k, m, p])))
            if p != "all":
                continue
            a, b = local[k, m], remote[k, m]
            fills.append(
                dict(
                    **key,
                    master=a.total(),
                    branch=b.total(),
                    matched=(a & b).total(),
                    left=(a - b).total(),
                    right=(b - a).total(),
                )
            )
            for name, delta in [("主账户多出", a - b), ("分组多出", b - a)]:
                for (day, s, layer, q), count in delta.items():
                    diff.append(
                        dict(
                            **key,
                            source=name,
                            day=day,
                            symbol=s,
                            layer=layer,
                            shares=q,
                            count=count,
                        )
                    )
        assert len(visited) == 22 * len(keys)
        matched = [x for x in fills if x["team"] == TEAM[team]]
        periods = [x for x in accounts if x["team"] == TEAM[team]]
        totals.append(
            dict(
                team=TEAM[team],
                accounts=len(matched),
                periods=len(periods),
                success=sum(x["ok"] for x in periods),
                **{
                    f: sum(x[f] for x in matched)
                    for f in ["master", "branch", "matched", "left", "right"]
                },
            )
        )
    assert (len(accounts), len(fills), len(extra)) == (110, 55, 16)
    for f, items in [
        ("scores", accounts),
        ("fills", fills),
        ("extensions", extra),
        ("totals", totals),
    ]:
        write(tables / (f + ".csv"), items)
    if diff:
        write(tables / "differences.csv", diff)
    evidence = read(REF / "front_trade_v1/attribution.csv")
    for x in evidence:
        k = case("trade", x)
        assert (
            abs(float(x["fixed_gain"]) + float(x["other_path"]) - float(x["pnl_delta"]))
            < 1e-4
        )
        if x["period"] == "all":
            actual = float(scores[k, x["scheme"], "all"]["end"]) - float(
                scores[k, x["base"], "all"]["end"]
            )
            assert abs(actual - float(x["pnl_delta"])) < 1e-4
    write(tables / "attribution.csv", evidence)
    exposures = []
    for x in read(REF / "front_size_v1/exposure.csv"):
        if x["period"] != "all":
            continue
        m = x["scheme"]
        y = trades["C", m]
        exposures.append(
            dict(
                scheme=m,
                plan=LABEL[m],
                weight=float(x["first_weight"]),
                risk=float(x["first_risk"]),
                usage=float(x["usage"]),
                rejected=float(x["reject_rate"]),
                **{
                    f: abs(float(x[a]) - float(y[f]))
                    for f, a in [
                        ("firstvalue", "first_weight"),
                        ("firstrisk", "first_risk"),
                        ("reject_rate", "reject_rate"),
                    ]
                },
            )
        )
    write(tables / "exposure.csv", exposures)
    report = dict(
        archive=PIN,
        previous=PREVIOUS,
        distinct=len(local),
        unique_adds=sum(v.total() for v in local.values()),
        shared_adds=sum(x["matched"] for x in totals),
        periods=len(accounts),
        matched=sum(x["ok"] for x in accounts),
        exceptions=len(diff),
        prior_matched=sum(x["ok"] for x in check),
        max_error={
            f: max(x[f] for x in accounts)
            for f in "opening end annual sharpe drawdown".split()
        },
    )
    print(report, totals)
    with (root / "validation.json").open("x") as f:
        json.dump(report, f, indent=2)
    assert (
        report["matched"] == 110
        and not diff
        and report["distinct"] == 44
        and report["prior_matched"] == 4
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
