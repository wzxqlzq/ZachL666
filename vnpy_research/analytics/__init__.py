"""Portfolio metrics in local currency; percentages are percentage points."""

from math import isclose
import numpy as np

from ..engine import Result


def summarize(result: Result) -> dict:
    account = result.account
    cfg = result.config
    closed = [trade for trade in account.trades if trade["status"] == "CLOSED"]
    positive = [t["net_pnl"] for t in closed if t["net_pnl"] > 0]
    losses = [-t["net_pnl"] for t in closed if t["net_pnl"] < 0]
    pnl = sum(t["net_pnl"] for t in account.trades)
    if not isclose(account.equity, cfg.initial_cash + pnl, abs_tol=1e-6, rel_tol=1e-12):
        raise ValueError("Cash/position/trade P&L reconciliation failed")
    daily = {p["time"].date(): p["equity"] for p in account.curve}
    levels = np.array([cfg.initial_cash, *daily.values()])
    rates = np.divide(
        np.diff(levels),
        levels[:-1],
        out=np.zeros(len(levels) - 1),
        where=levels[:-1] != 0,
    )
    std = float(np.std(rates, ddof=1)) if len(rates) > 1 else 0.0
    peak = cfg.initial_cash
    for point in account.curve:
        peak = max(peak, point["equity"])
        point["drawdown_pct"] = (point["equity"] / peak - 1) * 100
        point["usage_pct"] = (
            point["market_value"] / point["equity"] * 100 if point["equity"] else 0.0
        )
    ratio = account.equity / cfg.initial_cash
    return dict(
        market=cfg.rules.code,
        currency=cfg.rules.currency,
        initial_cash=cfg.initial_cash,
        final_equity=account.equity,
        return_pct=(ratio - 1) * 100,
        annualized_pct=(ratio ** (252 / len(rates)) - 1) * 100,
        max_drawdown_pct=min(p["drawdown_pct"] for p in account.curve),
        sharpe=float(np.mean(rates) * np.sqrt(252) / std) if std else None,
        win_rate_pct=len(positive) / len(closed) * 100 if closed else None,
        payoff_ratio=float(np.mean(positive) / np.mean(losses))
        if positive and losses
        else None,
        closed=len(closed),
        open=len(account.positions),
        signals=len(result.signals),
        fills=sum(o.status == "FILLED" for o in result.orders),
        rejected=sum(o.status == "REJECTED" for o in result.orders),
        average_holding_days=sum(
            (t["exit_time"].date() - t["entry_time"].date()).days for t in closed
        )
        / len(closed)
        if closed
        else None,
        average_usage_pct=sum(p["usage_pct"] for p in account.curve)
        / len(account.curve),
        commission=sum(o.commission for o in result.orders),
        dividends=sum(t["dividends"] for t in account.trades),
        realized_pnl=sum(t["net_pnl"] for t in closed),
        open_pnl=sum(t["net_pnl"] for t in account.trades if t["status"] == "OPEN"),
        stale_slots=sum(bool(p["stale"]) for p in account.curve),
    )
