"""Check independent risk/weight/stop choices and factor direction."""

from collections import Counter
import numpy as np
from studies.cn_cross.strategies.split import G, SINGLE, MODES, DIAG, CONTROL, size
from studies.cn_cross.validation import split_factors as sf


def test_axes():
    assert MODES["G111110"] == dict(
        layered=True,
        anchor=True,
        caps=[0.18, 0.05],
        risks=[0.0075, 0.0025],
        stops=[3, 1],
    )
    assert sum(sum(p["caps"]) <= 0.200000001 for p in G.values()) == 48
    assert len(CONTROL) == 6 and len(DIAG) == 6
    assert Counter(m[1::2] for m in G) == {k[1:]: 8 for k in SINGLE}
    for m, p in G.items():
        base = SINGLE["N" + m[1::2]]
        assert all(base[f] == p[f][:1] for f in ("caps", "risks", "stops"))
        assert sum(p["risks"]) <= 0.01000000001


def test_weights():
    assert size(G["G111110"], 0, 0.1, 10, 1e7, 1e7, 1e7) == (
        180000,
        180000,
        1e7,
        "fund",
    )
    assert size(G["G111110"], 1, 0.1, 10, 1e7, 1e7, 1e7) == (50000, 50000, 1e7, "fund")
    assert size(G["G111110"], 0, 1, 10, 1e7, 1e7, 1e7) == (25000, 25000, 1e7, "risk")
    assert size(G["G111110"], 1, 1, 10, 1e7, 1e7, 1e7) == (25000, 25000, 1e7, "risk")
    assert size(G["G111101"], 1, 1, 10, 1e7, 1e7, 1e7) == (12500, 12500, 1e7, "risk")
    assert size(G["G111111"], 0, 1, 10, 1e7, 1e7, 1e7) == (25000, 25000, 1e7, "risk")
    assert size(G["G111111"], 0, 1, 10, 10000, 2e7, 1e7) == (900, 25000, 1e7, "risk")
    assert size(MODES["XH31"], 0, 1, 10, 1e7, 1e7, 1e7)[0] == 45000


def test_signs(monkeypatch):
    s = np.array(
        [int(x[1]) - 0.5 * int(x[4]) + 2 * int(x[2]) * int(x[6]) for x in sf.MODES]
    )
    monkeypatch.setattr(sf, "sharpe", lambda r: s)
    monkeypatch.setattr(sf, "resample", lambda r, b: np.tile(s[:, None], (1, sf.DRAWS)))
    result = {r["factor"]: r for r in sf._contrasts("D", "all", np.ones((100, 64)))}
    assert len(result) == 21
    assert result["首仓资金"]["sharpe"] == 1
    assert result["加仓风险"]["sharpe"] == -0.5
    assert result["加仓资金×加仓止损"]["sharpe"] == 2
    assert result["首仓资金×首仓风险"]["positive"] == 0
