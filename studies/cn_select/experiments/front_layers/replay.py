"""Private replay of the frozen Turtle with layer stops. E is always pre-open."""

import sys
from math import floor
from decimal import Decimal, ROUND_HALF_UP
from collections import defaultdict
import numpy as np
from settings import (
    ROOT,
    OUT,
    SRC,
    read,
    write,
    days,
    si,
    sched,
    acts,
    ends,
    settle,
    subscribe,
    plan,
    sha,
)

assert sha(ROOT / "prices.npz") == (ROOT / "prices.sha256").read_text()
bars = np.load(ROOT / "prices.npz")["bars"]


def cents(q, x):
    return float((q * Decimal(x)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP))


def lot(x):
    return 100 * floor(x / 100)


def split(extra, layers):
    old = sum(r[0] for r in layers.values())
    out = {j: divmod(extra * r[0], old) for j, r in layers.items()}
    left = extra - sum(q for q, m in out.values())
    for i, j in enumerate(sorted(out, key=lambda j: (-out[j][1], j))):
        layers[j][0] += out[j][0] + int(i < left)


def run(key, scheme, exclude=""):
    legacy = scheme == "F016"
    weights = plan["weights"]["E" if legacy else scheme[1]]
    limits = [(c / 100, 0.005 if legacy else 0.01 * c / 20) for c in weights]
    gated = "_" in scheme
    if gated:
        from market import test
    layerstop = scheme[0] == "L"
    nav = cash = 1e7
    delayed = defaultdict(float)
    prepaid = {}
    book = {}
    pending = {}
    queue = {}
    exits = {}
    dead = set()
    ledger = []
    sales = []
    history = []
    trades = []
    actions = []

    def conclude(s, d, reason, unrealized=0.0):
        p = book.pop(s)
        trades.append(
            dict(
                symbol=s,
                entry=p["entry"],
                exit=d,
                reason=reason,
                first_signal=p["signal"],
                layers=p["level"],
                reductions=p["cuts"],
                peak=p["peak"],
                day50=p["hit"],
                first_amount=p["head"],
                amount=p["amount"],
                income=p["income"],
                proceeds=p["proceeds"],
                mark=unrealized,
                pnl=p["proceeds"] + unrealized + p["income"] - p["paid"],
            )
        )

    for ix, d in enumerate(days):
        tape = bars[ix]

        def bar(s, tape=tape):
            return tape[si[s]].tolist()

        if d in sched[key]:
            pool = sched[key][d]
            pending = {s: v for s, v in pending.items() if s in pool}
        dead.update(ends[d])
        for s in ends[d]:
            pending.pop(s, None)
        for t in sorted(list(delayed)):
            if t <= d:
                cash += delayed.pop(t)
        for s, a in subscribe[d].items():
            if s not in book:
                continue
            q = int(book[s]["shares"] * Decimal(a["rights"]))
            amt = cents(q, a["price"])
            if q and amt <= cash:
                cash -= amt
                prepaid[s] = q, amt
        for s in sorted(set(pending) | set(book)):
            a = acts[s].get(d)
            if not a:
                continue
            m = float(a["multiplier"])
            if s in pending:
                pending[s]["n"] *= m
            if s not in book:
                continue
            p = book[s]
            p["blocked"] = True
            p["mark"] = round(p["mark"] * m, 10)
            p["base"] *= m
            for z in p["lots"].values():
                z[1] = round(z[1] * m, 10)
            amount = cents(p["shares"], a["cash"])
            if a["payment"] > d:
                delayed[a["payment"]] += amount
            else:
                cash += amount
            p["income"] += amount
            n, pre = prepaid.pop(s, (0, 0.0))
            p["paid"] += pre
            extra = n + int(
                p["shares"] * (Decimal(a["bonus"]) + Decimal(a["transfer"]))
            )
            if extra:
                split(extra, p["lots"])
                p["shares"] += extra
                p["lock"] = max(p["lock"], a["listing"])
            actions.append(
                dict(
                    date=d,
                    symbol=s,
                    entry=p["entry"],
                    extra=extra,
                    dividend=amount,
                    rights_cost=pre,
                    shares=p["shares"],
                    by_layer=",".join(
                        str(j) + "=" + str(z[0]) for j, z in p["lots"].items()
                    ),
                )
            )
        for s, px in settle[d].items():
            if s in book:
                value = book[s]["shares"] * px
                cash += value
                book[s]["proceeds"] += value
                conclude(s, d, "terminal")
                exits.pop(s, None)
        for s in sorted(exits):
            p = book[s]
            op = bar(s)[0]
            if not op or d < p["lock"] or s in dead:
                continue
            sig, why, ids = exits.pop(s)
            qty = sum(p["lots"].pop(j)[0] for j in ids)
            price = op * 0.9995
            net = price * qty * (1 - 0.0005)
            cash += net
            p["proceeds"] += net
            p["shares"] -= qty
            sales.append(
                dict(
                    date=d,
                    symbol=s,
                    entry=p["entry"],
                    signal=sig,
                    reason=why,
                    layers=",".join(map(str, ids)),
                    shares=qty,
                    price=price,
                    net=net,
                    remaining=p["shares"],
                )
            )
            if p["shares"]:
                assert layerstop and 1 in p["lots"]
                p["blocked"] = True
                p["cuts"] += 1
            else:
                conclude(s, d, why)
        after_sales = cash
        for initial, tickets in ((True, pending), (False, queue)):
            for s in sorted(tickets):
                op = bar(s)[0]
                if initial and not op:
                    continue
                a = tickets.pop(s)
                price = op * 1.0005
                meta = {}
                reject = ""
                if initial:
                    j = 1
                    unit, anchor = a["n"], a["anchor"]
                    if gated:
                        meta = test(d, s, book)
                        issues = []
                        if "I" in scheme and meta["industry_flag"]:
                            issues.append("industry")
                        if "R" in scheme and meta["corr_flag"]:
                            issues.append("correlation")
                        reject = "+".join(issues)
                else:
                    p = book[s]
                    j = p["level"] + 1
                    unit, anchor = p["n"], p["anchor"]
                    if p["blocked"]:
                        reject = "ex"
                    elif s not in pool:
                        reject = "left_pool"
                    elif not op:
                        reject = "no_quote"
                    elif price < p["last"]:
                        reject = "below_last"
                c, r = limits[j - 1]
                e = nav if legacy else min(anchor, nav)
                sigcap = lot(anchor * limits[0][1] / (2 * unit))
                rc = lot(e * r / (2 * unit))
                fc = lot(e * c / price) if price else 0
                cc = lot(cash / (price * 1.0005)) if price else 0
                req = min(rc, fc, sigcap if initial else rc)
                qty = 0 if reject else min(req, cc)
                cause = reject or (
                    "below_lot"
                    if req == 0
                    else "cash"
                    if not qty
                    else "partial"
                    if qty < req
                    else "full"
                )
                before = cash
                if qty:
                    cost = price * qty
                    cash = max(0.0, cash - cost - cost * 0.0005)
                    if initial:
                        assert s not in book
                        p = book[s] = dict(
                            entry=d,
                            signal=a["signal"],
                            head=cost,
                            amount=0.0,
                            income=0.0,
                            paid=0.0,
                            proceeds=0.0,
                            lots={},
                            shares=0,
                            mark=price,
                            base=price,
                            level=0,
                            anchor=anchor,
                            n=unit,
                            blocked=False,
                            lock="",
                            cuts=0,
                            hit="",
                            peak=-1e9,
                        )
                    assert p["level"] + 1 == j and not p["blocked"]
                    stop = max(0.0, price - 2 * unit)
                    if not layerstop and p["lots"]:
                        stop = max(stop, p["lots"][1][1])
                        for z in p["lots"].values():
                            z[1] = stop
                    p["lots"][j] = [qty, stop]
                    p["level"] = j
                    p["last"] = price
                    p["shares"] += qty
                    p["paid"] += cost * 1.0005
                    p["amount"] += cost
                ledger.append(
                    dict(
                        date=d,
                        symbol=s,
                        layer=j,
                        shares=qty,
                        entry=d if initial else p["entry"],
                        signal=a["signal"],
                        status=cause,
                        price=price,
                        stop=stop if qty else "",
                        N=unit,
                        signal_equity=anchor,
                        previous_equity=nav,
                        E=e,
                        c=c,
                        r=r,
                        risk_cap=rc,
                        fund_cap=fc,
                        signal_cap=sigcap if initial else "",
                        cash_cap=cc,
                        after_sales=after_sales,
                        before=before,
                        after=cash,
                        snapshot=meta.get("snap", ""),
                        industry=meta.get("industry", ""),
                        peers=meta.get("matching", ""),
                        rho=meta.get("max_corr", ""),
                        peer=meta.get("peer", ""),
                        pairs=meta.get("observations", ""),
                    )
                )
        for s, p in book.items():
            close = bar(s)[1]
            if not close or s in dead:
                continue
            p["mark"] = close
            p["peak"] = max(p["peak"], close / p["base"] - 1)
            if not p["hit"] and p["peak"] >= 0.5 - 1e-11:
                p["hit"] = d
        mv = [p["shares"] * p["mark"] for p in book.values()]
        gross = sum(mv)
        recv = sum(delayed.values()) + sum(t[1] for t in prepaid.values())
        nav = cash + gross + recv
        assert nav > 0 and cash >= 0
        history.append(
            dict(
                date=d,
                cash=cash,
                market=gross,
                recv=recv,
                equity=nav,
                count=len(book),
                effective=gross**2 / sum(v * v for v in mv) if gross else 0,
                top=max(mv, default=0) / nav,
            )
        )
        for s in sorted((pool | book.keys()) - dead):
            if s in exits or s in pending:
                continue
            op, close, n, down = bar(s)
            if not op:
                continue
            if s not in book:
                if n and s != exclude:
                    pending[s] = dict(signal=d, n=n, anchor=nav)
                continue
            p = book[s]
            hits = [j for j, (_, stop) in p["lots"].items() if close <= stop]
            if 1 in hits or down:
                exits[s] = (d, "stop" if 1 in hits else "channel", list(p["lots"]))
            elif hits:
                exits[s] = (d, "trim", hits)
            elif (
                not p["blocked"]
                and p["level"] < len(limits)
                and s in pool
                and close >= p["last"] + 0.5 * p["n"]
            ):
                queue[s] = dict(signal=d)
    for s in list(book):
        conclude(s, "", "open", book[s]["shares"] * book[s]["mark"])
    assert abs(sum(t["pnl"] for t in trades) + 1e7 - nav) < 0.005
    return dict(
        curve=history, orders=ledger, sales=sales, trades=trades, actions=actions
    )


def regression(k, out):
    baseline = read(SRC / (k + ".csv.gz"))
    err = 0.0
    for a, b in zip(out["curve"], baseline, strict=True):
        assert a["date"] == b["date"] and a["count"] == int(b["positions"])
        for f in ("cash", "equity"):
            err = max(err, abs(a[f] - float(b[f])))
        assert err < 0.001, (a, b)
    got = [
        (r["date"], r["symbol"], r["layer"], r["shares"])
        for r in out["orders"]
        if r["layer"] > 1 and r["shares"]
    ]
    ref = [
        (r["day"], r["symbol"], int(r["level"]), int(r["filled"]))
        for r in read(SRC / "legacy.csv")
        if r["key"] == k
    ]
    assert got == ref
    print("016 F verified", k, len(baseline), len(got), err)


if __name__ == "__main__":
    key = sys.argv[1]
    for scheme in sys.argv[2:]:
        res = run(key, scheme)
        if scheme == "F016":
            regression(key, res)
            continue
        folder = OUT / key / scheme
        folder.mkdir(parents=True)
        for name, rows in res.items():
            write(folder / (name + ".csv.gz"), rows)
        print(
            key,
            scheme,
            res["curve"][-1]["equity"],
            len(res["trades"]),
            sum(r["remaining"] > 0 for r in res["sales"]),
        )
