"""Offline Chinese portfolio report. Local wall time on intraday plots."""

from collections.abc import Iterable
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any

import plotly.graph_objects as go
from plotly.offline import get_plotlyjs

from ..config import Config
from ..data import History
from ..engine import Result

NAMES = {"CN": "A 股", "HK": "港股", "US": "美股"}
COLORS = {"CN": "#007f73", "HK": "#be721d", "US": "#495bc2"}


def fmt(v: Any) -> str:
    if v is None:
        return "—"
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M")
    return f"{v:,.2f}" if isinstance(v, float) else escape(str(v))


def table(head: str, rows: Iterable[Iterable[Any]]) -> str:
    titles = "".join(f"<th>{s}</th>" for s in head.split())
    body = "".join(
        "<tr>" + "".join(f"<td>{fmt(v)}</td>" for v in row) + "</tr>" for row in rows
    )
    if not body:
        return '<p class="hint">本期无记录</p>'
    return f'<div class="scroll"><table><thead><tr>{titles}</tr></thead><tbody>{body}</tbody></table></div>'


def chart(lines: list[dict], height: int = 300) -> str:
    fig = go.Figure(lines)
    fig.update_layout(
        height=height,
        margin=dict(l=14, r=12, t=12, b=10),
        hovermode="x unified",
        template="plotly_white",
        font=dict(color="#536b78", size=12),
        legend=dict(orientation="h", y=-0.18),
        separators=".,",
        xaxis=dict(showgrid=False),
        yaxis=dict(gridcolor="#edf1f2", tickformat=",.2f"),
    )
    return str(
        fig.to_html(
            full_html=False,
            include_plotlyjs=False,
            config={"responsive": True, "displaylogo": False, "scrollZoom": False},
        )
    )


def line(name: str, x: list, y: list, color: str) -> dict:
    return dict(name=name, x=x, y=y, mode="lines", line=dict(width=2, color=color))


def market_section(result: Result, history: History, stats: dict) -> str:
    cfg = result.config
    code = cfg.rules.code
    acc = result.account
    currency = cfg.rules.currency
    parts = [
        f'<section id="{code}"><div class="row"><h2>{NAMES[code]} · {currency}</h2>'
        f"<small>{cfg.rules.tz} · 单边费率 {cfg.execution.commission_bps} bp · 滑点 {cfg.execution.slippage_bps} bp</small></div>"
    ]
    parts.append(
        table(
            "期末权益 已实现盈亏 未平仓盈亏 佣金 分红 平均持仓天数 平均仓位(%) 陈旧估值时段",
            [
                [
                    stats[k]
                    for k in (
                        "final_equity",
                        "realized_pnl",
                        "open_pnl",
                        "commission",
                        "dividends",
                        "average_holding_days",
                        "average_usage_pct",
                        "stale_slots",
                    )
                ]
            ],
        )
    )
    daily = {p["time"].date(): p for p in acc.curve}
    if history.pit:
        parts.append(
            f'<p class="hint">历史成分重建；终止对价策略：{result.config.terminal_policy}。zero/last_mark 为压力假设，不是实际清算回款。</p>'
        )
    elif history.index_name == "NDX":
        parts.append(
            '<p class="hint">纳斯达克100当前成分快照，非历史成分。拆股统一单位；现金股息按除息日税前入账。</p>'
        )
    if history.index:
        parts.append(
            table(
                "价格指数 指数收益(%) 等权持有(%) 对指数超额(百分点) 对等权超额(百分点)",
                [
                    [
                        stats[k]
                        for k in (
                            "index",
                            "index_return_pct",
                            "equal_weight_return_pct",
                            "excess_index_pct",
                            "excess_equal_weight_pct",
                        )
                    ]
                ],
            )
        )
        parts.append(
            f'<p class="hint"><a href="{code}/benchmarks.csv">基准净值 ↓</a> · 等权含成本与分红，价格指数不含。</p>'
        )
    parts.append(
        '<p class="hint">'
        + (
            "按生效日使用成分表。"
            if cfg.membership
            else "固定样本回溯，存在幸存者偏差。"
        )
        + "</p>"
    )
    parts.append(
        chart(
            [
                line(label, list(daily), [p[key] for p in daily.values()], color)
                for key, label, color in (
                    ("equity", "权益", COLORS[code]),
                    ("cash", "现金", "#94a8ac"),
                    ("market_value", "持仓市值", "#cd8932"),
                )
            ],
            260,
        )
    )
    parts.append(
        "<h3>个股贡献与交易点</h3><p>展开标的可查看小时收盘价和实际模拟成交点，时间为交易所当地时间。</p>"
    )
    for symbol in cfg.lots:
        trades = [t for t in acc.trades if t["symbol"] == symbol]
        pnl = sum(t["net_pnl"] for t in trades)
        title = f"{symbol}　{len(trades)} 笔持仓　净盈亏 {pnl:+,.2f} {currency}"
        slots = [slot for session in history.sessions.values() for slot in session]
        observations = [history.execution_bar(symbol, s.start) for s in slots]
        lines = [
            line(
                "小时收盘",
                [s.end.replace(tzinfo=None) for s in slots],
                [bar.close_price if bar else None for bar in observations],
                COLORS[code],
            )
        ]
        for side, label, icon, color in (
            ("BUY", "买入", "triangle-up", "#078269"),
            ("SELL", "卖出", "triangle-down", "#c34d39"),
        ):
            orders = [
                o
                for o in result.orders
                if o.symbol == symbol and o.side == side and o.filled
            ]
            lines.append(
                dict(
                    name=label,
                    mode="markers",
                    x=[o.time.replace(tzinfo=None) for o in orders if o.time],
                    y=[o.fill_price for o in orders],
                    marker=dict(symbol=icon, color=color, size=11),
                )
            )
        parts.append(
            f"<details><summary>{escape(title)}</summary>{chart(lines)}</details>"
        )
    parts.append(
        "<h3>交易与期末持仓</h3>"
        + table(
            "标的 状态 股数 入场时间 入场价 固定止损 离场时间 末价/卖价 净盈亏 收益(%)",
            (
                [
                    t["symbol"],
                    "已平仓" if t["exit_time"] else "持仓",
                    t["shares"],
                    t["entry_time"],
                    t["entry_price"],
                    t["stop"],
                    t["exit_time"],
                    t["last_price"],
                    t["net_pnl"],
                    t["return_pct"],
                ]
                for t in acc.trades
            ),
        )
    )
    parts.append(
        "<details><summary>信号与委托明细（含拒单及到期）</summary>"
        + table(
            "标的 信号时间 方向 触发条件 信号价 阈值 ATR 建议股数 状态 成交时间 成交股数 成交价 原因",
            (
                [
                    s.symbol,
                    s.time,
                    s.side,
                    s.reason,
                    s.price,
                    s.channel,
                    s.atr,
                    s.requested,
                    o.status,
                    o.time,
                    o.filled,
                    o.fill_price,
                    o.reason,
                ]
                for s, o in zip(result.signals, result.orders, strict=True)
            ),
        )
        + "</details>"
    )
    parts.append("</section>")
    return "".join(parts)


def render(
    directory: Path,
    config: Config,
    results: list[tuple[Result, History, dict]],
    quality: list[dict],
) -> None:
    css = Path(__file__).with_name("report.css").read_text(encoding="utf-8")
    nav = "".join(
        f'<a href="#{r.config.rules.code}">{NAMES[r.config.rules.code]}</a>'
        for r, _, _ in results
    )
    cfg = config.strategy
    parts = [
        f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>海龟策略 · {config.start} — {config.end}</title><style>{css}</style>
    <script>{get_plotlyjs()}</script></head><body><header>
    <div class="wrap"><div><small>VN.PY　/　RESEARCH</small>
    <h1>海龟策略 · 组合回测</h1><p>{config.start} — {config.end}　·　日线通道 / 小时确认</p></div>
    <nav>{nav}<a href="#quality">数据质量</a></nav></div></header><main>"""
    ]
    warnings = [q for q in quality if q["status"] != "OK"]
    if warnings:
        blocked = sorted({q["market"] for q in warnings if q["status"] == "BLOCKED"})
        msg = f"未通过检查的市场：{', '.join(blocked)}。" if blocked else ""
        parts.append(
            f'<p class="hint warn">{msg}{len(warnings)} 组行情有异常记录。缺失时段不交易，持仓沿用最近有效价格。'
            '<a href="#quality">查看明细 ↓</a></p><br>'
        )
    parts.append('<div class="cards">')
    comparison = []
    for r, _, stats in results:
        code = stats["market"]
        ret = stats["return_pct"]
        sign = "neg" if ret < 0 else "pos"
        parts.append(f"""<a class="card" style="--accent:{COLORS[code]}" href="#{code}">
        <div class="row"><strong>{NAMES[code]} · {stats["currency"]}</strong><small>{len(r.config.lots)} 只标的 ↘</small></div>
        <b class="{sign}">{ret:+.2f}%</b><small>最大回撤 {stats["max_drawdown_pct"]:.2f}%　·　{stats["fills"]} 次成交</small></a>""")
        series = {
            p["time"].date(): p["equity"] / r.config.initial_cash
            for p in r.account.curve
        }
        comparison.append(
            line(NAMES[code], list(series), list(series.values()), COLORS[code])
        )
    parts.append(
        "</div><section><h2>组合净值</h2><p>起始净值 1.00 · 按本地交易日收盘权益计算，币种间不合并。</p>"
    )
    if comparison:
        parts.append(chart(comparison, 340))
        parts.append(
            table(
                "市场 总收益(%) 年化(%) 最大回撤(%) 夏普 胜率(%) 盈亏比 已平仓 未平仓 信号 拒单",
                (
                    [
                        s[k]
                        for k in (
                            "market",
                            "return_pct",
                            "annualized_pct",
                            "max_drawdown_pct",
                            "sharpe",
                            "win_rate_pct",
                            "payoff_ratio",
                            "closed",
                            "open",
                            "signals",
                            "rejected",
                        )
                    ]
                    for _, _, s in results
                ),
            )
        )
    parts.append(f"""<p class="hint">前 {cfg.entry_window} 日高点入场 / 前 {cfg.exit_window} 日低点离场 ·
        ATR{cfg.atr_window} × {cfg.stop_atr_multiple} 固定止损 · 单笔风险 {cfg.risk_per_trade:.2%} · 下一根可交易 K 线开盘撮合。
        年化和夏普按 252 个交易日、无风险利率为零计算，最大回撤按小时权益计算。胜率、盈亏比和持仓天数只统计平仓交易。
        不含实际券商税费明细或人工执行延迟，历史模拟不代表未来表现。</p></section>""")
    parts.extend(market_section(r, h, s) for r, h, s in results)
    parts.append(quality_section(quality))
    parts.append("""</main><script>document.querySelectorAll("details").forEach(d=>{
        d.addEventListener("toggle",()=>{if(d.open)d.querySelectorAll(".js-plotly-plot").forEach(p=>Plotly.Plots.resize(p))})
        })</script></body></html>""")
    report = "".join(parts)
    if config.raw["interval"] == "1d":
        report = (
            report.replace("小时确认", "日线确认")
            .replace("小时收盘", "日线收盘")
            .replace("按小时权益", "按日线权益")
        )
    (directory / "report.html").write_text(report, encoding="utf-8")


def quality_section(quality: list[dict]) -> str:
    parts: list[str] = []
    warnings = [q for q in quality if q["status"] != "OK"]
    parts.append(
        '<section id="quality"><h2>数据质量</h2><p>日线含预热期。明细时间为当地 K 线起始时间。</p>'
    )
    parts.append(
        table(
            "市场 标的 周期 预期 有效 可交易 覆盖率 连续缺失交易日 跨源或周期差异 状态",
            (
                [
                    q["market"],
                    q["symbol"],
                    q["interval"],
                    q["expected"],
                    q["valid"],
                    q.get("tradable", "—"),
                    f"{q['coverage']:.2%}",
                    q["longest_gap_days"],
                    q.get("conflicts", 0),
                    q["status"],
                ]
                for q in quality
            ),
        )
    )
    for q in warnings:
        parts.append(
            f'<p class="hint warn">{fmt(q["symbol"])} · {fmt(q["interval"])}　{fmt(q["notes"])} {fmt(q["missing"])}</p>'
        )
    return "".join(parts) + "</section>"
