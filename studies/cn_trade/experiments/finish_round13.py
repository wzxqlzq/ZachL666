"""Validate files before exclusive publication, including the full add-fill projection."""

from collections import Counter
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED
import sys
import json
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round13 import verify, read_gz, EXITS, SCHEMES
from studies.cn_trade.validation.round1 import rows, START
from studies.manage import digest


def reconcile(run):
    verify(run)
    summary = rows(run / "summary.csv")
    adds = rows(run / "add_fills.csv")
    assert len(summary) == 44 and len(rows(run / "stability.csv")) == 44
    assert (
        len(rows(run / "annual.csv")) == 330
        and len(rows(run / "attribution.csv")) == 20
    )
    assert len(rows(run / "contrasts.csv")) == 96
    assert all("Traceback" not in p.read_text() for p in run.glob("*.log"))
    assert "56 passed" in (run / "tests.log").read_text()
    audit = "".join(p.read_text() for p in run.glob("audit_*.log"))
    assert audit.count("maximum daily error") == 22
    expected = []
    counts = Counter()
    for rule in EXITS:
        for scheme in SCHEMES:
            key = rule + "_" + scheme
            by_period = {r["period"]: r for r in summary if r["key"] == key}
            days = read_gz(run, key, "daily")
            orders = read_gz(run, key, "orders")
            lots = read_gz(run, key, "lots")
            positions = read_gz(run, key, "positions")
            actions = read_gz(run, key, "actions")
            counts.update(
                daily=len(days),
                signals=len(orders),
                buys=len(lots),
                positions=len(positions),
                actions=len(actions),
                share_adjustments=sum(int(a["shares_added"]) > 0 for a in actions),
            )
            assert len(days) == 2417 and len(lots) == sum(
                int(o["shares"]) > 0 for o in orders
            )
            assert len(lots) == sum(int(x["layers"]) for x in positions)
            assert (
                f"{key} {len(positions)} positions {len(lots)} lots {len(actions)} events, maximum daily error 0.0"
                in audit
            )
            prior = {}
            last = START
            for d in days:
                prior[d["date"]] = last
                last = float(d["equity"])
            if scheme[0] == "U" and scheme != "US":
                pairs = read_gz(run, key, "fixed")
                counts["fixed"] += len(pairs)
                assert all(
                    r["scheme"] == scheme and r["exit_rule"] == rule for r in pairs
                )
            for o in orders:
                q = int(o["shares"])
                if q <= 0:
                    continue
                dt = o["date"]
                assert q % 100 == 0 and o["signal"] < dt
                assert float(o["E"]) == min(prior[dt], float(o["origin"]))
                if int(o["layer"]) > 1:
                    expected.append(
                        dict(
                            scheme=scheme,
                            date=dt,
                            symbol=o["symbol"],
                            layer=o["layer"],
                            shares=o["shares"],
                            exit=rule,
                            key=key,
                        )
                    )
            for tag in ("all", "post"):
                x = by_period[tag]
                assert (
                    x["scheme"] == scheme
                    and x["exit"] == rule
                    and float(x["closing"]) == last
                )
                assert float(x["opening"]) == prior[x["start"]]
                assert int(x["n"]) == (2417 if tag == "all" else 1200)
                assert int(x["adds"]) == sum(
                    r["key"] == key and r["date"] >= x["start"] for r in expected
                )
                assert (x["eligible"] == "True") == (
                    float(by_period["all"]["drawdown"]) >= -0.30
                )
                assert x["rank_all"] == by_period["all"]["rank_all"]

    def order_key(r):
        return r["exit"], r["scheme"], r["date"], r["symbol"]

    assert len(set(map(order_key, adds))) == len(adds)
    assert sorted(expected, key=order_key) == adds
    counts["adds"] = len(adds)
    assert counts["positions"] + len(adds) == counts["buys"]
    assert counts["fixed"] == len(rows(run / "fixed.csv"))
    ranks = sorted(
        (x for x in summary if x["period"] == "all" and x["eligible"] == "True"),
        key=lambda r: -float(r["sharpe"]),
    )
    assert all(int(r["rank_all"]) == i for i, r in enumerate(ranks, 1))
    counts["qualified"] = len(ranks)
    return dict(counts)


def publish(run):
    counts = reconcile(run)
    for num in ("006", "020"):
        src = run.parent / num
        for line in (src / "SHA256SUMS").read_text().splitlines():
            expected, name = line.split("  ", 1)
            assert digest(src / name) == expected
    snap(run, "README.md", "experiments/finish_round13.py")
    for p in (run / "source").rglob("*"):
        if p.is_file():
            assert digest(p) == digest(
                Path("studies/cn_trade") / p.relative_to(run / "source")
            )
    section = (run / "source/README.md").read_text().split("## 第十三轮 · ")[1]
    with (run / "round13.md").open("x") as f:
        f.write(
            "# 第十三轮 · "
            + section.replace(
                "](experiments/round13_plan.md)",
                "](source/experiments/round13_plan.md)",
            )
        )
    with (run / "reconciled.json").open("x") as f:
        json.dump(counts, f, indent=2)
    files = sorted(
        p
        for p in run.rglob("*")
        if p.is_file() and p.relative_to(run).parts[0] not in ("cache", "tmp")
    )
    manifest = run / "SHA256SUMS"
    with manifest.open("x") as f:
        for p in files:
            f.write(f"{digest(p)}  {p.relative_to(run)}\n")
    target = run / "cap80_weights.zip"
    with ZipFile(target, "x") as z:
        for p in files + [manifest]:
            z.write(
                p,
                p.relative_to(run),
                compress_type=ZIP_STORED if p.suffix == ".gz" else ZIP_DEFLATED,
            )
    with ZipFile(target) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            expected, name = line.split("  ", 1)
            assert sha256(z.read(name)).hexdigest() == expected
    out = Path("/mnt/data/cn_trade") / run.name
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name in (
        target.name,
        "summary.csv",
        "add_fills.csv",
        "attribution.csv",
        "stability.csv",
        "contrasts.csv",
        "round13.md",
        "source/experiments/round13_plan.md",
    ):
        src = run / name
        dst = out / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        with dst.open("xb") as f:
            f.write(src.read_bytes())
        assert digest(dst) == digest(src)
    print(len(files), "files", counts, target.stat().st_size, digest(target))


if __name__ == "__main__":
    run = Path(sys.argv[1])
    if len(sys.argv) > 2 and sys.argv[2] == "check":
        print(reconcile(run))
    else:
        publish(run)
