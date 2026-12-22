"""Write and verify a portable Excel comparison from the audited exports."""

import csv
from datetime import date
import json
from math import isclose
from pathlib import Path
import shutil
import sys

from openpyxl import Workbook, load_workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

NAVY, TEAL, BLUE, PALE, GRAY = "152E4A", "006C69", "2D5A86", "E9F3F6", "526579"
WHITE = "FFFFFF"
PCT, SR, AMT = "0.00%;[Red]-0.00%;0.00%", "0.000;[Red]-0.000;0.000", "#,##0.00"
BUYS = dict(
    high55="55日突破",
    high20="20日突破",
    trend="均线趋势",
    pullback="上升趋势回踩",
    direct="入选直接买入",
)
SELLS = dict(low20="20日低点", ma="双均线")
PERIODS = {"all": "全期", "post": "2022年以来", "pre": "2017–2021"}


def read(path):
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def fill(color):
    return PatternFill("solid", fgColor=color)


def band(ws, n, text, first=1, last=None, bg=NAVY, size=11):
    ws.merge_cells(
        start_row=n,
        start_column=first,
        end_row=n,
        end_column=last or len(ws.column_dimensions),
    )
    c = ws.cell(n, first, text)
    c.fill = fill(bg)
    c.font = Font(name="Microsoft YaHei", size=size, color=WHITE, bold=True)
    c.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[n].height = 30 if size > 11 else 23


def sheet(book, name, title, note, widths):
    ws = book.create_sheet(name)
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 90
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.sheet_properties.tabColor = TEAL if len(book.sheetnames) <= 2 else BLUE
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    for j, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    band(ws, 1, title, size=15)
    band(ws, 2, note, bg=GRAY, size=10)
    ws.freeze_panes = "B5"
    return ws


def line(ws, n, items, fmts=(), header=False):
    ws.row_dimensions[n].height = 24 if header else 20
    for j, item in enumerate(items, 1):
        c = ws.cell(n, j, item)
        c.font = Font(
            name="Microsoft YaHei",
            size=10,
            bold=header or j == 1,
            color=WHITE if header else NAVY,
        )
        c.fill = fill(BLUE if header else ("F0F5F9" if n % 2 == 0 else WHITE))
        c.alignment = Alignment(
            horizontal="right"
            if isinstance(item, (float, int)) and not header
            else "center",
            vertical="center",
            indent=1 if isinstance(item, float) else 0,
        )
        if j <= len(fmts) and fmts[j - 1]:
            c.number_format = fmts[j - 1]


def mark(c):
    c.fill = fill("C7EFE6")
    c.font = Font(name="Microsoft YaHei", bold=True, color="005147", size=10)


def table(ws, labels, data, formats):
    line(ws, 4, labels, header=True)
    for n, items in enumerate(data, 5):
        line(ws, n, items, formats)
    ws.auto_filter.ref = f"A4:{get_column_letter(len(labels))}{len(data) + 4}"
    ws.print_title_rows = "1:4"


def chart(ws, src, title, anchor):
    ch = LineChart()
    ch.title = title
    ch.display_blanks = "gap"
    ch.legend.position = "b"
    ch.y_axis.numFmt = "0.00"
    ch.x_axis.tickLblSkip = 12 if src.max_row > 95 else 6
    ch.x_axis.tickLblPos = "low"
    ch.width, ch.height = 27.5, 11.5
    for col, color in zip(
        [2, 4, 5, 8, 10],
        ["123152", "C67035", "5167AB", "008674", "AD8DC0"],
        strict=True,
    ):
        ch.add_data(
            Reference(src, min_col=col, min_row=4, max_row=src.max_row),
            titles_from_data=True,
        )
        obj = ch.series[-1]
        obj.graphicalProperties.line.solidFill = color
        obj.graphicalProperties.line.width = 28500 if col in [2, 8] else 16500
        obj.smooth = False
    ch.set_categories(Reference(src, min_col=1, min_row=5, max_row=src.max_row))
    ws.add_chart(ch, anchor)


def report(run):
    data = run / "metrics"
    design = json.loads((run / "design.json").read_bytes())
    cases = design["cases"]
    periods = read(data / "periods.csv")
    rows = {(r["case"], r["period"]): r for r in periods}
    daily = read(data / "daily.csv")
    rolling = read(data / "rolling.csv")
    paired = read(data / "paired.csv")

    def val(k, p, key):
        return float(rows[k, p][key])

    def core(k, p):
        return [val(k, p, c) for c in ("annual", "sharpe", "drawdown")]

    book = Workbook()
    book.remove(book.active)
    book.properties.title = "沪深300  |  固定 cap80 交易策略比较"
    book.properties.creator = "cn_trade"
    ws = sheet(
        book,
        "核心对比",
        "沪深 300   /   固定 cap80 的九组交易策略",
        "第一轮  ·  日线  /  510 周  /  183 只不同候选股  /  每组独立 1,000 万元  /  高亮为各列最优值，回撤越接近零越好。",
        [9, 20, 16, 14, 12, 14, 14, 12, 14],
    )
    band(ws, 4, "策略规则", 1, 3, BLUE)
    band(ws, 4, "全期    2017-01-03 至 2026-12-16", 4, 6, TEAL)
    band(ws, 4, "后段    2022-01-04 至 2026-12-16", 7, 9, "2A527C")
    line(
        ws,
        5,
        ["编号", "入场", "退出"] + ["年化收益", "夏普", "最大回撤"] * 2,
        header=True,
    )
    ws.freeze_panes = "D6"
    for i, (k, (buy, sell)) in enumerate(cases.items(), 6):
        line(
            ws,
            i,
            [k, BUYS[buy], SELLS[sell], *core(k, "all"), *core(k, "post")],
            [None] * 3 + [PCT, SR, PCT] * 2,
        )
    for col in range(4, 10):
        mark(max([ws.cell(n, col) for n in range(6, 15)], key=lambda c: c.value))
    band(ws, 16, "如何读这组结果", bg=TEAL)

    def note(row, txt):
        band(ws, row, txt, size=10)
        c = ws.cell(row, 1)
        c.font = Font(name="Microsoft YaHei", size=10, color=NAVY)
        c.fill = fill(PALE if row % 2 else "F4F8FB")
        c.alignment = Alignment(vertical="center", indent=1, wrap_text=True)
        ws.row_dimensions[row].height = 32

    notes = [
        "T0 原海龟在两个区间的年化和夏普均排第一。按预设标准，没有新的组合同时改善两段夏普和回撤。",
        "T2 是预先指定的主比较。仅把突破期缩短到 20 日，全期夏普差为 −0.149。60 日分块重抽的 95% 区间包含零。",
        "T6 全期回撤最浅。2022 年以来比 T0 少回撤 4.21 个百分点，年化少 1.06 个百分点，最大回撤截至期末仍未修复。",
        "T7 在 2022 年以来回撤最浅。全期最大回撤为 −28.84%，较原海龟更深。两段的回撤起点独立计算。",
        "cap80 已在同一历史样本中结合海龟筛选。数据为历史模拟，后段沿用 2021 年末权益和持仓，不构成独立样本外检验。",
    ]
    for i, t in enumerate(notes, 17):
        note(i, t)
    band(ws, 23, "计算方法与限制", bg=TEAL)
    for i, t in enumerate(
        [
            "年化收益按（期末权益 ÷ 期初权益）的 252 / 交易日数 次幂减 1。夏普按日简单收益均值 ÷ 样本标准差 × √252，无风险利率取零。",
            "区间最大回撤使用包含区间期初权益的收盘净值序列。全期 2,417 个交易日，后段 1,200 日，持仓按期末市价计入权益。",
            "单笔初始风险预算 1%，ATR20 定仓，收盘触及固定 2 ATR 止损时发卖单。单边佣金、滑点各 5 个基点，已计入净值。",
            "原海龟的 2,417 天账户权益、1,067 笔订单、256 笔交易、68 条公司行动及全部信号已与参考副本逐项核对。",
        ],
        24,
    ):
        note(i, t)
    ws.page_setup.fitToHeight = 1
    ws = sheet(
        book,
        "年度收益",
        "分年表现   /   账户累计收益率",
        "每年承接上一年末的权益和持仓。2026 年截至 12 月 16 日。下方两段为事后拆分，帮助判断表现集中在哪些年份。",
        [18] + [12] * 9,
    )
    line(ws, 4, ["区间", *cases], header=True)
    for n, year in enumerate(range(2017, 2027), 5):
        line(
            ws,
            n,
            [str(year), *[val(k, str(year), "total") for k in cases]],
            [None] + [PCT] * 9,
        )
        mark(max(ws[n][1:], key=lambda c: c.value))
    for n, (name, first, last) in enumerate(
        [
            ("2017–2021", 2017, 2021),
            ("2022–2024", 2022, 2024),
            ("2025–2026", 2025, 2026),
        ],
        16,
    ):
        line(
            ws,
            n,
            [
                name,
                *[
                    val(k, str(last), "closing") / val(k, str(first), "opening") - 1
                    for k in cases
                ],
            ],
            [None] + [PCT] * 9,
        )
    ws = sheet(
        book,
        "回撤明细",
        "区间高点、低点与修复日",
        "修复日是区间最大回撤发生后首次收盘权益回到此前峰值的交易日。期末未修复表示截至该区间终点仍未恢复。",
        [10, 17, 15, 12, 15, 18, 18, 19, 14],
    )
    table(
        ws,
        [
            "编号",
            "区间",
            "年化收益",
            "夏普",
            "最大回撤",
            "高点日期",
            "低点日期",
            "首次修复",
            "累计收益",
        ],
        [
            [
                k,
                label,
                *core(k, p),
                *[rows[k, p][x] for x in ("peak", "trough", "recovery")],
                val(k, p, "total"),
            ]
            for p, label in PERIODS.items()
            for k in cases
        ],
        [None, None, PCT, SR, PCT, None, None, None, PCT],
    )
    ws = sheet(
        book,
        "交易与成本",
        "资金使用率和成交记录",
        "买入和卖出按成交日统计。现金不足的拒单可能对应重复信号。滑点为相对开盘价的模拟成本，已体现在成交价中。",
        [10, 17, 14, 13, 13, 14, 14, 16, 16],
    )
    table(
        ws,
        [
            "编号",
            "区间",
            "平均仓位",
            "买入笔数",
            "卖出笔数",
            "缩量买入",
            "资金拒单",
            "佣金（万）",
            "滑点（万）",
        ],
        [
            [
                k,
                label,
                val(k, p, "usage"),
                *[int(rows[k, p][x]) for x in ("buys", "sells", "partial", "rejected")],
                val(k, p, "commission") / 1e4,
                val(k, p, "slippage") / 1e4,
            ]
            for p, label in PERIODS.items()
            for k in cases
        ],
        [None, None, PCT, None, None, None, None, AMT, AMT],
    )
    ws = sheet(
        book,
        "稳定性",
        "滚动三年夏普和配对检验",
        "756 个交易日为一窗，在月末及最后一天取样。各窗完全落在对应区间内，彼此重叠，不能视为独立样本。",
        [11, 18, 14, 17, 19, 18, 17],
    )
    line(
        ws,
        4,
        [
            "编号",
            "区间",
            "窗口总数",
            "夏普高于 1",
            "高于 1 比例",
            "胜过海龟占比",
            "最低夏普",
        ],
        header=True,
    )
    i = 5
    for p in ("all", "post"):
        records = [r for r in rolling if r["period"] == p]
        for k in cases:
            over = sum(float(r[k]) > 1 for r in records)
            wins = sum(float(r[k]) > float(r["T0"]) for r in records)
            line(
                ws,
                i,
                [
                    k,
                    PERIODS[p],
                    len(records),
                    over,
                    over / len(records),
                    wins / len(records) if k != "T0" else "基准",
                    min(float(r[k]) for r in records),
                ],
                [None] * 4 + [PCT, PCT, SR],
            )
            i += 1
    band(ws, 24, "主比较    /    20 日突破减 55 日突破，均配 20 日低点退出", bg=TEAL)
    line(
        ws,
        25,
        ["比较", "区间", "块长（日）", "夏普差", "95% 下限", "95% 上限", "区间含零"],
        header=True,
    )
    for n, r in enumerate(paired, 26):
        p = r["period"]
        line(
            ws,
            n,
            [
                "T2−T0",
                PERIODS[p],
                int(r["block"]),
                val("T2", p, "sharpe") - val("T0", p, "sharpe"),
                float(r["low"]),
                float(r["high"]),
                "是" if float(r["low"]) <= 0 <= float(r["high"]) else "否",
            ],
            [None] * 3 + [SR] * 3,
        )
    band(
        ws,
        33,
        "同日配对、循环分块重抽 5,000 次，取 2.5% 和 97.5% 分位。区间含零，无法确认存在稳定差异。",
        bg=GRAY,
        size=10,
    )
    ws = sheet(
        book,
        "净值走势",
        "净值走势   /   以各区间起点为 1",
        "图中选取原海龟 T0、20 日突破 T2 和 T3、趋势回踩 T6 及直接买入 T8。全部九组数据见月末净值和每日权益。",
        [14] * 9,
    )
    ws.freeze_panes = "A3"
    for p, anchor, text in [
        ("all", "A4", "全期月末净值"),
        ("post", "A28", "2022 年以来月末净值"),
    ]:
        src = sheet(
            book,
            text,
            text,
            "按各区间期初权益归一。仅为图表展示抽取月末和末次收盘，回撤和夏普均以逐日权益计算。",
            [16] + [12] * 9,
        )
        monthly = {r["day"][:7]: r for r in daily if r["day"] >= rows["T0", p]["start"]}
        table(
            src,
            ["月份", *cases],
            [
                [m, *[float(r[k]) / val(k, p, "opening") for k in cases]]
                for m, r in monthly.items()
            ],
            [None] + [SR] * 9,
        )
        chart(ws, src, text, anchor)
    ws = sheet(
        book,
        "每日权益",
        "九个独立账户   /   每日收盘总权益（元）",
        "按交易日对齐的账户权益，扣除模拟佣金与滑点。首个交易日前均为 10,000,000 元，2022 年初没有重置账户。",
        [16] + [18] * 9,
    )
    table(
        ws,
        ["交易日", *cases],
        [[date.fromisoformat(r["day"]), *[float(r[k]) for k in cases]] for r in daily],
        ["yyyy-mm-dd"] + [AMT] * 9,
    )
    ws = sheet(
        book,
        "规则说明",
        "信号和交易口径",
        "股票数据为沪深 300 历史动态成分。候选名单按周冻结，所有账户使用同一份 cap80_v1 文件。",
        [23, 101],
    )
    for n, (title, desc) in enumerate(
        [
            (
                "55 日及 20 日突破",
                "收盘价严格高于此前 55 日或 20 日最高价。所有均线、通道和 ATR 窗口均不含信号当日。",
            ),
            (
                "均线趋势",
                "当前收盘价高于 10 日均线，且 10 日均线高于 30 日均线。不要求首次交叉。",
            ),
            (
                "上升趋势回踩",
                "20 日均线高于 60 日均线，当日最低价触及或低于 20 日均线，收盘价重新站上该均线。",
            ),
            (
                "入选直接买入",
                "当日可交易、在名单中、无仓且无挂单时收盘发买单，允许卖出后重新开仓。",
            ),
            ("20 日低点退出", "收盘价严格低于此前 20 日最低价。另有统一的固定止损。"),
            (
                "双均线退出",
                "当此前 10 日均线低于 30 日均线时，收盘发卖单。另有统一的固定止损。",
            ),
            (
                "调仓",
                "周初更新候选，落选撤销未成交买单，已有持仓继续按交易规则退出。每个账户独立使用资金。",
            ),
            (
                "撮合",
                "仅做多、不加仓。信号发出后下一可交易开盘撮合，先卖后买，按代码排序。现金不足时缩量或拒单。",
            ),
            (
                "风险预算",
                "股数按账户权益的 1% 除以两倍 ATR20 向下取整手。固定止损以成交价减两倍信号 ATR 计算，实际亏损可能更高。",
            ),
            (
                "限制",
                "沿用原模型的权息、停牌和未知终止零回收假设。未完整模拟真实税费、涨跌停排队和流动性。",
            ),
        ],
        4,
    ):
        line(ws, n, [title, desc])
        ws.cell(n, 2).alignment = Alignment(wrap_text=True, vertical="center", indent=1)
        ws.row_dimensions[n].height = 38
    file = run / "CSI300_cap80_round1.xlsx"
    assert not file.exists()
    book.save(file)
    check = load_workbook(file)
    assert len(check["净值走势"]._charts) == 2 and check["每日权益"].max_row == 2421
    for i, k in enumerate(cases, 6):
        for j, x in enumerate(core(k, "all") + core(k, "post"), 4):
            assert isclose(check.worksheets[0].cell(i, j).value, x, rel_tol=1e-12)
    print(
        file, file.stat().st_size, "bytes", len(check.sheetnames), "worksheets verified"
    )
    shutil.copyfile(__file__, run / "source/experiments/report_round1.py")


if __name__ == "__main__":
    report(Path(sys.argv[1]))
