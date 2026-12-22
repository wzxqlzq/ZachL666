import csv
import json
import os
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
    h = prepare(config, m, DATA, False)
    assert len(h.sessions) == 2417 and not h.blocked
    return m, config.experiments[0].strategy, h, frozen_calendar(m, h)
