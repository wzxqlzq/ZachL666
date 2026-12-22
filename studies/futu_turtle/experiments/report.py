"""Generate a self-contained Chinese report and a portable CSV archive."""

import csv, json, sys, zipfile, math
from pathlib import Path
from .market import rows


def table(p):
    with p.open() as f:
        return list(csv.DictReader(f))


def num(x):
    return f"{float(x):,.2f}"


def pct(x):
    return f"{float(x):+.2%}"


def tab(headers, data):
    return (
        '<div class="scroll"><table><thead><tr>'
        + "".join("<th>" + h + "</th>" for h in headers.split())
        + "</tr></thead><tbody>"
        + "".join(
            "<tr>" + "".join("<td>" + str(v) + "</td>" for v in row) + "</tr>"
            for row in data
        )
        + "</tbody></table></div>"
    )


def chart(series, capital):
    lines = [("equal", "#c57423"), ("sp500", "#78899c"), ("cash", "#00796a")]

    def v(x):
        return (float(x) / capital - 1) * 100

    high = math.ceil(max(v(r[k]) for k, _ in lines for r in series) / 10) * 10
    low = math.floor(min(v(r[k]) for k, _ in lines for r in series) / 10) * 10
    x = lambda i: 60 + 910 * i / (len(series) - 1)
    y = lambda z: 18 + 265 * (high - z) / (high - low)
    svg = '<svg viewBox="0 0 1000 326" role="img" aria-label="每日收盘累计收益折线图">'
    for z in range(low, high + 1, 10):
        color = "#9baec0" if z == 0 else "#e6ebef"
        svg += f'<path d="M60 {y(z)} H970" stroke="{color}" fill="none"/><text x="49" y="{y(z) + 5}" text-anchor="end">{z}%</text>'
    for i, r in enumerate(series):
        if not i or (
            r["date"][5:7] in ("01", "04", "07", "10")
            and series[i - 1]["date"][5:7] != r["date"][5:7]
        ):
            svg += (
                f'<text x="{x(i)}" y="311" text-anchor="middle">{r["date"][:7]}</text>'
            )
    for k, c in lines:
        points = " ".join(
            f"{x(i):.2f},{y(v(row[k])):.2f}" for i, row in enumerate(series)
        )
        thick = 2.9 if k == "cash" else 1.9
        svg += f'<polyline points="{points}" fill="none" stroke="{c}" stroke-width="{thick}" stroke-linejoin="round"/>'
    return svg + "</svg>"


def report(run):
    info = json.loads((run / "summary.json").read_text())
    audit = json.loads((run / "audit.json").read_text())
    assert audit["status"] == "PASS"
    sc = {a["name"]: a for a in info["scenarios"]}
    c = sc["cash"]
    e = sc["equal"]
    ix = info["index_daily"]
    series = table(run / "benchmarks.csv")
    year = table(run / "by_year.csv")
    label = dict(
        cash="海龟 · 现金",
        equal="四股等权持有",
        margin2="海龟 · 买入上限 2 倍",
        no_slip="无滑点",
        stress10="滑点 10 bp",
        waiver="免佣金",
        tiered="阶梯平台费",
        gross="免费用及滑点重跑",
        lag_hour="小时信号多滞后一根",
        lag_daily="通道及 ATR 多滞后一天",
        taf="转嫁 TAF",
        default05="代码默认间隔 0.5 ATR",
    )
    layer_rows = []
    for k in ("cash", "margin2", "default05"):
        orders = table(run / k / "orders.csv")
        trades_by_group = table(run / k / "trades.csv")
        holdings = table(run / k / "equity_curve.csv")
        peak = max(
            sum(int(r[s]) > 0 for s in ("TSLA", "NVDA", "LLY", "AAPL"))
            for r in holdings
        )
        layer_rows.append(
            [
                label[k],
                sum(o["reason"] == "enter" for o in orders),
                sum(o["reason"] == "add" for o in orders),
                sum(t["layers"] == "4" for t in trades_by_group),
                max(int(t["layers"]) for t in trades_by_group),
                sc[k]["max_layers"],
                peak,
            ]
        )
    fields = ["total", "annual", "mdd"]
    main = [
        [
            label[k],
            *[pct(sc[k][f]) for f in fields],
            num(sc[k]["sharpe"]),
            num(sc[k]["end"]),
        ]
        for k in ("cash", "equal", "margin2")
    ]
    main.append(
        [
            "标普 500 价格指数",
            *[pct(ix[f]) for f in fields],
            num(ix["sharpe"]),
            num(ix["end"]),
        ]
    )
    yr = [
        [
            r["year"] if i == 0 else r["year"] + " 至 " + info["last"][5:],
            *[pct(r[k]) for k in ("cash", "equal", "sp500", "margin2")],
        ]
        for i, r in enumerate(year)
    ]
    hold = {
        a["symbol"]: float(a["pnl"]) for a in table(run / "equal" / "attribution.csv")
    }
    dist = []
    for a in table(run / "cash" / "attribution.csv"):
        t = a["symbol"]
        net = float(a["pnl"])
        dist.append(
            dict(
                ticker=t[3:],
                fills=int(a["fills"]),
                strategy=net,
                equal=hold[t],
                difference=net - hold[t],
            )
        )
    assert abs(sum(z["difference"] for z in dist) - (c["end"] - e["end"])) < 0.001
    rows(run / "relative_pnl.csv", dist)
    worst = min(dist, key=lambda r: r["difference"])
    att = [
        [
            z["ticker"],
            z["fills"],
            num(z["strategy"]),
            num(z["equal"]),
            num(z["difference"]),
        ]
        for z in dist
    ]
    detail = [
        [
            label[k],
            pct(s["total"]),
            pct(s["mdd"]),
            s["fills"],
            num(s["fees"]),
            num(s["slippage"]),
            num(s["financing"]),
        ]
        for k, s in sc.items()
        if k != "equal"
    ]
    trades = table(run / "cash" / "trades.csv")
    trade_rows = [
        [
            a["symbol"][3:],
            a["opened"][:16],
            a["asof"][:16],
            a["layers"],
            a["qty"],
            num(a["pnl"]),
            pct(a["ret"]),
        ]
        for a in trades
    ]
    chk = info["checks"]
    quality = table(run / "data_quality.csv")
    cov = [float(a["coverage"]) for a in quality if a["period"] == "1h"]
    spread = (e["total"] - c["total"]) * 100
    draw = audit["scenarios"]["cash"]
    fees = audit["commission_breakdown"]
    page = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>海龟 V8.2 · 美股回测 {run.name}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f1f4f6;color:#15293b;font:15px/1.65 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;font-variant-numeric:tabular-nums}}
main{{max-width:1080px;margin:auto;padding:36px 24px 70px}}header,section{{padding:25px 32px;border-radius:14px;background:white;margin:0 0 17px}}header{{background:#112d40;color:#fff}}header p{{color:#d5e4e9}}
header small{{letter-spacing:.12em;color:#77daca}}h1{{font-size:32px;margin:.25em 0}}h2{{font-size:21px;margin:0 0 .6em}}p{{margin:.6em 0}}b{{color:#007467}}.metrics{{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;border-top:1px solid #486375;margin-top:20px;padding-top:16px}}.metrics span{{display:block;font-size:26px;font-weight:600}}.metrics div{{color:#c9dce6}}.metrics span{{color:white}}
.scroll{{overflow:auto}}table{{border-collapse:collapse;width:100%;white-space:nowrap;font-size:14px}}td,th{{text-align:right;padding:10px 12px;border-bottom:1px solid #e6ebef}}td:first-child,th:first-child{{text-align:left}}th{{background:#f1f5f7;font-weight:500;color:#52687a}}tr:hover td{{background:#f2faf9}}svg{{display:block;width:100%;min-width:615px;font-size:14px;fill:#617789}}
.note{{color:#536b7b;font-size:13px}}a{{color:#007568}}summary{{cursor:pointer;font-weight:600}}.legend{{display:flex;gap:20px;flex-wrap:wrap;font-weight:600;font-size:14px}}
@media(max-width:660px){{main{{padding:12px}}header,section{{padding:18px}}.metrics{{grid-template-columns:1fr 1fr}}h1{{font-size:25px}}}}@media print{{body,main{{background:white;padding:0}}section{{break-inside:avoid}}details{{display:none}}header{{print-color-adjust:exact}}}}
</style><main><header><small>FUTU TURTLE &nbsp; / &nbsp; US &nbsp; / &nbsp; {run.name}</small>
<h1>海龟 V8.2 美股回测 · 加仓间距 1 ATR</h1><p>{info["first"]} 至 {info["last"]} · {info["days"]} 个交易日 · TSLA / NVDA / LLY / AAPL</p>
<div class="metrics"><div>现金组净收益<span>{pct(c["total"])}</span></div><div>等权持有收益<span>{pct(e["total"])}</span></div><div>现金组最大回撤<span>{pct(c["mdd"])}</span></div><div>期末权益 · USD<span>{num(c["end"])}</span></div></div></header>
<section><h2>累计收益</h2><p>初始资金 {num(c["capital"])} 美元。海龟现金组比同股等权持有低 <b>{spread:.2f} 个百分点</b>，期末相差 {num(e["end"] - c["end"])} 美元。交易费与滑点合计 {num(audit["cost"])} 美元，无法解释全部差距。</p>
<div class="legend"><span style="color:#00796a">● 海龟现金组</span><span style="color:#c57423">● 四股等权持有</span><span style="color:#657d97">● 标普 500</span></div>
<div class="scroll">{chart(series, c["capital"])}</div>
{tab("方案 累计收益 年化收益 最大回撤 夏普 期末等值美元", main)}
<p class="note">折线按每日收盘绘制。策略和等权回撤按小时收盘计算，价格指数按日收盘计算且不含分红。等权只在首日一次买入，计入整股约束、交易费及滑点。年化按 252 日计算，夏普使用日收益和零无风险利率。</p>
{tab("年份 海龟现金 等权持有 标普500 融资情景", yr)}</section>
<section><h2>阶梯加仓与持仓上限</h2>
<p>从 2026-12-15 实盘启动日志复核。苹果与礼来两组记录均满足（下一加仓线 − 止损线）÷ ATR = 3，扣除止损 2 ATR 后，加仓间距为 1 ATR。003 使用编辑器默认的 0.5 ATR，此处将其作为对照。</p>
{tab("方案 首仓次数 加仓次数 达到4层的轮数 单股峰值层数 组合峰值层数 同持股票峰值", layer_rows)}
<p class="note">首仓占一层，单股最多再加三次，四股共享十层多头额度。每股每次回调最多加一层，按净值的 1% 除以两倍 ATR 向下取整股。没有单独设置同时持股只数上限，实际还受购买力约束。</p></section>
<section><h2>差距来自哪些股票</h2><p>相对等权贡献最低的是 <b>{worst["ticker"]}</b>。两种方案在这只股票上的损益相差 {num(abs(worst["difference"]))} 美元。以下金额包含买卖费用、滑点、税前股息和期末持仓市值。</p>
{tab("股票 海龟成交笔数 海龟损益 等权损益 海龟减等权", att)}
<p>海龟现金组完成 {c["closed"]} 轮交易，胜率 {c["win_rate"]:.1%}，期末未平仓 {c["open"]} 轮。平均投入 {c["avg_exposure"]:.1%}。最大回撤从 {draw["mdd_from"][:10]} 到 {draw["mdd_to"][:10]}。资金不足等原因跳过买入 {c["capacity_skips"]} 次，同一机会可能重复检查。</p>
<details><summary>展开逐轮交易 · 纽约时间</summary>{tab("股票 开仓 退出 层数 股数 净损益 相对投入", trade_rows)}</details></section>
<section><h2>成本和敏感性</h2><p>现金组显性费用 {num(c["fees"])} 美元，其中佣金 {num(fees["commission"])}、平台费 {num(fees["platform"])}、交收 {num(fees["settlement"])}、SEC {num(fees["sec"])}、CAT {num(fees["cat"])}。另计单边 5 个基点滑点共 {num(c["slippage"])} 美元。</p>
<p>保持每笔成交的时间和股数不变，加回上述成本后收益为 <b>{pct(audit["frozen_gross"])}</b>。下表每一行都从头重算仓位。净值改变会影响整股取整和可买数量，因此零成本重跑可能产生不同交易，不能用来直接相减估算成本。</p>
{tab("测试条件 累计收益 最大回撤 成交笔数 费用 滑点 利息", detail)}
<p class="note">按富途香港公开固定套餐估算，未核对个人账单。佣金每股 0.0049 美元、最低 0.99。平台每股 0.005、最低 1。交收每股 0.003，CAT 每股 0.000003，按项向上取美分。SEC 按两次调费分段，TAF 主组按公开表取零，另测转嫁情景。2 倍仅为下单购买力假设，按年 4.8% 估算融资利息，未模拟强平。</p>
<p class="note"><a href="https://www.futuhk.com/hans/support/topic2_283">富途美股收费</a> · <a href="https://www.futuhk.com/cn/support/topic2_417">融资利率</a> · <a href="https://www.sec.gov/rules-regulations/fee-rate-advisories/2025-2">SEC 2025</a> · <a href="https://www.sec.gov/rules-regulations/fee-rate-advisories/2026-2">SEC 2026</a></p></section>
<section><h2>复现范围与数据质量</h2>
<p>直接执行 2026-12-16 备份的富途编辑器 V8.2 源码，首行仍写 V8.1。运行日志核对了标的、风险与层数，运行快照无法逐字节核实。空仓开始，按 20/10 日通道、14 日 ATR、89 日 EMA 做多，单份风险 1%，2 ATR 止损，加仓间距按日志推算为 1 ATR，每股最多 4 层、共 10 层。</p>
<p>每天首轮仅准备指标。以前一完整小时的高低价判断，下一时段开盘加减滑点。按源码先后顺序成交，现金不足跳过整份。未模拟部分成交、外部持仓、重启、跨币种授信和真实拒单。税前分红于除息日计入。固定当下四股有事后选股偏差。</p>
<p>Yahoo Finance 冻结数据 us_v1。各股小时有效覆盖 {min(cov):.2%} 至 {max(cov):.2%}，缺口不填造。最后一个交易日日线收盘空值，使用同源常规时段收盘字段与 16:00 报价相互核对，仅用于估值。</p>
<p>2026-12-15 至 21 对照富途日志，每项容差 0.03 美元。20 组通道及 ATR 中 {chk["daily"]["prior_day"]} 组匹配前一日、{chk["daily"]["extra_day"]} 组匹配再早一日。120 组小时高低价中 {chk["hourly"]["prior_bar"]} 组匹配上一根、{chk["hourly"]["extra_bar"]} 组匹配再前一根、{chk["hourly"]["other"]} 组未匹配。延迟情景只测试敏感性。此为历史模拟，不能据此推断账户实绩或未来收益。</p>
<p class="note">futu_turtle / {run.name} · {len(sc)} 组逐笔现金与持仓复核通过 · 金额均为美元</p></section></main></html>"""
    with (run / "report.html").open("x") as f:
        f.write(page)
    with zipfile.ZipFile(
        run / "details.zip", "x", compression=zipfile.ZIP_DEFLATED
    ) as z:
        for p in sorted(run.rglob("*")):
            if (
                p.is_file()
                and p.suffix in (".json", ".csv", ".txt", ".log", ".html")
                and "code" not in p.relative_to(run).parts
            ):
                z.write(p, str(p.relative_to(run)))
    print(run / "report.html", run / "details.zip")


if __name__ == "__main__":
    report(Path(sys.argv[1]))
