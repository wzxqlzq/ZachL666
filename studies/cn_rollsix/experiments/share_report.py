"""Audited count and cash bridge for ABC."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from studies.manage import digest
from .export import (
    paint,
    banner,
    sheet,
    METHODS,
    CASH,
    PCT,
    NAVY,
    TEAL,
    INK,
    LIGHT,
    NUM,
)
from .share_summary import build, payout_orders, YEARS, PANELS, CASES
from .decade_replay import root_hash
from ..validation.audit import check

Q = "#,##0;[Red]-#,##0;0"
FAV = [
    "cash",
    "drip",
    "seed_cash",
    "sweep",
    "dip5",
    "sweep5",
    "wait",
    "day05",
    "week1",
    "retain5",
    "wick_cash",
]
WINDOWS = ["old", "mid", "recent", "new", "pre", "post", "post24", "early"]
MODES = ["through", "fine", "touch", "split"]


def make_book(file, names, data, carry, cycles, tests, payouts):
    wb = Workbook()
    ws = wb.active
    ws.title = "增股比较"
    ws.freeze_panes = "B5"
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 85
    for j, width in enumerate([26, 15, 15, 15, 16, 16, 18, 16, 15], 1):
        ws.column_dimensions[get_column_letter(j)].width = width

    def block(n, head, lines, fmts):
        for j, h in enumerate(head, 1):
            paint(ws.cell(n, j, h), NAVY)
        for i, row in enumerate(lines, n + 1):
            for j, v in enumerate(row, 1):
                c = ws.cell(i, j, v)
                if i % 2:
                    c.fill = PatternFill("solid", fgColor=LIGHT)
                c.font = Font(name="Microsoft YaHei", size=10, color=INK, bold=j == 1)
                c.number_format = fmts.get(j, "General")
        for i in range(n, n + len(lines) + 1):
            ws.row_dimensions[i].height = 22

    def r(k, w="all", s="through", h="intraday"):
        return data[w, k, s, h]

    banner(
        ws,
        1,
        "农行增股研究      /      601288.SH     ·     直接复投、余额补买与两档高卖低买",
        9,
        NAVY,
        15,
    )
    banner(
        ws,
        2,
        "2017.01.03 — 2026.12.16    |    100 万元    |    T+1    |    30 分钟穿价 1 分    |    估算历史交易税费    |    零滑点    |    税前股息",
        9,
        TEAL,
        10,
    )
    banner(
        ws,
        3,
        "01    连续账户。折算股数为实持加余额按收盘价扣买费可买的整手。对照为同一成交方式下直接复投。",
        9,
    )
    a = []
    for k in FAV:
        item = r(k)
        a.append(
            [names[k]]
            + [
                item[f]
                for f in "held cash buyable equiv extra_equiv extra_nav total drawdown".split()
            ]
        )
    block(
        4,
        [
            "方案",
            "实际股数",
            "余额 / 元",
            "可买股数",
            "折算股数",
            "比复投多股",
            "权益差 / 元",
            "累计收益",
            "最大回撤",
        ],
        a,
        {2: Q, 3: CASH, 4: Q, 5: Q, 6: Q, 7: CASH, 8: PCT, 9: PCT},
    )
    banner(
        ws,
        17,
        "02    各段从 100 万元重新开始。关注相对直接复投多出的折算股数。前四行不重叠，其他行与之重叠。",
        9,
        TEAL,
    )
    a = []
    for w in WINDOWS:
        a.append(
            [PANELS[w], r("drip", w)["equiv"]]
            + [
                r(k, w)["extra_equiv"]
                for k in (
                    "seed_cash",
                    "sweep",
                    "dip5",
                    "sweep5",
                    "day05",
                    "week1",
                    "wick_cash",
                )
            ]
        )
    block(
        18,
        [
            "重启窗口",
            "直接复投",
            "仅补首笔",
            "次日补买",
            "低吸 5 日",
            "低吸＋补买",
            "当日等 0.5%",
            "5 日等 1%",
            "冲高＋补买",
        ],
        a,
        {i: Q for i in range(2, 10)},
    )
    banner(
        ws,
        28,
        "03    连续账户如何增股。实际股数 = 首次建仓 + 股息及余额买入 + 已回补增减 − 仍待回补。右侧另列因预留和取整产生的现金。",
        9,
        TEAL,
    )
    a = []
    for k in FAV:
        row = r(k)
        a.append(
            [names[k]]
            + [row[f] for f in "initial payout cycle out held cycles fees cash".split()]
        )
    block(
        29,
        [
            "方案",
            "首次建仓",
            "后续投入",
            "回补增减",
            "仍待回补",
            "实际股数",
            "完整回补次数",
            "税费 / 元",
            "余额 / 元",
        ],
        a,
        {j: Q if j <= 7 else CASH for j in range(2, 10)},
    )
    for i, text in enumerate(
        [
            "直接复投在每次派息日 10 点将税前股息和余额按当时价格上浮 2% 挂单，按整手预留。余额补买在成交后的下一交易日再试一次。",
            "低吸 5 日以派息日 10 点价格下方 1% 挂买单。第 5 个交易日 14 点仍未成交则改用当时价格上浮 2% 的限价，未成交次日再试。",
            "旧股波段只卖两档、每档初始约 10%，按卖出净款回补。留零头版的余额在本档滚动，其他版本释放到下一次分红复投。",
            "确定期限的波段到期以当时价格加 2 分申报回补，穿价为多走 1 分成交，成交按限价或更优开价。实际可能买不回原股数。",
            "所有结果均为历史探索。未计个人股息税和市场冲击，无法还原真实排队。早期部分分时收盘与日线估值最多差 3 分。",
        ],
        42,
    ):
        banner(ws, i, text, 9, NAVY if i % 2 else TEAL, 10)
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = ws.page_setup.fitToHeight = 1
    a = []
    for t in tests:
        k = t["design"]
        a.append(
            [
                names[k],
                *[
                    (r(k, w)["extra_equiv"])
                    for w in ("all", "pre", "post", "old", "mid", "recent", "new")
                ],
                t["wins"],
                "是" if t["passed"] else "否",
                r(k)["extra_nav"],
                r(k)["drawdown"],
                r(k)["exposure"],
            ]
        )
    sheet(
        wb,
        "相对直接复投",
        [
            "方案",
            "全期多股",
            "2017–22",
            "2023 年起",
            "2017–19",
            "2020–22",
            "2023–25",
            "2026 年",
            "四段胜出数",
            "全期及前后达标",
            "全期权益差",
            "最大回撤",
            "平均仓位",
        ],
        [26] + [15] * 8 + [19, 18, 16, 16],
        a,
        {**{i: Q for i in range(2, 9)}, 11: CASH, 12: PCT, 13: PCT},
    )
    a = []
    for k in names:
        for w in PANELS:
            row = r(k, w)
            a.append(
                [names[k], PANELS[w]]
                + [
                    row[f]
                    for f in "initial payout cycle out held cash buyable equiv extra_actual extra_equiv extra_nav end total drawdown fees dividend".split()
                ]
            )
    sheet(
        wb,
        "各段重启",
        [
            "策略",
            "区间",
            "首次",
            "分红及余款",
            "回补增减",
            "待回补",
            "实持",
            "现金",
            "可买",
            "折算",
            "实持差",
            "折算差",
            "权益差",
            "期末权益",
            "收益",
            "最大回撤",
            "税费",
            "税前股息",
        ],
        [26, 18] + [15] * 11 + [19, 15, 15, 15, 16],
        a,
        {
            j: PCT if j in (15, 16) else CASH if j in (8, 13, 14, 17, 18) else Q
            for j in range(3, 19)
        },
    )
    a = []
    for row in carry.values():
        a.append(
            [names[row["design"]], PANELS.get(row["period"], row["period"])]
            + [
                row[f]
                for f in "begin_held initial payout cycle missing_change end_held cash end_equiv base_equiv gap gap_change dividend total base_total drawdown".split()
            ]
        )
    sheet(
        wb,
        "跨年持股",
        [
            "策略",
            "期间",
            "期初股数",
            "建仓",
            "后续买入",
            "回补增减",
            "待补变化",
            "期末实持",
            "现金",
            "折算",
            "复投折算",
            "期末多股",
            "本段增加优势",
            "分红",
            "段收益",
            "复投段收益",
            "回撤",
        ],
        [26, 18] + [15] * 15,
        a,
        {j: PCT if j >= 15 else CASH if j in (9, 14) else Q for j in range(3, 18)},
    )
    a = [
        [
            x[f]
            for f in "day buy wait now_price wait_price saved now_div wait_div now_qty wait_qty now_extra wait_extra comparison_day gap".split()
        ]
        for x in payouts
    ]
    sheet(
        wb,
        "逐次分红",
        [
            "到账日",
            "低吸买入日",
            "多等交易日",
            "当日成交价",
            "低吸成交价",
            "每股节约",
            "当日版股息",
            "低吸版股息",
            "当日版股数",
            "低吸版股数",
            "当日版补买",
            "低吸版补买",
            "对比日期",
            "累计折算差",
        ],
        [17, 17] + [15] * 10 + [17, 15],
        a,
        {4: CASH, 5: CASH, 6: CASH, 7: CASH, 8: CASH, 9: Q, 10: Q, 11: Q, 12: Q, 14: Q},
    )
    a = []
    for k in names:
        for s in MODES:
            row = r(k, s=s)
            a.append(
                [names[k], CASES[s]]
                + [
                    row[f]
                    for f in "held equiv extra_equiv extra_nav total drawdown fees cycles positive negative deadline away".split()
                ]
            )
    sheet(
        wb,
        "成交条件",
        [
            "策略",
            "成交",
            "实持",
            "折算",
            "比复投多股",
            "权益差",
            "收益",
            "最大回撤",
            "税费",
            "回补次数",
            "增股次数",
            "减股次数",
            "限期回补",
            "收盘待补天数",
        ],
        [26, 17] + [16] * 12,
        a,
        {3: Q, 4: Q, 5: Q, 6: CASH, 7: PCT, 8: PCT, 9: CASH},
    )
    a = []
    for row in cycles:
        a.append(
            [
                names[row["design"]],
                row["leg"],
                row["sell"],
                row["buy"],
                int(row["duration"]),
                float(row["price"]),
                float(row["buy_price"]),
                int(row["sold"]),
                int(row["bought"]),
                int(row["net"]),
                float(row["money"]),
                float(row["cash"]),
                float(row["sell_fee"]) + float(row["buy_fee"]),
                "回落" if row["reason"] == "discount" else "到期",
            ]
        )
    sheet(
        wb,
        "逐笔回补",
        [
            "策略",
            "档",
            "卖出日",
            "买回日",
            "相隔天数",
            "卖价",
            "买价",
            "卖股",
            "买股",
            "增减",
            "本档可用",
            "本笔剩余",
            "双向税费",
            "条件",
        ],
        [26, 9, 17, 17] + [14] * 10,
        a,
        {6: CASH, 7: CASH, 8: Q, 9: Q, 10: Q, 11: CASH, 12: CASH, 13: CASH},
    )
    a = []
    for (w, k, s, h), row in data.items():
        if h != "auction":
            continue
        line = [PANELS[w], names[k], CASES[s]]
        y = r(k, w, s, "guard02")
        for v in (row, y):
            line.extend(
                v[t]
                for t in "equiv extra_equiv total drawdown sharpe rank unfilled partial guard_rejected".split()
            )
        line.extend(
            [
                min(row["sharpe"], y["sharpe"]),
                min(row["drawdown"], y["drawdown"]),
                y["total"] - row["total"],
                "是" if min(row["drawdown"], y["drawdown"]) >= -0.30 else "否",
            ]
        )
        a.append(line)
    sheet(
        wb,
        "双竞价",
        ["区间", "策略", "盘中信号"]
        + [
            p + t
            for p in ("基础", "上浮2%")
            for t in (
                "折算股数",
                "多股",
                "收益",
                "回撤",
                "夏普",
                "排名",
                "未成交",
                "部分成交",
                "超限价",
            )
        ]
        + ["较低夏普", "较深回撤", "收益差", "均达标"],
        [18, 26, 17] + [16] * 22,
        a,
        {
            4: Q,
            5: Q,
            6: PCT,
            7: PCT,
            8: NUM,
            13: Q,
            14: Q,
            15: PCT,
            16: PCT,
            17: NUM,
            22: NUM,
            23: PCT,
            24: PCT,
        },
    )
    sheet(
        wb,
        "口径说明",
        ["栏目", "说明"],
        [24, 125],
        [
            [
                "基准",
                "直接复投沿用 056，持股始终不卖。全部方案均使用相同的零滑点和估计佣金万 0.84 每笔最低 5 元，加过户费和卖出印花税。",
            ],
            [
                "折算",
                "仅按期末收盘价扣估计买费后换算尚可购买的整手。没有虚构实际成交。权益包含浮动盈亏，未计清仓成本。分账两户各自取整。",
            ],
            [
                "达标",
                "全期、2017–22 重启、2023 年起重启三组均在折算股数和净值上高于直接复投。四段另计胜出数。所有数据均为已见样本。",
            ],
            [
                "实际股数",
                "建仓加分红及余款购买股数，加已回补股数增减，再减待补卖出数量。股息及余款栏含建仓次日补买和回补释放的余额。",
            ],
            [
                "逐次分红",
                "直接复投加补买，与低吸 5 日加补买配对。表中成交价只比较派息后的首笔买单，累计折算差在低吸成交的下一交易日收盘计算。",
            ],
            [
                "跨年持股",
                "从 2017 连续持仓。本段增加优势为期末相对直接复投多出的折算股数减期初差额。不能将不同重启区间的结果相加。",
            ],
            [
                "留零头",
                "卖出净款与本档上次回补后的剩余资金同用，其他波段版的零头转为非专用余额。未回补的卖股资金仍计入账户现金。",
            ],
            [
                "走势",
                "冲高回落版要求首根高点较扣息昨收至少高 1%，10 点回落不小于半个 ATR 或一分钱。避涨版在前 10 日均价高于 30 日均价至少 1% 时不新卖。",
            ],
            [
                "双竞价",
                "日末持仓档位的进出信号用于次日竞价，日内回补不发竞价指令。基础版按涨停价预留，保护版按参考价上浮 2% 并受涨停约束。",
            ],
            [
                "排名",
                "按各自最大回撤不超过 30% 后的净夏普排序，三组被动对照不参评。均达标仅指两种竞价回撤均过线。",
            ],
            [
                "数据",
                "abc_decade_v1 未复权分时，pit_cn_us_20261216 收盘估值与公司行动，source_v1 规则。交易日为北京时间，2026 年截至 12 月 16 日。",
            ],
        ],
    )
    series_names = [
        "drip",
        "seed_cash",
        "sweep",
        "dip5",
        "sweep5",
        "day05",
        "week1",
        "wick_cash",
    ]
    rows = [
        [y]
        + [carry[k, y]["end_equiv"] for k in series_names]
        + [carry["sweep5", y]["gap"], carry["sweep5", y]["gap_change"]]
        for y in YEARS
    ]
    sheet(
        wb,
        "历年折算对照",
        ["年末"] + [names[k] for k in series_names] + ["低吸补买多股", "当年新增差额"],
        [13] + [21] * 10,
        rows,
        {i: Q for i in range(2, 12)},
    )
    wb.save(file)
    test = load_workbook(file, read_only=True)
    check(
        len(test.sheetnames) == 10
        and test["逐笔回补"].max_row == len(cycles) + 1
        and test["双竞价"].max_row - 1 == len(data) // 3,
        "workbook size",
    )
    check(
        test.active["B6"].value == r("drip")["held"]
        and test.active["E10"].value == r("sweep5")["equiv"],
        "workbook data",
    )
    test.close()


def view(file, source, names, data, carry, payouts, series):
    fields = "held cash buyable equiv extra_equiv extra_nav end total drawdown initial payout cycle out cycles positive negative fees dividend".split()
    rows = {
        "|".join(key): [round(float(v[f]), 7) for f in fields]
        for key, v in data.items()
        if key[2] in MODES
    }
    monthly = {}
    for k, seq in series.items():
        monthly[k] = {}
        for r in seq:
            monthly[k][r["day"][:7]] = [r["day"], r["equiv"], r["held"]]
    payload = dict(
        names=names,
        methods=METHODS,
        modes={s: CASES[s] for s in MODES},
        periods=PANELS,
        windows=WINDOWS,
        fields=fields,
        rows=rows,
        monthly=monthly,
        payouts=payouts,
        years=YEARS,
        annual={
            "|".join(key): {
                k: v[k]
                for k in (
                    "end_held",
                    "gap",
                    "gap_change",
                    "dividend",
                    "cycle",
                    "payout",
                    "missing_change",
                    "initial",
                )
            }
            for key, v in carry.items()
            if key[1] in YEARS
        },
    )
    text = (source / "experiments" / "shares.html").read_text()
    with file.open("x") as f:
        f.write(
            text.replace(
                "__JSON__",
                json.dumps(
                    payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")
                ),
            )
        )


def publish(a):
    check(
        a.root.resolve().parent == a.base.resolve()
        and a.out.parent == Path("/mnt/data/cn_rollsix")
        and a.out.name == a.root.name,
        "folders",
    )
    out = a.root / "report"
    out.mkdir()
    src = a.root / "source"
    names, data, carry, cycles, series, tests, n = build(a, out)
    payouts = payout_orders(a, out, series)
    print("price advantage", sum(r["saved"] > 0 for r in payouts), "of", len(payouts))
    book = out / "ABC_Shares.xlsx"
    page = out / "ABC_Shares.html"
    make_book(book, names, data, carry, cycles, tests, payouts)
    view(page, src, names, data, carry, payouts, series)
    subprocess.run(
        ["node", str(src / "validation" / "share_view.js"), str(page)], check=True
    )
    archive = out / "ABC_Shares.zip"
    paths = {}
    for root in [
        a.base / d for d in json.loads((src / "share_pin.json").read_bytes())
    ] + [a.root]:
        for f in sorted(root.rglob("*")):
            rel = f.relative_to(root)
            if (
                f.is_file()
                and rel.parts[0] not in ("tmp", "lab", "export.log")
                and f != archive
            ):
                paths[root.name + "/" + str(rel)] = f
    with ZipFile(archive, "x", compression=ZIP_DEFLATED, compresslevel=5) as z:
        for key, f in paths.items():
            z.write(f, key)
    with ZipFile(archive) as z:
        check(
            set(z.namelist()) == set(paths)
            and all(
                sha256(z.read(key)).hexdigest() == digest(f) for key, f in paths.items()
            ),
            "zip",
        )
    a.out.mkdir()
    print(n, "runs", len(paths), "verified", len(cycles), "round trips")
    for f in (book, page, archive):
        dst = a.out / f.name
        with dst.open("xb") as fh:
            fh.write(f.read_bytes())
        check(digest(f) == digest(dst), "publish")
        print(f.name, digest(f))
    root_hash(a.root)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for k in ("base", "root", "out"):
        p.add_argument("--" + k, type=Path, required=True)
    publish(p.parse_args())
