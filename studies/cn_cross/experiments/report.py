"""Publish a workbook and an auditable local archive for a completed run."""

import json
from pathlib import Path
import shutil
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook, load_workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from studies.manage import digest, verify
from vnpy_research.random_control import read

LABELS = {
    "A": "A  cap80 · 20日低点",
    "B": "B  cap80 · 回撤10%",
    "C": "C  80日相对强度 · 20日低点",
    "D": "D  80日相对强度 · 回撤10%",
}
TERMS = {"post": "2022年起", "all": "全期", "pre": "2017–2021"}
SCENARIOS = {
    "base": "原条件",
    "double": "成本翻倍",
    "ex938": "剔除600938",
    "ex988": "剔除601988",
    "exBoth": "同时剔除两股",
}
NAVY = "102942"
TEAL = "00685F"
GRAY = "496079"
COLORS = ["8192A5", "174A8B", "D48427", "009679"]
PCT = "0.00%;[Red]−0.00%;0.00%"
FLOAT = "0.000;[Red]−0.000;0.000"
INT = "#,##0"
AMT = "#,##0.00;[Red]−#,##0.00;0.00"
TEXT = "General"


def banner(ws, i, count, text, fill=TEAL, size=11, height=26):
    ws.merge_cells(start_row=i, end_row=i, start_column=1, end_column=count)
    cell = ws.cell(i, 1, text)
    cell.font = Font(name="Microsoft YaHei", size=size, bold=True, color="FFFFFF")
    cell.fill = PatternFill("solid", fgColor=fill)
    cell.alignment = Alignment(vertical="center", indent=1, wrap_text=True)
    ws.row_dimensions[i].height = height


def sheet(wb, name, title, caption, columns, rows, widths, formats, frozen="B5"):
    ws = wb.create_sheet(name)
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 90
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.tabColor = TEAL
    ws.print_title_rows = "1:4"
    ws.freeze_panes = frozen
    n = len(columns)
    assert len(widths) == len(formats) == n
    banner(ws, 1, n, title, NAVY, 15, 36)
    banner(ws, 2, n, caption, GRAY, 10, 38)
    ws.row_dimensions[3].height = 6
    for j, (label, w) in enumerate(zip(columns, widths, strict=True), 1):
        ws.column_dimensions[get_column_letter(j)].width = w
        cell = ws.cell(4, j, label)
        cell.font = Font(name="Microsoft YaHei", size=10, color="FFFFFF", bold=True)
        cell.fill = PatternFill("solid", fgColor=TEAL)
        cell.alignment = Alignment(
            horizontal="center", vertical="center", wrap_text=True
        )
    ws.row_dimensions[4].height = 29
    for i, row in enumerate(rows, 5):
        assert len(row) == n
        highlight = LABELS["D"] in row
        shade = "D9F2E9" if highlight else ("F0F5FA" if i % 2 else "FFFFFF")
        ws.row_dimensions[i].height = 20
        for j, x in enumerate(row, 1):
            cell = ws.cell(i, j, x)
            cell.number_format = formats[j - 1]
            cell.font = Font(
                name="Microsoft YaHei",
                size=10,
                color=TEAL if highlight else NAVY,
                bold=highlight,
            )
            cell.fill = PatternFill("solid", fgColor=shade)
            cell.alignment = Alignment(
                horizontal="left" if isinstance(x, str) else "right",
                indent=1,
                vertical="center",
            )
    if name != "总览":
        ws.auto_filter.ref = "A4:" + get_column_letter(n) + str(ws.max_row)
    return ws


def make_workbook(run, book):
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = "沪深300 · 两套选股与两种退出"
    wb.properties.creator = "cn_cross"

    def table(key):
        return read(run / "metrics" / (key + ".csv"))

    stats = {(r["scenario"], r["period"], r["case"]): r for r in table("periods")}

    def numeric(row, fields):
        return [float(row[f]) for f in fields.split()]

    base = []
    for p in ("post", "all", "pre"):
        for k in "ABCD":
            r = stats["base", p, k]
            base.append(
                [
                    TERMS[p],
                    LABELS[k],
                    *numeric(r, "annual sharpe drawdown total vol usage"),
                    r["hits"] + "/" + r["windows"],
                    float(r["rate"]),
                ]
            )
    overview = sheet(
        wb,
        "总览",
        "沪深300   /   两套选股与两种退出的交叉验证",
        f"cn_cross / {run.name}     2017-01-03 至 2026-12-16     1,000万元起步，按1%风险和2倍ATR定仓。2022年起承接原账。绿色行标出新验证的 D 组合。",
        [
            "期间",
            "组合",
            "年化收益",
            "夏普",
            "最大回撤",
            "累计收益",
            "年化波动",
            "平均仓位",
            "达标窗口",
            "达标率",
        ],
        base,
        [17, 34, 14, 12, 14, 15, 14, 14, 14, 13],
        [TEXT, TEXT, PCT, FLOAT, PCT, PCT, PCT, PCT, TEXT, PCT],
        "C5",
    )
    notes = [
        "固定80日名单换退出，比较 D 和 C。固定10%退出换名单，比较 D 和 B。两项差值和交互效应见「配对检验」。",
        "达标窗口指完整756交易日内夏普大于1，每月末及样本期末观察。全期及2022年起均要求达标率至少80%，全期最大回撤幅度上限25%。",
        "两份周名单的依据日都早于生效日。收盘突破此前55日最高价后下单，次一可交易日开盘撮合。两种退出都保留初始止损。",
        "移动退出按买入以来盘中最高价计算，除权息调整后只上移。收盘价不高于该高点的90%即发单。原海龟按收盘跌破此前20日低点发单。",
        "全期及后段均参加过历次策略筛选。分块区间不覆盖历史筛选偏差，重叠滚动窗口不能算作独立验证。",
    ]
    for i, t in enumerate(notes, 18):
        banner(overview, i, 10, t, GRAY if i % 2 else TEAL, 10, 30)
    pairs = []
    for r in table("bootstrap"):
        pairs.append(
            [
                TERMS[r["period"]],
                r["comparison"].replace("interaction", "交互差"),
                int(r["block"]),
                *numeric(r, "delta low high"),
                "是" if float(r["low"]) <= 0 <= float(r["high"]) else "否",
            ]
        )
    sheet(
        wb,
        "配对检验",
        "不同组合之间的夏普差",
        "交互差等于 (D−C)−(B−A)。四账户共用每次抽取的交易日。循环分块5,000次，主块长60日。95%区间为逐项分位数。",
        ["期间", "比较", "块长（日）", "夏普差", "2.5% 分位", "97.5% 分位", "区间含零"],
        pairs,
        [20, 22, 16, 16, 17, 17, 16],
        [TEXT, TEXT, INT, FLOAT, FLOAT, FLOAT, TEXT],
    )
    stress = []
    for p in ("post", "all", "pre"):
        for tag in SCENARIOS:
            for k in "ABCD":
                r = stats[tag, p, k]
                stress.append(
                    [
                        TERMS[p],
                        SCENARIOS[tag],
                        LABELS[k],
                        *numeric(r, "annual sharpe drawdown total vol buys usage"),
                    ]
                )
    sheet(
        wb,
        "压力测试",
        "5 种情景  /  20 个账户",
        "单边佣金和滑点各从5基点升至10基点。剔除股票时不补位。每次从头回放，交易和仓位路径可改变。",
        [
            "期间",
            "情景",
            "组合",
            "年化收益",
            "夏普",
            "最大回撤",
            "累计收益",
            "年化波动",
            "买入笔数",
            "平均仓位",
        ],
        stress,
        [17, 20, 34, 14, 13, 14, 14, 14, 13, 13],
        [TEXT, TEXT, TEXT, PCT, FLOAT, PCT, PCT, PCT, INT, PCT],
        "D5",
    )
    yearly = [
        [
            r["year"],
            LABELS[r["case"]],
            *numeric(r, "days total sharpe drawdown vol opening end"),
        ]
        for r in sorted(table("annual"), key=lambda v: (v["year"], v["case"]))
    ]
    sheet(
        wb,
        "年度",
        "逐年收益及回撤",
        "首日收益以前一个交易日收盘权益为基准，年内重算回撤。2026年仅截至12月16日。金额单位为元。",
        [
            "年份",
            "组合",
            "交易日",
            "区间收益",
            "夏普",
            "最大回撤",
            "年化波动",
            "期初权益",
            "期末权益",
        ],
        yearly,
        [12, 34, 12, 14, 13, 14, 14, 20, 20],
        [TEXT, TEXT, INT, PCT, FLOAT, PCT, PCT, AMT, AMT],
        "C5",
    )
    tr = []
    for r in sorted(table("quality"), key=lambda v: (v["period"], v["case"])):
        k, p = r["case"], r["period"]
        s = stats["base", p, k]
        tr.append(
            [
                TERMS[p],
                LABELS[k],
                *numeric(s, "buys partial rejected closed win_rate"),
                *numeric(
                    r,
                    "giveback entered_closed peak30 peak50 peak100 net30 net50 net100",
                ),
            ]
        )
    sheet(
        wb,
        "交易质量",
        "交易覆盖和利润兑现",
        "买入按成交日，缩量和拒单按信号日，可重复。胜率与回吐按平仓日。后六列统计期内买入且已平仓的交易，曾涨用复权最高收盘，净赚扣除成本。回吐率以各笔正净利润之和除以各笔最高净浮盈之和后用1减去该比值。峰值按卖出日前盘中最高价估算，包含实际平仓盈利。",
        [
            "期间",
            "组合",
            "买入",
            "缩量",
            "资金拒单",
            "平仓",
            "胜率",
            "回吐率",
            "期内买入已平仓",
            "曾涨30%",
            "曾涨50%",
            "曾翻倍",
            "净赚30%",
            "净赚50%",
            "净翻倍",
        ],
        tr,
        [17, 34, 10, 10, 13, 10, 12, 12, 18, 13, 13, 12, 13, 13, 12],
        [TEXT, TEXT, INT, INT, INT, INT, PCT, PCT] + [INT] * 7,
        "C5",
    )
    overlap = [
        [
            TERMS[r["period"]],
            r["left"],
            r["right"],
            *numeric(r, "same left_only right_only jaccard"),
        ]
        for r in table("overlap")
    ]
    sheet(
        wb,
        "成交重合",
        "同股同日买入的重合程度",
        "按买入日和代码配对，含期末未平仓。重合率为交集笔数除以并集笔数。共同买入的数量和卖点仍可能不同。",
        ["期间", "左侧", "右侧", "共同买入", "左侧独有", "右侧独有", "重合率"],
        overlap,
        [20, 13, 13, 18, 18, 18, 18],
        [TEXT, TEXT, TEXT, INT, INT, INT, PCT],
    )
    bridge = [
        [
            TERMS[r["period"]],
            r["contrast"],
            *numeric(
                r,
                "shared_count shared_delta left_only right_only carry_delta total_delta",
            ),
        ]
        for r in table("contribution")
    ]
    sheet(
        wb,
        "收益拆解",
        "累计收益差  /  按实际成交拆分",
        "按各自区间期初权益折算贡献。累计收益差＝共同交易差＋左侧独有贡献−右侧独有贡献＋上期持仓差。期末未平仓按市值计。相同标的改期买入也属于独有交易。",
        [
            "期间",
            "左减右",
            "共同笔数",
            "共同交易差",
            "左侧独有贡献",
            "右侧独有贡献",
            "上期持仓差",
            "累计收益差",
        ],
        bridge,
        [17, 14, 14, 19, 20, 20, 17, 18],
        [TEXT, TEXT, INT, PCT, PCT, PCT, PCT, PCT],
    )
    windows = [
        [
            TERMS[r["period"]],
            LABELS[r["case"]],
            r["day"],
            float(r["sharpe"]),
            "是" if float(r["sharpe"]) > 1 else "否",
        ]
        for r in table("windows")
    ]
    sheet(
        wb,
        "滚动检验",
        "756个交易日的滚动夏普",
        "各区间只取完全落在本区间内的窗口。仅用于描述跨时间的稳定性。",
        ["期间", "组合", "窗口终点", "滚动夏普", "超过1"],
        windows,
        [18, 34, 21, 18, 16],
        [TEXT, TEXT, TEXT, FLOAT, TEXT],
    )
    series = table("normalized")
    data = []
    for i, r in enumerate(series):
        if i + 1 == len(series) or r["day"][:7] != series[i + 1]["day"][:7]:
            data.append([r["day"], *numeric(r, "A B C D")])
    monthly = sheet(
        wb,
        "月末净值",
        "月末净值  /  起点为 1",
        "全期实际账户净值按月末抽样。最大回撤另用每日净值计算。每日明细见复现包。",
        ["日期", "A", "B", "C", "D"],
        data,
        [23, 20, 20, 20, 20],
        [TEXT, FLOAT, FLOAT, FLOAT, FLOAT],
    )
    chart = LineChart()
    chart.title = "月末净值  ·  2017 至 2026 年"
    chart.width = 29
    chart.height = 11.2
    chart.legend.position = "b"
    chart.add_data(
        Reference(monthly, min_col=2, max_col=5, min_row=4, max_row=monthly.max_row),
        titles_from_data=True,
    )
    chart.set_categories(
        Reference(monthly, min_col=1, min_row=5, max_row=monthly.max_row)
    )
    chart.x_axis.tickLblSkip = 12
    chart.x_axis.tickLblPos = "low"
    for s, color in zip(chart.series, COLORS, strict=True):
        s.graphicalProperties.line.solidFill = color
        s.graphicalProperties.line.width = 21700
        s.smooth = False
    overview.add_chart(chart, "A24")
    overview.print_area = "A1:J47"
    wb.save(book)
    check = load_workbook(book)
    assert len(check.sheetnames) == 9 and len(check["总览"]._charts) == 1
    assert check["压力测试"].max_row == 64
    assert (
        abs(check["总览"]["D8"].value - float(stats["base", "post", "D"]["sharpe"]))
        < 1e-12
    )
    for ws in check:
        assert not any(c.data_type == "e" for row in ws for c in row)
    check.close()


def reconcile(run, previous):
    # Only compare the completed backtest stage of the earlier attempt.
    outputs = [
        p.relative_to(run) for p in sorted((run / "accounts").rglob("*")) if p.is_file()
    ]
    assert len(outputs) == 120
    outputs += [
        Path("metrics") / (name + ".csv")
        for name in (
            "periods",
            "annual",
            "bootstrap",
            "normalized",
            "windows",
            "overlap",
        )
    ]
    records = []
    for rel in outputs:
        value = digest(run / rel)
        assert digest(previous / rel) == value, rel
        records.append([str(rel), value])
    with (run / "reconciled.json").open("x") as f:
        json.dump(dict(previous=previous.name, equal=records), f, indent=2)


def export(run, root, test_run):
    assert __debug__ and run.resolve().parent == Path("results/cn_cross").resolve()
    manifest = json.loads((run / "run.json").read_bytes())
    assert verify("cn_cross") == manifest["references"]
    assert manifest["run"] == run.name and manifest["study"] == "cn_cross"
    audit = json.loads((run / "audit.json").read_bytes())
    assert audit["files_verified"] == 18 and audit["trades"] == len(
        read(run / "metrics/trade_audit.csv")
    )
    source = run / "source/experiments/report.py"
    if not source.exists():
        shutil.copyfile(Path(__file__), source)
    assert digest(source) == digest(Path(__file__))
    book = run / "CSI300_cross.xlsx"
    assert not book.exists()
    make_workbook(run, book)
    roots = [
        (run, "results/cn_cross/" + run.name),
        (run.parent / "reference", "results/cn_cross/reference"),
    ]
    if test_run:
        assert test_run.resolve().parent == run.resolve().parent
        assert "passed" in (test_run / "tests.log").read_text()
        roots.append((test_run, "results/cn_cross/" + test_run.name))
    files = {}
    for path, prefix in roots:
        for item in sorted(path.rglob("*")):
            if (
                item.is_file()
                and item.name not in ("bars.npy", "publish.log", "SHA256SUMS")
                and item.suffix != ".zip"
                and "tmp" not in item.relative_to(path).parts
            ):
                files[prefix + "/" + item.relative_to(path).as_posix()] = item
    bundle = run / "CSI300_cross_replay.zip"
    hashes = {k: digest(v) for k, v in files.items()}
    with ZipFile(bundle, "x", compression=ZIP_DEFLATED, compresslevel=6) as z:
        for key, path in files.items():
            z.write(path, key)
        z.writestr("SHA256SUMS", "".join(f"{h}  {k}\n" for k, h in hashes.items()))
    with ZipFile(bundle) as z:
        assert z.testzip() is None and len(z.namelist()) == len(files) + 1
    dest = root / "cn_cross" / run.name
    dest.mkdir(parents=True)
    for path in (book, bundle, run / "README.md"):
        target = dest / path.name
        with path.open("rb") as src, target.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        assert digest(path) == digest(target)
    print(dest, len(files), "files verified")


if __name__ == "__main__":
    from argparse import ArgumentParser

    parser = ArgumentParser()
    parser.add_argument("run", type=Path)
    parser.add_argument("exports", type=Path)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--test-run", type=Path)
    args = parser.parse_args()
    if args.compare:
        reconcile(args.run, args.compare)
    export(args.run, args.exports, args.test_run)
