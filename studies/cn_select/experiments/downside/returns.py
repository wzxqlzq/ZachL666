"""Aligned point-in-time daily stock returns on the original exchange sessions."""

import numpy as np
import duckdb
from settings import read, OUT, DATA


def load():
    with duckdb.connect(config={"threads": 1, "memory_limit": "120MB"}) as db:
        days = [
            str(x[0])
            for x in db.execute(
                "select d from read_parquet(?) where symbol='CSI300' order by d",
                [str(DATA / "CN.parquet")],
            ).fetchall()
        ]
        tickers = sorted({r["symbol"] for r in read(DATA / "CN_membership.csv")})
        symbols = {k: i for i, k in enumerate(tickers)}
        sessions = {d: i for i, d in enumerate(days)}
        px = np.full((len(symbols), len(days)), np.nan)
        cursor = db.execute(
            "select symbol,d,c from read_parquet(?) where quality='traded' and v>0 and symbol<>'CSI300'",
            [str(DATA / "CN.parquet")],
        )
        while block := cursor.fetchmany(16000):
            for k, d, v in block:
                px[symbols[k], sessions[str(d)]] = round(v, 2)
    prev = np.roll(px, 1, axis=1)
    prev[:, 0] = np.nan
    for event in read(DATA / "cn_actions.csv"):
        if event["ex"] in sessions and event["symbol"] in symbols:
            ix = (symbols[event["symbol"]], sessions[event["ex"]])
            prev[ix] = round(prev[ix] * float(event["multiplier"]), 10)
    r = px / prev - 1
    np.savez(OUT / "aligned.npz", dates=days, codes=tickers, returns=r)
    print("Synchronized daily returns", r.shape)


def aligned():
    with np.load(OUT / "aligned.npz") as data:
        return (
            {s: i for i, s in enumerate(data["codes"].tolist())},
            {s: i for i, s in enumerate(data["dates"].tolist())},
            data["returns"],
        )
