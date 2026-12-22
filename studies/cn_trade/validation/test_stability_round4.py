"""Check fast block sums against direct resampling with shared row indices."""

import numpy as np
import pytest
from studies.cn_trade.validation.stability_round4 import sample_scores, sr


@pytest.mark.parametrize("n,block", [(1200, 60), (2417, 120), (2417, 20)])
def test_paired_circular_blocks(n, block):
    r = np.random.default_rng(12345).normal(size=(n, 3))
    r[:, 2] = r[:, 0]
    plan = {"seed": 20261219, "draws": 15}
    scores = sample_scores(r, block, plan)
    starts = np.random.default_rng(plan["seed"]).integers(
        0, n, (plan["draws"], (n + block - 1) // block)
    )
    for a, b in zip(scores, starts, strict=True):
        indices = (b[:, None] + np.arange(block)).ravel()[:n] % n
        np.testing.assert_allclose(a, sr(r[indices]), atol=1e-10)
        assert a[0] == a[2]
        errors = a - sr(r)
        assert np.isclose(
            np.ptp(errors), np.abs(errors[:, None] - errors[None, :]).max()
        )
