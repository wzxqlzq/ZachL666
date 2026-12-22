"""Record a return-oriented secondary comparison from the same two old windows."""

import csv
import json
from pathlib import Path
import sys
from studies.manage import digest
from .adaptive_replay import root_hash
from .decade_replay import BASE
from ..validation.audit import check


def lock_return(root, screen):
    lock = json.loads((root / "source/decade_lock.json").read_bytes())
    check(
        screen.name == lock["screen"]
        and digest(screen / "SHA256SUMS") == lock["manifest"],
        "training lock",
    )
    ranking = screen / "ranking.csv"
    check(
        f"{digest(ranking)}  ranking.csv"
        in (screen / "SHA256SUMS").read_text().splitlines(),
        "training record",
    )
    with ranking.open(encoding="utf-8-sig") as f:
        candidates = [
            r
            for r in csv.DictReader(f)
            if r["eligible"] == "True" and r["design"] != BASE
        ]
    chosen = min(
        candidates,
        key=lambda r: (-float(r["low_ret"]), -float(r["low_sharpe"]), r["design"]),
    )
    check(chosen["design"] == "shallow", "return choice")
    with (root / "selection.json").open("x") as f:
        json.dump(dict(source=lock, **chosen), f, indent=2)
    root_hash(root)
    print(chosen)
    print(digest(root / "SHA256SUMS"), digest(root / "selection.json"))


if __name__ == "__main__":
    lock_return(*map(Path, sys.argv[1:]))
