"""A portable batch comparison, with drill-down to individual fills and CSVs."""

import json
from pathlib import Path

from plotly.offline import get_plotlyjs

from ..batch import Run
from ..config import Config
from .html import NAMES, quality_section


def render_matrix(
    directory: Path,
    config: Config,
    runs: list[Run],
    rows: list[dict],
    quality: list[dict],
) -> None:
    assets = Path(__file__).parent
    css = (assets / "report.css").read_text("utf-8") + (
        assets / "matrix.css"
    ).read_text("utf-8")
    script = (assets / "matrix.js").read_text("utf-8")
    summaries = []
    for r, row in zip(runs, rows, strict=True):
        ledger = directory / row["market"] / row["combination"] / "entitlements.csv"
        summaries.append(
            dict(**row, daily=r.daily, trades=r.trades, ledger=ledger.exists())
        )
    markets = {
        code: NAMES[code] for code in dict.fromkeys(row["market"] for row in rows)
    }
    payload = json.dumps(
        dict(
            markets=markets,
            benchmarks={r.summary["market"]: r.benchmark for r in runs if r.benchmark},
            rows=summaries,
            accounts=config.raw["markets"],
            selectors=config.raw["selectors"],
            strategies=config.raw["strategies"],
        ),
        default=str,
        ensure_ascii=False,
        allow_nan=False,
    ).replace("<", "\\u003c")
    first = config.experiments[0]
    pending = [
        NAMES[m.rules.code] for m in config.markets if m.rules.code not in markets
    ]
    warning = "、".join(pending) + " 数据不合格，已跳过。" if pending else ""
    if any(q["status"] == "WARN" for q in quality):
        warning += "部分行情有警告。缺失或零成交量时段不生成信号或成交。"
    if (directory / "data_release.json").exists():
        release = json.loads((directory / "data_release.json").read_text("utf8"))
        if release["schema"] == 2:
            warning += (
                "A 股动态前复权：原价交易估值、税前权益单列、现金足够时全额认配。"
            )
        elif release["schema"] == 3:
            warning += "纳斯达克100当前成分快照，非历史成分。拆股统一单位，税前股息于除息日入账，冲突日不撮合。"
        elif release["schema"] == 4:
            warning += (
                "历史成分重建；终止对价策略："
                + "，".join(
                    m.rules.code + ":" + m.terminal_policy for m in config.markets
                )
                + "。zero/last_mark 为压力假设，不是实际清算回款。"
            )
        else:
            warning += "已核验缓存；未解决的跨源差异保留原价。"
        if config.raw["interval"] == "1h":
            warning += "尾盘缺失时仅以当日收盘价估值。"
    note = (
        f'<p class="hint warn">{warning} <a href="#quality">查看数据质量 ↓</a></p>'
        if warning
        else ""
    )
    frequency = "日线" if config.raw["interval"] == "1d" else "小时"
    metrics = ""
    hint = ""
    if config.raw.get("benchmarks"):
        metrics = '<option value="excess_index_pct">相对指数（百分点）</option><option value="excess_equal_weight_pct">相对等权（百分点）</option>'
        hint = "指数为当地价格指数，不含分红和成本；等权为期初股票池等额预算买入持有，计入整手、费用、滑点和现金分红。超额为累计收益之差（百分点）。"
    html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>策略组合对比 · {config.start} — {config.end}</title>
    <style>{css}</style><script>{get_plotlyjs()}</script></head><body>
    <header><div class="wrap"><div><small>VN.PY　/　RESEARCH</small>
    <h1>策略组合对比</h1><p>{config.start} — {config.end}　·　{len(markets)} 个市场　·　{len(config.experiments)} 种配对　·　{len(rows)} 次回测</p></div>
    <nav><a href="#compare">横向对比</a><a href="#detail">组合明细</a><a href="#quality">数据质量</a></nav></div></header>
    <main><div id="dashboard" hidden>
    <section><div class="row"><h2>跨市场表现</h2><label>指标 <select id="metric">
    <option value="return_pct">总收益率 (%)</option><option value="max_drawdown_pct">最大回撤 (%)</option>
    <option value="sharpe">夏普比率</option><option value="win_rate_pct">胜率 (%)</option>
    {metrics}<option value="fills">成交次数</option></select></label></div>
    <p>点击数值查看对应市场和组合。市场账户独立核算，不合并不同币种。</p>
    <div id="heat" class="scroll"></div>{note}</section>
    <section id="compare"><div class="row"><h2>同市场对比</h2><div class="filters">
    <select aria-label="市场" id="market"></select><select aria-label="选股" id="selector"></select>
    <select aria-label="交易" id="strategy"></select></div></div>
    <p class="hint" id="pool"></p><div id="curve"></div><div id="ranking" class="scroll"></div>
    <p class="hint">{hint}</p>
    <p class="hint">按所选指标从高到低排序。选股差固定交易策略，对照选股 {first.selector_id}；交易差固定选股策略，对照交易 {first.strategy_id}。
    两列均为总收益差（百分点），缺少对照或指标未定义时显示 —。无成交组合仍计入对比。</p></section>
    <section id="detail"><div class="row"><h2>组合明细</h2><select aria-label="组合" id="pair"></select></div>
    <div id="facts"></div></section>
    <p class="hint">{frequency}收盘决策，下一可交易时段开盘撮合。净值按每日收盘权益计算，最大回撤按{frequency}权益计算。年化与夏普按 252 个交易日，胜率只计平仓。历史模拟不代表未来表现。</p>
    </div>{note if not rows else ""}{quality_section(quality)}</main>
    <script type="application/json" id="data">{payload}</script><script>{script}</script></body></html>"""
    (directory / "report.html").write_text(html, encoding="utf-8")
