"""Offline evidence for the first candidate meeting both thresholds, runs 013 through 016."""

import json, sys, shutil, zipfile, math, statistics
from pathlib import Path
from .report import table, tab, pct, num
from .market import rows, save
from .ndx_v9 import sha


def read(p):
    return json.loads(p.read_text())


def main():
    train, test, audit, out, exp = map(Path, sys.argv[1:])
    assert out.name == exp.name == "016" and exp.parent.name == "futu_turtle"
    chk = read(audit / "checks.json")
    assert chk["win"]["train"]["id"] == 16861 and chk["validation_comparisons"] == 603
    assert chk["lock_sha"] == sha(train / "lock.json") and chk["grid_sha"] == sha(
        train / "grid.csv.gz"
    )
    new = read(out / "recheck.json")
    labels = {"train": "训练", "validation": "验证"}
    metrics = {}
    curves = []
    ro = []
    compare = []
    stress = []
    years = {}
    turnovers = []
    for k in ["validation", "train"]:
        x = read(audit / k / "stats.json")
        metrics[k] = x
        assert new[k]["standard"]["max_error"] < 1e-5 and x["max_error"] < 1e-5
        base = table(audit / k / "daily.csv")
        alt = table(out / (k + "_no_rebuy.csv"))
        assert [t["date"] for t in base] == [t["date"] for t in alt]
        vv = [float(t["equity"]) for t in base]
        curves.append(
            dict(
                dates=[t["date"] for t in base],
                series=[
                    [round(v, 2) for v in vv],
                    [round(float(t["equity"]), 2) for t in alt],
                    [round(float(t["ndx"]), 2) for t in base],
                ],
            )
        )

        def values(r):
            return [
                f"{r['sharpe']:.4f}",
                pct(r["mdd"]),
                pct(r["annual"]),
                pct(r["total"]),
                num(r["end"]),
            ]

        for label, r in [("16861", x), ("纳指 100", x["ndx"])]:
            compare.append([labels[k] + " · " + label, *values(r)])
        for i, score in [
            ("基准成交", x),
            ("单边滑点 10 bp", x["double"]),
            ("买入晚一交易日", x["buy_lag"]),
            ("禁止同日买回", new[k]["no_rebuy"]),
        ]:
            stress.append(
                [
                    labels[k],
                    i,
                    *values(score),
                    "通过"
                    if score["sharpe"] > 1 and score["mdd"] >= -0.30
                    else "未通过",
                ]
            )
        y = table(audit / k / "years.csv")
        years[k] = tab(
            "年份 年收益 纳指100 年内回撤 夏普 期末美元",
            [
                [
                    t["year"] + ("*" if t["year"] == "2026" else ""),
                    pct(t["total"]),
                    pct(t["index"]),
                    pct(t["mdd"]),
                    num(t["sharpe"]),
                    num(t["end"]),
                ]
                for t in y
            ],
        )
        turnovers.append(
            [
                labels[k],
                x["days"],
                x["fills"],
                x["closed"],
                x["roundtrips"],
                f"{x['exposure']:.2%}",
                f"{x['peak_exposure']:.2%}",
                num(x["fees"]),
                num(x["slip"]),
            ]
        )
        r = [b / a - 1 for a, b in zip(vv, vv[1:])]
        for i in range(len(vv) - 756):
            w = r[i : i + 756]
            mean = sum(w) / 756
            sd = math.sqrt((sum(v * v for v in w) - 756 * mean * mean) / 755)
            ro.append(
                dict(
                    phase=k,
                    start=base[i]["date"],
                    end=base[i + 756]["date"],
                    total=vv[i + 756] / vv[i] - 1,
                    sharpe=mean / sd * math.sqrt(252),
                )
            )
    rows(out / "rolling_756.csv", ro)
    val = [t["sharpe"] for t in ro if t["phase"] == "validation"]
    rule = dict(
        candidate=16861,
        universe="Nasdaq-100 effective membership",
        long_only=True,
        max_names=4,
        max_layers=1,
        margin=False,
        initial_usd=60000,
        rank_days=250,
        top=4,
        breadth="fraction of active valid constituents above SMA50 strictly below 0.5 (89 bars, ATR14 > 0)",
        entry="120-session return positive and low below previous 20 lows",
        exit="low below previous 20 lows or below stop",
        stop="entry price less twice signal ATR14",
        size="floor(E/close * min(0.33, 0.0075*close/(2*ATR14)))",
        execution="next open, exits first, same-open repurchase allowed, recompute quantity and stop, both costs charged",
        slippage_bps=5,
        risk_free=0,
        periods=252,
    )
    save(out / "rule.json", rule)
    html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>纳指 100 回调策略 16861 · 历史回测</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f1f5f5;color:#183646;font:15px/1.75 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft Yahei",sans-serif;font-variant-numeric:tabular-nums}}main{{max-width:1150px;margin:auto;padding:26px 20px 60px}}header{{background:#103647;color:white;padding:26px 30px;border-radius:18px}}h1{{font-size:clamp(24px,4vw,34px);margin:8px 0 6px}}h2{{font-size:21px;margin:0 0 10px}}p{{margin:5px 0 13px}}p:last-child{{margin:0}}header p{{color:#d7e8eb}}.eyebrow{{font-size:13px;letter-spacing:.09em;color:#a4e3d3}}.cards{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-top:18px}}.cards div{{background:#214c5c;border-radius:10px;padding:13px 18px}}.cards div:first-child{{background:#0a786a}}strong{{font-size:29px;display:block}}small{{color:#dcecef;font-size:13px}}section{{background:white;border:1px solid #d9e6ea;border-radius:15px;padding:22px 25px;margin-top:16px}}.notice{{border-left:4px solid #c88726;background:#fff6e6;color:#72491d;padding:12px;margin-top:12px}}.scroll{{overflow:auto;margin:14px 0}}table{{width:100%;border-collapse:collapse;font-size:14px;white-space:nowrap}}th,td{{text-align:right;border-bottom:1px solid #e2e9ed;padding:8px 10px}}th{{background:#eaf1f4}}td:first-child,th:first-child{{text-align:left;font-weight:600;position:sticky;left:0;background:#f3f7f8}}tr:hover td{{background:#edf8f5}}.note{{font-size:13px;color:#516c76}}a{{color:#087167}}select{{padding:6px 12px;background:white;border-radius:6px;border:1px solid #b5cbd0;font:inherit;color:#183646}}.flex{{display:flex;align-items:center;flex-wrap:wrap;gap:10px 20px;margin:8px 0}}.legend{{font-size:14px;font-weight:600}}svg{{width:100%;display:block;touch-action:pan-y}}#readout{{background:#edf5f5;border-radius:8px;padding:9px 12px;font-size:14px}}summary{{cursor:pointer;font-weight:600}}code{{word-break:break-all;font-size:12px}}li{{margin-bottom:7px}}ol{{padding-left:22px}}@media(max-width:680px){{main{{padding:9px}}section,header{{padding:16px}}.cards{{grid-template-columns:1fr}}strong{{font-size:23px}}td,th{{font-size:13px}}}}@media print{{section{{break-inside:avoid}}header,.cards div{{print-color-adjust:exact}}.scroll{{overflow:visible}}td,th{{font-size:10px;padding:3px}}}}
</style></head><body><main>
<header><div class="eyebrow">美股日线　/　海龟策略扩展　/　013–016</div><h1>16861 · 长期强势股回调买入</h1>
<p>历史成分股　·　独立起始资金 60,000 美元　·　验证期 2020-01-02 至 2026-12-16</p>
<div class="cards"><div>验证夏普<strong>1.2475</strong><small>训练 1.0025　目标大于 1</small></div><div>验证最大回撤<strong>−14.42%</strong><small>训练 −12.26%　目标不超过 30%</small></div><div>验证年化收益<strong>+11.83%</strong><small>期末 130,348.51 美元</small></div></div></header>
<section><h2>两段都达标，训练期只高出门槛 0.0025</h2>
<p>这套规则沿用通道、ATR 和历史成分排名，把追涨突破改成大盘偏弱时买入长期强势股的回调。相比价格指数，验证期年化低 5.22 个百分点，收盘最大回撤小 21.14 个百分点。持有现金较多，平均仓位只有 16.67%。</p>
{tab("阶段与组合 夏普 最大回撤 年化收益 累计收益 期末美元", compare)}
<div class="notice"><b>验证结果参与了筛选。</b> 训练评估 80,136 组，6,375 组达到两项门槛，1,409 组通过全部训练条件。冻结验证顺序后，第 603 组首次同时达标，随即停止。前 602 组均未同时达标。验证期已多次用于判断，存在明显选择偏差，不可据此认定未来夏普也超过 1。</div>
<p class="note">两段空仓重启，2010-01-04 至 2019-12-31 仅用于训练。日收益夏普采用含空仓日在内的日收益均值除以样本标准差，乘 √252，无风险利率取零。最大回撤从初始资金起按每日收盘计算，不含日内极值。指数基准由首日开盘起算，未计股息和交易成本。</p></section>
<section><h2>净值与回撤</h2><div class="flex"><label>时段　<select id="period"><option>验证 · 2020–2026</option><option>训练 · 2010–2019</option></select></label><label>指标　<select id="mode"><option>净值倍数</option><option>回撤</option></select></label></div>
<div class="flex legend"><span style="color:#007767">━ 16861</span><span style="color:#b46620">━ 禁止同日买回</span><span style="color:#435bbe">━ 纳指 100</span></div>
<svg id="plot" role="img" tabindex="0" aria-label="净值与回撤对比"></svg><div id="readout"></div>
<p class="note">移动、轻触或使用左右方向键看逐日数据。验证期最大回撤从 2021-08-09 高点开始，2023-03-17 到达低点，2024-02-02 收复高点。</p></section>
<section><h2>交易规则</h2><ol>
<li>每日收盘后按当时有效的纳指 100 成分计算。使用有有效行情、至少 89 根日线且 ATR 为正的股票统计市场宽度。当收盘价高于各自 50 日均线的股票占比严格低于一半时，允许新开仓。</li>
<li>按截至当日收盘的 250 个交易观测涨幅选前四。要求 120 日涨幅大于零，且当日最低价低于此前 20 日最低价。动量和通道历史按当时已发生的公司行动处理。</li>
<li>次个交易日开盘先卖再买，复核指数资格，按涨幅降序开仓。每股只买一层、同时最多四只，不融资。股数取净值乘 0.75% 除以两倍 ATR 与净值乘 33% 除以信号日收盘价两者中的较小值，向下取整。剩余现金不够则跳过。ATR 用截至信号日的 14 日真实波幅均值。</li>
<li>按含滑点的买入价减两倍信号日 ATR 设止损。日低跌破止损或此前 20 日低点，次个可交易开盘全平。买入不成交时取消，卖出等待。跌出排名或调出指数均不直接强卖。</li>
<li><b>同开盘先卖后买。</b> 20 日新低也可能触发买入。仍符合条件的原持仓先平仓，再按新股数买回并重设止损，双边均扣费用和滑点。实盘两个订单未必能同时按开盘附近价格成交。验证期有 143 次，约占已平仓笔数的 60%。</li></ol></section>
<section><h2>成交假设对结果的影响</h2>{tab("时段 假设 夏普 最大回撤 年化收益 累计收益 期末美元 两项门槛", stress)}
<p>加倍滑点或将买入再延迟一个交易日，验证夏普仍大于 1，训练夏普则跌破 1。禁止同日买回后，验证夏普降至 0.7942，年化降至 5.21%。以上只诊断这组规则，未继续选参。延迟测试仅推迟买单，退出日期仍由持仓和常规信号决定。</p>
{tab("时段 日数 成交笔数 平仓笔数 同开盘买回 平均仓位 收盘峰值 手续费美元 滑点美元", turnovers)}
<p class="note">按<a href="https://www.futuhk.com/hans/support/topic2_283">富途香港美股费用</a>的项目固定套餐近似，基准滑点单边 5 bp。以可得分红及公司行动处理，现金不计息，历史费率、税务、冲击成本与券商撮合未逐笔复原。</p></section>
<section><h2>逐年收益和稳定性</h2>{years["validation"]}
<p class="note">* 2026 年截至 12 月 16 日。年内回撤以该年期初净值为起点。年度间持仓延续，训练期与验证期之间独立重启。</p>
<p>2020–2022 年夏普 0.7583，2023 年到验证期末为 1.5659。验证期 993 个滚动 756 交易日窗口，夏普中位数 {statistics.median(val):.3f}，其中 {sum(v > 1 for v in val)} 个大于 1。窗口累计收益最低 +7.05%，只有 16 个跑赢纳指 100。相邻窗口高度重叠。</p>
<details><summary>展开训练期的十个年份</summary>{years["train"]}</details></section>
<section><h2>数据与复核</h2>
<p>训练对动量、波动率、价格趋势、入场触发、市场宽度、均线、止损、通道离场和仓位组合做筛选。要求前后五年均盈利、每半段至少 20 笔退出、无补充数据末价清算。按训练和较弱半期的夏普均值排序，每轮先取各排名与入场类型组合中得分最高的剩余候选。候选顺序在开始验证前已冻结。</p>
<p>采用<a href="https://github.com/jmccarrell/n100tickers/tree/aaee51e56dc31525dc521e0851acf364b513767d">历史成分变更</a>和既有 010 补充、项目 pit_cn_us_20261216。早期在池行情覆盖 99.48%，缺 941 个证券日，旧 LIFE 占 915 个。缺价时不成交，按可用历史计算。个别退市股使用复权价格，股息和合并结算存在近似。2017 年起沿用公共库严格清算。</p>
<p>原始搜索引擎及独立 Python 账本核对 985 笔成交。另按每日历史重算 4,265 天的排名、市场宽度和信号，复算净值误差小于一美分。明细包保留全训练表、冻结顺序、603 次验证结果、逐笔成交和复核文件。参见<a href="https://ssrn.com/abstract=2460551">多次测试下的夏普比率偏差研究</a>。本次未对夏普进行多重检验校正。</p>
<p class="note">冻结清单 SHA-256　<code>{chk["lock_sha"]}</code>　·　历史模拟不代表未来表现。</p></section></main>
<script>const data={json.dumps(curves, separators=(",", ":"))};</script>"""
    html += r"""<script>
const $=id=>document.getElementById(id),chart=$("plot"),period=$("period"),mode=$("mode"),color=["#007767","#b46620","#435bbe"],label=["16861","禁止同日买回","纳指 100"];
let width,height,dates,curves,current,dd;
function look(i){
 current=Math.min(Math.max(i,0),dates.length-1);const X=50+(width-65)*current/(dates.length-1);
 $('line').setAttribute("x1",X);$('line').setAttribute("x2",X);
 $("readout").textContent=dates[current]+"　"+curves.map((c,j)=>label[j]+" "+(dd?(c[current]*100).toFixed(2)+"%":c[current].toFixed(3)+" 倍")).join("　|　");
}
function render(reset){
 const a=data[period.selectedIndex];dates=a.dates;dd=mode.selectedIndex===1;
 curves=[0,1,2].map(k=>{let peak=60000;return a.series[k].map(x=>{peak=Math.max(peak,x);return dd?x/peak-1:x/60000})});
 width=Math.max(295,chart.getBoundingClientRect().width);height=width<600?260:335;
 chart.setAttribute("viewBox","0 0 "+width+" "+height);chart.style.height=height+"px";
 const N=dd?4:Math.ceil(Math.max(...curves.map(c=>Math.max(...c)))),bottom=dd?-.8:0,top=dd?0:N;
 const x=i=>50+(width-65)*i/(dates.length-1),y=v=>14+(height-50)*(top-v)/(top-bottom);
 let tags="";
 for(let i=0;i<=N;i++){const v=dd?-i/5:i;
 tags+='<line x1="50" x2="'+(width-15)+'" y1="'+y(v)+'" y2="'+y(v)+'" stroke="#dbe6ed"/><text x="42" y="'+(y(v)+4)+'" text-anchor="end" fill="#476475" font-size="12">'+(dd?Math.round(v*100)+"%":v+"×")+'</text>'}
 for(let i=0;i<dates.length;i++){
 const yr=dates[i].slice(0,4);
 if(i&&dates[i-1].slice(0,4)===yr)continue;if(width<600&&+yr%2)continue;
 tags+='<text x="'+x(i)+'" y="'+(height-10)+'" fill="#476475" font-size="12" text-anchor="middle">'+yr+'</text>'}
 for(let j of [2,1,0]){
 const path=curves[j].map((v,i)=>(i?"L":"M")+x(i).toFixed(2)+","+y(v).toFixed(2)).join(" ");
 tags+='<path d="'+path+'" stroke="'+color[j]+'" stroke-width="'+(j?1.3:2)+'" stroke-linejoin="round" fill="none" '+(j===3?'stroke-dasharray="5,3"':'')+'/>'}
 chart.innerHTML=tags+'<line id="line" y1="10" y2="'+(height-34)+'" stroke="#2e4656" stroke-dasharray="3,3"/>';
 look(reset?dates.length-1:current)
}
chart.onpointermove=chart.onpointerdown=e=>look(Math.round((e.clientX-chart.getBoundingClientRect().left-50)*(dates.length-1)/(width-65)));
chart.onkeydown=e=>{if(e.key==="ArrowLeft"||e.key==="ArrowRight"){e.preventDefault();look(current+(e.key==="ArrowLeft"?-1:1))}};
period.onchange=()=>render(true);mode.onchange=window.onresize=()=>render(false);

render(true);
</script></body></html>"""
    with (out / "report.html").open("x") as f:
        f.write(html)
    shutil.copyfile(Path(__file__), out / "report_source.py")
    files = {
        "report.html": out / "report.html",
        "data/sources.md": train.parent / "010/sources.md",
        "data/coverage.csv": train.parent / "010/frozen/coverage.csv",
    }
    for folder in (train, test, audit, out):
        for f in folder.rglob("*"):
            rel = f.relative_to(folder)
            if rel.parts[0] == "code" or f.name == "report.html" or not f.is_file():
                continue
            if f.suffix in (".csv", ".gz", ".json", ".log", ".txt"):
                files[folder.name + "/" + str(rel)] = f
    for name in (
        "experiments/goal.py",
        "experiments/goal.c",
        "validation/goal_audit.py",
        "validation/goal_signals.py",
        "experiments/goal_report.py",
    ):
        files["study/" + name] = Path(__file__).resolve().parents[1] / name
    save(out / "checksums.json", {k: sha(v) for k, v in files.items()})
    with zipfile.ZipFile(out / "details.zip", "x", zipfile.ZIP_DEFLATED) as z:
        for name, file in files.items():
            z.write(file, name)
        z.write(out / "checksums.json", "checksums.json")
    exp.mkdir()
    for n in ("report.html", "details.zip"):
        shutil.copyfile(out / n, exp / n)
    print(len(files), "files", sha(out / "report.html"), sha(out / "details.zip"))


if __name__ == "__main__":
    main()
