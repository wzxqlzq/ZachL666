"""Reconcile frozen positive T runs against the same idle reserve and the DRIP account."""

import csv
import gzip
from itertools import product
import json
from collections import defaultdict
import numpy as np
from studies.manage import digest, verify
from .report import write, metrics, METHODS
from .export import read
from .phase_replay import PERIODS, DATA_HASH
from ..validation.audit import check
from ..strategies.positive import PLANS, LABELS
from ..strategies.positive_payout import PULSE

POLICIES = PLANS | PULSE
FUNDS = LABELS | {"pulse": "每次股息", "none": "全部复投"}
MODES = {
    "drip": "直接复投",
    "idle": "不做 T",
    "one": "反弹 1%",
    "two": "反弹 2%",
    "even": "保本留股",
    "fixed": "买万卖九千九",
}
NAMES = {k: FUNDS[p.fund] + " · " + MODES[p.mode] for k, p in POLICIES.items()} | {
    "drip": "直接复投",
    "fixed10": "10% · 10,000 买 9,900 卖",
}
MAIN = ["drip", "one05", "one10", "one15", "onediv", "fixed10", "onepulse"]
PANELS = {
    "all": "全期",
    "pre": "2017–22",
    "post": "2023 年起",
    "post24": "2024 年起",
    "old": "2017–19",
    "mid": "2020–22",
    "recent": "2023–25",
    "new": "2026 年至 12.16",
    "early": "2020.03–22",
}
SUB = ["old", "mid", "recent", "new"]
YEARS = list(map(str, range(2017, 2027)))
SCENES = {
    "through": "穿价一分",
    "fine": "5 分钟复核",
    "touch": "触价",
    "split": "各半分账",
    "half_t": "50 万触价",
    "half_x": "50 万穿价",
}
PUBLIC = list(SCENES)[:4]
QTY = "capital initial div_buys kept open_qty open_days final_shares extra equiv sells sameday longest locked buys unfilled partial guard_rejected days cash_reduced".split()
MONEY = "end cash seed pot open_cash open_div open_pnl surplus fees dividend".split()
RATES = "total drawdown sharpe exposure close".split()


def from_gz(file):
    if not file.exists():
        return []
    with gzip.open(file, "rt", encoding="utf8") as f:
        return list(csv.DictReader(f))


def read_ledger(folder):
    return [
        dict(day=r["day"], close=float(r["close"]))
        | {f: float(r[f]) for f in ("nav", "cash", "dividend")}
        | {
            f: int(float(r[f]))
            for f in ("initial", "div_buys", "kept", "equiv", "open_qty", "shares")
        }
        for r in from_gz(folder / "daily.csv.gz")
    ]


def combine(left, r, x, y):
    check([a["day"] for a in x] == [b["day"] for b in y], "split alignment")
    out = {k: left[k] + r[k] for k in QTY + MONEY}
    nav = np.array([a["nav"] + b["nav"] for a, b in zip(x, y, strict=True)])
    values = np.array(
        [(a["shares"] + b["shares"]) * a["close"] for a, b in zip(x, y, strict=True)]
    )
    out.update(metrics([1_000_000, *nav]))
    out.update(
        longest=max(left["longest"], r["longest"]),
        open_days=max(left["open_days"], r["open_days"]),
        locked=sum(
            bool(a["open_qty"] + b["open_qty"]) for a, b in zip(x, y, strict=True)
        ),
        close=left["close"],
        exposure=np.mean(values / nav),
    )
    return out


def check_files(src, sha, refs):
    manifest = src / "SHA256SUMS"
    check(
        digest(manifest) == sha
        and json.loads((src / "run.json").read_bytes())["references"] == refs,
        "inputs",
    )
    for line in manifest.read_text().splitlines():
        h, name = line.split("  ", 1)
        check(not (src / name).is_symlink() and digest(src / name) == h, name)
    check(digest(src / "quality.csv") == DATA_HASH, "bars")


def load_runs(a):
    pins = json.loads((a.root / "source" / "positive_pins.json").read_bytes())
    refs = verify("cn_rollsix")
    records, paths = {}, {}
    count = 0
    for n, sha in pins.items():
        src = a.base / n
        check_files(src, sha, refs)
        checks = read(src / "checks.csv")
        rows = read(src / "summary.csv")
        plan = json.loads((src / "plan.json").read_bytes())
        check(
            len(rows)
            == len(checks)
            == 3 * len(plan["jobs"])
            == 3 * len(read(src / "paired.csv")),
            "panel",
        )
        check(
            all(
                float(x["min_cash"]) >= -1e-5 and float(x["max_error"]) < 1e-4
                for x in checks
            )
            and sum(x["regression"] == "True" for x in checks) == 27,
            "audit",
        )
        count += len(rows)
        for r in rows:
            key = tuple(r[z] for z in ("window", "design", "scenario", "method"))
            v = {z: int(float(r[z])) for z in QTY} | {
                z: float(r[z]) for z in MONEY + RATES
            }
            if key in records:
                check(records[key] == v and key[1] == "drip", "dividend baseline")
            else:
                records[key] = v
                paths.setdefault(key[1], src)
    check(
        len(records) == len(POLICIES) * 39 and set(paths) == set(POLICIES),
        "all variants",
    )
    source = json.loads((a.root / "source" / "share_pin.json").read_bytes())
    src = a.base / "059"
    manifest = src / "SHA256SUMS"
    check(digest(manifest) == source["059"], "previous reports")
    sig = {
        name: h
        for h, name in (r.split("  ", 1) for r in manifest.read_text().splitlines())
    }
    check(digest(src / "summary.csv") == sig["summary.csv"], "previous effects")
    past = {
        (r["window"], r["design"], r["scenario"], r["method"]): int(r["equiv"])
        for r in read(src / "summary.csv")
        if r["design"] in ("drip", "sweep", "sweep5")
    }
    for key, v in past.items():
        if key[1] == "drip":
            check(v == records[key]["equiv"], "059")
    return records, paths, past, count


def periods(series, stats):
    result = {}
    base = series["drip"]
    for k, rows in series.items():
        check(
            len(rows) == 2417 and [t["day"] for t in rows] == [t["day"] for t in base],
            "timeline",
        )
        for p in list(PERIODS) + YEARS:
            if p in PERIODS:
                _, lo, hi = PERIODS[p]
            else:
                lo, hi = p + "-01-01", p + "-12-31"
            left = next(i for i, t in enumerate(rows) if t["day"] >= lo)
            right = next(i for i in reversed(range(len(rows))) if rows[i]["day"] <= hi)
            prev = rows[left - 1] if left else defaultdict(float, nav=1_000_000)
            old = base[left - 1] if left else defaultdict(float, nav=1_000_000)
            end = rows[right]
            ref = base[right]
            gap = end["equiv"] - ref["equiv"]
            result[k, p] = dict(
                design=k,
                period=p,
                first=rows[left]["day"],
                last=end["day"],
                kept=int(end["kept"] - prev["kept"]),
                open_qty=end["open_qty"],
                held=end["shares"],
                equiv=end["equiv"],
                baseline=ref["equiv"],
                gap=gap,
                change=int(gap - prev["equiv"] + old["equiv"]),
                cash=end["cash"],
                dividend=round(sum(t["dividend"] for t in rows[left : right + 1]), 2),
                total=end["nav"] / prev["nav"] - 1,
                base_return=ref["nav"] / old["nav"] - 1,
            )
        check(
            sum(result[k, y]["change"] for y in YEARS) == result[k, "all"]["gap"],
            "annual link",
        )
        for p in ("all", "pre", "old"):
            check(
                result[k, p]["equiv"] == stats[p, k, "through", "intraday"]["equiv"],
                "lookahead",
            )
    return result


def analyze(a, out):
    stats, paths, past, count = load_runs(a)
    series = {}
    cycles = []
    for k, h in product(POLICIES, METHODS):
        src = paths[k] / "all" / k
        halves = [stats["all", k, s, h] for s in ("half_t", "half_x")]
        tapes = [read_ledger(src / s / h) for s in ("half_t", "half_x")]
        stats["all", k, "split", h] = combine(*halves, *tapes)
        if h == "intraday":
            series[k] = read_ledger(src / "through" / h)
            rows = from_gz(src / "through" / h / "cycles.csv.gz")
            check(len(rows) == stats["all", k, "through", h]["sells"], "cycle count")
            cycles.extend(dict(design=k, **r) for r in rows)
    groups = defaultdict(list)
    for (w, k, s, h), r in stats.items():
        p = POLICIES[k]
        idle = "idle" + p.fund if p.active else k
        control, base = [stats[w, key, s, h] for key in (idle, "drip")]
        check(
            r["initial"] + r["div_buys"] + r["kept"] + r["open_qty"]
            == r["final_shares"]
            == r["equiv"] - r["extra"]
            and r["sells"] * 100 == r["kept"],
            "shares",
        )
        check(
            abs(r["cash"] + r["final_shares"] * r["close"] - r["end"]) < 1e-5, "wealth"
        )

        def prior(name, w=w, s=s, h=h):
            return (
                sum(past[w, name, z, h] for z in ("half_t", "half_x"))
                if s == "split"
                else past[w, name, s, h]
            )

        r.update(
            idle=idle,
            base_equiv=base["equiv"],
            idle_equiv=control["equiv"],
            vs_idle=r["equiv"] - control["equiv"],
            vs_drip=r["equiv"] - base["equiv"],
            vs_nav=round(r["end"] - base["end"], 2),
            vs_idle_nav=round(r["end"] - control["end"], 2),
            base_return=base["total"],
            sweep=prior("sweep"),
            sweep5=prior("sweep5"),
            rank=None,
        )
        if p.active and r["drawdown"] >= -0.30:
            groups[w, s, h].append(r)
    for g in groups.values():
        for i, r in enumerate(sorted(g, key=lambda t: -t["sharpe"]), 1):
            r["rank"] = i
    flags = {}
    for k in POLICIES:
        checks = {w: stats[w, k, "through", "intraday"] for w in PANELS}
        passes = {w: r["vs_drip"] > 0 and r["vs_nav"] > 0 for w, r in checks.items()}
        flags[k] = dict(
            design=k,
            passed=all(passes[w] for w in ("all", "pre", "post")),
            wins=sum(passes[w] for w in SUB),
        )
        print(
            k,
            checks["all"]["equiv"],
            checks["all"]["vs_idle"],
            *(checks[w]["vs_drip"] for w in ("all", "pre", "post", *SUB)),
            flags[k]["wins"],
            flush=True,
        )
    annual = periods(series, stats)
    write(
        out / "summary.csv",
        [
            dict(window=w, design=k, scenario=s, method=h, **r)
            for (w, k, s, h), r in stats.items()
        ],
    )
    write(out / "timeline.csv", annual.values())
    write(out / "tests.csv", flags.values())
    write(out / "cycles.csv", cycles)
    return stats, annual, cycles, series, flags, count
