"""Verify, then publish one compact bundle without the PIT cache."""

from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import sys
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round11 import verify
from studies.cn_trade.validation.round1 import rows, save
from studies.manage import digest


def main(run):
    verify(run)
    for num in ("006", "017"):
        root = run.parent / num
        for line in (root / "SHA256SUMS").read_text().splitlines():
            expected, name = line.split("  ", 1)
            assert digest(root / name) == expected
    assert "passed" in (run / "tests.log").read_text()
    assert all("Traceback" not in p.read_text() for p in run.glob("*.log"))
    accounts = rows(run / "summary.csv")
    attempts = rows(run / "add_attempts.csv")
    fills = rows(run / "add_fills.csv")
    assert len(accounts) == 40 and len(rows(run / "contrasts.csv")) == 48
    assert len(rows(run / "diversification.csv")) == 96
    assert len(attempts) == 11582 and len(fills) == 5282
    assert [x for x in attempts if int(x["shares"])] == fills
    assert len(set((r["case"], r["date"], r["symbol"]) for r in fills)) == len(fills)
    assert "5282 verified fills" in (run / "report.log").read_text()
    for x in fills:
        before = float(x["stop_before"])
        layer = int(x["layer"])
        px = float(x["price"])
        after = (
            max(before, px - 2 * float(x["N"]))
            if layer > 2 or not x["group"].startswith("C3")
            else before
        )
        assert abs(after - float(x["stop_after"])) < 1e-8
        assert 2 <= layer <= 4 and x["entry"] <= x["signal"] < x["date"]
        assert (
            px >= float(x["prev_price"])
            and 0 < int(x["shares"]) <= int(x["requested"])
            and int(x["shares"]) % 100 == 0
        )
        if x["case"].endswith("_U"):
            assert x["requested"] == x["shares"]
    for item in accounts:
        case = item["case"]
        start = "2017" if item["period"] == "all" else "2022"
        assert sum(x["case"] == case and x["date"] >= start for x in fills) == int(
            item["adds"]
        )
        assert int(item["adds"]) == sum(int(item[f"layer{i}"]) for i in (2, 3, 4))
    for rule in ("S0", "F10"):
        assert (run / f"audit_{rule}.log").read_text().count(
            "maximum daily error 0.0"
        ) == 10
        assert (run / f"impact_{rule}.log").read_text().count("P&L verified") == 10
        assert len(rows(run / f"lots_{rule}.csv")) == len(
            rows(run / f"positions_{rule}.csv")
        )
        for g in ("Half", "C", "D"):
            key = rule + "_" + g
            for f in (run / "accounts" / key).iterdir():
                assert digest(f) == digest(run.parent / "017/accounts" / key / f.name)
    for label, n in (("impact", 24), ("delay", 8)):
        records = rows(run / f"{label}_S0.csv") + rows(run / f"{label}_F10.csv")
        assert len(records) == n
        for z in records:
            components = (
                ["other_path", "add_actual", "first_timing"]
                if label == "impact"
                else ["other_path", "locked_gain"]
            )
            assert (
                abs(sum(float(z[k]) for k in components) - float(z["pnl_change"]))
                < 0.01
            )
        save(run / f"{label}.csv", records)
    snap(run, "README.md", "experiments/finish_round11.py")
    section = (run / "source/README.md").read_text().split("## 第十一轮 · ")[1]
    with (run / "round11.md").open("x") as f:
        f.write(
            "# 第十一轮 · "
            + section.replace(
                "](experiments/round11_plan.md)",
                "](source/experiments/round11_plan.md)",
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
    assert sum("accounts" in p.parts for p in files) == 120
    manifest = run / "SHA256SUMS"
    with manifest.open("x") as f:
        for p in files:
            f.write(f"{digest(p)}  {p.relative_to(run)}\n")
    target = run / "cap80_credit.zip"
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
        run / "cap80_credit.xlsx",
        run / "summary.csv",
        run / "add_fills.csv",
        run / "impact.csv",
        run / "delay.csv",
        run / "diversification.csv",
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
