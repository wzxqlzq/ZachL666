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
from studies.cn_trade.experiments.round10 import verify


def main(run):
    verify(run)
    b = Workbook()
    b.remove(b.active)
    b.properties.creator = "cn_trade"
    b.properties.title = "沪深300 · 阶梯加仓与统一止损"

    def data(k):
        return read(run / (k + ".csv"))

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
        table(w, labels, values, [fmt[t] for t in types])
        w.freeze_panes = "C5"
        if fields[0] == "case" and len(source) < 100:
            for i, r in enumerate(source, 5):
                g = r["case"].split("_", 1)[1]
                if g in ("C", "C_flat", "Half"):
                    for c in w[i]:
                        c.fill = fill(
                            {"C": "CDEEE3", "C_flat": "FFEED2", "Half": "E3EFF9"}[g]
                        )
        return w

    summary = sorted(
        data("summary"), key=lambda r: (r["period"], r["case"].split("_")[0] != "S0")
    )
    common = "case|账户|s period|期间|s "
    add(
        "账户收益",
        "2017-01-03 至 2026-12-16。后段接续 2021 年末持仓和权益。S0 为海龟，F10 为回撤 10%。A 首仓 1%，Half 首仓 0.5%。C_flat 只加仓，C 加仓并抬止损。另三组仅作辅助比较。",
        common
        + "opening|期初万元|w closing|期末万元|w total|累计收益|p annual|年化收益|p sharpe|夏普|r drawdown|最大回撤|p peak|高点|s trough|低点|s recovery|修复日|s buys|首仓数|i adds|加仓数|i usage|平均仓位|p commission|佣金万元|w slippage|滑点万元|w",
        summary,
    )
    add(
        "风险与止损",
        "组合风险按日收盘统一固定止损价估算，含双边成本、分红和股数变化，分母为当日权益。单笔最大风险和最差实亏以首仓信号日权益为分母，按首次买入日和卖出日分别归组。止损不保证成交价格。",
        common
        + "risk_avg|本金风险均值|p risk95|本金风险95分位|p risk_max|本金风险最大|p mark_to_stop_max|市值至止损最大|p max_unit_risk|单笔最大风险|p worst_loss|最差实亏|p over_one|曾超1%笔数|i peak_weight|单股最大权重|p stop|止损笔数|i raised_only|单独触发抬高线|i",
        summary,
    )
    add(
        "现金与层数",
        "申请在下一市场日仅尝试一次。实际买到正股数即占一层。首仓缩量不改变每层上限。低现金占比统计日末可用现金低于权益 1% 的交易日。",
        common
        + "buys|首仓数|i entry_partial|首仓缩量|i entry_reject|首仓缺钱未买|i attempts|加仓尝试|i adds|加仓成交|i add_partial|加仓缩量|i add_cash_fail|加仓缺钱未买|i gap_veto|开盘价过低|i ex_veto|权息取消|i quote_veto|无报价|i pool_veto|离池|i layer2|第2层|i layer3|第3层|i layer4|第4层|i after_partial|首仓缩量后加仓|i low_cash|低现金占比|p",
        summary,
    )
    add(
        "大赢家与卖早",
        "按平仓日分期。以权息调整首仓成交价为基准，盘中曾涨 30% 定义大赢家。卖早只看可观察的盈利交易，卖出后 20 个市场日内最高复权收盘较卖出日开盘再涨至少 10%。",
        common
        + "closed|平仓数|i winners|盘中达30%|i confirmed|收盘达30%|i kept|卖时较首仓涨30%|i kept_cost|净收益达30%|i winner_net|大赢家万元|w observed|可观察|i early|卖早数|i early_rate|卖早比例|p big_obs|大赢家可观察|i big_early|大赢家卖早|i",
        summary,
    )
    add(
        "统一止损配对",
        "锁定 C_flat 的首仓和实际加仓直至抬高止损提前退出，取消此后的买入。按原平仓日归组，不再投资。实际账户同日买入比较另列。金额为万元。",
        "exit_rule|退出规则|s period|期间|s flat_closed|原平仓数|i same_buy|实际同日买入|i C_earlier|实际更早退出|i flat_big|原大赢家|i lock_earlier|固定成交早退|i improved|改善笔数|i lock_earlier_big|其中原大赢家|i big_net|大赢家变化|w other_net|其余变化|w lock_net|总变化|w new_won|盈利可观察|i sold_early|卖早笔数|i",
        data("stop_pairs"),
    )
    add(
        "配对差值",
        "独立账户差值均为比较组减对照组。回撤差为正代表回撤变浅。按 60 个交易日循环配对重抽 5,000 次，夏普差 95% 区间仅作历史诊断。",
        "exit_rule|退出规则|s period|期间|s group|比较组|s control|对照组|s annual|年化差|p sharpe|夏普差|r drawdown|回撤差|p low|夏普差下界|r high|夏普差上界|r",
        data("contrasts"),
    )
    fills = data("add_fills")
    add(
        "逐笔加仓",
        "仅列真实成交。价格含滑点，原始精度见 add_fills.csv。原申请股数为首单成交日的 requested，full 表示足额，partial 表示受现金限制。日期和代码可筛选。",
        "case|账户|s date|成交日期|s symbol|股票代码|s shares|成交股数|i layer|层数|i entry|首仓日期|s signal|信号日期|s N|首仓N|x interval|间隔N|r requested|原申请股数|i first_filled|首仓实际股数|i prev_price|上次买价|x trigger|触发价|x close|信号收盘价|x open_price|开盘价|x price|成交价|x commission|佣金元|m stop_before|成交前止损|x stop_after|成交后止损|x cash_before|成交前现金元|m cash_after|成交后现金元|m status|成交情况|s",
        fills,
    )
    path = run / "cap80_pyramid.xlsx"
    with path.open("xb") as f:
        b.save(f)
    wb = load_workbook(path, read_only=True, data_only=True)
    for r, t in zip(
        wb["账户收益"].iter_rows(min_row=5, values_only=True), summary, strict=True
    ):
        for j, k, scale in (
            (3, "closing", 10000),
            (5, "annual", 1),
            (6, "sharpe", 1),
            (7, "drawdown", 1),
        ):
            assert isclose(r[j] * scale, float(t[k]), abs_tol=1e-10)
    for r, x in zip(
        wb["逐笔加仓"].iter_rows(min_row=5, values_only=True), fills, strict=True
    ):
        assert r[:4] == (x["case"], x["date"], x["symbol"], int(x["shares"]))
    wb.close()
    snap(run, "experiments/report_round10.py", "experiments/report_round1.py")
    print(len(b.sheetnames), "sheets,", len(fills), "verified fills")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
