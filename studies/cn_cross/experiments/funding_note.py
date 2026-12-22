"""Produce the data tables in the research note from the sealed run's audited CSVs."""

from pathlib import Path
import sys
from studies.cn_cross.experiments.drawdown import read
from studies.cn_cross.experiments.funding_report import LABEL
from studies.cn_cross.strategies.funding import RATES


def render(root):
    def rows(t):
        return read(root / "tables" / f"{t}.csv")

    records = rows("metrics")
    effects = rows("effects")
    lookup = {(r["case"], r["mode"], r["period"]): r for r in records}
    lines = []
    add = lines.append

    def fmt(r, fields):
        return " | ".join(
            format(float(r[field]), code)
            for field, code in (v.split("/") for v in fields.split())
        )

    for k, label in (("D", "R4_long 配移动10%退出"), ("C", "R4_long 配海龟退出")):
        add("## 自有资金下的" + label + "\n")
        add(
            "持股数按所有交易日计算。有效数按持股日的股票权重平方和取倒数再平均。第一权重以股票市值为分母，单股峰值以账户净资产为分母。拒单率只计到达执行环节的首单中因现金不足而被拒的比例。\n"
        )
        add(
            "| 方案 | 年化 | 夏普 | 最大回撤 | 后段夏普 | 持股数 | 有效数 | 第一权重 | 单股峰值 | 平均仓位 | 拒单率 | 加仓次数 |"
        )
        add("|" + " --- |" * 12)
        for m in (
            ["FS100"]
            + ["FP" + q for q in RATES]
            + ["cap20", "cap30", "cap40", "taper", "freepool", "late"]
        ):
            a = dict(lookup[k, m, "all"], recent=lookup[k, m, "post"]["sharpe"])
            add(
                "| "
                + LABEL[m]
                + " | "
                + fmt(
                    a,
                    "annual/.2% sharpe/.3f drawdown/.2% recent/.3f names/.2f effective/.2f weight/.1% largest/.1% usage/.1% reject_rate/.1% fills/.0f",
                )
                + " |"
            )
        add("")
    add("## 不限制现金时的主组合\n")
    add(
        "假设负现金为负债，保留本金1000万元，按扣除债务后的权益定量。下列两边都允许借款。仓位指股票市值除以权益。付息列按前一日收盘负债占权益乘假设年息5%除以252，从原路径日收益中扣除。未重算订单，不含强平和保证金。\n"
    )
    add(
        "| 首仓 | 单仓年化 | 阶梯年化 | 单仓夏普 | 阶梯夏普 | 单仓回撤 | 阶梯回撤 | 阶梯平均仓位 | 阶梯峰值仓位 | 阶梯付息年化 | 同波动年化差 |"
    )
    add("|" + " --- |" * 11)
    for r in RATES:
        a, b = [lookup["D", x + r, "all"] for x in ("UP", "US")]
        x = next(
            e
            for e in effects
            if (e["trial"], e["base"], e["case"], e["period"])
            == ("UP" + r, "US" + r, "D", "all")
        )
        add(
            "| "
            + f"{RATES[r] * 100:g}% | "
            + fmt(
                dict(a, no=b["annual"], ns=b["sharpe"], nd=b["drawdown"]),
                "no/.2% annual/.2% ns/.3f sharpe/.3f nd/.2% drawdown/.2% usage/.1% leverage/.1% annual5/.2%",
            )
            + f" | {float(x['equal']) * 100:+.2f} 个百分点 |"
        )
    add("")
    add(
        "同波动列取两条路径较低的历史波动率，按固定比例缩小较高一方的每日收益，再复利计算年化差。依赖事后信息，只用于解释差异。\n"
    )
    add("## 三份名单与两种退出交叉验证\n")
    add(
        "每格为试验相比对照出现该变化的组合数。三份名单为 cap80、R4_long、TW8，各配20日低点退出和10%移动退出。合计六组，共用股票和历史，不能当作六份独立样本。\n"
    )
    for p, period in [("all", "全期"), ("post", "2022年起")]:
        add("### " + period + "\n")
        add(
            "| 试验 | 对照 | 有效数升 | 年化升 | 夏普升 | 回撤变浅 | 等波动年化升 | 夏普差区间全正 |"
        )
        add("|" + " --- |" * 8)
        for m, n in [
            ("FP050", "FP100"),
            ("FP025", "FP050"),
            ("FP025", "FS100"),
            ("cap20", "FP100"),
            ("cap30", "FP100"),
            ("cap40", "FP100"),
            ("taper", "FP100"),
            ("freepool", "FP050"),
            ("late", "FP050"),
        ] + [(code + "P" + r, code + "S" + r) for code in ["F", "U"] for r in RATES]:
            z = [
                a for a in effects if (a["trial"], a["base"], a["period"]) == (m, n, p)
            ]
            assert len(z) == 6
            add(
                "| "
                + LABEL[m]
                + " | "
                + LABEL[n]
                + " | "
                + " | ".join(
                    str(sum(float(a[f]) > 1e-10 for a in z))
                    for f in [
                        "effective",
                        "annual",
                        "sharpe",
                        "drawdown",
                        "equal",
                        "low60",
                    ]
                )
                + " |"
            )
        add("")
    add(
        "配对区间采用60个交易日循环分块抽样5000次，列示夏普差95%区间下界大于零的组合数。20日、120日敏感性和逐项差额见工作簿。未校正多重比较，所有历史均已用于研究。"
    )
    return "\n".join(lines)


if __name__ == "__main__":
    print(render(Path(sys.argv[1])))
