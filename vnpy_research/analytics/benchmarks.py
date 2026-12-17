"""Daily price index and a buy-and-hold account with equal starting budgets."""

from math import floor

from ..config import PortfolioConfig
from ..data import History, INDEX


def benchmarks(cfg: PortfolioConfig, history: History) -> list[dict]:
    if not history.index:
        return []
    first = min(history.sessions)
    symbols = sorted(cfg.eligible(first))
    budget = cfg.initial_cash / len(symbols)
    cost = (1 + cfg.execution.slippage_bps / 10000) * (
        1 + cfg.execution.commission_bps / 10000
    )
    cash = cfg.initial_cash
    shares: dict[str, int] = {}
    marks: dict[str, float] = {}
    opening = last = history.index[first].open
    rows = []
    for day in sorted(history.sessions):
        if day in history.index:
            last = history.index[day].close
        for s in symbols:
            cash += shares.get(s, 0) * history.dividends.get((s, day), 0)
            bar = history.daily[s].get(day)
            if not bar or bar.volume <= 0:
                continue
            if s not in shares:
                price = bar.open_price * cost
                lot = cfg.lots[s]
                shares[s] = floor(budget / price / lot) * lot
                cash -= price * shares[s]
            marks[s] = bar.close_price
        equity = cash + sum(qty * marks[s] for s, qty in shares.items())
        rows.append(
            dict(
                date=str(day),
                index=INDEX[cfg.rules.code],
                index_nav=last / opening,
                equal_weight_nav=equity / cfg.initial_cash,
                equal_weight_cash=cash,
            )
        )
    return rows


def relative(summary: dict, curve: list[dict]) -> dict:
    if not curve:
        return {}
    last = curve[-1]
    result = {"index": last["index"]}
    for key in ("index", "equal_weight"):
        gain = 100 * (last[f"{key}_nav"] - 1)
        result[f"{key}_return_pct"] = gain
        result[f"excess_{key}_pct"] = summary["return_pct"] - gain
    return result
