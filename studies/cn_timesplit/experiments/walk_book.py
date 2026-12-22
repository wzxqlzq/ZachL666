"""Filterable paired summaries and account-level evidence."""

from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill, Alignment, Font
from openpyxl.utils import get_column_letter as col
from openpyxl.chart import LineChart, Reference
from .base import read, load
from .score_walk import CENTERS, COMPARE
from .run import CASES

TYPE = {"auction": "集合竞价", "guard02": "上浮 2%", "ETF": "含息参照"}
METHOD = {
    "A": "A · 现行",
    "B": "B · 中等风险",
    "C": "C · 低风险",
    "center": "三套择一",
    "local": "27 组择一",
    "median": "按组中位数",
    "W3": "三年训练",
    "W5": "五年训练",
    "W7": "七年训练",
    "510500": "中证500 ETF",
}
SIGNAL = {
    "trend": "指数趋势",
    "breadth": "市场宽度",
    "vol": "波动率",
    "bad": "两项预警减半",
    "pause": "两项预警暂停",
    "half": "始终减半",
}
STAGE = dict(
    live="主验证",
    cost="成本翻倍",
    restart="2020 重启",
    history="2010 年 11 月起",
    early="2010 年 7 月起",
    length="窗口长度",
)


def title(x):
    if "__" in x:
        part, signal = x.split("__")
        return METHOD[part] + " · " + SIGNAL[signal]
    if x in METHOD:
        return METHOD[x]
    if x == "all":
        return "全部 27 组"
    a, p, s = x.split("_")
    return (
        a
        + " · "
        + dict(cap="资金", risk="风险", trail="退出", stop="止损")[p]
        + ("上调" if s == "hi" else "下调")
    )


def build(out, ev, train, weather, duration):
    book = Workbook()
    book.remove(book.active)
    book.properties.creator = "cn_timesplit"
    fills = [
        PatternFill("solid", fgColor=c)
        for c in ("102D45", "106C68", "EAF3F7", "FFFFFF", "FCE2DA", "DDF3EA")
    ]
    fonts = [
        Font(name="Microsoft YaHei", color=c, bold=b, size=z)
        for c, b, z in [
            ("FFFFFF", True, 15),
            ("FFFFFF", True, 10),
            ("15364F", False, 10),
            ("A23521", True, 10),
            ("08695A", True, 10),
        ]
    ]
    align = [
        Alignment(horizontal=m, vertical="center", wrap_text=True)
        for m in ("left", "center")
    ]

    def tab(label, head, note, cols, rows, frozen=2):
        ws = book.create_sheet(label)
        ws.sheet_view.showGridLines = False
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.sheet_properties.tabColor = (
            "106C68" if len(book.sheetnames) < 8 else "254C6B"
        )
        ws.sheet_view.zoomScale = 86
        schema = [s.split(":") for s in cols.split()]
        for i, line in enumerate((head, note), 1):
            ws.merge_cells(
                start_row=i, end_row=i, start_column=1, end_column=len(schema)
            )
            c = ws.cell(i, 1, "  " + line)
            c.font = fonts[i - 1]
            c.fill = fills[i - 1]
            c.alignment = align[0]
            ws.row_dimensions[i].height = 32 if i == 1 else 40
        for j, (_, t, w, _) in enumerate(schema, 1):
            c = ws.cell(3, j, t)
            c.font = fonts[1]
            c.fill = fills[0]
            c.alignment = align[1]
            ws.column_dimensions[col(j)].width = int(w)
        ws.row_dimensions[3].height = 30
        for i, row in enumerate(rows, 4):
            ws.row_dimensions[i].height = 25
            for j, (k, _t, _w, fmt) in enumerate(schema, 1):
                x = row[k]
                if x in ("", None):
                    continue
                if fmt in ("s", "p", "i", "d", "r", "n"):
                    x = float(x)
                elif fmt == "k":
                    x = title(x)
                elif fmt in ("m", "a", "g"):
                    x = {"m": TYPE, "a": STAGE, "g": SIGNAL}[fmt][x]
                c = ws.cell(i, j, x)
                c.number_format = dict(
                    s="0.000",
                    p="0.00%",
                    i="0",
                    d="0.00%",
                    r="+0.00%;[Red]-0.00%;0.00%",
                    n="#,##0",
                ).get(fmt, "General")
                c.alignment = align[int(fmt not in ("t", "k", "a", "g"))]
                bg = 2 + i % 2
                fg = 2
                if fmt == "d" and x > 0.30:
                    bg, fg = 4, 3
                if fmt == "i" and k.endswith("_ok") and x == 9:
                    bg, fg = 5, 4
                c.fill = fills[bg]
                c.font = fonts[fg]
        ws.freeze_panes = col(frozen + 1) + "4"
        ws.auto_filter.ref = f"A3:{col(len(schema))}{ws.max_row}"
        ws.print_title_rows = "1:3"
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        return ws

    allrows = read(ev / "results.csv")

    def subset(stages, keys):
        return [
            r
            for st in stages
            for k in keys
            for r in allrows
            if r["stage"] == st and r["k"] == k
        ]

    common = "k:策略:31:k mode:成交:15:m "
    pnl = "cagr:年化:14:p sharpe:夏普:12:s dd:最大回撤:15:d total:累计:15:p vol:年化波动:14:p "
    details = (
        pnl
        + "exposure:平均持仓:14:p fills:成交数:12:i bottom:回撤低点:17:t recovery:恢复日期:18:t fees:费用和滑点元:19:n"
    )
    tab(
        "主结果",
        "沪深海龟策略   /   五年训练 · 次年验证",
        "2016-01-04 至 2026-09-24。每种成交独立从 1,000 万元连续运行。三套择一与按组中位数选出相同路径。回撤超过 30% 标橙。",
        common + details,
        subset(["live"], CENTERS + ["A__bad", "A__half", "A__pause"]),
    )
    tab(
        "历史回撤",
        "连续持仓经历早期行情时的表现",
        "两次都运行到 2026-09-24。历史包含训练数据，只检查回撤与起点敏感性。",
        "stage:起点:20:a " + common + details,
        subset(["history", "early"], ["A", "B", "C", "B_risk_lo", "A_risk_lo"]),
    )
    tab(
        "每年选择",
        "每年开盘前已锁定的规则",
        "达标个数按各组 9 项统计。右侧验证夏普取双机制较低值，持仓延续。2026 年至 9 月 24 日。",
        "year:验证年:11:i start:训练开始:16:t end:训练结束:16:t center:三选一:20:k local:27组择一:20:k median:中位数选定:20:k "
        + " ".join(
            f"{k}_ok:{k}组达标数:14:i {k}_train:{k}训练夏普:15:s {k}_train_dd:{k}训练回撤:15:d"
            for k in "ABC"
        )
        + " "
        + " ".join(
            f"{k}_test:{t}验证夏普:18:s"
            for k, t in zip(COMPARE, ["A", "B", "C", "三套", "27组"], strict=True)
        ),
        read(ev / "folds.csv"),
    )
    tab(
        "邻近参数",
        "只改一项参数，风险是否依旧可控？",
        "夏普取较低值，回撤取较深值。A 另有动态市值和风险预算，三档名义资金上限产生相同主验证路径。",
        "k:原编号:20:t k:策略:22:k risk:首仓风险:14:p cap:首仓资金:14:p stop:止损N:12:s trail:跟踪退出:14:p "
        + " ".join(
            f"{s}_sharpe:{t}夏普:15:s {s}_dd:{t}回撤:15:d {s}_cagr:{t}年化:15:p"
            for s, t in [
                ("live", "2016起"),
                ("history", "2010.11起"),
                ("early", "2010.07起"),
            ]
        ),
        read(ev / "nearby.csv"),
    )
    tab(
        "环境规则",
        "仅在开盘前改变新单规模",
        "趋势、宽度和波动率各自预警时只减半新单。两项预警时分别测试减半和暂停，已有持仓沿用卖出条件。",
        common + details,
        subset(
            ["live"],
            [
                t + s
                for t in COMPARE
                for s in (
                    "",
                    "__bad",
                    "__trend",
                    "__breadth",
                    "__vol",
                    "__half",
                    "__pause",
                )
            ],
        ),
    )
    tab(
        "训练长度",
        "共同起点   /   三年、五年、七年",
        "2018-01 至 2026-09。只在 A、B、C 间选，未按结果重新选择年数。",
        common + details,
        subset(["length"], ["A", "B", "C", "W3", "W5", "W7"]),
    )
    windows = load(duration / "locked.json")
    tab(
        "长度与切换",
        "选择年度和实际使用策略",
        "2018 年起，按不同的训练窗口重新选取固定中心。",
        "year:年份:20:i W3:三年训练:25:k W5:五年训练:25:k W7:七年训练:25:k",
        [dict(year=y, **{k: x[y] for k, x in windows.items()}) for y in windows["W5"]],
        1,
    )
    tab(
        "压力测试",
        "成本与起点敏感性",
        "成本情景将佣金、最低佣金和滑点翻倍，保持已锁定的策略。重启情景从 2020 年起空仓运行。",
        "stage:情景:18:a " + common + details,
        subset(["live", "cost", "restart"], COMPARE + ["A__bad", "center__bad"]),
    )
    tab(
        "夏普差",
        "策略与对照的验证期差值",
        "策略减对照。60 日循环区块共同重抽 5,000 次，区间覆盖全部 132 项差值。回撤差为正表示回撤变深。",
        "k:策略:33:k base:对照:30:k mode:成交:15:m delta:夏普差:13:s low:95%同时下界:17:s high:95%同时上界:17:s ret:年化差:14:r dd:回撤差:14:r",
        read(ev / "comparisons.csv"),
    )
    tab(
        "损失预警",
        "预警后的 20 日收益   /   账户原规则不变",
        "预警为 1，正常为 0。从前收盘到第 20 个交易日收盘。重叠窗口只作描述。",
        "signal:信号:21:g strategy:策略:24:k mode:成交:14:m flag:预警:10:i count:窗口数:13:i loss:亏损比例:15:p tail:亏超5%:15:p mean:平均收益:15:p q10:收益10分位:15:p",
        read(ev / "regime.csv"),
    )
    tab(
        "滚动一年",
        "252 交易日滚动表现",
        "完整年盈利数统计 2016–2025 年。每日滚动窗口相互重叠。",
        common
        + "n:窗口数:12:i positive:正收益占比:16:p median:收益中位:15:p worst:最差收益:15:p median_s:夏普中位:14:s min_s:最低夏普:14:s positive_yr:完整年盈利数:17:i",
        read(ev / "rolling.csv"),
    )
    tab(
        "分段表现",
        "不同阶段的收益和回撤",
        "固定路径截取，保留跨年持仓。分段期初从前一日收盘算起，2026 年未满全年。",
        "start:起年:10:i end:止年:10:i " + common + pnl,
        [r for r in read(ev / "segments.csv") if r["k"] in COMPARE],
    )
    tab(
        "逐年收益",
        "逐年表现   /   账户持仓跨年",
        "收益为区间累计，2026 年只到 9 月 24 日。按编号筛选。",
        "year:年份:11:i k:原编号:25:t "
        + common
        + "total:区间收益:15:p sharpe:夏普:13:s dd:年内回撤:14:d vol:年化波动:14:p",
        read(ev / "annual.csv"),
    )
    tab(
        "年度独立",
        "各年现金重启   /   同一批选择",
        "年初从空仓开始，不拼接成年化曲线。对照与选参使用同一时间段。",
        "year:验证年:12:i "
        + common
        + "chosen:选定方案:23:k total:区间收益:15:p sharpe:夏普:13:s dd:回撤:14:d vol:波动:14:p",
        read(ev / "standalone.csv"),
    )
    tab(
        "排名变化",
        "训练夏普与下一年度独立账户夏普的相关性",
        "全部组显示 27 组中按训练选出的参数，其余三行显示各中心。名次以验证夏普从高到低排序，平分同名次。",
        "year:验证年:11:i family:范围:23:k chosen:观察对象:22:k eligible:训练达标:13:i rank_corr:秩相关:12:s train:训练夏普:14:s test:验证夏普:14:s rank:验证排名:12:i low:组内最低:13:s median:组内中位:13:s high:组内最高:13:s",
        read(ev / "ranks.csv"),
    )
    tab(
        "逐年剔除",
        "剔除单年后重算夏普",
        "不重新交易，只移除对应年份日收益。",
        common + "omitted:剔除年份:21:i sharpe:其余时间夏普:26:s",
        read(ev / "omit.csv"),
    )
    tab(
        "指数参照",
        "同期中证500 ETF   /   510500",
        "从 2017-01-03 收盘开始计算至 2026-09-24。ETF 含息复投，不扣交易费。策略保留原持仓。",
        common + pnl,
        read(ev / "benchmark.csv"),
    )
    tab(
        "完整指标",
        "全量结果   /   按策略和起点筛选",
        "同名策略在不同起点或成本情景下独立建账。",
        "stage:情景:20:a k:原编号:26:t start:起始:17:t end:截止:17:t "
        + common
        + details,
        allrows,
    )
    tab(
        "训练账",
        "每次五年训练的 27 个设置",
        "11 个独立训练窗口，每次重置本金。训练结束后锁定下一年规则。",
        "year:验证年:11:i k:编号:21:t mode:成交方式:15:m start:训练开始:17:t end:训练结束:17:t "
        + pnl,
        read(train / "training.csv"),
    )
    tab(
        "参数说明",
        "固定方案与风险标记",
        "S 为年化夏普，N 为前 20 个交易日 ATR。三套均突破前 55 日最高价，下一交易日竞价，单仓。",
        "k:项目:28:t v:定义:110:t",
        [
            dict(k=k, v=v)
            for k, v in [
                (
                    "A · 现行",
                    "周选八只，首仓资金 30%，风险 1%，2N，12% 移动退出。保留 26% 动态市值中枢和 10% 风险预算。",
                ),
                (
                    "B · 中等风险",
                    "周选八只，首仓资金 18%，风险 0.75%，2N，12% 移动退出。",
                ),
                (
                    "C · 低风险",
                    "周选十只，首仓资金 12%，风险 0.35%，3N，10% 移动退出。",
                ),
                (
                    "筛选",
                    "两种成交的最大收盘回撤均不超 30%，最大化较低夏普。中位数按组内全部九项，要求中心及至少五项达标。",
                ),
                (
                    "环境",
                    "指数低于 200 日均线、站上 50 日均线成分不足一半、20 日波动高于前 252 个读数中位数。只使用此前数据。",
                ),
                (
                    "局限",
                    "历史设计已参考过验证行情。本次滚动回放仍有选择偏差。早期权益与费用存在近似，日线不能反映真实开盘深度。",
                ),
            ]
        ],
        1,
    )
    chart(book, read(ev / "monthly.csv"))
    with out.open("xb") as f:
        book.save(f)
    b = load_workbook(out)
    assert (
        b["训练账"].max_row == 597
        and b["完整指标"].max_row == 303
        and len(b["净值走势"]._charts) == 4
        and len(b.sheetnames) == 21
    )
    for j, r in enumerate(allrows, 4):
        assert b["完整指标"].cell(j, 2).value == r["k"]
        assert abs(b["完整指标"].cell(j, 8).value - float(r["sharpe"])) < 1e-9
    b.close()


def chart(book, rows):
    ws = book.create_sheet("净值走势", 1)
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 77
    ws.merge_cells("A1:K1")
    ws["A1"] = (
        "月末净值与回撤   /   2016 年初起，回撤依据每日收盘峰值计算，底表列出月末读数"
    )
    ws["A1"].font = Font(name="Microsoft YaHei", size=15, bold=True, color="123854")
    ws.row_dimensions[1].height = 28
    for i in range(1, 22):
        ws.column_dimensions[col(i)].width = 18
    labels = [
        ("A", "现行"),
        ("B", "中等"),
        ("C", "低风险"),
        ("center", "三选一"),
        ("local", "27 组择一"),
    ]
    ws.cell(49, 1, "月份")
    for m, mode in enumerate(CASES):
        for g, suffix in enumerate(["", "_dd"]):
            start = 2 + 5 * (g * 2 + m)
            label = TYPE[mode] + ("回撤" if suffix else "净值")
            for j, (k, t) in enumerate(labels):
                ws.cell(49, start + j, t)
                ws.cell(48, start + j, label)
                ws.cell(50, start + j, 0 if suffix else 1)
                ws.cell(50, 1, "起始")
                for i, r in enumerate(rows, 51):
                    ws.cell(i, 1, r["day"][:7])
                    ws.cell(
                        i, start + j, float(r[k + "_" + mode + suffix])
                    ).number_format = "0.00%" if suffix else "0.00"
            c = LineChart()
            c.title = label
            c.width = 19.5
            c.height = 11.0
            c.x_axis.tickLblSkip = 18
            c.legend.position = "b"
            c.add_data(
                Reference(
                    ws,
                    min_col=start,
                    max_col=start + 4,
                    min_row=49,
                    max_row=50 + len(rows),
                ),
                titles_from_data=True,
            )
            c.set_categories(
                Reference(ws, min_col=1, min_row=50, max_row=50 + len(rows))
            )
            if suffix:
                c.y_axis.numFmt = "0%"
            for j, x in enumerate(c.series):
                x.smooth = False
                x.graphicalProperties.line.solidFill = [
                    "126C75",
                    "83A4BD",
                    "7862A2",
                    "D16A22",
                    "374964",
                ][j]
                x.graphicalProperties.line.width = 25500 if j in (0, 3) else 17000
                if j == 4:
                    x.graphicalProperties.line.prstDash = "dash"
            ws.add_chart(c, ("G" if m else "A") + ("25" if g else "3"))
