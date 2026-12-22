"""Second price pass: verify the matrix against original vn.py model methods."""

from collections import namedtuple, defaultdict
from types import SimpleNamespace
import json
import duckdb
import numpy as np
from settings import DATA, ROOT, names, si, di, acts, SRC
from vnpy_research.config import parse_config
from vnpy_research.strategies import Turtle
from pathlib import Path

model = Turtle(
    parse_config(
        json.loads((SRC / "inputs.json").read_text())["source"], base=Path("examples")
    )
    .experiments[0]
    .strategy
)
series = np.load(ROOT / "prices.npz")["bars"]
Bar = namedtuple("Bar", "high_price low_price close_price")
n = 0
with duckdb.connect(config={"threads": 1, "memory_limit": "80MB"}) as db:
    for a in range(0, len(names), 20):
        bars = defaultdict(dict)
        step = names[a : a + 20]
        cur = db.execute(
            "select symbol,d,o,h,l,c from read_parquet(?) where quality not in ('suspended','quarantine','no_volume') and v>0 and symbol in (select unnest(?))",
            [str(DATA / "CN.parquet"), step],
        )
        while rows := cur.fetchmany(5000):
            for symbol, d, op, high, low, close in rows:
                bars[symbol][d.isoformat()] = (
                    round(op, 2),
                    Bar(round(high, 2), round(low, 2), round(close, 2)),
                )
        for symbol in step:
            past = []
            ctx = SimpleNamespace()
            for d in sorted(bars[symbol].keys() | acts[symbol].keys()):
                if d in acts[symbol]:
                    m = float(acts[symbol][d]["multiplier"])
                    past = [Bar(*(round(v * m, 10) for v in x)) for x in past]
                if d not in bars[symbol]:
                    continue
                op, ctx.bar = bars[symbol][d]
                if d in di:
                    atr = 0
                    down = False
                    if len(past) >= 55:
                        ctx.shares = 0
                        if model.trigger(past, ctx):
                            atr = model.atr(past)
                        ctx.shares = 1
                        down = bool(model.trigger(past, ctx))
                    assert series[di[d], si[symbol]].tolist() == [
                        op,
                        ctx.bar.close_price,
                        atr,
                        down,
                    ], (symbol, d)
                    n += 1
                past = (past + [ctx.bar])[-55:]
assert n == int((series[:, :, 0] > 0).sum())
print("Turtle.trigger + Turtle.atr passed", n)
