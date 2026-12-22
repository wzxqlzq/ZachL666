"""Small workbook for the core comparison and the exact addon ledger."""

from pathlib import Path
from copy import copy
import sys
from math import isclose
from openpyxl import Workbook, load_workbook
from studies.cn_trade.experiments.report_round1 import (
    sheet,
    table,
    read,
    fill,
    PERIODS,
    AMT,
    PCT,
    SR,
)
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round11 import verify


def main(run):
    verify(run)
    b = Workbook()
    b.remove(b.active)
    b.properties.creator = "cn_trade"
    b.properties.title = "沪深300 · 阶梯加仓、持仓分散和融资"

    def data(k):
        return read(run / (k + ".csv"))

    expected = {}

    def add(name, desc, cols, source):
        fields, labels, types = zip(*[x.split("|") for x in cols.split()], strict=True)
        w = sheet(
            b,
            name,
            "沪深 300   /   " + name + "     ·     cn_trade " + run.name,
            desc,
            [
                max(15, len(label) * 2 + 6, 20 if k == "case" else 0)
                for k, label in zip(fields, labels, strict=True)
            ],
        )
        style = copy(w["A2"].alignment)
        style.wrap_text = True
        w["A2"].alignment = style
        w.row_dimensions[2].height = 36

        def get(r, k, kind):
            v = r[k]
            if not v:
                return None
            if k == "period":
                return PERIODS[v]
            if kind == "s":
                return v
            if kind == "i":
                return int(v)
            if kind == "w":
                return float(v) / 10000
            return float(v)

        values = [
            [get(r, k, kind) for k, kind in zip(fields, types, strict=True)]
            for r in source
        ]
        fmt = dict(s=None, i="#,##0", p=PCT, r=SR, w=AMT, m=AMT, x="0.00000000")
        expected[name] = values
        table(w, labels, values, [fmt[t] for t in types])
        w.freeze_panes = "C5"
        if fields[0] == "case" and len(source) < 100:
            for i, r in enumerate(source, 5):
                g = r["case"].split("_")[1]
                if g in ("C", "C3", "D"):
                    for c in w[i]:
                        c.fill = fill({"C": "CDEEE3", "C3": "FFEED2", "D": "E3EFF9"}[g])
        return w

    def combined(kind):
        return data(kind + "_S0") + data(kind + "_F10")

    def order(items):
        return sorted(
            items,
            key=lambda r: (
                r["period"],
                r["case"].endswith("_U"),
                r["case"].startswith("F10"),
            ),
        )

    summary = order(data("summary"))
    impact = order(combined("impact"))
    delay = order(combined("delay"))
    common = "case|账户|s period|期间|s "
    add(
        "账户收益",
        "2017-01-03 至 2026-12-16，后段接续原净值。S0 海龟，F10 高点回撤 10%。Half、Quarter 无加仓，C、D 第 2 层起抬止损，C3 第 3 层起抬止损。后缀 _U 为无限融资，仅作诊断。",
        common
        + "risk_budget|首仓风险|p opening|期初万元|w closing|期末万元|w annual|年化收益|p sharpe|夏普|r drawdown|最大回撤|p ann_vol|年波动|p usage|平均仓位|p positions_avg|平均持股数|m effective_avg|有效持股数|m adds|加仓成交|i total|累计收益|p peak|净值高点|s trough|净值低点|s recovery|修复日|s",
        summary,
    )
    add(
        "持仓与负债",
        "有效持股数为股票市值权重平方和的倒数，前三大权重按股票市值计算，空仓日取零。净权益包含负现金，仓位为股票市值除以净权益。负债按日末统计，零利率，无强平。",
        common
        + "positions_avg|平均持股数|m effective_avg|平均有效股数|m top1_avg|最大权重均值|p top3_avg|前三大权重均值|p weight_avg|第一大占净值均值|p peak_weight|单股占净值峰值|p usage|平均仓位|p usage_max|最大仓位|p debt_days|负债天数|i debt_max|峰值负债万元|w debt_ratio_max|最大负债占净值|p debt_end|期末负债万元|w min_equity|最低权益万元|w",
        summary,
    )
    add(
        "成交与风险",
        "首仓和加仓都在开盘执行。风险按固定止损位估算并扣成本。最差实亏与单笔估算风险相对首仓信号日净权益，跳空会突破预期风险。",
        common
        + "buys|首仓成交|i entry_partial|首仓缩量|i entry_reject|首仓缺钱|i adds|加仓成交|i add_partial|加仓缩量|i add_cash_fail|加仓缺钱|i layer2|第2层|i layer3|第3层|i layer4|第4层|i risk_avg|组合风险均值|p max_unit_risk|单笔估算风险峰值|p worst_loss|最差实亏|p commission|佣金万元|w slippage|滑点万元|w",
        summary,
    )
    add(
        "收益分解",
        "账户净损益差 = 新增层实际净收益 + 首仓提前退出变化 + 首仓及数量变化。金额为万元。后段扣除 2021 年末累计损益，两个账户期初净值不同。末四列按各自期初净值折算，均为期间累计值。",
        common
        + "base|对照|s pnl_change|净损益差|w add_actual|加仓层净收益|w first_timing|首仓卖点变化|w other_path|首仓及数量变化|w layer2|第2层净收益|w layer3|第3层净收益|w layer4|第4层净收益|w delta_return|累计收益率差|p add_return|加仓贡献|p first_timing_return|首仓卖点贡献|p path_return|其余贡献|p",
        impact,
    )
    add(
        "提前退出",
        "锁定加仓账户实际买入，按原首仓止损及原退出卖出。全仓卖点变化 = 实际净收益减原卖点净收益。原大赢家按盘中曾涨 30% 认定。笔数按实际卖出日，金额按估值期间，单位万元。",
        common
        + "early_exits|提前退出|i improved|其中改善|i early_big|涉及原大赢家|i missed_big|提前离场未达标|i add_original|原卖点加仓收益|w whole_timing|全仓卖点变化|w big_timing|其中大赢家变化|w locked_change|加仓和卖点合计|w other_path|其余变化|w pnl_change|账户净损益差|w",
        impact,
    )
    add(
        "延迟抬止损",
        "比较 C3 和 C。锁定 C 的成交记录，只在恰好两层时取消抬止损，不额外买入。其他变化含后续买入及数量变化。金额为万元。",
        common
        + "base|对照|s delayed|延后卖出|i big|涉及原大赢家|i locked_gain|固定成交变化|w other_path|其他变化|w pnl_change|净损益差|w",
        delay,
    )
    add(
        "配对比较",
        "比较组减对照组，回撤差为正表示回撤减轻。夏普差区间采用 60 日循环分块、配对重抽 5000 次，按历史数据估算。",
        common
        + "base|对照|s annual|年化差|p sharpe|夏普差|r sharpe_low|夏普差下界|r sharpe_high|夏普差上界|r drawdown|回撤差|p positions_avg|持股数差|m effective_avg|有效股数差|m top3_avg|前三大权重差|p usage|平均仓位差|p ann_vol|年波动差|p",
        order(data("contrasts")),
    )
    add(
        "加仓成交",
        "仅列实际成交，日期为开盘成交日。完整申请记录见 add_attempts.csv。单层上限为首单申请股数，成交价含滑点。",
        "case|账户|s date|日期|s symbol|股票代码|s layer|层级|i shares|股数|i price|成交价|x entry|首仓日期|s signal|信号日|s requested|单层上限|i stop_before|原止损|x stop_after|新止损|x cash_after|成交后现金万元|w",
        data("add_fills"),
    )
    path = run / "cap80_credit.xlsx"
    with path.open("xb") as f:
        b.save(f)
    wb = load_workbook(path, read_only=True, data_only=True)
    for name, values in expected.items():
        for r, t in zip(
            wb[name].iter_rows(min_row=5, values_only=True), values, strict=True
        ):
            for a, bval in zip(r, t, strict=True):
                if isinstance(bval, float):
                    assert isclose(a, bval, abs_tol=1e-10)
                else:
                    assert a == bval
    wb.close()
    snap(run, "experiments/report_round11.py", "experiments/report_round1.py")
    print(len(expected), "sheets checked", len(expected["加仓成交"]), "verified fills")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
