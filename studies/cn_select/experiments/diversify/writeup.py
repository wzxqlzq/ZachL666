"""Generate archival tables directly from the verified account summaries."""

import json
from settings import ROOT, OUT, read, specs


def results(name):
    return read(OUT / (name + ".csv"))


a = {(r["key"], r["fund"], r["arm"], r["period"]): r for r in results("summary")}
c = {
    (r["key"], r["fund"], r["arm"], r["period"]): r
    for r in results("cash")
    if r["cohort"] == "all"
}
s = {
    (r["key"], r["base"], r["test"], r["period"]): r
    for r in results("switches")
    if r["fund0"] == r["fund1"] == "finite" and r["cohort"] == "all"
}
proof = json.loads((OUT / "pair_check.json").read_text())
assert len(a) == 48 and proof["winner_totals"] == 48 and proof["adds_verified"] == 5915
text = []


def say(x):
    text.append(x.strip())


def pr(r, col):
    f, _, typ = col.partition(":")
    v = r[f]
    if not typ:
        return v
    if typ == "m":
        return f"{float(v) / 1e4:,.1f}"
    if typ == "p":
        return f"{float(v):.2f}%"
    return f"{float(v):.{int(typ)}f}"


def table(headers, rows):
    lines = [headers, "|:---|" + "---:|" * (headers.count("|") - 2)]
    for row in rows:
        assert len(row) == headers.count("|") - 1
        lines.append("|" + "|".join(map(str, row)) + "|")
    say("\n".join(lines))


def select(r, keys):
    return [pr(r, f) for f in keys.split()]


def performance(fund):
    rows = []
    for k in specs:
        for arm in (
            ["A", "C0", "C", "D0", "D", "CX"]
            if fund == "finite"
            else ["C0", "C", "D0", "D", "CX"]
        ):
            x, y = [a[k, fund, arm, t] for t in ("full", "2022+")]
            rows.append(
                [
                    k,
                    arm,
                    *select(x, "final:m ret:p sharpe:3 dd:p"),
                    *select(y, "ret:p sharpe:3 dd:p"),
                    x["hits"] + " / " + y["hits"],
                ]
            )
    table(
        "|选股|版本|期末权益|全期收益|夏普|最大回撤|2022年起收益|夏普|最大回撤|达标窗 全/后|",
        rows,
    )


def duration(p):
    return "全期" if p == "full" else "2022+"


def cap(fund):
    rows = []
    for k in specs:
        for p in ("full", "2022+"):
            for arm in ("C", "D", "CX"):
                r = a[k, fund, arm, p]
                rows.append(
                    [
                        k,
                        duration(p),
                        arm,
                        r["w_l1"] + "/" + r["w_denom"],
                        r["w_cash"],
                        " / ".join(r["w_l" + n] for n in "234"),
                        *select(r, "w_actual50 w_amount:m w_pnl:m w_add_pnl:m"),
                    ]
                )
    table(
        "|选股|区间|版本|首次买到|现金漏买|至少2 / 3 / 4层|实际达50%|总投入|净利润|加仓分摊|",
        rows,
    )


say("""
# 首仓风险减半，能否让海龟加仓更分散？

沪深300 · cn_select/015 · 2017-01-03 至 2026-12-16 · 除逐股价格、股数和特别标注外，金额为万元。

**有限资金下，首仓风险减半能够分散持仓，但两套选股的全期和2022年以来夏普都下降了。** 2022年以来，0.25%阶梯各多买到一次共同大赢家，仍有约86%至87%的股票市值集中在前三只。两组后段回撤均比0.5%更深。

**无限资金下，加仓扩大绝对收益，同时降低了风险调整后收益。** 分别与同风险不加仓相比，两个选股版本、两档首仓风险和两个重叠期间共八项比较中，累计收益全部提高，夏普全部下降，最大回撤全部加深。取消在池限制能增加高层成交，也会让统一止损提前结束部分大行情。保留原对照与前向冻结。

## 1　账户对照

A为1%首仓不加仓。C0与D0分别为0.5%、0.25%首仓不加仓。C与D首仓风险分别为0.5%、0.25%，按0.5N加至最多4层。CX只对C放开已有持仓加仓时的周名单限制。每个版本都沿用同一套固定周名单、55日收盘突破、次开卖出优先、代码序新开仓优先于加仓、原费用与退出。初始净权益1,000万元。

2022年起接续2021年末净权益与持仓，期末净权益与全期相同。夏普按日收益、零无风险利率、252日年化计算。回撤按各段期初重新计算高水位。表末为月末756日滚动夏普严格超过1的次数，全期83窗、后段23窗，窗口重叠。后段涵盖1,200个交易日。

### 有限资金
""")
performance("finite")
say("""
相同首仓风险下，C比C0的后段夏普分别低约0.14、0.15。D与D0相比，R4_long后段夏普略升约0.01，TW8则下降约0.12，两套回撤均更深。所有有限资金阶梯版本的全期夏普都低于1。A仍是本轮保留的主要原账对照，后段C0的夏普和分散程度也值得保留作参照。

### 无限资金诊断
""")
performance("unlimited")
say("""
报告主表列出配对版本，原A的无限资金结果也存入汇总CSV。可借款账户无强平和利息，负现金按负债进入每日净权益，新增首仓按当时净权益定量。以2022年以来C为例，R4_long与TW8日均股票市值为净权益的249%和265%，峰值约787%和827%。峰值负债约为净权益的6.87倍与7.27倍。绝对收益比较包含显著的敞口变化。

## 2　首仓从0.5%降至0.25%，持仓分散了多少

日均持股数含空仓日。有效持股数取每个有仓日股票市值权重平方和的倒数后平均。前三股占比使用股票总市值作分母，最大单股对净权益占比另列。市值/权益按全部交易日平均。箭头左侧为C，右侧为D。
""")
rows = []
for fund in ("finite", "unlimited"):
    for k in specs:
        for p in ("full", "2022+"):
            x, y = [a[k, fund, z, p] for z in ("C", "D")]
            rows.append(
                [
                    k,
                    "有限" if fund == "finite" else "无限",
                    duration(p),
                    *[
                        pr(x, f) + " → " + pr(y, f)
                        for f in "names:2 effective:2 top3_pct:p top_nav_pct:p usage:p flat".split()
                    ],
                ]
            )
table(
    "|选股|资金|区间|日均持股|有效持股|前三股占比|最大股/权益|市值/权益|空仓天数|", rows
)
say("""
有限资金下，降风险让持仓数增加、头部市值占比下降，平均资金使用率也降低。2022年以来，D的有效持股数仍低于0.5%不加仓C0的4.49、4.63。无限资金时，C与D全期分别有507笔和528笔同股同日首仓，首仓、退出与层数一致，有效持股数几乎不变。降低风险主要减小每只股票相对净权益的规模。以上衡量持仓市值分布，未衡量行业与收益相关性。

## 3　共同大赢家的首次捕获和加仓

沿用011固定的W4每周前30共同机会。参考持仓内重复突破合为一笔。1,064次独立事件中35次尚未结束，剩余1,029次有40次最高复权收盘较首次实际买价上涨至少50%，其中16次在2022年及以后入场。仅同股同日首仓算捕获。后续晚买或重新开仓另计。实际达50%指匹配的首笔持仓在本账户退出前也达到该阈值。层数为累计达到，投入为实际买入金额之和，损益已含费用与公司行动。加仓分摊按实际退出和所有买入股数分配，完整策略效果以账户差额衡量。

全期R4_long、TW8分别未选中22、21次，2022年以来分别未选中9、6次。所列版本没有因已持有或换周取消而漏掉的共同首次买点。表中现金漏买是独立机会数。

### 有限资金捕获
""")
cap("finite")
say("""
从C改到D，全期均由12次增至14次，后段由4次、5次增至5次、6次。两套新增的后段机会都是601728。R4_long共同赢家净利润由431.9万降至134.9万，TW8基本持平，且D的约69%来自601728。后段不加仓时，C0分别买到5、7次，D0分别买到6、9次，均实际达到50%。

### 无限资金捕获
""")
cap("unlimited")
say("""
2022年以来，C与D均买到了当时入选的全部7次、10次机会，各有5次、7次加至第2层，均没有第3层。同期C0、D0持有到达标的分别为7次、10次，C与D分别只剩4次、6次。全体首仓配对显示，加仓令R4_long的236笔共同首仓中101笔更早退出，TW8的244笔中102笔更早退出，随后分别多出30、29笔其他首仓。新增成交不能直接视为增量收益。

**601728展示了现金限制如何改变退出。** TW8的D在2022-09-09开仓。无限资金于09-13加634,600股，统一止损升至3.730225元。09-20收盘3.73元触发止损，09-21卖出，净亏5.4万。有限资金在09-13、09-14均被现金拒绝，09-15加471,100股，止损为3.720220元，09-20没有触发。09-26再加146,000股，10-11加471,100股，最终2023-05-16卖出，净赚370.4万。这个例子反映了成交时点与统一止损的联动，不能据此推断延迟加仓普遍更好。

## 4　现金挤出发生在哪一步

下表的已开仓交易按首仓日分段，首仓拒绝按实际拒单日统计。首仓拒绝与加仓拒绝均按申请次数计算，含同一持仓反复尝试。加仓拒绝按当日能否至少买一手，拆为卖出后已不足、新开仓后才不足、较早加仓后才不足。
""")
rows = []
for k in specs:
    for p in ("full", "2022+"):
        for arm in ("C", "D", "CX"):
            i = k, "finite", arm, p
            rows.append(
                [
                    k,
                    duration(p),
                    arm,
                    a[i]["first_reject"],
                    *select(
                        c[i],
                        "attempts full partial cash pre_short new_crowd earlier_add",
                    ),
                ]
            )
table(
    "|选股|区间|版本|首仓拒绝|加仓申请|足额|缩量|现金拒绝|卖后不足|新开耗尽|先加耗尽|",
    rows,
)
say("""
2022年以来，C的687次、593次加仓现金拒绝中，670次、573次在卖出后就已不够一手。当日新开仓优先直接造成的分别只有14次、16次。下表按同股同日首仓配对，失去和新增均展示总数及其中由未买到账户直接现金拒绝的次数。其他未买到均是信号时已持有。此前仓位、损益、止损和现金路径均可能影响结果。
""")
rows = []
for k in specs:
    for p in ("full", "2022+"):
        for x, y in (("C0", "C"), ("D0", "D"), ("C", "D"), ("C", "CX")):
            r = s[k, x, y, p]
            rows.append(
                [
                    k,
                    duration(p),
                    x + " → " + y,
                    r["same"],
                    r["lost"] + " / " + r["cash_lost"],
                    r["added"] + " / " + r["cash_added"],
                    r["winner_lost"] + " / " + r["winner_added"],
                    r["earlier_exit"],
                ]
            )
table(
    "|选股|区间|变更|相同|失去 / 现金|新增 / 现金|大赢家失去 / 新增|共同中早退|", rows
)
say("""
## 5　只取消加仓的在池要求

CX仅对已持仓的信号和次开加仓取消名单要求，原首仓、除权息禁加、止损和成交顺序不变。以下按加仓实际成交日归组。离池成交指信号或开盘至少一个时点不在名单。损益为对应层分摊，含期末标记。收益率差和夏普差均为完整账户CX减C。
""")
rows = []
for fund in ("finite", "unlimited"):
    for k in specs:
        for p in ("full", "2022+"):
            x, y = [a[k, fund, z, p] for z in ("C", "CX")]
            rows.append(
                [
                    k,
                    "有限" if fund == "finite" else "无限",
                    duration(p),
                    *select(y, "off_fills off_positions off_amount:m off_pnl:m"),
                    f"{float(y['ret']) - float(x['ret']):+.2f}",
                    f"{float(y['sharpe']) - float(x['sharpe']):+.3f}",
                ]
            )
table("|选股|资金|区间|离池成交|涉及持仓|离池投入|离池分摊|收益差百分点|夏普差|", rows)
say("""
有限资金时，CX全期收益及夏普均提高，但后段R4_long夏普降至0.929，TW8升至1.106，后段收益率两者均未超过C。两套后段同日大赢家各少买一次，分别失去601669与600025。跨期起始净值不同，累计收益率和绝对利润可能朝不同方向变化。

无限资金时，离池放开让后段R4_long、TW8共同赢家分别有2次、4次加到第4层，实际持有到上涨50%的却由4次、6次降至2次、3次。TW8的600795因此从首仓加到第4层，但601998、600030与000792均在达到50%之前先触发统一止损。以000792为例，2025-07-03买入，C在第2层后离池，持有至2026-05-15，净赚4,393.2万。CX在2025-07-21、07-23继续加到第4层，止损升至17.9943元，08-01收盘17.99元触发，08-04卖出，净赚5.2万。两账户当时净值和股数不同，这一持仓的盈亏差不能全部归给两笔加仓。

## 6　核验与结论边界
""")
say(f"""
- 保留原100条 pit-weekly-v1 随机路径和既有前向冻结。原A、C0、C有限资金30份账表与014逐字节相同，另核对401笔旧加仓。两种周名单均为510期，每期10股。仅使用现有沪深300行情。
- 独立实现从199只相关证券的原始行情按批重算。共核对58,008个账户日、15,017笔可执行首单、14,254次加仓申请、5,915笔实际加仓、9,731笔持仓。逐日现金和净权益绝对差最大低于0.000002元。已另核对{proof["pair_sides"]:,}项首仓配对状态、960项共同赢家状态和48组共同赢家汇总。
- 后段每笔共同机会对应6.25个百分点，策略共用大量信号，两个期间和滚动窗口互相重叠。多轮历史研究与个别大赢家会放大样本偏差。上述比较不构成独立样本外验证。保留既有冻结规则，未按本轮结果调参或更换前向版本。

复核字段、成本、交易顺序与复现步骤见 REPRODUCE.md。原始账户、加仓清单、归因与逐笔配对见归档 output 目录。
""")
(ROOT / "README.md").write_text("\n\n".join(text) + "\n")
print("Report tables built from", len(a), "rows")
