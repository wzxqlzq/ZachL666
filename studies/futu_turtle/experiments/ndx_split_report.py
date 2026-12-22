"""Report the fixed 011 / 012 decision, without testing additional candidates."""

import sys, json, shutil, zipfile
from pathlib import Path
from .market import save, rows
from .report import table, tab, pct, num
from .ndx_v9 import sha, stats


def read(p):
    return json.loads(p.read_text())


def analyze(run):
    s = {x["strategy"]: x for x in table(run / "summary.csv")}
    years = {(x["strategy"], int(x["year"])): x for x in table(run / "annual.csv")}
    ix = table(run / "ndx.csv")
    days = [x["date"] for x in ix]
    vals = {"ndx": [float(x["equity"]) for x in ix]}
    for k in s:
        if k != "ndx":
            z = table(run / k / "daily.csv")
            assert [x["date"] for x in z] == days
            vals[k] = [float(x["equity"]) for x in z]
    st = table(run / "selected/daily.csv")
    v = 60000.0
    ref = []
    prev = 60000.0
    exposure = 0.0
    rr = []
    for d, iv, r in zip(days, vals["ndx"], st):
        v *= 1 + exposure * (iv / prev - 1)
        rr.append(
            dict(
                date=d,
                prior_stock_weight=exposure,
                ndx_return=iv / prev - 1,
                weighted_equity=v,
            )
        )
        ref.append(v)
        prev = iv
        exposure = float(r["gross"])
    vals["weighted"] = ref
    s["weighted"] = stats(ref, ref, 60000.0)
    trades = [x for x in table(run / "selected/trades.csv") if x["reason"] != "open"]
    top = sorted(trades, key=lambda t: -float(t["pnl"]))[:3]
    return (
        s,
        years,
        dict(days=days, series={k: [round(y, 2) for y in v] for k, v in vals.items()}),
        rr,
        top,
    )


def main():
    early, train, test, exp = map(Path, sys.argv[1:])
    assert exp.name == test.name and exp.parent.name == "futu_turtle"
    sig = sha(train / "locked.json")
    assert (
        sig
        == sha(test / "locked.json")
        == read(test / "checks.json")["lock_sha"]
        == read(train / "checks.json")["lock_sha"]
    )
    assert (
        read(train / "locked.json")["selection"]["code"] == "p064"
        and test.name == "012"
    )
    a, ya, ca, ra, ta = analyze(train)
    b, yb, cb, rb, tb = analyze(test)
    total = sum(float(t["pnl"]) for t in tb)
    grid = table(train / "training_grid.csv")
    assert len(grid) == 144 and len(cb["days"]) == 1749
    names = dict(
        selected="冻结组 P064",
        original="原版 V9.0",
        ndx="纳指 100 价格指数",
        stress="冻结组 · 双倍滑点",
        weighted="按仓位折算的指数",
    )

    def summary(s):
        keys = ["selected", "original", "ndx", "weighted"] + (
            ["stress"] if "stress" in s else []
        )
        return tab(
            "组合 期末美元 累计收益 年化收益 最大回撤 夏普 平均仓位",
            [
                [
                    names[k],
                    num(x["end"]),
                    pct(x["total"]),
                    pct(x["annual"]),
                    pct(x["mdd"]),
                    num(x["sharpe"]),
                    pct(x["avg_gross"])[1:] if x.get("avg_gross") else "—",
                ]
                for k in keys
                for x in [s[k]]
            ],
        )

    def color(x):
        return f'<span class="{"gain" if float(x) >= 0 else "loss"}">{pct(x)}</span>'

    def annual(q, years):
        return tab(
            "年份 冻结组 原版V9.0 纳指100 冻结组年内回撤",
            [
                [str(y) + ("*" if y == 2026 else "")]
                + [color(q[k, y]["total"]) for k in ("selected", "original", "ndx")]
                + [pct(q["selected", y]["mdd"])]
                for y in years
            ],
        )

    def card(k, title, field):
        x = b[k]
        return f'<div class="card"><span>{title}</span><strong>{pct(x[field])}</strong><small>年化 {pct(x["annual"])}　最大回撤 {pct(x["mdd"])}</small></div>'

    def gg(x):
        return [
            x["code"].upper(),
            x["mom"],
            x["entry"],
            x["exit"],
            pct(x["risk"])[1:],
            x["max_layers"],
            str(int(float(x["cap"]) * 100)) + "%",
            pct(x["annual"]),
            pct(x["mdd"]),
            num(x["sharpe"]),
            pct(x["first"]),
            pct(x["second"]),
            f"{float(x['score']):.4f}",
            "是" if x["eligible"] == "True" else "否",
        ]

    def portfolio(s):
        return [
            s["fills"],
            s["closed"],
            pct(s["win"])[1:],
            num(s["commission_and_fees"]),
            num(s["slip_cost"]),
            num(s["interest"]),
            num(s["dividends"]),
        ]

    ytab = annual(yb, range(2020, 2027))
    gtab = tab(
        "编号 动量 突破 退出 风险 单股层数 仓位上限 年化 最大回撤 夏普 前五年累计 后五年累计 稳定性评分 合格",
        [gg(x) for x in grid],
    )
    gtab = gtab.replace('class="scroll"', 'class="scroll" id="grid"')
    h = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>海龟 V9.0｜训练与独立时段验证</title>
<style>
*{{box-sizing:border-box}}body{{background:#f1f4f6;margin:0;color:#182f42;font:15px/1.75 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}}main{{max-width:1180px;margin:auto;padding:25px 20px 70px}}header{{padding:28px 30px;background:#133043;color:white;border-radius:18px}}header p{{color:#d4e4ed}}h1,h2,h3,p{{margin:0 0 12px}}h1{{font-size:clamp(25px,3.5vw,36px);margin:10px 0;line-height:1.3}}h2{{font-size:21px}}h3{{font-size:16px;margin:17px 0 8px}}.meta{{letter-spacing:.09em;font-size:13px;color:#a7e1d2}}.cards{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:23px 0 2px}}.card{{background:#203f53;border-radius:12px;padding:15px}}.card:first-child{{background:#076e62}}.card span,.card small{{display:block;font-size:13px;color:#e2f0f1}}.card strong{{display:block;font-size:30px;line-height:1.6}}section{{background:white;border-radius:14px;border:1px solid #dce5e9;padding:22px 26px;margin-top:17px}}.notice{{font-size:14px;border-left:4px solid #bc8124;background:#fff7e9;padding:12px 16px;margin:15px 0}}p:last-child{{margin-bottom:0}}.scroll{{overflow:auto;margin:13px 0 16px}}table{{font-size:14px;border-spacing:0;border-collapse:separate;width:100%;white-space:nowrap}}td,th{{padding:8px 11px;text-align:right;border-bottom:1px solid #e6edef}}th{{background:#edf3f6;color:#445e6e;font-weight:600}}td:first-child,th:first-child{{position:sticky;left:0;text-align:left;background:#f3f7f9;font-weight:600}}tr:hover td{{background:#e5f3f0}}#grid{{max-height:415px}}#grid th{{position:sticky;top:0;z-index:2}}#grid th:first-child{{z-index:3}}#grid tr:first-child td{{background:#def3eb}}#grid td,#grid th{{font-size:13px;padding:8px}}.gain,a{{color:#007860}}.loss{{color:#af402f}}.note{{color:#537080;font-size:13px}}.controls,.legend{{display:flex;align-items:center;flex-wrap:wrap;gap:12px 20px}}.legend{{font-size:13px;font-weight:600;margin:9px 0}}select,input{{font:inherit;border-radius:7px;padding:6px 9px;border:1px solid #c8d8df;background:white;color:#17364b}}svg{{display:block;width:100%;touch-action:pan-y}}#readout{{padding:10px 12px;background:#edf5f5;border-radius:8px;font-size:14px}}code{{word-break:break-all;font-size:12px}}summary{{cursor:pointer;font-weight:600}}.two{{display:grid;grid-template-columns:1fr 1fr;gap:18px}}.two div{{background:#f2f7f7;padding:12px 16px;border-radius:10px}}@media(max-width:720px){{main{{padding:10px}}.cards,.two{{grid-template-columns:1fr}}header,section{{padding:16px}}.card strong{{font-size:24px}}td,th{{font-size:13px}}}}@media print{{section{{break-inside:avoid}}body{{background:white}}header,.card{{print-color-adjust:exact}}.scroll{{overflow:visible}}td,th{{font-size:10px;padding:4px}}details:not([open]){{display:none}}}}
</style></head><body><main>
<header><div class="meta">美股研究　/　纳斯达克 100 历史成分　/　010 · 011 · 012</div><h1>海龟 V9.0 的参数能否跨期复用？</h1><p>用 2010–2019 年训练，锁定一套参数，再从 2020 年空仓验证。以下为 2020-01-02 至 2026-12-16 的累计收益，各组起始均为 60,000 美元。</p>
<div class="cards">{card("selected", "冻结组 P064", "total")}{card("original", "原版 V9.0", "total")}{card("ndx", "纳指 100 价格指数", "total")}</div></header>
<section><h2>验证结果　回撤改善，超额收益缺乏支持</h2>
<p>冻结组验证期赚了 18,680 美元。与原版相比，最大回撤从 73.86% 降到 22.65%，2022 年和 2025 年的亏损明显收窄。与训练期相比，年化从 5.51% 降到 3.98%，最大回撤扩大约 8.36 个百分点，夏普从 0.52 降到 0.35。</p>
{summary(b)}
<p class="note">表中收益包含模拟交易费用、滑点、利息和分红，指数为未计股息及交易成本的价格指数。年化按 252 个交易日复利，夏普采用日收益、零无风险利率，最大回撤按收盘净值计算。验证期有 1,749 个交易日，2026 年只到 12 月 16 日。</p>
<div class="notice"><strong>验证边界</strong>　各组初始空仓，预热行情只算指标。两期没有重叠的交易日。早期研究 009 已看过验证期行情，本次固定规则后的历史验证仍可能有研究设计偏差。训练早期有未补齐的行情，不能视为完全未见的实盘测试。</div>
<div class="two"><div><b>较低仓位能解释多少差距？</b><br>冻结组验证期平均仓位 38.83%。用前一日收盘仓位乘当日纳指 100 收益，余款收益为零，折算年化 6.26%，回撤 14.08%。这是事后归因，忽略指数调仓费和交易时点差异，没有用于选参。</div>
<div><b>盈利是否集中？</b><br>验证期 226 笔完整持仓中有 67 笔盈利，胜率 29.65%。最高三笔盈利合计约 {num(total)} 美元，超过账户净利润。少数趋势对结果影响很大。去除交易会改变后续仓位，不能直接把差额视为另一次回测。</div></div></section>
<section><h2>两段净值分别从 1 倍起算</h2><div class="controls"><label>区间　<select id="period"><option>验证 · 2020–2026</option><option>训练 · 2010–2019</option></select></label><label>指标　<select id="mode"><option>净值倍数</option><option>历史回撤</option></select></label></div>
<div class="legend"><span style="color:#087968">━ 冻结组</span><span style="color:#aa5140">━ 原版 V9.0</span><span style="color:#3455b3">━ 纳指 100</span><span style="color:#806624">┄ 按仓位折算的指数</span></div>
<svg tabindex="0" id="plot" role="img" aria-label="训练期或验证期的策略与指数对比"></svg><div id="readout"></div>
<p class="note">移动指针、轻触图表或用左右方向键查看日期。验证组从 2021-11-04 高点下跌至 2023-02-21，2024-11-11 收复高点。</p></section>
<section><h2>逐年验证与滚动表现</h2>{ytab}<p class="note">* 截至 2026-12-16。逐年收益延续本期仓位，表中年内回撤按各年期初重新计算。</p>
<p>验证期共 993 个相互重叠的 756 交易日窗口，其中 881 个取得正收益，没有一个跑赢同期纳指 100。最差三年累计 -8.08%，最好三年 +37.26%。窗口相互重叠，不能当作独立样本或未来概率。</p>
<h3>验证期贡献最高的三笔已结束持仓</h3>{tab("标的 开仓 平仓 持有自然日 持仓损益美元", [[t["symbol"].split(".")[0], t["opened"], t["end"], t["days"], num(t["pnl"])] for t in tb])}
<h3>交易与成本</h3>{tab("组合 成交笔数 已结束持仓 胜率 手续费美元 滑点美元 融资利息美元 税前分红美元", [[names[k], *portfolio(b[k])] for k in ("selected", "original", "stress")])}
<p>单边滑点由 5 个基点提高到 10 个基点，验证年化从 3.98% 降到 3.59%。实际成交滑点、融资条件、分红税与抵押率可能不同。</p></section>
<section><h2>训练如何选出 P064</h2>
{tab("规则 原版V9.0 冻结组P064", [["选股", "20 日涨幅前四", "60 日涨幅前四"], ["入场", "20 日突破", "20 日突破"], ["出场", "10 日通道", "20 日通道"], ["单层计划风险", "1%", "0.75%"], ["单股层数", "至多四层，间隔 1 ATR", "只开一层，不加仓"], ["组合买入后上限", "200%", "100%"]])}
<p>2010-01-04 至 2019-12-31 共 2,516 个交易日。动量 20 / 60 / 120 日，突破 20 / 55 日，退出 10 / 20 日，单层风险 0.5% / 0.75% / 1%，单股 1 / 4 层，总仓位上限 100% / 200%。共 144 组，88 组前后各五年都盈利且各至少平仓 30 笔。</p>
<p>先以十年夏普和较弱五年的夏普取均值，再和每次只改变一个参数至相邻档位的基础分中位数取均值。合格组按该分数降序选一组。P064 的前后五年分别累计 +35.63%、+25.90%。P065 只改变融资上限，训练结果相同，无法据此分辨两档上限的优劣。P042 训练年化最高，为 11.55%，最大回撤 29.51%，相邻档位的表现更弱，未作为验证对象。</p>
{summary(a)}
<details><summary>展开十个训练年份</summary>{annual(ya, range(2010, 2020))}</details>
<details><summary>查看 144 组训练结果，按预先约定的评分排列</summary><p><label>筛选编号　<input id="search" placeholder="例如 P064" size="13"></label></p>{gtab}</details></section>
<section><h2>交易口径与数据限制</h2>
<p>开盘前按历史有效成分的前期涨幅选出四只，只限制新开仓。入场要求当日最高价突破此前通道高点与 EMA89，最低价高于突破线减 2 ATR。用此前 14 日真实波幅均值计算 ATR。跌破保护线或退出通道低点优先退出。按信号日收盘净值与 2 ATR 计算股数，下一可交易开盘先卖后买。跌出前四不强卖，调出指数后不再买入。组合至多四只、十层，单股买入后至多占净值 100%。不模拟券商强平。两段首日指数均由当日开盘起算。</p>
<p>采用<a href="https://github.com/jmccarrell/n100tickers/tree/aaee51e56dc31525dc521e0851acf364b513767d">历史成分版本 aaee51e</a>，2014–2017 名单与已有源文件相同。2010–2016 年共 179,326 个在池证券日，缺 941 个，覆盖 99.48%。旧 LIFE 有 915 个证券日无可靠行情，保留名单且不交易，余下 26 个缺失或无有效价格。按有足够历史的证券排名，不用未来股票回填。该段为独立补充数据，未达到公共库对缺失率的发布要求。</p>
<p>早期结合 Yahoo、<a href="https://www.kaggle.com/datasets/marketneutral/quandl-wiki-prices-us-equites">Quandl WIKI</a>、FINSABER、腾讯和新浪。部分退市股使用含息复权价格，跨来源单位按重叠行情衔接，部分派息和分拆只作近似。补充行情终止时采用最后有效估值，144 组中 17 组各触发一次，P064 和原版均未触发。2017 年起采用项目 pit_cn_us_20261216 及严格清算。数据可能存在修订和公司行动偏差。</p>
<p>按<a href="https://www.futuhk.com/hans/support/topic2_283">富途香港美股固定收费</a>及<a href="https://www.futuhk.com/cn/support/topic2_417">融资计息</a>建模，负现金按 4.8% 年率、实际天数除以 360 估计，未逐年恢复历史费率。原版在验证期有 7 个交易日收盘仓位超过 200%，因限制只在买入时检查。</p>
<p>复核 144 组排序、两期共 4,265 个交易日的排名与 4,367 笔已存档模拟成交，逐日净值重算误差小于 0.01 美元。验证程序核对训练决策与引擎校验值，未用验证收益调整参数。</p>
<p class="note">训练决策 SHA-256　<code>{sig}</code><br>阿里云研究 futu_turtle　·　010 数据补充　·　011 训练　·　012 验证　·　模拟收益不代表实际账户。</p></section>
</main><script>const data={json.dumps([cb, ca], separators=(",", ":"))};</script>"""
    h += r"""<script>
const $=id=>document.getElementById(id),chart=$("plot"),period=$("period"),mode=$("mode"),color=["#087968","#aa5140","#3455b3","#94762c"],label=["冻结组","原版","纳指 100","仓位折算"];
let width,height,dates,curves,current,dd;
function look(i){
 current=Math.min(Math.max(i,0),dates.length-1);const X=50+(width-65)*current/(dates.length-1);
 $('line').setAttribute("x1",X);$('line').setAttribute("x2",X);
 $("readout").textContent=dates[current]+"　"+curves.map((c,j)=>label[j]+" "+(dd?(c[current]*100).toFixed(2)+"%":c[current].toFixed(3)+" 倍")).join("　|　");
}
function render(reset){
 const a=data[period.selectedIndex];dates=a.days;dd=mode.selectedIndex===1;
 curves=["selected","original","ndx","weighted"].map(k=>{let peak=60000;return a.series[k].map(x=>{peak=Math.max(peak,x);return dd?x/peak-1:x/60000})});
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
 for(let j of [2,3,1,0]){
 const path=curves[j].map((v,i)=>(i?"L":"M")+x(i).toFixed(2)+","+y(v).toFixed(2)).join(" ");
 tags+='<path d="'+path+'" stroke="'+color[j]+'" stroke-width="'+(j?1.3:2)+'" stroke-linejoin="round" fill="none" '+(j===3?'stroke-dasharray="5,3"':'')+'/>'}
 chart.innerHTML=tags+'<line id="line" y1="10" y2="'+(height-34)+'" stroke="#2e4656" stroke-dasharray="3,3"/>';
 look(reset?dates.length-1:current)
}
chart.onpointermove=chart.onpointerdown=e=>look(Math.round((e.clientX-chart.getBoundingClientRect().left-50)*(dates.length-1)/(width-65)));
chart.onkeydown=e=>{if(e.key==="ArrowLeft"||e.key==="ArrowRight"){e.preventDefault();look(current+(e.key==="ArrowLeft"?-1:1))}};
period.onchange=()=>render(true);mode.onchange=window.onresize=()=>render(false);
$('search').oninput=e=>{for(const row of document.querySelectorAll('#grid tbody tr')){row.hidden=!row.cells[0].textContent.includes(e.target.value.toUpperCase().trim())}};
render(true);
</script></body></html>"""
    rows(test / "matched_train.csv", ra)
    rows(test / "matched_validation.csv", rb)
    rows(
        test / "matched_metrics.csv",
        [dict(phase=p, **s["weighted"]) for p, s in [("train", a), ("validation", b)]],
    )
    with (test / "report.html").open("x") as f:
        f.write(h)
    shutil.copyfile(Path(__file__), test / "report_source.py")
    files = {
        "report.html": test / "report.html",
        "data/coverage.csv": early / "frozen/coverage.csv",
        "data/frozen_sha256.json": early / "frozen_sha256.json",
        "data/design.md": early / "design.md",
        "data/sources.md": early / "sources.md",
    }
    for run, label in [(train, "training"), (test, "validation")]:
        for f in run.rglob("*"):
            rel = f.relative_to(run)
            if (
                rel.parts[0] != "code"
                and f.suffix in (".log", ".json", ".csv", ".txt")
                and f.name != "transfer.json"
            ):
                files[label + "/" + str(rel)] = f
    save(test / "transfer.json", {name: sha(file) for name, file in files.items()})
    with zipfile.ZipFile(test / "details.zip", "x", zipfile.ZIP_DEFLATED) as z:
        for k, v in files.items():
            z.write(v, k)
        z.write(test / "transfer.json", "checksums.json")
    exp.mkdir()
    for name in ("report.html", "details.zip"):
        shutil.copyfile(test / name, exp / name)
    print(len(files), sha(exp / "details.zip"), sha(exp / "report.html"))


if __name__ == "__main__":
    main()
