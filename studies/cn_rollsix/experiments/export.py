"""Agricultural Bank report from a pinned, audited replay, without redistributing bars."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook, load_workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from studies.manage import digest, verify

NAVY, TEAL, INK, LIGHT, ORANGE = "14304B", "007D75", "193449", "EAF3F6", "B14D27"
PCT, NUM, CASH = "0.00%;[Red]-0.00%;0.00%", "0.000", "#,##0.00;[Red]-#,##0.00;0.00"
LABELS = {
    "rollsix": "原逻辑 · 30 分钟",
    "fine": "5 分钟核对成交",
    "through": "穿过 1 分才成交",
    "commission_only": "只计原佣金¹",
    "no_slip": "不计滑点",
    "by_id": "按持仓编号配对",
}
METHODS = {"intraday": "盘中限价", "auction": "集合竞价", "guard02": "竞价上限 +2%"}
COLORS = ["007D75", "3468B0", "CA6833", "7079AA", "8E477A", "997529"]


def read(file):
    with file.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def paint(c, bg, fg="FFFFFF", size=10):
    c.fill = PatternFill("solid", fgColor=bg)
    c.font = Font(name="Microsoft YaHei", size=size, bold=True, color=fg)
    c.alignment = Alignment(vertical="center", indent=1)


def banner(ws, n, text, width, color=NAVY, size=11):
    ws.merge_cells(start_row=n, start_column=1, end_row=n, end_column=width)
    c = ws.cell(n, 1, text)
    paint(c, color, size=size)
    ws.row_dimensions[n].height = 30 if n == 1 else 24


def sheet(wb, title, fields, widths, rows, formats=None):
    ws = wb.create_sheet(title)
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.tabColor = TEAL
    ws.freeze_panes = "B2"
    for j, (field, width) in enumerate(zip(fields, widths, strict=True), 1):
        ws.column_dimensions[get_column_letter(j)].width = width
        paint(ws.cell(1, j, field), NAVY)
    ws.row_dimensions[1].height = 26
    for i, row in enumerate(rows, 2):
        for j, value in enumerate(row, 1):
            cell = ws.cell(i, j, value)
            if i % 2 == 0:
                cell.fill = PatternFill("solid", fgColor=LIGHT)
            cell.font = Font(name="Microsoft YaHei", size=10, color=INK)
            if j in (formats or {}):
                cell.number_format = formats[j]
        ws.row_dimensions[i].height = 18
    ws.auto_filter.ref = ws.dimensions
    return ws


def workbook(src, path):
    summary = read(src / "summary.csv")
    direct = {r["case"]: r for r in summary if r["method"] == "intraday"}
    base = direct["rollsix"]
    cfg = json.loads((src / "config.json").read_bytes())["settings"]
    if (
        cfg["symbol"] != "601288.SSE"
        or cfg["daily_atr"]
        or len(summary) != 18
        or int(base["days"]) != 727
    ):
        raise ValueError("This layout is for the 2023–2025 ABC replay")
    wb = Workbook()
    ws = wb.active
    ws.title = "回测概览"
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.tabColor = NAVY
    ws.sheet_view.zoomScale = 90
    for j, width in enumerate([26, 16, 16, 13, 14, 14, 18, 18], 1):
        ws.column_dimensions[get_column_letter(j)].width = width
    banner(
        ws,
        1,
        "农业银行   601288.SH      /      ZachL Roll Six     ·     30 分钟波段回测",
        8,
        size=15,
    )
    banner(
        ws,
        2,
        "2023.01.03 — 2025.12.31     |     727 个交易日     |     初始 100 万元     |     30 分钟 ATR(84)     |     A 股 T+1",
        8,
        TEAL,
        10,
    )
    for j, k in enumerate(
        [
            "盘中情景",
            "累计收益",
            "最大回撤",
            "净夏普",
            "买入笔数",
            "卖出笔数",
            "总成本（元）",
            "期末权益（元）",
        ],
        1,
    ):
        paint(ws.cell(4, j, k), NAVY)
    ws.row_dimensions[4].height = 24
    for i, (case, r) in enumerate(direct.items(), 5):
        vals = [
            LABELS[case],
            float(r["total"]),
            float(r["drawdown"]),
            float(r["sharpe"]),
            int(r["buys"]),
            int(r["sells"]),
            float(r["fees"]),
            float(r["end"]),
        ]
        for j, (v, fmt) in enumerate(
            zip(vals, ["General", PCT, PCT, NUM, "0", "0", CASH, CASH], strict=True), 1
        ):
            c = ws.cell(i, j, v)
            c.font = Font(name="Microsoft YaHei", size=10, bold=i == 5, color=INK)
            c.fill = PatternFill(
                "solid",
                fgColor="CFEDE4" if i == 5 else (LIGHT if i % 2 == 0 else "FFFFFF"),
            )
            c.number_format = fmt
            c.alignment = Alignment(
                horizontal="left" if j == 1 else "right", vertical="center", indent=1
            )
        ws.row_dimensions[i].height = 23
    series = {k: read(src / k / "daily.csv") for k in LABELS}
    curve = [["起始"] + [1.0] * len(series)]
    for i, row in enumerate(series["rollsix"]):
        curve.append(
            [row["day"]]
            + [float(d[i]["nav"]) / cfg["capital"] for d in series.values()]
        )
    curves = sheet(
        wb,
        "净值曲线",
        ["交易日", *LABELS.values()],
        [16] + [24] * 6,
        curve,
        {i: "0.0000" for i in range(2, 8)},
    )
    ch = LineChart()
    ch.title = "盘中净值   /   起始值 1.00"
    ch.height = 9.7
    ch.width = 25.7
    ch.y_axis.numFmt = "0.00"
    ch.x_axis.tickLblPos = "low"
    ch.x_axis.tickLblSkip = 100
    ch.legend.position = "b"
    for j in [2, 3, 4, 6]:
        ch.add_data(
            Reference(curves, min_col=j, max_col=j, min_row=1, max_row=len(curve) + 1),
            titles_from_data=True,
        )
        line = ch.series[-1]
        line.smooth = False
        line.graphicalProperties.line.solidFill = COLORS[j - 2]
        line.graphicalProperties.line.width = 20600 if j == 2 else 13500
    ch.set_categories(Reference(curves, min_col=1, min_row=2, max_row=len(curve) + 1))
    ws.add_chart(ch, "A12")
    banner(ws, 32, "阅读口径", 8, TEAL)
    notes = [
        "基准每边佣金万五、最低 5 元，另计过户费、卖出印花税及单边万五模拟滑点。现金分红按税前计入。",
        "¹ 仅保留原脚本的双边佣金费率，不计股息、印花税、过户费及滑点。仍限制可用现金并执行 T+1。",
        "穿价情景要求价格越过委托价 0.01 元，以原限价或更优开价成交。5 分钟情景仅细化成交顺序。",
        "两种竞价对照使用前一日收盘持仓档位净变化，延至下一交易日开盘。各情景可在『成交对照』单独查看。",
        "交易时间标记所在分时区间的结束时刻。序号为模拟路径顺序。末日持仓计入净值，未强平。",
        "数据来自 BaoStock 不复权分时及项目冻结日线。132 天分时与日线价格有差异，日末估值以日线收盘为准。",
        "回测只模拟触价成交，未复原真实盘口队列。详情和复现命令见随附文件中的 README.md。",
    ]
    for n, note in enumerate(notes, 33):
        banner(ws, n, note, 8, LIGHT if n % 2 else "FFFFFF", 10)
        ws.cell(n, 1).font = Font(name="Microsoft YaHei", size=10, color=INK)
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1
    ws.print_area = "A1:H39"

    def identify(r):
        return [LABELS[r["scenario"]], METHODS[r["method"]]]

    def nums(r, fields):
        return [float(r[k]) for k in fields.split()]

    sheet(
        wb,
        "成交对照",
        [
            "信号情景",
            "成交方式",
            "累计收益",
            "最大回撤",
            "净夏普",
            "已平仓胜率",
            "未成交含撤单",
            "部分成交",
            "资金减量成交",
            "上限拒买",
            "回撤≤30%",
        ],
        [24, 20, 16, 16, 13, 16, 18, 14, 18, 14, 15],
        [
            identify(r)
            + nums(
                r,
                "total drawdown sharpe win_rate unfilled partial cash_reduced guard_rejected",
            )
            + ["是" if r["within_30pct"] == "True" else "否"]
            for r in summary
        ],
        {3: PCT, 4: PCT, 5: NUM, 6: PCT},
    )
    sheet(
        wb,
        "年度表现",
        [
            "信号情景",
            "成交方式",
            "年度",
            "收益率",
            "年内最大回撤",
            "净夏普",
            "年末权益",
            "交易日数",
        ],
        [24, 20, 12, 16, 19, 14, 20, 14],
        [
            identify(r) + nums(r, "year total drawdown sharpe end days")
            for r in read(src / "annual.csv")
        ],
        {4: PCT, 5: PCT, 6: NUM, 7: CASH},
    )
    sheet(
        wb,
        "费用与分红",
        [
            "信号情景",
            "成交方式",
            "佣金",
            "卖出印花税",
            "过户费",
            "滑点",
            "总成本",
            "税前分红",
        ],
        [24, 20] + [18] * 6,
        [
            identify(r)
            + nums(r, "commission stamp_tax transfer slippage fees dividend")
            for r in summary
        ],
        dict.fromkeys(range(3, 9), CASH),
    )
    sheet(
        wb,
        "每日持仓",
        ["交易日", "现金", "持仓股数", "收盘价", "税前分红", "总权益", "持仓编号"],
        [16, 18, 15, 13, 15, 20, 25],
        [
            [r["day"]] + nums(r, "cash shares close dividend nav") + [r["legs"]]
            for r in series["rollsix"]
        ],
        dict.fromkeys([2, 4, 5, 6], CASH),
    )
    sheet(
        wb,
        "委托价位",
        [
            "区间结束",
            "路径序号",
            "重挂原因",
            "中枢",
            "ATR",
            "低买 L",
            "浅买 AL",
            "先卖 AH",
            "高卖 H",
            "挂单前持仓",
        ],
        [25, 13, 14, 14, 15, 13, 13, 13, 13, 25],
        [
            [
                r["stamp"],
                int(r["tick"]),
                "首根收盘" if r["reason"] == "first" else "卖出成交",
            ]
            + nums(r, "mid atr l al ah h")
            + [r["before"]]
            for r in read(src / "rollsix/boxes.csv")
        ],
        {4: NUM, 5: "0.000000", 6: CASH, 7: CASH, 8: CASH, 9: CASH},
    )
    sheet(
        wb,
        "逐笔成交",
        [
            "区间结束",
            "路径序号",
            "方向",
            "持仓编号",
            "委托价",
            "成交价",
            "股数",
            "佣金",
            "印花税",
            "过户费",
            "滑点",
            "成交后现金",
            "持股数",
        ],
        [25, 13, 11, 16, 12, 12, 13, 13, 13, 13, 13, 19, 13],
        [
            [r["stamp"], int(r["tick"]), "买" if r["side"] == "BUY" else "卖", r["leg"]]
            + nums(
                r,
                "limit price shares commission stamp_tax transfer slippage cash position",
            )
            for r in read(src / "rollsix/fills.csv")
        ],
        dict.fromkeys([5, 6, 8, 9, 10, 11, 12], CASH),
    )
    sheet(
        wb,
        "已平仓配对",
        [
            "持仓编号",
            "买入日",
            "卖出日",
            "股数",
            "买价",
            "卖价",
            "买入费用",
            "卖出费用",
            "税前分红",
            "净损益",
        ],
        [17, 16, 16, 14, 12, 12, 15, 15, 15, 16],
        [
            [r["leg"], r["buy_day"], r["sell_day"]]
            + nums(r, "shares entry exit entry_fee exit_fee dividend net")
            for r in read(src / "rollsix/closed.csv")
        ],
        dict.fromkeys(range(5, 11), CASH),
    )
    wb.save(path)
    verify_book = load_workbook(path, data_only=True)
    if (
        len(verify_book["回测概览"]._charts) != 1
        or verify_book["逐笔成交"].max_row != 770
        or abs(verify_book["每日持仓"]["F728"].value - float(base["end"])) > 1e-5
    ):
        raise ValueError("Workbook mismatch")
    verify_book.close()


def original_references(src):
    """010 and 012 predate the independent early sample. Verify every pinned input."""
    pinned = json.loads((src / "run.json").read_bytes())["references"]
    current = verify("cn_rollsix")
    return set(pinned) == {"abc_v1", "source_v1"} and all(
        current.get(k) == v for k, v in pinned.items()
    )


def export(src, root, out):
    if (
        not original_references(src)
        or digest(src / "summary.csv")
        != "fe7158cab5cfd9a1c5cb758541211ceec301ec69c7a994dbdbad5b9ef885e7ce"
    ):
        raise ValueError("Unexpected upstream run")
    root = root.resolve()
    package = root / "report"
    package.mkdir()
    workbook(src, package / "RollSix_601288.xlsx")
    materials = {
        p.relative_to(src).as_posix(): p
        for p in src.rglob("*")
        if p.is_file() and p.relative_to(src).parts[0] not in {"tmp", "lab"}
    }
    materials.update(
        {"README.md": root / "source/README.md", "export.py": Path(__file__)}
    )
    with ZipFile(package / "RollSix_601288.zip", "x", compression=ZIP_DEFLATED) as z:
        for key, p in sorted(materials.items()):
            z.write(p, key)
        z.writestr(
            "SHA256SUMS",
            "".join(f"{digest(p)}  {k}\n" for k, p in sorted(materials.items())),
        )
    with ZipFile(package / "RollSix_601288.zip") as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            h, k = line.split("  ", 1)
            if sha256(z.read(k)).hexdigest() != h:
                raise ValueError(k)
    out.mkdir(parents=True, exist_ok=False)
    for p in sorted(package.iterdir()):
        copyfile(p, out / p.name)
        print(out / p.name, digest(out / p.name))
        if digest(p) != digest(out / p.name):
            raise ValueError(p.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for key in ("src", "root", "out"):
        parser.add_argument("--" + key, type=Path, required=True)
    opts = parser.parse_args()
    export(opts.src, opts.root, opts.out)
