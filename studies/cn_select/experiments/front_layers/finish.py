"""Report, final cross checks and supplementary single-name path results."""

from settings import ROOT, OUT, specs, plan, read, write
from statistics import mean, stdev
from math import sqrt, isclose


def source(n):
    return read(OUT / (n + ".csv"))


summary = source("summary")
allrows = {(r["key"], r["scheme"], r["period"]): r for r in summary}
ex = [r for k in specs for r in read(OUT / k / "exclude.csv")]
assert all(float(r["max_difference"]) < 0.001 for r in ex)
assert len(ex) == 36
write(OUT / "exclude.csv", ex)
exmap = {(r["key"], r["scheme"], r["period"], r["exclude"]): r for r in ex}
for t in summary:
    k, s, p = t["key"], t["scheme"], t["period"]
    f = OUT / k / s
    z = [r for r in read(f / "curve.csv.gz") if r["date"] >= t["start"]]
    v = float(t["opening"])
    top = v
    dd = 0
    daily = []
    for r in z:
        e = float(r["equity"])
        daily.append(e / v - 1)
        v = e
        top = max(top, v)
        dd = min(dd, v / top - 1)
    for x, y in [
        (v, t["closing"]),
        (dd, t["drawdown"]),
        (mean(daily) / stdev(daily) * sqrt(252), t["sharpe"]),
        ((v / float(t["opening"])) ** (252 / len(z)) - 1, t["annual"]),
    ]:
        assert isclose(x, float(y), abs_tol=1e-10)
    if p == "post":
        assert t["closing"] == allrows[k, s, "all"]["closing"]
        assert t["opening"] == next(
            q["opening"]
            for q in source("annual")
            if q["key"] == k and q["scheme"] == s and q["year"] == "2022"
        )
gateinfo = []
for k in specs:
    for s in plan["extensions"]:
        first = [q for q in read(OUT / k / s / "orders.csv.gz") if q["layer"] == "1"]
        assert all(r["snapshot"] < r["date"] for r in first)
        gateinfo.append(
            dict(
                key=k,
                scheme=s,
                orders=len(first),
                missing=sum(not q["industry"] for q in first),
                first_snapshot=min(q["snapshot"] for q in first),
                last_snapshot=max(q["snapshot"] for q in first),
            )
        )
write(OUT / "gates.csv", gateinfo)
print("Checked 56 summary rows and 18 exclusion paths", gateinfo)
out = []


def say(x):
    out.append(x.strip())


def tbl(head, records):
    lines = [
        "|" + "|".join(head.split()) + "|",
        "|:---|" + "---:|" * (len(head.split()) - 1),
    ]
    for r in records:
        assert len(r) == len(head.split()), r
        lines.append("|" + "|".join(map(str, r)) + "|")
    say("\n".join(lines))


def values(r, cols):
    v = []
    for col in cols.split():
        f, _, kind = col.partition(":")
        x = r[f]
        if kind == "m":
            x = f"{float(x) / 1e4:,.2f}"
        if kind == "p":
            x = f"{float(x):.2%}"
        if kind == "s":
            x = f"{float(x):.3f}"
        v.append(x)
    return v


def both(k, s):
    return [allrows[k, s, t] for t in ("all", "post")]


def performance(schemes):
    output = []
    for k in specs:
        for s in schemes:
            a, b = both(k, s)
            output.append(
                [
                    k,
                    s,
                    a["main_rank"] or "补充",
                    *values(a, "closing:m annual:p sharpe:s drawdown:p"),
                    *values(b, "annual:p sharpe:s drawdown:p"),
                    a["hits"] + " / " + b["hits"],
                ]
            )
    tbl(
        "选股 方案 排名 期末万元 全期年化 全期夏普 全期回撤 后段年化 后段夏普 后段回撤 达标窗全/后",
        output,
    )


say("""
# 首仓比例与分层止损的沪深300历史检验

cn_select/017　·　2017-01-03 至 2026-12-16　·　初始1,000万元　·　有限资金

**按全期回撤幅度不超过30%、再看全期夏普的标准，两套原周名单的首选都是US，即一次买入、无加仓。** TW8的US全期夏普1.024，回撤−29.84%，距上限仅约0.16个百分点。2022年以来夏普1.204，回撤−13.49%。R4_long的US全期夏普0.987，回撤−27.58%。若要求保留加仓，R4_long的最高夏普来自UB，TW8来自LB，两者均采用15%首仓和5%第二层。

**分层止损提高了持有大赢家的能力。** 固定相同投入比例，十个U与L配对中八个全期夏普提高。分层止损在预算前移到首仓后仍有帮助，但不保证降低回撤。TW8的US剔除第一贡献股600089后全期夏普降至0.959。仅作历史诊断，原前向冻结保持不动。

## 1　主组

U统一上移止损，L按每层实际买价减2N分别止损。收盘确认后下次可交易开盘卖触发层，第一层或通道触发直接清仓，部分减仓后停加。每持仓的名义风险和资金上限分别为1%与20%，各层按相同比例分配。E、T、H、K、B、S依次对应资金占比5/5/5/5、8/6/4/2、10/5/3/2、12/4/2/2、15/5、20。S只有首仓，US是方案代码。每笔买入用首仓信号日与执行前一交易日收盘权益的较小值重算，两项预算均不滚动。

22个主组账户均满足回撤上限。每套选股单独按全期夏普排名。后段自2022年起连续计算，期末权益不变。最右列为756日月末滚动夏普严格超过1的窗口数，分母为全期83、后段23。全期与后段均不设额外稳定性门槛。
""")
performance(["UE", "LE", "UT", "LT", "UH", "LH", "UK", "LK", "UB", "LB", "US"])
say("""
TW8的US全期期末4,991.00万元，后段累计收益约136.02%。全期最大回撤从2018-01-26高点延续至2019-01-03低点。尽管后段23个窗口夏普全部高于1，全期只有39/83，最低约0.429。R4_long的US后段22/23，全期38/83。两套US的全期夏普高于所有加仓主方案，不能仅凭后段稳定性推断未来表现。

## 2　相同首仓分配下，分层止损带来的变化

差值为L减U。回撤差为有符号回撤之差，正值表示回撤变浅。同日共同捕获只计两者均在固定参考买点买入的机会。新增持至50%是L仍持有至少一层而U已提前退出的笔数。按全期统计。
""")
r = [x for x in source("pairs") if x["period"] == "all" and x["base"].startswith("U")]
tbl(
    "选股 配对 夏普差 回撤差 共同捕获 新增持至50% 失去持至50% 赢家净利差万元",
    [
        [
            x["key"],
            x["base"] + "→" + x["test"],
            *values(
                x,
                "delta_sharpe:s delta_drawdown:p winners_same newly_held50 lost_held50 delta_winner_pnl:m",
            ),
        ]
        for x in r
    ],
)
say("""
两个K组中，R4_long的全期夏普由0.802升至0.863，TW8由0.730升至0.882。两套名单各有5次共同交易在采用分层止损后才持有至上涨50%。R4_long的最大回撤同时加深1.77个百分点。每次触发减仓，剩余仓位和可用现金都可能改变后续开仓，净值差包含这部分影响。

## 3　行业与收益相关性

预先固定LK作为补充组，其首仓使用总预算的60%。I拦截同证监会行业已有两只的新增持仓，R拦截近60个交易日内与任何持仓收益相关系数达到0.70的新增持仓，IR为任一条件触发。其余不变，不递补、不强卖。这些补充方案不混入原周名单主排名。
""")
performance(["LK", "LK_I", "LK_R", "LK_IR"])
say("""
TW8的LK_I全期夏普0.958、回撤−25.13%，优于原LK的0.882和−28.05%。R4_long的行业限制单独使用只提高约0.008夏普，IR组合提高约0.077。单独相关性限制对两套名单的全期和后段夏普都有负面影响。

沿用016固定历史月度快照，至少滞后上一交易日收盘31个自然日。源表没有逐条公布时间，最后一批为2026-09-24，此后沿用，无法排除事后修订。没有借用当前行业标签。相关性只用执行前已知且两股共同有效的至少40组相邻交易日收益。

## 4　大赢家和现金挤出

固定011的共同W4前30参考机会，参考持仓内重复突破合并，剔除未完结事件。全期40次、后段16次最高复权收盘涨幅达到50%的机会。按同股同日首次买入计捕获。持至50%要求自身持有期内达到门槛，已减仓但保留首仓也计。净利润含匹配持仓所有买卖、费用和公司行动。现金漏买与规则拦截按首次机会去重，不计后续重新申请。减仓按实际部分卖出日统计，允许同一持仓多次减仓。
""")
for period, label in [("all", "全期"), ("post", "2022年以来")]:
    say("### " + label)
    tbl(
        "选股 方案 首仓成交 部分卖出 捕获 持至50% ≥2层 4层 现金漏买 规则拦截 赢家投入万元 赢家净利万元",
        [
            [
                k,
                s,
                *values(
                    allrows[k, s, period],
                    "first_fills reductions captured held50 w2 w4 miss_cash miss_gate winner_cost:m winner_pnl:m",
                ),
            ]
            for k in specs
            for s in [
                "UE",
                "LE",
                "LH",
                "UK",
                "LK",
                "UB",
                "LB",
                "US",
                "LK_I",
                "LK_R",
                "LK_IR",
            ]
        ],
    )
say("""
后段LK两套选股各抓到6次且全部持至50%，各只有两次加到第2层，均未到第4层。US的R4_long只抓到4次，TW8抓到7次。提高首仓可使首次买到的股票获得较多投入，但会挤占其他新仓现金，捕获数量与最终利润需要分开判断。

## 5　实际剔除重放

下表分别剔除000792和各自全期贡献最高的股票，不开该股、不替补，从头重算所有买卖、权益与现金。遇两者重合只跑一次。共18条压力路径。最大贡献股是事后识别的，剔除结果不参与排名。表内均为夏普，回撤取剔除最大贡献股的全期值。
""")
rows = []
for k in specs:
    for s in ["US", "LK", "LK_I", "LK_R", "LK_IR"]:
        f, p = both(k, s)
        top = f["top_symbol"]
        x = [exmap[k, s, v, g] for g in ("000792.SZSE", top) for v in ("all", "post")]
        rows.append(
            [
                k,
                s,
                top,
                *values(f, "top_pnl:m sharpe:s"),
                *values(p, "sharpe:s"),
                *[values(r, "sharpe:s")[0] for r in x],
                *values(x[2], "drawdown:p"),
            ]
        )
tbl(
    "选股 方案 最大股 贡献万元 原全 原后 去000792全 去000792后 去最大股全 去最大股后 去最大股回撤",
    rows,
)
say("""
TW8的US剔除000792后仍有1.021全期夏普，剔除600089后降至0.959。R4_long的US剔除000876后由0.987降至0.855。TW8 LK_I的最大贡献股为000792，剔除后全期夏普降至0.920，后段由1.083降至0.999，低于未限制行业的LK后段1.013。独立于该股的全期行业改善仍可见，后段优势不稳。

## 6　复核及边界

两种程序独立核对67,676个账户日、47,220次买入执行尝试、8,822笔加仓、11,722笔卖出，其中2,169次为部分卖出。每日现金和净权益最大绝对差低于0.000001元。另用公共海龟方法验证452,422个有效行情日，复现016原双限对照4,834个账户日及980笔加仓。另见 REPRODUCE.md 和 output/checks.json。

样本反复用于研究，两套名单与滚动窗口均有重叠。全期回撤约束是历史筛选条件，无法保证未来回撤上限。原100条随机路径、公共代码和既有前向冻结均保留。
""")
(ROOT / "README.md").write_text("\n\n".join(out) + "\n")
