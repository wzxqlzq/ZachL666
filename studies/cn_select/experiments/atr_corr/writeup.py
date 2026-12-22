"""Tables from the verified account, fill and event histories for this research snapshot."""

from pathlib import Path
import csv
import json
import os

root = Path(os.environ["CN_RUN"])
out = root / "output"


def read(name):
    with (out / (name + ".csv")).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


summary = read("summary")
arms = ["C", "F", "FI", "FR", "FIR"]
keys = ["R4_long", "TW8"]
accounts = {(r["key"], r["arm"], r["period"]): r for r in summary}
check = json.loads((out / "audit.json").read_text())
assert check["actual_adds"] == 3974 and len(summary) == 20
txt = []


def say(x):
    txt.append(x.strip())


def table(cols, rows):
    lines = [
        "|" + "|".join(cols.split()) + "|",
        "|:---|" + "---:|" * (len(cols.split()) - 1),
    ]
    for row in rows:
        assert len(row) == len(cols.split()), row
        lines.append("|" + "|".join(map(str, row)) + "|")
    say("\n".join(lines))


def val(r, field):
    key, _, kind = field.partition(":")
    n = r[key]
    if not kind:
        return n
    if kind == "m":
        return f"{float(n) / 1e4:,.2f}"
    if kind == "p":
        return f"{float(n):.2f}%"
    if kind == "i":
        return str(int(float(n)))
    return f"{float(n):.{int(kind)}f}"


def show(r, g):
    return [val(r, x) for x in g.split()]


def both(columns, fields):
    table(
        columns,
        [
            [k, a, *show(accounts[k, a, p], fields)]
            for k in keys
            for a in arms
            for p in ["2022+"]
        ],
    )


def by_period(columns, fields):
    table(
        columns,
        [
            [k, a, "全期" if p == "full" else p, *show(accounts[k, a, p], fields)]
            for k in keys
            for p in ("full", "2022+")
            for a in arms
        ],
    )


say("""
# 逐层双限后，行业和相关性约束能改善海龟组合吗？

沪深300 · cn_select/016 · 2017-01-03 至 2026-12-16 · 有限现金 · 金额单位为万元

**结论是保留原对照与前向冻结。** 单层5%资金限制显著降低了单股集中度和全期回撤。双限档平均单层初始风险约为净权益的0.146%，远低于0.5%的名义上限。两套选股的全期和2022年以来夏普均下降。行业限制能改善TW8的表现，R4_long未能在后段复现。单独按相关性去重降低了高相关持仓的占比，但两套选股的后段累计收益都下降。所有新方案两段夏普均低于1。

## 1　如何比较

固定R4_long主对照和TW8参照，各自沿用015的510期周10股名单。初始本金1,000万元，55日收盘突破，次开卖出优先、再按代码新开、最后按代码加仓。买卖两侧各收5个基点佣金与5个基点滑点。0.5N阶梯最多4层，仍须在池，首仓以后遇除权息永久停止该持仓的进一步加仓。加仓后统一上移止损，卖出逻辑保持不变。

|方案|首仓与加仓|对新开仓的附加约束|
|---|---|---|
|C|015原阶梯，0.5%首仓，后续以首仓原申请量为上限|无|
|F|每层独立按0.5%风险和5%资金重新定量|无，原周名单双限主对照|
|FI|同F|同一证监会行业已有两只时拒绝|
|FR|同F|与任一持仓近60日收益相关系数达到0.70时拒绝|
|FIR|同F|以上任一条件成立即拒绝|

约束只检查实际新开仓。开盘先卖，保留离池持仓和当天较早已买到的标的作为约束对象。不替补、不强卖、不约束已有股的加仓。筛掉的订单可在以后重新突破时再申请。行业与相关性分别只测试一套预登记口径。

## 2　净权益与稳定性

下表2022年起以2021年末实有净权益和持仓接续，各段终点相同。滚动达标按月末756日夏普严格大于1计数。全期83个窗口，后段23个窗口，互相重叠。
""")
rows = []
for k in keys:
    for a in arms:
        f, b = (accounts[k, a, p] for p in ("full", "2022+"))
        rows.append(
            [
                k,
                a,
                *show(f, "end_equity:m return_pct:p sharpe:3 max_drawdown_pct:p"),
                *show(b, "start_equity:m return_pct:p sharpe:3 max_drawdown_pct:p"),
                f["hits"] + " / " + b["hits"],
            ]
        )
table(
    "选股 方案 期末权益 全期收益 夏普 最大回撤 后段期初权益 后段收益 夏普 最大回撤 达标窗全/后",
    rows,
)
say("""
从C改成F，两套策略的全期回撤幅度分别减少约12.9和12.0个百分点。2022年以来，R4_long最大回撤却从13.77%加深至14.37%，TW8从14.37%加深至15.99%。降低单层资金不能保证每段回撤都缩小。TW8的FIR在新方案中全期夏普最高，仍只有24/83个窗口超过1，未达到原课题80%的稳定性目标。

## 3　ATR%与逐层限量

设E为执行前一个市场交易日的收盘净权益，P为实际含滑点开盘买价，N为首仓信号ATR20并按待单期间权息调整，首仓实际成交后固定。理论风险股数为0.005E/(2N)，资金股数为0.05E/P，可付股数为现金/(1.0005P)。三者取小，首仓再受原待单风险申请量限制，向下取整至100股。资金上限不含佣金。加仓独立计算，未增加单股总上限。

**两条上限在N/P等于5%时相交。** 下表统计全期实际买入，含首仓和加仓。先比较资金与风险，再判断现金能否付足，现金缩量和资金先限可以重叠。实际风险按2N乘成交股数除以E计算，未计跳空等额外损失。
""")
table(
    "选股 版本 买入笔数 ATR%中位 资金先限 风险先限 现金缩量 平均风险% 平均占资% 加仓超首仓实得",
    [
        show(
            r,
            "key arm fills median_atr_pct:p capital_limit risk_limit cash_reduced mean_risk_pct:3 mean_cost_pct:3 over_first_fill",
        )
        for r in read("limits")
        if r["period"] == "full" and r["scope"] == "all" and r["arm"] != "C"
    ],
)
say("""
F的1,828笔实际买入全部由资金上限先限量。所有双限账户共6,523笔买入，均未触及5%的ATR%交点。406笔加仓股数超过首次实得，未出现超过首仓风险申请股数的成交。上述笔数跨账户汇总，含重复的股票与日期。本样本无法分辨在高ATR%情况下额外风险限制是否有独立收益。

## 4　组合分散

日均持股与资金使用率包括空仓日。有效持股数为股票市值权重平方和的倒数，行业集中度HHI为行业市值权重平方和，越低越分散。最大行业和前三股以股票总市值为分母。相关性按可用股票对市值乘积加权，先逐日计算再平均。高相关权重指相关系数达到0.70的股票对所占权重。计算行业和股票权重仅取有仓日，计算相关性仅取有有效配对的日期。
""")
by_period(
    "选股 方案 区间 使用率 持股数 有效持股 前三股 最大行业 行业HHI 加权相关 高相关权重",
    "usage:p names:2 effective:2 top3_pct:p industry_top_pct:p industry_hhi:3 corr:3 high_pair_pct:p",
)
say("""
2022年以来，双限将R4_long、TW8日均最大单股市值占净权益分别从42.39%、44.27%降至18.80%、18.29%。在F基础上再加行业与相关性约束，FIR的高相关权重降至4.12%、3.52%，同时有效持股从4.12、4.31只回落至3.09、3.41只。拒绝新开仓能减少一部分同向暴露，也会让剩下的仓位更集中，现金占比更高。行业股数约束不限制持仓市值，也不会阻止已持有股票继续加仓。

## 5　大赢家的首次买点与持有结果

固定011的独立W4前30共同机会。参考持有期内的重复信号合并，1,064个独立事件剔除35个未完结事件。参考持有期最高复权收盘上涨至少50%的共40个，后段16个。按同股同日首次买入匹配，晚买和重新开仓不回填。实际达标还要求该账户持有至涨幅达到50%。层数按累计达到统计。投入为累计实买金额，利润计费后按首仓所属区间归组。

全期R4_long、TW8分别有22、21次没有入选，后段分别9、6次。其余首次机会的现金漏买与规则拦截列于表中，二者按直接原因互斥。实际订单在行业和相关性被同时触发时只计一次。
""")
by_period(
    "选股 方案 区间 首次捕获 现金漏买 拦截 ≥2层 ≥3层 4层 实达50% 投入 净利润",
    "w_l1 w_cash w_gated w_l2 w_l3 w_l4 w_actual50 w_amount:m w_pnl:m",
)
say("""
后段C到F均多抓到一次参考赢家，但两套策略对应的共同赢家净利润分别从431.90万、536.42万降至104.5万、142.6万左右。投入减少，部分买入后提前触发止损。首次命中次数不能直接代表实际收益。

**TW8的改善集中在少数机会。** 后段FI相对F新增600025、601211、000792，失去600030。其中600025早退亏损，601211加满4层，000792加至2层。下表将000792该次已平仓交易的净利润从后段账户利润中静态扣除，未重新分配现金或重算持仓路径。该项仅用于观察贡献集中度。
""")
rows = []
wins = read("winners")
for a in ("F", "FI", "FR", "FIR"):
    r = accounts["TW8", a, "2022+"]
    trade = next(
        q
        for q in wins
        if q["arm"] == a
        and q["key"] == "TW8"
        and q["symbol"].startswith("000792")
        and q["entry"] == "2025-07-03"
    )
    profit = float(trade["pnl"] or 0)
    rows.append(
        [
            a,
            *show(r, "profit:m"),
            f"{profit / 1e4:,.2f}",
            f"{(float(r['profit']) - profit) / 1e4:,.2f}",
            f"{(float(r['profit']) - profit) / float(r['start_equity']) * 100:.2f}%",
        ]
    )
table("TW8 后段净利润 000792净利润 静态扣除后利润 扣除后利润/期初权益", rows)
say("""
## 6　现金、行业与相关性分别挤出了什么

同股同日首次开仓配对。失去按新账户当时的直接原因分类，规则拦截发生在付现判断之前。可付被拦表示当时有现金至少买一手仍被拦截。新增中的原现金拒绝表示原账户对应买单确因现金不足未成交。其余新增来自旧账户已持有。两账户此前现金和止损路径会相互影响。
""")
table(
    "选股 区间 对比 共同 失去 现金 规则 其中可付被拦 已持有 新增 原现金拒绝 赢家失去/新增",
    [
        [
            r["key"],
            "全期" if r["period"] == "full" else r["period"],
            r["base"] + "→" + r["test"],
            *show(
                r,
                "same lost lost_cash lost_gate lost_affordable_gate lost_held added added_base_cash",
            ),
            val(r, "winner_lost:i") + "/" + val(r, "winner_added:i"),
        ]
        for r in read("switches")
    ],
)
say("""
**600030是约束拦掉大赢家的实例。** 2024-09-25开盘，两个F账户都已有同业000776与601211。600030与601211截至前日的49对有效日收益相关系数为0.722。FI、FR和FIR均拒绝了该次首仓。F买入并加至第2层，R4_long和TW8这笔分别净赚约63.2万、67.5万。

后段下表按实际执行日统计，可反复发单，同一股票可能对应多次尝试，不能与独立机会数相加。
""")
both(
    "选股 方案 首仓成交 首仓现金拒绝 规则拦截 加仓成交 加仓缩量 加仓现金拒绝 卖后已不足 新开耗尽 先加耗尽",
    "first_fill first_cash gated add_fills add_partial add_cash pre_short new_crowd earlier_add",
)
say("""
## 7　数据限制与核验

- 行业源为冻结行情 inputs.json 中登记并核验哈希的 ashare_pit.duckdb 月度证监会行业快照。按上个交易日收盘至少滞后31个日历日取最新整批快照，仅使用行业代码。来源没有逐条公布时间，最后快照为2026-09-24，此后沿用该批次，实际首仓决策使用的快照最老相隔81天。不能排除源表事后修订。FI和FIR以历史快照有效为前提，FR的交易决定不依赖行业。未使用现时行业映射。
- 两只股票以前一收盘为截止，近60个交易日内至少40对共同有效复权收盘简单收益，停牌缺口不补。全期7,529笔可执行首仓判断没有行业缺失，38,349个候选与持仓配对中37个有效样本不足或方差为零，未因此拦截。后段有效配对完整。
- 10个账户独立核对24,170个账户日、101,648条每日持仓、7,529笔首仓执行判断、9,109次加仓申请和3,974笔加仓成交。现金及净权益最大绝对差小于0.000001元。C的10份原账表与015逐字节一致，401笔既有加仓逐笔对上。行业原表复核22,700条月度记录。原100条随机路径仅保留固定版本，不重抽、不改仓位。
- 后段16次参考机会每笔对应6.25个百分点。两选股版本有重叠，两个期间与滚动窗口也互相重叠。历史已用于多轮研究，不能推断这些差异会在前向样本稳定复现。

归档中的 REPRODUCE.md 说明模块、数据、核验命令和CSV口径。
""")
(root / "README.md").write_text("\n\n".join(txt) + "\n")
