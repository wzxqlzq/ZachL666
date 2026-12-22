"""Positive T study. Reconcile manifests and publish new offline files only."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.styles import Font, PatternFill
from studies.manage import digest
from ..validation.audit import check
from .export import (
    paint,
    banner,
    sheet,
    CASH,
    PCT,
    NUM,
    NAVY,
    TEAL,
    LIGHT,
    INK,
    METHODS,
)
from .positive_analysis import (
    analyze,
    POLICIES,
    MAIN,
    PANELS,
    SUB,
    YEARS,
    PUBLIC,
    SCENES,
    NAMES,
)
from .decade_replay import root_hash

Q = "#,##0;[Red]-#,##0;0"
ACTIVE = [k for k, v in POLICIES.items() if v.active]
SAMPLE = SUB + ["pre", "post", "post24", "early"]


def book(file, stats, annual, cycles, flags):
    wb = Workbook()
    ws = wb.active
    ws.title = "正 T 研究"
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 85
    ws.freeze_panes = "B5"
    for j, width in enumerate([30, 15, 16, 15, 15, 15, 17, 16, 15, 15], 1):
        ws.column_dimensions[get_column_letter(j)].width = width

    def get(k, w="all", s="through", h="intraday"):
        return stats[w, k, s, h]

    def block(n, headers, lines, fmt):
        for j, title in enumerate(headers, 1):
            paint(ws.cell(n, j, title), NAVY)
        for i, row in enumerate(lines, n + 1):
            for j, v in enumerate(row, 1):
                c = ws.cell(i, j, v)
                if i % 2:
                    c.fill = PatternFill("solid", fgColor=LIGHT)
                c.number_format = fmt.get(j, "General")
                c.font = Font(name="Microsoft YaHei", size=10, color=INK, bold=j == 1)
        for i in range(n, n + len(lines) + 1):
            ws.row_dimensions[i].height = 21

    banner(
        ws,
        1,
        "农业银行    601288.SH    /    先买后卖，做完一轮留下 100 股",
        10,
        NAVY,
        15,
    )
    banner(
        ws,
        2,
        "100 万元   ·   2017.01.03 — 2026.12.16   ·   30 分钟信号   ·   穿价一分   ·   旧股可卖   ·   估计交易税费   ·   零滑点   ·   税前股息",
        10,
        TEAL,
        10,
    )
    banner(
        ws,
        3,
        "01    核心结果。正 T 目标为反弹 1% 且收回本金，未完成的加仓单独列出。复投基准按股息到账日买入。",
        10,
    )
    keys = MAIN + ["idlepulse"]
    fields = (
        "sells kept open_qty final_shares equiv vs_idle vs_drip total drawdown".split()
    )
    block(
        4,
        [
            "方案",
            "完成次数",
            "完成后留股",
            "未完加仓",
            "期末实持",
            "折算股数",
            "比不做 T 多股",
            "比复投多股",
            "累计收益",
            "最大回撤",
        ],
        [[NAMES[k]] + [get(k)[x] for x in fields] for k in keys],
        {j: Q if j <= 8 else PCT for j in range(2, 11)},
    )
    banner(
        ws,
        14,
        "02    独立重启。每段 100 万空仓开始。前四行不重叠。下表显示折算总股数，末列为未做 T 的上轮低吸补买参照。",
        10,
        TEAL,
    )
    block(
        15,
        [
            "区间",
            "直接复投",
            "留 5%",
            "留 10%",
            "留 15%",
            "首笔股息",
            "固定 1 万股",
            "每次股息",
            "延后 5 日买",
            "低吸补买",
        ],
        [
            [PANELS[w]]
            + [get(k, w)["equiv"] for k in keys]
            + [get("drip", w)["sweep5"]]
            for w in SAMPLE
        ],
        {j: Q for j in range(2, 11)},
    )
    banner(
        ws,
        25,
        "03    资金占用。若买入后未能反弹，继续持有到满足卖价。最长等待纳入期末未完回合。余款仅指已完成回合收回本金后的额外现金。",
        10,
        TEAL,
    )
    fields = "sameday longest locked open_pnl surplus fees dividend cash end".split()
    block(
        26,
        [
            "方案",
            "当日完成",
            "最长交易日",
            "收盘等待天数",
            "未完损益",
            "累计余款",
            "总费用",
            "股息 / 元",
            "现金 / 元",
            "权益 / 元",
        ],
        [[NAMES[k]] + [get(k)[x] for x in fields] for k in keys],
        {j: CASH for j in range(5, 11)},
    )
    banner(
        ws,
        36,
        "04    区分资金与交易效果。第一组对照保留同样预算但不交易，第二组对照把可用资金和股息直接投入。",
        10,
        TEAL,
    )
    a = []
    for k in MAIN[1:]:
        row = get(k)
        a.append(
            [
                NAMES[k],
                row["idle_equiv"],
                row["equiv"],
                row["vs_idle"],
                row["vs_idle_nav"],
                row["base_equiv"],
                row["vs_drip"],
                row["vs_nav"],
                flags[k]["wins"],
                "是" if flags[k]["passed"] else "否",
            ]
        )
    block(
        37,
        [
            "方案",
            "不做 T",
            "做 T",
            "股数增减",
            "权益差 / 元",
            "直接复投",
            "相对复投股数",
            "权益差 / 元",
            "四段胜出数",
            "三组达标",
        ],
        a,
        {2: Q, 3: Q, 4: Q, 5: CASH, 6: Q, 7: Q, 8: CASH},
    )
    for i, msg in enumerate(
        [
            "折算股数为实际股数加现金按收盘价扣估计买费能买的整手数。没有模拟期末买卖。未完成加仓仍有价格风险，未计入留股。",
            "首笔股息组只用第一次分红滚动周转。每次股息组最多等 5 个交易日买入，最多做一轮，回款次日复投。该组不交易对照为等 5 日再买。",
            "三组达标要求全期、2017–22 与 2023 年起重启的折算股数与净权益均严格超过直接复投。所有账户都是已见样本探索。",
        ],
        45,
    ):
        banner(ws, i, msg, 10, NAVY if i % 2 else TEAL, 10)
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1

    a = []
    for k in NAMES:
        row = get(k)
        a.append(
            [NAMES[k]]
            + [
                row[f]
                for f in "initial div_buys kept open_qty final_shares cash extra equiv vs_drip vs_idle end total drawdown sharpe fees exposure".split()
            ]
            + [flags[k]["wins"], "是" if flags[k]["passed"] else "否"]
        )
    sheet(
        wb,
        "全期持股",
        [
            "策略",
            "首次建仓",
            "后续复投",
            "完成留股",
            "未完加仓",
            "实持",
            "现金",
            "现金可买",
            "折算",
            "比复投多股",
            "比不做 T 多股",
            "总资产",
            "总收益",
            "最大回撤",
            "净夏普",
            "税费",
            "仓位",
            "胜出段数",
            "三组达标",
        ],
        [32] + [16] * 18,
        a,
        {
            j: PCT
            if j in (13, 14, 17)
            else CASH
            if j in (7, 12, 16)
            else NUM
            if j == 15
            else Q
            for j in range(2, 18)
        },
    )
    a = []
    for w in PANELS:
        for k in NAMES:
            row = get(k, w)
            a.append(
                [PANELS[w], NAMES[k]]
                + [
                    row[f]
                    for f in "final_shares equiv base_equiv vs_drip idle_equiv vs_idle vs_nav vs_idle_nav total base_return drawdown kept open_qty open_pnl longest sweep sweep5".split()
                ]
            )
    sheet(
        wb,
        "各段重启",
        [
            "窗口",
            "策略",
            "实持",
            "折算",
            "复投折算",
            "比复投多股",
            "不做 T 折算",
            "比不做 T 多股",
            "比复投多赚",
            "比不做 T 多赚",
            "收益",
            "复投收益",
            "回撤",
            "留股",
            "待卖回合加仓",
            "未完损益",
            "最长天数",
            "上轮补买",
            "上轮低吸补买",
        ],
        [19, 32] + [16] * 17,
        a,
        {
            j: PCT if j in (11, 12, 13) else CASH if j in (9, 10, 16) else Q
            for j in range(3, 20)
        },
    )
    a = []
    for (k, p), r in annual.items():
        a.append(
            [NAMES[k], PANELS.get(p, p)]
            + [
                r[f]
                for f in "first last kept open_qty held equiv baseline gap change cash dividend total base_return".split()
            ]
        )
    sheet(
        wb,
        "跨年账户",
        [
            "策略",
            "期间",
            "起始",
            "截至",
            "本段留股",
            "期末未完",
            "实持",
            "折算",
            "复投折算",
            "期末折算差",
            "差额变化",
            "现金",
            "本段股息",
            "段收益",
            "复投段收益",
        ],
        [32, 19] + [16] * 13,
        a,
        {j: PCT if j > 13 else CASH if j > 11 else Q for j in range(5, 16)},
    )
    a = []
    for k in ACTIVE:
        r = get(k)
        a.append(
            [NAMES[k]]
            + [
                r[f]
                for f in "seed pot buys sells sameday longest locked surplus open_days open_qty open_cash open_div open_pnl".split()
            ]
        )
    sheet(
        wb,
        "资金占用",
        [
            "策略",
            "累计周转注入",
            "周转现金",
            "总买单",
            "完成次数",
            "当日完成",
            "最长等待日",
            "收盘待卖天数",
            "回合余款",
            "期末已等日",
            "未完加仓数",
            "未完成本",
            "未完股息",
            "未完损益",
        ],
        [32] + [17] * 13,
        a,
        {j: CASH if j in (2, 3, 9, 12, 13, 14) else Q for j in range(2, 15)},
    )
    a = []
    for q in cycles:
        a.append(
            [
                NAMES[q["design"]],
                q["bar"],
                q["exit_bar"],
                int(q["duration"]),
                int(q["n"]),
                float(q["entry"]),
                int(q["sold"]),
                float(q["exit"]),
                int(q["n"]) - int(q["sold"]),
                float(q["cost"]),
                float(q["received"]),
                float(q["net"]),
                float(q["surplus"]),
            ]
        )
    sheet(
        wb,
        "完整回合",
        [
            "策略",
            "买入所属区间末",
            "卖出所属区间末",
            "交易日间隔",
            "买入数",
            "买入价",
            "卖出旧股",
            "卖价",
            "留下",
            "扣费买入额",
            "加仓股息",
            "扣费卖出额",
            "现金余款",
        ],
        [32, 25, 25] + [16] * 10,
        a,
        {j: Q if j in (5, 7, 9) else CASH for j in range(5, 14)},
    )
    a = []
    for k in NAMES:
        for s in PUBLIC:
            r = get(k, s=s)
            a.append(
                [NAMES[k], SCENES[s]]
                + [
                    r[f]
                    for f in "final_shares equiv vs_drip vs_idle total drawdown sells kept open_qty fees".split()
                ]
            )
    sheet(
        wb,
        "成交敏感性",
        [
            "方案",
            "成交要求",
            "期末实持",
            "折算",
            "比复投多股",
            "比不做 T 多股",
            "收益",
            "回撤",
            "回合",
            "留股",
            "未完加仓",
            "税费",
        ],
        [32, 18] + [16] * 10,
        a,
        {j: PCT if j in (7, 8) else CASH if j == 12 else Q for j in range(3, 13)},
    )
    a = []
    for (w, k, s, h), r in stats.items():
        if h != "auction":
            continue
        g = get(k, w, s, "guard02")
        a.append(
            [PANELS[w], NAMES[k], SCENES[s]]
            + [
                t[f]
                for t in (r, g)
                for f in (
                    "equiv",
                    "vs_drip",
                    "total",
                    "drawdown",
                    "sharpe",
                    "rank",
                    "unfilled",
                    "partial",
                    "guard_rejected",
                )
            ]
            + [
                min(r["sharpe"], g["sharpe"]),
                min(r["drawdown"], g["drawdown"]),
                g["total"] - r["total"],
                "是" if min(r["drawdown"], g["drawdown"]) >= -0.30 else "否",
            ]
        )
    sheet(
        wb,
        "双竞价",
        ["区间", "策略", "盘中信号"]
        + [
            h + t
            for h in ("基础", "上浮2%")
            for t in (
                "折算",
                "比复投多股",
                "收益",
                "回撤",
                "夏普",
                "排名",
                "未成交",
                "部分成交",
                "超限价",
            )
        ]
        + ["较低夏普", "较深回撤", "收益差", "双边通过"],
        [20, 32, 18] + [17] * 22,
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
        "口径",
        ["主题", "规则"],
        [24, 129],
        [
            [
                "行情与成本",
                "abc_decade_v1 未复权行情，PIT 20261216 估值及分红。佣金万 0.84 每单至少 5 元，历史过户费、卖出印花税，零滑点。",
            ],
            [
                "周转金",
                "5%、10%、15% 指初始本金中独立留出的现金。先扣周转预算，再按 10 点价格上浮 2% 的限价预留买入资金，实际剩余现金可能更多。",
            ],
            [
                "入场",
                "10 点以首根高低中点减一档挂买单，至少低于 10 点价 1 分。步长为 1 分、半个 ATR(84) 和中点 0.35% 三者最大，13:30 撤余买单。",
            ],
            [
                "出场",
                "买入所在 30 分钟结束后挂卖单，按 n−100 卖旧股，14:30 撤余卖单。次日继续。反弹目标与扣费回本价取高，已收的加仓股息冲减成本。",
            ],
            [
                "回合现金",
                "卖出净额加本轮加仓股息减买入成本。另有 100 股计入实持。最新未完亏盈为未完加仓市值加对应股息减本轮成本。",
            ],
            [
                "复投对照",
                "直接复投资金按股息到账日买入，剩余现金下次复投。另列 059 的次日补买及低吸 5 日后补买。分红组有两种周转方式，见首页说明。",
            ],
            [
                "周期",
                "跨年账户从 2017 年一直持有。分段重启一律空仓开始，分别预热。最长等待为成交日之间交易日数，含未完成回合截至期末的等待天数。",
            ],
            [
                "敏感性",
                "穿价一分后按限价或更优开价成交。5 分钟只核验路径。各半分账为触价、穿价独立各 50 万，余款独立取整，净值逐日合并。",
            ],
            [
                "竞价",
                "按日末进出次日开盘执行，日内完成回合不产生指令。竞价实际卖出价不保证收回本金。买入限价分别取涨停价、参考价上浮 2% 与涨停价较低者。",
            ],
            [
                "排名",
                "两版各自按回撤不超过 30% 后净夏普排序，仅主动方案参与。双边通过表示两侧最大回撤均不超过 30%。",
            ],
            [
                "边界",
                "股息为税前，未模拟排队、冲击与个税。早期部分分时与日线收盘最多差 3 分。全部为已见样本，无独立前向结果。",
            ],
        ],
    )
    wb.save(file)
    test = load_workbook(file, read_only=True)
    check(
        len(test.sheetnames) == 9
        and test["完整回合"].max_row == len(cycles) + 1
        and test["双竞价"].max_row == 1 + len(stats) // 3,
        "sheets",
    )
    check(
        test.active["F5"].value == get("drip")["equiv"]
        and test.active["G7"].value == get("one10")["vs_idle"],
        "dashboard",
    )
    test.close()


def webpage(path, src, stats, annual, series):
    fields = "equiv final_shares vs_drip vs_idle vs_nav total drawdown idle_equiv base_equiv sells kept sameday longest locked cash open_qty open_pnl open_days initial div_buys extra end fees sweep5".split()
    data = {
        "|".join(key): [round(float(v[t]), 7) for t in fields]
        for key, v in stats.items()
        if key[2] in PUBLIC
    }
    monthly = {}
    for k, seq in series.items():
        m = {}
        for x in seq:
            m[x["day"][:7]] = [x["day"], x["equiv"], x["kept"], x["open_qty"]]
        monthly[k] = list(m.values())
    payload = dict(
        fields=fields,
        data=data,
        names=NAMES,
        public={s: SCENES[s] for s in PUBLIC},
        method=METHODS,
        panels=PANELS,
        years=YEARS,
        windows=SAMPLE,
        monthly=monthly,
        annual={
            "|".join(key): [
                r[t]
                for t in (
                    "kept",
                    "open_qty",
                    "held",
                    "equiv",
                    "gap",
                    "change",
                    "total",
                    "base_return",
                )
            ]
            for key, r in annual.items()
            if key[1] in YEARS
        },
    )
    template = (src / "experiments" / "positive.html").read_text()
    with path.open("x") as f:
        f.write(
            template.replace(
                "__JSON__",
                json.dumps(
                    payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
                ),
            )
        )


def publish(a):
    check(
        a.root.parent.resolve() == a.base.resolve()
        and a.out.name == a.root.name
        and a.out.parent == Path("/mnt/data/cn_rollsix"),
        "export",
    )
    src = a.root / "source"
    out = a.root / "report"
    out.mkdir()
    stats, annual, cycles, series, flags, count = analyze(a, out)
    xlsx = out / "ABC_PositiveT.xlsx"
    page = out / "ABC_PositiveT.html"
    book(xlsx, stats, annual, cycles, flags)
    webpage(page, src, stats, annual, series)
    subprocess.run(
        ["node", str(src / "validation" / "positive_view.js"), str(page)], check=True
    )
    archive = out / "ABC_PositiveT.zip"
    files = {}
    for root in [
        a.base / n for n in json.loads((src / "positive_pins.json").read_bytes())
    ] + [a.root]:
        for f in sorted(root.rglob("*")):
            rel = f.relative_to(root)
            if (
                f.is_file()
                and rel.parts[0] not in ("tmp", "lab", "export.log")
                and f != archive
            ):
                files[root.name + "/" + str(rel)] = f
    with ZipFile(archive, "x", compression=ZIP_DEFLATED, compresslevel=4) as z:
        for k, f in files.items():
            z.write(f, k)
    with ZipFile(archive) as z:
        check(
            set(z.namelist()) == set(files)
            and all(
                sha256(z.read(k)).hexdigest() == digest(f) for k, f in files.items()
            ),
            "files",
        )
    a.out.mkdir()
    print(
        count,
        "accounts",
        len(cycles),
        "full interval trades",
        len(files),
        "archived and verified",
    )
    for f in (xlsx, page, archive):
        dest = a.out / f.name
        with dest.open("xb") as stream:
            stream.write(f.read_bytes())
        check(digest(dest) == digest(f), "delivery")
        print(dest.name, digest(f))
    root_hash(a.root)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for k in ("base", "root", "out"):
        p.add_argument("--" + k, type=Path, required=True)
    publish(p.parse_args())
