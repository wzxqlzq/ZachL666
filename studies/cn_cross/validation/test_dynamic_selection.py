from types import SimpleNamespace

import pytest

from studies.cn_cross.validation.dynamic_selection import compact, compare


def _book(entries):
    days = ["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07"]
    first, done = [], []
    for s, i, qty, net in entries:
        first.append(
            dict(
                side="BUY",
                symbol=s,
                signal=days[i - 1],
                day=days[i],
                entry=days[i],
                layer=1,
                qty=qty,
                price=10,
            )
        )
        done.append(dict(symbol=s, entry=days[i], net=net))
    daily = [dict(day=d, nav=10000.0) for d in days]
    daily[-1]["nav"] += sum(x["net"] for x in done)
    return SimpleNamespace(
        p=dict(initial=10000.0),
        v=SimpleNamespace(ix={d: i for i, d in enumerate(days)}),
        pool=[set("ABC") for _ in days],
        fills=first,
        done=done,
        daily=daily,
        marked=[{}, {"A": 1000}, {"A": 2000, "B": 2000}, {}],
    )


def test_entry_attribution_and_sign_of_avoided_loss():
    base = compact(_book([("A", 1, 200, 150), ("B", 2, 100, -40)]))
    # Entering B one day later counts as a distinct opportunity.
    trial = compact(_book([("A", 1, 100, 90), ("B", 3, 200, 60)]))
    row = compare(base, trial)
    assert row["common"] == row["lost"] == row["new"] == 1
    assert row["common_pnl"] == -60 and row["lost_pnl"] == 40
    assert row["new_pnl"] == 60 and row["delta_pnl"] == 40
    assert row["top_hit"] == row["smaller"] == row["large_down"] == 1
    assert row["top10_size"] == row["coverage"] == 0.5
    assert row["size_coverage"] == pytest.approx(1 / 3)
    assert row["hhi"] == 0.75 and row["hhi_delta"] == 0


def test_extra_size_cannot_replace_a_missed_winner():
    base = compact(_book([("A", 1, 100, 150), ("B", 2, 100, 40)]))
    trial = compact(_book([("B", 2, 300, 120)]))
    row = compare(base, trial)
    assert row["top10_n"] == 2 and row["top_hit"] == 0
    assert row["top10_size"] == 0.5 and row["top10_trial"] == 120
    assert row["larger"] == row["large_up"] == 1
    assert row["lost_pnl"] == -150 and row["delta_pnl"] == -70


def test_addition_and_sells_are_not_new_entries():
    book = _book([("A", 1, 100, -70)])
    book.fills.append(
        dict(book.fills[0], layer=2, day="2020-01-06", signal="2020-01-03")
    )
    book.fills.append(dict(side="SELL"))
    baseline = compact(book)
    row = compare(baseline, baseline)
    assert row["common"] == row["size_coverage"] == 1
    assert row["top10_n"] == row["top10_size"] == 0
    assert row["delta_pnl"] == 0


@pytest.mark.parametrize("day", [0, 1])
def test_pool_checked_at_signal_and_execution(day):
    book = _book([("B", 1, 100, 20)])
    book.pool[day].remove("B")
    with pytest.raises(AssertionError):
        compact(book)


def test_same_day_signal_is_rejected():
    book = _book([("A", 1, 100, 20)])
    book.fills[0]["signal"] = book.fills[0]["day"]
    with pytest.raises(AssertionError):
        compact(book)
