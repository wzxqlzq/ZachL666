"""Synthetic reconciliation checks, including public ledger CSV compatibility."""

from datetime import date

import pytest

from studies.portable_selection.experiments.cn_events import build
from studies.portable_selection.experiments.common import dump, load, write
from vnpy_research.data.actions import load_actions


def test_non_pit_reconciliation(tmp_path):
    record, ex = "2019-04-01", "2019-04-02"
    names = [f"60000{i}.SSE" for i in range(7)]
    write(tmp_path / "master.csv", [dict(symbol=s) for s in names])
    write(tmp_path / "CN_securities.csv", [dict(symbol=names[0])])
    # Per-share 0.1 cash + 0.1 bonus + 0.1 transfer, then 0.2 rights at 4.
    prices = [9.5, 8.25, 9.0, 9.8, 8.0, 9.6]
    write(
        tmp_path / "changes.csv",
        [
            dict(symbol=s, ex=ex, prior=10, pc=p, multiplier=p / 10)
            for s, p in zip(names[:6], prices, strict=True)
        ],
    )
    write(
        tmp_path / "actions.csv",
        [
            dict(
                symbol=names[3],
                record=record,
                ex=ex,
                multiplier=9.8 / 10,
                cash=0.15,
                payment=ex,
                source="Eastmoney",
            ),
        ],
    )

    def plan(i, **kwargs):
        return dict(
            SECUCODE=names[i][:6] + ".SH",
            EQUITY_RECORD_DATE=record,
            EX_DIVIDEND_DATE=ex,
            **kwargs,
        )

    bonus = [
        plan(1, PRETAX_BONUS_RMB=1, BONUS_RATIO=1, IT_RATIO=1, BONUS_IT_RATIO=2),
        plan(3, PRETAX_BONUS_RMB=2),
        plan(4, PRETAX_BONUS_RMB=1),
        plan(6, PRETAX_BONUS_RMB=1),
    ]
    placing = plan(
        2, PLACING_RATIO=2, ISSUE_PRICE=4, PAY_START_DATE=ex, LISTING_DATE="2019-04-15"
    )
    for kind, rows in (("bonus", bonus), ("rights", [placing])):
        dump(tmp_path / f"{kind}_001.json", dict(pages=1, count=len(rows), data=rows))
    rows, gaps = build(tmp_path, tmp_path, tmp_path, tmp_path, [record, ex], set(names))
    assert [r["symbol"] for r in rows] == names[1:4]
    assert all(
        len(r) == 13 and all(isinstance(v, str) for v in r.values()) for r in rows
    )
    assert rows[0]["source"] == "Eastmoney_raw+payment_proxy+listing_proxy"
    assert rows[2]["source"] == "Eastmoney+payment_proxy"
    write(tmp_path / "cn_actions.csv", rows)
    d = date.fromisoformat(ex)
    dividend, rights, archive = load_actions(tmp_path, set(names), d, d)[d]
    assert dividend.cash == dividend.bonus == dividend.transfer == 0.1
    assert dividend.payment == dividend.listing == d
    assert (rights.rights, rights.price, rights.subscribe) == (0.2, 4, d)
    assert rights.listing == date(2019, 4, 15)
    assert archive.cash == 0.15
    assert [(r["symbol"], r["reason"]) for r in gaps] == [
        (names[4], "reference_basis_mismatch"),
        (names[5], "unexplained_change"),
    ]
    assert float(gaps[1]["multiplier"]) == pytest.approx(0.96)
    audit = load(tmp_path / "cn_event_audit.json")
    assert [w["symbol"] for w in audit["basis_watch"]] == names[3:5]
    assert audit["raw_without_change"][0]["symbol"] == names[6]


def test_corrupt_multiplier_stops_build(tmp_path):
    write(tmp_path / "CN_securities.csv", [dict(symbol="600000.SSE")])
    write(tmp_path / "master.csv", [dict(symbol="000001.SZSE")])
    change = dict(symbol="000001.SZSE", ex="2019-04-02", prior=10, pc=9, multiplier=0.8)
    write(tmp_path / "changes.csv", [change])
    write(tmp_path / "actions.csv", [change])
    with pytest.raises(ValueError, match="Invalid reference multiplier"):
        build(
            tmp_path, tmp_path, tmp_path, tmp_path, [change["ex"]], {change["symbol"]}
        )
