"""A stand-alone comparison workbook for the frozen cap80 study."""

import json
from math import isclose
from pathlib import Path
import sys

from openpyxl import Workbook, load_workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.chart.series import SeriesLabel
from openpyxl.formatting.rule import ColorScaleRule

from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.report_round1 import (
    sheet,
    line,
    table,
    band,
    read,
    mark,
    TEAL,
    NAVY,
    PCT,
    SR,
    AMT,
    PERIODS,
)
from studies.cn_trade.experiments.report_round2 import note
from studies.cn_trade.strategies.round3 import CASES, PRIMARY, GAPS, STARTS

CORE = ("annual", "sharpe", "drawdown", "ratio")
TITLES = ["年化收益", "夏普", "最大回撤", "利润回吐率"]
FORMATS = [PCT, SR, PCT, PCT]
PER = ("all", "post")
FOCUS = (*PRIMARY, "A20_12", "A30_12", "F18", "G3C", "H30")


def vals(r, fields):
    return [float(r[f]) if r[f] else None for f in fields]


def compare(w, keys, a):
    band(w, 3, "退出规则", 1, 2)
    band(w, 3, "全期   2017-01-03 至 2026-12-16", 3, 6, TEAL)
    band(w, 3, "2022 年以来   2022-01-04 至 2026-12-16", 7, 10, TEAL)
    data = [
        [k, CASES[k].name] + vals(a[k, "all"], CORE) + vals(a[k, "post"], CORE)
        for k in keys
    ]
    table(w, ["编号", "规则与阈值"] + TITLES * 2, data, [None, None] + FORMATS * 2)
    for j in range(2, 10):
        best = (min if j in [5, 9] else max)(r[j] for r in data)
        for i, r in enumerate(data, 5):
            if r[j] == best:
                mark(w.cell(i, j + 1))
    w.freeze_panes = "C5"


def heatmap(book, a):
    w = sheet(
        book,
        "启动时机",
        "同一回撤幅度下，等待盈利有没有帮助？",
        "横向为允许从最高价回撤的幅度，纵向为启动所需最高浮盈。每块内绿色较优，橙色较弱。回吐率越低越好。",
        [24] + [16] * 7,
    )
    pos = 4
    for p in PER:
        for name, field, fmt in zip(TITLES, CORE, FORMATS, strict=True):
            band(
                w, pos, PERIODS[p] + "   /   " + name, bg=TEAL if p == "post" else NAVY
            )
            line(w, pos + 1, ["启动时机"] + [f"回撤 {g}%" for g in GAPS], header=True)
            for i, t in enumerate((0, *STARTS)):
                codes = [f"A{t}_{g:02d}" if t else f"F{g:02d}" for g in GAPS]
                line(
                    w,
                    pos + 2 + i,
                    [f"最高浮盈 {t}%" if t else "买入即跟踪"]
                    + [float(a[k, p][field]) for k in codes],
                    [None] + [fmt] * 7,
                )
            lo, hi = ("B8EDDF", "F7CEB0") if field == "ratio" else ("F7CEB0", "B8EDDF")
            w.conditional_formatting.add(
                f"B{pos + 2}:H{pos + 5}",
                ColorScaleRule(
                    start_type="min",
                    start_color=lo,
                    mid_type="percentile",
                    mid_value=50,
                    mid_color="F7FAFC",
                    end_type="max",
                    end_color=hi,
                ),
            )
            pos += 7
    w.freeze_panes = "B4"


def charts(book, data, a):
    w = sheet(
        book,
        "净值与回撤",
        "两段净值与回撤   /   对比 10% 回撤线的启动时机",
        "图按月末及期末取点，回撤用每日净值计算后取月末值。图上可能看不到月中低点，精确最大回撤见主表。",
        [15] * 15,
    )
    src = sheet(
        book,
        "月度取点",
        "月末净值及回撤   /   主比较五组",
        "按左侧期间筛选。起点净值设为 1，后段保留期初持仓，回撤峰值从 2021 年末重新计算。",
        [17, 16] + [14] * 10,
    )
    records = []
    for p in PER:
        base = {k: float(a[k, p]["opening"]) for k in PRIMARY}
        highs = {k: 1.0 for k in PRIMARY}
        start = len(records) + 5
        records.append([PERIODS[p], "期初"] + [1.0] * 5 + [0.0] * 5)
        for i, r in enumerate(data):
            if p == "post" and r["day"] < "2022":
                continue
            nav = [float(r[k]) / base[k] for k in PRIMARY]
            dd = []
            for k, v in zip(PRIMARY, nav, strict=True):
                highs[k] = max(highs[k], v)
                dd.append(v / highs[k] - 1)
            if i + 1 == len(data) or data[i + 1]["day"][:7] != r["day"][:7]:
                records.append([PERIODS[p], r["day"][:7]] + nav + dd)
        end = len(records) + 4
        for is_dd in (False, True):
            ch = LineChart()
            ch.width, ch.height = 18.4, 10
            ch.title = PERIODS[p] + (" · 回撤" if is_dd else " · 净值")
            ch.legend.position = "b"
            ch.y_axis.numFmt = "0%" if is_dd else "0.0"
            ch.x_axis.tickLblSkip = 24 if p == "all" else 12
            ch.x_axis.tickLblPos = "low"
            for j, color in enumerate(
                ["8194A3", "006560", "D47A28", "795BB2", "2661A2"]
            ):
                col = 3 + j + 5 * is_dd
                ch.add_data(Reference(src, min_col=col, min_row=start, max_row=end))
                series = ch.series[-1]
                series.tx = SeriesLabel(v=PRIMARY[j])
                series.graphicalProperties.line.solidFill = color
                series.graphicalProperties.line.width = 29000 if j == 1 else 18000
                series.smooth = False
            ch.set_categories(Reference(src, min_col=2, min_row=start, max_row=end))
            w.add_chart(ch, ("I" if is_dd else "A") + ("4" if p == "all" else "25"))
    w.freeze_panes = "A3"
    table(
        src,
        ["期间", "月末"] + list(PRIMARY) + [x + " 回撤" for x in PRIMARY],
        records,
        [None, None] + [SR] * 5 + [PCT] * 5,
    )


def main(run):
    def load(name):
        return read(run / "metrics" / f"{name}.csv")

    a = {(r["case"], r["period"]): r for r in load("accounts")}
    m = {(r["case"], r["period"]): r for r in load("matched")}
    audit = json.loads((run / "metrics/audit.json").read_bytes())
    book = Workbook()
    book.remove(book.active)
    sizes = [14, 36] + [14] * 8
    w = sheet(
        book,
        "要点",
        "沪深 300   /   cap80   /   第三轮   ·   移动止盈从何时开始？",
        "固定 55 日突破、单笔风险 1%、2 ATR20 初始止损。前五行为主比较，其余展示有代表性的参数。绿色标出本页各列最优值。",
        sizes,
    )
    compare(w, FOCUS, a)
    band(w, 16, "读表建议   /   先看相同回撤幅度，再比较其他退出规则", bg=TEAL)
    for i, t in enumerate(
        [
            "保持回撤幅度 10% 时，三档延后启动在两段都降低了回吐率。2022 年以来，三者的年化与夏普均低于 F10，最大回撤也更深。",
            "F10 在后段 41 组中年化、夏普最高，最大回撤最浅。全期最大回撤比原海龟深。A20_12 的全期夏普最高，后段回撤超过 20%。",
            "G3C 起初允许回撤 18%，最高浮盈达到 30% 和 60% 后分别收紧到 12% 和 8%。它是唯一在两段四项指标均优于原海龟的组合。",
            "F18 与 A10_18 在此样本净值相同，回吐率最低。它们的后段单笔平均回吐占成本约 12.85%，高于 F10 的 7.49%，见「利润回吐」。",
            "固定 126 笔后段买入，A30_10 单笔平均收益高于 F10。完整账户中平均持仓明显变长，交易机会随之变化。两套口径见「固定买入」「持仓与退出」。",
            "全期与后段有重叠。三组延后启动相对 F10 的夏普差，60 日分块重抽的 95% 区间均包含零。其余组合属探索，排名未校正参数筛选偏差。",
        ],
        17,
    ):
        note(w, i, t)
    w = sheet(
        book,
        "全部41组",
        "完整账户   /   全部参数对照",
        "S0 原海龟，F 即刻跟踪，A 盈利后启动，G 分级收紧，H 先保留海龟再切换。分级规则先列两档涨幅，再列三档回撤。绿色标出列最优值。",
        sizes,
    )
    compare(w, CASES, a)
    heatmap(book, a)
    w = sheet(
        book,
        "同幅度增量",
        "延后启动减去即刻跟踪   /   同样的回撤幅度",
        "年化、回撤、回吐差以百分点计。回撤差为正表示回撤变浅，回吐差为负表示保留的利润比例提高。绿色标出改善项。",
        [16, 14, 14, 15, 15, 15, 15, 15, 15, 15, 15],
    )
    widths = load("widths")
    table(
        w,
        [
            "期间",
            "延后组",
            "即刻组",
            "启动涨幅",
            "回撤线",
            "年化差",
            "夏普差",
            "回撤差",
            "回吐差",
            "持有日差",
            "拒单数差",
        ],
        [
            [
                PERIODS[r["period"]],
                r["case"],
                r["control"],
                float(r["start"]) / 100,
                float(r["gap"]) / 100,
                float(r["annual"]) * 100,
                float(r["sharpe"]),
                float(r["drawdown"]) * 100,
                float(r["ratio"]) * 100,
                float(r["avg_hold"]),
                int(r["rejected"]),
            ]
            for r in widths
        ],
        [None] * 3 + [PCT, PCT, AMT, SR, AMT, AMT, AMT, None],
    )
    for i in range(5, w.max_row + 1):
        for j in range(6, 10):
            c = w.cell(i, j)
            if c.value * (-1 if j == 9 else 1) > 1e-9:
                mark(c)

    def detail(title, subtitle, msg, fields, labels, fmts, source=a, periods=PER):
        w = sheet(
            book,
            title,
            subtitle,
            msg,
            [14, 16] + [max(14, len(t) * 2.3 + 3) for t in labels],
        )
        data = [
            [k, PERIODS[p]] + vals(source[k, p], fields.split())
            for k in CASES
            for p in periods
        ]
        table(w, ["编号", "期间"] + labels, data, [None, None] + fmts)
        w.freeze_panes = "C5"
        return w

    detail(
        "利润回吐",
        "已平仓交易   /   回吐率与回吐金额",
        "金额以人民币元计。回吐率按峰值金额加权。单笔回吐占成本是逐笔回吐额除以本笔成本，再取简单平均。末四列只统计峰值净浮盈曾达 30% 的交易。",
        "closed carryover peak_pnl gross_wins lost ratio close_ratio avg_lost peak30 keep30 ended_red lost30",
        [
            "平仓笔数",
            "跨期买入",
            "峰值净浮盈合计",
            "正利润合计",
            "回吐合计（元）",
            "回吐率",
            "收盘价回吐率",
            "单笔回吐占成本",
            "曾达30%",
            "保住30%",
            "最终未盈利",
            "该组回吐率",
        ],
        [None, None, AMT, AMT, AMT, PCT, PCT, PCT, None, None, None, PCT],
    )
    detail(
        "持仓与退出",
        "资金、持仓与退出原因   /   完整账户",
        "持有天数为自然日。已启动按初始止损优先处理后进入跟踪的已平仓笔数统计。原海龟无跟踪。拒单为现金不足次数，含重复信号。",
        "buys closed ending_open avg_hold usage partial rejected activated activation_rate stopped channel trailed active_red",
        [
            "买入数",
            "平仓数",
            "期末持仓",
            "平均持有天数",
            "平均仓位",
            "缩量买入",
            "拒单次数",
            "已启动",
            "启动比例",
            "初始止损",
            "海龟退出",
            "跟踪退出",
            "启动后未盈利",
        ],
        [None, None, None, AMT, PCT, None, None, None, PCT, None, None, None, None],
    )
    detail(
        "固定买入",
        "固定原海龟每笔买入   /   单独替换卖点",
        "按买入日分段。前七个数值列包括按期末价格估值的未平仓交易。末四列限定 41 组均已平仓的共同买入。单笔平均收益均为等权，未年化。",
        "base_entries ending_open marked_avg F10_diff F10_changed F10_better F10_worse closed avg_ret ratio avg_hold",
        [
            "原买入数",
            "期末未平仓",
            "单笔平均收益",
            "比F10高出",
            "退出日变化",
            "优于F10",
            "低于F10",
            "共同平仓",
            "共同样本均益",
            "共同回吐率",
            "平均持有天数",
        ],
        [None, None, PCT, PCT, None, None, None, None, PCT, PCT, AMT],
        m,
    )
    w = sheet(
        book,
        "夏普差",
        "配对重抽   /   夏普差 95% 分位区间",
        "夏普差为测试组减去对照组。使用相同日期块循环抽样 5,000 次，随机种子 20261219。区间跨零时，数据不足以区分两组。未作多重比较校正。",
        [14, 16, 15, 14, 15, 15, 15, 18, 16, 17],
    )
    rolling = load("rolling")
    robust = []
    for r in load("bootstrap"):
        p, k, b = r["period"], r["case"], r["control"]
        wins = [float(x[k]) > float(x[b]) for x in rolling if x["period"] == p]
        diff, lo, hi = vals(r, ["diff", "lo", "hi"])
        robust.append(
            [
                k,
                PERIODS[p],
                b,
                int(r["block"]),
                diff,
                lo,
                hi,
                "含零" if lo <= 0 <= hi else "未含零",
                len(wins),
                sum(wins) / len(wins),
            ]
        )
    table(
        w,
        [
            "测试组",
            "期间",
            "对照组",
            "块长（日）",
            "夏普差",
            "下界",
            "上界",
            "判断",
            "滚动窗口数",
            "滚动胜出率",
        ],
        robust,
        [None] * 4 + [SR] * 3 + [None, None, PCT],
    )
    w = sheet(
        book,
        "回撤区间",
        "期间净值   /   最大回撤与修复日期",
        "每段使用期初权益作为第一个峰值候选。修复日指回撤谷底后首次回到该峰值的交易日。",
        [14, 16, 14, 19, 19, 14, 14, 14, 14, 16, 16, 18],
    )
    table(
        w,
        [
            "编号",
            "期间",
            "交易日数",
            "期初权益",
            "期末权益",
            "期间收益",
            "年化收益",
            "夏普",
            "最大回撤",
            "峰值日",
            "谷底日",
            "修复日",
        ],
        [
            [k, PERIODS[p]]
            + vals(
                r, ["n", "opening", "closing", "total", "annual", "sharpe", "drawdown"]
            )
            + [r["peak"], r["trough"], r["recovery"]]
            for (k, p), r in a.items()
        ],
        [None] * 3 + [AMT, AMT, PCT, PCT, SR, PCT],
    )
    w = sheet(
        book,
        "逐年",
        "各年实际收益及回吐   /   2026 年截至 12 月 16 日",
        "年内收益没有折算成年化。回撤按每年初始权益重新计峰。回吐按当年平仓交易统计。",
        [14, 14, 14, 16, 14, 16, 16, 14, 16, 16, 16],
    )
    table(
        w,
        [
            "编号",
            "年份",
            "交易日",
            "年内收益",
            "夏普",
            "最大回撤",
            "利润回吐率",
            "平仓数",
            "单笔回吐占成本",
            "峰值日",
            "谷底日",
        ],
        [
            [r["case"], int(r["year"])]
            + vals(r, "n total sharpe drawdown ratio closed avg_lost".split())
            + [r["peak"], r["trough"]]
            for r in load("annual")
        ],
        [None] * 3 + [PCT, SR, PCT, PCT, None, PCT],
    )
    charts(book, load("daily"), a)
    w = sheet(
        book,
        "说明",
        "规则、样本和局限",
        f"cn_trade  /  {run.name}     ·     41 组参数，{audit['distinct_nav']} 条不同的净值路径。匹配 510 期名单、2,417 个交易日。",
        [18] * 8,
    )
    lines = [
        "A 股沪深 300 历史成分，沿用 cap80_v1 每周 10 只名单。只限制新开仓，调出名单不强平。全期从 2017-01-03 至 2026-12-16。",
        "初始资金 1,000 万元。只做多，不加仓。收盘严格突破此前 55 日最高价买入。按信号日权益 1% 除以 2 倍 ATR20 计算股数，向下取整手。",
        "成交价减去 2 倍信号 ATR 为固定止损，收盘触及即优先发单。全部信号在下一可交易日开盘执行。单边佣金、滑点各 5 个基点。未完整模拟税费和涨跌停排队。",
        "S0 收盘跌破此前 20 日低点退出。F 从买入即跟踪。A 在启动前只保留初始止损。H 在启动前同时保留 S0，启动后以移动止盈取代 20 日低点。",
        "启动依据为持仓以来最高价相对含滑点买价的涨幅，除权除息时同步调整。买入日计入，可在启动当天发单。达到启动线不保证最终盈利。",
        "G 从买入起跟踪。编号 1、2、3 的涨幅门槛依次为 10% / 30%、20% / 50%、30% / 60%。尾字母 A、B、C 代表三套逐级收紧的回撤幅度，详见全部 41 组。",
        "收盘价不高于持仓最高价 ×（1 − 当前允许回撤幅度）即发单，移动退出线只上移。10% 回撤指个股高点至收盘的信号阈值，组合最大回撤可超过 10%。",
        "后段从 2021-12-31 收盘权益起算，保留持仓，2022-01-04 为首个交易日，共 1,200 日。年化按 252 日复利，夏普按日收益样本标准差、无风险利率零年化。",
        "回吐率 = 各笔回吐额合计 ÷ 各笔峰值净浮盈合计。每笔峰值取持有期最高价估算的净利润、实际平仓净利润与零的最大值。回吐额 = 峰值 − 实际正利润。",
        "峰值覆盖买入日到卖出前一日，计入股数变化、现金分红和模拟交易费用。盘中最高价为测量参照，未假定按此成交。另用最高收盘价复算。本金亏损不重复计入回吐。",
        "完整账户按平仓日归组，跨年持仓使用整笔交易峰值。未平仓计入净值。固定买入按入场日归组，所有交易独立回放，忽略重复占用资金，不能按账户解释。",
        "滚动窗口用 756 个交易日，按月末和期末取样，窗口之间有重叠。cap80 与退出参数均来自同一段历史，后段也参与比较。下一步可在新增行情验证。",
        "回放核对所有实际买入的退出日期、原因、价格、净收益及权息。固定样本共 256 笔，其中 230 笔在全部方案下已平仓。F15、F18、F20 与涨 10% 后同幅度跟踪的净值各自相同。",
    ]
    for i, s in enumerate(lines, 4):
        note(w, i, s)
        w.row_dimensions[i].height = 39
    w.freeze_panes = "A3"
    report = run / "CSI300_cap80_round3.xlsx"
    assert not report.exists()
    book.save(report)
    checked = load_workbook(report, data_only=True)
    count = 0
    for i, k in enumerate(CASES, 5):
        row = checked["全部41组"][i]
        assert row[0].value == k
        for j, x in enumerate(vals(a[k, "all"], CORE) + vals(a[k, "post"], CORE), 2):
            assert isclose(row[j].value, x, abs_tol=1e-12)
            count += 1
    assert count == 328 and len(checked["净值与回撤"]._charts) == 4
    assert checked["逐年"].max_row == 414
    assert all(c.data_type != "e" for ws in checked for row in ws for c in row)
    snap(
        run,
        "experiments/report_round1.py",
        "experiments/report_round2.py",
        "experiments/report_round3.py",
        "validation/test_round1.py",
        "validation/test_round2.py",
        "validation/test_round3.py",
    )
    print(
        report.name,
        len(checked.sheetnames),
        "sheets,",
        count,
        "core values checked, 4 charts",
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
