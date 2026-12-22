"""Test dates, frozen draws and the 30% paired cutoff without market data."""

from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
import pytest
from . import rules
from .pool_inputs import match
from .pool_replay import Compact, Quotes, pool_board, stages
from .pool_compare import distribution, paired, scan


def test_same_week_refill_and_forced_shortfall():
    rank = [str(i) for i in range(50)]
    old = set(rank[:10])
    allowed = set(rank[5:])
    selected = match(old, allowed, rank[5:], 8, 7, "2022-06-13")
    assert len(old & set(selected)) == 5 and list(selected[5:]) == rank[10:15]
    fewer = match(old, allowed, rank[5:], 2, 7, "2022-06-13")
    assert len(old & set(fewer)) == 2 and list(fewer[2:]) == rank[10:18]
    assert fewer == match(
        set(reversed(sorted(old))), allowed, rank[5:], 2, 7, "2022-06-13"
    )
    assert match(set(), allowed, rank[5:], 0, 7, "2022-06-13") == tuple(rank[5:15])


def test_no_early_pool_and_weekday_removal():
    v = SimpleNamespace(days=list(range(125)))
    p = stages(v, {120: "a,b", 122: "b", 124: "c,d"})
    assert (
        not any(p[:120])
        and p[121] == {"a", "b"}
        and p[123] == {"b"}
        and p[124] == {"c", "d"}
    )


def test_exact_board_exception_only_in_run():
    with patch.object(rules, "_board", pool_board):
        code = "302132.SZSE"
        assert rules.limit_prices(code, "2025-06-16", 10) == (8, 12)
        assert rules.buy_lots(code, 199) == 100 and rules.max_qty(code) == 300000
        with pytest.raises(ValueError):
            rules.limit_prices("302133.SZSE", "2025-06-16", 10)
    with pytest.raises(ValueError):
        rules.limit_prices("302132.SZSE", "2025-06-16", 10)


def test_lazy_prices_and_cache():
    v = SimpleNamespace(
        days=[1, 2], px={"a": np.array([[1, 2, 0.5, 1.5, 26], [0] * 5])}
    )
    assert Quotes(v.px, 0)["a"] == (1, 2, 1.5)
    assert "a" not in Quotes(v.px, 1)
    calls = []

    def compute(s, i):
        calls.append((s, i))
        return 0.123456789012, 1.1

    f = Compact(v, 2, compute)
    assert f("a", 0) == f("a", 0) == (0.123456789012, 1.1) and len(calls) == 1


def test_window_uses_prior_nav_but_starts_own_peak():
    x = scan(np.array([[200, 100, 70, 80]], float), np.array([1, 2]))
    assert x["mdd"][0] == pytest.approx(0.3) and x["total"][0] == pytest.approx(-0.2)


def test_pair_requires_both_and_ties_qualify():
    ref = dict(annual=0.20, sharpe=1.0)
    s = dict(
        annual=np.array([0.3, 0.2, 0.1]),
        sharpe=np.array([1.0, 2.0, 0.99]),
        mdd=np.array([0.30, 0.29, 0.24]),
    )
    t = dict(s, mdd=np.array([0.25, 0.31, 0.28]))
    x = paired(s, t, ref, ref)
    assert x["both"] == 2 and x["both_risk_high"] == 1 and x["both_high"] == 2
    assert distribution(range(100))["median"] == 49.5
    with pytest.raises(AssertionError):
        distribution(range(99))
