"""Daily price index and a buy-and-hold account with equal starting budgets."""

from math import floor

from ..config import PortfolioConfig
from ..data import History, INDEX
from ..portfolio import Account, Entitlements, Position


def benchmarks(cfg: PortfolioConfig, history: History) -> list[dict]:
    if not history.index:
        return []
    first = min(history.sessions)
    symbols = sorted(cfg.eligible(first))
    budget = cfg.initial_cash / len(symbols)
    cost = (1 + cfg.execution.slippage_bps / 10000) * (
        1 + cfg.execution.commission_bps / 10000
    )
    account = Account(cfg.initial_cash)
    book = Entitlements(account, history.actions)
    opening = last = history.index[first].open
    rows = []
    ended: set[str] = set()
    for day in sorted(history.sessions):
        if day in history.index:
            last = history.index[day].close
        book.open(day)
        account.pay_dividends(day, history.dividends)
        account.distribute(day, history.liquidations.get(day, {}))
        if day in history.settlements:
            account.settle(
                history.sessions[day][0].start,
                history.settlements[day],
                cfg.terminal_policy,
            )
        ended.update(history.terminals.get(day, set()))
        if history.pit and day in cfg.membership:
            # Initial basket: drop any still-unfilled allocations on removal.
            # Do not turn an initial suspension into an out-of-pool purchase.
            eligible = set(cfg.eligible(day))
            symbols = [s for s in symbols if s in account.positions or s in eligible]
        for s in symbols:
            if s in ended:
                continue
            bar = history.daily[s].get(day)
            if not bar or bar.volume <= 0:
                continue
            if s not in account.positions:
                price = bar.open_price * cost
                lot = cfg.lots[s]
                qty = floor(min(account.cash, budget) / price / lot) * lot
                account.cash -= price * qty
                account.positions[s] = Position(s, qty, bar.datetime, price, 0, 0)
            account.marks[s] = bar.close_price
        book.close(day)
        rows.append(
            dict(
                date=str(day),
                index=history.index_name or INDEX[cfg.rules.code],
                index_nav=last / opening,
                equal_weight_nav=account.equity / cfg.initial_cash,
                equal_weight_cash=account.cash,
                **(
                    {
                        "terminal_events": ",".join(
                            t["symbol"] + ":" + t["exit_reason"]
                            for t in account.trades
                            if t["exit_time"].date() == day
                        )
                    }
                    if history.pit
                    else {}
                ),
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
