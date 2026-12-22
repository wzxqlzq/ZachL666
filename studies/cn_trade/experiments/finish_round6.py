"""Package verified research outputs separately from the PIT cache."""

from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_DEFLATED
from studies.cn_trade.experiments.prepare_round2 import check, snap
from studies.cn_trade.validation.round1 import rows
from studies.manage import digest


def main(run):
    check(run)
    frozen = run.parent / "006"
    design = json.loads((run / "design.json").read_bytes())
    for name, expected in design["controls"].items():
        assert digest(frozen / name) == expected
    for line in (frozen / "SHA256SUMS").read_text().splitlines():
        expected, name = line.split("  ", 1)
        assert digest(frozen / name) == expected
    assert "校验通过" in (run / "frozen.log").read_text()
    assert "140 key figures checked" in (run / "report.log").read_text()
    for name, expected in json.loads((run / "baseline.json").read_bytes()).items():
        assert digest(run / "accounts/B" / name) == expected
        assert digest(frozen / "accounts/base/F10" / name) == expected
    ledger = rows(run / "metrics/accounts.csv")
    assert len(ledger) == 30
    assert len(rows(run / "metrics/daily.csv")) == 2417
    assert len(rows(run / "metrics/intervals.csv")) == 36
    assert len(rows(run / "metrics/comparisons.csv")) == 12
    assert len(rows(run / "metrics/matched.csv")) == 90
    assert len(rows(run / "metrics/screen.csv")) == 80
    assert len(rows(run / "events.csv")) == 18
    assert "Traceback" not in "".join(p.read_text() for p in run.glob("*.log"))
    snap(
        run,
        "README.md",
        "experiments/finish_round6.py",
    )
    for p in (run / "source").rglob("*"):
        if p.is_file():
            assert digest(p) == digest(
                Path("studies/cn_trade") / p.relative_to(run / "source")
            )
    assert (
        digest(run / "source/experiments/round6_plan.md")
        == json.loads((run / "design.json").read_bytes())["plan"]
    )
    assert "passed" in (run / "tests.log").read_text()
    x = run / "CSI300_cap80_round6.xlsx"
    with ZipFile(x) as book:
        assert book.testzip() is None
    files = sorted(
        p
        for p in run.rglob("*")
        if p.is_file() and p.relative_to(run).parts[0] not in ("cache", "tmp")
    )
    assert sum("accounts" in p.parts for p in files) == 30
    manifest = run / "SHA256SUMS"
    with manifest.open("x") as f:
        for p in files:
            f.write(digest(p) + "  " + str(p.relative_to(run)) + "\n")
    archive = run / "CSI300_cap80_round6_details.zip"
    with ZipFile(archive, "x", ZIP_DEFLATED, compresslevel=5) as z:
        for p in [*files, manifest]:
            z.write(p, p.relative_to(run))
    with ZipFile(archive) as z:
        for row in z.read("SHA256SUMS").decode().splitlines():
            h, n = row.split("  ", 1)
            assert sha256(z.read(n)).hexdigest() == h
        print(len(z.namelist()), "files verified")
    dst = Path("/mnt/data/cn_trade") / run.name
    dst.mkdir(exist_ok=False, parents=True, mode=0o700)
    for p in (x, archive):
        with (dst / p.name).open("xb") as f:
            f.write(p.read_bytes())
        assert digest(p) == digest(dst / p.name)
        print(dst / p.name, p.stat().st_size)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
