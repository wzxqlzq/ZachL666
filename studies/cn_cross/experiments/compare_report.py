"""Consolidate unique portfolio paths and the independent cross-checks."""

from pathlib import Path
from collections import Counter
import sys
from studies.cn_cross.experiments.drawdown import read
from studies.cn_cross.experiments.pyramid_report import (
    PORTFOLIO,
    PERIOD,
    PORT,
    BOOK,
    SCORES,
)
from studies.cn_cross.experiments.fill_report import tab, publish, chart

NAMES = {"trade": "退出机制 017", "select": "选股机制 014", "size": "仓位管理 006"}


def build(wb, root):
    def rows(name):
        return read(root / "tables" / (name + ".csv"))

    data = rows("metrics")
    index = {(x["mode"], x["case"], x["period"]): x for x in data}
    order = "ABCDEHQJGLRSPO"
    assert len(index) == len(data) == 168
    overview = []
    for k, name in PORTFOLIO.items():
        v = dict(portfolio=name)
        for m in "AHBCJ":
            for p in ("all", "post"):
                v[m + p] = index[m, k, p]["sharpe"]
        overview.append(v)
    ws = tab(
        wb,
        "主要结果",
        "阶梯加仓　|　六种组合的夏普",
        "A为原1%不加仓，B为1%阶梯，H为0.5%不加仓，C为0.5%阶梯并上移止损，J为0.5%阶梯且按1%风险限制新增股数。后段从2022年开始。",
        overview,
        PORT
        + "Hall/H全期/n Call/C全期/n Jall/J全期/n Aall/A全期/n Ball/B全期/n Hpost/H后段/n Cpost/C后段/n Jpost/J后段/n Apost/A后段/n Bpost/B后段/n",
    )
    chart(ws, "首仓0.5%　|　不加仓、机械上移与限制数量", 2, 4, 10, 1, "A13")
    effects = []
    for pair in (
        "BA",
        "CH",
        "DQ",
        "EH",
        "LC",
        "JC",
        "JH",
        "GC",
        "GH",
        "RC",
        "SB",
        "PC",
        "OC",
    ):
        for p in ("all", "post"):
            diff = []
            for k in PORTFOLIO:
                a, b = [index[m, k, p] for m in pair]
                diff.append(
                    {
                        f: float(a[f]) - float(b[f])
                        for f in ("annual", "sharpe", "drawdown", "usage", "rate")
                    }
                )
            cnt = Counter(field for d in diff for field, num in d.items() if num > 0)
            effects.append(
                dict(
                    pair=pair[0] + "−" + pair[1],
                    period=p,
                    **{f: cnt[f] for f in diff[0]},
                )
            )
    tab(
        wb,
        "改善组数",
        "改变单一条件后，有几组改善？",
        "分母均为6。比较列左减右，回撤按幅度收窄算改善，仓位列只表示平均资金使用率上升。各组合存在共同交易。",
        effects,
        "pair/方案/t period/区间/t annual/年化提高/i sharpe/夏普提高/i drawdown/回撤收窄/i rate/滚动改善/i usage/仓位提高/i",
    )
    for p, name in (("all", "全期84户"), ("post", "后段84户")):
        tab(
            wb,
            name,
            "全部独立账户　|　同一组合按方案比较",
            "按每账户真实净值计算，金额为万元。通过列要求两段夏普超过1、滚动756日达标率至少80%、全期最大回撤幅度不超过25%。",
            sorted(
                [r for r in data if r["period"] == p],
                key=lambda r: (r["case"], order.index(r["mode"])),
            ),
            BOOK
            + SCORES
            + "opening/期初权益/w end/期末权益/w buys/首仓数/i added/加仓数/i rejected/开仓拒绝/i fixed/止损数/i first_net/首层净利/w add_net/加仓净利/w passes/通过/i",
        )
    tab(
        wb,
        "峰谷日期",
        "五套重点方案　|　全期最大回撤",
        "逐日净值复算。持续为从峰到谷的交易日数，恢复日按首次重新达到前高判定，金额单位万元。",
        sorted(rows("drawdowns"), key=lambda r: (r["portfolio"], r["policy"])),
        BOOK
        + "peak/峰值日/t/17 trough/谷底日/t/17 duration/持续/i drawdown/最大回撤/p recovery/恢复日/t/18 peak_nav/峰值权益/w bottom_nav/谷底权益/w",
    )

    def named(name):
        return [dict(r, origin=NAMES[r["study"]]) for r in rows(name)]

    tab(
        wb,
        "逐笔对账",
        "外部独立实现的加仓记录比对",
        "按账户、加仓日、证券、层数、实际股数完整匹配。相同组合可由多个组独立核对，零成交账户保留。",
        named("trades"),
        "origin/来源/t/20 "
        + BOOK
        + "alias/原代号/t local/交叉回测/i remote/分组回测/i common/相同记录/i left/仅本组/i right/仅分组/i",
    )
    tab(
        wb,
        "业绩对账",
        "按全期和2022年起核对账户",
        "权益误差单位为元，夏普和回撤为绝对误差。通过要求期初和期末差均小于0.0001元，夏普和回撤差均小于十亿分之一。",
        named("accounts"),
        "origin/来源/t/20 "
        + BOOK
        + PERIOD
        + "start/期初差/a end/终值差/a sharpe/夏普差/n dd/回撤差/n ok/通过/i",
    )
    for ws in [wb["业绩对账"]]:
        for row in ws.iter_rows(min_row=5, min_col=5, max_col=8):
            for cell in row:
                cell.number_format = "0.00E+00"


if __name__ == "__main__":
    publish(Path(sys.argv[1]), "pyramid_review", build, 1)
