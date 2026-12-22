"""Small immutable 018 data interface; gzip per-account outputs."""

from pathlib import Path
from collections import defaultdict
import os
import hashlib
import json
import csv
import gzip

ROOT = Path(os.environ["CN_RUN"])
SRC = ROOT / "input"
OUT = ROOT / "output"
OUT.mkdir(exist_ok=True)
DATA = Path(os.environ["CN_DATA"])


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def stream(p, mode):
    if p.suffix == ".gz":
        return gzip.open(p, mode + "t", encoding="utf-8", newline="", compresslevel=3)
    return p.open(mode, encoding="utf-8-sig", newline="")


def read(p):
    with stream(p, "r") as f:
        return list(csv.DictReader(f))


def write(p, rows):
    if not rows:
        return
    with stream(p, "x") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


plan = json.loads((ROOT / "plan.json").read_text())
assert (
    sha(ROOT / "plan.json")
    == (ROOT / "registered.txt").read_text().splitlines()[-1].split()[0]
)
assert all(
    sha(ROOT / f) == h
    for f, h in json.loads((ROOT / "snapshot.json").read_text()).items()
)
specs = plan["keys"]
schemes = plan["schemes"] + plan["extensions"]
days = [r["day"] for r in read(DATA / "CN_sessions.csv")]
sched = {
    k: {
        q["effective"]: set(q["symbols"].split(","))
        for q in read(SRC / "schedules" / (k + ".csv"))
    }
    for k in specs
}
assert all(
    len(v) == 510 and all(len(x) == 10 for x in v.values()) for v in sched.values()
)
assert all(
    t["as_of"] < t["effective"]
    for k in specs
    for t in read(SRC / "schedules" / (k + ".csv"))
)
names = sorted(set().union(*(v for table in sched.values() for v in table.values())))
assert (
    len(names) == 199
    and len(days) == 2417
    and days[0] == "2018-01-03"
    and days[-1] == "2026-12-16"
)
di = {d: i for i, d in enumerate(days)}
si = {s: i for i, s in enumerate(names)}
acts = defaultdict(dict)
subscribe = defaultdict(dict)
for r in read(DATA / "cn_actions.csv"):
    acts[r["symbol"]][r["ex"]] = r
    if r["subscribe"]:
        subscribe[r["subscribe"]][r["symbol"]] = r
ends = defaultdict(set)
settle = defaultdict(dict)
for r in read(DATA / "CN_securities.csv"):
    if r["end_exclusive"]:
        ends[r["end_exclusive"]].add(r["symbol"])
        settle[r["settlement"]][r["symbol"]] = float(r["recovery"] or 0)

ranks = {}
for key in specs:
    asof = {
        r["effective"]: r["as_of"] for r in read(SRC / "schedules" / (key + ".csv"))
    }
    ordered = {}
    for row in read(SRC / "base_weekly.csv"):
        if row["key"] != key:
            continue
        week = row["week"]
        assert (
            not row["excluded"]
            and row["asof"] == asof[week] < week
            and week not in ordered
        )
        symbols = row["ordered"].split(",")
        assert len(symbols) == 10 and set(symbols) == sched[key][week]
        ordered[week] = {s: i for i, s in enumerate(symbols, 1)}
    assert ordered.keys() == asof.keys()
    for day in days:
        if day in ordered:
            current = ordered[day]
        ranks[key, day] = current
