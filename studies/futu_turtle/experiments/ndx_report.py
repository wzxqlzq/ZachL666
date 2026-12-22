"""Single-run offline report. No raw market caches in the export."""

import json, sys, shutil, zipfile, hashlib
from pathlib import Path
from .report import table, tab, pct, num
from .market import save, rows


def main():
    run, export = map(Path, sys.argv[1:])
    assert (
        run.name == export.name
        and run.parent.name == export.parent.name == "futu_turtle"
    )
    checks = json.loads((run / "checks.json").read_text())
    S = {x["strategy"]: x for x in table(run / "summary.csv")}
    A = {x["strategy"]: x for x in table(run / "ledger_check.csv")}
    Y = {(x["strategy"], x["period"]): x for x in table(run / "years.csv")}
    main = "x10_r100"
    best = "x20_r50"
    core = [f"x{n}_r{r}" for n in (10, 20) for r in (100, 75, 50)]
    assert max(core, key=lambda k: float(S[k]["annual"])) == best
    labels = {k: f"{k[1:3]} 日 · {int(k[5:]) / 100:g}%" for k in core}
    labels.update(
        x10_cash="10 日 · 1% · 不融资",
        x20_cash="20 日 · 1% · 不融资",
        x10_all="10 日 · 1% · 全池",
        x20_all="20 日 · 1% · 全池",
        equal="期初等额持有",
        ndx="纳指 100 价格指数",
    )
    bench = ["equal", "ndx"]
    separate = ["x10_all", "x20_all", "x10_cash", "x20_cash"]
    ledgers = core + separate
    days = [x["date"] for x in table(run / "ndx.csv")]
    values = {}
    rolling = []
    for k in ["ndx", "equal"] + ledgers:
        curve = table(run / "ndx.csv" if k == "ndx" else run / k / "daily.csv")
        assert [x["date"] for x in curve] == days
        v = [float(x["equity"]) for x in curve]
        values[k] = [round(x, 2) for x in v]
        if k != "ndx":
            for n in (252, 756):
                rs = [b / a - 1 for a, b in zip(v, v[n:])]
                ix = values["ndx"]
                idx = [b / a - 1 for a, b in zip(ix, ix[n:])]
                rolling.append(
                    dict(
                        strategy=k,
                        sessions=n,
                        windows=len(rs),
                        positive=sum(x > 0 for x in rs) / len(rs),
                        beat=sum(x > y for x, y in zip(rs, idx)) / len(rs),
                        worst=min(rs),
                        best=max(rs),
                    )
                )
    rows(run / "rolling.csv", rolling)

    def results(keys):
        return tab(
            "退出与单层风险 期末美元 累计收益 年化收益 最大回撤 夏普 2017–24累计 2025–26累计",
            [
                [
                    labels[k],
                    num(x["end"]),
                    pct(x["total"]),
                    pct(x["annual"]),
                    pct(x["mdd"]),
                    num(x["sharpe"]),
                    pct(Y[k, "2017-2024"]["total"]),
                    pct(Y[k, "2025-2026"]["total"]),
                ]
                for k in keys
                for x in [S[k]]
            ],
        )

    def cell(v):
        return f'<span class="{"pos" if float(v) > 0 else "neg"}">{pct(v)}</span>'

    years = tab(
        "年度 "
        + " ".join(labels[k].replace(" ", "") for k in [*core, "x20_cash", *bench]),
        [
            [str(y) if y < 2026 else "2026*"]
            + [cell(Y[k, str(y)]["total"]) for k in [*core, "x20_cash", *bench]]
            for y in range(2017, 2027)
        ],
    )
    exposure = tab(
        "方案 成交笔数 加仓笔数 已结束持仓 胜率 平均仓位 买后峰值 收盘峰值 超两倍天数 最大回撤起点 最低点",
        [
            [
                labels[k],
                x["fills"],
                x["adds"],
                x["closed"],
                f"{float(x['win']):.1%}",
                f"{float(x['avg_gross']):.1%}",
                f"{float(x['peakbuy']):.2%}",
                f"{float(x['max_gross']):.2%}",
                A[k]["above_200"],
                A[k]["peak_date"],
                A[k]["trough_date"],
            ]
            for k in core + ["x20_cash"]
            for x in [S[k]]
        ],
    )
    fees = tab(
        "方案 手续费合计 滑点成本 融资利息 税前分红 5bp累计 10bp累计 10bp最大回撤",
        [
            [labels[k]]
            + [
                num(x[key])
                for key in ["commission_and_fees", "slip_cost", "interest", "dividends"]
            ]
            + [pct(x["total"]), pct(u["total"]), pct(u["mdd"])]
            for k in core
            for x, u in [(S[k], S[k + "_stress"])]
        ],
    )
    windows = tab(
        "方案 滚动期 窗口数 收益为正 跑赢指数 最差累计 最好累计",
        [
            [
                labels[t["strategy"]],
                "约一年" if t["sessions"] == 252 else "约三年",
                t["windows"],
            ]
            + [pct(t[v]).lstrip("+") for v in ("positive", "beat", "worst", "best")]
            for t in rolling
            if t["strategy"] in (main, best, "x20_cash")
        ],
    )
    opts = "".join(f'<option value="{k}">{labels[k]}</option>' for k in ledgers)
    h = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>海龟 V9.0 · 纳斯达克 100 历史成分</title>
<style>
*{{box-sizing:border-box}}body{{background:#f3f6f6;color:#152f3a;font:15px/1.75 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft Yahei",sans-serif;margin:0;font-variant-numeric:tabular-nums}}main{{max-width:1240px;margin:auto;padding:30px 22px 64px}}header{{background:#102f3b;color:#f7faf9;padding:30px;border-radius:16px}}header p{{color:#cee3e4}}.eyebrow{{color:#91ddcb;font-size:13px;letter-spacing:.08em}}h1,h2,h3,p{{margin:0 0 12px}}h1{{font-size:clamp(23px,4vw,35px);margin:8px 0}}h2{{font-size:21px;letter-spacing:.01em}}h3{{font-size:16px;margin-top:16px}}p:last-child{{margin:0}}a{{color:#087466}}.cards{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-top:24px}}.cards div{{background:#214451;padding:14px 18px;border-radius:10px;font-size:14px}}.cards strong{{font-size:29px;display:block;color:#fff}}.cards small{{color:#c8e1df}}section{{background:white;border:1px solid #dee7e8;border-radius:14px;padding:22px 24px;margin-top:16px}}.scroll{{overflow:auto;margin:12px 0 16px}}table{{border-collapse:collapse;width:100%;white-space:nowrap;font-size:14px}}td,th{{border-bottom:1px solid #e4eaeb;padding:9px 11px;text-align:right}}th{{font-weight:500;background:#eaf1f2;color:#36525c}}td:first-child,th:first-child{{text-align:left;font-weight:600;position:sticky;left:0;background:#f2f7f7}}tr:hover td{{background:#edf6f4}}.note{{color:#526975;font-size:13px}}.neg{{color:#ad4431}}.pos{{color:#00765e}}.keys,.controls{{display:flex;flex-wrap:wrap;align-items:center;gap:10px 20px}}select{{border:1px solid #c7d7dc;border-radius:6px;background:#fff;font:inherit;padding:6px 10px;color:#163843}}svg{{width:100%;display:block;overflow:visible;touch-action:pan-y;outline-offset:5px}}.keys{{margin:10px 0;font-weight:600;font-size:14px}}#readout{{font-size:14px;background:#eef4f3;padding:9px 12px;border-radius:8px;min-height:42px}}@media(max-width:650px){{main{{padding:10px}}section,header{{padding:15px}}.cards{{grid-template-columns:1fr}}.cards strong{{font-size:23px}}td,th{{padding:7px;font-size:12px}}}}@media print{{body{{background:white}}.scroll{{overflow:visible}}td,th{{font-size:9px;padding:3px}}section{{break-inside:avoid}}header,.cards div{{print-color-adjust:exact}}}}
</style></head><body><main>
<header><div class="eyebrow">美股研究　/　FUTU TURTLE　/　{run.name}　 ·　日线</div>
<h1>海龟 V9.0 在纳斯达克 100 历史成分上的表现</h1>
<p>2017 年 1 月 3 日至 2026 年 12 月 16 日　·　2,503 个交易日　·　初始 60,000 美元　·　每日按当时名单选股</p>
<div class="cards">{"".join(f"<div>{title}<strong>{pct(S[k]['annual'])} 年化</strong><small>累计 {pct(S[k]['total'])}　最大回撤 {pct(S[k]['mdd'])}</small></div>" for k, title in [(main, "原方案 · 10 日退出 / 1%"), (best, "六组最高 · 20 日退出 / 0.5%"), ("ndx", "基准 · 纳指 100 价格指数")])}</div></header>
<section><h2>六组均落后于指数，最大回撤也更深</h2>
<p>在三个风险水平下，把退出通道从 10 日延长到 20 日都提高了本期累计收益。两种退出周期中，降低每层风险均减轻了回撤。表现最高的一组在 2017–2024 年累计赚了 95.94%，随后两年合计亏损 25.41%。这段历史没有支持直接切换实盘。</p>
{results(core + bench)}
<p class="note">主测试买入后持仓市值上限为净值的两倍。表内列出退出天数与每层计划风险。年化按 252 日复利，夏普采用日收益、无风险利率取零，最大回撤按每日收盘净值计算。分段延续持仓，2026 年只到数据截止日。</p></section>
<section><h2>跟踪每一天的净值与回撤</h2>
<div class="controls"><label>方案　<select id="rule">{opts}</select></label><label>指标　<select id="mode"><option>净值倍数</option><option>回撤</option></select></label></div>
<div class="keys"><span style="color:#00796c">━ 所选方案</span><span style="color:#b66a19">━ 期初等额持有</span><span style="color:#395cb8">━ 纳指 100</span></div>
<svg id="plot" role="img" aria-label="逐日净值或回撤对比，可用方向键查看日期" tabindex="0"></svg><div id="readout" aria-live="polite"></div><p class="note">在曲线上移动、轻触或使用左右方向键查看同一天的三个值。1 倍等于初始 60,000 美元。回撤从各自历史最高净值计算。</p></section>
<section><h2>年度收益与持有区间</h2>
{years}
<p>2022 年和 2025 年，六组分别全部录得负收益。2025 年指数上涨 20.17%，六组亏损 23.50% 至 57.78%。主方案 2020 年 2 月 19 日达到高点，2025 年 10 月 10 日触及回撤低点，到样本结束仍未恢复。</p>
<p class="note">* 2026 年为不完整自然年。下表每个交易日取过去 252 或 756 个交易日的净值变化。窗口重叠，频率只描述这段历史，不能当作未来获胜概率。</p>{windows}</section>
<section><h2>限制前四名、使用融资分别有什么影响</h2>
{results([main, "x10_all", "x10_cash", "x20_r100", "x20_all", "x20_cash"])}
<p>固定每层 1%。全池对照放开新开仓前四的限制，信号冲突时仍优先动量更强的股票。放开后，10 日退出改善，20 日退出变差。选股限制的效果取决于退出方式。</p>
<p>不融资对照保留前四与每层 1%，把总买入上限降至 100%。两种退出的累计收益都高于允许融资的对应组。20 日不融资组年化 7.55%，最大回撤 40.48%。其中 2026 年 4 月至 7 月的一笔 MRVL 持仓赚了约 42,395 美元，相当于全期净利润的约 67%。这个比例只用于观察利润集中度。限制购买力会改变成交、加仓和后续定仓，不能把差额全算作利息。</p></section>
<section><h2>成交、暴露和成本</h2>{exposure}
<p class="note">胜率按完整持仓从开仓到全平或清算计，含税前分红与交易成本，利息计在账户层面。买入后按开盘市价除以扣掉费用与滑点的净值检查。主方案最多同时四只、十层，买后峰值 199.92%，持有期间有 24 个交易日收盘超过两倍，未模拟被动强平。</p>
{fees}<p class="note">成本列为单边 5 个基点假设下的全期美元合计。右侧将每次买卖滑点各提高到 10 个基点，重新计算仓位和交易。参考<a href="https://www.futuhk.com/hans/support/topic2_283">富途香港美股收费</a>与<a href="https://www.futuhk.com/cn/support/topic2_417">融资计息</a>，沿用 008 固定套餐近似，美元负现金按年率 4.8%、实际天数除以 360、跨月结息。监管费按项目简化费率，未逐年还原十年费表、税务或实际账户抵押折扣。</p></section>
<section><h2>这次回测能说明什么</h2>
<h3>选股与交易</h3>
<p>成分按生效日恢复，剔除已终止交易的标的。每天开盘前取已有至少 89 根有效历史日线的股票，按截至上一交易日的 20 日涨幅排名。前四可新开，排名下降后允许继续持有和加仓，调出指数后只允许卖出。入场用前 20 日最高点和 EMA89 双过滤，要求当日最高价都超过两者、当日最低价高于突破线减 2 ATR。</p>
<p>用前 14 日真实波幅均值计算 ATR。突破线每增加 1 ATR 可加一层，每股每天至多一层。每次成交后按触发线减 2 ATR 更新止损。日低跌破止损或此前 10 / 20 日最低价时退出优先。单层股数按信号日收盘净值乘风险比例再除以 2 ATR 向下取整。次个可交易日开盘先卖后买，复核资格，资金不够整层时跳过。单股最多四层，买后单股不超净值，组合最多四只、十层。日线无法还原小时内的先后顺序，隔夜跳空可使实际亏损高于计划风险。</p>
<h3>样本与基准</h3>
<p>研究库 pit_cn_us_20261216 采用项目的<a href="https://github.com/jmccarrell/n100tickers">历史成分重建来源</a>，59 个名单快照，192 个不同证券标识。同一公司多股类分列，每日 100–105 个标识。2016 年只用于预热，缺少完整滚动十年的两端。2025–2026 年与方案形成期重合。前轮用的是较小的固定池及小时信号，不能把本次变化全归因于扩大股票池。</p>
<p>纳指 100 采用首日开盘至末日收盘的价格指数，未计分红、费用。期初等额持有按 104 个标识分配整股预算，103 个成交，QRTEA 一股超预算，余额留现金。此后不再平衡。组合按拆股统一单位，税前股息近似在除息日入账，合并、分拆与退市回收按项目规则近似。历史名单可能有事后修订。</p>
<h3>数据复核</h3><p>255,598 个在池证券日中有 20 个缺失或隔离、16 个处于终止状态。缺行情不成交，持仓沿用前值。192 个证券中 116 个通过、76 个有提示、无阻断。部分价格只有单一来源或存在单位差异，见 data_quality.csv。</p>
<p>对全部 {checks["days"]:,} 个交易日另算前四名单，逐日重建 {checks["verified_books"]} 个策略和对照账户的持仓与现金，复核 {checks["verified_fills"]:,} 笔模拟成交，净值误差小于 0.01 美元。明细包包含日净值、委托、持仓损益、收支、排名、参数及校验结果。模拟结果不代表实际账户或未来收益。</p></section></main>
<script>const days={json.dumps(days, separators=(",", ":"))}, values={json.dumps(values, separators=(",", ":"))};</script>"""
    h += r"""<script>
const el=id=>document.getElementById(id),plot=el("plot"),mode=el("mode"),rule=el("rule"),readout=el('readout');
let current=days.length-1,L=54,W,H,R=16,series;
const fmt=n=>mode.selectedIndex?(n*100).toFixed(2)+"%":n.toFixed(3)+" 倍";
function inspect(i){
current=Math.min(days.length-1,Math.max(0,i));
const x=L+current*(W-L-R)/(days.length-1);
el('hair').setAttribute("x1",x);el('hair').setAttribute("x2",x);
readout.textContent=days[current]+"　　方案 "+fmt(series[0][current])+"　｜　期初等额 "+fmt(series[1][current])+"　｜　纳指 100 "+fmt(series[2][current]);
}
function draw(){
 W=Math.max(310,plot.getBoundingClientRect().width);H=W>600?345:275;
 const d=mode.selectedIndex===1;
 series=[rule.value,'equal','ndx'].map(k=>{let p=60000;return values[k].map(v=>{p=Math.max(p,v);return d?v/p-1:v/60000})});
 const min=d?-.8:0,max=d?0:Math.ceil(Math.max(...series.map(a=>Math.max(...a))));
 const X=i=>L+i*(W-L-R)/(days.length-1),Y=y=>15+(H-50)*(max-y)/(max-min);
 let content="";
 plot.setAttribute("viewBox","0 0 "+W+" "+H);
 plot.style.height=H+"px";
 for(let i=0;i<=(d?4:max);i++){let n=d?-i/5:i;content+='<line x1="'+L+'" y1="'+Y(n)+'" x2="'+(W-R)+'" y2="'+Y(n)+'" stroke="#e3ebef"/><text x="'+(L-8)+'" y="'+(Y(n)+4)+'" fill="#536575" text-anchor="end" font-size="12">'+(d?Math.round(n*100)+"%":n+"×")+'</text>'}
 for(let i=0;i<days.length;i++)if(!i||days[i].slice(0,4)!==days[i-1].slice(0,4)){
 const year=days[i].slice(0,4);if(W<600&&+year%2===0)continue;
 content+='<text x="'+X(i)+'" y="'+(H-10)+'" font-size="12" fill="#536575" text-anchor="middle">'+year+'</text>';}
 [2,1,0].forEach(j=>{let path=series[j].map((v,i)=>(i?"L":"M")+X(i).toFixed(2)+","+Y(v).toFixed(2)).join(" ");content+='<path d="'+path+'" fill="none" stroke="'+["#00796c","#b66a19","#395cb8"][j]+'" stroke-width="'+(j===0?1.9:1.3)+'" stroke-linejoin="round"/>'});
 plot.innerHTML=content+'<line id="hair" y1="12" y2="'+(H-35)+'" stroke="#46606a" stroke-dasharray="4,3"/>';
 inspect(current);
}
plot.addEventListener('pointermove',e=>inspect(Math.round((e.clientX-plot.getBoundingClientRect().left-L)/(W-L-R)*(days.length-1))));
plot.addEventListener('pointerdown',e=>inspect(Math.round((e.clientX-plot.getBoundingClientRect().left-L)/(W-L-R)*(days.length-1))));
plot.addEventListener('keydown',e=>{if(["ArrowLeft","ArrowRight"].includes(e.key)){e.preventDefault();inspect(current+(e.key==="ArrowLeft"?-1:1))}});
mode.addEventListener('change',draw);rule.addEventListener('change',draw);window.addEventListener('resize',draw);draw();
</script></body></html>"""
    with (run / "report.html").open("x") as f:
        f.write(h)
    shutil.copyfile(Path(__file__), run / "report_source.py")
    files = sorted(
        p
        for p in run.rglob("*")
        if p.is_file()
        and p.relative_to(run).parts[0] != "code"
        and p.suffix in {".csv", ".json", ".log", ".html", ".txt"}
    )
    save(
        run / "checksums.json",
        {
            str(p.relative_to(run)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in files
        },
    )
    with zipfile.ZipFile(
        run / "details.zip", "x", zipfile.ZIP_DEFLATED, compresslevel=6
    ) as z:
        for p in files + [run / "checksums.json"]:
            z.write(p, p.relative_to(run))
    export.mkdir()
    for name in ["report.html", "details.zip"]:
        shutil.copyfile(run / name, export / name)
    print(len(files), "report files")


if __name__ == "__main__":
    main()
