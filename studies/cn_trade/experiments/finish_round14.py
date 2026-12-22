"""Reconcile exported tables, seal the run and publish a compact standalone archive."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_STORED, ZIP_DEFLATED
from studies.manage import digest
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round14 import (
    EXITS,
    SCHEMES,
    DIAGNOSTICS,
    BASE,
    INPUTS,
    read_gz,
    verify,
)
from studies.cn_trade.validation.round1 import rows, START


def check_tables(run):
    old = verify(run)
    assert digest(run / "inputs.json") == INPUTS
    assert (
        digest(old / "cache/daily.npy")
        == json.loads((run / "inputs.json").read_bytes())["cached"]
    )
    assert all("Traceback" not in x.read_text() for x in run.glob("*.log"))
    assert "8 passed" in (run / "tests.log").read_text()
    log = "".join(x.read_text() for x in run.glob("audit_*.log"))
    assert log.count("2/2N validated") == 2
    assert log.count("maximum daily error") == 28
    main = rows(run / "summary.csv")
    diag = rows(run / "diagnostics.csv")
    adds = rows(run / "add_fills.csv")
    assert len(main) == 44 and len(diag) == 12
    assert (
        len(rows(run / "attribution.csv")) == 12 and len(rows(run / "sizing.csv")) == 8
    )
    assert (
        len(rows(run / "annual.csv")) == 330 and len(rows(run / "contrasts.csv")) == 80
    )
    assert all(x["scheme"] in SCHEMES for x in main + adds)
    assert all(x["scheme"] in DIAGNOSTICS for x in diag)
    effects = {
        (x["exit"], x["scheme"], x["period"]): x
        for x in rows(run / "locked_effects.csv")
    }
    assert len(effects) == 8
    for x in rows(run / "attribution.csv"):
        key = (x["exit"], x["scheme"], x["period"])
        if key in effects:
            assert int(effects[key]["better"]) == int(x["better"])
            assert abs(float(effects[key]["net"]) - float(x["fixed_total"])) < 1e-5
    all_stats = {(r["key"], r["period"]): r for r in main + diag}
    counts = {kind: Counter() for kind in ("main", "diagnostic")}
    expected = []
    for rule in EXITS:
        for g in (*SCHEMES, *DIAGNOSTICS):
            k = rule + "_" + g
            d, o, t, p, a = (
                read_gz(run, k, x)
                for x in ("daily", "orders", "lots", "positions", "actions")
            )
            assert len(d) == 2417
            assert len(p) == sum(x["layer"] == "1" for x in t)
            assert len(t) == sum(int(x["shares"]) > 0 for x in o)
            assert (
                f"{k} {len(p)} positions {len(t)} lots {len(a)} events, maximum daily error 0.0"
                in log
            )
            if g == "LB":
                for table in ("daily", "positions", "lots", "actions"):
                    assert read_gz(run, k, table) == read_gz(old, k, table)
            if g == BASE:
                assert len(read_gz(run, k, "fixed")) == len(t) * 3
            nav = START
            prior = {}
            for day in d:
                prior[day["date"]] = nav
                nav = float(day["equity"])
            q = counts["main" if g in SCHEMES else "diagnostic"]
            q.update(
                daily=len(d),
                orders=len(o),
                buys=len(t),
                positions=len(p),
                adds=len(t) - len(p),
                actions=len(a),
                share_adjustments=sum(int(x["shares_added"]) > 0 for x in a),
            )
            for x in o:
                if not int(x["shares"]):
                    continue
                assert x["signal"] < x["date"]
                assert int(x["shares"]) % 100 == 0 and x["layer"] in ("1", "2")
                assert min(prior[x["date"]], float(x["origin"])) == float(x["E"])
                if x["layer"] == "2" and g in SCHEMES:
                    expected.append(
                        dict(
                            scheme=g,
                            date=x["date"],
                            symbol=x["symbol"],
                            layer="2",
                            shares=x["shares"],
                            exit=rule,
                            key=k,
                        )
                    )
            for tag in ("all", "post"):
                r = all_stats[k, tag]
                assert r["scheme"] == g and r["exit"] == rule
                assert (
                    float(r["opening"]) == prior[r["start"]]
                    and float(r["closing"]) == nav
                )
                assert int(r["n"]) == (2417 if tag == "all" else 1200)
                assert int(r["adds"]) == sum(
                    x["layer"] == "2" and x["buy"] >= r["start"] for x in t
                )
                if g in SCHEMES:
                    assert (r["eligible"] == "True") == (
                        float(all_stats[k, "all"]["drawdown"]) >= -0.3
                    )
                    assert r["rank_all"] == all_stats[k, "all"]["rank_all"]

    def order(x):
        return x["exit"], x["scheme"], x["date"], x["symbol"]

    assert sorted(expected, key=order) == adds
    assert len(set(map(order, adds))) == len(adds) == counts["main"]["adds"]
    qualified = sorted(
        [x for x in main if x["period"] == "all" and x["eligible"] == "True"],
        key=lambda x: -float(x["sharpe"]),
    )
    assert all(int(x["rank_all"]) == i for i, x in enumerate(qualified, 1))
    counts["main"]["eligible"] = len(qualified)
    return counts


def publish(run):
    info = check_tables(run)
    for n in ("006", "021"):
        folder = run.parent / n
        for line in (folder / "SHA256SUMS").read_text().splitlines():
            expected, file = line.split("  ", 1)
            assert digest(folder / file) == expected
    snap(run, "experiments/finish_round14.py", "README.md")
    for p in (run / "source").rglob("*"):
        if p.is_file():
            assert digest(p) == digest(
                Path("studies/cn_trade") / p.relative_to(run / "source")
            )
    with (run / "reconciled.json").open("x") as f:
        json.dump(info, f, indent=2)
    section = (run / "source/README.md").read_text().split("## 第十四轮 · ")[1]
    with (run / "round14.md").open("x") as f:
        f.write(
            "# 第十四轮 · "
            + section.replace(
                "](experiments/round14_plan.md)",
                "](source/experiments/round14_plan.md)",
            )
        )
    files = sorted(
        p
        for p in run.rglob("*")
        if p.is_file() and "tmp" not in p.relative_to(run).parts
    )
    manifest = run / "SHA256SUMS"
    with manifest.open("x") as f:
        for p in files:
            f.write(f"{digest(p)}  {p.relative_to(run)}\n")
    package = run / "cap80_stops.zip"
    with ZipFile(package, "x") as z:
        for p in files + [manifest]:
            z.write(
                p,
                p.relative_to(run),
                compress_type=ZIP_STORED if p.suffix == ".gz" else ZIP_DEFLATED,
            )
    with ZipFile(package) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            fingerprint, name = line.split("  ", 1)
            assert sha256(z.read(name)).hexdigest() == fingerprint
    out = Path("/mnt/data/cn_trade") / run.name
    out.mkdir(parents=True, mode=0o700, exist_ok=False)
    copies = (
        package.name,
        "summary.csv",
        "add_fills.csv",
        "round14.md",
        "diagnostics.csv",
        "attribution.csv",
        "contrasts.csv",
        "sizing.csv",
        "locked_effects.csv",
        "source/experiments/round14_plan.md",
    )
    with (out / "SHA256SUMS").open("x") as f:
        for name in copies:
            src = run / name
            dst = out / name
            dst.parent.mkdir(exist_ok=True, parents=True)
            with dst.open("xb") as fp:
                fp.write(src.read_bytes())
            assert digest(src) == digest(dst)
            f.write(f"{digest(dst)}  {name}\n")
    print(info, package.stat().st_size, digest(package))


if __name__ == "__main__":
    run = Path(sys.argv[1])
    if len(sys.argv) > 2 and sys.argv[2] == "check":
        print(check_tables(run))
    else:
        publish(run)
