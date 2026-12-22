"""Validate archived ledgers, join the independent panels, compute paired results."""

import csv
import gzip
import json
from itertools import product
from statistics import median
from studies.manage import digest

W = {"all": "全期", "pre": "2017–22", "post": "2023 起"}
S = {"through": "穿一分", "half": "各半", "touch": "触价"}
H = {"intraday": "盘中", "auction": "竞价基础", "guard02": "竞价 +2%"}
YEARS = tuple(str(y) for y in range(2017, 2027))
CHECKS = ("cash", "drip", "idle", "delay")


def verify(flag, why):
    if not flag:
        raise ValueError(why)


def read(file):
    with (gzip.open if file.suffix == ".gz" else open)(
        file, "rt", encoding="utf-8-sig"
    ) as f:
        return list(csv.DictReader(f))


def write(file, rows):
    with file.open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)


def validate(base, root):
    pins = json.loads((root / "source" / "grid_pins.json").read_text())
    for name, h in pins.items():
        folder = base / name
        sums = folder / "SHA256SUMS"
        verify(digest(sums) == h, name)
        for line in sums.read_text().splitlines():
            key, file = line.split("  ", 1)
            verify(digest(folder / file) == key, file)
    return [base / name for name in pins]


def payout_events(folder):
    keys = ("drip", "divtime", "divgrid", "delay")
    books = {
        k: read(folder / "all" / k / "through" / "intraday" / "daily.csv.gz")
        for k in keys
    }
    fills = {
        k: read(folder / "all" / k / "through" / "intraday" / "fills.csv.gz")
        for k in keys
    }
    dates = [r["day"] for r in books["drip"]]
    events = []
    for i, r in enumerate(books["drip"]):
        if float(r["dividend"]) <= 0:
            continue
        end = dates[i + 4]
        out = dict(day=r["day"], end=end)
        for k in keys:
            t = books[k]
            daily = t[i : i + 5]
            fs = [f for f in fills[k] if r["day"] <= f["day"] <= end]
            bought = sum(int(f["shares"]) for f in fs)
            verify(
                bought == int(float(t[i + 4]["shares"]) - float(t[i - 1]["shares"]))
                and bought > 0,
                k,
            )
            paid = (
                float(t[i - 1]["cash"])
                + float(t[i]["dividend"])
                - float(t[i + 4]["cash"])
            )
            out[k + "_cost"] = paid / bought
            out[k + "_n"] = bought
            out[k + "_fills"] = len(fs)
            out[k + "_r"] = float(daily[-1]["nav"]) / float(t[i - 1]["nav"]) - 1
            out[k + "_excess"] = out[k + "_r"] - out["drip_r"]
            out[k + "_end_shares"] = int(float(t[i + 4]["shares"]))
        events.append(out)
    verify(len(events) == 13, "corporate actions")
    return events


def periods(primary, extra, methods):
    p = {}
    for folder in (primary, extra):
        for r in read(folder / "periods.csv"):
            key = r["scenario"], r["design"], r["span"], r["period"]
            val = float(r["total"])
            if key in p:
                verify(abs(val - p[key]) < 1e-12, "annual baseline")
            p[key] = val
    profile = {}
    rows = []
    for s, k in product(S, methods):
        roll = []
        for (a, b, span, t), v in p.items():
            if (a, b) != (s, k):
                continue
            bh = p[s, "drip", span, t]
            rows.append(
                dict(
                    scenario=s,
                    design=k,
                    span=span,
                    period=t,
                    total=v,
                    drip=bh,
                    diff=v - bh,
                )
            )
            if span == "rolling36":
                roll.append(v - bh)
        verify(len(roll) == 83, (s, k, len(roll)))
        profile[s, k] = dict(
            wins36=sum(x > 1e-10 for x in roll), n36=len(roll), med36=median(roll)
        )
    return rows, profile


def consolidate(primary, extra, root):
    methods = {r["design"]: r for r in read(extra / "methods.csv")}
    verify(len(methods) == 39, "policies")
    checks = []
    acc = {}
    for folder in (primary, extra):
        checks.extend(read(folder / "checks.csv"))
        for r in read(folder / "accounts.csv"):
            w, k, s, h = (r[x] for x in ("window", "design", "scenario", "method"))
            key = w, s, h, k
            fields = "total drawdown sharpe end days equiv core reinvested net_shares holding execution fees dividend fills orders unfilled partial reduced blocked rejected ambiguity trades turnover saved closed open_slots exposure shares cash longest".split()
            row = {a: float(r[a]) for a in fields}
            if key in acc:
                verify(row == acc[key], ("control", key))
            acc[key] = row
    verify(
        len(checks) == 1224 + 1494 and all(float(r["error"]) < 1e-4 for r in checks),
        "book identity",
    )
    verify(len(acc) == 39 * (27 + 30), "coverage")
    per, prof = periods(primary, extra, methods)
    events = payout_events(primary)
    records = []
    paired = []
    for w in list(W) + list(YEARS):
        for s in S if w in W else ("through",):
            for h in H:
                active = []
                for k in methods:
                    a = acc[w, s, h, k]
                    base = methods[k]["control"]
                    a.update(
                        window=w, scenario=s, method=h, design=k, base=base, rank=None
                    )
                    for name, other in (("drip", "drip"), ("base", base)):
                        ref = acc[w, s, h, other]
                        a["net_" + name] = round(a["end"] - ref["end"], 2)
                        a["eq_" + name] = int(a["equiv"] - ref["equiv"])
                    verify(
                        abs(
                            a["end"]
                            - 1e6
                            - a["holding"]
                            - a["execution"]
                            - a["dividend"]
                            + a["fees"]
                        )
                        < 1e-4,
                        k,
                    )
                    a.update(
                        prof[s, k]
                        if w == "all" and h == "intraday"
                        else dict(wins36=None, n36=None, med36=None)
                    )
                    if a["drawdown"] >= -0.3 and k not in CHECKS:
                        active.append(a)
                    records.append(a)
                for a in active:
                    a["rank"] = 1 + sum(
                        b["sharpe"] > a["sharpe"] + 1e-12 for b in active
                    )
            for k in methods:
                a, b = (acc[w, s, h, k] for h in ("auction", "guard02"))
                paired.append(
                    dict(
                        window=w,
                        scenario=s,
                        design=k,
                        auction=a["total"],
                        guard02=b["total"],
                        vsA=a["net_drip"],
                        vsG=b["net_drip"],
                        both=min(a["drawdown"], b["drawdown"]) >= -0.3,
                        low_sharpe=min(a["sharpe"], b["sharpe"]),
                        worst=min(a["drawdown"], b["drawdown"]),
                        rankA=a["rank"],
                        rankG=b["rank"],
                        changed=a["rank"] != b["rank"],
                        delta=b["total"] - a["total"],
                    )
                )
    summary = []
    for k in methods:
        data = [acc[w, "through", "intraday", k] for w in YEARS]
        same = [acc[w, "through", "intraday", k] for w in W]
        summary.append(
            dict(
                design=k,
                year_wins=sum(t["net_drip"] > 0 for t in data),
                ties=sum(t["net_drip"] == 0 for t in data),
                year_base_wins=sum(t["net_base"] > 0 for t in data),
                median_year=median(t["net_drip"] for t in data),
                worst_year=min(t["net_drip"] for t in data),
                best_year=max(t["net_drip"] for t in data),
                cash_and_shares=all(
                    t["net_drip"] > 0 and t["eq_drip"] > 0 for t in same
                ),
                active_base=all(t["net_base"] > 0 for t in same),
                both_opens=all(
                    acc[w, "through", m, k]["net_drip"] > 0
                    for w in W
                    for m in ("auction", "guard02")
                ),
            )
        )
    for file, items in (
        ("comparison", records),
        ("open_pairs", paired),
        ("periods", per),
        ("cold_starts", summary),
        ("payouts", events),
        ("methods", list(methods.values())),
    ):
        write(root / (file + ".csv"), items)
    print(
        "Validated",
        len(checks),
        "ledgers",
        len(records),
        "panels",
        len(paired),
        "pairs",
    )
    return methods, acc, summary, per, events, paired
