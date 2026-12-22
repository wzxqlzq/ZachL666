"""Read only the R4_long snapshot and the published CN PIT history."""

import csv
import hashlib
import json
from dataclasses import asdict
from datetime import date, datetime, time, timedelta
from math import isclose
from pathlib import Path

import _duckdb as sql
import numpy as np

from studies.manage import verify as verify_refs
from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.object import BarData
from vnpy_research.breadth import verify
from vnpy_research.config import parse_config
from vnpy_research.data import History
from vnpy_research.data.actions import load_actions
from vnpy_research.markets import Slot
from vnpy_research.random_control import load_schedule

ROOT = Path(__file__).resolve().parents[3]
CODE = ROOT / "studies/cn_size"
BP = (100, 75, 50, 30, 25)


def read(p):
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def save(p, rows):
    with p.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def dump(p, x):
    with p.open("x", encoding="utf-8") as f:
        json.dump(x, f, indent=2, ensure_ascii=False, default=str, allow_nan=False)


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def close(a, b):
    assert isclose(a, b, rel_tol=1e-11, abs_tol=1e-6), (a, b)


def args():
    import argparse

    p = argparse.ArgumentParser()
    for key in ("run", "ref", "data", "benchmark"):
        p.add_argument("--" + key, type=Path, required=True)
    a = p.parse_args()
    a.run = a.run.resolve()
    assert a.run.parent == ROOT / "results/cn_size" and a.run.name.isdecimal()
    assert a.ref.resolve() == ROOT / "results/cn_size/reference/r4_v1"
    assert (
        verify_refs("cn_size")
        == json.loads((a.run / "run.json").read_text())["references"]
    )
    return a


def account(a, bp):
    return a.run / "accounts" / f"{bp:03d}bp"


def setup(a):
    inp = json.loads((a.ref / "inputs.json").read_text())
    cfg = parse_config(inp["source"], base=ROOT / "examples")
    check = {
        "pit": a.data / "manifest.json",
        "benchmark": a.benchmark / "manifest.json",
        "cn_parquet": a.data / "CN.parquet",
        "baseline": a.benchmark / "CN_10_equity.csv",
    }
    assert {k: sha(v) for k, v in check.items()} == {k: inp[k] for k in check}
    verify(cfg, a.data, a.benchmark)
    m = cfg.markets[0]
    ts = cfg.experiments[0].strategy
    assert (
        m.rules.code == "CN"
        and m.initial_cash == 10000000
        and len(cfg.markets) == 1
        and cfg.warmup == 120
    )
    assert asdict(ts) == dict(
        name="turtle",
        entry_window=55,
        exit_window=20,
        atr_window=20,
        risk_per_trade=0.01,
        stop_atr_multiple=2,
    )
    assert (
        m.execution.commission_bps == m.execution.slippage_bps == 5
        and m.execution.fill_model == "next_bar_open"
    )
    plan = load_schedule(a.ref / "selections.csv")
    rank = read(a.ref / "ordered.csv")
    assert len(plan) == len(rank) == 510
    for d, r in zip(sorted(plan), rank, strict=True):
        s = plan[d]
        assert (
            r["key"] == "R4_long"
            and d.isoformat() == r["week"]
            and s.as_of.isoformat() == r["asof"]
        )
        assert len(s.symbols) == len(set(s.symbols)) == 10 and set(s.symbols) == set(
            r["ordered"].split(",")
        )
        assert set(s.symbols) <= set(
            m.membership[max(k for k in m.membership if k <= d)]
        )
    return cfg, m, ts, plan


class View:
    def __init__(self, h, s, ix):
        self.h = h
        self.s = s
        self.data = h.raw[ix]
        self.code, venue = s.split(".")
        self.ex = Exchange(venue)
        self.idx = h.idx
        self.stamps = h.stamps

    def __contains__(self, d):
        return self.data[self.idx[d], 4] > 0

    def __iter__(self):
        return (d for d in self.idx if d in self)

    def __getitem__(self, d):
        o, hi, lo, c, v = map(float, self.data[self.idx[d]])
        if v <= 0:
            raise KeyError(d)
        return BarData(
            gateway_name="RESEARCH",
            symbol=self.code,
            exchange=self.ex,
            datetime=self.stamps[d],
            interval=Interval.DAILY,
            open_price=o,
            high_price=hi,
            low_price=lo,
            close_price=c,
            volume=v,
        )

    def get(self, d):
        return self[d] if d in self else None


def history(a, cfg, m, plan):
    cal = m.rules.sessions(cfg.start - timedelta(days=cfg.warmup * 2 + 30), cfg.end)
    sessions = {
        d: [Slot(v[0].start, v[-1].end, v[0].start)]
        for d, v in cal.items()
        if cfg.start <= d <= cfg.end
    }
    h = History(sessions=sessions, daily_only=True, governed=True, pit=True)
    dates = [d for d in cal if d < cfg.start][-cfg.warmup :] + list(sessions)
    h.idx = {d: i for i, d in enumerate(dates)}
    h.dates = dates
    h.stamps = {d: datetime.combine(d, time.min, m.rules.tz) for d in dates}
    assert len(dates) == 2537 and all(
        dates[h.idx[d] - 1] == r.as_of for d, r in plan.items()
    )
    syms = sorted({s for r in plan.values() for s in r.symbols})
    si = {s: i for i, s in enumerate(syms)}
    h.actions = load_actions(a.data, set(syms), dates[0], dates[-1])
    h.raw = np.zeros((len(syms), len(dates), 5))
    valid = np.zeros(h.raw.shape[:2], dtype=bool)
    with sql.connect(
        config={
            "threads": "1",
            "memory_limit": "80MB",
            "temp_directory": str(a.run / "tmp"),
        }
    ) as db:
        assert db.execute("select current_setting('threads')").fetchone()[0] == 1
        cur = db.execute(
            "select symbol,d,o,h,l,c,v,quality from read_parquet(?) where d between ? and ? and symbol in (select unnest(?))",
            [str(a.data / "CN.parquet"), dates[0], dates[-1], syms],
        )
        while batch := cur.fetchmany(4096):
            for s, d, o, hi, lo, c, v, state in batch:
                i, j = si[s], h.idx[d]
                if state != "quarantine":
                    valid[i, j] = True
                if state not in ("suspended", "quarantine", "no_volume"):
                    h.raw[i, j] = (
                        round(o, 2),
                        round(hi, 2),
                        round(lo, 2),
                        round(c, 2),
                        v,
                    )
    master = {r["symbol"]: r for r in read(a.data / "CN_securities.csv")}
    for s, i in si.items():
        h.daily[s] = View(h, s, i)
        row = master[s]
        start = date.fromisoformat(row["first_bar"])
        end = (
            date.fromisoformat(row["end_exclusive"])
            if row["end_exclusive"]
            else date.max
        )
        if end <= dates[-1]:
            h.terminals.setdefault(max(end, cfg.start), set()).add(s)
            settled = date.fromisoformat(row["settlement"])
            if settled in sessions:
                h.settlements.setdefault(settled, {})[s] = (
                    float(row["recovery"]) if row["recovery"] else None,
                    row["terminal_type"],
                )
        expect = missing = streak = longest = 0
        for j, d in enumerate(dates):
            if not start <= d < end:
                continue
            expect += 1
            if valid[i, j]:
                streak = 0
            else:
                streak += 1
                missing += 1
                longest = max(streak, longest)
        assert missing <= 0.01 * expect and longest <= 3
        h.quality.append(
            dict(
                symbol=s,
                expected=expect,
                missing=missing,
                longest_gap=longest,
                tradable=int((h.raw[i, :, 4] > 0).sum()),
                status="OK",
            )
        )
    return h
