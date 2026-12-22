"""Read-only launch snapshot for the frozen weekly-eight paper strategy."""

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

from .common import read


NAVY = "14324A"
TEAL = "006E68"
INK = "19394F"
PALE = "E4F5F1"
MIST = "F0F5F9"
GOLD = "995709"
PCT = "0.00%"
SHARPE = "0.000"
MONEY = "#,##0.00"
POOL = {"CSI": "沪深 300", "F300": "自主 300"}
MODE = {"guard02": "限价 +2%", "auction": "集合竞价"}
CASE = {"base": "常规", "slip10": "滑点翻倍", "cap01_slip10": "翻倍并限量"}
ASOF = "2026-12-21"
END = "2026-09-24"


def _cell(cell, value, bg, ink=INK, size=10, bold=False, align="center", fmt=None):
    cell.value = value
    cell.font = Font(name="Microsoft YaHei", color=ink, size=size, bold=bold)
    cell.fill = PatternFill("solid", fgColor=bg)
    cell.alignment = Alignment(
        horizontal=align,
        vertical="center",
        wrap_text=True,
        indent=int(align != "center"),
    )
    if fmt:
        cell.number_format = fmt


def _band(ws, i, message, bg=MIST, ink=INK, size=10, height=27, bold=False):
    ws.merge_cells(start_row=i, end_row=i, start_column=1, end_column=ws.max_column)
    _cell(ws.cell(i, 1), message, bg, ink, size, bold, "left")
    ws.row_dimensions[i].height = height


def _sheet(
    wb, name, title, subtitle, columns, widths, rows, formats, notes, highlight=()
):
    ws = wb.create_sheet(name)
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 90
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.sheet_properties.tabColor = TEAL if len(wb.worksheets) == 1 else NAVY
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1
    ws.print_options.horizontalCentered = True
    ws.page_margins.left = ws.page_margins.right = 0.25
    ws.page_margins.top = ws.page_margins.bottom = 0.45
    ws.oddFooter.left.text = "PORTABLE SELECTION    /    30A-26-VH_n8"
    ws.oddFooter.right.text = "虚拟账户     &P / &N"
    for j, (label, width) in enumerate(zip(columns, widths, strict=True), 1):
        ws.column_dimensions[get_column_letter(j)].width = width
        _cell(ws.cell(4, j), label, TEAL, "FFFFFF", bold=True)
    ws.row_dimensions[4].height = 30
    ws.row_dimensions[3].height = 7
    _band(ws, 1, f"{len(wb.worksheets):02d}     {title}", NAVY, "FFFFFF", 16, 36, True)
    _band(ws, 2, subtitle, PALE, TEAL, 11, 30, True)
    for idx, row in enumerate(rows):
        if len(row) != len(columns):
            raise ValueError(name)
        strong = idx in highlight
        bg = PALE if strong else MIST if idx % 2 else "FFFFFF"
        for j, value in enumerate(row, 1):
            warn = (value == "未通过") or (
                columns[j - 1] == "最大回撤" and value >= 0.30
            )
            _cell(
                ws.cell(idx + 5, j),
                value,
                "FFF1D9" if warn else bg,
                GOLD if warn else TEAL if strong else INK,
                bold=strong or warn,
                fmt=formats.get(j),
            )
        ws.row_dimensions[idx + 5].height = 21 if len(rows) > 24 else 25
    start = len(rows) + 6
    ws.row_dimensions[start - 1].height = 9
    for i, note in enumerate(notes, start):
        _band(
            ws,
            i,
            note,
            "FFF4E2" if i == start else MIST,
            GOLD if i == start else INK,
            height=30,
            bold=i == start,
        )
    ws.freeze_panes = "A5"
    ws.print_area = ws.dimensions
    ws.protection.sheet = True
    return ws


def _launch(wb, watch, checks):
    initial = [x for x in checks if x["first"] == ASOF]
    assert len(initial) == 2 and {x["mode"] for x in initial} == set(MODE)
    assert all(
        float(x["nav"]) == 10_000_000 and int(x["held"]) == int(x["attempts"]) == 0
        for x in initial
    )
    assert len(watch) == len({x["symbol"] for x in watch}) == 8
    assert all(
        x["day"] == ASOF
        and x["breakout"] == "False"
        and float(x["close"]) <= float(x["prior55_high"])
        for x in watch
    )
    rows = [
        (
            int(x["rank"]),
            x["symbol"],
            x["name"],
            float(x["close"]),
            float(x["prior55_high"]),
            float(x["distance_pct"]) / 100,
            float(x["atr20_prior"]),
            "无信号",
        )
        for x in watch
    ]
    _sheet(
        wb,
        "首日计划",
        "沪深 300 周选 8 只    /    2026-12-21 收盘",
        "主账户  ·  买入限价上浮 2%      现金 1,000 万元      持仓 0 只      下一交易日 0 笔委托",
        [
            "顺序",
            "证券代码",
            "名称",
            "收盘价",
            "前 55 日最高价",
            "距前高",
            "前 20 日 ATR",
            "突破判断",
        ],
        [10, 19, 17, 13, 21, 15, 18, 16],
        rows,
        {4: MONEY, 5: MONEY, 6: PCT, 7: "0.0000"},
        [
            "本周 8 只均未突破。保持空仓，下一次收盘后重新计算。前高每天滚动，不能直接用作次日买价。",
            "前高和 ATR 取信号日前的有效行情，按当时已知除权信息调整。距前高等于前高除以收盘价再减 1。",
            "入场需收盘严格高于前高。次日仍须在名单内，并通过风险、现金、限价及交易状态检查。每只仅开一次，不加仓。",
            "策略为 30A-26-VH_n8。075 为空仓启动账户，与 070 演练的首日状态一致。既有持仓与挂单不带入。",
            "工作簿仅为固定快照。其余工作表依次给出压力测试、委托统计、不同起点的表现和近期演练。",
        ],
    )


def _performance(wb, base, accounts):
    perf, tickets, focus = [], [], []

    def key(x):
        return (
            list(CASE).index(x["execution"]),
            int(x["slice"]),
            x["pool"],
            x["mode"] == "auction",
        )

    for x in sorted(base, key=key):
        pool, mode, scenario = x["pool"], x["mode"], x["execution"]
        if (pool, mode) == ("CSI", "guard02"):
            focus.append(len(perf))
        label = POOL[pool], MODE[mode], CASE[scenario]
        perf.append(
            (
                *label,
                x["first"],
                *[float(x[k]) for k in ("cagr", "sharpe", "mdd", "vol")],
                {"pass": "通过", "diagnostic": "观察", "fail": "未通过"}[x["gate"]],
            )
        )
        if x["slice"] == "0":
            t = accounts[pool, mode, scenario]
            assert int(t["fills"]) == int(t["buys"]) + int(t["sells"])
            tickets.append(
                (
                    *label,
                    *[
                        int(t[k])
                        for k in (
                            "attempts",
                            "fills",
                            "partial",
                            "above_bid",
                            "up_limit",
                            "down_limit",
                            "no_size",
                            "no_quote",
                        )
                    ],
                )
            )
    assert len(perf) == 20 and len(tickets) == 12
    _sheet(
        wb,
        "收益与压力",
        "历史回放    /    双池与双成交",
        "全部截至 2026-09-24      浅绿色标出沪深 300 的主成交机制      2022 年与 2025 年起的切片承接已有持仓",
        [
            "股票池",
            "成交机制",
            "情景",
            "统计起日",
            "净年化",
            "夏普",
            "最大回撤",
            "年化波动",
            "准入检查",
        ],
        [15, 16, 17, 17, 14, 12, 14, 14, 13],
        perf,
        {5: PCT, 6: SHARPE, 7: PCT, 8: PCT},
        [
            "30% 为历史收盘最大回撤门槛。重复使用同段历史仍有选优偏差，两个股票池也共享大量成分。",
            "常规滑点为单边 5 个基点，翻倍为 10 个基点。翻倍并限量另将单次成交限制在过去 20 个有效日成交量中位数的 1%。",
            "常规全期要求夏普为正且回撤不超 30%，2022 年起要求夏普为正。滑点翻倍全期要求收益为正且回撤不超 30%。",
            "2025 年起与限量情景仅供观察。夏普按零无风险利率和 252 个交易日计算。数据取自 063 的 review.csv。",
        ],
        focus,
    )
    _sheet(
        wb,
        "委托统计",
        "历史成交    /    全期汇总",
        "2017-01-03 至 2026-09-24      按证券与交易日汇总委托      单位为笔",
        [
            "股票池",
            "成交机制",
            "情景",
            "尝试",
            "有成交",
            "部分成交",
            "超买价",
            "涨停阻买",
            "跌停阻卖",
            "零股数",
            "无报价",
        ],
        [15, 16, 17, 10, 11, 13, 11, 13, 13, 11, 11],
        tickets,
        {},
        [
            "有成交包含部分成交。常规情景未模拟竞价排队和容量限制，不能用历史成交量推定竞价时实际可成交的数量。",
            "尝试包含因现金、风险或交易单位约束而股数为零的记录。超买价指开盘价高于买入限价。",
            "集合竞价基础版按涨停价预留买入资金。限价版按参考价上浮 2% 向下取分且不超过涨停价。两者均用开盘价模拟成交。",
            "未成交原因只列常见项。数据取自 063 的 accounts.csv。",
        ],
        [i for i, r in enumerate(tickets) if r[:2] == (POOL["CSI"], MODE["guard02"])],
    )


def build(path: Path, storage: Path):
    """Write a static, protected workbook exclusively at path after upstream verification."""
    review = read(storage / "063/review.csv")
    full = [x for x in review if x["year"] == "0"]
    restarts = [x for x in review if x["year"] != "0"]
    assert len(restarts) == 32 and all(x["last"] == END for x in review)
    ledger = read(storage / "063/accounts.csv")
    assert len(ledger) == 44 and all(x["strategy"] == "30A-26-VH_n8" for x in ledger)
    accounts = {
        (x["pool"], x["case"], x["scenario"]): x for x in ledger if x["year"] == "0"
    }
    checks = read(storage / "070/checks.csv")
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = "沪深 300 周选 8 只 · 虚拟账户启动与验证"
    wb.properties.creator = "portable_selection"
    _launch(wb, read(storage / "070/watch.csv"), checks)
    _performance(wb, full, accounts)
    _sheet(
        wb,
        "空仓起点",
        "32 次历史重启    /    各年首个交易日空仓起步",
        "每个起点均持续运行至 2026-09-24      采用常规滑点      不按年末清仓",
        [
            "起始交易日",
            "股票池",
            "成交机制",
            "区间收益",
            "净年化",
            "夏普",
            "最大回撤",
            "回撤峰值日",
            "回撤谷底日",
        ],
        [17, 15, 16, 14, 13, 11, 13, 17, 17],
        [
            (
                x["first"],
                POOL[x["pool"]],
                MODE[x["mode"]],
                *[float(x[k]) for k in ("total", "cagr", "sharpe", "mdd")],
                x["peak"],
                x["valley"],
            )
            for x in restarts
        ],
        {4: PCT, 5: PCT, 6: SHARPE, 7: PCT},
        [
            "各段包含重叠行情，不能视为 32 次独立验证。区间收益受运行长度影响。",
            "各段均从 1,000 万元重新开始。浅绿色标出沪深 300 的限价主账户。数据取自 063 的 review.csv。",
        ],
        [
            i
            for i, x in enumerate(restarts)
            if (x["pool"], x["mode"]) == ("CSI", "guard02")
        ],
    )
    _sheet(
        wb,
        "近期演练",
        "历史演练    /    截至 2026-12-21",
        "沪深 300 每周选 8 只      两个起点均以 1,000 万元空仓启动      仅显示区间表现",
        [
            "起始交易日",
            "成交机制",
            "交易日数",
            "期末资产（元）",
            "区间收益",
            "最大回撤",
            "买入笔数",
            "完整退出",
            "期末持仓只数",
        ],
        [17, 16, 13, 22, 14, 14, 13, 13, 15],
        [
            (
                x["first"],
                MODE[x["mode"]],
                int(x["days"]),
                float(x["nav"]),
                float(x["total"]),
                float(x["mdd"]),
                int(x["buys"]),
                int(x["closed"]),
                int(x["held"]),
            )
            for x in checks
            if x["first"] != ASOF
        ],
        {4: MONEY, 5: PCT, 6: PCT},
        [
            "9 月 25 日起的回放与年初启动的演练重叠。两组结果只用于检查模拟流程，均不计入新账户的前瞻成绩。",
            "完整退出只计已清仓的交易。持仓离开名单后仍按退出规则管理，期末持仓只数可以超过 8 只。数据取自 070 的 checks.csv。",
            "主账户采用限价版，集合竞价基础版同步作对照。首仓风险预算 1%，初始止损距离为 2 倍 ATR20，组合风险预算 10%。",
            "收盘触及初始止损或从持有期最高价回落至少 12% 时，下一交易日尝试退出。主账户收盘回撤达到 30% 时暂停新开仓并复核。",
            "连续观察至少 6 个月且至少完成 30 笔完整退出后首评，12 个月再复核。观察期内不按近期表现调参。",
        ],
    )
    seq = read(storage / "074/sequence.csv")
    assert len(seq) == 12
    _sheet(
        wb,
        "回撤压力",
        "回撤压力    /    历史日收益分块重抽",
        "事后诊断      同一行情两池同步重抽      各做 5,000 次      只改变收益片段的顺序和出现次数",
        [
            "股票池",
            "成交",
            "块长（日）",
            "超过 30% 次数",
            "超限占比",
            "回撤中位数",
            "回撤 95 分位",
            "夏普 2.5 分位",
            "夏普 97.5 分位",
        ],
        [16, 16, 14, 18, 16, 16, 17, 17, 17],
        [
            (
                POOL[t["pool"]],
                MODE[t["mode"]],
                int(t["block"]),
                int(t["breach"]),
                *[
                    float(t[k])
                    for k in ("share", "dd_median", "dd_p95", "sr025", "sr975")
                ],
            )
            for t in seq
        ],
        {5: PCT, 6: PCT, 7: PCT, 8: SHARPE, 9: SHARPE},
        [
            "将原账户 2,364 天的净收益按固定长度连续分块，有放回抽取，末尾循环至开头。每条路径保留相同的交易日数。",
            "此项没有按新顺序重跑交易与资金约束。超限占比只度量对历史顺序的敏感程度，不能用来估算未来超限概率。",
            "不含虚拟盘的额外暂停规则。结果来自 074 的 sequence.csv。",
        ],
        [i for i, t in enumerate(seq) if t["pool"] == "CSI" and t["mode"] == "guard02"],
    )
    with path.open("xb") as stream:
        wb.save(stream)
