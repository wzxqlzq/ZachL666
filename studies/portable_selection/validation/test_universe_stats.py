import numpy as np
import pytest

from studies.portable_selection.experiments.cn_analysis import metrics
from studies.portable_selection.experiments.common import dump, read, write
from studies.portable_selection.experiments.universe_stats import (
    _omissions,
    _period,
    _robust,
    _windows,
    evaluate,
)


def test_omissions_recompound_and_clip_opening_peak():
    dates = ["initial", "2019-12-31", "2020-01-02", "2020-12-31", "2021-03-01"]
    levels = np.array([100.0, 110.0, 55.0, 33.0, 66.0])
    cut = _period(levels, dates, 1, 3)
    assert cut["peakday"] == "2019-12-31" and cut["lowday"] == "2020-12-31"
    assert cut["mdd"] == pytest.approx(0.70)
    dropped = {r["year"]: r for r in _omissions(levels, dates)}
    assert dropped["2020"]["total"] == pytest.approx(1.2)
    assert dropped["2020"]["mdd"] == 0.0
    assert dropped["2019"]["mdd"] == pytest.approx(0.70)
    assert _period(np.ones(3), dates, 0, 2)["sharpe"] is None


def test_trade_day_window_ends_at_last_visible_month_day():
    d = np.arange("2019-01-01", "2022-02-17", dtype="datetime64[D]")
    dates = ["initial", *d[np.is_busday(d)].astype(str).tolist()]
    levels = np.full(len(dates), 70.0)
    levels[-757] = 100.0
    windows = _windows(levels, dates)
    assert len(windows) > 1 and windows[-1]["days"] == 756
    assert windows[-1]["begin"] == dates[-756]
    assert [w["end"] for w in windows][-2:] == ["2022-01-31", "2022-02-16"]
    summary = _robust(windows, [])
    assert summary["roll_pass"] == 1.0
    assert summary["roll_max_mdd"] == pytest.approx(0.30)
    assert summary["drop_min_sharpe"] is None


def test_paired_controls_and_date_bounds(tmp_path):
    src, out = tmp_path / "book", tmp_path / "report"
    src.mkdir()
    d = np.arange("2021-12-01", "2022-05-01", dtype="datetime64[D]")
    days = d[np.is_busday(d)].astype(str).tolist()
    dump(src / "meta.json", {"days": days})
    levels = np.r_[1.0, (1 + 0.005 * np.sin(np.arange(len(days)))).cumprod()]
    levels[0] = 2.0
    levels[-1] = 0.1
    accounts, nav = [], {}
    for scenario in ("base", "delay"):
        for arm in ("index", "candidate"):
            for case in ("auction", "guard02"):
                accounts.append(dict(arm=arm, case=case, scenario=scenario))
                curve = levels.copy()
                if case == "guard02" and arm == "candidate":
                    curve[40:] *= 0.5
                nav[f"{scenario}__{arm}__{case}"] = curve
    write(src / "accounts.csv", accounts)
    np.savez(src / "nav.npz", **nav)
    results = evaluate(src, out, days[1], "index", end=days[-2])
    assert len(results["robust"]) == len(results["paired"]) == 4
    assert not results["rolling"] and not read(out / "universe_rolling.csv")
    assert {p["period"] for p in results["periods"]} == {
        "full",
        "early",
        "late",
        "2021",
        "2022",
    }
    for p in results["periods"]:
        if p["period"] == "full":
            assert p["passpair"] == int(p["arm"] == "index")
            assert p["days"] == len(days) - 2
            if p["case"] == "auction":
                assert p["sharpe"] == pytest.approx(metrics(levels[1:-1])["sharpe"])
    for p in results["paired"]:
        if p["case"] == "auction":
            assert p["sharpe"] == p["sharpe_lo"] == p["sharpe_hi"] == 0
            assert p["cagr"] == p["cagr_lo"] == p["cagr_hi"] == 0


def test_single_execution_rejected(tmp_path):
    dump(tmp_path / "meta.json", {"days": ["2023-01-03", "2023-01-04"]})
    write(tmp_path / "accounts.csv", [dict(scenario="base", arm="CSI", case="auction")])
    with pytest.raises(ValueError, match="both executions"):
        evaluate(tmp_path, tmp_path / "unused")
