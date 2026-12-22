"""Synthetic controls for CN benchmark alignment, closing exposure and turnover."""

from types import SimpleNamespace

import numpy as np
import pytest

from .exposure_metrics import relative, summarize


DAYS = ["2026-09-30", "2026-10-09", "2026-10-30", "2026-11-30", "2026-12-16"]


def test_daily_regression_and_complete_month_capture():
    m = np.array([0.03, 0.02, 0.01, -0.03, -0.15])
    p = 0.4 * m + 0.001
    result = relative(p, m, DAYS)
    annual_active = sum(p - m) * 252 / len(m)
    tracking_error = np.std(p - m, ddof=1) * np.sqrt(252)
    assert result["ir"] == pytest.approx(annual_active / tracking_error)
    assert result["tracking_error"] == pytest.approx(tracking_error)
    assert result["beta"] == pytest.approx(0.4)
    assert result["alpha"] == pytest.approx(0.252)
    assert result["treynor"] == pytest.approx(252 * np.mean(p) / 0.4)
    assert result["correlation"] == pytest.approx(1)
    assert result["benchmark_cagr"] == pytest.approx(np.prod(1 + m) ** (252 / 5) - 1)
    # Three daily observations fall in two up months. December is incomplete.
    assert result["up_months"] == 2
    assert result["down_months"] == 1
    assert result["up_capture"] == pytest.approx(
        (np.prod(1 + p[:3]) ** 0.5 - 1) / (np.prod(1 + m[:3]) ** 0.5 - 1)
    )
    assert result["down_capture"] == pytest.approx(p[3] / m[3])


def test_invalid_and_degenerate_benchmarks():
    p = [0.01, 0.02, 0.01, 0.01, 0.03]
    for m in (p[1:], [np.nan] * 5, [-1] * 5, np.zeros((5, 1))):
        with pytest.raises(ValueError):
            relative(p, m, DAYS)
    with pytest.raises(ValueError):
        relative(p, p, DAYS[::-1])
    assert relative(p, p, DAYS)["ir"] is None
    flat = relative(p, [0] * len(p), DAYS)
    for k in ("beta", "treynor", "correlation", "alpha", "up_capture", "down_capture"):
        assert flat[k] is None


def test_turnover_uses_previous_nav_and_only_executions():
    days = DAYS[:3]
    book = SimpleNamespace(
        p={"initial": 100},
        daily=[
            dict(day=days[0], holdings={"a": 3, "b": 1}, nav=100, mv=40),
            dict(day=days[1], holdings={"a": 6, "b": 1}, nav=110, mv=50),
            dict(day=days[2], holdings={}, nav=110, mv=0),
        ],
        v=SimpleNamespace(
            ix=dict(zip(days, range(3), strict=True)),
            px={
                "a": np.array([[0, 0, 0, 10, 1], [0, 0, 0, 95, 0]]),
                "b": np.array([[0, 0, 0, 10, 1], [0, 0, 0, 20, 1]]),
            },
            events={"a": {1: {"multiplier": "0.5"}}},
        ),
        orders=[
            dict(day=days[0], amount=40),
            dict(day=days[1], amount=0),
            dict(day=days[2], amount=50),
        ],
    )
    bench = [0.01, -0.02, 0.04]
    r = summarize(book, bench, days)
    assert r["turnover_both"] == pytest.approx((40 / 100 + 50 / 110) * 252 / 3)
    assert r["turnover"] == r["turnover_both"] / 2
    assert r["mean_count"] == pytest.approx(4 / 3)
    assert r["mean_exposure"] == pytest.approx((0.4 + 50 / 110) / 3)
    assert r["max_top1"] == pytest.approx(0.3)
    assert r["mean_effective"] == pytest.approx((1.6 + 2500 / 1300) / 2)
    assert r["invested_share"] == pytest.approx(2 / 3)
    with pytest.raises(ValueError, match="dates"):
        summarize(book, bench, days[::-1])
    book.daily[1]["mv"] = 49
    with pytest.raises(ValueError, match="exposure"):
        summarize(book, bench, days)
