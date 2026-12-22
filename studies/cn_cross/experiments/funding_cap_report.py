"""Append the exploratory 20% cap interaction to the verification workbook."""

from pathlib import Path
import sys
from studies.cn_cross.experiments.drawdown import read
from studies.cn_cross.experiments.funding_compare_report import build as base
from studies.cn_cross.experiments.fill_report import tab, publish


def build(wb, root):
    base(wb, root)
    tab(
        wb,
        "上限配对区间",
        "追加试验   /   20%买入上限与每层风险",
        "全期与后段分别按日配对，列出95%分块区间。等波动年化差为事后将高波动一侧缩至较低波动后复利比较，单位为百分点。全部为探索性对照。",
        read(root / "tables/intervals.csv"),
        "period/期间/t portfolio/组合/t/26 plan/试验/t/25 control/对照/t/25 delta/夏普差/n low60/60日下界/n high60/60日上界/n low20/20日下界/n high20/20日上界/n low120/120日下界/n high120/120日上界/n equal/等波动年化差/d/18",
        "D5",
    )
    rows = read(root / "tables/caps.csv")
    for p, span in [("all", "全期"), ("post", "2022年起")]:
        tab(
            wb,
            "叠加上限" + span,
            "自有资金与20%单股买入上限   /   " + span,
            "追加探索。上限只在买入时生效，自然上涨可超限。风险档位指首仓预算。有效持股数按有仓日，单股峰值按权益。通过须同时满足原全期与后段门槛。",
            rows,
            "portfolio/组合/t/26 plan/方案/t/25 "
            + " ".join(
                p + f
                for f in "annual/年化/p sharpe/夏普/n drawdown/最大回撤/p rate/窗口达标率/p names/平均持股/n effective/有效持股/n usage/平均仓位/p weight/第一权重/p weight3/前三权重/p largest/单股峰值/p fills/加仓笔数/i".split()
            )
            + " passed/通过/i",
        )


if __name__ == "__main__":
    publish(Path(sys.argv[1]), "funding_compare", build, 0)
