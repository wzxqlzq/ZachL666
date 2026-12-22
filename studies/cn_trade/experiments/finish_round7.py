"""Verify, then publish one compact bundle without the PIT cache."""

from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import sys
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round7 import verify
from studies.cn_trade.validation.round1 import rows, same
from studies.manage import digest


def main(run):
    verify(run)
    for num in ("006", "010"):
        root = run.parent / num
        for line in (root / "SHA256SUMS").read_text().splitlines():
            expected, name = line.split("  ", 1)
            assert digest(root / name) == expected
    assert "passed" in (run / "tests.log").read_text()
    assert all("Traceback" not in p.read_text() for p in run.glob("*.log"))
    accounts = rows(run / "accounts.csv")
    summary = rows(run / "fixed.csv")
    detail = rows(run / "early.csv")
    assert len(accounts) == 12 and len(summary) == 6
    for item in summary:
        subset = [
            r
            for r in detail
            if r["base"] == item["base"]
            and (
                item["period"] == "all"
                or (item["period"] == "post") == (r["entry"] >= "2022")
            )
        ]
        assert len(subset) == int(item["early"])
        same(
            sum(float(r["early_net"]) - float(r["base_net"]) for r in subset),
            float(item["delta"]),
        )
        same(
            sum(float(item[f]) for f in ("loss_delta", "winner_delta", "open_delta")),
            float(item["delta"]),
        )
        assert all(
            1 <= int(r["age"]) <= 5
            and float(r["close"]) < float(r["adjusted"])
            and r["entry"]
            <= r["trigger"]
            < r["early_exit"]
            < (r["base_exit"] or "9999")
            for r in subset
        )
    snap(run, "README.md", "experiments/finish_round7.py")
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
    assert sum("accounts" in p.parts for p in files) == 24
    manifest = run / "SHA256SUMS"
    with manifest.open("x") as f:
        for p in files:
            f.write(f"{digest(p)}  {p.relative_to(run)}\n")
    target = run / "cap80_breakout_failure.zip"
    with ZipFile(target, "x", ZIP_DEFLATED) as z:
        for p in [*files, manifest]:
            z.write(p, p.relative_to(run))
    with ZipFile(target) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            expected, name = line.split("  ", 1)
            assert sha256(z.read(name)).hexdigest() == expected
    out = Path("/mnt/data/cn_trade") / run.name
    out.mkdir(exist_ok=False, parents=True, mode=0o700)
    with (out / target.name).open("xb") as f:
        f.write(target.read_bytes())
    assert digest(out / target.name) == digest(target)
    print(
        out / target.name,
        len(files),
        "files plus checksum manifest",
        target.stat().st_size,
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
