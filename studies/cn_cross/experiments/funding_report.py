"""Workbook of cash and borrowing diagnostics, with reproducible source files."""

from pathlib import Path
import sys
from studies.cn_cross.experiments.drawdown import read
from studies.cn_cross.experiments.fill_report import tab, chart, publish
from studies.cn_cross.experiments.pyramid_report import PORTFOLIO
from studies.cn_cross.strategies.funding import RATES

LABEL = {
    "cap20": "1% · 买入限20%",
    "cap30": "1% · 买入限30%",
    "cap40": "1% · 买入限40%",
    "taper": "1% · 逐层递减",
    "freepool": "0.5% · 离池可加",
    "late": "0.5% · 延迟抬止损",
}
for funding, fn in [("F", "现金"), ("U", "借款")]:
    for arm, an in [("P", "阶梯"), ("S", "单仓")]:
        for r, v in RATES.items():
            LABEL[funding + arm + r] = fn + " · " + an + " " + f"{v * 100:g}%"

ARM = "portfolio/组合/t/26 plan/方案/t/25 "
BOOK = "period/期间/t/14 " + ARM
PAIR = "period/期间/t/14 portfolio/组合/t/26 left/试验方案/t/24 right/对照方案/t/24 "
SCORES = "annual/年化/p sharpe/夏普/n drawdown/最大回撤/p vol/年化波动/p "
WEIGHTS = "names/平均持股/n effective/有效持股/n weight/第一权重/p weight3/前三权重/p usage/平均仓位/p largest/单股峰值/p "


def label(rows):
    for x in rows:
        x["portfolio"] = PORTFOLIO[x["case"]]
        if "mode" in x:
            x["plan"] = LABEL[x["mode"]]
            if x["mode"][:2] in ("UP", "US", "FP", "FS"):
                x["risk"] = f"{100 * RATES[x['mode'][2:]]:g}%"
        else:
            x["left"] = LABEL[x["trial"]]
            x["right"] = LABEL[x["base"]]
    return rows


def build(wb, root):
    def get(table):
        return label(read(root / "tables" / (table + ".csv")))

    wb.properties.title = "沪深300 · 分散度、加仓与借款"
    data = get("metrics")
    by = {(x["case"], x["mode"], x["period"]): x for x in data}
    effects = get("effects")
    e = {(x["case"], x["trial"], x["base"], x["period"]): x for x in effects}
    primary = []
    for r in RATES:
        f = by["D", "FP" + r, "all"]
        p = by["D", "FP" + r, "post"]
        primary.append(dict(f, post=p["sharpe"], postdd=p["drawdown"]))
    s = tab(
        wb,
        "总览",
        "降低每层风险能分散多少仓位   /   R4_long · 移动10%",
        "初始1000万元，最多四层，每涨0.5N触发。实际股数受现金约束。第一权重按股票内部市值计算，单股峰值按收盘净资产计算。后段为2022年起。",
        primary,
        "risk/首仓风险/t names/平均持股/n effective/有效持股/n weight/第一权重/p usage/平均仓位/p largest/单股峰值/p "
        + SCORES
        + "post/后段夏普/n postdd/后段回撤/p reject_rate/资金拒单率/p fills/加仓笔数/i",
        "B5",
    )
    chart(s, "持有股票数量与按权重折算的有效持股数", 2, 3, 10, 1, "A13")
    chart(s, "全期年化收益率", 7, 7, 10, 1, "H13")
    choices = [
        x
        for x in data
        if x["mode"].startswith("FP")
        or x["mode"] in ("cap20", "cap30", "cap40", "taper")
    ]
    tab(
        wb,
        "现金分散度",
        "买入限额和首仓风险   /   各组合逐档检验",
        "平均持股与仓位包含空仓日。股票内部以持股日为分母，有效持股为权重平方和的倒数。单股超半为单只股票市值超过账户权益一半的天数占比。",
        choices,
        BOOK
        + WEIGHTS
        + "high/单股超半/p invested/持股日占比/p eff_median/有效数中位/n q10/有效数P10/n reject_rate/资金拒单率/p "
        + SCORES,
        "D5",
    )
    tab(
        wb,
        "共同日期",
        "两方案在相同日期的股票内部分散度",
        "补充描述性核对。两边股票仓位均高于门槛才纳入。差额为试验减对照。有效数提升日和下降日占比以共同日期为分母，余下为持平。",
        get("common"),
        PAIR
        + "level/仓位门槛/p days/共同日数/i share/覆盖率/p trial_effective/试验有效数/n base_effective/对照有效数/n effective/有效数差/n improved/提升日占比/p worse/下降日占比/p weight/第一差百分点/d/16 weight3/前三差百分点/d/16 gross/仓位差百分点/d/16",
        "E5",
    )
    credit = []
    for k in "DCABEF":
        for p in ("all", "post"):
            for r in RATES:
                if (k, "UP" + r, "US" + r, p) not in e:
                    continue
                x = e[k, "UP" + r, "US" + r, p]
                a, b = [by[k, m + r, p] for m in ("UP", "US")]
                credit.append(
                    dict(
                        x,
                        risk=a["risk"],
                        sa=b["annual"],
                        pa=a["annual"],
                        ss=b["sharpe"],
                        ps=a["sharpe"],
                        sd=b["drawdown"],
                        pd=a["drawdown"],
                        usage=a["usage"],
                        leverage=a["leverage"],
                        cost=a["annual5"],
                        costbase=b["annual5"],
                    )
                )
    tab(
        wb,
        "无限资金对照",
        "相同首仓风险   /   加仓与单仓的差别",
        "两组都能借款。等波动年化差先把高波动方的日收益按比例缩小，再以相同波动复利比较。按全段历史计算，仅供归因。差额单位为百分点。",
        credit,
        "period/期间/t portfolio/组合/t/25 risk/首仓风险/t sa/单仓年化/p pa/加仓年化/p ss/单仓夏普/n ps/加仓夏普/n sd/单仓回撤/p pd/加仓回撤/p usage/加仓平均仓位/p/17 leverage/加仓峰值仓位/p/17 costbase/付息单仓年化/p/17 cost/付息加仓年化/p/17 target/共同波动/p equal/等波动年化差/d/18 eqdd/等波动回撤差/d/18",
        "D5",
    )
    tab(
        wb,
        "借款压力",
        "零息借款与假设年息5%的压力情景",
        "股票仓位为股票市值除净资产。允许负现金，无保证金和强平。付息仅从原日收益中扣除上日收盘负债率乘5%除以252，未随利息重算委托。",
        [x for x in data if x["mode"].startswith("U")],
        BOOK
        + "usage/平均仓位/p leverage/最高仓位/p peak_day/峰值日期/t/16 borrow/借款天数/i avg_debt/平均负债率/p end_debt/末债万元/w/17 max_debt/峰值债万元/w/17 "
        + SCORES
        + "annual5/付息年化/p sharpe5/付息夏普/n drawdown5/付息回撤/p",
        "D5",
    )
    tab(
        wb,
        "全部账户",
        "三份名单 × 两种退出   /   全部已完成账户",
        "年化按252日。月末及期末完整756日窗口夏普大于1计达标。通过要求两段夏普均大于1、达标率均至少80%且全期回撤幅度不超过25%。借款组只供诊断。",
        data,
        BOOK
        + SCORES
        + "hits/达标窗口/i windows/全部窗口/i rate/达标率/p threshold/过数值门槛/i/17 candidate/可入围/i total/累计收益/p opening/期初万元/w/18 end/期末万元/w/18 "
        + WEIGHTS,
        "D5",
    )
    tab(
        wb,
        "开仓和加仓",
        "每层的资金使用和净损益",
        "按成交日计笔数，初次发单已到开盘执行的买单为分母。缩量包括限额。分层盈亏以同一持仓内累计股数的净损益做差，跨期只计区间变化。",
        data,
        BOOK
        + "tries/执行首单/i buys/首仓成交/i partial/首仓缩量/i reject/资金拒单/i reject_rate/拒单率/p attempts/加仓尝试/i fills/加仓成交/i cash/加仓缺钱/i add_small/加仓缩量/i n4/第四层成交/i leg1/首仓万元/w/17 leg2/二层万元/w/17 leg3/三层万元/w/17 leg4/四层万元/w/17 added/加仓合计万元/w/19",
        "D5",
    )
    tab(
        wb,
        "配对检验",
        "同日配对   /   收益和风险差",
        "全部为试验减对照，回撤差为正表示回撤变浅。等波动为事后估算。夏普差使用相同交易日循环分块抽样5000次，列出95%区间，未作多重校正。",
        effects,
        PAIR
        + "annual/年化差百分点/d/16 drawdown/回撤差百分点/d/16 sharpe/夏普差/n low60/60日下界/n high60/60日上界/n low20/20日下界/n high20/20日上界/n low120/120日下界/n high120/120日上界/n effective/有效数差/n weight/第一差百分点/d/16 equal/等波动年化差/d/18 eqdd/等波动回撤差/d/18",
        "E5",
    )
    tab(
        wb,
        "分年收益",
        "按年切分   /   2026年截至12月16日",
        "每个自然年的首个交易日承接上一年末权益，未重置持仓。",
        get("years"),
        ARM + "year/年度/i ret/收益率/p",
    )
    tab(
        wb,
        "逐笔检查",
        "逐日复算   /   权益、订单和净价差风险",
        "加仓后净价差风险按统一止损及各层成本计算，分母为首仓信号日权益。隔夜跳空和交易成本可能导致损失更大。最高实现损失只含已平仓交易。",
        label(read(root / "audit/checks.csv")),
        ARM
        + "days/交易日/i orders/新开与退出委托/i/19 trades/持仓笔数/i attempts/加仓尝试/i fills/加仓成交/i max_stock/最高单股/p max_risk/加后峰值风险/p/18 over/加后超1%次数/i/18 loss1/实亏超1%笔数/i/18 max_loss/最大实亏比例/p/18",
    )


if __name__ == "__main__":
    publish(Path(sys.argv[1]), "funding", build, 2)
