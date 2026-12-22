from datetime import date
import pytest
from studies.cn_trade.strategies.round12 import allocate, Stack, Lot, size


def test_caps_recalc():
    # Funding excludes the commission, affordability includes it.
    a = size("Dual", 1e6, 0.3, 10, 50025, 200, False)
    assert a["shares"] == 5000 and a["binding"] == "funding"
    assert size("Dual", 1e6, 0.3, 10, 50024, 200, False)["shares"] == 4900
    assert size("Dual", 1e6, 1, 10, 1e6, 200, False)["shares"] == 2500
    assert size("Layer", 1e6, 1, 10, 1e6, 200, True)["shares"] == 200
    assert size("C", 1e6, 1, 10, 1e6, 200, False)["shares"] == 200
    assert size("Dual", 0.8e6, 1, 10, 1e6, 4000, True)["shares"] == 2000
    assert size("Layer", 1e6, 0.3, 10, 990, 200, False)["shares"] == 0


def test_layer_exits():
    d = date(2020, 2, 3)
    st = Stack(
        d,
        1,
        200,
        100,
        15,
        lots=[
            Lot(1, d, 100, 1000, 8),
            Lot(2, d, 200, 2400, 10),
            Lot(3, d, 400, 6000, 13),
        ],
    )
    st.exit_signals(d, None, 10, True)
    assert [t.number for t in st.lots if t.signal] == [2, 3]
    assert not st.can_add(20)
    st.lots = st.lots[:1]
    st.reduced = True
    assert not st.can_add(20)
    st.exit_signals(d, "breakdown", 14, True)
    assert st.lots[0].signal == d


def test_equal_and_simultaneous_stops():
    d = date(2020, 2, 3)
    st = Stack(
        d, 1, 200, 100, 15, lots=[Lot(1, d, 100, 1000, 8), Lot(2, d, 200, 2400, 10)]
    )
    assert st.can_add(15.5) and not st.can_add(15.49999)
    st.exit_signals(d, "percent_trail", 10, True)
    assert all(t.reason == "percent_trail" for t in st.lots)


def test_corporate_action():
    d = date(2020, 2, 3)
    st = Stack(
        d, 1, 200, 100, 15, lots=[Lot(1, d, 100, 1000, 8), Lot(2, d, 200, 2400, 10)]
    )
    st.rebase(0.9, 31, 10.01, 0)
    assert st.blocked and not st.can_add(20)
    assert [x.qty for x in st.lots] == [110, 221]
    assert sum(x.div for x in st.lots) == pytest.approx(10.01)
    assert [x.stop for x in st.lots] == [7.2, 9.0]
    assert allocate(1, [100, 100, 100]) == [1, 0, 0]


def test_same_parsed_configuration_for_all_accounts():
    from studies.cn_trade.experiments.round12 import settings
    from vnpy_research.config import parse_config

    cfg = parse_config(settings())
    assert cfg.strategy.risk_per_trade == 0.005
    assert cfg.markets[0].initial_cash == 10000000
