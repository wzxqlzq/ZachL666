"""Build a mainland A-share universe without an index constituent input."""

from dataclasses import dataclass
import numpy as np


@dataclass(frozen=True)
class Universe:
    limit: int = 300
    months: int = 6
    size: str = "f250"
    liquidity: str = "a250"
    keep: float = 0.50
    buffer: bool = False
    require_total: bool = False
    minimum: int = 200
    offset: int = 0
    lag: int = 0


def cycle(week, rule):
    if rule.months == 0:
        return week
    return (int(week[:4]) * 12 + int(week[5:7]) - 1 - rule.offset) // rule.months


DEFAULT_RULE = Universe()


def rebalance(eligible, values, rule=DEFAULT_RULE, old=()):
    """Ordinal inputs are 1 for the largest value and 0 for absent records.
    Eligible is exchange/lifecycle/history eligibility at this review, in code order.
    Input arrays cover only the as-of date and contain no future or index status.
    """
    if not 0 < rule.keep <= 1 or rule.limit <= 0:
        raise ValueError("invalid pool parameters")
    size, liquidity = values[rule.size], values[rule.liquidity]
    valid = eligible & (values["count"] >= rule.minimum) & (size > 0) & (liquidity > 0)
    if rule.size == "total" or rule.require_total:
        valid &= values["capcount"] >= 42
    ids = np.flatnonzero(valid)
    ids = ids[
        np.argsort(liquidity[ids], kind="stable")[: int(np.ceil(rule.keep * len(ids)))]
    ]
    order = ids[np.argsort(size[ids], kind="stable")]
    if rule.buffer and len(old):
        # New top 80% first, then eligible incumbent names down to rank 120%.
        rank = np.arange(len(order))
        priority = np.where(
            rank < 0.8 * rule.limit,
            0,
            np.where((rank < 1.2 * rule.limit) & np.isin(order, old), 1, 2),
        )
        order = order[np.argsort(priority, kind="stable")]
    return np.sort(order[: rule.limit])


def select_pool(symbols, close, volume, turn_percent, amount, eligible, *, limit=300):
    """Build a semiannual roster as of the previous close. No index data required.

    Pass four matrices of shape (250 exchange sessions, tickers) in time order.
    Supply unadjusted CNY closes, shares, turnover in percentage points and CNY.
    Inactive sessions have zero volume. Only the preceding 250 sessions are used.
    eligible is an as-of boolean mask for ordinary live Shanghai/Shenzhen A shares
    with sufficient price history, no ST and the study exclusions already applied.
    Output is in ticker order. Missing turnover excludes that observation from
    size averaging only. Sparse markets can return fewer than limit names.
    """
    symbols = np.asarray(symbols, dtype=str)
    valid = np.asarray(eligible)
    matrices = [
        np.asarray(x, dtype=float) for x in (close, volume, turn_percent, amount)
    ]
    if symbols.ndim != 1 or len(set(symbols)) != len(symbols) or "" in symbols:
        raise ValueError("Expected distinct tickers")
    if (
        valid.shape != symbols.shape
        or valid.dtype.kind != "b"
        or limit < 1
        or not isinstance(limit, int)
    ):
        raise ValueError(
            "Expected a boolean eligibility mask and a positive integer limit"
        )
    if any(x.shape != (250, len(symbols)) for x in matrices):
        raise ValueError("Expected 250 calendar sessions per ticker")
    c, v, t, a = matrices
    good = np.isfinite(v) & (v > 0)
    if np.any(good & (~np.isfinite(c) | (c <= 0) | ~np.isfinite(a) | (a < 0))):
        raise ValueError("Invalid price or traded amount for an active session")
    obs = good & np.isfinite(t) & (t > 0)
    size = np.divide(c * v * 100, t, where=obs, out=np.zeros_like(t))
    count = obs.sum(axis=0)
    avg = size.sum(axis=0) / count.clip(1)
    cash = np.where(good, a, 0).mean(axis=0)
    ids = np.flatnonzero(valid & good[-1] & (count >= 200) & (cash > 0))
    order = ids[np.lexsort((symbols[ids], -cash[ids]))]
    ids = order[: (len(order) + 1) // 2]
    result = ids[np.lexsort((symbols[ids], -avg[ids]))[:limit]]
    return sorted(symbols[result].tolist())
