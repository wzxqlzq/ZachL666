"""Audit and present the two 30-minute Roll Six executions under the statement fee model."""

import argparse
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
from shutil import copyfile
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.chart import LineChart, Reference
from openpyxl.utils import get_column_letter

from studies.manage import digest
from .export import (
    original_references,
    CASH,
    NUM,
    PCT,
    NAVY,
    TEAL,
    METHODS,
    banner,
    paint,
    read,
    sheet,
)

CASES = {"rollsix": "触价成交", "through": "穿价 1 分"}
CENT = Decimal(".01")
PIN = "a4b09dfc65054c855d69e9f204962ed72ef882cc6cc55e57f0e2eca642b25c58"


def money(v):
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


def inspect_fills(src, summary):
    config = json.loads((src / "config.json").read_bytes())
    bars = Path(config["settings"]["bars"])
    if (
        digest(src / "summary.csv") != PIN
        or digest(bars) != config["sha256"][str(bars)]
        or not original_references(src)
    ):
        raise ValueError("Unexpected inputs")
    prices = {datetime.strptime(r["time"][:12], "%Y%m%d%H%M"): r for r in read(bars)}
    details = {}
    for row in summary:
        key = row["case"]
        fills = read(src / key / "fills.csv")
        cash = Decimal("1000000")
        daily = read(src / key / "daily.csv")
        costs = Decimal(0)
        traded = Decimal(0)
        only_touch = 0
        minimum = 0
        for f in fills:
            buy = f["side"] == "BUY"
            price = Decimal(f["price"])
            value = price * int(f["shares"])
            stamp = (
                0
                if buy
                else money(
                    value * Decimal(".001" if f["day"] < "2023-08-28" else ".0005")
                )
            )
            fee = max(5, money(value * Decimal(".000084")))
            transfer = money(value * Decimal(".00001"))
            if [fee, stamp, transfer, 0] != [
                Decimal(f[k])
                for k in ("commission", "stamp_tax", "transfer", "slippage")
            ]:
                raise ValueError(f)
            minimum += fee == 5
            traded += value
            costs += fee + stamp + transfer
            cash += (-value if buy else value) - fee - stamp - transfer
            if row["method"] == "intraday":
                b = prices[datetime.fromisoformat(f["stamp"])]
                bound = Decimal(f["limit"])
                depth = bound - Decimal(b["low"]) if buy else Decimal(b["high"]) - bound
                if depth < (CENT if key == "through" else 0):
                    raise ValueError(f)
                only_touch += depth == 0
                f["depth"] = int(depth * 100)
        cash += sum(Decimal(d["dividend"]) for d in daily)
        end = cash + Decimal(daily[-1]["shares"]) * Decimal(daily[-1]["close"])
        if (
            costs != Decimal(row["fees"])
            or end != Decimal(row["end"])
            or len(fills) != int(row["buys"]) + int(row["sells"])
            or len(daily) != 727
        ):
            raise ValueError(key)
        print(
            key,
            "fees",
            costs,
            "turnover",
            traded,
            "min_fee",
            minimum,
            "end",
            end,
            "touch_only_bars",
            only_touch,
        )
        details[key] = (daily, fills)
    return details


def build(src, book):
    summary = read(src / "summary.csv")
    details = inspect_fills(src, summary)
    focus = [s for s in summary if s["method"] == "intraday"]
    annual = read(src / "annual.csv")
    wb = Workbook()
    ws = wb.active
    ws.title = "两种成交条件"
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 90
    for i, width in enumerate([20, 17, 17, 14, 15, 17, 18, 20], 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    banner(
        ws,
        1,
        "农业银行    601288.SH       /       Roll Six   ·   零滑点回测",
        8,
        size=16,
    )
    banner(
        ws,
        2,
        "2023.01.03 – 2025.12.31     |     727 个交易日     |     100 万元     |     30 分钟 ATR(84)     |     T+1",
        8,
        TEAL,
    )
    for j, t in enumerate(
        [
            "盘中限价",
            "累计净收益",
            "最大回撤",
            "净夏普",
            "成交笔数",
            "平仓胜率",
            "税费合计",
            "期末权益",
        ],
        1,
    ):
        paint(ws.cell(4, j, t), NAVY)
    for i, r in enumerate(focus, 5):
        data = [
            CASES[r["case"]],
            float(r["total"]),
            float(r["drawdown"]),
            float(r["sharpe"]),
            int(r["buys"]) + int(r["sells"]),
            float(r["win_rate"]),
            float(r["fees"]),
            float(r["end"]),
        ]
        for j, (x, fmt) in enumerate(
            zip(data, ["General", PCT, PCT, NUM, "0", PCT, CASH, CASH], strict=True), 1
        ):
            c = ws.cell(i, j, x)
            c.number_format = fmt
            paint(c, "DDF2EC" if i == 5 else "FCE9DA", NAVY)
    for n in (4, 5, 6):
        ws.row_dimensions[n].height = 25
    diff = float(focus[0]["total"]) - float(focus[1]["total"])
    banner(
        ws,
        8,
        f"两组累计收益相差 {diff * 100:.2f} 个百分点。两组都保留原挂单价，跳空可按更优开价成交。",
        8,
        TEAL,
    )
    curves = [["起点", 1, 1, 1000000, 1000000, 0, 0]]
    for a, b in zip(details["rollsix"][0], details["through"][0], strict=True):
        if a["day"] != b["day"]:
            raise ValueError("Date mismatch")
        x, y = float(a["nav"]), float(b["nav"])
        curves.append(
            [a["day"], x / 1e6, y / 1e6, x, y, float(a["shares"]), float(b["shares"])]
        )
    daily = sheet(
        wb,
        "每日比较",
        [
            "交易日",
            "触价净值",
            "穿价净值",
            "触价权益",
            "穿价权益",
            "触价持股",
            "穿价持股",
        ],
        [17, 17, 17, 21, 21, 15, 15],
        curves,
        {2: "0.0000", 3: "0.0000", 4: CASH, 5: CASH, 6: "#,##0", 7: "#,##0"},
    )
    chart = LineChart()
    chart.title = "盘中账户净值走势"
    chart.height, chart.width = 9.4, 25.8
    chart.y_axis.numFmt = "0.00"
    chart.x_axis.tickLblPos = "low"
    chart.x_axis.tickLblSkip = 110
    chart.legend.position = "b"
    chart.add_data(
        Reference(daily, min_col=2, max_col=3, min_row=1, max_row=len(curves) + 1),
        titles_from_data=True,
    )
    chart.set_categories(
        Reference(daily, min_col=1, min_row=2, max_row=len(curves) + 1)
    )
    for series, color in zip(chart.series, [TEAL, "C5642A"], strict=True):
        series.smooth = False
        series.graphicalProperties.line.solidFill = color
        series.graphicalProperties.line.width = 21000
    ws.add_chart(chart, "A9")
    banner(ws, 28, "成交与费用假设", 8, TEAL)
    for n, t in enumerate(
        [
            "佣金含规费万 0.84，每笔最低 5 元，按交割单估算。双向过户费万 0.1，不另收经手费和证管费。",
            "卖出印花税在 2023 年 8 月 28 日前按万 10、此后按万 5 计算。分红按税前计入，末日持仓按收盘价估值。",
            "买价 3.00 元时，触价版最低到 3.00 元即可成交，穿价版需到 2.99 元。卖单则需高于限价至少 1 分。",
            "30 分钟内价格路径采用模拟顺序，未还原真实排队或部分成交。分时与日线在 132 天有价格差异，日末采日线估值。",
            "次日竞价按前一日的收盘持仓档位变化执行，无法复现同日买回。竞价上限 +2% 只影响买单限价和资金预留。",
            "逐笔表的时间为区间末。穿价深度按整根成交 K 线极值计，零表示这根 K 线只触及限价。",
        ],
        29,
    ):
        banner(ws, n, t, 8, "EAF3F6" if n % 2 else "FFFFFF", 10)
        ws.cell(n, 1).font = Font(name="Microsoft YaHei", size=10, color=NAVY)
    ws.print_area = "A1:H34"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = ws.page_setup.fitToHeight = 1

    def identity(r):
        return [CASES[r["scenario"]], METHODS[r["method"]]]

    def vals(r, keys):
        return [float(r[k]) for k in keys.split()]

    sheet(
        wb,
        "年度表现",
        ["条件", "执行方式", "年份", "收益率", "年内最大回撤", "净夏普", "期末权益"],
        [19, 20, 12, 15, 19, 14, 21],
        [identity(r) + vals(r, "year total drawdown sharpe end") for r in annual],
        {4: PCT, 5: PCT, 6: NUM, 7: CASH},
    )
    sheet(
        wb,
        "成交对照",
        [
            "条件",
            "执行方式",
            "累计净收益",
            "最大回撤",
            "净夏普",
            "买入笔数",
            "卖出笔数",
            "撤单及未成",
            "部分成交",
            "资金减量",
            "上限拒买",
        ],
        [18, 20, 16, 16, 13, 14, 14, 16, 14, 14, 14],
        [
            identity(r)
            + vals(
                r,
                "total drawdown sharpe buys sells unfilled partial cash_reduced guard_rejected",
            )
            for r in summary
        ],
        {3: PCT, 4: PCT, 5: NUM},
    )
    sheet(
        wb,
        "费用与分红",
        [
            "条件",
            "执行方式",
            "佣金含规费",
            "印花税",
            "过户费",
            "滑点",
            "交易成本",
            "税前分红",
        ],
        [18, 20] + [18] * 6,
        [
            identity(r)
            + vals(r, "commission stamp_tax transfer slippage fees dividend")
            for r in summary
        ],
        dict.fromkeys(range(3, 9), CASH),
    )
    for k, label in CASES.items():
        sheet(
            wb,
            label + "明细",
            [
                "区间结束",
                "模拟序号",
                "方向",
                "档位",
                "限价",
                "成交价",
                "穿价深度（分）",
                "成交股数",
                "佣金",
                "过户费",
                "印花税",
                "剩余现金",
                "持仓股数",
            ],
            [24, 13, 10, 15, 12, 12, 21, 14, 12, 12, 12, 20, 15],
            [
                [
                    f["stamp"],
                    int(f["tick"]),
                    "买" if f["side"] == "BUY" else "卖",
                    f["leg"],
                ]
                + vals(
                    f,
                    "limit price depth shares commission transfer stamp_tax cash position",
                )
                for f in details[k][1]
            ],
            dict.fromkeys([5, 6, 9, 10, 11, 12], CASH),
        )
    wb.save(book)
    test = load_workbook(book, data_only=True)
    if (
        len(test.worksheets) != 7
        or len(test.worksheets[0]._charts) != 1
        or test["每日比较"].max_row != 729
        or test["每日比较"]["D729"].value != float(focus[0]["end"])
        or test["每日比较"]["E729"].value != float(focus[1]["end"])
    ):
        raise ValueError("Workbook audit")
    test.close()


def main():
    cli = argparse.ArgumentParser()
    for k in ("src", "root", "out"):
        cli.add_argument("--" + k, type=Path, required=True)
    a = cli.parse_args()
    folder = a.root / "report"
    folder.mkdir()
    build(a.src, folder / "ABC_ZeroSlip.xlsx")
    archive = folder / "ABC_ZeroSlip.zip"
    with ZipFile(archive, "x", compression=ZIP_DEFLATED) as z:
        files = {
            str(p.relative_to(a.src)): p
            for p in a.src.rglob("*")
            if p.is_file() and p.relative_to(a.src).parts[0] not in {"tmp", "lab"}
        }
        files["README.md"] = a.root / "source/README.md"
        files["compare_zero_slip.py"] = Path(__file__)
        for key, p in sorted(files.items()):
            z.write(p, key)
        z.writestr(
            "SHA256SUMS",
            "".join(f"{digest(p)}  {k}\n" for k, p in sorted(files.items())),
        )
    with ZipFile(archive) as z:
        if z.testzip() is not None:
            raise ValueError("ZIP integrity check failed")
    a.out.mkdir(parents=True, exist_ok=False)
    for p in folder.iterdir():
        dest = a.out / p.name
        copyfile(p, dest)
        if digest(p) != digest(dest):
            raise ValueError(p)
        print(dest, digest(dest))


if __name__ == "__main__":
    main()
