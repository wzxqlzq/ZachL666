"""Produce the combined comparison. Uses archived inputs and outputs, no external JavaScript."""

from pathlib import Path
import sys, json, statistics, zipfile
from .report import table, tab, pct, num
from .market import rows


def build(a, b, c, dest):
    assert all((x / "ledger_check.csv").is_file() for x in [a, b, c])

    def get(p):
        return json.loads(p.read_text())

    def bytag(p):
        return {r["tag"]: r for r in table(p)}

    orig = bytag(a / "main.csv")
    more = bytag(b / "main.csv")
    limits = bytag(c / "main.csv")
    eq = get(b / "equal14/summary.json")

    def detail(d):
        return [pct(d[k]) for k in ("total", "y25", "y26", "mdd")] + [num(d["sharpe"])]

    def groups(path):
        return {
            (r["tag"], r["test"]): float(r["total"]) for r in table(path / "probes.csv")
        }

    ga, gb, gc = map(groups, [a, b, c])

    def win(g, key, ref, prefix):
        comparisons = [
            v - g[ref, k]
            for (tag, k), v in g.items()
            if tag == key and k.startswith(prefix)
        ]
        return sum(x > 1e-7 for x in comparisons)

    chosen = get(a / "picks2025.json")
    reset = bytag(a / "reset2026.csv")
    picks = [
        [kind, orig[tag]["title"], pct(orig[tag]["y25"]), pct(reset[tag]["total"])]
        if tag
        else [kind, "无入选规则", "—", "—"]
        for kind, tag in chosen.items()
    ]
    full = []
    for k, v in orig.items():
        full.append(
            [
                v["group"],
                v["title"],
                *detail(v),
                pct(reset[k]["total"]),
                pct(ga[k, "slip10"]),
                str(win(ga, k, "base", "extra_")) + "/10" if k != "base" else "—",
            ]
        )
    focus = [
        [orig[k]["title"], *detail(orig[k]), orig[k]["fills"]]
        for k in (
            "base",
            "top2",
            "close",
            "noopen",
            "once",
            "noadd",
            "halfadd",
            "exit20",
            "risk075",
            "stock75",
        )
    ]
    titles = {
        "all14": "14 股均可开仓",
        "rank20": "20 日前四",
        "rank15": "15 日前四",
        "rank25": "25 日前四",
        "rank30": "30 日前四",
        "top3": "20 日前三",
        "top5": "20 日前五",
        "bottom4": "20 日末四",
        "weekly": "每周首日更新前四",
        "risk075": "入围后每层 0.75%",
        "risk05": "入围后每层 0.5%",
        "exit20": "入围后 20 日退出",
        "once": "入围后单股每天最多买一次",
        "close": "入围后收盘确认开仓",
        "halfadd": "入围后加仓减半",
        "rank20max4": "同时最多持有 4 只",
        "risk754": "最多四只、单层 0.75%",
        "rankhalf4": "最多四只、单层 0.5%",
        "all14risk075": "全池、单层 0.75%",
        "all14risk05": "全池、单层 0.5%",
        "original": "原四股",
    }
    labels = {
        "raw_free": "全池 · 无单股金额上限",
        "leaders_free": "前四 · 无单股金额上限",
        "raw_100": "全池 · 单股 100%",
        "leaders_100": "前四 · 单股 100%",
        "raw_75": "全池 · 单股 75%",
        "leaders_75": "前四 · 单股 75%",
    }
    tests = [
        [titles[k], *detail(more[k])]
        for k in (
            "original",
            "all14",
            "rank20",
            "rank20max4",
            "risk075",
            "risk05",
            "exit20",
        )
    ] + [["14 股等权持有", *detail(eq)]]
    moretable = [
        [titles[k], *detail(more[k]), pct(more[k]["avg_exposure"])] for k in titles
    ]
    limitsTable = [
        [labels[k], *detail(limits[k]), pct(gc[k, "year26"])] for k in labels
    ]
    robust = []
    for k, ref, g, root, label in [
        ("rank20", "all14", gb, b, "20 日前四 · 自然退出"),
        ("leaders_free", "raw_free", gc, c, "最多四只"),
        ("leaders_100", "raw_100", gc, c, "最多四只 · 单股 100%"),
        ("leaders_75", "raw_75", gc, c, "最多四只 · 单股 75%"),
    ]:
        pool = table(root / "permutations.csv")
        perm = [
            float(x["total"])
            for x in pool
            if (x.get("tag") == k if root == c else x["risk"] == "0.01")
        ]
        assert len(perm) == 100
        observed = float((limits if root == c else more)[k]["total"])
        robust.append(
            [
                label,
                pct(observed),
                pct(g[k, "year26"]),
                pct(g[k, "slip10"]),
                pct(g[k, "stale"]),
                pct(g[k, "reverse"]),
                str(win(g, k, ref, "omit_")) + "/14",
                pct(statistics.median(perm)),
                str(sum(x >= observed for x in perm)) + "/100",
            ]
        )
    dates = []
    charts = {}
    for root, key, label in [
        (b, "original", "原四股"),
        (b, "equal14", "14 股等权"),
        (b, "rank20", "20 日前四"),
        (b, "risk05", "前四 · 每层 0.5%"),
        (b, "exit20", "前四 · 20 日退出"),
        (c, "leaders_100", "前四 · 最多四只 · 单股 100%"),
        (c, "leaders_75", "前四 · 最多四只 · 单股 75%"),
        (b, "all14", "全池海龟"),
    ]:
        values = table(root / key / "daily.csv")
        if charts:
            assert [r["date"] for r in values] == dates
        else:
            dates = [r["date"] for r in values]
        charts[label] = [round(float(r["equity"]) / 600 - 100, 4) for r in values]
    assert len(dates) == 491
    rows(
        dest / "curves.csv",
        [
            dict(date=d, **{k: v[i] for k, v in charts.items()})
            for i, d in enumerate(dates)
        ],
    )
    header = "方案 累计收益 2025 2026至期末 最大回撤 夏普"
    page = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>海龟 V8.2 美股策略优化研究 · 006–008</title>
<style>
*{{box-sizing:border-box}}body{{font:15px/1.72 -apple-system,"PingFang SC",sans-serif;color:#162e42;background:#f2f5f7;margin:0;font-variant-numeric:tabular-nums}}
main{{max-width:1160px;margin:auto;padding:28px 22px 70px}}section,header{{background:white;border-radius:16px;padding:24px 30px;margin:0 0 16px}}
header{{background:#122e40;color:#fff}}header small{{color:#7ee3c6;letter-spacing:2px}}h1{{margin:7px 0 8px;font-size:30px}}h2{{font-size:21px;margin:0 0 10px}}p{{margin:10px 0}}b,a,summary{{color:#006854}}summary{{cursor:pointer;font-weight:600;padding:8px 0}}
.grid{{display:grid;grid-template-columns:repeat(3,1fr);border-top:1px solid #425969;margin-top:20px;padding-top:16px;gap:12px;color:#cfe3e8}}strong{{display:block;font-size:26px;color:#fff}}
.note{{color:#566d7c;font-size:13px}}.scroll{{overflow:auto;margin:10px 0}}table{{border-collapse:collapse;width:100%;text-align:right;font-size:14px;white-space:nowrap}}td,th{{border-bottom:1px solid #e5ebec;padding:9px 11px}}th{{font-weight:500;color:#476274;background:#eef3f6}}td:first-child,th:first-child{{text-align:left;position:sticky;left:0;background:#f5f9fa}}tbody tr:hover td{{background:#e6f8f2}}
select{{font:inherit;border:1px solid #a9bebf;background:white;color:#006854;padding:6px;border-radius:6px;max-width:100%}}svg{{width:100%;display:block;font-size:14px;fill:#556a79}}#legend{{display:flex;gap:16px;flex-wrap:wrap;font-weight:600;margin:8px 0}}#point{{font-size:14px;min-height:26px}}
@media(max-width:680px){{main{{padding:10px}}header,section{{padding:16px}}h1{{font-size:24px}}.grid{{grid-template-columns:1fr}}svg{{font-size:23px}}}}
</style>
<main><header><small>FUTU TURTLE / US　006–008</small><h1>海龟 V8.2 · 五项交易规则复测</h1>
初始资金 60,000 美元，买后持仓市值上限为净值的两倍。以下三组按共同样本 2025-01-02 至 2026-12-16 比较。
<div class="grid"><div>原四股 · 累计收益<strong>{pct(more["original"]["total"])}</strong>最大回撤 {pct(more["original"]["mdd"])}</div><div>14 股按 20 日强度选股<strong>{pct(more["rank20"]["total"])}</strong>最大回撤 {pct(more["rank20"]["mdd"])}</div><div>14 股等权持有<strong>{pct(eq["total"])}</strong>最大回撤 {pct(eq["mdd"])}</div></div></header>
<section><h2>先验证选股，保留原策略作对照</h2>
<p>每天开盘前按上一交易日结束时的 20 日涨幅排名。前四名有资格新开仓，仍需满足海龟突破条件。持仓落出前四时继续按原策略加仓或退出。这会使持股数高于四只，样本内最多五只。原策略只声明四个交易标的，扩大股票池需要单独改造和模拟验证。</p>
<label>对比曲线　<select id="candidate"></select></label><div id="legend"></div><svg id="chart" viewBox="0 0 1000 302" role="img" aria-label="各组合每日累计收益率"></svg><div id="point"></div>
<p class="note">下拉选择方案，移动指针或触摸曲线查看当日累计收益。曲线用每日收盘净值，回撤用每根小时线结束时的净值。</p>
{tab(header, tests)}
<p>收益主要来自 2025 年。2026 年延续持仓只赚 4.78%，同期等权 4.90%。改为 2026 年空仓重启，前四名组收益 {pct(gb["rank20", "year26"])}。扩大股票池与筛选规则各有影响，应分别看全池、不筛选和等权对照。</p>
<details><summary>展开选股窗口、加仓、退出与风险对照</summary>{tab(header + " 平均仓位", moretable)}
<p class="note">未特别注明的变体沿用每日 20 日涨幅前四、单层 1%、1 ATR 加仓和 10 日低点退出。全池指不设排名筛选，仍需满足突破信号。14 股等权仅首日买入并持有，按整股预算、相同交易费和滑点，含税前股息。</p></details></section>
<section><h2>集中度与随机对照</h2><p>未设单股市值上限时，20 日前四组的买后单股峰值为净值的 135.06%。以下单独限制同时持有四只，分别对比同一金额上限下是否使用排名。单股上限仅约束新增买入，整层买不下则跳过。</p>
{tab(header + " 2026空仓重启", limitsTable)}
<p>单股上限从 100% 降至 75% 后，筛选组累计收益从 {pct(limits["leaders_100"]["total"])} 降到 {pct(limits["leaders_75"]["total"])}，低于同上限且不筛选的 {pct(limits["raw_75"]["total"])}。买入顺序和额度不足会改变后续交易。</p>
{tab("方案 原收益 2026空仓重启 滑点10bp 日指标多滞后一天 标的逆序 剔除胜出 随机中位数 随机不低于方案", robust)}
<p class="note">剔除胜出为逐只拿掉一股后，筛选收益超过同条件未筛选组的次数。随机对照把每天入围资格按同一张随机映射表转给其他股票，允许部分代码不变，保留入围名单的更替节奏。使用 100 张固定随机映射。各测试共享行情，频数不能当作未来胜率或统计显著性。每日通道和 ATR 多滞后一天的测试保持 EMA 不变。</p></section>
<section><h2>原四股逐项对照</h2>
<p>原四股样本延长至 2026-12-21。对齐 005 的 170 笔成交与 3,446 个小时净值。51 轮交易中，11 轮盈利均曾达到四层。达到四层取决于后续行情，不能作为入场时可见的信息。最大单轮盈利约 14,127 美元，超过全期净利润 9,631 美元。</p>
{tab(header + " 成交笔数", focus)}
<p>原四股中，75% 单股买入上限改善了收益和回撤，但换成另外十只股票构成的十个四股组合，只有 {win(ga, "stock75", "base", "extra_")} 组跑赢各自基准。每只每天最多买一次在其中 {win(ga, "once", "base", "extra_")} 组跑赢，但在原池收益变化很小。若主要目标是降低回撤，可比较单层风险 0.75% 的代价。</p>
<details><summary>查看全部 36 组，包括五个组合方案</summary>{tab("环节 " + header + " 2026空仓重启 滑点10bp 换股胜出", full)}
<p class="note">按原版 200% 额度、1 ATR 间距、单层 1% 起算，每行仅改变所述项目。换股胜出以另外十股按代码排序循环选连续四只，得到十个彼此重叠的组合，对比相同股票下的原版海龟。只在 2025 年内计算训练指标时，改动仅使用先前可见行情。</p></details>
<details><summary>仅用 2025 年选择各项规则，再从 2026 年空仓启动</summary>
{tab("环节 2025入选规则 2025收益 2026重启收益", picks)}
<p class="note">2025 年平仓至少十轮，最大回撤至多比原版深两个百分点，夏普超过原版时取该项最高者。原版在 2026 年空仓重启为 {pct(reset["base"]["total"])}。两年的原版表现已知，以上均为历史回顾。</p></details></section>
<section><h2>执行口径与局限</h2><p>原标的 TSLA、NVDA、LLY、AAPL。额外使用项目原有小时缓存 AMZN、CAT、COST、GOOGL、JNJ、JPM、KO、MSFT、PG、XOM。该固定样本有事后选股偏差，未构建历史全市场名单。006 后才集中研究 20 日排名。007 后才测试单股金额与四持仓限制。三轮共享期间，缺少全新样本外证据。</p>
<p>根据富途 V8.2 编辑器备份和启动日志复现做多路径。纽约时段首轮仅准备数据，上一完整小时最高价突破前 20 日高点、通过 EMA89 和低点过滤后，下一时段开盘模拟成交。每层按净值 1% 除以 2 ATR 向下取整股，ATR 为 14 日均值。加仓与止损以触发线为基准，单股 4 层、全市场 10 层。上一小时最低价跌破止损或 10 日低点则退出。数据缺口跳过，分红税前入账，未平仓按市值估值。</p>
<p>沿用<a href="https://www.futuhk.com/hans/support/topic2_283">富途香港固定式收费</a>假设，单边滑点 5 bp，美元融资按<a href="https://www.futuhk.com/cn/support/topic2_417">年率 4.8%</a>及实际天数除 360 按月结转。个人优惠、逐股融资限额、追保与强平未模拟。年化按 252 日、夏普用日收益。收益已计入费用、滑点及融资。实盘回调与行情数据可能不同。</p></section></main>"""
    page += CHART.replace("PAYLOAD", json.dumps([dates, charts], ensure_ascii=False))
    with (dest / "report.html").open("x") as f:
        f.write(page)
    with zipfile.ZipFile(
        dest / "details.zip", "x", compression=zipfile.ZIP_DEFLATED
    ) as z:
        for path in [a, b, c]:
            for f in sorted(path.rglob("*")):
                rel = f.relative_to(path)
                if (
                    f.is_file()
                    and rel.parts[0] not in ("code", "cache")
                    and f.suffix in (".csv", ".json", ".txt", ".log")
                ):
                    z.write(f, str(Path(path.name) / rel))
        for k in ["report.html", "curves.csv"]:
            z.write(dest / k, k)


CHART = """<script>
const [days, data]=PAYLOAD;
const chart=document.querySelector('#chart'),pick=document.querySelector('#candidate'),label=document.querySelector('#point');
const keys=Object.keys(data);for(const x of keys.slice(2))pick.add(new Option(x,x));
function draw(){
 const labels=[keys[0],keys[1],pick.value],colors=['#798ca1','#b56719','#007966'];
 const set=labels.flatMap(k=>data[k]),lo=Math.min(-10,Math.floor(Math.min(...set)/20)*20),hi=Math.ceil(Math.max(...set)/20)*20;
 const x=i=>64+885*i/(days.length-1), y=v=>15+(hi-v)*246/(hi-lo);
 let s='';
 for(let n=lo;n<=hi;n+=20)s+='<path stroke="#dfe6ed" d="M64 '+y(n)+' H950"/><text text-anchor="end" x="56" y="'+(y(n)+5)+'">'+n+'%</text>';
 for(let i=0;i<days.length;i+=82)s+='<text x="'+x(i)+'" y="288" text-anchor="middle">'+days[i].slice(0,7)+'</text>';
 labels.forEach((key,j)=>{s+='<polyline stroke="'+colors[j]+'" stroke-width="'+(j===2?2.8:1.65)+'" fill="none" points="'+data[key].map((v,i)=>x(i).toFixed(1)+','+y(v).toFixed(1)).join(' ')+'"/>'});
 chart.innerHTML=s+'<line id="at" y1="12" y2="262" stroke="#5f798c" stroke-dasharray="3 3"/>';
 document.querySelector('#legend').innerHTML=labels.map((k,i)=>'<span style="color:'+colors[i]+'">● '+k+'</span>').join('');
 function hover(i){const at=document.querySelector('#at');at.setAttribute('x1',x(i));at.setAttribute('x2',x(i));label.textContent=days[i]+'　'+labels.map(k=>k+' '+data[k][i].toFixed(2)+'%').join('　')}
 chart.onpointermove=e=>{const box=chart.getBoundingClientRect();hover(Math.max(0,Math.min(days.length-1,Math.round(((e.clientX-box.left)*1000/box.width-64)/885*(days.length-1)))))};hover(days.length-1);
}
pick.onchange=draw;draw();
</script></html>"""
if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
