import pytest
from .paired import executions, validate_pairs, KEYS, policy
from .neighbours import parameters, VARIANTS, PairedBook


def test_cn_pair():
    for code in ("HK", "US", "", None):
        with pytest.raises(ValueError):
            executions(code)
    engines = executions("CN")
    assert list(engines) == ["auction", "guard02"]
    assert [e.guard for e in engines.values()] == [None, 2]
    assert not any(e.hindsight for e in engines.values())
    engines.pop("auction")
    assert len(executions("CN")) == 2
    with pytest.raises(ValueError):
        PairedBook.buys_before_open(None, None, None, {})


def test_incomplete_scenarios():
    rows = [
        dict(strategy=k, case=m, variant=v)
        for k in KEYS
        for m in executions("CN")
        for v in VARIANTS
    ]
    assert validate_pairs(rows) == set(VARIANTS)
    for bad in (
        [],
        rows[1:],
        rows + [rows[1]],
        rows + [dict(rows[0], case="known_open")],
    ):
        with pytest.raises(ValueError):
            validate_pairs(bad)


@pytest.mark.parametrize("k", KEYS)
def test_one_change(k):
    p, pool, risk = parameters(k, "main")
    assert (p, pool, risk) == (policy(k), "cap_v1", 0.01)
    for variant in VARIANTS[1:]:
        q, other, r = parameters(k, variant)
        assert ((other != pool) + (r != risk) + sum(p[key] != q[key] for key in p)) == 1
    with pytest.raises(ValueError):
        parameters(k, "mixed")
