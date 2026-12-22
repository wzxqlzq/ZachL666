import csv
import json
import os
from struct import Struct
from pathlib import Path
from vnpy_research.breadth import frozen_calendar, verify, digest
from vnpy_research.config import parse_config
from vnpy_research.data import prepare

ROOT = Path(os.environ["CN_RUN"]).resolve()
SRC = ROOT / "input"
OUT = ROOT / "output"
OUT.mkdir(exist_ok=True)
DATA = Path(os.environ["CN_DATA"])
BASE = Path(os.environ["CN_BASE"])
plan = json.loads((ROOT / "plan.json").read_text())
specs = plan["cases"]


def read(p):
    with p.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def write(name, rows):
    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


class CompactRows(dict):
    """Lossless storage for the immutable Daily rows in the local History."""

    layout = Struct("=5d")

    def __getitem__(self, day):
        return self.layout.unpack(dict.__getitem__(self, day))


def compact(h):
    # Preserve the Daily interface, price precision, exchange sessions and
    # original engine. Validate every unpacked value before releasing the dict.
    shared = {d: d for daily in h.daily.values() for d in daily.rows}
    for daily in h.daily.values():
        store = CompactRows()
        for d, row in daily.rows.items():
            store[shared[d]] = store.layout.pack(*row)
            assert store[d] == row
        daily.rows = store


def context():
    inputs = json.loads((SRC / "inputs.json").read_text())
    for p, k in [
        (DATA / "manifest.json", "pit"),
        (DATA / "CN.parquet", "cn_parquet"),
        (BASE / "manifest.json", "benchmark"),
    ]:
        assert digest(p) == inputs[k]
    config = parse_config(inputs["source"], base=Path("examples"))
    verify(config, DATA, BASE)
    m = config.markets[0]
    assert m.rules.code == "CN" and len(config.markets) == 1
    # The data reader otherwise asks DuckDB for two threads. Only override
    # that connection during this private process, restoring it immediately.
    from unittest.mock import patch
    import duckdb

    original = duckdb.connect

    def single(*args, **kwargs):
        kwargs["config"] = dict(kwargs.get("config", {}), threads=1)
        db = original(*args, **kwargs)
        assert db.execute("select current_setting('threads')").fetchone()[0] == 1
        return db

    with patch.object(duckdb, "connect", single):
        h = prepare(config, m, DATA, False)
    assert len(h.sessions) == 2417 and not h.blocked
    compact(h)
    return m, config.experiments[0].strategy, h, frozen_calendar(m, h)
