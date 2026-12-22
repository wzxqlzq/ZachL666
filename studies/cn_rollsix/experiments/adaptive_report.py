"""Assemble the five panels per period from pinned result manifests."""

import argparse
from itertools import product
from pathlib import Path
from hashlib import sha256
from zipfile import ZipFile, ZIP_DEFLATED
from shutil import copyfile
import json
import numpy as np
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from openpyxl.chart import LineChart, Reference
from studies.manage import digest, verify
from .export import (
    sheet,
    read,
    paint,
    banner,
    NAVY,
    TEAL,
    INK,
    LIGHT,
    CASH,
    NUM,
    PCT,
    METHODS,
)

WINDOWS = {"early": "2020.03–22", "recent": "2023–25"}
PICKS = ("original", "stretch_high", "cap_high", "small_adj")
CONTROLS = {"original", "floor", "hold", "atr_plain", "signal"}
COUNTS = {"panel": 31, "extra": 12, "dense": 6, "mix": 3, "mix2": 1}


def check(x, why):
    if not x:
        raise ValueError(why)


def collect(args):
    pins = json.loads(args.pins.read_bytes())
    current = verify("cn_rollsix")
    refs = {k: current[k] for k in ("abc_early_v1", "abc_v1", "source_v1")}
    folders, plans, stages, paths = {}, {}, {}, {}
    stats, mixed, annual, splits = [], [], [], []
    for run, checksum in pins.items():
        folder = args.base / run
        source = folder / "SHA256SUMS"
        check(digest(source) == checksum, run)
        for line in source.read_text().splitlines():
            h, name = line.split("  ", 1)
            p = folder / name
            check(not p.is_symlink() and digest(p) == h, p)
            paths[run + "/" + name] = p
        paths[run + "/SHA256SUMS"] = source
        check(json.loads((folder / "run.json").read_bytes())["references"] == refs, run)
        _, w, kind, *rest = (folder / "command.txt").read_text().split()
        if kind == "mix" and rest[-1] == "small_adj":
            kind = "mix2"
        check((w, kind) not in folders, kind)
        folders[w, kind] = folder
        designs = json.loads((folder / "plans.json").read_bytes())
        check(len(designs) == COUNTS[kind], kind)
        if kind.startswith("mix"):
            check(
                tuple(designs) == (PICKS[:3] if kind == "mix" else PICKS[3:])
                and rest[0] == "100",
                "MC size",
            )
        for k, d in designs.items():
            check(plans.setdefault(k, d) == d, k)
            if not kind.startswith("mix"):
                check(stages.setdefault(k, kind) == kind, k)
        table = read(folder / "summary.csv")
        checks = read(folder / "checks.csv")
        check(
            len(table)
            == len(checks)
            == len(designs) * (300 if kind.startswith("mix") else 15),
            run,
        )
        check(
            sum(c["prior_check"] == "True" for c in checks)
            == (36 if kind == "panel" else 0),
            run,
        )
        check(
            all(
                float(c["max_nav_error"]) < 0.0001 and float(c["min_cash"]) >= 0
                for c in checks
            ),
            run,
        )
        check(
            all(
                float(r["slippage"]) == 0
                and abs(float(r["end"]) - float(r["capital"]) * (1 + float(r["total"])))
                < 0.0001
                and r["window"] == w
                for r in table
            ),
            run,
        )
        if kind.startswith("mix"):
            mixed += table
        else:
            stats += table
            splits += read(folder / "splits.csv")
            annual += read(folder / "annual.csv")
        print(run, w, kind, len(table), "checked")
    check(
        set(folders) == set(product(WINDOWS, COUNTS))
        and len(plans) == len(stages) == 49,
        "missing batch",
    )
    check(len(annual) == len(stats) * 3 == 4410, "annual rows")
    return folders, plans, stages, paths, stats, mixed, annual, splits


def panel(plans, stats, splits):
    full = {
        (
            r["window"],
            r["plan"],
            r["method"],
            r["mode"],
            int(r["minutes"]),
            int(r["capital"]),
        ): r
        for r in stats
    }
    combo = {(r["window"], r["plan"], r["method"]): r for r in splits}
    check(
        len(full) == len(stats) and len(combo) == len(splits) == 294, "missing account"
    )

    def get(w, p, h="intraday", mode="through", m=30, cap=1000000):
        return full[w, p, h, mode, m, cap]

    def val(w, p, field="total", *a):
        return float(get(w, p, *a)[field])

    for (w, p, h), r in combo.items():
        check(
            abs(
                sum(
                    val(w, p, "end", h, mode, 30, 500000)
                    for mode in ("through", "rollsix")
                )
                - float(r["end"])
            )
            < 1e-5,
            p,
        )
    checks = {}
    for p in plans:
        group = [
            get(w, p, "intraday", "through", m) for w, m in product(WINDOWS, (30, 5))
        ]

        def low(field, group=group):
            return min(float(r[field]) for r in group)

        checks[p] = (
            low("total") > 0 and low("drawdown") >= -0.30,
            low("sharpe"),
            low("total"),
            low("sells"),
        )
    order = sorted(
        plans,
        key=lambda p: (
            p in CONTROLS,
            not checks[p][0],
            -checks[p][1],
            -val("recent", p),
        ),
    )
    print(
        "strict positive and drawdown pass",
        sum(checks[p][0] for p in plans if p not in CONTROLS),
    )
    print(
        "minimum five roundtrips",
        sum(checks[p][0] and checks[p][3] >= 5 for p in plans if p not in CONTROLS),
    )
    for p in order:
        print(
            p,
            *(
                f"{val(w, p):+.4%}/{val(w, p, 'drawdown'):.4%}/{int(val(w, p, 'sells'))}"
                for w in WINDOWS
            ),
            checks[p][0],
        )
    return order, checks, get, val, combo


def distributions(mixed):
    index = {(r["window"], r["plan"], r["method"], int(r["rep"])): r for r in mixed}
    check(len(index) == len(mixed) == 2400, "MC count")
    dist = {}
    for p, h in product(PICKS, METHODS):
        groups = {w: [index[w, p, h, i] for i in range(1, 101)] for w in WINDOWS}
        both = sum(
            all(float(groups[w][i]["total"]) > 0 for w in WINDOWS) for i in range(100)
        )
        for w, rows in groups.items():

            def agg(field, rows=rows):
                return np.array([float(r[field]) for r in rows])

            x = agg("total")
            share = (
                agg("strict_orders").sum() / agg("gated_orders").sum()
                if h == "intraday"
                else None
            )
            if share is not None:
                check(0.48 < share < 0.52, (p, w, share))
            summary = [
                x.mean(),
                np.median(x),
                *np.quantile(x, [0.1, 0.9]),
                x.min(),
                x.max(),
                (x > 0).mean(),
                both / 100,
                np.median(agg("drawdown")),
                agg("drawdown").min(),
                share,
            ]
            dist[w, p, h] = [float(v) if v is not None else None for v in summary]
            if h == "intraday":
                print("MC", w, p, dist[w, p, h])
    return dist


def fields(r, cols):
    return [float(r[c]) if r[c] else None for c in cols.split()]


def details(
    wb, plans, order, checks, get, val, combo, stats, mixed, annual, dist, stages
):
    def label(p):
        return plans[p]["label"]

    pairs = list(product(WINDOWS, order))

    def intraday(w, p):
        r = get(w, p)
        return (
            [
                WINDOWS[w],
                label(p),
                val(w, p, "total", "intraday", "rollsix"),
                float(r["total"]),
                val(w, p, "total", "intraday", "through", 5),
                float(combo[w, p, "intraday"]["total"]),
            ]
            + fields(
                r,
                "drawdown sharpe exposure buys sells fees dividend closed_net open_net final_shares end",
            )
            + [(float(r["end"]) - 1e6 - float(r["dividend"]))]
        )

    sheet(
        wb,
        "盘中比较",
        [
            "区间",
            "方案",
            "纯触价",
            "纯穿价",
            "穿价 5 分钟",
            "资金各半",
            "穿价回撤",
            "净夏普",
            "平均仓位",
            "买入数",
            "卖出数",
            "交易费用",
            "税前分红",
            "已平仓净损益",
            "持仓净损益",
            "期末股数",
            "期末权益",
            "净损益减分红",
        ],
        [17, 42] + [16] * 7 + [12, 12] + [19] * 7,
        [intraday(w, p) for w, p in pairs],
        {
            **dict.fromkeys(range(3, 8), PCT),
            8: NUM,
            9: PCT,
            **dict.fromkeys([12, 13, 14, 15, 17, 18], CASH),
        },
    )
    sheet(
        wb,
        "随机成交汇总",
        [
            "区间",
            "方案",
            "执行方式",
            "平均收益",
            "中位收益",
            "第 10 百分位",
            "第 90 百分位",
            "最低收益",
            "最高收益",
            "盈利占比",
            "两段均盈利",
            "回撤中位数",
            "最深回撤",
            "穿价委托占比",
        ],
        [17, 42, 20] + [17] * 11,
        [
            [WINDOWS[w], label(p), METHODS[h]] + dist[w, p, h]
            for h, p, w in product(METHODS, PICKS, WINDOWS)
        ],
        dict.fromkeys(range(4, 15), PCT),
    )
    sheet(
        wb,
        "随机成交明细",
        [
            "区间",
            "方案",
            "执行方式",
            "序号",
            "种子",
            "收益",
            "回撤",
            "净夏普",
            "卖出数",
            "税费",
            "税前分红",
            "盘中委托",
            "要求穿价",
            "穿价单成交",
        ],
        [17, 42, 21, 10, 14] + [16] * 9,
        [
            [WINDOWS[r["window"]], label(r["plan"]), METHODS[r["method"]]]
            + fields(
                r,
                "rep seed total drawdown sharpe sells fees dividend gated_orders strict_orders strict_fills",
            )
            for r in mixed
        ],
        {6: PCT, 7: PCT, 8: NUM, 10: CASH, 11: CASH},
    )
    sheet(
        wb,
        "各 50 万",
        [
            "区间",
            "方案",
            "执行方式",
            "触价账户收益",
            "穿价账户收益",
            "合计收益",
            "最大回撤",
            "净夏普",
            "期末合计",
        ],
        [17, 42, 20] + [18] * 6,
        [
            [WINDOWS[w], label(p), METHODS[h]]
            + [val(w, p, "total", h, f, 30, 500000) for f in ["rollsix", "through"]]
            + fields(combo[w, p, h], "total drawdown sharpe end")
            for h, (w, p) in product(METHODS, pairs)
        ],
        {4: PCT, 5: PCT, 6: PCT, 7: PCT, 8: NUM, 9: CASH},
    )
    ranks = {}
    for w, mode, m, h in product(
        WINDOWS, ("through", "rollsix"), (30, 5), ("auction", "guard02")
    ):
        if mode == "rollsix" and m == 5:
            continue
        ranked = sorted(
            [
                p
                for p in order
                if p not in {"signal", "hold"}
                and val(w, p, "drawdown", h, mode, m) >= -0.30
            ],
            key=lambda p: -val(w, p, "sharpe", h, mode, m),
        )
        for i, p in enumerate(ranked, 1):
            ranks[w, p, h, mode, m] = i

    def comparison(w, p, mode, m):
        row = [WINDOWS[w], label(p), "穿价" if mode == "through" else "触价", m]
        for h in ("auction", "guard02"):
            row += fields(
                get(w, p, h, mode, m), "total drawdown sharpe unfilled partial"
            ) + [ranks.get((w, p, h, mode, m))]
        dd = min(row[5], row[11])
        return row + [
            min(row[6], row[12]),
            dd,
            row[10] - row[4],
            "是" if dd >= -0.30 else "否",
            int(get(w, p, "guard02", mode, m)["guard_rejected"]),
        ]

    sheet(
        wb,
        "次日竞价",
        [
            "区间",
            "方案",
            "信号",
            "分钟",
            "基础收益",
            "回撤",
            "夏普",
            "未成",
            "部分成交",
            "排名",
            "上限+2% 收益",
            "回撤",
            "夏普",
            "未成",
            "部分成交",
            "排名",
            "较低夏普",
            "较深回撤",
            "收益差",
            "回撤均≤30%",
            "上限拒买",
        ],
        [17, 42, 12, 10] + [18, 15, 14, 10, 14, 10] * 2 + [14, 14, 14, 18, 14],
        [
            comparison(w, p, f, m)
            for (f, m), (w, p) in product(
                [("through", 30), ("through", 5), ("rollsix", 30)], pairs
            )
        ],
        {5: PCT, 6: PCT, 7: NUM, 11: PCT, 12: PCT, 13: NUM, 17: NUM, 18: PCT, 19: PCT},
    )
    sheet(
        wb,
        "逐年收益",
        [
            "区间",
            "方案",
            "执行方式",
            "门槛",
            "分钟",
            "本金",
            "年度",
            "年收益",
            "年内回撤",
            "夏普",
            "年末权益",
        ],
        [17, 42, 20, 14, 12, 16, 13, 16, 16, 14, 20],
        [
            [
                WINDOWS[r["window"]],
                label(r["plan"]),
                METHODS[r["method"]],
                "穿价" if r["mode"] == "through" else "触价",
            ]
            + fields(r, "minutes capital year total drawdown sharpe end")
            for r in annual
        ],
        {6: CASH, 8: PCT, 9: PCT, 10: NUM, 11: CASH},
    )
    sheet(
        wb,
        "试验清单",
        [
            "方案",
            "目录代号",
            "批次",
            "四组均达标",
            "较低夏普",
            "最低收益",
            "最少卖出",
            "动态底仓",
            "卖价上浮",
            "扣除持仓股息",
        ],
        [39, 28, 19, 18, 16, 15, 14, 16, 16, 21],
        [
            [
                label(p),
                p,
                {"panel": "首批", "extra": "追加", "dense": "窄档核验"}[stages[p]],
                "是" if checks[p][0] else "否",
                *checks[p][1:],
                "是" if plans[p]["rotation"] else "否",
                0.01 if p == "floor" else plans[p]["target"],
                "是" if plans[p]["adjust"] else "否",
            ]
            for p in order
        ],
        {5: NUM, 6: PCT, 9: PCT},
    )
    for ws in wb.worksheets[2:]:
        ws.freeze_panes = "C2"
        ws.sheet_view.zoomScale = 85


def overview(ws, plans, order, checks, val, combo, dist):
    ws.title = "两段回测"
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 85
    ws.sheet_properties.tabColor = TEAL
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = ws.page_setup.fitToHeight = 1
    for j, width in enumerate([42, 17] + [15] * 7, 1):
        ws.column_dimensions[get_column_letter(j)].width = width
    banner(ws, 1, "农业银行    /    601288.SH      穿过一分钱与两种五五开", 9, size=15)
    banner(
        ws,
        2,
        "30 分钟信号   ·   T+1   ·   每段独立 100 万   ·   估计佣金万 0.84，最低 5 元   ·   另计历史税费   ·   零滑点   ·   含税前股息和期末持仓",
        9,
        TEAL,
        10,
    )
    banner(
        ws,
        3,
        "早期  2020.03.02 — 2022.12.30     /     后期  2023.01.03 — 2025.12.31      各列收益为累计净收益，回撤按日末权益计算。",
        9,
        "345975",
        10,
    )

    def header(i, names):
        for j, x in enumerate(names, 1):
            paint(ws.cell(i, j, x), NAVY)
        ws.row_dimensions[i].height = 24

    def line(i, items, numbercols):
        for j, x in enumerate(items, 1):
            c = ws.cell(i, j, x)
            c.font = Font(name="Microsoft YaHei", color=INK, bold=j in (1, 3), size=10)
            c.fill = PatternFill(
                "solid",
                fgColor="D6F2EC" if j == 3 else LIGHT if i % 2 == 0 else "FFFFFF",
            )
            c.alignment = Alignment(
                vertical="center", horizontal="left" if j == 1 else "right", indent=1
            )
            if j > 1:
                c.number_format = "0" if j in numbercols else PCT
        ws.row_dimensions[i].height = 22

    header(
        5,
        [
            "方案",
            "区间",
            "纯穿价",
            "最大回撤",
            "纯触价",
            "资金各半",
            "随机中位",
            "随机 P10",
            "随机 P90",
        ],
    )
    for i, (p, w) in enumerate(product(PICKS, WINDOWS), 6):
        summary = dist[w, p, "intraday"]
        line(
            i,
            [
                plans[p]["label"],
                WINDOWS[w],
                val(w, p),
                val(w, p, "drawdown"),
                val(w, p, "total", "intraday", "rollsix"),
                float(combo[w, p, "intraday"]["total"]),
                *summary[1:4],
            ],
            [],
        )
    n = sum(checks[p][0] for p in order if p not in CONTROLS)
    n5 = sum(checks[p][0] and checks[p][3] >= 5 for p in order if p not in CONTROLS)
    banner(
        ws,
        15,
        f"44 组新规则中，{n} 组在两个区间、两种撮合粒度下均盈利且回撤幅度 ≤30%。其中 {n5} 组在这四次穿价回放中每次都至少卖出 5 笔。",
        9,
        TEAL,
        10,
    )
    header(
        16,
        [
            "穿价观察",
            "早期收益",
            "后期收益",
            "早期回撤",
            "后期回撤",
            "早期卖出",
            "后期卖出",
            "早期仓位",
            "后期仓位",
        ],
    )
    for i, p in enumerate(
        [
            "original",
            "hold",
            "atr_plain",
            "dynamic_rot_high",
            "stretch_high",
            "bid_high",
            "cap_high",
            "small_adj",
            "medium_adj",
        ],
        17,
    ):
        line(
            i,
            [plans[p]["label"]]
            + [
                val(w, p, f)
                for f, w in product(("total", "drawdown", "sells", "exposure"), WINDOWS)
            ],
            [6, 7],
        )
    for i, note in enumerate(
        [
            "资金各半将两笔 50 万独立回放后逐日合并。随机成交给每张新限价单分配门槛，重复触价不重抽。P10、P90 是 100 次模拟的第 10、90 百分位。",
            "穿价要求买单至少下穿 0.01 元、卖单至少上穿 0.01 元，按限价或更优开价成交。随机门槛各半不保证实际成交笔数各半。",
            "买入中枢封顶以 10 点中枢和前 20 日可比均价的低值挂买单。卖出沿用 10 点中枢。高位拉宽则同时拉大买卖档距。",
            "扣息 2% 将卖价下限设为原买价 × 1.02 减持有期间每股已获的现金分红。下限不保证最终获利，未卖出的头寸按收盘价估值。",
            "常规档距的中枢封顶早期只有 3 笔卖出且全部在 2020 年。盘中比较表最后一列为净损益减股息的算术拆分，未重新模拟无股息账户。",
            "窄档 0.35% 取 1 分、半个 ATR 和当日中枢的 0.35% 三者最大值。此方案在看过窄档回测后追加了 100 次随机成交检验。",
            "两段行情都已用于探索，没有独立样本外检验。随机分布只反映这段行情的成交差异。5 分钟复核不能还原逐笔排队。",
        ],
        27,
    ):
        banner(ws, i, note, 9, "345975", 10)


def charts(wb, ws, folders, plans, stages, val):
    ws.sheet_view.showGridLines = False
    banner(ws, 1, "穿价回放   /   按日净值，从 1 开始，两个窗口独立起算", 15)
    keys = (*PICKS, "hold")
    for w, anchor in zip(WINDOWS, ("A3", "A25"), strict=True):
        traces = [
            read(folders[w, stages[k]] / f"{k}_30_through_1000000_0/intraday/daily.csv")
            for k in keys
        ]
        data = [["起点"] + [1] * len(keys)]
        for day in zip(*traces, strict=True):
            check(len(set(x["day"] for x in day)) == 1, "calendar")
            data.append([day[0]["day"]] + [float(x["nav"]) / 1e6 for x in day])
        for p, nav in zip(keys, data[-1][1:], strict=True):
            check(abs(nav - 1 - val(w, p)) < 1e-9, p)
        src = sheet(
            wb,
            WINDOWS[w] + "净值",
            ["日期"] + [plans[k]["label"] for k in keys],
            [17] + [42] * len(keys),
            data,
            dict.fromkeys(range(2, 7), "0.0000"),
        )
        plot = LineChart()
        plot.title = WINDOWS[w] + "   /   30 分钟穿价"
        plot.height, plot.width = 10, 26
        plot.legend.position = "b"
        plot.x_axis.tickLblSkip = 100
        plot.y_axis.numFmt = "0.00"
        plot.add_data(
            Reference(src, min_col=2, max_col=6, min_row=1, max_row=len(data) + 1),
            titles_from_data=True,
        )
        plot.set_categories(Reference(src, min_col=1, min_row=2, max_row=len(data) + 1))
        for s, color in zip(
            plot.series, ("B65325", "345B9D", "9469B8", TEAL, "949DA6"), strict=True
        ):
            s.smooth = False
            s.graphicalProperties.line.solidFill = color
            s.graphicalProperties.line.width = 21000
        ws.add_chart(plot, anchor)


def main():
    ap = argparse.ArgumentParser()
    for k in ("root", "out", "pins", "base"):
        ap.add_argument("--" + k, required=True, type=Path)
    a = ap.parse_args()
    check(
        a.root.resolve().parent
        == a.base.resolve()
        == Path("results/cn_rollsix").resolve()
        and a.out == Path("/mnt/data/cn_rollsix") / a.root.name,
        "isolated export",
    )
    folders, plans, stages, paths, stats, mixed, annual, splits = collect(a)
    order, checks, get, val, combo = panel(plans, stats, splits)
    dist = distributions(mixed)
    folder = a.root / "report"
    folder.mkdir()
    dest = folder / "ABC_Adaptive.xlsx"
    wb = Workbook()
    overview(wb.active, plans, order, checks, val, combo, dist)
    ws = wb.create_sheet("净值曲线")
    details(
        wb, plans, order, checks, get, val, combo, stats, mixed, annual, dist, stages
    )
    charts(wb, ws, folders, plans, stages, val)
    wb.save(dest)
    test = load_workbook(dest)
    check(
        len(test["净值曲线"]._charts) == 2
        and test["随机成交明细"].max_row == 2401
        and test["盘中比较"].max_row == 99
        and test["次日竞价"].max_row == 295
        and test["逐年收益"].max_row == 4411,
        "missing workbook data",
    )
    for i, (p, w) in enumerate(product(PICKS, WINDOWS), 6):
        check(abs(test.active.cell(i, 3).value - val(w, p)) < 1e-10, p)
        check(abs(test.active.cell(i, 7).value - dist[w, p, "intraday"][1]) < 1e-10, p)
    test.close()
    paths[dest.name] = dest
    paths["inputs.json"] = a.pins
    for name in (
        "README.md",
        "adaptive_plan.md",
        "adaptive_pins.json",
        "publish_adaptive.sh",
        "experiments/adaptive_report.py",
    ):
        paths[name] = a.root / "source" / name
    arch = folder / "ABC_Adaptive.zip"
    with ZipFile(arch, "x", compression=ZIP_DEFLATED, compresslevel=4) as z:
        for k, p in sorted(paths.items()):
            z.write(p, k)
        z.writestr(
            "SHA256SUMS",
            "".join(f"{digest(p)}  {k}\n" for k, p in sorted(paths.items())),
        )
    with ZipFile(arch) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            h, k = line.split("  ", 1)
            check(sha256(z.read(k)).hexdigest() == h, k)
    print(len(paths), "files checked")
    a.out.mkdir(parents=True, exist_ok=False)
    for p in (dest, arch):
        target = a.out / p.name
        copyfile(p, target)
        check(digest(p) == digest(target), target)
        print(target, digest(target))


if __name__ == "__main__":
    main()
