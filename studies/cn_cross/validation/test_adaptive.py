from studies.cn_cross.experiments.adaptive import grid, rootkey, raw, fixed, stress_set


def test_coverage():
    design = grid()
    assert len(design) == 184
    assert sum(p["rule"] == "F" and p["align"] == "R" for p in design.values()) == 72
    assert all(
        ref(p) in design for ref in (rootkey, raw, fixed) for p in design.values()
    )
    assert rootkey(design["26A-30-FR"]) == "30A-25-FR"
    assert raw(design["30A-26-WH"]) == "30A-26-WR"


def test_filter():
    selected = stress_set(
        [
            dict(
                **p,
                strategy=k,
                sharpe=float(k == "30A-25-BH"),
                pre_sharpe=0,
                drawdown=-0.30,
                pre_drawdown=-0.30,
            )
            for k, p in grid().items()
        ]
    )
    assert all(
        k in selected
        for k in ("30A-25-BH", "30A-25-BR", "30A-25-FH", "30A-25-FR", "30A-26-FR")
    )
