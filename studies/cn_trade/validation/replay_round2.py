"""Reconstruct each fill separately with the live study rules and simulator."""

from bisect import bisect_left
from datetime import datetime
from pathlib import Path
import sys

from vnpy_research.config import parse_config
from vnpy_research.execution import Simulator
from vnpy_research.portfolio import Account, Position, Entitlements
from vnpy_research.strategies import Context
from studies.cn_trade.experiments.round1 import CONFIG
from studies.cn_trade.experiments.prepare_round2 import load, snap
from studies.cn_trade.experiments.round2 import group_actions
from studies.cn_trade.strategies.round2 import ExitRule, LABELS
from studies.cn_trade.validation.round1 import rows, save, same


def giveback(peak, realized):
    peak = max(peak, realized, 0.0)
    return peak, peak - max(realized, 0.0)


class SingleFill:
    rule = ExitRule

    @staticmethod
    def diagnostics(model, sym):
        return {}

    def __init__(self, history):
        self.cfg = parse_config(CONFIG)
        (self.market,) = self.cfg.markets
        self.h = history
        self.days = sorted(history.sessions)
        self.events = group_actions(history)
        self.dates = {s: sorted(series) for s, series in history.daily.items()}

    def play(self, buy, key, cash):
        h = self.h
        sym = buy["symbol"]
        entry = datetime.fromisoformat(buy["time"])
        start = entry.date()
        stream = h.daily[sym]
        dates = self.dates[sym]
        j = bisect_left(dates, start)
        assert dates[j] == start
        prev = dates[j - 55 : j]
        assert len(prev) == 55
        past = [stream[d] for d in prev]
        events = {}
        for a in self.events[sym]:
            if prev[0] < a.ex < start:
                past = [a.rebase(b) for b in past]
            elif a.ex > start:
                events.setdefault(a.ex, []).append(a)
        acc = Account(cash)
        broker = Simulator(self.market, acc)
        book = Entitlements(acc, events)
        px = float(buy["fill_price"])
        same(px, stream[start].open_price * 1.0005)
        pos = Position(
            sym,
            int(buy["filled"]),
            entry,
            px,
            float(buy["commission"]),
            float(buy["stop"]),
        )
        acc.positions[sym] = pos
        acc.marks[sym] = px
        model = self.rule(
            self.cfg.strategy, key, self.events, self.market.execution.slippage_bps
        )
        peak = close_peak = 0.0
        peak_day = close_day = None
        first_order = None
        for i in range(bisect_left(self.days, start), len(self.days)):
            day = self.days[i]
            slot = h.sessions[day][0]
            book.open(day)
            if sym in h.settlements.get(day, {}):
                acc.settle(
                    slot.start,
                    {sym: h.settlements[day][sym]},
                    self.market.terminal_policy,
                )
                if acc.trades:
                    break
            for a in events.get(day, []):
                past = [a.rebase(b) for b in past]
                broker.adjust(a)
            bar = stream.get(day)
            if bar is not None and bar.volume > 0:
                broker.on_open(slot.start, {sym: bar.open_price})
                if acc.trades:
                    # An open execution cannot see this day's later high.
                    break
                acc.marks[sym] = bar.close_price
                basis = (
                    pos.entry_price * pos.entry_shares + pos.entry_fee + pos.rights_cost
                )
                offset = pos.dividends - basis
                proceeds = pos.shares * (1 - 0.0005) * (1 - 0.0005)
                high = offset + bar.high_price * proceeds
                close = offset + bar.close_price * proceeds
                if high > peak:
                    peak = high
                    peak_day = day
                if close > close_peak:
                    close_peak = close
                    close_day = day
                if sym not in broker.pending:
                    context = Context(
                        bar,
                        slot.end,
                        past,
                        acc.equity,
                        self.market.lots[sym],
                        pos.shares,
                        pos.stop,
                    )
                    signal = model.on_bar(context)
                    if signal:
                        assert signal.side == "SELL"
                        first_order = day
                        broker.submit(signal)
            if bar is not None:
                past = (past + [bar])[-55:]
            book.close(day)
        t = acc.trades[0] if acc.trades else pos.trade(acc.marks[sym])
        closed = t["status"] == "CLOSED"
        end = t["exit_time"].date() if closed else None
        cost = pos.entry_price * pos.entry_shares + pos.entry_fee + pos.rights_cost
        realized = t["net_pnl"]
        if closed:
            if realized > peak:
                peak_day = end
            if realized > close_peak:
                close_day = end
            peak, lost = giveback(peak, realized)
            close_peak, close_lost = giveback(close_peak, realized)
        else:
            lost = close_lost = None
        return dict(
            case=key,
            symbol=sym,
            entry=start,
            price=px,
            shares=pos.entry_shares,
            cost=cost,
            status=t["status"],
            signal=first_order,
            exit=end,
            reason=t["exit_reason"],
            days=((end or self.days[-1]) - start).days,
            net=realized,
            ret=realized / cost,
            peak_day=peak_day,
            peak=peak,
            peak_ret=peak / cost,
            lost=lost,
            lost_pp=lost / cost if closed else None,
            close_peak_day=close_day,
            close_peak=close_peak,
            close_lost=close_lost,
            dividends=pos.dividends,
            rights=pos.rights_cost,
            exit_price=t["exit_price"],
            **self.diagnostics(model, sym),
        )


def audit(t, r):
    assert t["status"] == r["status"]
    assert (t["exit_time"][:10] or None) == (str(r["exit"]) if r["exit"] else None)
    assert t["exit_reason"] == r["reason"]
    if r["exit"]:
        same(float(t["exit_price"]), r["exit_price"])
    same(float(t["net_pnl"]), r["net"])
    same(float(t["return_pct"]) / 100, r["ret"])
    same(float(t["dividends"]), r["dividends"])
    same(float(t["rights_cost"]), r["rights"])


def read_fills(folder):
    purchases = [
        o
        for o in rows(folder / "orders.csv")
        if o["side"] == "BUY" and o["status"] == "FILLED"
    ]
    trades = {(t["symbol"], t["entry_time"]): t for t in rows(folder / "trades.csv")}
    cash = {r["time"][:10]: float(r["cash"]) for r in rows(folder / "equity_curve.csv")}
    assert len(trades) == len(purchases)
    return purchases, trades, cash


def main(run):
    h, _ = load(run)
    replay = SingleFill(h)
    folder = run / "single"
    folder.mkdir()
    snap(run, "validation/replay_round2.py", "validation/round1.py")
    base, _, base_cash = read_fills(run / "accounts/S0")
    assert len(base) == 256
    for key in LABELS:
        buys, trades, cash = read_fills(run / "accounts" / key)
        actual = []
        for order in buys:
            r = replay.play(order, key, cash[order["time"][:10]])
            audit(trades[order["symbol"], order["time"]], r)
            actual.append(r)
        save(folder / f"{key}_actual.csv", actual)
        fixed = (
            actual
            if key == "S0"
            else [replay.play(b, key, base_cash[b["time"][:10]]) for b in base]
        )
        save(folder / f"{key}_fixed.csv", fixed)
        print(
            key,
            "matched actual buys",
            len(actual),
            "fixed",
            len(fixed),
            "rights",
            sum(t["rights"] != 0 for t in actual + fixed),
            flush=True,
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
