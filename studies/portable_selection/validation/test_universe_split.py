"""Synthetic matched fill and entry membership checks for the A-share ledgers."""

import csv
import gzip

import numpy as np
import pytest

from studies.portable_selection.experiments.common import dump, read, write
from studies.portable_selection.experiments.universe_split import MODES, decompose


def _inputs(path, *, wrong_nav=False, wrong_member=False, missing_pair=False):
    start, friday, monday, tuesday = days = [
        "2022-01-03",
        "2022-01-07",
        "2022-01-10",
        "2022-01-11",
    ]
    dump(path / "meta.json", dict(days=days))
    write(
        path / "CN_membership.csv",
        [
            dict(effective=d, symbol=s)
            for d, names in [(start, "ABC"), (monday, "ABCD")]
            for s in names
        ],
    )
    write(
        path / "choices.csv",
        [
            dict(
                week=week,
                asof=asof,
                universe=arm,
                selected=",".join(names),
                slots=len(names),
            )
            for week, asof, arm, names in (
                (start, "2021-12-31", "CSI", "ABC"),
                (start, "2021-12-31", "custom", "ABDE"),
                (monday, friday, "CSI", "ABCD"),
                (monday, friday, "custom", "ABCDE"),
            )
        ],
    )
    trades, accounts, nav = [], [], {}
    for mode in MODES:
        for arm in ("CSI", "custom"):
            if missing_pair and mode == "guard02" and arm == "custom":
                continue
            tag = f"base__{arm}__{mode}"
            # A matches. B fills one day later on a different breakout in custom.
            # D joins the index on Monday but was absent from Friday's CSI picks.
            fills = (
                [
                    ("A", friday, monday, 3),
                    ("B", friday, monday, -1),
                    ("C", friday, monday, 2),
                ]
                if arm == "CSI"
                else [
                    ("A", friday, monday, -2),
                    ("B", monday, tuesday, 2),
                    ("D", friday, monday, 4),
                    ("E", friday, monday, -3),
                ]
            )
            accounts.append(dict(arm=arm, case=mode, scenario="base", buys=len(fills)))
            tickets = []
            for s, signal, entry, net in fills:
                tickets.append(
                    dict(
                        symbol=s,
                        day=entry,
                        signal=signal,
                        side="BUY",
                        qty=100,
                        status="filled",
                    )
                )
                trades.append(
                    dict(
                        tag=tag,
                        symbol=s,
                        entry=entry,
                        exit="" if s == "A" else tuesday,
                        net=net * 10000,
                        member=int(s != "E" or wrong_member),
                    )
                )
            if arm == "custom":
                tickets.append(
                    dict(
                        symbol="B",
                        day=monday,
                        signal=friday,
                        side="BUY",
                        qty=0,
                        status="no_size",
                    )
                )
            with gzip.open(path / (tag + "_orders.csv.gz"), "wt", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(tickets[0]))
                writer.writeheader()
                writer.writerows(tickets)
            nav[tag] = np.full(len(days) + 1, 1e7)
            nav[tag][-1] += sum(x[-1] * 10000 for x in fills) + int(wrong_nav)
    np.savez(path / "nav.npz", **nav)
    write(path / "accounts.csv", accounts)
    write(path / "trades.csv", trades)


def test_attribution_uses_signal_week_and_entry_membership(tmp_path):
    _inputs(tmp_path)
    rows = decompose(tmp_path, tmp_path / "choices.csv", tmp_path, tmp_path, "custom")
    assert len(rows) == 16
    for mode in MODES:
        by = {(r["arm"], r["bucket"]): r for r in rows if r["case"] == mode}
        assert by["CSI", "both"]["net"] == 3
        assert by["custom", "both"]["net"] == -2
        assert by["CSI", "total"]["net"] == 4
        assert by["custom", "total"]["net"] == 1
        assert by["custom", "unique"]["inside_buys"] == 1
        assert by["custom", "unique"]["outside_net"] == -3
        assert by["CSI", "shared"]["buys"] == by["custom", "shared"]["buys"] == 1
    b = {
        t["arm"]: t["peer_status"]
        for t in read(tmp_path / "split_trades.csv")
        if t["symbol"] == "B" and t["case"] == "auction"
    }
    assert b == {"CSI": "no_size", "custom": "no_ticket"}


@pytest.mark.parametrize("fault", ["wrong_nav", "wrong_member", "missing_pair"])
def test_reject_inconsistent_book(tmp_path, fault):
    _inputs(tmp_path, **{fault: True})
    with pytest.raises(AssertionError):
        decompose(tmp_path, tmp_path / "choices.csv", tmp_path, tmp_path, ["custom"])
    assert not (tmp_path / "split.csv").exists()
