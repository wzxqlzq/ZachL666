"""Isolated fabricated prices for operational tests only. Writes no paper state."""

import gzip
import json
import sys
from pathlib import Path

from studies import mining
from .base import ID, ROOT, read, load, digest, mount
from .mix_paper import PAPER, build, sleeve


def exercise(root, warmup):
    assert root.parent.name == "tmp" and not root.exists()
    root.mkdir()
    p = mount()
    for name, h in load(warmup / "paper.sha256.json").items():
        assert digest(warmup / name) == h
    with gzip.open(warmup / "history.json.gz", "rt") as f:
        data = json.load(f)
    legs = mining.opened(ID, PAPER)["registration"]["plan"]["candidates"]["Mix40"][
        "legs"
    ]
    watch = read(warmup / "watch.csv")
    assert len(watch) == 10 and all(
        float(x["close"]) <= float(x["high55"]) for x in watch
    )
    symbol = watch[0]["symbol"]
    p.rules._board = p.pool_board
    p.rules._check_day = lambda day: data["days"].index(day)
    previous = {}
    for i, (day, close) in enumerate(
        zip(
            ["2026-12-23", "2026-12-24", "2026-12-25", "2026-12-28"],
            [6.95, 6.95, 6.31, 6.31],
            strict=True,
        )
    ):
        path = root / str(i)
        path.mkdir()
        rows = []
        for r in data["rows"][-300:]:
            prev = r["close"]
            value = close if r["symbol"] == symbol else prev
            rows.append(
                dict(
                    r,
                    day=day,
                    open=prev,
                    preclose=prev,
                    high=max(value, prev),
                    low=min(value, prev),
                    close=value,
                    cash=0,
                )
            )
        data["rows"].extend(rows)
        data["days"].append(day)
        m, weeks = build(path, p, data)
        assert len(weeks) == 1 + int(i == 3)
        for mode, x in p.executions("CN").items():
            for k, job in legs.items():
                nav, book, audit, _ = sleeve(m, job, x)
                assert audit["max_error"] < 1e-5 and len(nav) == i + 2
                assert (
                    book.daily[:-1],
                    [o for o in book.orders if o["day"] != day],
                ) == previous.get((k, mode), ([], []))
                previous[k, mode] = (book.daily, book.orders)
                assert (symbol in book.buys) == (i == 0)
                assert (symbol in book.sells) == (i == 2)
                assert (symbol in book.daily[-1]["holdings"]) == (i in (1, 2))
                assert audit["fills"] == [0, 1, 1, 2][i]
        print("SYNTHETIC", i + 1, "OK", flush=True)


if __name__ == "__main__":
    exercise(Path(sys.argv[1]) / "tmp" / "synthetic", ROOT / sys.argv[2])
