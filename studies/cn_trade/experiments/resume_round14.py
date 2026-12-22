"""Verified independent copy of the completed 022 account books for the 023 analysis."""

import json
from pathlib import Path
import sys
from studies.manage import digest
from studies.cn_trade.experiments.round14 import verify, snap
from studies.cn_trade.experiments.prepare_round2 import check


def main(run):
    check(run)
    src = run.parent / "022"
    verify(src)
    assert src != run and not (src / "summary.csv").exists()
    assert "could not convert string to float" in (src / "analysis.log").read_text()
    assert (
        sum(
            p.read_text().count("maximum daily error 0.0")
            for p in src.glob("audit_*.log")
        )
        == 28
    )
    assert len(list((src / "books").glob("*.csv.gz"))) == 142
    excluded = {
        "source/validation/round14.py",
        "source/validation/stability_round4.py",
        "source/strategies/round3.py",
        "source/strategies/round4.py",
        "run.json",
        "analysis.log",
    }
    hashes = {}
    for p in sorted(src.rglob("*")):
        if not p.is_file():
            continue
        name = p.relative_to(src).as_posix()
        if name.startswith("tmp/"):
            continue
        assert not p.is_symlink()
        hashes[name] = digest(p)
        if name in excluded:
            continue
        dst = run / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        with dst.open("xb") as f:
            f.write(p.read_bytes())
        assert digest(dst) == hashes[name] and not p.samefile(dst)
    with (run / "lineage.json").open("x") as f:
        json.dump(
            dict(
                ledger_run="022",
                source_hashes=hashes,
                analysis_fix="Use open times 1.0005 for priced but unfilled orders",
            ),
            f,
            indent=2,
        )
    snap(run, "experiments/resume_round14.py")
    verify(run)
    print("022 verified and copied, including 142 compressed ledger files")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
