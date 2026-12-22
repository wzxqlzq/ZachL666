"""Cash-only account with an opening queue and explicit remaining layers per holding."""

import json
import os
import resource
import shutil
from decimal import Decimal
from math import floor, fsum

from common import close, dump, read, sha
from exposure import Paths
from front_common import GROUPS, PARTS, PIN, data, savegz

from vnpy_research.portfolio import money


def allocate(total, weights):
    base = sum(weights)
    pairs = [divmod(total * w, base) for w in weights]
    lots = [p[0] for p in pairs]
    for ix in sorted(range(len(lots)), key=lambda i: (-pairs[i][1], i))[
        : total - sum(lots)
    ]:
        lots[ix] += 1
    assert sum(lots) == total
    return lots


def play(tag, h, plan, paths, legacy=False):
    layers = PARTS[tag[1]]
    pos = {}
    queue = {}
    logs = []
    legs = []
    acts = []
    days = []
    cash = eq = 1e7

    def event(s, op, k, signal):
        return dict(symbol=s, side=op, layer=k, signal=signal)

    for dt in h.sessions:
        d = str(dt)
        j = h.idx[dt]
        if dt in plan:
            pool = set(plan[dt].symbols)
        assert not set(pos).intersection(h.terminals.get(dt, ()))
        for action in h.actions.get(dt, ()):
            s = action.symbol
            if s in queue and queue[s]["side"] == "BUY" and s in pool:
                queue[s]["n"] *= action.multiplier
            if s not in pos:
                continue
            p = pos[s]
            p["blocked"] = True
            if p["entry"] > str(action.record):
                continue
            assert not action.rights and (not action.payment or action.payment <= dt)
            group = p["open"]
            quantities = [v["qty"] for v in group]
            total = sum(quantities)
            div = money(total, action.cash)
            bonus = int(
                total * (Decimal(str(action.transfer)) + Decimal(str(action.bonus)))
            )
            extra = allocate(bonus, quantities)
            cents = allocate(round(div * 100), quantities)
            cash += div
            if bonus and action.listing:
                p["lock"] = max(p["lock"], str(action.listing))
            for v, q, amount in zip(group, extra, cents, strict=True):
                v["qty"] += q
                v["stop"] = round(v["stop"] * action.multiplier, 10)
                v["div"] += amount / 100
            for field in ("mark", "high"):
                p[field] = round(p[field] * action.multiplier, 10)
            acts.append(
                dict(
                    date=d,
                    symbol=s,
                    entry=p["entry"],
                    shares=total,
                    dividend=div,
                    bonus=bonus,
                    split="|".join(map(str, extra)),
                )
            )
        for s in sorted(
            list(queue),
            key=lambda sym: ({"SELL": 0, "BUY": 1, "ADD": 2}[queue[sym]["side"]], sym),
        ):
            cmd = queue[s]
            op = cmd["side"]
            p = pos.get(s)
            px, _, _, _, volume = h.daily[s].data[j]
            tradable = volume > 0
            cancelled = ""
            if op == "ADD":
                assert paths.idx[cmd["signal"]] + 1 == j
                if p["blocked"]:
                    cancelled = "ex"
                elif s not in pool:
                    cancelled = "left_pool"
                elif not tradable:
                    cancelled = "suspended"
                elif float(px) * 1.0005 < p["open"][-1]["price"]:
                    cancelled = "below_last"
            elif op == "BUY" and s not in pool:
                cancelled = "left_pool"
            elif not tradable or (op == "SELL" and d < p["lock"]):
                continue
            del queue[s]
            k = cmd["layer"]
            first = op == "BUY"
            entry = d if first else p["entry"]
            seed = cmd["seed"] if first else p["seed"]
            n = cmd["n"] if first else p["n"]
            base = eq if legacy else min(seed, eq)
            before = cash
            target = amount = risk = fee = shares = price = 0
            reason = cancelled
            closed = ""
            if not cancelled and op == "SELL":
                price = float(px) * 0.9995
                exit_set = cmd["exit"]
                reason = cmd["reason"]
                closed = "|".join(map(str, exit_set))
                sold = [v for v in p["open"] if v["layer"] in exit_set]
                shares = sum(v["qty"] for v in sold)
                fee = shares * price * 0.0005
                cash += shares * price - fee
                for v in sold:
                    assert v["date"] < d
                    v.update(
                        exit=d,
                        sell=price,
                        reason=reason,
                        sell_fee=v["qty"] * price * 0.0005,
                    )
                    p["open"].remove(v)
                if not p["open"]:
                    del pos[s]
                else:
                    assert tag[0] == "L" and p["open"][0]["layer"] == 1
                    p["reduced"] = True
            elif not cancelled:
                price = float(px) * 1.0005
                c = layers[k - 1] / 100
                r = layers[k - 1] / 2000
                amount = base * c
                risk = base * r
                want = min(risk / (2 * n), amount / price)
                if first:
                    want = min(want, seed * r / (2 * n))
                target = floor(want / 100) * 100
                shares = floor(min(want, cash / (price * 1.0005)) / 100) * 100
                reason = (
                    "below_lot"
                    if not target
                    else "insufficient_cash"
                    if not shares
                    else "cash_limited"
                    if shares < target
                    else "full"
                )
                if shares:
                    fee = shares * price * 0.0005
                    cash -= shares * price
                    cash -= fee
                    if first:
                        assert not p
                        p = pos[s] = dict(
                            entry=d,
                            n=n,
                            seed=seed,
                            open=[],
                            lock="",
                            mark=price,
                            high=price,
                            blocked=False,
                            reduced=False,
                        )
                    assert (
                        not p["reduced"]
                        and not p["blocked"]
                        and len(p["open"]) == k - 1
                    )
                    stop = max(0.0, price - 2 * n)
                    if tag[0] == "U" and not first:
                        stop = max(stop, p["open"][0]["stop"])
                        for v in p["open"]:
                            v["stop"] = stop
                    v = dict(
                        symbol=s,
                        entry=entry,
                        layer=k,
                        date=d,
                        signal=cmd["signal"],
                        price=price,
                        shares=shares,
                        qty=shares,
                        buy_fee=fee,
                        div=0.0,
                        seed=seed,
                        previous=eq,
                        E=base,
                        N=n,
                        stop=stop,
                        prior=0.0,
                        exit="",
                        sell=0.0,
                        sell_fee=0.0,
                        reason="",
                        peak=0.0,
                    )
                    legs.append(v)
                    p["open"].append(v)
            assert cash >= -1e-6
            logs.append(
                dict(
                    date=d,
                    symbol=s,
                    side=op,
                    layer=k,
                    signal=cmd["signal"],
                    entry=entry,
                    price=price,
                    target=target,
                    shares=shares,
                    fee=fee,
                    cash_before=before,
                    cash_after=cash,
                    seed=seed,
                    previous=eq,
                    E=base,
                    N=n,
                    risk=risk,
                    value=amount,
                    reason=reason,
                    sold_layers=closed,
                )
            )
        values = []
        for s, p in pos.items():
            bar = h.daily[s].data[j]
            if bar[4] > 0:
                p["mark"] = float(bar[3])
                p["high"] = max(p["high"], p["mark"])
            values.append((sum(v["qty"] for v in p["open"]) * p["mark"], s))
            for v in p["open"]:
                v["peak"] = p["high"]
                if d == "2021-12-31":
                    v["prior"] = (
                        p["mark"] * v["qty"]
                        + v["div"]
                        - v["price"] * v["shares"]
                        - v["buy_fee"]
                    )
        stock = sum(x for x, _ in values)
        eq = cash + stock
        assert eq > 0
        values.sort(reverse=True)
        weights = [v / stock for v, s in values]
        days.append(
            dict(
                day=d,
                equity=eq,
                cash=cash,
                stock=stock,
                names=len(pos),
                usage=stock / eq,
                effective=1 / fsum(x * x for x in weights) if weights else 0,
                top1=sum(weights[:1]),
                top3=sum(weights[:3]),
                largest=values[0][1] if values else "",
                top_eq=values[0][0] / eq if values else 0,
            )
        )
        for s in sorted(pool | pos.keys()):
            if s in queue or h.daily[s].data[j, 4] <= 0:
                continue
            if s not in pos:
                tech = paths.technical.get((s, d))
                if tech:
                    queue[s] = dict(**event(s, "BUY", 1, d), seed=eq, n=tech["atr"])
                continue
            p = pos[s]
            held = p["open"]
            c = p["mark"]
            hit = [v["layer"] for v in held if c <= v["stop"]]
            breakdown = c < paths.floor[s][j]
            if hit or breakdown:
                full = 1 in hit or breakdown
                reason = (
                    "fixed_stop"
                    if 1 in hit
                    else "breakdown"
                    if breakdown
                    else "layer_stop"
                )
                queue[s] = dict(
                    **event(s, "SELL", 0, d),
                    exit=[v["layer"] for v in held] if full else hit,
                    reason=reason,
                )
            elif (
                s in pool
                and not p["blocked"]
                and not p["reduced"]
                and len(held) < len(layers)
                and c >= held[-1]["price"] + 0.5 * p["n"]
            ):
                queue[s] = event(s, "ADD", len(held) + 1, d)
    for v in legs:
        if not v["exit"]:
            v["sell"] = pos[v["symbol"]]["mark"]
        v["pnl"] = (
            v["sell"] * v["qty"]
            + v["div"]
            - v["sell_fee"]
            - v["price"] * v["shares"]
            - v["buy_fee"]
        )
        v["post"] = (
            v["pnl"] - v["prior"] if not v["exit"] or v["exit"] >= "2022" else 0.0
        )
    close(eq - 1e7, fsum(v["pnl"] for v in legs))
    close(
        eq - next(r["equity"] for r in days if r["day"] == "2021-12-31"),
        fsum(v["post"] for v in legs),
    )
    return dict(daily=days, orders=logs, layers=legs, actions=acts), queue


def reference(a, h, plan, paths):
    old = a.run.parent / "009"
    tab, _ = play("UE", h, plan, paths, True)
    raw = read(old / "accounts/R025_C050/equity_curve.csv")
    for x, y in zip(raw, tab["daily"], strict=True):
        assert x["time"][:10] == y["day"]
        close(float(x["equity"]), y["equity"])
        close(float(x["cash"]), y["cash"])
    actual = [
        (z["date"], z["symbol"], z["side"], z["shares"])
        for z in tab["orders"]
        if z["shares"]
    ]
    prior = [
        (z["time"][:10], z["symbol"], z["side"], int(z["filled"]))
        for z in read(old / "accounts/R025_C050/orders.csv")
        if int(z["filled"])
    ]
    assert sorted(actual) == sorted(prior)
    print("009 control verified", len(raw), len(actual), tab["daily"][-1]["equity"])
    dump(
        a.run / "reference.json",
        dict(days=len(raw), fills=len(actual), closing=tab["daily"][-1]["equity"]),
    )


def main():
    a, h, plan, ts = data()
    out = a.run
    ix = int(os.environ["SIZE_BATCH"])
    paths = Paths(h, plan)
    if not ix:
        shutil.copyfile(a.ref / "selections.csv", out / "selections.csv")
        files = [
            a.ref / "source.json",
            a.ref / "selections.csv",
            a.data / "CN.parquet",
            a.data / "cn_actions.csv",
            a.data / "manifest.json",
            a.data / "CN_securities.csv",
            a.benchmark / "manifest.json",
            out.parent / "009/SHA256SUMS",
        ]
        dump(
            out / "inputs.json",
            dict(
                prior=PIN,
                head=json.loads((out / "run.json").read_text())["git_head"],
                layers=PARTS,
                groups=GROUPS,
                capital=1e7,
                lot=100,
                fee=0.0005,
                slip=0.0005,
                step=0.5,
                threads=1,
                batch=4096,
                inputs={str(p): sha(p) for p in files},
            ),
        )
        reference(a, h, plan, paths)
    assert (out / "reference.json").exists()
    for tag in GROUPS[ix]:
        records, pending = play(tag, h, plan, paths)
        sub = out / tag
        sub.mkdir()
        for key, table in records.items():
            savegz(sub / (key + ".csv.gz"), table)
        dump(sub / "expired.json", pending)
        print(
            tag,
            records["daily"][-1]["equity"],
            len(records["orders"]),
            sum(v["layer"] > 1 for v in records["layers"]),
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        )
        del records


if __name__ == "__main__":
    main()
