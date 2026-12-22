"""Verify, then publish one compact bundle without the PIT cache."""

from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import sys
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round10 import verify
from studies.cn_trade.validation.round1 import rows, same
from studies.manage import digest


def main(run):
    verify(run)
    for num in ("006", "013", "014"):
        root = run.parent / num
        for line in (root / "SHA256SUMS").read_text().splitlines():
            expected, name = line.split("  ", 1)
            assert digest(root / name) == expected
    assert "passed" in (run / "tests.log").read_text()
    assert all("Traceback" not in p.read_text() for p in run.glob("*.log"))
    accounts = rows(run / "summary.csv")
    summary = rows(run / "stop_pairs.csv")
    detail = rows(run / "stop_changes.csv")
    attempts = rows(run / "add_attempts.csv")
    fills = rows(run / "add_fills.csv")
    positions = rows(run / "positions.csv")
    assert (
        len(accounts) == 28
        and len(summary) == 4
        and len(rows(run / "contrasts.csv")) == 20
    )
    assert len(positions) == 3678 and len(attempts) == 11624
    assert len(fills) == 1973 and [r for r in attempts if int(r["shares"])] == fills
    assert len(set((r["case"], r["date"], r["symbol"]) for r in fills)) == len(fills)
    assert all(
        2 <= int(r["layer"]) <= 4
        and r["entry"] <= r["signal"] < r["date"]
        and 0 < int(r["shares"]) <= int(r["requested"])
        and int(r["shares"]) % 100 == 0
        and float(r["price"]) >= float(r["prev_price"])
        for r in fills
    )
    assert (run / "audit.log").read_text().count("maximum daily error 0.0") == 14
    assert "1973 verified fills" in (run / "report.log").read_text()
    for r in accounts:
        first = "2017" if r["period"] == "all" else "2022"
        actual = [x for x in fills if x["case"] == r["case"] and x["date"] >= first]
        assert (
            len(actual)
            == int(r["adds"])
            == sum(int(r["layer" + str(i)]) for i in (2, 3, 4))
        )
        assert int(r["buys"]) == sum(
            x["case"] == r["case"] and x["entry"] >= first for x in positions
        )
        if r["period"] == "all":
            pnl = sum(float(x["net"]) for x in positions if x["case"] == r["case"])
            same(float(r["closing"]), float(r["opening"]) + pnl)
            for f in rows(run / "accounts" / r["case"] / "trades.csv"):
                assert float(f["rights_cost"]) == 0
    for item in summary:
        first = "2017" if item["period"] == "all" else "2022"
        subset = [
            r
            for r in detail
            if r["exit_rule"] == item["exit_rule"] and r["old_exit"] >= first
        ]
        assert len(subset) == int(item["lock_earlier"])
        assert all(
            r["entry"] <= r["signal"] < r["earlier"] < r["old_exit"] for r in subset
        )
        same(
            sum(float(r["alt_net"]) - float(r["old_net"]) for r in subset),
            float(item["lock_net"]),
        )
        same(float(item["big_net"]) + float(item["other_net"]), float(item["lock_net"]))
    for k in ("S0", "F10"):
        for f in (run / "accounts" / (k + "_A")).iterdir():
            assert (
                digest(f)
                == digest(run.parent / "006/accounts/base" / k / f.name)
                == digest(run.parent / "013/accounts" / k / f.name)
            )
    assert len(rows(run / "bridge.csv")) == 2
    assert len(rows(run / "paths.csv")) > 0
    assert sum(int(r["attempts"]) for r in accounts if r["period"] == "all") == sum(
        bool(r["date"]) for r in attempts
    )
    snap(run, "README.md", "experiments/finish_round10.py")
    section = (run / "source/README.md").read_text().split("## 第十轮 · ")[1]
    with (run / "round10.md").open("x") as f:
        f.write(
            "# 第十轮 · "
            + section.replace(
                "](experiments/round10_plan.md)",
                "](source/experiments/round10_plan.md)",
            )
        )
    for p in (run / "source").rglob("*"):
        if p.is_file():
            assert digest(p) == digest(
                Path("studies/cn_trade") / p.relative_to(run / "source")
            )
    files = sorted(
        p
        for p in run.rglob("*")
        if p.is_file() and p.relative_to(run).parts[0] not in ("tmp", "cache")
    )
    assert sum("accounts" in p.parts for p in files) == 84
    manifest = run / "SHA256SUMS"
    with manifest.open("x") as f:
        for p in files:
            f.write(f"{digest(p)}  {p.relative_to(run)}\n")
    target = run / "cap80_pyramid.zip"
    with ZipFile(target, "x", ZIP_DEFLATED) as z:
        for p in [*files, manifest]:
            z.write(p, p.relative_to(run))
    with ZipFile(target) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            expected, name = line.split("  ", 1)
            assert sha256(z.read(name)).hexdigest() == expected
    out = Path("/mnt/data/cn_trade") / run.name
    out.mkdir(exist_ok=False, parents=True, mode=0o700)
    for p in (
        target,
        run / "cap80_pyramid.xlsx",
        run / "summary.csv",
        run / "add_fills.csv",
    ):
        with (out / p.name).open("xb") as f:
            f.write(p.read_bytes())
        assert digest(out / p.name) == digest(p)
    print(
        out / target.name,
        len(files),
        "files plus checksum manifest",
        target.stat().st_size,
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
