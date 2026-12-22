"""Read-only diagnostics on 054. Same accounts, no new trading rules."""

from pathlib import Path
from itertools import groupby
import csv
import gzip
import json
import shutil
import sys
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from studies.manage import verify, digest
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.validation import metrics, pyramid_stats
from .paired import KEYS, MECHANISMS, ROOT, validate_pairs

PIN = "616cc2a7ffcede564ff1ffcdd7dd338f12dbbe625112b07754591286b26cf77a"
RISK = {"main": 0.01, "risk08": 0.008, "risk12": 0.012}


def risk_path(nav, days):
    dd = nav / np.maximum.accumulate(nav) - 1
    low = int(np.argmin(dd))
    peak = int(np.flatnonzero(dd[: low + 1] == 0)[-1])
    back = next((i for i in range(low + 1, len(dd)) if dd[i] == 0), None)
    longest = max((len(list(g)) for down, g in groupby(dd < 0) if down), default=0)
    return dict(
        peak=days[peak],
        low=days[low],
        back=days[back] if back else "",
        peak_to_back=back - peak if back else None,
        underwater_max=longest,
    ), dd


def chart(paths, days, root):
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.085,
        subplot_titles=("相对前期最高净值的跌幅", "过去 252 个交易日的年化波动率"),
    )
    buttons = []
    for j, m in enumerate(("guard02", "auction")):
        for v, col in (("main", "#006b69"), ("risk08", "#ce550d")):
            nav = paths[KEYS[0], m, v]
            r = np.diff(nav) / nav[:-1]
            _, dd = risk_path(nav, days)
            vol = np.std(
                np.lib.stride_tricks.sliding_window_view(r, 252), axis=1, ddof=1
            ) * np.sqrt(252)
            for i, x in enumerate((dd[1:], vol), 1):
                fig.add_trace(
                    go.Scatter(
                        x=days[-len(x) :],
                        y=x.tolist(),
                        name=f"风险 {RISK[v]:.1%}",
                        visible=j == 0,
                        legendgroup=v,
                        showlegend=i == 1,
                        mode="lines",
                        line=dict(color=col, width=1.7),
                        hovertemplate="%{y:.2%}",
                    ),
                    row=i,
                    col=1,
                )
        buttons.append(
            dict(
                label=["限价 +2%", "竞价基础"][j],
                method="update",
                args=[{"visible": [k // 4 == j for k in range(8)]}],
            )
        )
    fig.update_layout(
        title="30A-26-VH　｜　回撤与波动",
        template="plotly_white",
        height=680,
        hovermode="x unified",
        margin=dict(t=118, l=70, r=36, b=40),
        legend=dict(orientation="h", y=1.19, x=0.5),
        updatemenus=[
            dict(
                type="buttons",
                direction="right",
                x=0,
                xanchor="left",
                y=1.19,
                buttons=buttons,
            )
        ],
    )
    fig.update_yaxes(tickformat=".0%")
    fig.update_xaxes(showticklabels=True, tickformat="%Y-%m", hoverformat="%Y-%m-%d")
    html = fig.to_html(
        include_plotlyjs=True,
        config=dict(displaylogo=False, responsive=True),
        div_id="risk_chart",
    )
    html = html.replace("<head>", "<head><title>30A 的风险和回撤</title>").replace(
        "</body>",
        "<p style='font:16px sans-serif;color:#154258;margin:0 5%'>切换两种委托机制，拖动放大，双击复位。回撤按日末收盘净值计算。波动率按日净收益的样本标准差年化，首个完整交易年后开始显示。历史模拟来自 cn_cross 054。</p></body>",
    )
    with (root / "risk.html").open("x") as f:
        f.write(html)
    assert len(fig.data) == 8 and html.count("risk_chart") >= 2


def run(root, source):
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    assert source.resolve() == (ROOT / "054").resolve() and seal(source)[0] == PIN
    snap = root / "source"
    snap.mkdir()
    for src in (__file__, metrics.__file__, pyramid_stats.__file__):
        shutil.copyfile(src, snap / Path(src).name)
    dates = json.loads((source / "days.json").read_bytes())
    assert len(dates) == 2417 and dates == sorted(set(dates))
    days = ["initial", *dates]
    rows = read(source / "size_summary.csv")
    assert validate_pairs([dict(x, case=x["mechanism"]) for x in rows]) == set(RISK)
    paths, returns, measures, intervals = {}, {}, [], []
    with np.load(source / "curves.npz") as z:
        for x in rows:
            k, m, v = x["strategy"], x["mechanism"], x["variant"]
            name = "__".join((k, m, v))
            nav = np.r_[INITIAL, z[name]]
            paths[k, m, v] = nav
            r = np.diff(nav) / nav[:-1]
            returns[k, m, v] = r
            values = metrics.performance(nav, r)
            assert all(abs(float(x[n]) - value) < 1e-9 for n, value in values.items())
            history, dd = risk_path(nav, days)
            am = r.mean() * 252
            assert abs(am / values["vol"] - values["sharpe"]) < 1e-12
            assert np.isclose(np.prod(1 + r) ** (252 / len(r)) - 1, values["annual"])
            assert np.isclose(min(dd), values["drawdown"])
            with gzip.open(
                source / (name + "_daily.csv.gz"), "rt", encoding="utf-8-sig"
            ) as f:
                tape = list(csv.DictReader(f))
            assert [t["day"] for t in tape] == dates and np.array_equal(
                [float(t["nav"]) for t in tape], nav[1:]
            )
            gross = np.array([float(t["mv"]) / float(t["nav"]) for t in tape])
            assert abs(gross.mean() - float(x["mean_gross"])) < 1e-12
            measures.append(
                dict(
                    strategy=k,
                    case=m,
                    variant=v,
                    risk=RISK[v],
                    arithmetic=am,
                    **values,
                    mar=values["annual"] / abs(values["drawdown"]),
                    **history,
                    mean_exposure=gross.mean(),
                    mean_effective=x["mean_effective"],
                    fills=x["fills"],
                    worst_day=min(r),
                    worst_5pct_mean=np.sort(r)[: int(np.ceil(0.05 * len(r)))].mean(),
                )
            )
    write(root / "measures.csv", measures)
    for k in KEYS:
        for m in MECHANISMS:
            series = np.stack([returns[k, m, v] for v in RISK], axis=1)
            moments = metrics.sharpe(series)
            for length in metrics.BLOCKS:
                draws = pyramid_stats.resample(series, length)
                for i, v in enumerate(RISK):
                    if not i:
                        continue
                    lo, hi = np.quantile(draws[i] - draws[0], [0.025, 0.975])
                    intervals.append(
                        dict(
                            strategy=k,
                            case=m,
                            variant=v,
                            block=length,
                            sharpe_change=moments[i] - moments[0],
                            low=lo,
                            high=hi,
                        )
                    )
    write(root / "intervals.csv", intervals)
    chart(paths, days, root)
    with (root / "meta.json").open("x") as f:
        json.dump(
            dict(
                argv=sys.argv,
                origin=PIN,
                seed=metrics.SEED,
                draws=metrics.DRAWS,
                blocks=metrics.BLOCKS,
                code={p.name: digest(p) for p in snap.iterdir()},
            ),
            f,
            indent=2,
        )
    print(
        len(measures),
        "paths independently verified against daily NAV",
        len(intervals),
        "paired intervals",
    )
    for x in measures:
        if x["strategy"] == KEYS[0] and x["variant"] != "risk12":
            print(x)
    for x in intervals:
        if x["strategy"] == KEYS[0] and x["variant"] == "risk08":
            print(x)


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
