"""Verify, then publish one compact bundle without the PIT cache."""

from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import sys
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round12 import verify
from studies.cn_trade.validation.round1 import rows
from studies.manage import digest


def main(run):
    verify(run)
    for num in ("006", "018"):
        root = run.parent / num
        for line in (root / "SHA256SUMS").read_text().splitlines():
            expected, name = line.split("  ", 1)
            assert digest(root / name) == expected
    assert "passed" in (run / "tests.log").read_text()
    assert all("Traceback" not in p.read_text() for p in run.glob("*.log"))
    accounts = rows(run / "summary.csv")
    buys = rows(run / "buy_orders.csv")
    orders = rows(run / "add_fills.csv")
    daily = rows(run / "daily.csv")
    lots = rows(run / "lots.csv")
    positions = rows(run / "positions.csv")
    assert len(accounts) == 12 and len(rows(run / "contrasts.csv")) == 12
    assert len(rows(run / "attribution.csv")) == 4
    assert (
        len(buys) == 10644
        and len(orders) == 2188
        and len(lots) == 4326
        and len(positions) == 2138
    )
    assert len(daily) == 14502 and len(rows(run / "actions.csv")) == 431
    assert (run / "audit.log").read_text().count("maximum daily error") == 6
    assert (run / "replay.log").read_text().count("018 daily and fills match 2417") == 2
    assert (run / "tests.log").read_text().count("52 passed") == 1
    assert len(rows(run / "limits.csv")) == 8
    assert "Verified execution limits" in (run / "limits.log").read_text()

    def key(x):
        return x["case"], x["date"], x["symbol"]

    filled = [b for b in buys if int(b["shares"])]
    assert len({key(b) for b in filled}) == len(filled) == len(lots)
    assert sorted([r for r in filled if int(r["layer"]) > 1], key=key) == orders
    prior = {}
    last = {}
    for d in daily:
        c = d["case"]
        prior[c, d["date"]] = last.get(c, 1e7)
        last[c] = float(d["equity"])
    for b in filled:
        e = float(b["E"])
        assert e == prior[b["case"], b["date"]]
        p = float(b["price"])
        n = float(b["N"])
        q = int(b["shares"])
        assert int(b["layer"]) in range(1, 5) and b["signal"] < b["date"]
        assert (
            abs(q * p * 1.0005 + float(b["cash_after"]) - float(b["cash_before"]))
            < 1e-5
        )
        assert b["date"] == b["entry"] if b["layer"] == "1" else b["date"] > b["entry"]
        if not b["case"].endswith("_C"):
            caps = [
                e * 0.005 / (2 * n),
                e * 0.05 / p,
                float(b["cash_before"]) / (p * 1.0005),
            ]
            if b["layer"] == "1":
                caps.append(int(b["first_cap"]))
            assert q == 100 * int(min(caps) / 100)
    for a in accounts:
        c = a["case"]
        assert float(a["closing"]) == last[c]
        z = [b for b in filled if b["case"] == c and b["date"] >= a["start"]]
        assert int(a["adds"]) == sum(b["layer"] != "1" for b in z)
        assert int(a["buys"]) + int(a["adds"]) == len(z)
    del daily, buys, positions, lots, filled
    snap(run, "README.md", "experiments/finish_round12.py")
    section = (run / "source/README.md").read_text().split("## 第十二轮 · ")[1]
    with (run / "round12.md").open("x") as f:
        f.write(
            "# 第十二轮 · "
            + section.replace(
                "](experiments/round12_plan.md)",
                "](source/experiments/round12_plan.md)",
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
    manifest = run / "SHA256SUMS"
    with manifest.open("x") as f:
        for p in files:
            f.write(f"{digest(p)}  {p.relative_to(run)}\n")
    target = run / "cap80_layers.zip"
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
        run / "summary.csv",
        run / "add_fills.csv",
        run / "attribution.csv",
        run / "tails.csv",
        run / "fixed.csv",
        run / "limits.csv",
        run / "round12.md",
        run / "source/experiments/round12_plan.md",
    ):
        exported = out / p.relative_to(run)
        exported.parent.mkdir(exist_ok=True, parents=True)
        with exported.open("xb") as f:
            f.write(p.read_bytes())
        assert digest(exported) == digest(p)
    print(
        out / target.name,
        len(files),
        "files plus checksum manifest",
        target.stat().st_size,
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
