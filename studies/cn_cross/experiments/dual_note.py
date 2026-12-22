"""Verified result tables in Chinese. Interpretation is documented separately."""

from pathlib import Path
import sys
from studies.cn_cross.experiments.dual_report import LABEL
from studies.cn_cross.experiments.drawdown import read


def render(root):
    def table(s):
        return read(root / "tables" / (s + ".csv"))

    account = {(r["case"], r["mode"], r["period"]): r for r in table("metrics")}
    exposure = {
        (r["case"], r["mode"]): r
        for r in table("layers")
        if r["period"] == "all" and r["layer"] == "全部"
    }
    effects = table("effects")
    lines = []
    put = lines.append

    def fields(row, keys):
        return " | ".join(
            format(float(row[key]), fmt)
            for key, fmt in (word.split("/") for word in keys.split())
        )

    for k, title in [("D", "移动10%退出"), ("C", "海龟20日低点退出")]:
        put("## R4_long 配" + title + "\n")
        put(
            "权重按股票内部市值计算。有效持股为每日持股权重平方和的倒数，按有持股日取平均。平均持股和股票仓位按全部交易日计算。单股峰值是单只股票收盘市值相对账户净资产的最高比例。后段为2022年起。\n"
        )
        put(
            "| 每层风险和资金方案 | 年化 | 夏普 | 最大回撤 | 后段夏普 | 平均持股 | 有效持股 | 平均仓位 | 第一权重 | 单股峰值 | 加仓次数 |"
        )
        put("|" + " --- |" * 11)
        for m in [
            "FS100",
            "FS050",
            "FP050",
            "limit050",
            "R",
            "DS",
            "H25",
            "D",
            "H75",
            "H10",
            "D20",
            "Q25",
            "Q50",
            "Q75",
            "Q10",
            "L",
            "G",
            "J",
            "single",
            "equal",
            "decay",
        ]:
            r = dict(account[k, m, "all"], recent=account[k, m, "post"]["sharpe"])
            put(
                "| "
                + LABEL[m]
                + " | "
                + fields(
                    r,
                    "annual/.2% sharpe/.3f drawdown/.2% recent/.3f names/.2f effective/.2f usage/.2% weight/.2% largest/.2% fills/.0f",
                )
                + " |"
            )
        put("")
    put("## 每层的风险和资金哪个先到上限\n")
    put(
        "以下固定R4_long配移动10%退出。每笔买入都计一次，含首仓和加仓。主导以整手取整前两种预算对应的股数比较，等值归入风险。现金不足、首单申请量、额外单股上限仍可能进一步缩量。风险和资金实际使用比例按每笔成交等权，均相对该层预算权益。\n"
    )
    put(
        "| 每层风险和资金方案 | 总笔数 | 风险主导 | 资金主导 | 资金主导占比 | 平均ATR% | 平均实际风险 | 平均实际资金 |"
    )
    put("|" + " --- |" * 8)
    for m in [
        "L",
        "Q50",
        "D",
        "G",
        "J",
        "H25",
        "H75",
        "H10",
        "Q25",
        "Q75",
        "Q10",
        "D20",
        "R",
    ]:
        put(
            "| "
            + LABEL[m]
            + " | "
            + fields(
                exposure["D", m],
                "n/.0f risk/.0f fund/.0f fundshare/.2% atrp/.2% ruse/.3% fuse/.2%",
            )
            + " |"
        )
    put("")
    put("## 六种组合的共同方向\n")
    put(
        "三份每周10股名单分别为cap80、R4_long和TW8，各配两种退出。单元格为六种组合中试验较对照改善的数量。夏普差区间按60交易日循环配对分块，5000次抽样。等波动将波动较高的一方按日同比例缩至较低者，再复利计算年化，仅作事后归因。\n"
    )
    for p, span in [("all", "全期"), ("post", "2022年起")]:
        put("### " + span + "\n")
        put(
            "| 试验 | 对照 | 有效持股增 | 回撤变浅 | 年化升 | 夏普升 | 等波动年化升 | 夏普差95%区间全正 |"
        )
        put("|" + " --- |" * 8)
        for m, n in [
            ("D", "R"),
            ("D", "FP050"),
            ("D", "limit050"),
            ("D", "DS"),
            ("D20", "D"),
            ("H25", "D"),
            ("H75", "D"),
            ("H10", "D"),
            ("Q50", "D"),
            ("equal", "single"),
            ("decay", "single"),
            ("decay", "equal"),
        ]:
            rows = [
                r for r in effects if (r["period"], r["trial"], r["base"]) == (p, m, n)
            ]
            assert len(rows) == 6
            put(
                "| "
                + LABEL[m]
                + " | "
                + LABEL[n]
                + " | "
                + " | ".join(
                    str(sum(float(x[key]) > 1e-10 for x in rows))
                    for key in [
                        "effective",
                        "drawdown",
                        "annual",
                        "sharpe",
                        "equal",
                        "low60",
                    ]
                )
                + " |"
            )
        put("")
    return "\n".join(lines)


if __name__ == "__main__":
    print(render(Path(sys.argv[1])))
