"""Render the sealed atr_profit history. The caller verifies the upstream seals."""

import csv
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

SCENARIOS = {
    "main": "1,000 万元",
    "small": "10 万元",
    "slip": "滑点千一",
    "room": "首仓缩量",
    "wide": "放宽资格",
    "cold": "2022 重开",
}
MODES = {"guard02": "限价上浮 2%", "auction": "集合竞价基础"}
STRATEGIES = {
    "plain": "不加仓",
    "raw": "加仓沿用原线",
    "lock": "只抬全仓止损",
    "both": "加仓抬全仓止损",
    "layer": "仅加仓层收紧",
    "covered": "原线覆盖才加仓",
    "cost": "加仓抬至成本线",
}
PCT = "0.00%"
NUM = "0.000"
NAVY = "15334A"
TEAL = "0D716D"
INK = "243E50"


def _read(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def _paint(cell, bg, fg=INK, size=11, bold=False, align="center"):
    cell.fill = PatternFill("solid", fgColor=bg)
    cell.font = Font(name="Microsoft YaHei", size=size, bold=bold, color=fg)
    cell.alignment = Alignment(horizontal=align, vertical="center", wrap_text=True)


def _table(book, name, title, notes, columns, rows, freeze=4):
    ws = book.create_sheet(name)
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 85
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.sheet_properties.tabColor = TEAL if name in ("主账户", "配对检验") else NAVY
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A3
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    end = get_column_letter(len(columns))
    # Keep the notes short enough to read before scrolling horizontally.
    for i, line in enumerate([title, *notes], 1):
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=len(columns))
        cell = ws.cell(i, 1, "  " + line)
        if i == 1:
            _paint(cell, NAVY, "FFFFFF", 16, True, "left")
        else:
            _paint(cell, "EDF5F6", INK, 11, False, "left")
        ws.row_dimensions[i].height = 34 if i == 1 else 23
    header = len(notes) + 2
    ws.row_dimensions[header].height = 40
    ws.freeze_panes = f"{get_column_letter(freeze + 1)}{header + 1}"
    ws.print_title_rows = f"1:{header}"
    for j, (label, width, _) in enumerate(columns, 1):
        ws.column_dimensions[get_column_letter(j)].width = width
        _paint(
            ws.cell(header, j, label), NAVY if j <= freeze else TEAL, "FFFFFF", 10, True
        )

    last_group = None
    band = False
    for i, row in enumerate(rows, header + 1):
        group = row[: freeze - 1]
        if group != last_group:
            band = not band
            last_group = group
        ws.row_dimensions[i].height = 24
        for j, ((label, _, fmt), value) in enumerate(zip(columns, row, strict=True), 1):
            cell = ws.cell(i, j, value)
            highlight = label in {"夏普", "夏普差", "整笔\n净亏数"}
            bg = (
                ("DCF0EF" if band else "E7F5F3")
                if highlight
                else ("EFF4F8" if band else "FFFFFF")
            )
            color = TEAL if highlight else INK
            if label == "最大\n回撤" and value > 0.30:
                bg, color = "FCE6D3", "923D08"
            _paint(cell, bg, color, 10, highlight)
            if fmt:
                cell.number_format = fmt
    ws.auto_filter.ref = f"A{header}:{end}{ws.max_row}"


ACCOUNTS = [
    ("情景", 14, None),
    ("首仓\n止损", 10, None),
    ("成交机制", 17, None),
    ("处理方式", 20, None),
    ("净年化", 12, PCT),
    ("夏普", 10, NUM),
    ("最大\n回撤", 12, PCT),
    ("实际\n加仓数", 11, "0"),
    ("加仓后\n整笔已平", 12, "0"),
    ("整笔\n净亏数", 11, "0"),
    ("加仓层\n净亏数", 12, "0"),
    ("平均实际\n加仓比例", 13, PCT),
    ("整手目标\n达标数", 12, "0"),
    ("可成交\n次数", 11, "0"),
    ("加仓层净损益\n元", 18, "#,##0.00;[Red](#,##0.00);0.00"),
    ("按线不亏\n实际亏损数", 14, "0"),
]


def _accounts(records):
    def order(r):
        return (
            list(SCENARIOS).index(r["scenario"]),
            -int(r["init"]),
            list(MODES).index(r["case"]),
            list(STRATEGIES).index(r["strategy"]),
        )

    for r in sorted(records, key=order):
        added, closed = int(r["added"]), int(r["closed"])
        yield (
            SCENARIOS[r["scenario"]],
            r["init"] + "N",
            MODES[r["case"]],
            STRATEGIES[r["strategy"]],
            float(r["cagr"]),
            float(r["sharpe"]),
            float(r["dd"]),
            added,
            closed,
            int(r["loss"]) if closed else None,
            int(r["extra_loss"]) if closed else None,
            float(r["ratio"]) if added else None,
            int(r["full"]) if added else None,
            int(r["possible"]) if r["strategy"] != "plain" else None,
            float(r["extra_net"]) if closed else None,
            int(r["broken"]) if closed else None,
        )


def _paired(records):
    for r in sorted(
        records, key=lambda r: (-int(r["init"]), list(MODES).index(r["mode"]))
    ):
        low, high = float(r["sim_lo"]), float(r["sim_hi"])
        yield (
            r["init"] + "N",
            MODES[r["mode"]],
            STRATEGIES[r["lhs"]],
            STRATEGIES[r["rhs"]],
            float(r["d_sharpe"]),
            100 * float(r["d_cagr"]),
            float(r["d_early"]),
            float(r["d_late"]),
            low,
            high,
            "含零" if low <= 0 <= high else "全正" if low > 0 else "全负",
            float(r["lo"]),
            float(r["hi"]),
        )


def build(path: Path, storage: Path) -> None:
    """Create one new workbook without replacing a prior export."""
    book = Workbook()
    book.remove(book.active)
    book.properties.title = "沪深 A 股 | 浮盈达到 2N 后加仓的历史模拟"
    book.properties.creator = "atr_profit"
    stress = _read(storage / "003/accounts.csv")
    for name, title, note, records in (
        (
            "主账户",
            "01   主账户    /    1,000 万元    ·    002",
            "两种初始止损均按每 N 承担权益的 0.5% 确定目标股数。现行基准为 2N 不加仓，主成交机制为限价上浮 2%。",
            _read(storage / "002/accounts.csv"),
        ),
        (
            "小账户",
            "02   小账户    /    10 万元    ·    003",
            "每 N 初始目标风险为 500 元，股数受整手、现金与风控约束。最低交易费用会影响结果。",
            [r for r in stress if r["scenario"] == "small"],
        ),
        (
            "压力对照",
            "03   单项条件变更    /    1,000 万元    ·    003",
            "请在同一情景、初始止损和成交机制内比较。2022 重开从该年首个交易日空仓起步，其余情景使用全期。",
            [r for r in stress if r["scenario"] != "small"],
        ),
        (
            "事后补充",
            "04   事后补充    /    两档资金    ·    004",
            "看到主结果后追加两项诊断，同时复跑不加仓和加仓沿用原线。收盘触发至次开成交存在价差，成本线不能保证不亏。",
            _read(storage / "004/accounts.csv"),
        ),
        (
            "足额才申报",
            "05   接近原文手数    /    两档资金    ·    006",
            "事后补充。目标按底仓股数的一半向下取整。盘前无法足额申报就放弃本次机会，仍须通过开盘成交检验。",
            _read(storage / "006/accounts.csv"),
        ),
    ):
        _table(
            book,
            name,
            title + "    |    沪深 A 股历史模拟",
            [
                "全期 2017-01-03 至 2026-12-21    ·    收盘达到 +2N 后次开尝试一次    ·    回撤按收盘净值计算，超过 30% 标橙。",
                note,
                "净亏与加仓层损益仅统计加仓后整笔已平仓的交易。平均比例取实际加仓股数除以底仓股数的均值，整手达标可低于 50%。",
                "只抬全仓止损组在假想可成交时抬线，实际加仓为零。空白表示无适用样本。各组定义见「口径说明」。",
            ],
            ACCOUNTS,
            _accounts(records),
        )
    _table(
        book,
        "配对检验",
        "06   主账户    /    20 项配对检验    ·    002    |    沪深 A 股历史模拟",
        [
            "各项差值均为实验组减对照组。净年化差以百分点表示，其余区间及分期差均对应夏普。",
            "60 个交易日循环分块，同步配对重抽 5,000 次。单项区间取 2.5% 和 97.5% 分位数。",
            "同时区间用 20 项标准化偏差绝对值的最大值校准。含零表示在本轮多重比较下，差异方向仍不确定。",
            "区间仅覆盖本轮预先登记的对比，未计入早期策略选择。两个分期均来自同一段历史。",
        ],
        [
            ("首仓\n止损", 10, None),
            ("成交机制", 17, None),
            ("实验组", 20, None),
            ("对照组", 20, None),
            ("夏普差", 11, NUM),
            ("净年化差\n百分点", 13, NUM),
            ("2017–2021\n夏普差", 14, NUM),
            ("2022 起\n夏普差", 13, NUM),
            ("同时 95%\n下限", 13, NUM),
            ("同时 95%\n上限", 13, NUM),
            ("同时区间\n判读", 12, None),
            ("单项 95%\n下限", 13, NUM),
            ("单项 95%\n上限", 13, NUM),
        ],
        _paired(_read(storage / "002/paired.csv")),
        freeze=3,
    )
    _table(
        book,
        "止损案例",
        "07   两笔整笔亏损的复核    /    主账户    ·    限价上浮 2%    ·    005",
        [
            "每只股票按首仓、加仓、卖出顺序排列。累计现金流计入税费与滑点，卖出行显示整笔净损益。",
            "理论损益按加仓当时的有效保护线一次卖完测算。日线模拟按收盘判定，下一交易日开盘尝试离场。",
        ],
        [
            ("股票", 17, None),
            ("方式", 20, None),
            ("信号日", 16, None),
            ("信号收盘", 13, "0.00"),
            ("成交日", 16, None),
            ("方向", 10, None),
            ("股数", 12, "#,##0"),
            ("成交价", 12, "0.00"),
            ("费用", 14, "#,##0.00"),
            ("累计现金流", 19, "#,##0.00"),
            ("加仓时保护线", 17, "0.0000"),
            ("理论损益", 16, "#,##0.00"),
            ("整笔净损益", 16, "#,##0.00"),
        ],
        [
            (
                r["symbol"],
                STRATEGIES[r["tag"].split("_")[2]],
                r["signal"],
                float(r["signal_close"]),
                r["date"],
                "卖出" if r["side"] == "SELL" else "买入",
                int(r["qty"]),
                float(r["price"]),
                float(r["fees"]),
                float(r["net_cash"]),
                float(r["stop_on_add"]),
                float(r["ideal_on_add"]),
                float(r["actual_net"]),
            )
            for r in _read(storage / "005/cases.csv")
        ],
        freeze=2,
    )
    _table(
        book,
        "口径说明",
        "08   阅读说明    |    atr_profit    ·    沪深 A 股历史模拟",
        [
            "所有数据均来自本研究的历史回放。加仓、退出与组合资金会相互影响，历史结果无法保证未来表现。"
        ],
        [("类别", 16, None), ("名称", 25, None), ("计算方式与解释", 106, None)],
        [
            (
                "规则",
                "波动单位 N",
                "入场信号日前 20 根有效日线真实波幅的均值。入场后冻结，遇权益变动同步换算。",
            ),
            (
                "规则",
                "触发与执行",
                "底仓浮盈首次达到 2N 且满足资格时，按收盘信号次开尝试一次，目标为底仓股数的 50%。",
            ),
            (
                "规则",
                "成交机制",
                "集合竞价基础版与买入限价上浮 2% 版分别统计。上浮比例约束买入限价，成交仍取模拟成交价。",
            ),
            (
                "预登记",
                "不加仓  plain",
                "保留原有初始止损与 12% 移动退出。其余组也保留移动退出。",
            ),
            ("预登记", "加仓沿用原线  raw", "实际加仓，原止损线保持不变。"),
            (
                "预登记",
                "只抬全仓止损  lock",
                "满足假想可成交条件时，只将全仓止损抬至假想加仓成交价下方 0.5N，实际没有买入。",
            ),
            (
                "预登记",
                "加仓抬全仓止损  both",
                "实际加仓后，全仓止损取原保护线与加仓成交价下方 0.5N 的较高值。",
            ),
            (
                "预登记",
                "仅加仓层收紧  layer",
                "仅新增股数采用加仓成交价下方 0.5N 的止损，原仓沿用原线。",
            ),
            (
                "事后",
                "原线覆盖才加仓  covered",
                "假设原止损能按线成交，费用后已有收益须覆盖按买单上限计算的加仓风险，允许缩量。",
            ),
            (
                "事后",
                "加仓抬至成本线  cost",
                "加仓后将全仓止损至少抬至计入已实现损益、股息和费用的整笔收支平衡价。",
            ),
            ("情景", "滑点千一", "单边滑点由 0.05% 提至 0.10%。"),
            (
                "情景",
                "首仓缩量",
                "首仓风险和资金上限均缩至原来的三分之二，为加仓预留空间。",
            ),
            (
                "情景",
                "放宽资格",
                "已持有股票加仓时仅需满足当期指数成分资格，保留资金和风险约束。",
            ),
            (
                "情景",
                "2022 重开",
                "2022 年初空仓重开，重新形成持仓。配对页后期差值使用连续账户的后期收益。",
            ),
            (
                "统计",
                "整手目标达标数",
                "实际股数达到按整手规则取整后的目标次数。即使达标，也可能少于原股数的一半。",
            ),
            (
                "统计",
                "整笔净亏数",
                "在实际加仓且全部平仓的交易中，统计整笔扣费后净亏笔数。加仓层净亏仅看同批交易的新增部分。",
            ),
            (
                "统计",
                "按线不亏实际亏损数",
                "按假设止损价离场整笔可以不亏，但实际模拟离场整笔净亏的笔数。",
            ),
            (
                "统计",
                "加仓层净损益",
                "已平仓交易的新增部分净损益合计。组合与不加仓基准的收益差还包含后续现金及持仓变化。",
            ),
        ],
        freeze=2,
    )
    with path.open("xb") as output:
        book.save(output)
