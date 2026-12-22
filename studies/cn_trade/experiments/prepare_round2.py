"""Read a fixed subset of PIT bars to a memory-mapped array for isolated runs."""

import json
from pathlib import Path
from datetime import date, datetime, time, timedelta
import duckdb
import numpy as np
import sys

from studies.manage import verify, digest
from studies.cn_trade.experiments.round1 import CONFIG, DATA, REF, ROOT, candidates
from vnpy_research.config import parse_config
from vnpy_research.data import History, Request
from vnpy_research.data.pit import Daily, verify as verify_pit
from vnpy_research.data.actions import load_actions
from vnpy_research.markets import Slot
from vnpy_research.random_control import read
from vnpy_research.reporting import write_json, write_csv


def check(run):
    if not __debug__:
        raise RuntimeError("Python assertions are required")
    assert (
        run.name.isdigit()
        and run.resolve().parent == ROOT.resolve()
        and not run.is_symlink()
    )
    metadata = json.loads((run / "run.json").read_bytes())
    assert metadata["study"] == "cn_trade" and metadata["run"] == run.name
    assert metadata["references"] == verify("cn_trade")
    assert (
        digest(REF / "selections.csv")
        == "cb05a389ac16cb59ff70f408676c8f5d30e9249b026e5a642255f777f5cb7ac6"
    )


def snap(run, *files):
    for name in files:
        dst = run / "source" / name
        dst.parent.mkdir(exist_ok=True, parents=True)
        with dst.open("xb") as f:
            f.write((Path("studies/cn_trade") / name).read_bytes())


class Bars:
    """Mapping facade for vnpy_research.data.pit.Daily. Empty rows have zero volume."""

    def __init__(self, matrix, index):
        self.matrix = matrix
        self.index = index

    def __contains__(self, day):
        return day in self.index and self.matrix[self.index[day], 4] > 0

    def __getitem__(self, day):
        if day not in self:
            raise KeyError(day)
        return tuple(map(float, self.matrix[self.index[day]]))

    def __iter__(self):
        return (d for d in self.index if d in self)

    def __len__(self):
        return int(np.count_nonzero(self.matrix[:, 4]))


def calendar():
    cfg = parse_config({**CONFIG, "name": "cap80_round2"})
    (market,) = cfg.markets
    dates = market.rules.sessions(
        cfg.start - timedelta(days=cfg.warmup * 2 + 30), cfg.end
    )
    past = [d for d in dates if d < cfg.start][-cfg.warmup :]
    sessions = {
        d: [Slot(v[0].start, v[-1].end, v[0].start)]
        for d, v in dates.items()
        if d >= cfg.start
    }
    symbols = sorted(
        {s for r in read(REF / "selections.csv") for s in r["symbols"].split(",")}
    )
    assert len(past) == 120 and len(sessions) == 2417 and len(symbols) == 183
    assert [str(d) for d in sessions] == [
        r["day"] for r in read(DATA / "CN_sessions.csv")
    ]
    return market, sessions, {d: i for i, d in enumerate([*past, *sessions])}, symbols


def main(run):
    check(run)
    (run / "cache").mkdir()
    snap(
        run,
        "experiments/prepare_round2.py",
        "experiments/round1.py",
        "strategies/round1.py",
    )
    verify_pit(DATA, json.loads((DATA / "manifest.json").read_bytes()))
    market, sessions, index, symbols = calendar()
    lookup = {s: i for i, s in enumerate(symbols)}
    target = run / "cache/daily.npy"
    mat = np.lib.format.open_memmap(
        target, "w+", dtype="float64", shape=(len(symbols), len(index), 5)
    )
    # Read in batches. Replicate PIT v4's CN bar quality filter and cent rounding.
    with duckdb.connect(
        config={
            "threads": 1,
            "memory_limit": "72MB",
            "temp_directory": str(run / "tmp"),
        }
    ) as db:
        cur = db.execute(
            """SELECT symbol,d,o,h,l,c,v FROM read_parquet(?)
                           WHERE d BETWEEN ? AND ? AND symbol IN (SELECT unnest(?))
                             AND quality NOT IN ('suspended','quarantine','no_volume')""",
            [str(DATA / "CN.parquet"), min(index), max(index), symbols],
        )
        while batch := cur.fetchmany(2048):
            for sym, d, o, h, low, c, v in batch:
                i, j = lookup[sym], index[d]
                assert v > 0 and not mat[i, j, 4]
                mat[i, j] = round(o, 2), round(h, 2), round(low, 2), round(c, 2), v
    mat.flush()
    write_csv(
        run / "quality.csv",
        [
            dict(symbol=s, valid_bars=int(np.count_nonzero(mat[i, :, 4])))
            for i, s in enumerate(symbols)
        ],
    )
    write_json(
        run / "inputs.json",
        dict(
            pit=digest(DATA / "manifest.json"),
            pool=digest(REF / "selections.csv"),
            cached=digest(target),
            sessions=len(sessions),
            weeks=510,
            symbols=len(symbols),
        ),
    )
    h, schedule = load(run)
    print(
        "Validated",
        len(schedule),
        "weeks",
        len(h.sessions),
        "days",
        len(h.daily),
        "candidates",
        flush=True,
    )


def load(run):
    check(run)
    path = run / "cache/daily.npy"
    assert (
        not path.is_symlink()
        and digest(path) == json.loads((run / "inputs.json").read_bytes())["cached"]
    )
    mat = np.load(path, mmap_mode="r", allow_pickle=False)
    market, sessions, index, symbols = calendar()
    h = History(sessions=sessions, pit=True, daily_only=True, governed=True)
    h.actions = load_actions(DATA, set(symbols), min(index), max(index))
    h.daily = {s: {} for s in market.lots}
    stamps = {d: datetime.combine(d, time.min, market.rules.tz) for d in index}
    for i, s in enumerate(symbols):
        daily = Daily(
            Request(s, market.rules, "1d", min(index), max(index), {}), stamps
        )
        daily.rows = Bars(mat[i], index)
        h.daily[s] = daily
    for row in read(DATA / "CN_securities.csv"):
        s = row["symbol"]
        if not row["end_exclusive"]:
            continue
        end = date.fromisoformat(row["end_exclusive"])
        if end <= max(sessions):
            h.terminals.setdefault(max(end, min(sessions)), set()).add(s)
            d = date.fromisoformat(row["settlement"])
            if d in sessions:
                cash = float(row["recovery"]) if row["recovery"] else None
                h.settlements.setdefault(d, {})[s] = (cash, row["terminal_type"])
    schedule = candidates(market, h)
    h.daily = {s: h.daily[s] for s in symbols}
    return h, schedule


if __name__ == "__main__":
    main(Path(sys.argv[1]))
