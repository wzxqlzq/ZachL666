"""Publish independent starts, carried attribution, and like-for-like comparisons."""

import argparse
import json
import subprocess
from itertools import product
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.styles import Font, PatternFill
from studies.manage import digest
from .export import (
    sheet,
    banner,
    paint,
    METHODS,
    PCT,
    CASH,
    NUM,
    NAVY,
    TEAL,
    INK,
    LIGHT,
)
from .phase_analysis import analyze, POLICIES, CASES, PERIODS
from .decade_replay import root_hash
from .phase_extra import extras, additional_sheets
from ..validation.audit import check

TITLES = {k: p.setting.title for k, p in POLICIES.items()} | {
    "hold": "买入持有",
    "shallow": "浅档加重",
}
PANEL = {
    "all": "2017–26 全期",
    "pre": "2017–22",
    "post": "2023 年起",
    "post24": "2024 年起",
    "old": "2017–19",
    "mid": "2020–22",
    "early": "2020.03–22",
    "recent": "2023–25",
    "new": "2026 年至 12.16",
    "thru23": "2017–23",
}
STYLES = {"carry": "连续持仓", "reset": "独立重启"}
SCENE = {"through": "穿价一分", "fine": "5 分钟穿价", "touch": "触价"}
PHASE = {"all": "全部", "pre": "截至 2022", "cross": "跨越分界", "post": "2023 年起"}
MAIN = ["hold", "shallow", "blend", "core30", "core50", "half_ride"]
YEARS = list(map(str, range(2017, 2027)))
FRONT = ["old", "mid", "recent", "new", "pre", "post", "post24", "early"]


def overview(book, stats):
    ws = book.active
    ws.title = "分段对比"
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "B5"
    ws.sheet_view.zoomScale = 90
    for j, width in enumerate([23, 16, 16, 16, 16, 16, 19, 18], 1):
        ws.column_dimensions[get_column_letter(j)].width = width

    def get(k, p, style="carry"):
        return stats[style, p, "through", "intraday", k]

    def fill(first, headers, rows, fmts):
        for j, field in enumerate(headers, 1):
            paint(ws.cell(first, j, field), NAVY)
        for i, row in enumerate(rows, first + 1):
            for j, v in enumerate(row, 1):
                c = ws.cell(i, j, v)
                c.number_format = fmts.get(j, "General")
                c.font = Font(name="Microsoft YaHei", size=10, color=INK, bold=j == 1)
                if i % 2 == 1:
                    c.fill = PatternFill("solid", fgColor=LIGHT)
        for i in range(first, first + len(rows) + 1):
            ws.row_dimensions[i].height = 22

    banner(
        ws,
        1,
        "农业银行   601288.SH    /    2023 年前后，持有与交易各赚多少？",
        8,
        NAVY,
        15,
    )
    banner(
        ws,
        2,
        "2017.01.03 — 2026.12.16     ·     100 万元     ·     T+1     ·     30 分钟信号     ·     穿价一分     ·     估计税费     ·     税前现金股息     ·     零滑点",
        8,
        TEAL,
        10,
    )
    banner(
        ws,
        3,
        "01    同一笔买入一直持有，股息留在现金账户。净利润占比按金额算，分段收益率以每段起始权益为分母。",
        8,
    )
    a = []
    for p in ("pre", "post", "all", "post24"):
        r = get("hold", p)
        a.append(
            [
                PANEL[p],
                r["start"] / 1e4,
                r["capital_gain"] / 1e4,
                r["dividend"] / 1e4,
                r["fee"],
                r["profit"] / 1e4,
                r["total"],
                r["contribution"],
            ]
        )
    fill(
        4,
        [
            "持有区间",
            "期初 / 万",
            "价差 / 万",
            "分红 / 万",
            "税费 / 元",
            "净赚 / 万",
            "段收益率",
            "占全期利润",
        ],
        a,
        {j: CASH if j < 7 else PCT for j in range(2, 9)},
    )
    for n, mode, label in [
        (
            10,
            "carry",
            "02    延续 2017 年以来的仓位和现金。前四行覆盖全期，其余各行与之有重叠。",
        ),
        (
            21,
            "reset",
            "03    每段空仓、100 万重新开始。2020 年 3 月起的旧窗口单列，方便复核此前结果。",
        ),
    ]:
        banner(ws, n, label, 8, TEAL)
        a = []
        for p in FRONT:
            row = [get(k, p, mode)["total"] for k in MAIN]
            a.append([PANEL[p], *row, row[4] - row[0]])
        fill(
            n + 1,
            [
                "区间",
                "买入持有",
                "浅档加重",
                "原组合",
                "30% 底仓",
                "50% 底仓",
                "50% ＋跟涨",
                "50% 版超额",
            ],
            a,
            {j: PCT for j in range(2, 9)},
        )
    banner(
        ws,
        32,
        "04    各版均沿用同一套参数跨期执行。原组合为浅、中、深档 40% / 35% / 25%，持仓满 60 个交易日取消最低卖价。",
        8,
        TEAL,
    )
    a = []
    for k in TITLES:
        r = get(k, "all")
        a.append(
            [
                TITLES[k],
                get(k, "pre")["total"],
                get(k, "post")["total"],
                r["total"],
                r["drawdown"],
                r["exposure"],
                r["matched"],
                r["vs_matched"],
            ]
        )
    fill(
        33,
        [
            "连续账户",
            "2017–22",
            "2023 年起",
            "全期收益",
            "最大回撤",
            "平均仓位",
            "同仓位持有",
            "减同仓位持有",
        ],
        a,
        {j: PCT for j in range(2, 9)},
    )
    for i, msg in enumerate(
        [
            "同仓位持有按事后平均股票仓位匹配持有和现金的比例。空白表示无可行比例。该对照无法事前交易，未匹配风险和持股时点。",
            "50% 底仓按初始预算买入一次。各档按剩余预算比例报价，股数取整、预留现金，实际持股比例会变化。",
            "早期个别分时与日线收盘最多差 3 分，盘中按分时成交，日线收盘估值。资金跨期不清仓，未计红利税、冲击和实际排队。",
            "所有候选均为已见行情探索。先对比两阶段和各起点，再看回撤、滚动窗口及两种次日竞价执行。2026 年只到 12 月 16 日。",
        ],
        47,
    ):
        banner(ws, i, msg, 8, NAVY if i % 2 else TEAL, 10)
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1


def workbook(path, records, stats, roll, wins, more, supplement):
    wb = Workbook()
    overview(wb, stats)
    order = [
        "all",
        "pre",
        "post",
        "thru23",
        "post24",
        "old",
        "mid",
        "recent",
        "new",
        "early",
    ] + YEARS
    for name, style, ps in [
        ("分段持有", "carry", order),
        ("分段重启", "reset", FRONT),
        ("年度对照", "carry", YEARS),
    ]:
        a = []
        for p in ps:
            for k in TITLES:
                r = stats[style, p, "through", "intraday", k]
                a.append(
                    [
                        PANEL.get(p, p),
                        TITLES[k],
                        r["first"],
                        r["last"],
                        r["start"],
                        r["end"],
                        r["profit"],
                        r["total"],
                        r["benchmark"],
                        r["excess"],
                        r["vs_blend"],
                        r["drawdown"],
                        r["sharpe"],
                        r["exposure"],
                        r["matched"],
                        r["vs_matched"],
                        r["dividend"],
                        r["fee"],
                    ]
                )
        sheet(
            wb,
            name,
            [
                "窗口",
                "方案",
                "起始",
                "截至",
                "期初权益",
                "期末权益",
                "净利润",
                "段收益",
                "买入持有",
                "减持有",
                "减原组合",
                "最大回撤",
                "净夏普",
                "平均仓位",
                "同仓位持有",
                "减同仓位持有",
                "分红",
                "费用",
            ],
            [20, 26, 16, 16, 18, 18, 18, 15, 15, 15, 15, 15, 12, 15, 16, 17, 16, 15],
            a,
            {
                j: CASH if j < 8 or j > 16 else NUM if j == 13 else PCT
                for j in range(5, 19)
            },
        )
    front = [
        r
        for r in stats.values()
        if r["method"] == "intraday" and r["scenario"] == "through"
    ]
    a = [
        [
            STYLES[r["style"]],
            PANEL.get(r["period"], r["period"]),
            TITLES[r["design"]],
            r["profit"],
            r["contribution"],
            r["capital_gain"],
            r["dividend"],
            r["fee"],
            r["core_profit"],
            r["grid_profit"],
            r["core_dividend"],
            r["grid_dividend"],
            r["core_fees"],
            r["grid_fees"],
        ]
        for r in front
    ]
    sheet(
        wb,
        "利润分解",
        [
            "口径",
            "区间",
            "方案",
            "净赚",
            "占全期利润",
            "价差含浮动",
            "现金分红",
            "税费",
            "底仓净赚",
            "波段净赚",
            "底仓分红",
            "波段分红",
            "底仓税费",
            "波段税费",
        ],
        [14, 20, 26] + [16] * 11,
        a,
        {j: PCT if j == 5 else CASH for j in range(4, 15)},
    )
    a = [
        [
            TITLES[r["design"]],
            PHASE[r["phase"]],
            r["n"],
            r["wins"],
            r["wins"] / r["n"],
            r["median"],
            r["worst"],
            r["best"],
        ]
        for r in wins
        if r["method"] == "intraday"
        and r["scenario"] == "through"
        and r["design"] != "hold"
    ]
    sheet(
        wb,
        "滚动三年",
        [
            "方案",
            "窗口类别",
            "窗口数",
            "跑赢数",
            "跑赢比例",
            "超额中位数",
            "最小超额",
            "最大超额",
        ],
        [26, 20, 12, 12, 15, 17, 17, 17],
        a,
        {j: PCT for j in range(5, 9)},
    )
    a = [
        [
            TITLES[r["design"]],
            PHASE[r["phase"]],
            r["first"],
            r["last"],
            r["total"],
            r["benchmark"],
            r["excess"],
        ]
        for r in roll
        if r["method"] == "intraday"
        and r["scenario"] == "through"
        and r["design"] != "hold"
    ]
    sheet(
        wb,
        "滚动明细",
        ["方案", "窗口类别", "起始日", "结束日", "策略收益", "持有收益", "差额"],
        [26, 18, 16, 16, 15, 15, 15],
        a,
        {j: PCT for j in range(5, 8)},
    )
    a = [
        [
            STYLES[r["style"]],
            PANEL.get(r["period"], r["period"]),
            TITLES[r["design"]],
            SCENE[r["scenario"]],
            METHODS[r["method"]],
            r["total"],
            r["benchmark"],
            r["excess"],
            r["drawdown"],
            r["sharpe"],
            r["exposure"],
        ]
        for r in stats.values()
    ]
    sheet(
        wb,
        "成交方式",
        [
            "账户",
            "窗口",
            "方案",
            "条件",
            "执行",
            "策略收益",
            "持有收益",
            "减持有",
            "回撤",
            "净夏普",
            "平均仓位",
        ],
        [15, 19, 26, 18, 18, 14, 14, 14, 14, 12, 15],
        a,
        {6: PCT, 7: PCT, 8: PCT, 9: PCT, 10: NUM, 11: PCT},
    )
    a = []
    for w, s, k in product(PERIODS, CASES, TITLES):
        x, y = [records[w, s, h, k] for h in ("auction", "guard02")]
        line = [PANEL[w], SCENE[s], TITLES[k]]
        for row in (x, y):
            line.extend(
                [float(row[f]) for f in ("total", "drawdown", "sharpe")]
                + [int(row[f]) for f in ("unfilled", "partial", "cash_reduced")]
                + [int(row["rank"]) if row["rank"] else None]
            )
        a.append(
            line
            + [
                min(float(x["sharpe"]), float(y["sharpe"])),
                min(float(x["drawdown"]), float(y["drawdown"])),
                float(y["total"]) - float(x["total"]),
                "是" if x["within_30pct"] == y["within_30pct"] == "True" else "否",
            ]
        )
    sheet(
        wb,
        "竞价成对核验",
        ["整段起点", "信号条件", "方案"]
        + [
            label + what
            for label in ("基础", "上浮2%")
            for what in (
                "收益",
                "回撤",
                "净夏普",
                "未成交",
                "部分成交",
                "资金缩量",
                "排名",
            )
        ]
        + ["较低夏普", "较深回撤", "收益差", "双边过线"],
        [20, 17, 26] + [16] * 18,
        a,
        {4: PCT, 5: PCT, 6: NUM, 11: PCT, 12: PCT, 13: NUM, 18: NUM, 19: PCT, 20: PCT},
    )
    ws = sheet(
        wb,
        "计算说明",
        ["项目", "定义"],
        [23, 123],
        [
            [
                "数据版本",
                "abc_decade_v1，pit_cn_us_20261216，source_v1。2016 年四季度仅预热。满 36 个完整自然月滚动，末个窗口截至 2026 年 11 月。",
            ],
            [
                "分段",
                "延续持仓以段首前一交易日收盘权益为基数。重启账户各从 100 万空仓开始，保留指标预热。不同分段收益率不得相加。",
            ],
            [
                "计算",
                "价差含已实现和未实现损益，按前一晚持仓乘收盘价变动，加当日带符号股数乘收盘与成交差价。再加分红、扣税费得到利润。",
            ],
            [
                "持有",
                "沿用相同开仓规则和现金预留，首次以 10 点价格上浮 2% 为限价买入，整手取整，现金不生息。分红留在现金，不主动复投。",
            ],
            [
                "交易",
                "交易费用按交割单估算，佣金万 0.84 最低 5 元，另计历史过户费与印花税。穿价为多走 1 分才成交，按挂单价或更优开价记账。",
            ],
            [
                "原组合",
                "10 点箱体，20 日扣息均价限制买入中枢。步长取 0.01 元、0.5 倍 ATR(84)、中点 0.35% 三者最大。浅档加重版始终保留最低盈利门槛。",
            ],
            [
                "趋势",
                "前 10 对前 30 日扣息收盘均价偏离达 ±1% 划分涨跌。上涨卖档加倍，下跌暂停买浅档。跟涨版上行主动挂入浅档、暂缓卖出浅档。",
            ],
            [
                "递减",
                "累计计数 20、40、60 时，最低盈利由 1% 到 0.5%、保本、解限。下行或 ATR 达中点 1.5% 时每天记两次。所有门槛均扣已收股息。",
            ],
            [
                "同仓位持有",
                "持有账户与无息现金按固定初始比例混合，匹配整段平均股票市值占权益比例。比例按事后数据反求，为理论诊断，不含再平衡。",
            ],
            [
                "滚动",
                "按月移动，累计超额为策略段收益减同期持有段收益。跨越 2023 年初的窗口单列。重叠的窗口并不独立。",
            ],
            [
                "竞价",
                "盘中档位变动按日净额转为次日指令。基础版按涨停上限，保护版按参考价上浮 2% 并受涨停价约束。各自开盘前定量，开盘价判成交。",
            ],
            [
                "排名",
                "两版各自在回撤不超过 30% 的策略中按净夏普排序。未成交包含撤单，资金缩量是下单时受现金约束。净夏普按 252 日，零无风险利率。",
            ],
        ],
    )
    ws.sheet_view.zoomScale = 85
    ws.append(
        [
            "分红再买",
            "在税前现金股息到账日，10 点按当时价格上浮 2% 作买入上限，使用股息和账户结余现金，穿价一分才成交。竞价对照于次日开盘执行。",
        ]
    )
    ws.append(
        [
            "各半分账",
            "两户各 50 万，分别穿价与触价。以每天两户净值总和计算连续账户。交易门槛只用于盘中，竞价对照按相应信号回放。",
        ]
    )
    additional_sheets(wb, more, supplement, PANEL, TITLES, STYLES)
    wb.save(path)
    test = load_workbook(path, read_only=True)
    check(
        len(test.sheetnames) == 13 and test["成交方式"].max_row == len(stats) + 1,
        "workbook size",
    )
    check(
        abs(
            test.active["H6"].value
            - stats["carry", "post", "through", "intraday", "hold"]["contribution"]
        )
        < 1e-9,
        "workbook",
    )
    test.close()


def html(path, stats, wins, source, more):
    attrs = "total benchmark profit contribution capital_gain dividend fee core_profit grid_profit exposure matched drawdown".split()
    data = {}
    for (style, p, s, h, k), r in stats.items():
        group = data.setdefault(s + h, {"carry": {}, "reset": {}, "rolling": {}})
        group[style].setdefault(k, {})[p] = [
            round(float(r[f]), 7) if r[f] is not None else None for f in attrs
        ]
    for r in wins:
        data[r["scenario"] + r["method"]]["rolling"].setdefault(r["design"], {})[
            r["phase"]
        ] = [int(r["wins"]), r["n"]]
    payload = json.dumps(
        dict(
            titles=TITLES,
            more={
                "|".join(k): [
                    round(float(x), 9) if x is not None else None for x in arr
                ]
                for k, arr in more.items()
            },
            cases=SCENE,
            methods=METHODS,
            periods=PANEL,
            years=YEARS,
            groups=data,
            attrs=attrs,
        ),
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )
    template = (source / "experiments" / "phase.html").read_text()
    with path.open("x") as f:
        f.write(template.replace("__JSON__", payload))


def publish(a):
    run, signature = json.loads((a.root / "source" / "phase_pin.json").read_bytes())[
        "phase"
    ]
    src = a.base / run
    extra_run, extra_sig = json.loads(
        (a.root / "source" / "phase_pin.json").read_bytes()
    )["extra"]
    extra_src = a.base / extra_run
    check(
        a.root.parent.resolve() == a.base.resolve()
        and a.root.name == a.out.name
        and a.out.parent == Path("/mnt/data/cn_rollsix"),
        "destination",
    )
    out = a.root / "report"
    out.mkdir()
    records, stats, roll, wins = analyze(src, signature, out)
    for style, p, s, h, k in stats:
        if (
            h == "intraday"
            and s == "through"
            and p
            in ("pre", "post", "post24", "all", "old", "mid", "recent", "new", "early")
            and k in MAIN
        ):
            r = stats[style, p, s, h, k]
            print(
                style,
                p,
                k,
                *(
                    round(r[f], 6) if r[f] is not None else "-"
                    for f in "total drawdown exposure vs_matched profit core_profit grid_profit dividend fee".split()
                ),
                flush=True,
            )
    excel = out / "ABC_Phases.xlsx"
    page = out / "ABC_Phases.html"
    more, supplement = extras(extra_src, extra_sig, stats)
    workbook(excel, records, stats, roll, wins, more, supplement)
    html(page, stats, wins, a.root / "source", more)
    subprocess.run(
        ["node", str(a.root / "source" / "validation" / "phase_view.js"), str(page)],
        check=True,
    )
    archive = out / "ABC_Phases.zip"
    paths = {}
    for root in (src, extra_src, a.root):
        for f in sorted(root.rglob("*")):
            rel = f.relative_to(root)
            if (
                not f.is_file()
                or rel.parts[0] in {"lab", "tmp", "export.log"}
                or f == archive
            ):
                continue
            paths[root.name + "/" + str(rel)] = f
    with ZipFile(archive, "x", compression=ZIP_DEFLATED, compresslevel=5) as z:
        for key, f in paths.items():
            z.write(f, key)
    with ZipFile(archive) as z:
        from hashlib import sha256

        check(
            set(z.namelist()) == set(paths)
            and all(
                sha256(z.read(key)).hexdigest() == digest(f) for key, f in paths.items()
            ),
            "archive",
        )
    a.out.mkdir()
    print(
        len(paths),
        "verified, accounts",
        len(records) + len(supplement),
        "slices",
        len(stats),
    )
    for f in (excel, page, archive):
        target = a.out / f.name
        with target.open("xb") as w:
            w.write(f.read_bytes())
        check(digest(target) == digest(f), "export")
        print(target.name, digest(f))
    root_hash(a.root)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for arg in ("base", "root", "out"):
        p.add_argument("--" + arg, type=Path, required=True)
    publish(p.parse_args())
