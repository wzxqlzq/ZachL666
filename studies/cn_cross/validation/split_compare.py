"""Check each branch's entire overlapping factorial subset and both return periods."""

from pathlib import Path
import json
import sys
import shutil
from collections import defaultdict, Counter
from zipfile import ZipFile
from hashlib import sha256
from studies.manage import digest, verify
from studies.cn_cross.experiments.replay import ROOT, CODE, REF
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.validation.front_compare import rows, TEAM, case, error
from studies.cn_cross.strategies.split import G
from studies.cn_cross.experiments.split_report import label

REQUIRED = set(
    "G111101 G011101 G101101 G110101 G111001 G111111 G111100 G111110 G000000 G101110 LB".split()
)
VALID = set(G) | {"LB"}


def source(team):
    folder = REF / f"split_{team}_v1"
    files = [
        Path(p) for p in json.loads((folder / "source.json").read_bytes())["source"]
    ]
    base = next(p.parent for p in files if p.name == "SHA256SUMS")
    expected = {}
    for line in (folder / "SHA256SUMS").read_text(encoding="utf-8-sig").splitlines():
        h, name = line.split("  ", 1)
        assert name not in expected
        expected[name] = h
    for path in files:
        if path.name != "SHA256SUMS":
            assert digest(folder / path.name) == expected[str(path.relative_to(base))]
    return folder


def pair(x):
    assert int(x["layer"]) == 2 and int(x["shares"]) > 0
    return (x["date"], x["symbol"], int(x["layer"]), int(x["shares"]))


def run(root, pin):
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    pack = ROOT / "025/CSI300_split.zip"
    assert digest(pack) == pin
    for name in ("experiments", "validation", "strategies", "references"):
        shutil.copytree(
            CODE / name,
            root / "source" / name,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    tables = root / "tables"
    tables.mkdir()
    local = defaultdict(Counter)
    with ZipFile(pack) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            h, name = line.split("  ", 1)
            assert sha256(z.read(name)).hexdigest() == h
        scores = {
            (x["case"], x["mode"], x["period"]): x
            for x in rows(z, "tables/metrics.csv")
        }
        buys = {
            (x["case"], x["mode"]): int(x["add_count"]) for x in rows(z, "trades.csv")
        }
        for x in rows(z, "tickets.csv.gz"):
            if (
                x["case"] in "ABCE"
                and x["side"] == "BUY"
                and x["layer"] == "2"
                and (x["mode"] in G or x["mode"] == "P22")
            ):
                local[x["case"], x["mode"]][pair(x)] += 1
    distinct = set()
    accounts = []
    fills = []
    totals = []
    extra = []
    diff = []
    for team, keys in [("size", "C"), ("trade", "AB"), ("select", "CE")]:
        folder = source(team)
        branch = defaultdict(Counter)
        for x in read(folder / "add_fills.csv"):
            if x["scheme"] in VALID:
                branch[case(team, x), x["scheme"]][pair(x)] += 1
        seen = set()
        for x in read(folder / "summary.csv"):
            k = case(team, x)
            alias = x["scheme"]
            p = x["period"]
            assert k in keys and p in ("all", "post")
            info = dict(team=TEAM[team], case=k, scheme=alias)
            if alias not in VALID:
                extra.append(
                    dict(
                        **info,
                        period=p,
                        annual=x["annual"],
                        sharpe=x["sharpe"],
                        drawdown=x["drawdown"],
                    )
                )
                continue
            m = "P22" if alias == "LB" else alias
            assert (k, alias, p) not in seen
            seen.add((k, alias, p))
            distinct.add((k, m))
            info.update(plan=label(m))
            base = scores[k, m, p]
            accounts.append(
                dict(
                    **info,
                    period=p,
                    score=base["sharpe"],
                    dd=base["drawdown"],
                    **error(dict(x, end=x["closing"]), base),
                )
            )
            if p == "all":
                a = local[k, m]
                b = branch[k, alias]
                assert a.total() == buys[k, m]
                fills.append(
                    dict(
                        **info,
                        master=a.total(),
                        branch=b.total(),
                        matched=(a & b).total(),
                        left=(a - b).total(),
                        right=(b - a).total(),
                    )
                )
                for reason, delta in [("主账多出", a - b), ("分组多出", b - a)]:
                    for (day, symbol, layer, q), n in delta.items():
                        diff.append(
                            dict(
                                **info,
                                source=reason,
                                day=day,
                                symbol=symbol,
                                layer=layer,
                                shares=q,
                                count=n,
                            )
                        )
        assert {
            (k, m, p) for k in keys for m in REQUIRED for p in ("all", "post")
        } <= seen
        assert {(k, m, "all") for k, m in branch} <= seen
        assert all((k, m, "all") in seen and (k, m, "post") in seen for k, m, _ in seen)
        checks = [r for r in accounts if r["team"] == TEAM[team]]
        matched = [r for r in fills if r["team"] == TEAM[team]]
        totals.append(
            dict(
                team=TEAM[team],
                accounts=len(matched),
                periods=len(checks),
                success=sum(r["ok"] for r in checks),
                **{
                    f: sum(r[f] for r in matched)
                    for f in ["master", "branch", "matched", "left", "right"]
                },
            )
        )
    for f, items in [
        ("scores", accounts),
        ("fills", fills),
        ("totals", totals),
        ("extensions", extra),
        ("differences", diff),
    ]:
        if items:
            write(tables / (f + ".csv"), items)
    result = dict(
        pin=pin,
        accounts=len(fills),
        distinct=len(distinct),
        matched=sum(x["matched"] for x in fills),
        unique_adds=sum(local[key].total() for key in distinct),
        mismatched=len(diff),
        periods=len(accounts),
        passed=sum(x["ok"] for x in accounts),
        max_error={
            f: max(x[f] for x in accounts)
            for f in "opening end annual sharpe drawdown".split()
        },
    )
    with (root / "validation.json").open("x") as f:
        json.dump(result, f, indent=2)
    print(totals, result)
    assert result["passed"] == len(accounts) and not diff


if __name__ == "__main__":
    run(Path(sys.argv[1]), sys.argv[2])
