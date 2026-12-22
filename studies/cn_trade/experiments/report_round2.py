"""Produce an Excel companion and check all core results against the metrics."""

import json
from math import isclose
from pathlib import Path
import sys
import shutil
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, Alignment
from openpyxl.chart import LineChart, Reference

from studies.cn_trade.experiments.report_round1 import (
    sheet,
    line,
    table,
    band,
    read,
    fill,
    mark,
    TEAL,
    BLUE,
    PALE,
    NAVY,
    PCT,
    SR,
    AMT,
)


def note(ws, n, txt):
    band(ws, n, txt, size=10)
    c = ws.cell(n, 1)
    c.fill = fill(PALE if n % 2 else "F4F8FB")
    c.font = Font(name="Microsoft YaHei", size=10, color=NAVY)
    c.alignment = Alignment(vertical="center", wrap_text=True, indent=1)
    ws.row_dimensions[n].height = 31


def main(run):
    labels = json.loads((run / "design.json").read_bytes())["exits"]

    def load(n):
        return read(run / "metrics" / (n + ".csv"))

    a = {(r["case"], r["period"]): r for r in load("accounts")}
    fix = {(r["case"], r["period"]): r for r in load("matched")}
    years = {(r["case"], r["year"]): r for r in load("annual")}
    daily = load("daily")
    periods = {"all": "全期", "post": "2022年以来"}

    def values(r, *fields):
        return [float(r[f]) for f in fields]

    def core(k, p):
        return values(a[k, p], "annual", "sharpe", "drawdown", "ratio")

    def series(d):
        return [(k, title, d[k, p]) for p, title in periods.items() for k in labels]

    book = Workbook()
    book.remove(book.active)
    book.properties.title = "沪深300  /  cap80 卖出规则比较"
    book.properties.creator = "cn_trade"
    ws = sheet(
        book,
        "核心对比",
        "沪深 300   /   55 日突破后的九种退出方式",
        "第二轮    ·    cap80 固定周名单    /    权益风险预算 1%    /    2 ATR 初始止损    /    绿色标记各列最优值。",
        [9, 23] + [13, 11, 13, 13] * 2,
    )
    band(ws, 4, "退出规则", 1, 2, BLUE)
    band(ws, 4, "全期    2017-01-03 至 2026-12-16    ·    2,417 日", 3, 6, TEAL)
    band(ws, 4, "后段    2022-01-04 至 2026-12-16    ·    1,200 日", 7, 10, BLUE)
    line(
        ws,
        5,
        ["编号", "卖出规则"] + ["年化收益", "夏普", "最大回撤", "回吐率"] * 2,
        header=True,
    )
    ws.freeze_panes = "C6"
    for n, (k, label) in enumerate(labels.items(), 6):
        line(
            ws,
            n,
            [k, label, *core(k, "all"), *core(k, "post")],
            [None, None] + [PCT, SR, PCT, PCT] * 2,
        )
    for j in range(3, 11):
        best = min if j in (6, 10) else max
        mark(best([ws.cell(i, j) for i in range(6, 15)], key=lambda c: c.value))
    band(ws, 16, "读表要点", bg=TEAL)
    for n, text in enumerate(
        [
            "S5 高点回撤 10% 在两个区间的夏普最高，2022 年以来的年化、夏普和回撤也均排第一。全期最大回撤较原海龟更深。",
            "S7 分级止盈在两段的回吐率均最低，也是唯一两段夏普都高于基准且回撤都更浅的规则。两段年化均低于原海龟。",
            "S8 时间止损全期年化最高，但 2022 年以来落后。S4 的全期最大回撤最浅，后段年化仅 6.73%。",
            "回吐率按已平仓交易的利润金额加权。统计每笔峰值浮盈中未兑现的部分，本金亏损不并入回吐。峰值取持有期盘中高点和最终成交两者对应净利润的较高值，最低为零。",
            "独立账户的持仓、现金和后续成交会随退出规则改变。固定买入页另用同一批入场衡量卖点，不将重叠交易当作可实现的组合收益。",
            "结果为历史样本比较。配对分块重抽的夏普差区间见稳定性页。选股方案和规则使用过同段历史，不能由此确定未来排名。",
        ],
        17,
    ):
        note(ws, n, text)
    ws.page_setup.fitToHeight = 1
    ws = sheet(
        book,
        "利润回吐",
        "实际账户   /   未兑现的峰值浮盈",
        "金额以万元计。平仓按卖出日期归属，持有至期末的交易另列。峰值与回吐累计值是逐笔相加，并非账户能同时兑现的金额。",
        [9, 17, 10, 10, 15, 15, 15, 13, 14, 16, 14],
    )
    tab = []
    for k, p, r in series(a):
        tab.append(
            [
                k,
                p,
                int(r["closed"]),
                int(r["ending_open"]),
                *[z / 10000 for z in values(r, "peak_pnl", "gross_wins", "lost")],
                *values(r, "ratio", "close_ratio", "avg_lost", "avg_ret"),
            ]
        )
    table(
        ws,
        [
            "编号",
            "时段",
            "已平仓",
            "期末持有",
            "峰值浮盈",
            "兑现正利润",
            "回吐金额",
            "回吐率",
            "按收盘回吐",
            "平均回吐幅度",
            "单笔收益",
        ],
        tab,
        [None] * 4 + [AMT] * 3 + [PCT] * 4,
    )
    note(
        ws,
        24,
        "平均回吐幅度为每笔回吐额除以其入场成本，再等权平均。单笔收益包含亏损。按收盘回吐以持有期最高收盘价代替盘中最高价。",
    )
    ws = sheet(
        book,
        "大额浮盈",
        "峰值收益达到 30% 的已平仓交易",
        "各策略独立账户内统计。触及 30% 后能否兑现、仍有多少回吐，取决于不同的入场机会与卖出时机。",
        [9, 17, 22, 13, 15, 16, 17, 15],
    )
    table(
        ws,
        [
            "编号",
            "时段",
            "卖出规则",
            "平仓笔数",
            "峰值达30%",
            "平仓达30%",
            "最终不盈利",
            "该组回吐率",
        ],
        [
            [
                k,
                p,
                labels[k],
                int(r["closed"]),
                int(r["peak30"]),
                int(r["keep30"]),
                int(r["ended_red"]),
                float(r["lost30"]),
            ]
            for k, p, r in series(a)
        ],
        [None] * 7 + [PCT],
    )
    ws = sheet(
        book,
        "固定买入",
        "同一批入场   /   单独改变卖出规则",
        "原海龟的 256 笔成交在各规则下分别回放。下表仅比较所有规则均已退出的交易。后段按买入日分组，不滚动复投。",
        [9, 16, 12, 14, 14, 14, 15, 15, 12, 11, 11],
    )
    table(
        ws,
        [
            "编号",
            "时段",
            "原始买入",
            "共同平仓",
            "回吐率",
            "收盘回吐率",
            "单笔收益",
            "较基准变化",
            "盈利改善",
            "相同",
            "盈利下降",
        ],
        [
            [
                k,
                p,
                int(r["base_entries"]),
                int(r["closed"]),
                *values(r, "ratio", "close_ratio", "avg_ret", "advantage"),
                int(r["better"]),
                int(r["closed"]) - int(r["better"]) - int(r["worse"]),
                int(r["worse"]),
            ]
            for k, p, r in series(fix)
        ],
        [None] * 4 + [PCT] * 4 + [None] * 3,
    )
    note(
        ws,
        24,
        "全期有 239 笔、后段有 109 笔符合共同平仓条件。单笔收益为净收益率的算术平均。较基准变化为均值之差。",
    )
    note(
        ws,
        25,
        "相同股数、时间、初始止损与买价。只用共同平仓样本时，较晚入场或持有期很长的交易更容易被排除。",
    )
    ws = sheet(
        book,
        "逐笔对照",
        "基准的 256 笔入场   /   各退出规则的单笔净收益率",
        "相同股票、买入日和股数逐笔配对。未平仓在表中留空，期末浮盈另见明细包内 single 文件。",
        [17, 16, 12, 13] + [11] * 9,
    )
    fixed = [read(run / "single" / f"{k}_fixed.csv") for k in labels]
    tab = []
    for group in zip(*fixed, strict=True):
        t = group[0]
        returns = [float(g["ret"]) if g["status"] == "CLOSED" else None for g in group]
        tab.append(
            [
                t["symbol"],
                t["entry"],
                int(t["shares"]),
                "是" if None not in returns else "否",
                *returns,
            ]
        )
    table(
        ws,
        ["证券代码", "买入日", "股数", "共同平仓", *labels],
        tab,
        [None] * 4 + [PCT] * 9,
    )
    ws.freeze_panes = "E5"
    ws = sheet(
        book,
        "风险与持仓",
        "最大回撤、修复日期和资金使用",
        "回撤按区间起始权益和此后每日收盘权益计算。持有期按已平仓交易的自然日平均，买入笔数按成交日统计。",
        [10, 17, 13, 16, 16, 16, 13, 13, 13, 13],
    )
    table(
        ws,
        [
            "编号",
            "时段",
            "最大回撤",
            "高点日期",
            "低点日期",
            "修复日期",
            "平均仓位",
            "持有天数",
            "买入笔数",
            "资金拒单",
        ],
        [
            [
                k,
                p,
                float(r["drawdown"]),
                r["peak"],
                r["trough"],
                r["recovery"],
                float(r["usage"]),
                round(float(r["avg_hold"]), 1),
                int(r["buys"]),
                int(r["rejected"]),
            ]
            for k, p, r in series(a)
        ],
        [None, None, PCT, None, None, None, PCT, "0.0"],
    )
    ws = sheet(
        book,
        "分年收益",
        "年度收益   /   累计净收益率",
        "按上年末权益衔接。2026 年只计算到 12 月 16 日。高亮当年收益最高值。",
        [15] + [12] * 9,
    )
    line(ws, 4, ["年份", *labels], header=True)
    for n, y in enumerate(range(2017, 2027), 5):
        line(
            ws,
            n,
            [y, *[float(years[k, str(y)]["total"]) for k in labels]],
            [None] + [PCT] * 9,
        )
        mark(max(ws[n][1:], key=lambda c: c.value))
    band(ws, 16, "年度区间最大回撤    /    每年以期初权益重新建立峰值", bg=TEAL)
    line(ws, 17, ["年份", *labels], header=True)
    for n, y in enumerate(range(2017, 2027), 18):
        line(
            ws,
            n,
            [y, *[float(years[k, str(y)]["drawdown"]) for k in labels]],
            [None] + [PCT] * 9,
        )
        mark(max(ws[n][1:], key=lambda c: c.value))
    ws = sheet(
        book,
        "稳定性",
        "滚动三年夏普与相对基准的夏普差",
        "每月末和末次观察取 756 个交易日完整窗口，重叠窗口用于描述稳定性。区间按同日配对的 60 日循环分块重抽 5,000 次。",
        [9, 17, 13, 13, 16, 15, 13, 14, 14, 13],
    )
    windows, boots = load("rolling"), load("bootstrap")
    tab = []
    for tag, p in periods.items():
        group = [r for r in windows if r["period"] == tag]
        for k in labels:
            sr = [float(r[k]) for r in group]
            b = next(
                (
                    r
                    for r in boots
                    if r["period"] == tag and r["case"] == k and r["block"] == "60"
                ),
                None,
            )
            tab.append(
                [
                    k,
                    p,
                    len(sr),
                    sum(x > 1 for x in sr),
                    sum(x > 1 for x in sr) / len(sr),
                    min(sr),
                    float(a[k, tag]["sharpe"]) - float(a["S0", tag]["sharpe"]),
                    float(b["lo"]) if b else None,
                    float(b["hi"]) if b else None,
                    "是" if b and float(b["lo"]) <= 0 <= float(b["hi"]) else "—",
                ]
            )
    table(
        ws,
        [
            "编号",
            "时段",
            "窗口数",
            "夏普>1",
            "高于1占比",
            "最低夏普",
            "夏普差",
            "95% 下限",
            "95% 上限",
            "区间含零",
        ],
        tab,
        [None] * 4 + [PCT, SR, SR, SR, SR],
    )
    note(
        ws,
        24,
        "夏普差为各方案减 S0。区间包含零说明这组历史不足以确认差异稳定。所有区间未对多重筛选校正。20 日和 120 日块长的结果见明细包。",
    )
    ws = sheet(
        book,
        "净值对照",
        "独立账户走势   /   分段起点归一为 1",
        "绘出原海龟 S0、高点回撤 10% 的 S5、分级止盈 S7 及时间止损 S8。图使用月末和期末数据，指标使用每日数据。",
        [14] * 9,
    )
    ws.freeze_panes = "A3"
    for p, anchor in [("all", "A4"), ("post", "A28")]:
        title = periods[p] + "月末净值"
        monthly = {r["day"][:7]: r for r in daily if p == "all" or r["day"] >= "2022"}
        src = sheet(
            book,
            title,
            title,
            "每个区间从起始权益 1 开始，2022 年以来使用 2021 年末权益为基数。",
            [16] + [12] * 9,
        )
        table(
            src,
            ["月份", *labels],
            [
                [m, *[float(r[k]) / float(a[k, p]["opening"]) for k in labels]]
                for m, r in monthly.items()
            ],
            [None] + [SR] * 9,
        )
        ch = LineChart()
        ch.title = title
        ch.width, ch.height = 27.5, 11.5
        ch.legend.position = "b"
        ch.x_axis.tickLblSkip = 12 if p == "all" else 6
        for j, col in [(2, "153351"), (7, "008677"), (9, "DE7F3B"), (10, "886FAB")]:
            ch.add_data(
                Reference(src, min_col=j, min_row=4, max_row=src.max_row),
                titles_from_data=True,
            )
            s = ch.series[-1]
            s.graphicalProperties.line.solidFill = col
            s.graphicalProperties.line.width = 24000
            s.smooth = False
        ch.set_categories(Reference(src, min_col=1, min_row=5, max_row=src.max_row))
        ws.add_chart(ch, anchor)
    ws = sheet(
        book,
        "口径",
        "研究范围与计算方法",
        "沪深 300 历史动态成分  /  2017-01-03 至 2026-12-16  /  使用第一轮固定的 cap80_v1 名单及同一回测引擎。",
        [22, 110],
    )
    details = [
        (
            "账户",
            "每组 1,000 万元。每周固定 10 只候选。落选撤买单、保留已持仓。仅做多，不加仓。下一个可交易开盘撮合，单边佣金和滑点各 5 个基点。",
        ),
        (
            "买入与初始止损",
            "收盘严格突破此前 55 日高点。用权益的 1% 除以两倍 ATR20 计算股数并向下取整手。固定止损为成交价减两倍信号 ATR，收盘触及或跌破时优先发卖单。",
        ),
        ("S0 至 S2", "收盘跌破此前 20、10 或 30 个有效交易日的最低价。"),
        (
            "S3 和 S4",
            "持仓以来最高价减去此前 ATR20 的 3 或 4 倍。移动止损线只能抬高。收盘触及或低于止损线时发卖单。",
        ),
        (
            "S5 和 S6",
            "以持仓最高价下方 10% 或 15% 为退出线。S3 至 S7 的持仓高点包含买入日和信号日，按公司行动调整，非盘中触价成交。",
        ),
        (
            "S7",
            "最高价相对调整后买入价的涨幅不足 20% 时允许回撤 15%，达到 20% 后收紧至 10%，达到 50% 后收紧至 7%。",
        ),
        (
            "S8",
            "保留 S0。另从持仓第 20 个有效交易日开始，每日若收盘不高于调整后买入价则发出卖单。买入日计为第 1 日。",
        ),
        (
            "年化与夏普",
            "年化采用区间总权益倍数的 252 / 交易日数 次幂减 1。夏普用日简单收益均值除以样本标准差并乘 √252，无风险利率取零。后段延续此前持仓和权益。",
        ),
        (
            "浮盈峰值",
            "按实际股数、分红和交易成本计算假设在当日最高价卖出的净利润，从买入日起到卖出前一交易日。另将实际净利润和零纳入取最大值。买入日高点为观察值，不代表 T+1 下可成交。",
        ),
        (
            "回吐",
            "每笔峰值净浮盈减去实际平仓正利润，最多回吐全部峰值。已平仓回吐额合计除以峰值浮盈合计，亏损本金另计。期末未平仓纳入账户权益，排除在已兑现回吐统计外。",
        ),
        (
            "验证范围",
            "全部账户逐日复算，2,349 笔实际买入逐笔对账。固定买入另用海龟的 256 笔成交分别回放。九个账户的入场信号规则相同，实际成交随现金和持仓而变化。",
        ),
        (
            "局限",
            "同一历史数据已用于筛选 cap80。未充分模拟涨跌停排队、税费和流动性。未知终止事件沿用零回收情景。分段回测不能代替独立样本外验证。",
        ),
    ]
    for n, (title, desc) in enumerate(details, 4):
        line(ws, n, [title, desc])
        ws.cell(n, 2).alignment = Alignment(wrap_text=True, vertical="center", indent=1)
        ws.row_dimensions[n].height = 45
    file = run / "CSI300_cap80_exits.xlsx"
    assert not file.exists()
    book.save(file)
    check = load_workbook(file)
    assert len(check["净值对照"]._charts) == 2 and check["逐笔对照"].max_row == 260
    for n, k in enumerate(labels, 6):
        for col, value in enumerate(core(k, "all") + core(k, "post"), 3):
            assert isclose(check.worksheets[0].cell(n, col).value, value, rel_tol=1e-12)
    print(
        "Validated 72 core values, 256 paired rows, 2 charts and",
        len(book.sheetnames),
        "sheets.",
    )
    for src in [Path(__file__), Path(__file__).with_name("report_round1.py")]:
        shutil.copyfile(src, run / "source/experiments" / src.name)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
