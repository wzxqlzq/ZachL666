"""V9.0 daily approximation, US PIT universe. Separate from live order logic."""

import argparse, csv, hashlib, json, shutil, sys, statistics
from math import floor, isclose
from pathlib import Path
from types import SimpleNamespace as NS
from collections import Counter
from studies.manage import verify
from vnpy_research.config import parse_config
from vnpy_research.data import prepare
from .market import BASE, rows, save
from .fees import fees
from .margin import accrue
from .engine import stats

START = 60000.0
PRIMARY = "x10_r100"
ROOT = BASE.parents[1]


def sha(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def parameters():
    rules = {}
    for n in (10, 20):
        for bp in (50, 75, 100):
            key = f"x{n}_r{bp}"
            cfg = dict(exit=n, risk=bp / 10000, slip=5, cap=2.0, top=4)
            rules[key] = cfg
            rules[key + "_stress"] = dict(cfg, slip=10)
        rules[f"x{n}_all"] = dict(cfg, top=1000)
        rules[f"x{n}_cash"] = dict(cfg, cap=1.0)
    return rules


def inputs(root):
    raw = dict(
        name="futu_turtle_ndx",
        interval="1d",
        start="2017-01-03",
        end="2026-12-16",
        benchmarks=True,
        markets=dict(
            US=dict(
                initial_cash=START,
                currency="USD",
                universe_csv="US_membership.csv",
                terminal_policy="strict",
            )
        ),
        selectors=dict(
            daily=dict(name="momentum", frequency="daily", lookback=20, top_n=4)
        ),
        strategies=dict(
            turtle=dict(name="turtle", entry_window=20, exit_window=10, atr_window=14)
        ),
    )
    c = parse_config(raw, base=root)
    port = c.markets[0]
    h = prepare(c, port, root, download=False)
    assert h.pit and h.index_name == "NDX" and all(v == 1 for v in port.lots.values())
    assert all(q["status"] != "BLOCKED" for q in h.quality)
    assert all(
        a.payment == a.ex and not (a.rights or a.transfer or a.bonus)
        for xs in h.actions.values()
        for a in xs
    )
    return raw, port, h


def panels(port, h):
    # Prior observations only. Rebase at ex date, then form pre-open ranks.
    days = sorted(set(h.sessions).union(*(v.rows.keys() for v in h.daily.values())))
    past = {s: [] for s in h.daily}
    ema = {}
    counts = Counter()
    ended = set()
    for d in days:
        ended.update(h.terminals.get(d, ()))
        for a in h.actions.get(d, ()):
            s = a.symbol
            if past[s]:
                past[s] = [tuple(y * a.multiplier for y in x) for x in past[s]]
                ema[s] *= a.multiplier
        if d in h.sessions:
            pool = set(port.eligible(d)) - ended
            fx = {}
            for s, seq in past.items():
                if counts[s] < 89 or s in ended:
                    continue
                atr = round(
                    sum(
                        max(a[2], b[0]) - min(a[2], b[1])
                        for a, b in zip(seq[-15:], seq[-14:])
                    )
                    / 14,
                    8,
                )
                if atr > 0:
                    fx[s] = NS(
                        mom=seq[-1][2] / seq[-21][2] - 1,
                        atr=atr,
                        ema=ema[s],
                        hi=max(x[0] for x in seq[-20:]),
                        lo={n: min(x[1] for x in seq[-n:]) for n in (10, 20)},
                    )
            rank = sorted(pool & fx.keys(), key=lambda s: (-fx[s].mom, s))
            yield d, pool, rank, fx
        for s, ds in h.daily.items():
            bar = ds.rows.get(d)
            if bar is None:
                continue
            past[s].append(bar[1:4])
            if len(past[s]) > 21:
                past[s].pop(0)
            counts[s] += 1
            c = bar[3]
            ema[s] = c if s not in ema else ema[s] + (c - ema[s]) / 45


class Book:
    def __init__(self, key, rule):
        self.key = key
        self.fixed = key == "equal"
        self.cfg = NS(interest=0.048, **rule)
        self.cash = START
        self.interest = 0.0
        self.prev = None
        self.income = []
        self.orders = []
        self.curve = []
        self.trades = []
        self.pos = {}
        self.pending = {}
        self.terminal = {}
        self.ended = set()
        self.peak = START
        self.peakbuy = 0.0
        self.divs = 0.0
        self.fee = 0.0
        self.slip = 0.0

    def value(self):
        return sum(p.qty * p.mark for p in self.pos.values())

    def settle(self, d, h):
        if self.prev:
            accrue(self, self.prev, d)
        for a in h.actions.get(d, ()):
            if a.symbol in self.pos:
                p = self.pos[a.symbol]
                value = p.qty * a.cash
                self.cash += value
                p.div += value
                self.divs += value
                self.income.append(
                    dict(date=d, symbol=a.symbol, amount=value, reason="dividend")
                )
        for s in h.terminals.get(d, ()):
            self.ended.add(s)
            if s in self.pending:
                self.pending.pop(s).update(date=d, status="terminal_cancel")
        for s, (cash, kind) in h.settlements.get(d, {}).items():
            if s not in self.pos:
                continue
            assert cash is not None and s in self.ended
            p = self.pos.pop(s)
            flow = cash * p.qty
            self.cash += flow
            self.income.append(
                dict(date=d, symbol=s, amount=flow, reason="settle_" + kind)
            )
            self.finish(s, p, d, flow, "terminal")
            self.terminal[s] = (p.qty, self.trades[-1])
        for s, per_share in h.liquidations.get(d, {}).items():
            if s not in self.terminal:
                continue
            qty, trade = self.terminal[s]
            amount = qty * per_share
            trade["pnl"] += amount
            self.cash += amount
            self.income.append(
                dict(date=d, symbol=s, amount=amount, reason="liquidation")
            )

    def finish(self, s, p, d, flow, reason):
        self.trades.append(
            dict(
                symbol=s,
                opened=p.start,
                end=d,
                reason=reason,
                qty=p.qty,
                layers=p.layers,
                pnl=flow - p.spent + p.div,
                days=(d - p.start).days,
            )
        )

    def queue(self, s, d, why, qty, line=0.0, atr=0.0, rank=0, equity=0.0):
        assert s not in self.pending
        order = dict(
            symbol=s,
            signal=d,
            reason=why,
            rank=rank,
            equity_signal=equity,
            qty=qty,
            line=line,
            atr=atr,
            date="",
            status="pending",
            price=0.0,
            fee=0.0,
            slippage=0.0,
            flow=0.0,
            layers=0,
            names=0,
            gross=0.0,
            single=0.0,
        )
        self.orders.append(order)
        self.pending[s] = order

    def execute(self, s, d, op, pool):
        t = self.pending[s]
        why = t["reason"]
        buy = why in ("enter", "add", "hold")
        if buy and s not in pool:
            t.update(status="removed", date=d)
            self.pending.pop(s)
            return
        if op is None:
            return
        self.pending.pop(s)
        assert why == "hold" or t["signal"] < d
        t["date"] = d
        p = self.pos.get(s)
        prior = p.qty if p else 0
        total = sum(x.layers for x in self.pos.values())
        k = t["qty"]
        price = op * (1 + (1 if buy else -1) * self.cfg.slip / 10000)
        if why == "hold":
            budget = k
            k = floor(budget / price)
            while (
                k > 0
                and price * k + sum(fees(d, k, k * price, "BUY").values()) > budget
            ):
                k -= 1
            t["qty"] = k
        if not k:
            t["status"] = "size"
            return
        cost = sum(fees(d, k, k * price, "BUY" if buy else "SELL").values())
        slip = abs(price - op) * k
        gross = self.value()
        after = gross + self.cash - cost - slip
        assert after > 0
        if buy and not self.fixed:
            reason = (
                "names"
                if not p and len(self.pos) >= 4
                else "layers"
                if total >= 10 or (p and p.layers >= 4)
                else "single"
                if (prior + k) * op > after
                else "gross"
                if gross + k * op > self.cfg.cap * after
                else ""
            )
            if reason:
                t["status"] = reason
                return
        flow = (-1 if buy else 1) * k * price - cost
        self.cash += flow
        self.fee += cost
        self.slip += slip
        if buy:
            if not p:
                self.pos[s] = p = NS(
                    qty=0, mark=op, spent=0.0, div=0.0, start=d, layers=0
                )
            p.layers += 1
            p.qty += k
            p.spent -= flow
            p.stop = t["line"] - 2 * t["atr"]
            p.next = t["line"] + t["atr"]
            self.peakbuy = max(self.peakbuy, self.value() / after)
        else:
            assert prior == k
            self.finish(s, self.pos.pop(s), d, flow, why)
        assert isclose(self.value() + self.cash, after, abs_tol=0.00001)
        t.update(
            status="filled",
            price=price,
            fee=cost,
            slippage=slip,
            flow=flow,
            layers=total + (1 if buy else -p.layers),
            names=len(self.pos),
            gross=self.value() / after,
            single=p.qty * op / after if buy else 0.0,
        )

    def step(self, d, pool, rank, fx, h):
        self.settle(d, h)
        if not self.prev and self.fixed:
            for s in sorted(pool):
                self.queue(s, "", "hold", START / len(pool))
        bars = {
            s: h.daily[s].rows.get(d)
            for s in self.pos.keys() | self.pending.keys()
            if s not in self.ended
        }
        for s, p in self.pos.items():
            if bars.get(s):
                p.mark = bars[s][0]

        def priority(s):
            t = self.pending[s]
            return (t["reason"] in ("enter", "add", "hold"), t["signal"], t["rank"], s)

        for s in sorted(self.pending, key=priority):
            self.execute(s, d, bars[s][0] if bars.get(s) else None, pool)
        for s, p in self.pos.items():
            if bars.get(s):
                p.mark = bars[s][3]
        gross = self.value()
        equity = self.cash + gross
        self.peak = max(self.peak, equity)
        assert equity > 0
        self.curve.append(
            dict(
                date=d,
                equity=equity,
                cash=self.cash,
                gross=gross / equity,
                drawdown=equity / self.peak - 1,
                names=len(self.pos),
                layers=sum(p.layers for p in self.pos.values()),
                stale=sum(not bars.get(s) for s in self.pos),
            )
        )
        self.prev = d
        if self.fixed:
            return
        order = {s: i + 1 for i, s in enumerate(rank)}
        for s in sorted(self.pos.keys() | set(rank[: self.cfg.top])):
            if s in self.pending or s not in fx:
                continue
            bar = h.daily[s].rows.get(d)
            if not bar:
                continue
            _, hi, lo, _, _ = bar
            f = fx[s]
            p = self.pos.get(s)
            if p:
                if lo < p.stop or lo < f.lo[self.cfg.exit]:
                    stop = lo < p.stop
                    self.queue(
                        s,
                        d,
                        "stop" if stop else "channel",
                        p.qty,
                        p.stop if stop else f.lo[self.cfg.exit],
                        f.atr,
                        order.get(s, 0),
                        equity,
                    )
                    continue
                if p.layers >= 4 or s not in pool or hi <= p.next or hi <= f.ema:
                    continue
                line = p.next
            else:
                if not (hi > f.hi and lo > f.hi - 2 * f.atr and hi > f.ema):
                    continue
                line = f.hi
            k = floor(equity * self.cfg.risk / (2 * f.atr))
            self.queue(s, d, "add" if p else "enter", k, line, f.atr, order[s], equity)

    def output(self, out):
        sub = out / self.key
        sub.mkdir()
        for s, p in self.pos.items():
            self.finish(s, p, self.prev, p.mark * p.qty, "open")
        assert isclose(
            START + sum(x["pnl"] for x in self.trades) - self.interest,
            self.curve[-1]["equity"],
            abs_tol=0.00001,
        )
        rows(sub / "orders.csv", self.orders)
        rows(sub / "trades.csv", self.trades)
        rows(sub / "income.csv", self.income)
        rows(sub / "daily.csv", self.curve)
        filled = [x for x in self.orders if x["status"] == "filled"]
        closed = [t for t in self.trades if t["reason"] != "open"]
        return dict(
            fills=len(filled),
            adds=sum(x["reason"] == "add" for x in filled),
            closed=len(closed),
            win=sum(t["pnl"] > 0 for t in closed) / len(closed) if closed else 0,
            avg_gross=statistics.mean(x["gross"] for x in self.curve),
            max_gross=max(x["gross"] for x in self.curve),
            peakbuy=self.peakbuy,
            max_names=max(x["names"] for x in self.curve),
            max_layers=max(x["layers"] for x in self.curve),
            leveraged=sum(x["gross"] > 1 for x in self.curve),
            commission_and_fees=self.fee,
            slip_cost=self.slip,
            interest=self.interest,
            dividends=self.divs,
        )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--data-dir", type=Path, required=True)
    p.add_argument("--output-dir", type=Path, required=True)
    args = p.parse_args()
    root = args.data_dir.resolve()
    out = args.output_dir.resolve()
    assert root == ROOT / "research_data/pit_cn_us_20261216"
    assert out.parent == ROOT / "results/futu_turtle" and out.name.isdecimal()
    assert json.loads((out / "run.json").read_text())["references"] == verify(
        "futu_turtle"
    )
    shutil.copytree(BASE, out / "code")
    save(
        out / "source.json",
        {
            str(f.relative_to(out / "code")): sha(f)
            for f in (out / "code").rglob("*")
            if f.is_file()
        },
    )
    raw, port, h = inputs(root)
    release = json.loads((root / "manifest.json").read_text())
    save(
        out / "data_release.json",
        dict(manifest_sha256=sha(root / "manifest.json"), release=release),
    )
    rows(out / "data_quality.csv", h.quality)
    rules = parameters()
    save(
        out / "parameters.json",
        dict(
            args=sys.argv,
            loader=raw,
            scenarios=rules,
            primary=PRIMARY,
            equity="D close",
            fill="next available open, sells then ascending momentum rank",
            fees="Futu fixed",
            annual_rate=0.048,
            rank="20d as of prior close, 89 valid days required",
            ema=89,
            stop_atr=2,
            step_atr=1,
            max_layers=4,
            total_layers=10,
            max_names=4,
            single_cap=1.0,
        ),
    )
    books = [Book(k, v) for k, v in rules.items()] + [Book("equal", dict(slip=5))]
    eligible = []
    with (root / "US_sessions.csv").open(encoding="utf-8-sig") as f:
        calendar = list(csv.DictReader(f))
    assert len(h.sessions) == len(calendar) == 2503
    for j, (d, pool, rank, fx) in enumerate(panels(port, h)):
        day = calendar[j]
        assert str(d) == day["day"] and len(port.eligible(d)) == int(day["members"])
        assert len(rank) >= 4
        eligible.append(
            dict(
                date=d,
                members=day["members"],
                active=len(pool),
                rankable=len(rank),
                **{f"s{i + 1}": s for i, s in enumerate(rank[:4])},
                **{f"r{i + 1}": fx[s].mom for i, s in enumerate(rank[:4])},
            )
        )
        for a in books:
            a.step(d, pool, rank, fx, h)
        if j % 500 == 0:
            print(d, j, flush=True)
    rows(out / "leaders.csv", eligible)
    index = [
        dict(date=d, equity=START * h.index[d].close / h.index[min(h.sessions)].open)
        for d in sorted(h.sessions)
    ]
    rows(out / "ndx.csv", index)
    reports = []
    annual = []
    for a in [*books, None]:
        curve = a.curve if a else index
        key = a.key if a else "ndx"
        daily = [x["equity"] for x in curve]
        full = stats(daily, daily, START)
        if a:
            meta = a.output(out)
        else:
            meta = dict.fromkeys(meta, "")
        reports.append(dict(strategy=key, **full, **meta))
        for start, end in [(y, y) for y in range(2017, 2027)] + [
            (2017, 2024),
            (2025, 2026),
        ]:
            sel = [i for i, x in enumerate(curve) if start <= x["date"].year <= end]
            window = [daily[i] for i in sel]
            annual.append(
                dict(
                    strategy=key,
                    period=str(start) if start == end else f"{start}-{end}",
                    days=len(sel),
                    **stats(window, window, daily[sel[0] - 1] if sel[0] else START),
                )
            )
        print(key, full, flush=True)
    rows(out / "summary.csv", reports)
    rows(out / "years.csv", annual)


if __name__ == "__main__":
    main()
