"""Readable records of the matched drawdown and entry-cap studies."""

from collections import defaultdict
import csv
import json
from pathlib import Path
import shutil
from statistics import median
import sys
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, LineChart, Reference
from studies.manage import digest, verify
from studies.cn_cross.experiments.report import (
    sheet,
    banner,
    LABELS,
    TERMS,
    TEAL,
    GRAY,
    INT,
    FLOAT,
    TEXT,
    PCT,
)

T, P, N = TEXT, PCT, FLOAT
CONDS = {"base": "1% 原始", "cap20": "1% 限20%", "r050": "0.5% 原始"}
CMP = {
    "cap_F10": "10%退出 · 上限影响",
    "cap_Turtle": "海龟 · 上限影响",
    "F10_plain": "无上限 · 退出影响",
    "F10_cap": "有上限 · 退出影响",
    "interaction": "上限与退出交互差",
}


def data(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def nums(r, cols):
    return [float(r[k]) for k in cols.split()]


def table(wb, name, title, desc, labels, rows, widths, formats, freeze="B5"):
    labels = labels.split()
    assert all(len(r) == len(labels) for r in rows)
    return sheet(wb, name, title, desc, labels, rows, widths, formats, freeze)


def chart(ws, title, col1, col2, i, j, names, where, *, bars=False):
    c = BarChart() if bars else LineChart()
    if bars:
        c.type = "col"
        c.grouping = "clustered"
    c.title = title
    c.height, c.width = 9, 22
    c.add_data(
        Reference(ws, min_col=col1, max_col=col2, min_row=i, max_row=j),
        titles_from_data=True,
    )
    c.set_categories(Reference(ws, min_col=names, min_row=i + 1, max_row=j))
    c.x_axis.tickLblPos = "low"
    if not bars:
        c.x_axis.tickLblSkip = 12
        c.y_axis.numFmt = "0%"
        c.y_axis.scaling.max = 0
        c.y_axis.scaling.min = -0.30
    else:
        c.y_axis.numFmt = "0.0"
        c.y_axis.scaling.min = 0
    for line, color in zip(c.series, ["647C97", "008372"], strict=True):
        if bars:
            line.graphicalProperties.solidFill = color
            line.graphicalProperties.line.noFill = True
        else:
            line.graphicalProperties.line.solidFill = color
            line.graphicalProperties.line.width = 24000
            line.smooth = False
    c.legend.position = "b"
    ws.add_chart(c, where)


def make_drawdown(wb, run):
    def get(name):
        return data(run / "tables" / (name + ".csv"))

    risk = get("risk")
    d = {(r["bp"], r["case"], r["period"]): r for r in risk}
    budgets = list(dict.fromkeys(r["bp"] for r in risk))
    periods = ["all", "pre", "post"]
    rows = []
    for p in periods:
        for k in "ABCD":
            r = d["100", k, p]
            rows.append(
                [
                    TERMS[p],
                    LABELS[k],
                    *nums(r, "mdd carried rms tail5 worst20"),
                    r["peak"],
                    r["trough"],
                    r["recovered"],
                ]
            )
    ws = table(
        wb,
        "总览",
        "01   /   最大回撤与短期损失   ·   单笔预算 1%",
        "各段以首日前一收盘为起点。沿用前峰列保留2017年以来的高点。日尾均值取最差5%交易日，20日取连续复合收益。回撤均方根越小越好。",
        "期间 组合 最大回撤 沿用前峰 回撤均方根 日尾均值 最差20日 峰值 谷底 修复日",
        rows,
        [17, 34, 14, 14, 16, 14, 14, 16, 16, 16],
        [T, T] + [P] * 5 + [T] * 3,
        "C5",
    )
    for j, msg in enumerate(
        [
            "两份周名单各配五档风险。全期10%退出有9组最大回撤更深，10组的回撤均方根、最差20日收益和日尾均值均改善。",
            "10个采用10%退出的账户，全期最深回撤均始于2019年4月8日。1%预算下从峰值至谷底共237个交易日。",
            "双向配对表按两侧各自的最深回撤锁定日期。对方列是同一段的收益。重叠窗口与同一市场的多组结果均不可视为独立样本。",
        ],
        18,
    ):
        banner(ws, j, 10, msg, TEAL if j % 2 == 0 else GRAY, 10, 28)
    rows = []
    for p in periods + list(map(str, range(2017, 2027))):
        row = [TERMS.get(p, p)]
        for field in ("mdd", "rms", "tail5", "worst20"):
            gaps = [
                float(d[b, f, p][field]) - float(d[b, t, p][field])
                for b in budgets
                for f, t in ("BA", "DC")
            ]
            row.extend(
                [sum((x < 0 if field == "rms" else x > 0) for x in gaps), median(gaps)]
            )
        rows.append(row)
    table(
        wb,
        "分年方向",
        "02   /   10组比较中，10%退出改善了几组",
        "每项第一列为改善组数，第二列为10%退出减海龟的差值中位数。回撤均方根以负差为改善，其他三项以正差为改善。各年重置高点，2026年截至12月16日。",
        "期间 回撤改善 回撤差 均方根改善 均方根差 日尾改善 日尾差 20日改善 20日差",
        rows,
        [17] + [15] * 8,
        [T] + [INT, P] * 4,
    )
    rows = []
    for r in get("episodes"):
        rows.append(
            [
                float(r["bp"]) / 1e4,
                r["pair"],
                TERMS[r["period"]],
                r["anchor"],
                r["peak"],
                r["trough"],
                *nums(r, "fixed turtle delta timing size"),
                float(r["only_f"]) - float(r["only_t"]),
                *nums(r, "top3_f top3_t initial_f later_f initial_t later_t"),
            ]
        )
    table(
        wb,
        "双向配对",
        "03   /   相同日历区间的收益差与拆解",
        "B−A 为 cap80，D−C 为 R4_long。峰谷取自锚定账户。差额等于共同买入的每元损益差贡献、投入差贡献与独有交易净差之和。前三大按期初收盘市值占比。",
        "单笔风险 配对 期间 锚定 峰值 谷底 10%收益 海龟收益 差额 每元损益差 投入差 独有净差 10%前三大 海龟前三大 10%旧仓 10%新仓 海龟旧仓 海龟新仓",
        rows,
        [13, 12, 17, 10, 16, 16] + [15] * 12,
        [P, T, T, T, T, T] + [P] * 12,
        "E5",
    )
    rows = []
    for r in get("pooled"):
        rows.append(
            [
                float(r["bp"]) / 1e4,
                r["pair"],
                TERMS[r["period"]],
                *map(int, nums(r, "window n better equal lower")),
                int(r["better"]) / int(r["n"]),
                *nums(r, "median average"),
            ]
        )
    table(
        wb,
        "滚动比较",
        "04   /   逐月比较相同窗口的最大回撤",
        "仅纳入完全落在期间内的窗口，月末和样本期末取值。差为10%退出回撤减海龟回撤，正值表示损失收窄。各窗口大量重叠。",
        "预算 配对 期间 窗长 总数 较浅 相同 较深 较浅占比 中位差 平均差",
        rows,
        [13, 12, 17, 12, 12, 12, 12, 12, 15, 15, 15],
        [P, T, T] + [INT] * 5 + [P] * 3,
        "D5",
    )
    details = [
        r
        for r in get("contributions")
        if r["bp"] == "100" and r["period"] in ("all", "post")
    ]
    rows = [
        [
            TERMS[r["period"]],
            r["pair"],
            r["anchor"],
            r["symbol"],
            r["buy"],
            r["f_exit"],
            r["t_exit"],
            *nums(r, "profit_f profit_t delta weight_f weight_t timing size"),
            float(r["only_f"]) - float(r["only_t"]),
        ]
        for r in sorted(
            details, key=lambda r: (r["period"], r["anchor"], -abs(float(r["delta"])))
        )
    ]
    table(
        wb,
        "逐笔归因",
        "05   /   单笔预算1%   ·   按贡献差绝对值排序",
        "锚定及期间对应双向配对表的起止日。每笔贡献以本账户峰日对应的权益为分母。峰值日之前已卖出的交易在该段贡献为零。空白表示无同日买入，open 表示期末仍持有。",
        "期间 配对 锚定 股票 买入 10%卖出 海龟卖出 10%贡献 海龟贡献 差额 10%期初权重 海龟期初权重 每元损益差 投入差 独有净差",
        rows,
        [17, 10, 10, 18, 16, 16, 16] + [16] * 8,
        [T] * 7 + [P] * 8,
        "E5",
    )
    monthly = defaultdict(dict)
    for r in get("drawdowns"):
        if r["period"] == "all" and r["day"] >= "2017":
            m = monthly[r["day"][:7]]
            m[r["case"]] = min(m.get(r["case"], 0), float(r["dd"]))
    rows = [[date, *[row[c] for c in "ABCD"]] for date, row in sorted(monthly.items())]
    ws = table(
        wb,
        "回撤图",
        "06   /   每个月内最深的日回撤",
        "以2017年起的历史峰值计算，1%预算，2026年12月截至16日。各曲线取月内最深日，实际日期可能不同。",
        "月份 A海龟 B回撤10% C海龟 D回撤10%",
        rows,
        [17] + [19] * 4,
        [T] + [P] * 4,
    )
    for a, b, where, title in [(2, 3, "G4", "cap80"), (4, 5, "G23", "R4_long")]:
        chart(ws, title + "   /   月内最深回撤", a, b, 4, len(rows) + 4, 1, where)
    rows = [
        [
            float(r["bp"]) / 1e4,
            LABELS[r["case"]],
            TERMS.get(r["period"], r["period"]),
            r["peak"],
            r["trough"],
            r["recovered"],
            int(r["peak_to_low"]),
            int(r["low_to_recovery"]) if r["low_to_recovery"] else None,
            *nums(r, "mdd carried rms tail5 worst20 total"),
        ]
        for r in risk
    ]
    table(
        wb,
        "全量指标",
        "07   /   20个账户及各自然年",
        "修复日按整个剩余历史查找，可能跨过分段终点。缺失表示期末仍未回到原峰值。时间按交易日计。",
        "风险 组合 期间 峰值 谷底 修复日 至谷底日数 修复日数 最大回撤 沿用前峰 均方根 日尾均值 最差20日 区间收益",
        rows,
        [12, 34, 17, 16, 16, 16, 15, 15] + [14] * 6,
        [P] + [T] * 5 + [INT] * 2 + [P] * 6,
        "D5",
    )


def make_caps(wb, run):
    def get(name):
        return data(run / "metrics" / ("cap_" + name + ".csv"))

    d = {(r["scenario"], r["case"], r["period"]): r for r in get("curves")}
    rows = []
    for p in ("all", "post"):
        for k in "ABCD":
            a, b = [d[tag, k, p] for tag in ("base", "cap20")]
            rows.append(
                [
                    TERMS[p],
                    LABELS[k],
                    float(a["annual"]),
                    float(b["annual"]),
                    float(a["sharpe"]),
                    float(b["sharpe"]),
                    float(a["drawdown"]),
                    float(b["drawdown"]),
                    float(a["avg_largest"]),
                    float(b["avg_largest"]),
                ]
            )
    ws = table(
        wb,
        "总览",
        "01   /   20%单股开仓上限如何影响四种组合",
        "相同名单、退出和1%预算。原始列按2ATR20定量，限制列再以信号日收盘价限制计划市值。成交跳空及持有期权重不受限。第一大为每日最大个股权重的期间平均值。",
        "期间 组合 原始年化 限制年化 原始夏普 限制夏普 原始回撤 限制回撤 原始第一大 限制第一大",
        rows,
        [17, 34, 15, 15, 15, 15, 15, 15, 16, 16],
        [T, T, P, P, N, N, P, P, P, P],
        "C5",
    )
    for i, msg in enumerate(
        [
            "四组在全期和2022年起的年化收益与夏普都下降。20%上限能降低第一大权重，最大回撤的方向仍取决于退出规则和观察期。",
            "全期及后段夏普均大于1、两段月末及期末756日达标率均至少80%、全期最大回撤幅度不超过25%。共12个账户，无一全部达标。",
            "两张图分别显示全期和2022年起的夏普。60日配对分块重抽下，各组上限影响和交互差的95%区间均包含零。",
        ],
        14,
    ):
        banner(ws, i, 10, msg, GRAY if i == 15 else TEAL, 10, 28)
    chart(ws, "全期夏普", 5, 6, 4, 8, 2, "A18", bars=True)
    chart(ws, "2022年起夏普", 5, 6, 4, 12, 2, "A37", bars=True)
    # Keep the header in row 4 while plotting only the four later observations.
    for s in ws._charts[-1].series:
        s.val.numRef.f = s.val.numRef.f.replace("$5:", "$9:")
        s.cat.numRef.f = s.cat.numRef.f.replace("$5:", "$9:")
    rows = []
    capital = []
    for p in ("all", "post"):
        for k in "ABCD":
            for tag in CONDS:
                r = d[tag, k, p]
                common = [TERMS[p], LABELS[k], CONDS[tag]]
                rows.append(
                    [
                        *common,
                        *nums(r, "annual sharpe drawdown vol worst20"),
                        int(r["hits"]),
                        int(r["windows"]),
                        float(r["rate"]),
                        "通过" if r["passes"] == "True" else "未通过",
                        r["peak"],
                        r["trough"],
                    ]
                )
                capital.append(
                    [
                        *common,
                        *nums(r, "usage avg_largest largest"),
                        *map(int, nums(r, "buys partial rejected closed")),
                        float(r["win_rate"]),
                    ]
                )
    table(
        wb,
        "账户表现",
        "02   /   同时比较0.5%无上限",
        "252日年化，零无风险利率。各期承接实际持仓并重算高点。滚动采用月末及区间末完整756个交易日，达标为夏普大于1。门槛列按全期和后段共同判定。",
        "期间 组合 预算及上限 年化 夏普 最大回撤 年化波动 最差20日 达标数 总窗口 达标率 全部门槛 峰日 谷底",
        rows,
        [17, 34, 17, 14, 13, 14, 14, 14, 12, 12, 13, 14, 16, 16],
        [T] * 3 + [P, N, P, P, P, INT, INT, P, T, T, T],
        "D5",
    )
    table(
        wb,
        "资金与成交",
        "03   /   集中度与成交机会",
        "每日第一大以当日最大单股收盘市值占权益计，含空仓日。缩量与拒单均按委托计，同一股票可能多次触发。平仓胜率按卖出日分段。",
        "期间 组合 预算及上限 平均仓位 平均第一大 最高第一大 买入笔数 现金缩量 现金拒单 平仓数 胜率",
        capital,
        [17, 34, 17] + [15] * 8,
        [T] * 3 + [P] * 3 + [INT] * 4 + [P],
        "D5",
    )
    rows = []
    for r in get("paired"):
        rows.append(
            [
                r["pool"],
                TERMS[r["period"]],
                CMP[r["contrast"]],
                int(r["block"]),
                *nums(r, "delta low high"),
                "是" if float(r["low"]) <= 0 <= float(r["high"]) else "否",
            ]
        )
    table(
        wb,
        "夏普差",
        "04   /   上限、退出与交互差",
        "上限影响为限制减原始。退出影响为10%退出减海龟。交互差为有上限的退出影响减无上限的退出影响。5,000次同日循环分块重抽，主块长60个交易日，列出逐项95%区间。",
        "名单 期间 比较 块长 夏普差 下界 上界 包含零",
        rows,
        [16, 17, 28, 12, 14, 14, 14, 14],
        [T, T, T, INT, N, N, N, T],
        "D5",
    )
    rows = [
        [
            LABELS[r["case"]],
            CONDS[r["scenario"]],
            r["start"],
            r["end"],
            *nums(r, "ret top"),
        ]
        for r in sorted(
            get("stress"), key=lambda r: (r["start"], r["case"], r["scenario"])
        )
    ]
    table(
        wb,
        "指定时期",
        "05   /   以005识别的窗口比较区间收益",
        "终点收盘权益除以起点收盘权益再减1。三段固定日期分别来自B、A的全期最大回撤和A的后段最大回撤。各账户的极值日期可能不同。",
        "组合 预算及上限 起始收盘 期末收盘 区间收益 起始第一大",
        rows,
        [34, 18, 17, 17, 17, 18],
        [T, T, T, T, P, P],
    )
    rows = []
    for k in "ABCD":
        for tag in CONDS:
            root = run / "accounts" / tag / k
            signals = {
                (r["symbol"], r["time"]): r
                for r in data(root / "signals.csv")
                if r["side"] == "BUY"
            }
            entries = []
            for r in data(root / "orders.csv"):
                if r["side"] != "BUY" or int(r["filled"] or 0) <= 0:
                    continue
                s = signals[r["symbol"], r["signal_time"]]
                eq = float(s["equity"])
                plan = float(s["price"]) * int(s["requested"]) / eq
                actual = float(r["fill_price"]) * int(r["filled"]) / eq
                entries.append((actual, r["symbol"], r["time"][:10], plan))
            assert len(entries) == int(d[tag, k, "all"]["buys"])
            max_entry, symbol, buy, plan = max(entries)
            rows.append(
                [
                    LABELS[k],
                    CONDS[tag],
                    len(entries),
                    sum(q[0] > 0.2 for q in entries),
                    symbol,
                    buy,
                    plan,
                    max_entry,
                    float(d[tag, k, "all"]["largest"]),
                ]
            )
    table(
        wb,
        "开仓集中度",
        "06   /   计划金额、成交金额与持有市值",
        "展示全期成交金额占比最高的一笔买入及其计划金额，两列分母均为信号日权益。成交价含滑点，不含佣金。最后一列为所有交易日最高单股收盘权重，可能来自另一笔交易。",
        "组合 预算及上限 买入次数 成交超20% 最高成交股 成交日 该笔计划占比 成交占比 最高收盘权重",
        rows,
        [34, 17, 14, 15, 18, 16, 17, 15, 18],
        [T, T, INT, INT, T, T, P, P, P],
        "C5",
    )
    rows = [
        [
            LABELS[r["case"]],
            CONDS[r["scenario"]],
            *map(int, nums(r, "signals cut trades days")),
            float(r["error"]),
        ]
        for r in get("check")
    ]
    table(
        wb,
        "核验",
        "07   /   信号与逐日复核",
        "上限缩量按全部买入信号计，包含未实际成交的订单。逐笔重建权益、市值、现金加应收款及持股数。另有48份账户文件与004逐字节相同，见归档 verified.csv。",
        "组合 预算及上限 买入信号 上限缩量 买入成交 交易日 最大误差元",
        rows,
        [34, 17, 15, 15, 15, 14, 17],
        [T, T] + [INT] * 4 + ["0.00E+00"],
    )


def publish(run, mode):
    assert (
        __debug__
        and run.resolve().parent == Path("results/cn_cross").resolve()
        and run.name.isdecimal()
    )
    assert (
        not run.is_symlink()
        and verify("cn_cross")
        == json.loads((run / "run.json").read_bytes())["references"]
    )
    audit = json.loads((run / "validation.json").read_bytes())
    assert (run / "README.md").is_file()
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.creator = "cn_cross"
    if mode == "drawdown":
        for f, sha in audit["tables"].items():
            assert sha == digest(run / "tables" / f)
        make_drawdown(wb, run)
        assert len(wb.sheetnames) == 7
    else:
        assert mode == "caps" and audit["identical"] == 48
        make_caps(wb, run)
        assert len(wb.sheetnames) == 7
    book = run / ("CSI300_" + mode + ".xlsx")
    package = book.with_suffix(".zip")
    assert not book.exists() and not package.exists()
    wb.save(book)
    check = load_workbook(book)
    assert (
        check.sheetnames == wb.sheetnames and sum(len(ws._charts) for ws in check) == 2
    )
    for x, y in zip(wb, check, strict=True):
        assert x.max_row == y.max_row and x.max_column == y.max_column
        assert not any(c.data_type == "e" for row in y for c in row)
    check.close()
    with ZipFile(book) as z:
        assert z.testzip() is None
    sources = run / "source" / "experiments"
    sources.mkdir(exist_ok=True)
    for src in [Path(__file__), Path(__file__).with_name("report.py")]:
        if (sources / src.name).exists():
            assert digest(sources / src.name) == digest(src)
        else:
            shutil.copyfile(src, sources / src.name)
    files = [
        f
        for f in sorted(run.rglob("*"))
        if f.is_file()
        and f.name != "bars.npy"
        and "tmp" not in f.relative_to(run).parts
    ]
    assert all(not f.is_symlink() for f in files)
    manifest = run / "SHA256SUMS"
    with manifest.open("x", encoding="utf-8") as f:
        f.writelines(f"{digest(p)}  {p.relative_to(run)}\n" for p in files)
    with ZipFile(package, "x", ZIP_DEFLATED) as z:
        for f in [manifest, *files]:
            z.write(f, f.relative_to(run))
    with ZipFile(package) as z:
        assert z.testzip() is None and len(z.namelist()) == len(files) + 1
        import hashlib

        for item in files:
            assert hashlib.sha256(
                z.read(item.relative_to(run).as_posix())
            ).hexdigest() == digest(item)
    out = Path("/mnt/data/cn_cross") / run.name
    out.mkdir(parents=True)
    for f in [run / "README.md", book, package]:
        shutil.copyfile(f, out / f.name)
        assert digest(out / f.name) == digest(f)
    print(out, len(files), len(check.sheetnames), digest(package))


if __name__ == "__main__":
    publish(Path(sys.argv[1]), sys.argv[2])
