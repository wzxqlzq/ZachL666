"""Offline comparison against frozen weekly Turtle controls."""

from html import escape
from pathlib import Path


def table(labels: str, rows: list[str]) -> str:
    columns = "".join(f'<th scope="col">{c}</th>' for c in labels.split())
    return (
        f'<div class="scroll"><table><thead><tr>{columns}</tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def wins(value: int | None) -> str:
    if value is None:
        return "—"
    band = (
        "high"
        if value >= 95
        else "above"
        if value > 50
        else "below"
        if value < 50
        else ""
    )
    return f'<b class="{band}">{value}</b>'


def render_breadth(
    out: Path, comparison: list[dict], distribution: list[dict], version: str
) -> None:
    css = Path(__file__).with_name("report.css").read_text(encoding="utf-8")
    css += """
    td b {display:inline-block;min-width:3em;padding:2px 8px;border-radius:4px;text-align:center}
    b.high{background:#075b55;color:white} b.above{background:#d9f0e9;color:#005b58}
    b.below{background:#fff1df;color:#884009} tr:hover{background:#f6faf9}
    summary{cursor:pointer;color:var(--teal);font-weight:600;margin-top:15px}
    nav{flex-wrap:wrap} td small{display:block}
    """
    pages = []
    for code in dict.fromkeys(r["market"] for r in comparison):
        title = {"CN": "沪深 300", "US": "纳斯达克 100"}[code]
        rows = [r for r in comparison if r["market"] == code]
        stats = {
            (r["size"], r["metric"]): r for r in distribution if r["market"] == code
        }
        sizes = sorted({r["size"] for r in rows})
        summary = []
        for n in sizes:
            ret = stats[n, "return_pct"]
            dd = stats[n, "max_drawdown_pct"]
            usage = stats[n, "average_usage_pct"]
            paired = str(ret["above_10"]) if n != 10 else "基准"
            summary.append(f"""<tr><th scope="row">{n} 只</th><td>{ret["p05"]:+.1f}%</td>
                <td>{ret["median"]:+.1f}%</td><td>{ret["p95"]:+.1f}%</td>
                <td>{dd["median"]:.1f}%</td><td>{stats[n, "sharpe"]["median"]:.2f}</td>
                <td>{usage["median"]:.1f}%</td><td>{paired}</td></tr>""")
        matrix = []
        details = []
        for name in dict.fromkeys(r["selector"] for r in rows):
            cells = []
            for r in (x for x in rows if x["selector"] == name):
                n = r["size"]
                key = f"{code}/{escape(name)}_{n}"
                cells.append(f"""<td>{wins(r["return_pct_wins"])}
                    <small>{r["return_pct"]:+.1f}% · {r["return_pct_delta"]:+.1f} pp</small></td>""")
                details.append(f"""<tr><td><a href="{key}/selections.csv">{escape(name)} · {n}</a></td>
                    <td>{r["weekly_mean"]:.1f} / {r["short_weeks"]}</td>
                    <td>{r["average_usage_pct"]:.1f}%</td>
                    <td><a href="{key}/equity_curve.csv">{r["return_pct"]:+.1f}%</a></td>
                    <td>{r["max_drawdown_pct"]:.1f}% {wins(r["max_drawdown_pct_wins"])}</td>
                    <td>{wins(r["sharpe_wins"])}</td>
                    <td>{r["pre2022_pct"]:+.1f}% {wins(r["pre2022_wins"])}</td>
                    <td>{r["since2022_pct"]:+.1f}% {wins(r["since2022_wins"])}</td></tr>""")
            matrix.append(
                f'<tr><th scope="row">{escape(name)}</th>{"".join(cells)}</tr>'
            )
        pages.append(f"""<section id="{code}"><h2>{title} · {rows[0]["weeks"]} 周</h2>
          <h3>相同候选上限，累计收益超过了多少条随机路径？</h3>
          <p>色块为严格胜出次数，分母 100。下方：策略累计收益 · 与随机中位数之差（百分点）。</p>
          {table("策略 " + " ".join(f"{n}只" for n in sizes), matrix)}
          <h3>固定随机组</h3>
          <p>收益列展示分位数，其余指标为中位数。末列是累计收益超过同编号 10 只组的次数。</p>
          {table("每周候选 收益P05 收益中位 收益P95 最大回撤 夏普 仓位 超过10只", summary)}
          <details><summary>查看回撤、分段收益及逐周名单</summary>
          <p>色块含义同上，回撤越接近零越好。2022 年前后连续持仓，不重置本金。
          点击策略查看名单，点击总收益查看权益曲线。</p>
          {table("策略·上限 周均只数/不足周数 平均仓位 总收益 最大回撤·胜出 夏普胜出 2017–2021 2022–期末", details)}
          </details></section>""")
    (out / "report.html").write_text(
        f"""<!DOCTYPE html><html lang="zh-CN">
        <meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
        <title>海龟选股 · 固定随机对照</title><style>{css}</style>
        <header><div class="wrap"><div><small>{escape(version)}</small><h1>海龟选股 · 固定随机对照</h1>
        <p>2017-01-03 至 2026-12-16 ｜ 周选股 · 55/20 日突破 · 单边佣金和滑点各 5 bp</p></div>
        <nav><a href="comparison.csv">策略对比 CSV</a><a href="random_summary.csv">随机分布 CSV</a>
        <a href="baseline.json">版本校验</a></nav></div></header><main>
        <section><h2>如何读表</h2>
        <p class="hint">橙色低于 50 次，浅绿高于 50 次，深绿至少 95 次。
        100 次是同一段市场历史下的不同抽样，不是独立的未来行情。多组比较仅作探索，不等于显著性检验。</p>
        <p>同编号的 5 / 10 / 20 / 30 / 50 只候选逐级包含。候选只影响入场，不限制持仓数。
        均线趋势按快慢均线比值降序，符合条件的股票不足时不补齐，实际股票数与仓位可能低于随机组。</p></section>
        {"".join(pages)}</main></html>""",
        encoding="utf-8",
    )
