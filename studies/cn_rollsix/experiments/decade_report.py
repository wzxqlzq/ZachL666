"""Verify pinned vn.py runs, reconcile paired replays and publish the results."""

from pathlib import Path
from itertools import product
import argparse
import json
import hashlib
from zipfile import ZipFile, ZIP_DEFLATED
from shutil import copyfile
from datetime import date
import numpy as np
from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.chart import LineChart, Reference
from studies.manage import digest, verify
from .export import (
    read,
    paint,
    banner,
    sheet,
    TEAL,
    NAVY,
    INK,
    LIGHT,
    PCT,
    CASH,
    NUM,
    METHODS,
)

WINDOWS = {
    "all": "2017–2026 连续",
    "old": "2017–19 新增",
    "early": "2020.03–22",
    "recent": "2023–25",
    "new": "2026 新增",
}
CASES = {
    "through": "穿价一分",
    "fine": "穿价 · 5 分钟",
    "touch": "触价",
    "daily_close": "末根收盘复核",
    "half_t": "50 万触价",
    "half_x": "50 万穿价",
}
BASE = "small_adj"
PRIMARY = (BASE, "deep", "shallow")
ONGOING = PRIMARY + ("hold", "passive20")
AGE = ("cost", "release", "blend")
ALL = ONGOING + AGE


def check(cond, why):
    if not cond:
        raise ValueError(why)


def values(r, cols):
    return [float(r[x]) if r[x] else None for x in cols.split()]


def combine(a):
    paths = {}
    pins = json.loads(a.pins.read_text())
    refs = verify("cn_rollsix")
    accounts, yearly, splits, mixed, locations = {}, {}, {}, {}, {}
    total = 0
    for label, (n, signature) in pins.items():
        root = a.base / n
        mf = root / "SHA256SUMS"
        check(
            digest(mf) == signature
            and json.loads((root / "run.json").read_text())["references"] == refs,
            n,
        )
        paths[n + "/SHA256SUMS"] = mf
        for line in mf.read_text().splitlines():
            h, rel = line.split("  ", 1)
            p = root / rel
            check(not p.is_symlink() and digest(p) == h, str(p))
            paths[n + "/" + rel] = p
        if label == "secondary":
            check(
                json.loads((root / "selection.json").read_text())["design"]
                == "shallow",
                n,
            )
            continue
        stats = read(root / "summary.csv")
        checks = read(root / "checks.csv")
        plan = json.loads((root / "plan.json").read_text())
        if label == "screen":
            settings = plan["settings"]
            ordering = read(root / "ranking.csv")
            check(ordering[0]["design"] == "deep", "locked rank")
            check(sum(r["regression"] == "True" for r in checks) == 12, "prior results")
        if label == "blend":
            settings.update(plan["settings"])
        count = {"blend": 15, "screen": 228, "validate": 186, "mix": 300, "age": 30}[
            plan["task"]
        ]
        check(
            len(stats) == len(checks) == count
            and all(
                float(x["min_cash"]) >= 0 and float(x["max_nav_error"]) < 1e-4
                for x in checks
            ),
            n,
        )
        check(len(read(root / "paired.csv")) * 3 == count, n)
        total += count
        if label != "screen":
            check(
                digest(root / "quality.csv")
                == "b834a25798c5efd689c514c67a92ec7741377c25256cd6399b240239aaa3addf",
                n,
            )
        for r in stats:
            key = tuple(r[f] for f in ("window", "design", "scenario", "method"))
            w, k, s, h = key
            check(
                abs(float(r["end"]) - int(r["capital"]) * (1 + float(r["total"])))
                < 0.0001
                and float(r["slippage"]) == 0,
                key,
            )
            if r["rep"] != "0":
                mixed[k, h, int(r["rep"])] = r
                continue
            if key in accounts:
                check(
                    accounts[key]["end"] == r["end"]
                    and digest(locations[key] / "daily.csv")
                    == digest(root / w / k / s / h / "daily.csv"),
                    key,
                )
                continue
            accounts[key] = r
            locations[key] = root / w / k / s / h
        if plan["task"] != "mix":
            for y in read(root / "annual.csv"):
                key = tuple(
                    y[x] for x in ("window", "design", "scenario", "method", "period")
                )
                yearly[key] = y
            if (root / "splits.csv").exists():
                for row in read(root / "splits.csv"):
                    splits[row["window"], row["design"], row["method"]] = row
        print(n, label, count)
    check(set(mixed) == set(product(PRIMARY, METHODS, range(1, 101))), "MC panel")
    check(len(splits) == 54, "splits")
    check(len(accounts) == 228 + 3 * (18 * 5 + 3), "panels")
    for (w, k, h), r in splits.items():
        check(
            abs(
                float(r["end"])
                - sum(float(accounts[w, k, s, h]["end"]) for s in ("half_x", "half_t"))
            )
            < 0.0001,
            "split",
        )
    print("audited incl repeated checks", total)
    return paths, settings, ordering, accounts, yearly, splits, mixed, locations


def distribution(mixed, k, h):
    rows = [mixed[k, h, i] for i in range(1, 101)]
    x = np.array([float(r["total"]) for r in rows])
    dd = np.array([float(r["drawdown"]) for r in rows])
    share = (
        sum(int(r["strict_count"]) for r in rows)
        / sum(int(r["submitted"]) for r in rows)
        if h == "intraday"
        else None
    )
    return [
        float(v) if v is not None else None
        for v in (
            x.mean(),
            np.median(x),
            *np.quantile(x, [0.1, 0.9]),
            x.min(),
            x.max(),
            np.median(dd),
            dd.min(),
            (x > 0).mean(),
            share,
        )
    ]


def risk(folder, record):
    rows = read(folder / "daily.csv")
    d = [row["day"] for row in rows]
    a = np.array([float(r["nav"]) for r in rows])
    curve = np.r_[1000000, a]
    dd = curve / np.maximum.accumulate(curve) - 1
    trough = int(dd.argmin())
    peak = int(curve[: trough + 1].argmax())
    dates = [d[0]] + d
    rec = next(
        (dates[i] for i in range(trough + 1, len(curve)) if curve[i] >= curve[peak]),
        "未恢复",
    )
    check(
        abs(float(record["drawdown"]) - dd[trough]) < 1e-8
        and abs(float(record["end"]) - a[-1]) < 0.0001,
        "NAV",
    )
    trades = read(folder / "fills.csv")
    closed = read(folder / "closed.csv")
    lots = {}
    for f in trades:
        if f["side"] == "BUY":
            lots[f["leg"]] = f["day"]
        else:
            lots.pop(f["leg"])
    lengths = [
        (d.index(r["sell_day"]) - d.index(r["buy_day"]), r["buy_day"], r["sell_day"])
        for r in closed
    ]
    lengths.extend((len(d) - 1 - d.index(dt), dt, "期末未卖") for dt in lots.values())
    longest = max(lengths, default=(0, "无", "无"))
    cagr = (a[-1] / 1e6) ** (
        365.2425 / (date.fromisoformat(d[-1]) - date.fromisoformat(d[0])).days
    ) - 1
    calendar = np.array([float(x) for x in a])
    lowest = float((calendar[252:] / calendar[:-252] - 1).min())
    return [float(cagr), dates[peak], dates[trough], rec, *longest, lowest], d, a


def summarize(accounts, locations, mixed, splits):
    risk_table, curves, mc = {}, {}, {}
    for k in ALL:
        for s in ("through", "fine", "touch"):
            key = ("all", k, s, "intraday")
            r = accounts[key]
            ri, d, a = risk(locations[key], r)
            risk_table[k, s] = ri
            curves[k, s] = a
            if s == "through":
                print(
                    "strict",
                    k,
                    *values(
                        r, "total drawdown sharpe exposure sells fees dividend open_net"
                    ),
                    ri,
                )
        half = [
            read(locations["all", k, s, "intraday"] / "daily.csv")
            for s in ("half_t", "half_x")
        ]
        nav = np.array(
            [float(x["nav"]) + float(y["nav"]) for x, y in zip(*half, strict=True)]
        )
        check(
            abs(nav[-1] - float(splits["all", k, "intraday"]["end"])) < 0.0001,
            "split curve",
        )
        curves[k, "split"] = nav
    for k, h in product(PRIMARY, METHODS):
        mc[k, h] = distribution(mixed, k, h)
        if h == "intraday":
            print("random", k, mc[k, h])
    return risk_table, curves, mc, d


def headline(ws, names, accounts, splits, rt, mc):
    ws.title = "近十年回测"
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 85
    ws.sheet_properties.tabColor = TEAL
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = ws.page_setup.fitToHeight = 1
    for col, width in enumerate([26, 16, 15, 16, 14, 16, 15, 16, 17], 1):
        ws.column_dimensions[get_column_letter(col)].width = width

    def heading(i, titles):
        for j, t in enumerate(titles, 1):
            paint(ws.cell(i, j, t), NAVY)
        ws.row_dimensions[i].height = 26

    def row(i, data, formats):
        for j, x in enumerate(data, 1):
            cell = ws.cell(i, j, x)
            cell.font = Font(name="Microsoft YaHei", size=10, color=INK, bold=j <= 2)
            cell.fill = PatternFill(
                "solid",
                fgColor="DAF3EC" if j == 2 else LIGHT if i % 2 == 0 else "FFFFFF",
            )
            cell.alignment = Alignment(
                horizontal="left" if j == 1 else "right", indent=1, vertical="center"
            )
            cell.number_format = formats.get(j, "General")
        ws.row_dimensions[i].height = 23

    banner(
        ws, 1, "农业银行   601288.SH     /     阶梯交易 · 连续持仓近十年", 9, size=15
    )
    banner(
        ws,
        2,
        "2017.01.03 — 2026.12.16      |      2,417 个交易日      |      30 分钟信号      |      100 万起步      |      T+1      |      估算账户税费、税前股息、零滑点",
        9,
        TEAL,
        10,
    )
    banner(
        ws,
        4,
        "01     盘中穿过限价一分钱后成交，按每日收盘净值计算。账户跨年持仓，期末未强平。",
        9,
        "355872",
    )
    heading(
        5,
        [
            "资金与卖出规则",
            "累计收益",
            "年化收益",
            "最大回撤",
            "净夏普",
            "平均仓位",
            "卖出笔数",
            "最长持仓日",
            "期末权益 / 万",
        ],
    )
    for i, k in enumerate((*PRIMARY, *AGE, "passive20", "hold"), 6):
        r = accounts["all", k, "through", "intraday"]
        info = rt[k, "through"]
        row(
            i,
            [names[k], float(r["total"]), info[0]]
            + values(r, "drawdown sharpe exposure sells")
            + [info[4], float(r["end"]) / 10000],
            {2: PCT, 3: PCT, 4: PCT, 5: NUM, 6: PCT, 9: CASH},
        )
    banner(
        ws,
        14,
        "02     成交条件敏感性 · 每格均为从 2017 年开始的连续账户累计净收益",
        9,
        "355872",
    )
    heading(
        15,
        [
            "仓位方案",
            "穿价",
            "穿价 5 分钟",
            "纯触价",
            "各 50 万",
            "随机中位",
            "随机 P10",
            "随机 P90",
            "随机最差",
        ],
    )
    for i, k in enumerate(PRIMARY, 16):
        row(
            i,
            [names[k]]
            + [
                float(accounts["all", k, s, "intraday"]["total"])
                for s in ("through", "fine", "touch")
            ]
            + [float(splits["all", k, "intraday"]["total"]), *mc[k, "intraday"][1:5]],
            dict.fromkeys(range(2, 10), PCT),
        )
    banner(
        ws,
        20,
        "03     四个窗口各自从空仓起步，穿价成交。前后新增两段均未用于比较仓位参数。2026 年截至 12 月 16 日。",
        9,
        "355872",
    )
    heading(
        21,
        [
            "仓位方案",
            "2017–19",
            "最大回撤",
            "2020.03–22",
            "最大回撤",
            "2023–25",
            "最大回撤",
            "2026 年",
            "最大回撤",
        ],
    )
    for i, k in enumerate((*PRIMARY, "hold"), 22):
        row(
            i,
            [names[k]]
            + [
                float(accounts[w, k, "through", "intraday"][p])
                for w, p in product(
                    ("old", "early", "recent", "new"), ("total", "drawdown")
                )
            ],
            dict.fromkeys(range(2, 10), PCT),
        )
    notes = [
        "三档权重由浅到深。上轮等权各三分之一，深档较重为 25% / 35% / 40%，浅档较重为 40% / 35% / 25%。",
        "旧窗口按最低净夏普选择深档较重，按最低收益另选浅档较重。两种满 60 日后的卖价变化是查看连续回测后追加的诊断。",
        "随机回放每张新单等概率采用触价或穿价，100 个种子。各 50 万是两个独立账户合并净值。模拟分布仅反映同段行情的成交差异。",
        "5 分钟只复核成交路径。卖出下限考虑已收现金股息，持有时间按经过的交易日计算。持有对照按同一套初始限价、税费和手数执行。",
        "原始价格用于盘中回放，日线收盘用于估值。折年按实际日历日，净夏普按 252 个交易日。历史回放无法模拟真实排队和市场冲击。",
    ]
    for i, note in enumerate(notes, 27):
        banner(ws, i, note, 9, TEAL if i == 27 else "355872", 10)


def tables(
    wb, labels, designs, order, accounts, years, splits, mixed, rt, mc, locations
):
    def describe(w, k, s):
        return [WINDOWS[w], labels[k], CASES[s]]

    def intro(k):
        if k in AGE:
            return "事后持仓期限诊断"
        if k in ("hold", "passive20"):
            return "持有对照"
        if k == BASE:
            return "上轮基准"
        if k == "deep":
            return "按最低夏普选出"
        if k == "shallow":
            return "按最低收益追加"
        return "仅旧窗口比较"

    sheet(
        wb,
        "筛选与参数",
        [
            "方案",
            "用途",
            "满足条件",
            "最低夏普",
            "最弱收益",
            "最大回撤",
            "最少卖出",
            "中枢日数",
            "比例步长",
            "三档权重 / 浅至深",
            "卖出下限上浮 / 浅至深",
            "扣息",
            "目录代码",
        ],
        [28, 26, 16, 16, 16, 16, 14, 15, 14, 29, 31, 12, 22],
        [
            [
                labels[r["design"]],
                intro(r["design"]),
                "是" if r["eligible"] == "True" else "否",
            ]
            + values(r, "low_sharpe low_ret worst_dd min_sells")
            + [
                p["lookback"],
                p["rate"],
                " / ".join(f"{v:.1%}" for v in p["weights"]) or "持有",
                " / ".join(f"{v:.2%}" for v in p["targets"])
                if p["weights"]
                else "持有",
                "是" if p["adjust"] else "否",
                r["design"],
            ]
            for r in order
            for p in (designs[r["design"]],)
        ],
        {4: NUM, 5: PCT, 6: PCT, 9: PCT},
    )
    qualify = [
        (w, k, s)
        for w in WINDOWS
        for k in designs
        for s in CASES
        if (w, k, s, "intraday") in accounts
    ]
    sheet(
        wb,
        "盘中账户",
        [
            "区间",
            "方案",
            "条件",
            "累计净收益",
            "最大回撤",
            "净夏普",
            "本金",
            "期末权益",
            "买入笔数",
            "卖出笔数",
            "平仓胜率",
            "平均仓位",
            "交易费用",
            "税前分红",
            "已平仓损益",
            "持仓净损益",
            "期末股数",
            "损益减股息",
        ],
        [22, 28, 23, 17, 16, 14, 18, 20, 14, 14, 15, 15, 17, 17, 20, 20, 15, 20],
        [
            describe(w, k, s)
            + values(
                r,
                "total drawdown sharpe capital end buys sells win_rate exposure fees dividend closed_net open_net final_shares",
            )
            + [float(r["end"]) - float(r["capital"]) - float(r["dividend"])]
            for w, k, s in qualify
            for r in [accounts[w, k, s, "intraday"]]
        ],
        {
            4: PCT,
            5: PCT,
            6: NUM,
            7: CASH,
            8: CASH,
            11: PCT,
            12: PCT,
            **dict.fromkeys((13, 14, 15, 16, 18), CASH),
        },
    )
    sheet(
        wb,
        "持仓与回撤",
        [
            "方案",
            "成交条件",
            "收益",
            "最大回撤",
            "年化收益",
            "峰值日期",
            "低谷日期",
            "恢复日期",
            "最长持仓日",
            "买入日期",
            "卖出日期",
            "最差 252 日收益",
        ],
        [28, 23] + [16] * 3 + [18] * 6 + [22],
        [
            [labels[k], CASES[s]]
            + values(accounts["all", k, s, "intraday"], "total drawdown")
            + rt[k, s]
            for k, s in rt
        ],
        {3: PCT, 4: PCT, 5: PCT, 12: PCT},
    )
    sheet(
        wb,
        "逐年表现",
        [
            "方案",
            "执行方式",
            "条件",
            "年份",
            "年初权益",
            "年度净收益",
            "年内回撤",
            "夏普",
            "年末权益",
            "交易日数",
        ],
        [28, 22, 22, 14, 20, 16, 16, 13, 20, 15],
        [
            [labels[k], METHODS[h], CASES[s], int(y)]
            + values(
                years["all", k, s, h, str(y)],
                "start_nav total drawdown sharpe end days",
            )
            for h, s, k, y in product(
                METHODS, ("through", "fine", "touch"), ALL, range(2017, 2027)
            )
        ],
        {5: CASH, 6: PCT, 7: PCT, 8: NUM, 9: CASH},
    )

    def auction_data(w, k, s):
        a, b = [accounts[w, k, s, h] for h in ("auction", "guard02")]
        x, y = [values(r, "total drawdown sharpe unfilled partial") for r in (a, b)]
        # Sort over the whole displayed panel, keeping the original run ranks in CSV.
        ranks = []
        for h in ("auction", "guard02"):
            pool = [
                (float(r["sharpe"]), p)
                for (u, p, v, t), r in accounts.items()
                if (u, v, t) == (w, s, h)
                and p not in ("hold", "passive20")
                and float(r["drawdown"]) >= -0.30
            ]
            names = [p for _, p in sorted(pool, reverse=True)]
            ranks.append(names.index(k) + 1 if k in names else None)
        return (
            describe(w, k, s)
            + x
            + [ranks[0]]
            + y
            + [
                ranks[1],
                int(b["guard_rejected"]),
                min(x[2], y[2]),
                min(x[1], y[1]),
                y[0] - x[0],
                "是" if min(x[1], y[1]) >= -0.3 else "否",
            ]
        )

    sheet(
        wb,
        "次日竞价",
        [
            "区间",
            "方案",
            "信号",
            "基础收益",
            "回撤",
            "净夏普",
            "未成",
            "部分成交",
            "排名",
            "上限 +2% 收益",
            "回撤",
            "净夏普",
            "未成",
            "部分成交",
            "排名",
            "上限拒买",
            "较低夏普",
            "较深回撤",
            "收益差",
            "回撤均≤30%",
        ],
        [22, 28, 23] + [19, 15, 14, 12, 14, 10] * 2 + [14, 15, 16, 16, 18],
        [auction_data(*q) for q in qualify],
        {4: PCT, 5: PCT, 6: NUM, 10: PCT, 11: PCT, 12: NUM, 17: NUM, 18: PCT, 19: PCT},
    )
    sheet(
        wb,
        "各半分账",
        [
            "区间",
            "方案",
            "执行",
            "各半收益",
            "最大回撤",
            "净夏普",
            "合计期末权益",
            "触价账户期末",
            "穿价账户期末",
        ],
        [22, 28, 22, 15, 16, 14, 20, 20, 20],
        [
            [WINDOWS[w], labels[k], METHODS[h]]
            + values(r, "total drawdown sharpe end")
            + [float(accounts[w, k, s, h]["end"]) for s in ("half_t", "half_x")]
            for (w, k, h), r in splits.items()
        ],
        {4: PCT, 5: PCT, 6: NUM, 7: CASH, 8: CASH, 9: CASH},
    )
    sheet(
        wb,
        "随机门槛",
        [
            "方案",
            "执行",
            "平均收益",
            "中位收益",
            "第 10 百分位",
            "第 90 百分位",
            "最低收益",
            "最高收益",
            "中位回撤",
            "最深回撤",
            "盈利占比",
            "穿价委托比例",
        ],
        [28, 22] + [18] * 10,
        [[labels[k], METHODS[h]] + mc[k, h] for h, k in product(METHODS, PRIMARY)],
        dict.fromkeys(range(3, 13), PCT),
    )
    sheet(
        wb,
        "随机明细",
        [
            "方案",
            "执行",
            "序号",
            "种子",
            "净收益",
            "最大回撤",
            "净夏普",
            "卖出数",
            "税费",
            "税前股息",
            "平均仓位",
            "委托笔数",
            "穿价委托",
        ],
        [28, 22, 11, 13] + [16] * 9,
        [
            [labels[k], METHODS[h], i]
            + values(
                mixed[k, h, i],
                "seed total drawdown sharpe sells fees dividend exposure submitted strict_count",
            )
            for h, i, k in product(METHODS, range(1, 101), PRIMARY)
        ],
        {5: PCT, 6: PCT, 7: NUM, 9: CASH, 10: CASH, 11: PCT},
    )
    pairs = []
    for k in (*PRIMARY, *AGE):
        for t in read(locations["all", k, "through", "intraday"] / "closed.csv"):
            pairs.append(
                [labels[k], t["leg"], t["buy_day"], t["sell_day"]]
                + values(t, "entry exit shares dividend entry_fee exit_fee net")
            )
    sheet(
        wb,
        "已平仓明细",
        [
            "方案",
            "档位",
            "买入日期",
            "卖出日期",
            "买价",
            "卖价",
            "股数",
            "股息",
            "买入费用",
            "卖出费用",
            "净损益",
        ],
        [28, 11, 17, 17, 12, 12, 15, 19, 15, 15, 20],
        pairs,
        dict.fromkeys([5, 6, 8, 9, 10, 11], CASH),
    )
    for ws in wb.worksheets[2:]:
        ws.freeze_panes = "C2"
        ws.sheet_view.zoomScale = 85


def charts(wb, ws, labels, dates, curves):
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 85
    banner(ws, 1, "农业银行   /   穿价一分   ·   2017–2026 年连续日末净值和回撤", 16)
    keys = [BASE, "deep", "shallow", "release", "hold"]
    panel = np.array([np.r_[1, curves[k, "through"] / 1e6] for k in keys])
    for i, (name, src) in enumerate(
        [
            ("日净值", panel),
            ("日回撤", panel / np.maximum.accumulate(panel, axis=1) - 1),
        ]
    ):
        data = sheet(
            wb,
            name,
            ["日期"] + [labels[k] for k in keys],
            [18] + [25] * len(keys),
            [[d] + list(row) for d, row in zip(["初始"] + dates, src.T, strict=True)],
            dict.fromkeys(range(2, 7), PCT if i else "0.0000"),
        )
        plot = LineChart()
        plot.title = "日末回撤" if i else "净值   /   从 1 开始"
        plot.height, plot.width = 10, 26
        plot.legend.position = "b"
        plot.y_axis.numFmt = "0%" if i else "0.00"
        plot.x_axis.tickLblSkip = 242
        plot.add_data(
            Reference(data, min_col=2, max_col=6, min_row=1, max_row=data.max_row),
            titles_from_data=True,
        )
        plot.set_categories(Reference(data, min_col=1, min_row=2, max_row=data.max_row))
        for series, colour in zip(
            plot.series, ("2A63A0", "AA7B22", TEAL, "9558AE", "A6AAB2"), strict=True
        ):
            series.smooth = False
            series.graphicalProperties.line.solidFill = colour
            series.graphicalProperties.line.width = 18000
        ws.add_chart(plot, ["A3", "A25"][i])


def main(a):
    check(
        a.root.parent.resolve()
        == a.base.resolve()
        == Path("results/cn_rollsix").resolve()
        and a.out == Path("/mnt/data/cn_rollsix") / a.root.name,
        "paths",
    )
    paths, settings, order, accounts, annual, splits, mixed, locations = combine(a)
    labels = {k: v["title"] for k, v in settings.items()}
    rt, curves, mc, dates = summarize(accounts, locations, mixed, splits)
    folder = a.root / "report"
    folder.mkdir()
    book = folder / "ABC_Decade.xlsx"
    wb = Workbook()
    headline(wb.active, labels, accounts, splits, rt, mc)
    ws = wb.create_sheet("净值与回撤")
    tables(
        wb, labels, settings, order, accounts, annual, splits, mixed, rt, mc, locations
    )
    charts(wb, ws, labels, dates, curves)
    wb.save(book)
    test = load_workbook(book)
    check(
        test["日净值"].max_row == 2419
        and test["随机明细"].max_row == 901
        and len(test["净值与回撤"]._charts) == 2,
        "Excel",
    )
    for i, k in enumerate((*PRIMARY, *AGE, "passive20", "hold"), 6):
        check(
            abs(
                test.active.cell(i, 2).value
                - float(accounts["all", k, "through", "intraday"]["total"])
            )
            < 1e-9,
            "headline",
        )
    test.close()
    paths[book.name] = book
    html = folder / "ABC_Decade.html"
    payload = dict(
        days=dates,
        years=(date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days
        / 365.2425,
        labels={k: labels[k] for k in ALL},
        paths={
            k: {
                s: np.round(curves[k, s], 2).tolist()
                for s in ("through", "fine", "touch", "split")
            }
            for k in ALL
        },
    )
    template = (a.root / "source/experiments/decade.html").read_text()
    with html.open("x") as f:
        f.write(
            template.replace(
                "__CHART_DATA__",
                json.dumps(
                    payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")
                ),
            )
        )
    paths[html.name] = html
    for p in (a.root / "source").rglob("*"):
        if p.is_file():
            paths["study/" + str(p.relative_to(a.root / "source"))] = p
    archive = folder / "ABC_Decade.zip"
    with ZipFile(archive, "x", compression=ZIP_DEFLATED, compresslevel=4) as z:
        for key, p in sorted(paths.items()):
            z.write(p, key)
        z.writestr(
            "SHA256SUMS",
            "".join(f"{digest(p)}  {k}\n" for k, p in sorted(paths.items())),
        )
    with ZipFile(archive) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            h, name = line.split("  ", 1)
            check(hashlib.sha256(z.read(name)).hexdigest() == h, name)
    print(len(paths), "files verified")
    a.out.mkdir(parents=True, exist_ok=False)
    for p in folder.iterdir():
        copyfile(p, a.out / p.name)
        check(digest(p) == digest(a.out / p.name), p)
        print(p.name, digest(p))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for k in ("base", "pins", "root", "out"):
        parser.add_argument("--" + k, type=Path, required=True)
    main(parser.parse_args())
