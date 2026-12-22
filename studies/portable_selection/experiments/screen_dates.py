"""Freeze every available as-of week before using total capitalization."""

from pathlib import Path
import sys
from concurrent.futures import ThreadPoolExecutor
from .screen_total import get
from .common import guard, seal, read, write
from .cn_actions import PIN8

PIN19 = "84f5258d5ac52386d07aecac9f45f48574344fd3c4c6304d8f861cb66e300be0"


def download(root, study, probe):
    guard(root)
    assert seal(study) == PIN8 and seal(probe) == PIN19
    dates = sorted({x["asof"] for x in read(study / "choices.csv")})
    saved = {x["day"]: x for x in read(probe / "caps.csv") if x["large"] == "0"}

    def fetch(d):
        if d in saved:
            return dict(saved[d], src=probe.name)
        return dict(get(root, d), src=root.name)

    with ThreadPoolExecutor(4) as tp:
        rows = list(tp.map(fetch, dates))
    write(root / "caps.csv", rows)
    print("reports", len(rows), sum(int(r["rows"]) > 0 for r in rows))


if __name__ == "__main__":
    download(*map(Path, sys.argv[1:]))
