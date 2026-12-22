"""Join frozen share ledgers, attribute actual balances, and compare resets with carry."""

from collections import defaultdict
from itertools import product
import json

import numpy as np
from studies.manage import digest, verify
from .export import read, METHODS
from .report import metrics, write
from ..validation.audit import check

CASES = {
    "through": "穿价一分",
    "fine": "5 分钟穿价",
    "touch": "触价",
    "half_t": "50 万触价",
    "half_x": "50 万穿价",
    "split": "各半分账",
}
PANELS = {
    "all": "全期",
    "pre": "2017–22",
    "post": "2023 年起",
    "post24": "2024 年起",
    "old": "2017–19",
    "mid": "2020–22",
    "recent": "2023–25",
    "new": "2026 至 12.16",
    "early": "2020.03–22",
}
YEARS = [str(n) for n in range(2017, 2027)]
DATES = {
    "all": ("2017", "2026"),
    "pre": ("2017", "2022"),
    "post": ("2023", "2026"),
    "post24": ("2024", "2026"),
    "old": ("2017", "2019"),
    "mid": ("2020", "2022"),
    "recent": ("2023", "2025"),
    "new": ("2026", "2026"),
} | {y: (y, y) for y in YEARS}
NOCOMPETE = {"drip", "control", "cash"}
COUNTS = "initial payout cycle out held buyable equiv".split()
FUNDS = "cash nav earmarked dividend".split()
INTS = (
    COUNTS
    + " cycles positive negative deadline away buys sells unfilled partial cash_reduced guard_rejected capital days".split()
)
MEASURES = (
    "cash earmarked close total drawdown sharpe end dividend fees exposure".split()
)


def gather(a):
    pins = json.loads((a.root / "source" / "share_pin.json").read_bytes())
    refs = verify("cn_rollsix")
    titles = {}
    loc = {}
    rows = {}
    count = 0
    for n, sig in pins.items():
        src = a.base / n
        mf = src / "SHA256SUMS"
        check(
            digest(mf) == sig
            and json.loads((src / "run.json").read_bytes())["references"] == refs,
            n,
        )
        for line in mf.read_text().splitlines():
            sha, p = line.split("  ", 1)
            file = src / p
            check(not file.is_symlink() and digest(file) == sha, p)
        plan = json.loads((src / "plan.json").read_bytes())
        checks = read(src / "checks.csv")
        check(
            len(checks) == 3 * len(plan["jobs"])
            and sum(x["regression"] == "True" for x in checks) == 27
            and all(
                float(x["max_nav_error"]) < 0.0001 and float(x["min_cash"]) >= 0
                for x in checks
            ),
            n,
        )
        check(len(read(src / "paired.csv")) * 3 == len(checks), "pair")
        count += len(checks)
        for k, p in plan["settings"].items():
            titles[k] = p["title"]
            loc.setdefault(k, src)
        entries = read(src / "summary.csv")
        check(len(entries) == len(checks), "summary count")
        for line in entries:
            r = {f: int(float(line[f])) for f in INTS} | {
                f: float(line[f]) for f in MEASURES
            }
            key = tuple(line[f] for f in ("window", "design", "scenario", "method"))
            if key in rows:
                check(key[1] == "drip" and rows[key] == r, "duplicate benchmark")
            else:
                rows[key] = r
    check(len(titles) == 22 and len(rows) == 22 * 13 * 3 and count == 897, "coverage")
    for k in titles:
        for w in PANELS:
            for h in METHODS:
                key = w, k, "through", h
                check(key in rows, str(key))
                if w == "all":
                    for s in CASES:
                        if s != "split":
                            check((w, k, s, h) in rows, "full")
    return titles, loc, rows, count


def typed(path):
    return [
        dict(day=r["day"], close=float(r["close"]))
        | {f: int(r[f]) for f in COUNTS}
        | {f: float(r[f]) for f in FUNDS}
        for r in read(path)
    ]


def sum_ledgers(x, y):
    result = []
    for a, b in zip(x, y, strict=True):
        check(a["day"] == b["day"] and a["close"] == b["close"], "split dates")
        result.append(
            dict(day=a["day"], close=a["close"])
            | {f: round(a[f] + b[f], 6) for f in COUNTS + FUNDS}
        )
    return result


def combine(a, b, ledger):
    r = {f: a[f] + b[f] for f in INTS + ["cash", "earmarked", "fees", "dividend"]}
    r.update(metrics([1e6] + [x["nav"] for x in ledger]))
    r.update(
        close=ledger[-1]["close"],
        away=sum(x["out"] > 0 for x in ledger),
        exposure=np.mean([x["held"] * x["close"] / x["nav"] for x in ledger]),
    )
    return r


def timeline(rows, base, k):
    for p, (lo, hi) in DATES.items():
        left = next(i for i, d in enumerate(rows) if d["day"][:4] >= lo)
        end = next(i for i in reversed(range(len(rows))) if rows[i]["day"][:4] <= hi)
        prev = rows[left - 1] if left else defaultdict(int, nav=1e6)
        last = rows[end]
        anchor = base[left - 1] if left else defaultdict(int, nav=1e6)
        b = base[end]
        block = rows[left : end + 1]
        delta = {f: last[f] - prev[f] for f in COUNTS}
        check(
            delta["initial"] + delta["payout"] + delta["cycle"] - delta["out"]
            == delta["held"],
            "bridge",
        )
        change = delta["equiv"] - (b["equiv"] - anchor["equiv"])
        yield dict(
            design=k,
            period=p,
            first=block[0]["day"],
            last=last["day"],
            begin_held=prev["held"],
            initial=delta["initial"],
            payout=delta["payout"],
            cycle=delta["cycle"],
            missing_change=delta["out"],
            end_held=last["held"],
            cash=last["cash"],
            end_equiv=last["equiv"],
            base_equiv=b["equiv"],
            gap=last["equiv"] - b["equiv"],
            gap_change=change,
            dividend=round(sum(t["dividend"] for t in block), 2),
            total=last["nav"] / prev["nav"] - 1,
            base_total=b["nav"] / anchor["nav"] - 1,
            drawdown=metrics([prev["nav"]] + [x["nav"] for x in block])["drawdown"],
        )


def build(a, out):
    titles, loc, stats, count = gather(a)
    series = {}
    carry = {}
    cycles = []
    for k, h in product(titles, METHODS):
        path = loc[k] / "all" / k
        x, y = [typed(path / s / h / "inventory.csv") for s in ("half_t", "half_x")]
        stats["all", k, "split", h] = combine(
            stats["all", k, "half_t", h],
            stats["all", k, "half_x", h],
            sum_ledgers(x, y),
        )
        if h == "intraday":
            seq = typed(path / "through" / h / "inventory.csv")
            series[k] = seq
            check(len(seq) == 2417, "length")
            last = seq[-1]
            check(
                all(last[f] == stats["all", k, "through", h][f] for f in COUNTS), "end"
            )
            for r in timeline(
                seq,
                series["drip"]
                if "drip" in series
                else typed(
                    loc["drip"] / "all" / "drip" / "through" / h / "inventory.csv"
                ),
                k,
            ):
                carry[k, r["period"]] = r
            check(
                sum(carry[k, y]["gap_change"] for y in YEARS) == carry[k, "all"]["gap"],
                "annual attribution",
            )
            cycles.extend(
                dict(design=k, **r) for r in read(path / "through" / h / "cycles.csv")
            )
    groups = defaultdict(list)
    for (w, k, s, h), r in stats.items():
        b = stats[w, "drip", s, h]
        alt = "sweep" if k in ("wick_cash", "sweep5") else "drip"
        r.update(
            extra_actual=r["held"] - b["held"],
            extra_equiv=r["equiv"] - b["equiv"],
            extra_nav=r["end"] - b["end"],
            extra_ret=r["total"] - b["total"],
            control=alt,
            extra_control=r["equiv"] - stats[w, alt, s, h]["equiv"],
            rank=None,
        )
        check(
            r["initial"] + r["payout"] + r["cycle"] - r["out"] == r["held"]
            and r["held"] + r["buyable"] == r["equiv"],
            "final quantity",
        )
        check(abs(r["held"] * r["close"] + r["cash"] - r["end"]) < 1e-5, "final NAV")
        if k not in NOCOMPETE and r["drawdown"] >= -0.30:
            groups[w, s, h].append(r)
    for g in groups.values():
        for i, row in enumerate(sorted(g, key=lambda r: -r["sharpe"]), 1):
            row["rank"] = i
    tests = []
    for k in titles:

        def better(w, k=k):
            r = stats[w, k, "through", "intraday"]
            return r["extra_equiv"] > 0 and r["extra_nav"] > 0

        tests.append(
            dict(
                design=k,
                passed=all(better(w) for w in ("pre", "post", "all")),
                wins=sum(better(w) for w in ("old", "mid", "recent", "new")),
            )
        )
    write(
        out / "results.csv",
        [
            dict(window=w, design=k, scenario=s, method=h, **r)
            for (w, k, s, h), r in stats.items()
        ],
    )
    write(out / "carry.csv", carry.values())
    write(out / "criteria.csv", tests)
    write(out / "cycles.csv", cycles)
    for t in tests:
        k = t["design"]
        r = stats["all", k, "through", "intraday"]
        print(
            k,
            r["held"],
            r["equiv"],
            round(r["end"], 2),
            t["passed"],
            t["wins"],
            *(stats[w, k, "through", "intraday"]["extra_equiv"] for w in PANELS),
            flush=True,
        )
    return titles, stats, carry, cycles, series, tests, count


def payout_orders(a, out, series):
    ids = list(json.loads((a.root / "source" / "share_pin.json").read_bytes()))
    path = a.base / ids[1] / "all"
    days = [t["day"] for t in series["drip"]]
    payouts = [t["day"] for t in series["drip"] if t["dividend"] > 0]
    details = {}
    for k in ("sweep", "sweep5"):
        fills = read(path / k / "through" / "intraday" / "fills.csv")
        positions = {f["leg"]: i for i, f in enumerate(fills)}
        for d in payouts:
            i = positions["div" + d]
            f = fills[i]
            b = (
                fills[i + 1]
                if i + 1 < len(fills) and fills[i + 1]["leg"].startswith("divExtra")
                else None
            )
            age = days.index(f["day"]) - days.index(d)
            check(age >= 0 and (k != "sweep" or age == 0), "delivery")
            check(
                b is None or days.index(b["day"]) == days.index(f["day"]) + 1,
                "cash retry",
            )
            details[k, d] = dict(
                price=float(f["price"]),
                qty=int(f["shares"]),
                buy=f["day"],
                age=age,
                extra=int(b["shares"]) if b else 0,
                amount=series[k][days.index(d)]["dividend"],
            )
    result = []
    for d in payouts:
        x, y = details["sweep", d], details["sweep5", d]
        j = days.index(y["buy"]) + 1
        delta = series["sweep5"][j]["equiv"] - series["sweep"][j]["equiv"]
        result.append(
            dict(
                day=d,
                now_price=x["price"],
                wait_price=y["price"],
                buy=y["buy"],
                wait=y["age"],
                saved=round(x["price"] - y["price"], 2),
                now_div=x["amount"],
                wait_div=y["amount"],
                now_qty=x["qty"],
                wait_qty=y["qty"],
                now_extra=x["extra"],
                wait_extra=y["extra"],
                comparison_day=days[j],
                gap=delta,
            )
        )
    check(len(result) == 13, "dividends")
    write(out / "payout_orders.csv", result)
    return result
