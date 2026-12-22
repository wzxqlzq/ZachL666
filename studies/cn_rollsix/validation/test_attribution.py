import numpy as np
import pytest

from studies.cn_rollsix.experiments.phase_analysis import match_cash, rolling, segment


def test_cash_match():
    e = np.array([100.0, 90.0, 120.0])
    v = np.array([80.0, 100.0])
    a = np.mean(v * 0.4 / (60 + 0.4 * e[1:]))
    w, r = match_cash(e, v, a)
    assert w == pytest.approx(0.4)
    assert r == pytest.approx(0.08)
    assert match_cash(e, v, 1) == (None, None)


def test_boundary():
    d = ["2022-12-30", "2023-01-03", "2023-01-04"]
    nav = np.array([100.0, 110.0, 99.0, 121.0])
    flows = np.zeros((3, 2, 5))
    flows[:, 0, 4] = np.diff(nav)
    account = d, nav, nav[1:], flows
    r = segment(account, account, "2023", "2024")
    assert r["start"] == 110
    assert r["total"] == pytest.approx(0.1)
    assert r["core_profit"] == 11
    assert r["benchmark"] == pytest.approx(0.1)
    assert r["drawdown"] == pytest.approx(-0.1)


def test_complete_months():
    d = [f"{y}-{m:02}-03" for y in range(2017, 2027) for m in range(1, 13)]
    acc = d, np.arange(1, 122)
    a = list(rolling(acc, acc))
    assert [sum(r["phase"] == s for r in a) for s in ("pre", "post", "cross")] == [
        37,
        12,
        35,
    ]
    assert a[0]["total"] == 36 and a[-1]["last"] == "2026-11-03"
