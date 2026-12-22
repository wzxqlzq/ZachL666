import numpy as np
import pytest

from studies.cn_cross.validation.overfit_cscv import _split, diagnose


def _dates():
    return [
        f"{year}-02-{d:02}"
        for year in range(2017, 2027)
        for d in range(1, 6 + year % 3)
    ]


def test_ties_and_median():
    r = _split(
        np.array([2.0, 2.0, 1.0]),
        np.array([1.0, -0.5, 0.0]),
        ["a", "b", "c"],
        2,
    )
    assert r["winners"] == "a|b" and r["ties"] == 2
    assert r["below"] == 0.5 and r["negative"] == 0.5
    assert r["test_rank"] == 2.0 and r["focus_below"] == 1
    assert r["test_sharpe"] == 0.25
    r = _split(
        np.array([2, 1, 0]),
        np.array([0.0, 0.0, 0.0]),
        ["a", "b", "c"],
        1,
    )
    assert r["test_rank"] == 2.0 and r["below"] == 1.0
    assert r["logit"] == r["strict"] == 0


def test_calendar_and_direction():
    days = _dates()
    a = np.random.default_rng(17).normal(size=len(days))
    ordered = {"a": a, "b": a + 0.05, "c": a - 0.05}
    details, summary = diagnose(ordered, days, focus="b")
    assert [s["splits"] for s in summary] == [252, 70, 924]
    assert len(details) == 1246
    for s in summary:
        assert s["pbo"] == s["focus_below"] == 0
        assert s["focus_wins"] == s["splits"] and s["mean_rank"] == 1
    for row in details:
        assert row["train_days"] + row["test_days"] == len(days)
        assert row["winners"] == "b" and row["test_rank"] == 1
        assert row["logit"] == pytest.approx(np.log(3))
        left, right = (set(row[k].split("|")) for k in ("train_blocks", "test_blocks"))
        assert left.isdisjoint(right) and len(left) == len(right) == row["blocks"] // 2
    first = details[0]
    assert first["train_blocks"] == "2017|2018|2019|2020|2021"
    later = ordered["b"][[int(day[:4]) >= 2022 for day in days]]
    assert first["test_sharpe"] == pytest.approx(
        np.sqrt(252) * later.mean() / later.std(ddof=1)
    )


def test_complete_calendar_rotation():
    days = [f"{year}-05-{d:02}" for year in range(2017, 2027) for d in range(1, 7)]
    # Each year has a positive or negative shift. The winning half-sample
    # must lose in its complement because five is odd.
    x = np.tile([-0.2, 0.2], 30)
    y = np.repeat([1.0, -1.0] * 5, 6)
    _, s = diagnose({"a": x + y, "b": x - y}, days, focus="b")
    assert s[0]["pbo"] == s[0]["pbo_strict"] == 1
    assert s[0]["mean_rank"] == 2 and s[0]["focus_below"] == 0.5
    assert s[0]["negative_rate"] == 1


def test_guardrails():
    days = _dates()
    v = np.ones(len(days))
    with pytest.raises(ValueError, match="fixed strategy"):
        diagnose({"a": v, "b": -v}, days)
    with pytest.raises(ValueError, match="undefined"):
        diagnose({"a": v, "b": -v}, days, "a")
    with pytest.raises(ValueError, match="unique"):
        diagnose({"a": v, "b": -v}, days[::-1], "a")
