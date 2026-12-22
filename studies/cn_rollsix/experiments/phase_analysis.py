"""Reconcile period returns and separate share price, cash payouts and trading costs."""

import json
from bisect import bisect_left, bisect_right
from collections import defaultdict
from itertools import product
from pathlib import Path

import numpy as np

from studies.manage import digest, verify
from .report import metrics, METHODS, write
from .export import read
from .phase_replay import PERIODS, CASES, POLICIES, DATA_HASH
from ..validation.audit import check, FEES

CASH0 = 1_000_000
CUTS = {k: (v[1], v[2]) for k, v in PERIODS.items()} | {
    "thru23": ("2017-01-03", "2023-12-31"),
    **{str(y): (str(y) + "-01-01", str(y) + "-12-31") for y in range(2017, 2027)},
}
LEGS = ("core", "grid")
FACTORS = ("mark", "execution", "dividend", "fees", "profit")


def verify_run(src, expected):
    manifest = src / "SHA256SUMS"
    check(
        digest(manifest) == expected
        and json.loads((src / "run.json").read_bytes())["references"]
        == verify("cn_rollsix"),
        "pinned input",
    )
    for line in manifest.read_text().splitlines():
        sha, rel = line.split("  ", 1)
        f = src / rel
        check(not f.is_symlink() and digest(f) == sha, rel)
    check(digest(src / "quality.csv") == DATA_HASH, "data")
    for name in ("experiments/phase_replay.py", "strategies/phase.py", "phase_plan.md"):
        check(
            digest(src / "source" / name) == digest(Path(__file__).parents[1] / name),
            name,
        )
    records = read(src / "summary.csv")
    checks = read(src / "checks.csv")
    check(
        len(records)
        == len(checks)
        == len(PERIODS) * len(CASES) * len(POLICIES) * len(METHODS),
        "scenario coverage",
    )
    check(
        all(
            float(x["min_cash"]) >= 0 and float(x["max_nav_error"]) < 1e-4
            for x in checks
        ),
        "audit",
    )
    check(sum(bool(x["regression"]) for x in checks) == 87, "regression")
    check(len(read(src / "paired.csv")) * 3 == len(records), "pairs")
    return {(r["window"], r["scenario"], r["method"], r["design"]): r for r in records}


def ledger(folder, divs):
    trades = defaultdict(list)
    for f in read(folder / "fills.csv"):
        trades[f["day"]].append(f)
    rows = read(folder / "daily.csv")
    days = [r["day"] for r in rows]
    nav = np.array([CASH0] + [float(r["nav"]) for r in rows])
    values = np.array([float(r["shares"]) * float(r["close"]) for r in rows])
    flows = np.zeros((len(rows), 2, 5))
    shares = [0, 0]
    prev = 0
    for i, row in enumerate(rows):
        day = row["day"]
        close = float(row["close"])
        for j, qty in enumerate(shares):
            flows[i, j, 0] = qty * (close - prev)
            flows[i, j, 2] = round(qty * divs[day], 2)
        for f in trades[day]:
            j = int(f["leg"] != "core")
            delta = int(f["shares"]) * (1 if f["side"] == "BUY" else -1)
            shares[j] += delta
            flows[i, j, 1] += delta * (close - float(f["price"]))
            flows[i, j, 3] += sum(float(f[k]) for k in FEES)
        check(
            sum(shares) == float(row["shares"])
            and abs(flows[i, :, 2].sum() - float(row["dividend"])) < 1e-5,
            day,
        )
        prev = close
    flows[:, :, 4] = flows[:, :, :3].sum(axis=2) - flows[:, :, 3]
    check(np.max(np.abs(np.diff(nav) - flows[:, :, 4].sum(axis=1))) < 1e-4, "daily P&L")
    return days, nav, values, flows


def match_cash(base_nav, stock, target):
    # Solve E[p*market / (1-p + p*equity)] = observed mean exposure.
    eq = base_nav[1:] / base_nav[0]
    mv = stock / base_nav[0]
    if target > np.mean(mv / eq) + 1e-10:
        return None, None
    low, high = 0.0, 1.0
    for _ in range(35):
        p = (low + high) / 2
        if np.mean(p * mv / (1 + p * (eq - 1))) < target:
            low = p
        else:
            high = p
    check(abs(np.mean(p * mv / (1 + p * (eq - 1))) - target) < 1e-8, "cash benchmark")
    return p, p * (eq[-1] - 1)


def segment(account, benchmark, start, end):
    days, nav, mv, flows = account
    ref, market = benchmark[1:3]
    left, right = bisect_left(days, start), bisect_right(days, end)
    a = nav[left : right + 1]
    b = ref[left : right + 1]
    perf = metrics(a)
    weight = np.mean(mv[left:right] / a[1:])
    p, comparable = match_cash(b, market[left:right], weight)
    attrib = flows[left:right].sum(axis=0)
    check(abs(attrib[:, 4].sum() - (a[-1] - a[0])) < 0.0001, "attribution")
    return dict(
        first=days[left],
        last=days[right - 1],
        start=a[0],
        profit=a[-1] - a[0],
        **perf,
        exposure=weight,
        benchmark=b[-1] / b[0] - 1,
        excess=perf["total"] - (b[-1] / b[0] - 1),
        mix_weight=p,
        matched=comparable,
        vs_matched=None if p is None else perf["total"] - comparable,
        **{
            leg + "_" + f: round(attrib[j, i], 6)
            for j, leg in enumerate(LEGS)
            for i, f in enumerate(FACTORS)
        },
    )


def rolling(account, baseline):
    days, nav = account[:2]
    ref = baseline[1]
    starts = [i for i, d in enumerate(days) if not i or d[:7] != days[i - 1][:7]]
    check(len(starts) == 120, "calendar")
    for i, j in zip(starts, starts[36:], strict=False):
        phase = (
            "pre" if days[j - 1] < "2023" else "post" if days[i] >= "2023" else "cross"
        )
        strategy = nav[j] / nav[i] - 1
        passive = ref[j] / ref[i] - 1
        yield dict(
            first=days[i],
            last=days[j - 1],
            phase=phase,
            total=strategy,
            benchmark=passive,
            excess=strategy - passive,
        )


def analyze(src, signature, out):
    records = verify_run(src, signature)
    divs = {r["day"]: float(r["dividend"]) for r in read(src / "quality.csv")}
    segments = {}
    roll = []
    for w, s, h in product(PERIODS, CASES, METHODS):
        for k in POLICIES:
            result = records[w, s, h, k]
            account = ledger(src / w / k / s / h, divs)
            if k == "hold":
                base = account
                check(result["sells"] == "0" and result["buys"] == "1", "passive")
            check(
                account[0] == base[0]
                and abs(account[1][-1] - float(result["end"])) < 1e-4,
                "alignment",
            )
            labels = dict(scenario=s, method=h, design=k)
            cuts = CUTS if w == "all" else {w: PERIODS[w][1:]}
            style = "carry" if w == "all" else "reset"
            for period, (a, b) in cuts.items():
                r = segment(account, base, a, b)
                segments[style, period, s, h, k] = dict(
                    style=style, period=period, **labels, **r
                )
                if w == period:
                    check(
                        abs(r["total"] - float(result["total"])) < 1e-9
                        and abs(r["core_fees"] + r["grid_fees"] - float(result["fees"]))
                        < 1e-4,
                        "full account",
                    )
            if w == "all":
                roll.extend(labels | r for r in rolling(account, base))

                def item(p, s=s, h=h, k=k):
                    return segments["carry", p, s, h, k]

                for parts in [
                    ("pre", "post"),
                    ("thru23", "post24"),
                    ("old", "mid", "recent", "new"),
                    tuple(map(str, range(2017, 2027))),
                ]:
                    check(
                        abs(
                            sum(item(p)["profit"] for p in parts)
                            - item("all")["profit"]
                        )
                        < 1e-4,
                        "PnL slices",
                    )
                    check(
                        abs(
                            np.prod([1 + item(p)["total"] for p in parts])
                            - 1
                            - item("all")["total"]
                        )
                        < 1e-9,
                        "link",
                    )
            elif w in ("old", "pre"):
                r = segments["carry", w, s, h, k]
                check(abs(r["end"] - account[1][-1]) < 1e-4, "lookahead")
    for key, r in segments.items():
        prev = segments[key[:-1] + ("blend",)]
        r["vs_blend"] = r["total"] - prev["total"]
        r["dd_delta"] = r["drawdown"] - prev["drawdown"]
        r["fee"] = round(r["core_fees"] + r["grid_fees"], 2)
        r["dividend"] = round(r["core_dividend"] + r["grid_dividend"], 2)
        r["capital_gain"] = round(r["profit"] + r["fee"] - r["dividend"], 2)
        if r["style"] == "carry":
            r["contribution"] = (
                r["profit"] / segments[("carry", "all") + key[2:]]["profit"]
            )
        else:
            r["contribution"] = None
    check(
        len(segments)
        == (len(CUTS) + len(PERIODS) - 1) * len(CASES) * len(METHODS) * len(POLICIES),
        "segment count",
    )
    check(len(roll) == 84 * len(CASES) * len(METHODS) * len(POLICIES), "rolling count")
    groups = defaultdict(list)
    for r in roll:
        for phase in (r["phase"], "all"):
            groups[r["scenario"], r["method"], r["design"], phase].append(r["excess"])
    wins = []
    for (s, h, k, phase), g in groups.items():
        wins.append(
            dict(
                scenario=s,
                method=h,
                design=k,
                phase=phase,
                n=len(g),
                wins=sum(x > 1e-10 for x in g),
                median=np.median(g),
                worst=min(g),
                best=max(g),
            )
        )
    write(out / "segments.csv", segments.values())
    write(out / "rolling.csv", roll)
    write(out / "win_counts.csv", wins)
    return records, segments, roll, wins
