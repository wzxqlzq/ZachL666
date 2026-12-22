"""Report risk-limited alternatives and the non-tradable fixed-buy decomposition."""

from pathlib import Path
from math import fsum
import sys
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.fill_report import tab, chart, publish
from studies.cn_cross.experiments.pyramid_report import (
    PORTFOLIO,
    POLICY,
    PORT,
    BOOK,
    PERIOD,
    SCORES,
)
from studies.cn_cross.validation.refill import check

POLICIES = dict(POLICY, G="G  按预算抬止损", J="J  按预算减股数")


def build(wb, run):
    def get(label):
        return [
            dict(
                **r,
                portfolio=PORTFOLIO[r["case"]],
                policy=POLICIES.get(r.get("mode"), ""),
            )
            for r in read(run / "tables" / (label + ".csv"))
        ]

    metrics = get("metrics")
    data = {(x["case"], x["mode"], x["period"]): x for x in metrics}
    book = []
    for k, name in PORTFOLIO.items():
        values = {
            m + p: data[k, m, p]["sharpe"] for p in ("all", "post") for m in "HCGLJR"
        }
        book.append(dict(portfolio=name, **values))
    ws = tab(
        wb,
        "两个选择",
        "控制整仓风险　|　不同执行方式的夏普",
        "H为0.5%首仓不加，C加后统一上移2N止损，J保持原止损并减少加仓股数，G按预算设止损，L原止损不限加仓风险，R按C再限制股数。",
        book,
        PORT
        + "Hall/H全期/n Call/C全期/n Jall/J全期/n Gall/G全期/n Lall/L全期/n Rall/R全期/n Hpost/H后段/n Cpost/C后段/n Jpost/J后段/n Gpost/G后段/n Lpost/L后段/n Rpost/R后段/n",
    )
    chart(ws, "H、C、J 三组全期夏普", 2, 4, 10, 1, "A13")
    summary = get("exit_summary")
    changed = [r for r in get("exit_trace") if int(r["changed"])]
    impact = []
    for r in summary:
        if r["period"] != "all":
            continue
        v = [x for x in changed if x["case"] == r["case"]]
        gain = fsum(max(0, float(x["change"])) for x in v)
        loss = fsum(min(0, float(x["change"])) for x in v)
        limited = fsum(float(x["change"]) for x in v if x["overlap"] == "0")
        check(gain + loss, r["timing"])
        impact.append(dict(**r, gain=gain, loss=loss, limited=limited))
    write(run / "tables/exit_sensitivity.csv", impact)
    tab(
        wb,
        "提前退出",
        "固定C的所有买入，只改卖点",
        "正数代表上移止损更有利，金额为万元。剔除重叠指延长持仓时没有出现同股再次开仓的交易。",
        impact,
        PORT
        + "entries/原持仓/i earlier/提前卖出/i helped/改善/i hurt/变差/i gain/受益合计/w loss/损失合计/w timing/合计差额/w overlap/同股重叠/i limited/剔除重叠后/w/18",
    )
    tab(
        wb,
        "损益拆分",
        "C与L完整账户的净损益差　|　万元",
        "中间模拟保留C实际首仓与每次加仓，可能出现重叠持仓。剩余差额涵盖其余交易、时序、现金与持仓变化。后段取各账户区间净损益。",
        summary,
        PORT
        + PERIOD
        + "actual/C实际/w shadow/固定买入模拟/w/18 original/L实际/w timing/仅改卖点/w rest/剩余差额/w total/C减L合计/w",
    )
    tab(
        wb,
        "提前退出逐笔",
        "425笔提前退出及其持仓重叠标记",
        "差额为C实际减保留初始止损的逐笔模拟。净利单位万元。退出日为空代表期末未平仓。",
        sorted(changed, key=lambda x: float(x["change"])),
        PORT
        + "symbol/股票/t/16 entry/开仓日/t/16 layers/层数/i actual_exit/原卖出日/t/16 shadow_exit/模拟卖日/t/16 overlap/重叠/i pnl/实际净利/w shadow/模拟净利/w change/差额/w post_change/后段差额/w",
        "D5",
    )
    tab(
        wb,
        "全部账户",
        "相同首仓，不同止损和加仓数量",
        "每次只改变计划中指定的机制，2022年起继承原权益和持仓。",
        sorted(metrics, key=lambda r: (r["period"], r["case"], r["mode"])),
        BOOK
        + PERIOD
        + SCORES
        + "added/加仓数/i rejected/新单现金拒绝/i/17 first_net/首层万元/w add_net/后续层万元/w worst5/最差5日/p",
    )
    tab(
        wb,
        "风险",
        "按止损估算与实际发生的损失",
        "净风险按持仓成本减统一止损价值，基于首次信号权益。实际损益包含隔夜与滑点等影响。最高风险为加仓发生时的峰值。",
        get("risk"),
        BOOK
        + "max_risk/最高净风险/p max_loss/最重单笔亏损/p/18 loss1/亏超1%笔数/i max_stock/单股峰值/p episode/指定区间/p attempts/加仓申请/i fills/成交/i part/未达一层上限/i/20",
    )
    tab(
        wb,
        "配对区间",
        "配对夏普和收益差异",
        "比较列左减右，最大回撤差正数有利。置信区间为60日循环分块5000次历史重抽，未校正多重比较。",
        get("effects"),
        PORT
        + PERIOD
        + "pair/比较/t sharpe/夏普差/n low/下界/n high/上界/n annual/年化差百分点/d/18 drawdown/回撤差百分点/d/18",
    )
    tab(
        wb,
        "分层",
        "实际成交分层　|　万元",
        "按累计持有的各层利润逐层做差，不重复归入分红。",
        get("layers"),
        BOOK
        + PERIOD
        + "layer/层数/i buys/买入笔数/i amount/成交额/w profit/净利/w contribution/贡献百分点/d/18",
    )


if __name__ == "__main__":
    publish(Path(sys.argv[1]), "pyramid_stops", build, 1)
