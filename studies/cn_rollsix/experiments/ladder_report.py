"""Check the two versioned windows and publish the ABC grid comparison."""

import argparse
from itertools import product
import json
from pathlib import Path
from shutil import copyfile
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.chart import LineChart, Reference
from openpyxl.utils import get_column_letter

from studies.manage import digest, verify
from .export import read, sheet, paint, banner, NAVY, TEAL, PCT, NUM, CASH, METHODS

PERIODS = {"recent": "2023–25", "early": "2020.03–22"}
MODES = {"rollsix": "触价", "through": "穿价一分"}
HOLD = {"hold33", "hold"}


def validated(folder, pin):
    manifest = folder / "SHA256SUMS"
    current = verify("cn_rollsix")
    previous = json.loads((folder / "run.json").read_bytes())["references"]
    if digest(manifest) != pin or previous != {
        k: current[k] for k in ("abc_early_v1", "abc_v1", "source_v1")
    }:
        raise ValueError(str(folder))
    files = {}
    for line in manifest.read_text().splitlines():
        h, name = line.split("  ", 1)
        p = folder / name
        if p.is_symlink() or digest(p) != h:
            raise ValueError(str(p))
        files[name] = p
    files["SHA256SUMS"] = manifest
    checks = read(folder / "checks.csv")
    if (
        len(checks) != 180
        or max(float(r["max_nav_error"]) for r in checks) > 0.0001
        or min(float(r["min_cash"]) for r in checks) < 0
    ):
        raise ValueError("Incomplete account checks")
    print(
        folder.name,
        len(checks),
        "audited",
        sum(r["original_check"] == "True" for r in checks),
        "012 matches",
    )
    return files


def prepare(sources):
    plans = json.loads((sources["recent"] / "plans.json").read_bytes())
    for name in (
        "plans.json",
        "source/strategies/ladders.py",
        "source/strategies/engine.py",
        "source/experiments/ladder_replay.py",
        "source/ladder_plan.md",
    ):
        if digest(sources["recent"] / name) != digest(sources["early"] / name):
            raise ValueError("Strategy change between panels")
    rows, annual = [], []
    for root in sources.values():
        rows += read(root / "summary.csv")
        annual += read(root / "annual.csv")
    index = {
        (r["window"], r["plan"], int(r["minutes"]), r["mode"], r["method"]): r
        for r in rows
    }
    if len(index) != len(rows) or set(index) != set(
        product(PERIODS, plans, (30, 5), MODES, METHODS)
    ):
        raise ValueError("Missing accounts")

    def value(w, p, m, f, key="total", method="intraday"):
        return float(index[w, p, m, f, method][key])

    review = []
    for p in plans:
        trials = [
            index[w, p, m, f, "intraday"]
            for w, m, f in product(PERIODS, (30, 5), MODES)
        ]
        review.append(
            dict(
                plan=p,
                worst_ret=min(float(r["total"]) for r in trials),
                worst_dd=min(float(r["drawdown"]) for r in trials),
                floor_sharpe=min(float(r["sharpe"]) for r in trials),
                recent_low=min(value("recent", p, 30, f, "sharpe") for f in MODES),
                passes=sum(
                    float(r["total"]) > 0 and float(r["drawdown"]) >= -0.3
                    for r in trials
                ),
            )
        )
    review.sort(
        key=lambda r: (
            r["plan"] in HOLD,
            r["plan"] == "original",
            r["passes"] != 8,
            -r["floor_sharpe"],
        )
    )
    for r in review:
        print(r)
    return plans, rows, annual, review, value


def curve(wb, ws, sources, keys, plans):
    for w, anchor in zip(PERIODS, ["A3", "A25"], strict=True):
        series = [
            read(sources[w] / f"{p}_30_through" / "intraday/daily.csv") for p in keys
        ]
        points = [["起始"] + [1] * len(keys)]
        for daily in zip(*series, strict=True):
            if len({r["day"] for r in daily}) != 1:
                raise ValueError("Date mismatch")
            points.append([daily[0]["day"]] + [float(r["nav"]) / 1e6 for r in daily])
        data = sheet(
            wb,
            PERIODS[w] + "净值",
            ["日期"] + [plans[p]["label"] for p in keys],
            [17] + [22] * len(keys),
            points,
            dict.fromkeys(range(2, len(keys) + 2), "0.0000"),
        )
        plot = LineChart()
        plot.title = PERIODS[w] + "   /   穿价一分，起始净值 1"
        plot.height, plot.width = 10, 25.5
        plot.legend.position = "b"
        plot.x_axis.tickLblPos = "low"
        plot.x_axis.tickLblSkip = 100
        plot.y_axis.numFmt = "0.00"
        plot.add_data(
            Reference(
                data,
                min_col=2,
                max_col=1 + len(keys),
                min_row=1,
                max_row=1 + len(points),
            ),
            titles_from_data=True,
        )
        plot.set_categories(
            Reference(data, min_col=1, min_row=2, max_row=1 + len(points))
        )
        for i, s in enumerate(plot.series):
            s.smooth = False
            s.graphicalProperties.line.solidFill = [
                TEAL,
                "B96918",
                "315CA1",
                "8B5DB5",
                "8598A1",
            ][i]
            s.graphicalProperties.line.width = 20000
        ws.add_chart(plot, anchor)


def values(r, cols):
    return [float(r[k]) if r[k] else None for k in cols.split()]


def tables(wb, plans, rows, annual):
    def label(r):
        return [
            PERIODS[r["window"]],
            plans[r["plan"]]["label"],
            int(r["minutes"]),
            MODES[r["mode"]],
        ]

    sheet(
        wb,
        "规则",
        ["方案", "说明", "账户目录前缀"],
        [24, 76, 23],
        [[m["label"], m["description"], k] for k, m in plans.items()],
    )
    intraday = [r for r in rows if r["method"] == "intraday"]
    cols = ["区间", "方案", "撮合分钟", "门槛"]
    widths = [17, 24, 14, 16]
    sheet(
        wb,
        "盘中结果",
        cols
        + [
            "累计收益",
            "最大回撤",
            "净夏普",
            "平均仓位",
            "期末仓位",
            "已平仓数",
            "平仓胜率",
            "已平仓净损益",
            "未平仓净损益",
            "交易成本",
            "税前分红",
            "期末权益",
        ],
        widths + [15, 15, 13, 15, 15, 14, 15] + [20] * 5,
        [
            label(r)
            + values(
                r,
                "total drawdown sharpe exposure final_weight sells win_rate closed_net open_net fees dividend end",
            )
            for r in intraday
        ],
        {
            5: PCT,
            6: PCT,
            7: NUM,
            8: PCT,
            9: PCT,
            11: PCT,
            **dict.fromkeys(range(12, 17), CASH),
        },
    )
    accounts = {
        (r["window"], r["plan"], r["minutes"], r["mode"], r["method"]): r for r in rows
    }

    def paired_row(r):
        key = (r["window"], r["plan"], r["minutes"], r["mode"])
        a, b = [accounts[key + (m,)] for m in ("auction", "guard02")]
        fields = "total drawdown sharpe unfilled partial rank"
        lower = min(float(x["sharpe"]) for x in (a, b))
        dd = min(float(x["drawdown"]) for x in (a, b))
        return (
            label(r)
            + values(a, fields)
            + values(b, fields)
            + [
                "是" if dd >= -0.3 else "否",
                lower,
                dd,
                float(b["total"]) - float(a["total"]),
                int(b["guard_rejected"]),
            ]
        )

    sheet(
        wb,
        "竞价对照",
        cols
        + [
            "基础版收益",
            "最大回撤",
            "净夏普",
            "未成",
            "部分成交",
            "基础排名",
            "上限+2% 收益",
            "最大回撤",
            "净夏普",
            "未成",
            "部分成交",
            "保护排名",
            "两版回撤均≤30%",
            "较低夏普",
            "较深回撤",
            "收益差",
            "上限拒买",
        ],
        widths + [19, 16, 14, 11, 14, 14] * 2 + [23, 14, 14, 14, 14],
        [paired_row(r) for r in intraday],
        {5: PCT, 6: PCT, 7: NUM, 11: PCT, 12: PCT, 13: NUM, 18: NUM, 19: PCT, 20: PCT},
    )
    sheet(
        wb,
        "分年度",
        cols
        + ["执行方式", "年度", "收益率", "最大回撤", "净夏普", "交易日", "年末权益"],
        widths + [20, 12, 15, 15, 13, 12, 20],
        [
            label(r)
            + [METHODS[r["method"]]]
            + values(r, "year total drawdown sharpe days end")
            for r in annual
        ],
        {7: PCT, 8: PCT, 9: NUM, 11: CASH},
    )


def overview(ws, plans, review, v):
    from openpyxl.styles import PatternFill, Alignment

    ws.title = "阶梯比较"
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 85
    ws.freeze_panes = "B6"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = ws.page_setup.fitToHeight = 1
    ws.sheet_properties.tabColor = NAVY
    for j, width in enumerate([24] + [15] * 6 + [16] * 3, 1):
        ws.column_dimensions[get_column_letter(j)].width = width
    banner(
        ws,
        1,
        "农业银行    601288.SH     /     12 种阶梯方案与原版、持股对照",
        10,
        size=15,
    )
    banner(
        ws,
        2,
        "30 分钟信号   ·   独立本金 100 万元   ·   T+1   ·   计税费和税前股息   ·   零滑点   ·   收益按期末市值计算，未强制卖出",
        10,
        TEAL,
        10,
    )
    banner(
        ws,
        3,
        "穿价 1 分要求买单下穿或卖单上穿至少 0.01 元，按限价或更优开价成交。5 分钟只细化成交路径。下表为区间累计净收益。",
        10,
        "365671",
        10,
    )
    for left, right, title in [
        (1, 1, "盘中限价"),
        (2, 4, "2023.01.03 — 2025.12.31"),
        (5, 7, "2020.03.02 — 2022.12.30"),
        (8, 10, "跨时段复核  ·  8 种组合"),
    ]:
        if right > left:
            ws.merge_cells(start_row=4, end_row=4, start_column=left, end_column=right)
        paint(ws.cell(4, left, title), NAVY if left in (1, 5) else TEAL)
    ws.row_dimensions[4].height = 25
    for j, k in enumerate(
        ["方案"]
        + ["触价", "穿价 1 分", "穿价回撤"] * 2
        + ["最低收益", "最低夏普", "达标次数"],
        1,
    ):
        paint(ws.cell(5, j, k), "365671")
    ws.row_dimensions[5].height = 24
    for i, r in enumerate(review, 6):
        p = r["plan"]
        line = [plans[p]["label"]]
        for w in PERIODS:
            line += [
                v(w, p, 30, "rollsix"),
                v(w, p, 30, "through"),
                v(w, p, 30, "through", "drawdown"),
            ]
        line += [r["worst_ret"], r["floor_sharpe"], r["passes"]]
        ws.row_dimensions[i].height = 22
        for j, x in enumerate(line, 1):
            cell = ws.cell(i, j, x)
            cell.fill = PatternFill(
                "solid",
                fgColor=(
                    "E2EAF3"
                    if p in HOLD or p == "original"
                    else "DCF3ED"
                    if j in (3, 6)
                    else "EEF4F7"
                    if i % 2 == 0
                    else "FFFFFF"
                ),
            )
            cell.font = Font(
                name="Microsoft YaHei", color=NAVY, bold=j in (1, 3, 6), size=10
            )
            cell.alignment = Alignment(
                vertical="center", horizontal="left" if j == 1 else "right", indent=1
            )
            if j > 1:
                cell.number_format = PCT if j <= 8 else NUM if j == 9 else '0" / 8"'
    count = sum(
        r["passes"] == 8 for r in review if r["plan"] not in HOLD | {"original"}
    )
    for i, note in enumerate(
        [
            f"两段行情 × 两种门槛 × 两种撮合粒度。单组要求收益为正、最大回撤幅度不超过 30%。12 个新方案中有 {count} 个全部达标。",
            "各方案按 8 组中最低的净夏普降序排列，原版与两项持股对照列在最后。持股按初始预算申报并预留费用，余款留在账户。",
            "卖价下限版在早期仅平仓 4 笔，2020 年 7 月 7 日买入的三档一直持有到期。仅看已平仓胜率会漏掉这部分风险。",
            "底仓增量按同一笔底仓买入后，另用闲置资金操作两档带来的账户收益差计算。持股对照和各方案的平均仓位有差异。",
            "竞价对照用前一日收盘档位净变化，次日开盘另行定量。基础版和上限 +2% 版分别建账，买入上限只影响申报和可成交性。",
            "两段均为历史模拟。无逐笔排队或成交容量数据。佣金按交割单估算为双边万 0.84、单笔最低 5 元，另计过户费和卖出印花税。",
        ],
        22,
    ):
        banner(ws, i, note, 10, TEAL if i == 22 else "365671", 10)


def compare(wb, plans, sources, review, v):
    items = []
    for w, m, mode in product(PERIODS, (30, 5), MODES):
        fills = [
            read(sources[w] / f"{p}_{m}_{mode}/intraday/fills.csv")
            for p in ("hold33", "core")
        ]
        if len(fills[0]) != 1 or fills[0] != [
            x for x in fills[1] if x["leg"] == "core"
        ]:
            raise ValueError("Mismatched core fill")
        hold, grid = [v(w, p, m, mode) for p in ("hold33", "core")]
        items.append(
            [
                PERIODS[w],
                m,
                MODES[mode],
                int(fills[0][0]["shares"]),
                hold,
                grid,
                grid - hold,
                (grid - hold) * 1e6,
            ]
        )
    sheet(
        wb,
        "底仓增量",
        [
            "区间",
            "撮合分钟",
            "门槛",
            "共同底仓股数",
            "只持底仓",
            "底仓加两档",
            "账户收益差",
            "增量净损益（元）",
        ],
        [18, 15, 17, 18, 18, 18, 18, 24],
        items,
        {5: PCT, 6: PCT, 7: PCT, 8: CASH},
    )
    items = []
    for w, r in product(PERIODS, review):
        p = r["plan"]
        line = [PERIODS[w], plans[p]["label"]]
        for f in MODES:
            a, b = [v(w, p, m, f) for m in (30, 5)]
            line += [a, b, b - a]
        items.append(line)
    sheet(
        wb,
        "撮合粒度",
        [
            "区间",
            "方案",
            "触价 30 分钟",
            "触价 5 分钟",
            "收益差",
            "穿价 30 分钟",
            "穿价 5 分钟",
            "收益差",
        ],
        [18, 23, 18, 18, 16, 18, 18, 16],
        items,
        dict.fromkeys(range(3, 9), PCT),
    )


def book(path, sources, plans, rows, annual, review, v):
    wb = Workbook()
    overview(wb.active, plans, review, v)
    ws = wb.create_sheet("净值曲线")
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 85
    banner(
        ws,
        1,
        "30 分钟盘中穿价一分   /   每段各自从 100 万元开始，按收盘价计入未平仓市值",
        16,
    )
    compare(wb, plans, sources, review, v)
    tables(wb, plans, rows, annual)
    curve(wb, ws, sources, ["wide", "floor", "original", "hold33", "hold"], plans)
    wb.save(path)
    check = load_workbook(path)
    if (
        len(check["净值曲线"]._charts) != 2
        or check["盘中结果"].max_row != 121
        or check["竞价对照"].max_row != 121
        or check["分年度"].max_row != 1081
    ):
        raise ValueError("Missing workbook data")
    for i, r in enumerate(review, 6):
        for w, col in zip(PERIODS, [3, 6], strict=True):
            if (
                abs(check.active.cell(i, col).value - v(w, r["plan"], 30, "through"))
                > 1e-10
            ):
                raise ValueError("Overview mismatch")
    check.close()


PINS = {
    "recent": "2362175f48a8b9a885b8a693cf5320b7dc4c6c06783d40688789b43d9c97d51a",
    "early": "36d4e8b99926d4ed78231ffd7e602a1e8b67b04c84db14e0b984b6143f743a2e",
}


def main():
    cli = argparse.ArgumentParser()
    for k in ("root", "out", *PERIODS):
        cli.add_argument("--" + k, type=Path, required=True)
    args = cli.parse_args()
    if (
        args.root.resolve().parent != Path("results/cn_rollsix").resolve()
        or args.out != Path("/mnt/data/cn_rollsix") / args.root.name
    ):
        raise ValueError("Expected isolated report paths")
    sources = {k: getattr(args, k) for k in PERIODS}
    files = {}
    for key, root in sources.items():
        files.update(
            {key + "/" + name: p for name, p in validated(root, PINS[key]).items()}
        )
    data = prepare(sources)
    folder = args.root / "report"
    folder.mkdir()
    xlsx = folder / "ABC_Ladders.xlsx"
    book(xlsx, sources, *data)
    files[xlsx.name] = xlsx
    for name in ("README.md", "ladder_plan.md", "experiments/ladder_report.py"):
        files[name] = args.root / "source" / name
    archive = folder / "ABC_Ladders.zip"
    with ZipFile(archive, "x", compression=ZIP_DEFLATED) as z:
        for k, p in sorted(files.items()):
            z.write(p, k)
        z.writestr(
            "SHA256SUMS",
            "".join(f"{digest(p)}  {k}\n" for k, p in sorted(files.items())),
        )
    with ZipFile(archive) as z:
        if z.testzip() is not None or len(z.namelist()) != len(files) + 1:
            raise ValueError("Archive failed validation")
    args.out.mkdir(parents=True, exist_ok=False)
    for p in (xlsx, archive):
        dest = args.out / p.name
        copyfile(p, dest)
        if digest(p) != digest(dest):
            raise ValueError(p)
        print(dest, digest(dest))


if __name__ == "__main__":
    main()
