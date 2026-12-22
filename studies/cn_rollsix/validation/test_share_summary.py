from studies.cn_rollsix.experiments.share_summary import sum_ledgers, timeline, YEARS
import pytest


def histories():
    return [
        dict(
            day=y + "-07-01",
            initial=1000,
            held=1000 + i * 100,
            cycle=i * 100,
            payout=0,
            out=0,
            cash=380,
            close=5,
            dividend=0,
            earmarked=0,
            buyable=0,
            equiv=1000 + i * 100,
            nav=5380 + i * 500,
        )
        for i, y in enumerate(YEARS)
    ]


def test_disjoint_cash():
    a = histories()
    r = sum_ledgers(a, a)
    assert r[-1]["equiv"] == 3800 and r[-1]["cash"] == 760
    a[0]["day"] = "2016"
    with pytest.raises(ValueError):
        sum_ledgers(a, histories())


def test_differences():
    a = histories()
    b = [dict(t, equiv=t["equiv"] - 100 * i) for i, t in enumerate(a)]
    result = {r["period"]: r for r in timeline(a, b, "test")}
    assert result["all"]["gap"] == 900
    assert result["post"]["gap_change"] == 400
    assert result["2023"]["cycle"] == 100
