"""Render the dedicated USD margin study from audited output only."""

from pathlib import Path
import json, sys, zipfile
from .report import tab, table, num, pct, chart


def exposure(series):
    points = " ".join(
        f"{60 + 910 * i / (len(series) - 1):.2f},{216 - 100 * float(r['exposure']):.2f}"
        for i, r in enumerate(series)
    )
    ticks = "".join(
        f'<path d="M60 {216 - t} H970" stroke="#c9d4d9"/><text x="49" y="{221 - t}" text-anchor="end">{t}%</text>'
        for t in [0, 50, 100, 150, 200]
    )
    labs = "".join(
        f'<text x="{60 + 910 * i / (len(series) - 1):.2f}" y="240" text-anchor="middle">{r["date"][:7]}</text>'
        for i, r in enumerate(series)
        if i == 0
        or (
            series[i - 1]["date"][5:7] != r["date"][5:7]
            and r["date"][5:7] in ("01", "04", "07", "10")
        )
    )
    return f'<svg viewBox="0 0 1000 250" role="img" aria-label="日末仓位"><rect x="60" y="16" width="910" height="100" fill="#fff5e2"/>{ticks}{labs}<polyline points="{points}" stroke="#00796a" stroke-width="1.7" fill="none"/></svg>'


def report(run):
    read = lambda key: json.loads((run / key).read_text())
    summary = read("summary.json")
    m = read("margin_audit.json")["margin2"]
    a = read("audit.json")
    assert a["status"] == "PASS"
    details = a["scenarios"]["margin2"]
    sc = {x["name"]: x for x in summary["scenarios"]}
    c = sc["margin2"]
    years = table(run / "by_year.csv")
    series = [
        dict(date=b["date"], cash=b["margin2"], sp500=b["sp500"], equal=b["equal"])
        for b in table(run / "benchmarks.csv")
    ]
    daily = table(run / "margin2/daily.csv")
    labels = dict(
        cash="100% 现金",
        cap150="150%",
        cap180="180%",
        cap190="190%",
        cap195="195%",
        margin2="200% 主测",
        legacy2="原 365 天算法",
        stress10="滑点 10 bp",
        rate6="利率 6%",
        lag_hour="小时信号额外延迟一根",
        lag_daily="通道及 ATR 额外延迟一天",
        equal="四股等权持有",
    )

    def row(k):
        r = sc[k]
        return [
            labels[k],
            pct(r["total"]),
            pct(r["annual"]),
            pct(r["mdd"]),
            num(r["sharpe"]),
            num(r["financing"]),
            num(r["end"]),
        ]

    comparison = [row(k) for k in ("margin2", "cash", "equal")]
    ix = summary["index_daily"]
    comparison.append(
        [
            "标普 500 价格指数",
            pct(ix["total"]),
            pct(ix["annual"]),
            pct(ix["mdd"]),
            num(ix["sharpe"]),
            "—",
            num(ix["end"]),
        ]
    )
    peryear = [
        [
            y["year"] if i == 0 else y["year"] + " 至 " + summary["last"][5:],
            *[pct(y[k]) for k in ("margin2", "cash", "equal", "sp500")],
        ]
        for i, y in enumerate(years)
    ]
    positions = [
        [
            r["symbol"][3:],
            r["fills"],
            num(r["pnl"]),
            num(r["dividends"]),
            num(r["fees"]),
        ]
        for r in table(run / "margin2/attribution.csv")
    ]
    trades = [
        [
            z["symbol"][3:],
            z["opened"][:16],
            z["asof"][:16],
            z["layers"],
            z["qty"],
            num(z["pnl"]),
        ]
        for z in table(run / "margin2/trades.csv")
    ]
    sensitivity = [
        row(k)
        for k in (
            "cash",
            "cap150",
            "cap180",
            "cap190",
            "cap195",
            "margin2",
            "legacy2",
            "rate6",
            "stress10",
            "lag_hour",
            "lag_daily",
        )
    ]
    heading = "方案 累计 年化 最大回撤 夏普 融资利息 期末等值美元"
    cost = c["slippage"] + c["fees"] + c["financing"]
    html = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>V8.2 美股海龟 | 200% 购买力复测</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f1f4f6;color:#173044;font:15px/1.7 -apple-system,"PingFang SC",sans-serif;font-variant-numeric:tabular-nums}}main{{max-width:1090px;margin:auto;padding:32px 20px}}header,section{{border-radius:14px;background:white;padding:23px 30px;margin-bottom:15px}}header{{background:#112d40;color:white}}h1,h2{{margin:0 0 8px}}h2{{font-size:21px}}p{{margin:9px 0}}small{{color:#89ded0;letter-spacing:.1em}}
.metrics{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;border-top:1px solid #537286;margin-top:18px;padding-top:15px;color:#c3d7e3}}strong{{display:block;font-size:25px;color:white}}b,a{{color:#00796a}}.scroll{{overflow:auto}}table{{border-collapse:collapse;width:100%;font-size:14px;white-space:nowrap}}th,td{{text-align:right;border-bottom:1px solid #e3e9ea;padding:9px}}th,tbody tr:hover{{background:#eef5f5}}td:first-child,th:first-child{{text-align:left}}
svg{{display:block;min-width:630px;width:100%;fill:#5e7381;font-size:14px}}.note{{font-size:13px;color:#557082}}summary{{cursor:pointer;color:#00796a;font-weight:600}}@media(max-width:660px){{main{{padding:10px}}section,header{{padding:15px}}.metrics{{grid-template-columns:1fr 1fr}}h1{{font-size:24px}}}}
</style><main><header><small>FUTU TURTLE · US · {run.name}</small><h1>海龟 V8.2 · 200% 购买力复测</h1>
{summary["first"]} 至 {summary["last"]} · {summary["days"]} 个交易日 · TSLA / NVDA / LLY / AAPL
<div class="metrics"><div>累计收益<strong>{pct(c["total"])}</strong></div><div>年化收益<strong>{pct(c["annual"])}</strong></div><div>最大回撤<strong>{pct(c["mdd"])}</strong></div><div>期末净值（美元）<strong>{num(c["end"])}</strong></div></div></header>
<section><h2>200% 上限下的表现</h2><p>初始净资产 {num(c["capital"])} 美元，空仓开始。每笔买入后持仓市值上限为净值的两倍。模拟净利润 <b>{num(c["end"] - c["capital"])} 美元</b>，比现金组高 {(c["total"] - sc["cash"]["total"]) * 100:.2f} 个百分点，落后同股等权持有 {(sc["equal"]["total"] - c["total"]) * 100:.2f} 个百分点。</p>
<b>● 200% 海龟</b>　<span style="color:#c57423">● 四股等权持有</span>　<span style="color:#78899c">● 标普 500</span>
<div class="scroll">{chart(series, c["capital"])}</div>{tab(heading, comparison)}
<p class="note">折线展示每日累计收益。组合最大回撤按小时收盘计算，标普 500 价格指数按日收盘计算。等权组首日按等预算买入整股，扣除相同费用和滑点。年化用 252 日，夏普以日收益和零无风险利率计算。</p>
{tab("年度 200%海龟 现金组 四股等权 标普500", peryear)}
<p>主测最大回撤发生在 {details["mdd_from"][:10]} 至 {details["mdd_to"][:10]}。年度和区间收益已扣融资利息。</p></section>
<section><h2>仓位与融资</h2><p>买入后仓位最高 <b>{m["peak_buy"]:.2%}</b>，小时收盘仓位平均 {c["avg_exposure"]:.2%}、最高 {m["hourly_peak"]:.2%}。共 {m["above_100"]} / {m["bars"]} 个小时收盘时点超过 100%，其中 {m["over_limit"]} 个超过 200%。</p>
<div class="scroll">{exposure(daily)}</div><p class="note">图为每日收盘持仓市值 ÷ 净值，浅色区表示使用融资。买入时检查额度，价格变化引起的被动超限不自动卖出。未覆盖小时内瞬时波动。</p>
<p>计息 {m["nights"]} 个自然日，最高隔夜融资余额 {num(m["max_loan"])} 美元。按<a href="https://www.futuhk.com/cn/support/topic2_417">富途美元融资说明</a>假设年利率 4.8%，负现金按实际自然日数除以 360 计息，按月结转。日内归还不计息。用收盘现金近似融资余额，未逐笔重建交收、跨币种授信、各股抵押率、追保或强平。</p>
{tab("成本项目 美元", [["交易费用", num(c["fees"])], ["单边 5 个基点滑点", num(c["slippage"])], ["融资利息", num(c["financing"])], ["合计", num(cost)]])}
<p class="note">沿用第 004 轮<a href="https://www.futuhk.com/hans/support/topic2_283">富途香港公开固定套餐</a>，按单收佣金、平台费、交收、CAT 和分段 SEC 费用，TAF 按公开表取零。具体账户套餐和利率未核实。滑点已含在成交价中。</p></section>
<section><h2>交易和个股贡献</h2><p>共 {m["enter"]} 次首仓、{m["add"]} 次加仓、{m["stop"] + m["channel"]} 次平仓。平仓胜率 {c["win_rate"]:.2%}，单股达到 4 层共 {m["count_full"]} 轮，最多同时持有 {m["peak_stocks"]} 只，组合最高 {c["max_layers"]} 层。资金不足跳过 {c["capacity_skips"]} 次回调，同一机会可能重复检查。</p>
{tab("股票 成交笔数 融资前净损益 已含股息 已扣交易费", positions)}
<p class="note">个股和单轮损益含滑点、交易费和税前分红，未分摊组合融资利息。期末无未平仓交易。</p><details><summary>展开 {c["closed"]} 轮交易（纽约时间）</summary>{tab("股票 开仓 平仓 层数 股数 损益", trades)}</details></section>
<section><h2>额度与成本敏感性</h2>{tab(heading, sensitivity)}
<p class="note">前六组仅改变下单时的额度。其余均用 200% 上限，分别单独改变计息、利率、滑点或信号延迟。上限影响整份能否买入，收益随仓位路径改变。180% 一组在本段样本中表现较高，不能据此认定最优。</p></section>
<section><h2>复现说明</h2><p>使用富途编辑器备份 V8.2 与独立模拟账户，日志推得加仓间距 1 ATR，日线 20/10 日通道、ATR14、EMA89，每层按净值 1% 除以 2 ATR 向下取整。单股最多 4 层，组合 10 层。每天首轮准备，按已完成小时线判断，在下一时段开盘模拟成交。资金不足跳过整份。</p>
<p>Yahoo Finance 冻结快照 us_v1。交易日历、缺口过滤及前复权指标与 004 一致。四股有效小时覆盖 99.56% 至 99.83%，尾日收盘以常规交易收盘字段和 16:00 报价核对。部分富途日志的日线及小时信号存在时间差，运行时源码未能逐字节核实。使用当前四股固定名单有事后选择偏差，历史模拟无法代表实盘账单或未来收益。</p>
<p class="note">12 组账户检查通过。明细中 margin2 为主测，buy_check.csv 和 overnight.csv 分别记录逐笔买入后仓位及逐日计息。原 365 天对照与 004 融资组的订单、交易、净值和收支一致。</p></section></main></html>"""
    with (run / "report.html").open("x") as f:
        f.write(html)
    with zipfile.ZipFile(
        run / "details.zip", "x", compression=zipfile.ZIP_DEFLATED
    ) as archive:
        for p in sorted(run.rglob("*")):
            if (
                p.is_file()
                and p.suffix in (".json", ".html", ".csv", ".log", ".txt")
                and "code" not in p.relative_to(run).parts
            ):
                archive.write(p, str(p.relative_to(run)))


if __name__ == "__main__":
    report(Path(sys.argv[1]))
