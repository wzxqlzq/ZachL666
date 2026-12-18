"""Plot all observed risk/return outcomes, without a fitted distribution."""

from html import escape
from pathlib import Path
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs
from .html import table


def render_random(
    out: Path,
    spec: dict,
    stats: list[dict],
    comparisons: list[dict],
    samples: dict[str, list[dict]],
) -> None:
    cfg = spec["config"]
    css = Path(__file__).with_name("report.css").read_text()
    sections = []
    for code, group in samples.items():
        title = {"CN": "沪深 300", "US": "纳斯达克 100"}[code]
        summary = {i["metric"]: i for i in stats if i["market"] == code}
        by_key = {
            (i["selector"], i["metric"]): i for i in comparisons if i["market"] == code
        }
        fig = go.Figure()
        tip = "累计收益 %{y:.2f}%<br>最大回撤 %{x:.2f}%<extra>%{fullData.name}</extra>"
        fig.add_scatter(
            x=[float(s["max_drawdown_pct"]) for s in group],
            y=[float(s["return_pct"]) for s in group],
            text=[s["trial"] for s in group],
            name="随机选股",
            mode="markers",
            marker=dict(size=8, color="#8296ae", opacity=0.6),
            hovertemplate="试验 #%{text}<br>" + tip,
        )
        rows = []
        for key, sel in cfg["selectors"].items():
            if (key, "return_pct") not in by_key:
                continue
            gain = by_key[key, "return_pct"]
            dd = by_key[key, "max_drawdown_pct"]
            sharpe = by_key.get((key, "sharpe"), {})
            usage = by_key[key, "average_usage_pct"]
            label = {
                "low_volatility": "低波动",
                "momentum": "动量",
                "near_high": "接近高点",
                "trend": "均线趋势",
                "fixed": "全部成分",
            }[sel["name"]]
            name = f"{label} · {key}"
            fig.add_scatter(
                x=[dd["value"]],
                y=[gain["value"]],
                name=name,
                mode="markers",
                marker=dict(
                    size=13,
                    symbol="diamond" if gain["same_count"] else "x",
                    line=dict(color="white", width=1),
                ),
                hovertemplate=tip,
            )
            rows.append(
                [
                    name,
                    sel.get("top_n", "不限"),
                    gain["value"],
                    gain["random_below"],
                    dd["value"],
                    dd["random_below"],
                    sharpe.get("value"),
                    sharpe.get("random_below"),
                    usage["value"],
                ]
            )
        fig.add_hline(
            y=summary["return_pct"]["p95"],
            line_dash="dot",
            line_color="#a65723",
            annotation_text="随机收益 P95",
            annotation_position="top left",
        )
        fig.update_layout(
            template="plotly_white",
            height=440,
            margin=dict(l=15, r=20, t=30, b=15),
            legend=dict(orientation="h", y=-0.20),
            xaxis_title="最大回撤 (%) → 越右回撤越小",
            yaxis_title="累计收益 (%)",
            colorway=[
                "#8296ae",
                "#1568bb",
                "#a45113",
                "#007966",
                "#7844bf",
                "#da4561",
                "#2b3944",
            ],
        )
        chart = fig.to_html(
            full_html=False,
            include_plotlyjs=False,
            config={"responsive": True, "displaylogo": False},
        )
        comparison = table(
            "选股 候选 收益% 收益胜出 回撤% 回撤胜出 夏普 夏普胜出 平均仓位%", rows
        )
        dist = table(
            "随机组 平均 最低 P05 中位数 P95 最高",
            [
                [
                    label,
                    *[
                        summary[k][p]
                        for p in ("mean", "p00", "p05", "p50", "p95", "p100")
                    ],
                ]
                for k, label in [
                    ("return_pct", "累计收益 %"),
                    ("max_drawdown_pct", "最大回撤 %"),
                    ("sharpe", "夏普"),
                    ("average_usage_pct", "平均仓位 %"),
                ]
                if k in summary
            ],
        )
        links = "　".join(
            f'<a href="{code}_{path}.csv">{label} ↓</a>'
            for path, label in (
                ("trials", "试验指标"),
                ("selections", "每周名单"),
                ("equity", "每日权益"),
            )
        )
        sections.append(f"""<section><div class="row"><h2>{title}</h2><small>{links}</small></div>
        <p>每个灰点是一条独立抽样路径。菱形代表同数量选股，叉号表示候选数不同的参照。点击图例可隐藏系列。</p>
        {chart}{comparison}<h3>随机组分布</h3>{dist}</section>""")
    html = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>海龟 · 随机选股对照</title><style>{css}</style><script>{get_plotlyjs()}</script>
    <header><div class="wrap"><div><small>VN.PY　/　RESEARCH</small><h1>海龟 · 随机选股对照</h1>
    <p>{escape(cfg["start"])} — {escape(cfg["end"])}　·　每周抽 {spec["count"]} 只　·　每市场 {spec["runs"]} 次　·　主种子 {spec["seed"]}</p></div></div></header>
    <main><section><h2>如何读图</h2><p>越靠右上，收益越高、回撤越小。“胜出”是该指标严格好于多少条随机路径，并非交易胜率。相同历史下重复抽股，未匹配换手或资金占用，不代表未来表现。</p></section>
    {"".join(sections)}</main></html>"""
    (out / "report.html").write_text(html, encoding="utf-8")
