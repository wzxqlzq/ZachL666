"""Deliver a workbook and an audit bundle from two pinned runs."""

from argparse import ArgumentParser
import csv
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import gzip
from math import isclose
from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter as col
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.formatting.rule import DataBarRule
from studies.manage import digest

WINDOW = {"all": "全期", "pre": "2017–22", "post": "2023 起"}
DESIGN = {
    "drip": "全额复投",
    "idle": "留钱不交易",
    "A": "A · 0.5 / 中轴",
    "B1": "B · 1 / 中轴",
    "B15": "B · 1.5 / 中轴",
    "C": "C · 站回下轨",
    "AU": "A · 0.5 / 上轨",
    "B1U": "B · 1 / 上轨",
    "B15U": "B · 1.5 / 上轨",
}
MODE = {
    "through": "穿一分",
    "half": "各半",
    "touch": "触价",
    "half_x": "半仓穿价",
    "half_t": "半仓触价",
}
METHOD = {"intraday": "盘中", "auction": "竞价基础", "guard02": "竞价 +2%"}
REASON = {
    "target": "到目标",
    "stop": "触发止损",
    "timeout": "次日退出",
    "auction": "竞价",
}
FILLS = {
    x: PatternFill("solid", fgColor=x)
    for x in ("123046", "0B776E", "EBF5F4", "F2F6FA", "FFFFFF", "FCEDE7")
}
PCT = "0.00%;[Red](0.00%);0.00%"
CNY = "#,##0.00;[Red](#,##0.00);0.00"
INT = "#,##0;[Red](#,##0);0"
DEC = "0.000"


def read(path):
    with (gzip.open if path.suffix == ".gz" else open)(
        path, "rt", encoding="utf-8-sig"
    ) as stream:
        return list(csv.DictReader(stream))


def require(ok, why):
    if not ok:
        raise ValueError(why)


def validate(base, root):
    pins = json.loads((root / "source" / "atr_pins.json").read_text())
    for run, h in pins.items():
        folder = base / run
        sums = folder / "SHA256SUMS"
        require(digest(sums) == h, run)
        for line in sums.read_text().splitlines():
            expected, file = line.split("  ", 1)
            require(digest(folder / file) == expected, file)
    path, accounts = (base / r for r in pins)
    for f in ("paths", "events_fen", "quality", "quotes_fen", "distribution"):
        require(digest(path / (f + ".csv")) == digest(accounts / (f + ".csv")), f)
    return accounts


def sheet(wb, name, title, note, fields, rows, freeze="C5"):
    ws = wb.create_sheet(name)
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 90
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.sheet_properties.tabColor = "0B776E"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = "1:4"
    ws.freeze_panes = freeze
    width = max(2, len(fields))
    for i, txt in ((1, title), (2, note)):
        ws.merge_cells(start_row=i, end_row=i, start_column=1, end_column=width)
        c = ws.cell(i, 1, txt)
        c.fill = FILLS["123046" if i == 1 else "EBF5F4"]
        c.font = Font(
            name="微软雅黑",
            size=15 if i == 1 else 10,
            bold=i == 1,
            color="FFFFFF" if i == 1 else "164F54",
        )
        c.alignment = Alignment(vertical="center", indent=1, wrap_text=True)
        ws.row_dimensions[i].height = 35 if i == 1 else 37
    ws.row_dimensions[3].height = 5
    ws.row_dimensions[4].height = 30
    for j, (label, w, _fmt) in enumerate(fields, 1):
        ws.column_dimensions[col(j)].width = w
        c = ws.cell(4, j, label)
        c.font = Font(name="微软雅黑", bold=True, color="FFFFFF", size=10)
        c.fill = FILLS["0B776E"]
        c.alignment = Alignment(vertical="center", horizontal="center", wrap_text=True)
    for i, row in enumerate(rows, 5):
        require(len(row) == len(fields), name)
        for j, (value, (_, w, fmt)) in enumerate(zip(row, fields, strict=True), 1):
            if value in (None, ""):
                value = None
            elif fmt:
                value = float(value)
            c = ws.cell(i, j, value)
            c.fill = FILLS["F2F6FA" if i % 2 else "FFFFFF"]
            c.font = Font(name="微软雅黑", size=10, color="1D3949", bold=j == 1)
            c.alignment = Alignment(
                vertical="center",
                horizontal="right" if fmt else "left",
                indent=1,
                wrap_text=not fmt and w >= 40,
            )
            if fmt:
                c.number_format = fmt
        ws.row_dimensions[i].height = 42 if name == "阅读说明" else 21
    ws.auto_filter.ref = f"A4:{col(width)}{ws.max_row}"
    return ws


def report(folder, out):
    checks = read(folder / "checks.csv")
    require(
        len(checks) == 324 and max(float(r["max_error"]) for r in checks) < 1e-4,
        "checks",
    )
    acc = read(folder / "accounts.csv")
    paths = read(folder / "paths.csv")
    rounds = read(folder / "cycles.csv")
    events = read(folder / "events_fen.csv")
    require(
        len(acc) == 243
        and len(paths) == 648
        and len(rounds) == sum(int(x["cycles"]) for x in acc),
        "panel",
    )
    # Independently match the event panel to actual entry prices in the strict A book.
    ev = [
        r
        for r in events
        if r["flat"] == "True"
        and r["path"] == "near"
        and r["target"] == "center"
        and r["sessions"] == "2"
    ]
    strict = {r["day"]: r for r in ev if r["mode"] == "through"}
    other = [r for r in ev if r["day"] not in strict]
    current = [
        r
        for r in rounds
        if r["design"] == "A"
        and r["method"] == "intraday"
        and r["scenario"] == "through"
        and r["window"] == "all"
    ]
    require(
        len(current) == len(strict)
        and all(
            round(float(r["entry"]) * 100) == int(strict[r["buy"]]["entry"])
            for r in current
        ),
        "entry parity",
    )
    require(
        len(other) == 49
        and sum(
            r["hit"] == "True" and float(r["mae"]) < float(r["stop_fen"]) for r in other
        )
        == 23,
        "touch only",
    )
    for x in acc:
        chosen = [
            r
            for r in rounds
            if all(r[k] == x[k] for k in ("design", "method", "scenario", "window"))
        ]
        require(
            len(chosen) == int(x["cycles"])
            and isclose(
                sum(float(r["surplus"]) for r in chosen), float(x["net"]), abs_tol=1e-5
            ),
            "cycle reconciliation",
        )
    wb = Workbook()
    wb.remove(wb.active)
    notes = [
        (
            "问题",
            "下轨买入后，到次日收盘能不能先到中轴？若固定 0.5 倍 ATR 止损，会错过多少反弹？先看路径，再看交易账户。",
        ),
        (
            "研究范围",
            "601288.SSE，未复权 30 分钟信号和 5 分钟成交，2017-01-03 至 2026-12-16。只做下轨买、卖出可用旧股。前后两段各用 100 万元重新建仓。",
        ),
        (
            "报价",
            "10 点用首根 30 分钟高低均值作中轴，ATR 为 84 根 Wilder 平滑，下轨向下、目标向上取整到分。ER(20) ≤ 0.30 为横盘。",
        ),
        (
            "路径",
            "10 点后至 14:30 每日首次满足条件。到次日的 90 次穿价机会里，26 次触及中轴，22 次达到卖出条件，其中 13 次先触 0.5 ATR 止损。",
        ),
        (
            "成交差异",
            "另有 49 天仅能触价买入。其中 23 天触价模式能在止损前到中轴，占触价先达标 35 天中的约三分之二。",
        ),
        (
            "实际交易",
            "预留 10 万元做 T，每次 1 万股。各半用两个 50 万账户各做 5000 股，分别收最低费用。每笔佣金万 0.84、最低 5 元，另计历史印花税及过户费，零额外滑点。",
        ),
        (
            "退出",
            "止损距离向上取整到分。买入后最早下一根 5 分钟卖出。触发止损后按下一根可交易 5 分钟开盘价，最晚次日 14:30 后退出。触及止损并不保证按该价卖出。",
        ),
        (
            "确认版 C",
            "先跌破下轨，30 分钟收盘重新站回下轨且仍低于中轴。下一根 5 分钟开盘尝试限价买一次，止损设在确认前最低价下一分，目标中轴。",
        ),
        (
            "账户口径",
            "做 T 净额是已平回合，价差加跨日股息减费用。账户收益含底仓和税前分红复投。折算股数包含余款扣买费按期末收盘可买的整手。",
        ),
        (
            "双机制",
            "同一盘中日末变动次日开盘执行，分别按涨停价或参考价上浮 2% 申报和预留。日内完成的回合不产生次日委托。仅作开盘执行对照。",
        ),
        (
            "局限",
            "5 分钟 OHLC 无法还原逐笔排队。事件按近端先行，账户遇同根歧义按止损优先。路径可能重叠，账户有资金与持仓限制。样本已使用过，结果仅作历史诊断。",
        ),
    ]
    sheet(
        wb,
        "阅读说明",
        "农业银行  /  下轨后的反弹与止损",
        "01  路径 → 做 T 净额 → 分期持有对照 → 逐笔复核。红色括号表示负数。分段收益与全期独立。",
        [("主题", 20, None), ("计算口径", 105, None)],
        notes,
        "B5",
    )
    ix = {(r["window"], r["scenario"], r["design"], r["method"]): r for r in acc}
    rows = []
    for w in WINDOW:
        for k in list(DESIGN)[2:]:
            a = ix[w, "through", k, "intraday"]
            rows.append(
                [
                    WINDOW[w],
                    DESIGN[k],
                    a["cycles"],
                    a["win_rate"],
                    a["payoff"],
                    a["fees_t"],
                    a["net"],
                    ix[w, "half", k, "intraday"]["net"],
                    ix[w, "touch", k, "intraday"]["net"],
                    a["vs_drip"],
                    a["eq_drip"],
                ]
            )
    sheet(
        wb,
        "做T净额",
        "01   下轨买入  /  各种成交方式下的交易贡献",
        "三列做 T 净额均为元。回合、净胜率、平均净盈利与平均净亏损之比、费用和相对全额复投的差额均取穿价账户。",
        [
            ("时期", 14, None),
            ("止损 / 目标", 20, None),
            ("回合", 10, INT),
            ("净胜率", 13, PCT),
            ("盈亏比", 12, DEC),
            ("做T费用", 15, CNY),
            ("穿一分", 16, CNY),
            ("各半", 16, CNY),
            ("触价", 16, CNY),
            ("较复投 元", 18, CNY),
            ("折算差 股", 14, INT),
        ],
        rows,
    )
    focus = [
        r
        for r in paths
        if r["path"] == "near" and r["screen"] == "flat" and r["target"] == "center"
    ]
    fields = [
        ("分期", 14, None),
        ("成交", 12, None),
        ("观察天数", 12, INT),
        ("止损 ATR", 13, "0.0"),
        ("机会", 10, INT),
        ("碰到中轴", 13, INT),
        ("达到卖价条件", 17, INT),
        ("成交即触损", 15, INT),
        ("先触损", 12, INT),
        ("先损后回", 13, INT),
        ("错失率", 13, PCT),
        ("先到目标", 13, INT),
        ("均未到", 12, INT),
        ("先达标占比", 16, PCT),
        ("回归前逆向中位数", 21, DEC),
        ("逆向 75% 分位", 17, DEC),
    ]

    def pathrow(r):
        return [WINDOW[r["window"]], MODE[r["mode"]]] + [
            r[k]
            for k in "sessions mult n touch hit instant stopped lost_rebounds missed_rate target_first neither win_fraction mae50 mae75".split()
        ]

    ws = sheet(
        wb,
        "中轴路径",
        "02   横盘日  /  先到止损还是先到中轴",
        "观察天数含当日。错失率以最终达到卖价条件的事件为分母。先达标占比以全部机会为分母。逆向波动按入场 ATR 计，在达标样本内统计。",
        fields,
        [pathrow(r) for r in focus],
    )
    ws.conditional_formatting.add(
        f"N5:N{ws.max_row}",
        DataBarRule(
            start_type="num", start_value=0, end_type="num", end_value=1, color="62BAB6"
        ),
    )
    sheet(
        wb,
        "全部路径",
        "03   过滤、目标与五分钟内先后次序",
        "含未过滤对照与上轨目标。高先、低先是假定每根 5 分钟内的两个极值顺序。近端先行为默认路径。",
        [("筛选", 13, None), ("目标", 12, None), ("5分钟顺序", 15, None)] + fields,
        [
            [
                "横盘" if r["screen"] == "flat" else "全体",
                "中轴" if r["target"] == "center" else "上轨",
                {"near": "近端先行", "low": "低先", "high": "高先"}[r["path"]],
            ]
            + pathrow(r)
            for r in paths
        ],
        "F5",
    )
    keys = "total drawdown sharpe end shares cash equiv vs_idle eq_idle vs_drip eq_drip cycles net stops targets timeout fees unfilled partial guard_rejected rank".split()
    more = [
        ("累计收益", 14, PCT),
        ("最大回撤", 14, PCT),
        ("净夏普", 12, DEC),
        ("期末权益 元", 19, CNY),
        ("实持 股", 14, INT),
        ("现金 元", 16, CNY),
        ("折算 股", 14, INT),
        ("相对留钱 元", 18, CNY),
        ("相对留钱 股", 17, INT),
        ("相对复投 元", 18, CNY),
        ("相对复投 股", 17, INT),
        ("回合", 12, INT),
        ("做T净额 元", 16, CNY),
        ("止损", 11, INT),
        ("目标", 11, INT),
        ("到期", 11, INT),
        ("总费税 元", 15, CNY),
        ("未成交单", 13, INT),
        ("部分成交", 13, INT),
        ("超上限", 12, INT),
        ("夏普排名", 13, INT),
    ]
    sheet(
        wb,
        "账户与持有",
        "04   账户净收益与持股  /  各期重新开始",
        "回撤 30% 以内的主动方案按各自分期、成交方式和执行机制的净夏普排名。未成交含主动撤单和撤换目标单。各半回合数合计子账户。",
        [("分期", 14, None), ("成交", 12, None), ("执行", 14, None), ("版本", 21, None)]
        + more,
        [
            [
                WINDOW[r["window"]],
                MODE[r["scenario"]],
                METHOD[r["method"]],
                DESIGN[r["design"]],
            ]
            + [r[k] for k in keys]
            for r in acc
        ],
        "E5",
    )
    sheet(
        wb,
        "双机制",
        "05   次日开盘执行  /  同一指令，两个独立账户",
        "以各自开盘机制的同额留钱账户为比较基准。盘中买卖当日闭合的部分在次日没有指令。两种机制都不等同于日内按轨道成交。",
        [
            ("分期", 14, None),
            ("成交", 12, None),
            ("版本", 21, None),
            ("竞价收益", 14, PCT),
            ("上浮2%收益", 16, PCT),
            ("差值", 13, PCT),
            ("竞价增量 元", 18, CNY),
            ("上浮增量 元", 18, CNY),
            ("较低夏普", 13, DEC),
            ("较深回撤", 14, PCT),
            ("竞价排名", 13, INT),
            ("上浮排名", 13, INT),
        ],
        [
            [WINDOW[r["window"]], MODE[r["scenario"]], DESIGN[r["design"]]]
            + [
                r[k]
                for k in "auction guard02 delta auction_net guard02_net lower_sharpe deeper_drawdown rank_auction rank_guard02".split()
            ]
            for r in read(folder / "pairs.csv")
        ],
    )
    sheet(
        wb,
        "波幅分布",
        "06   10 点 ATR  /  低波动与一分钱止损",
        "金额单位为分。原版 0.5 ATR 向上取至整分。可挂单日仅要求 10 点收盘价仍在下轨上方。",
        [
            ("分期", 14, None),
            ("筛选", 12, None),
            ("天数", 12, INT),
            ("可挂单日", 14, INT),
            ("ATR 25%", 16, DEC),
            ("ATR 中位", 16, DEC),
            ("ATR 75%", 16, DEC),
            ("一分止损天数", 18, INT),
            ("占比", 12, PCT),
        ],
        [
            [WINDOW[r["window"]], "横盘" if r["screen"] == "flat" else "全体"]
            + [r[k] for k in "days eligible atr25 atr50 atr75 one_fen".split()]
            + [int(r["one_fen"]) / int(r["days"])]
            for r in read(folder / "distribution.csv")
        ],
    )
    sheet(
        wb,
        "事件核对",
        "07   横盘日下轨事件  /  到次日收盘",
        "默认 5 分钟顺序。价格为元，ATR 和逆向幅度为分。先触损判断采用 0.5 ATR。穿价事件与触价事件可能在不同时间开始。",
        [
            ("日期", 16, None),
            ("入场规则", 13, None),
            ("首次所在 5 分钟末", 22, None),
            ("ATR 分", 12, DEC),
            ("下轨 元", 13, CNY),
            ("成交 元", 13, CNY),
            ("中轴报单 元", 16, CNY),
            ("仅触价日", 13, None),
            ("触及中轴", 13, None),
            ("可卖条件", 13, None),
            ("逆向 分", 12, DEC),
            ("逆向 ATR", 15, DEC),
            ("先触损", 12, None),
            ("另一观察日", 16, None),
        ],
        [
            [
                r["day"],
                MODE[r["mode"]],
                r["stamp"][:-2] + ":" + r["stamp"][-2:],
                r["atr"],
                int(r["bid"]) / 100,
                int(r["entry"]) / 100,
                int(r["center"]) / 100,
                "是" if r["day"] not in strict else "否",
                "是" if r["touched"] == "True" else "否",
                "是" if r["hit"] == "True" else "否",
                r["mae"],
                r["mae_atr"],
                "是" if float(r["mae"]) >= float(r["stop_fen"]) else "否",
                r["last"],
            ]
            for r in ev
        ],
    )
    sheet(
        wb,
        "逐笔回合",
        "08   下轨做 T  /  全部账户交易明细",
        "时间戳为 5 分钟结束时点，竞价为开盘时间。止损与目标为初始报价，除息后调整。触发时间含到期退出指令。净额含回合股息和双边费用。",
        [
            ("分期", 14, None),
            ("版本", 20, None),
            ("子账户", 14, None),
            ("执行", 14, None),
            ("买入时点", 25, None),
            ("股数", 12, INT),
            ("买价 元", 12, CNY),
            ("止损 元", 12, CNY),
            ("目标 元", 12, CNY),
            ("触发时间", 25, None),
            ("卖出时点", 25, None),
            ("卖价 元", 12, CNY),
            ("原因", 13, None),
            ("股息 元", 13, CNY),
            ("净额 元", 15, CNY),
        ],
        [
            [
                WINDOW[r["window"]],
                DESIGN[r["design"]],
                MODE[r["book"]],
                METHOD[r["method"]],
                r["bar"],
                r["n"],
                r["entry"],
                int(r["orig_stop"]) / 100 or None,
                int(r["orig_target"]) / 100 or None,
                r["trigger"],
                r["exit_bar"],
                r["exit"],
                REASON[r["reason"]],
                r["received"],
                r["surplus"],
            ]
            for r in rounds
        ],
        "E5",
    )
    ws = wb["阅读说明"]
    ws.cell(16, 1, "结果核对")
    ws.cell(
        16,
        2,
        "A 穿价 90 笔中，9 次收盘前先达标。2020-03-20 在次日 14:30 到期退出后才达标，实际目标卖出 8 次。",
    )
    ws.row_dimensions[16].height = 44
    ws["B16"].alignment = Alignment(wrap_text=True)
    ws.auto_filter.ref = "A4:B16"
    with out.open("xb") as f:
        wb.save(f)
    check = load_workbook(out, read_only=True, data_only=True)
    require(len(check.sheetnames) == 9, "sheets")
    for sh in check:
        require(
            sh.max_row == wb[sh.title].max_row
            and sh.max_column == wb[sh.title].max_column,
            sh.title,
        )
        for line in sh.values:
            require(
                not any(isinstance(v, str) and v.startswith("#REF!") for v in line),
                "ref",
            )
    require(check["做T净额"]["G5"].value == -8060.55, "main result")
    print("Workbook validated", len(rounds), "rounds", len(check.sheetnames), "sheets")
    check.close()


def main():
    p = ArgumentParser()
    for key in ("base", "root", "out"):
        p.add_argument("--" + key, type=Path, required=True)
    a = p.parse_args()
    require(
        a.root.parent.resolve() == a.base.resolve()
        and a.out == Path("/mnt/data/cn_rollsix") / a.root.name,
        "location",
    )
    folder = validate(a.base, a.root)
    x = a.root / "ABC_ATR.xlsx"
    z = a.root / "ABC_ATR_audit.zip"
    report(folder, x)
    with ZipFile(z, "x", compression=ZIP_DEFLATED, compresslevel=4) as ar:
        for item in sorted(folder.rglob("*")):
            if item.is_file() and item.relative_to(folder).parts[0] not in {
                "tmp",
                "lab",
            }:
                ar.write(item, Path(folder.name) / item.relative_to(folder))
        for name in ("atr_pins.json", "publish_atr.sh", "experiments/atr_report.py"):
            ar.write(a.root / "source" / name, "publish/" + name)
    with ZipFile(z) as ar:
        require(ar.testzip() is None, "zip integrity")
        print("Audit entries", len(ar.namelist()))
    a.out.mkdir(parents=True, exist_ok=False)
    for f in (x, z):
        with (a.out / f.name).open("xb") as out:
            out.write(f.read_bytes())
        require(digest(f) == digest(a.out / f.name), "copy")
        print(f.name, digest(f))
    with (a.root / "SHA256SUMS").open("x") as out:
        for f in sorted(a.root.rglob("*")):
            if f.is_file() and f.relative_to(a.root).parts[0] not in {
                "export.log",
                "tmp",
                "SHA256SUMS",
            }:
                print(digest(f), str(f.relative_to(a.root)), sep="  ", file=out)


if __name__ == "__main__":
    main()
