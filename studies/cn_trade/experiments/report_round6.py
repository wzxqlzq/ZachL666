"""Round six workbook. Render from audited local records only."""

from math import isclose
from copy import copy
from pathlib import Path
import sys

from openpyxl import Workbook, load_workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.chart.series import SeriesLabel
from studies.cn_trade.experiments.prepare_round2 import check, snap
from studies.cn_trade.experiments.report_round1 import (
    sheet,
    line,
    table,
    band,
    fill,
    read,
    TEAL,
    PERIODS,
    PCT,
    SR,
    AMT,
)
from studies.cn_trade.experiments.report_round2 import note
from studies.cn_trade.strategies.round6 import NAMES

STAGES = dict(
    candidate="可交易候选",
    breakout="所有突破",
    spaced="间隔超过40日",
    signal="实际买单信号",
    filled_signal="成交对应信号",
    buy="实际买入日",
    holding="持仓股票日",
)
KINDS = dict(sigma="普通", up="上涨", down="下行")
LEDGER = dict(actual="独立账户", fixed="固定入场")
ANCHOR = dict(fixed="固定10%入场", turtle="海龟入场")
GROUP = dict(all="全部", s_ratio="普通放大", d_ratio="下行放大")
METRICS = "annual sharpe drawdown ratio rate avg_hold sessions"
FMTS = [PCT, SR, PCT, PCT, PCT, AMT, AMT]
LABELS = ["年化收益", "夏普", "最大回撤", "回吐率", "卖早比例", "自然日", "交易日"]
PER = ("all", "post")
COLORS = {"B": "D1F0E8", "SW": "E7F2FC", "ST": "E7F2FC", "DW": "FFF0DE", "DT": "FFF0DE"}


def nums(r, fields):
    return [float(r[f]) if r[f] != "" else None for f in fields.split()]


def curves(book, daily, a):
    w = sheet(
        book,
        "净值与回撤",
        "五组独立账户   /   净值与回撤",
        "左侧净值，右侧回撤。按月末及期末取点。日内和月中极值不一定显示在图上，精确数值见「账户明细」。",
        [15] * 15,
    )
    w.freeze_panes = "A3"
    source = sheet(
        book,
        "曲线数据",
        "独立账户月末取点",
        "起始净值设为 1。后段以 2021 年末权益起算，持仓与未成交订单保留。",
        [16, 16] + [13] * 10,
    )
    entries = []
    for tag in PER:
        start = len(entries) + 5
        entries.append([PERIODS[tag], "期初"] + [1.0] * 5 + [0.0] * 5)
        peak = [1.0] * 5
        for i, row in enumerate(daily):
            if tag == "post" and row["day"] < "2022":
                continue
            nav = [
                float(row["actual_" + k]) / float(a["actual", k, tag]["opening"])
                for k in NAMES
            ]
            peak = [max(v, h) for v, h in zip(nav, peak, strict=True)]
            dd = [v / h - 1 for v, h in zip(nav, peak, strict=True)]
            if i + 1 == len(daily) or row["day"][:7] != daily[i + 1]["day"][:7]:
                entries.append([PERIODS[tag], row["day"][:7], *nav, *dd])
        end = len(entries) + 4
        for draw in (False, True):
            chart = LineChart()
            chart.title = PERIODS[tag] + (" · 回撤" if draw else " · 净值")
            chart.width, chart.height = 18.2, 10
            chart.legend.position = "b"
            chart.y_axis.numFmt = "0%" if draw else "0.0"
            chart.x_axis.tickLblSkip = 22 if tag == "all" else 11
            chart.x_axis.tickLblPos = "low"
            for j, (k, c) in enumerate(
                zip(
                    NAMES,
                    ["007369", "3374AA", "809BE0", "D37C2C", "964779"],
                    strict=True,
                )
            ):
                chart.add_data(
                    Reference(
                        source, min_col=3 + j + 5 * draw, min_row=start, max_row=end
                    )
                )
                obj = chart.series[-1]
                obj.tx = SeriesLabel(v=k)
                obj.graphicalProperties.line.solidFill = c
                obj.graphicalProperties.line.width = 28000 if j == 0 else 18000
                obj.smooth = False
            chart.set_categories(
                Reference(source, min_col=2, min_row=start, max_row=end)
            )
            w.add_chart(chart, ("I" if draw else "A") + ("4" if tag == "all" else "25"))
    table(
        source,
        ["期间", "月末"] + list(NAMES) + [k + " 回撤" for k in NAMES],
        entries,
        [None, None] + [SR] * 5 + [PCT] * 5,
    )


def main(run):
    check(run)

    def data(name):
        return read(run / "metrics" / (name + ".csv"))

    a = {(r["mode"], r["case"], r["period"]): r for r in data("accounts")}
    stages = read(run / "stages.csv")
    events = read(run / "events.csv")
    idx = {(r["period"], r["stage"], r["metric"]): r for r in stages}
    b = Workbook()
    b.remove(b.active)

    def tab(name, title, subtitle, labels, values, fmts, widths=None):
        w = sheet(
            b,
            name,
            title,
            subtitle,
            widths or [max(14, 2.25 * len(x) + 4) for x in labels],
        )
        table(w, labels, values, fmts)
        w.freeze_panes = "C5"
        return w

    for mode in LEDGER:
        title = (
            "沪深 300   /   第六轮   ·   个股波动放大后，放宽还是收紧退出？"
            if mode == "actual"
            else "固定 243 笔原始买入   /   只改变退出时间"
        )
        sub = (
            "同股近 20 日波动除以 120 日波动得到 R。放宽为 10% × R，收紧为 10% ÷ R。R 小于 1 时方向反转。初始止损优先，移动线不下移。"
            if mode == "actual"
            else "固定成交允许资金不足、同股重叠，不收融资费，仅用于分析退出变化。各组合的现金缺口见「账户明细」，实际投资表现看「独立账户」。"
        )
        w = sheet(b, LEDGER[mode], title, sub, [12, 22] + [15] * 7)
        for j, p in enumerate(PER):
            start = 4 + j * 9
            band(
                w,
                start,
                "全期   2017-01-03 至 2026-12-16"
                if j == 0
                else "2022 年以来   2022-01-04 至 2026-12-16",
                bg=TEAL,
            )
            line(w, start + 1, ["编号", "移动退出"] + LABELS, header=True)
            for i, k in enumerate(NAMES, start + 2):
                line(
                    w,
                    i,
                    [k, NAMES[k]] + nums(a[mode, k, p], METRICS),
                    [None, None] + FMTS,
                )
                for cell in w[i]:
                    cell.fill = fill(COLORS[k])
        band(w, 21, "如何读表", bg=TEAL)
        for i, msg in enumerate(
            [
                "卖早比例为盈利卖出后 20 个交易日内最高收盘价较卖出日开盘价再涨至少 10% 的比例。自然日和交易日均指已平仓交易的平均占用天数。",
                "全期与后段重叠，后段继承原持仓和权益。回吐按平仓日归组。固定入场的单笔统计另按买入日归组，含期末估值，见「单笔回放」。",
                "「波动分布」区分候选、突破、成交与持仓。「事件前后」区分上涨与下行。「机会拆分」按人民币分解相同买入与后续交易的影响。",
                "「方向检验」按同一指标比较放宽减收紧，另列四个变体减 B。「稳定性」列出各块长区间。已使用过的历史不视为独立样本外。",
            ],
            22,
        ):
            note(w, i, msg)
            w.row_dimensions[i].height = 34
        w.freeze_panes = "C6"
    w = sheet(
        b,
        "波动分布",
        "从候选到持仓   /   此前 20 日波动与 120 日波动比",
        "每个阶段按股票日等权，实际信号、成交和持仓来自 006 固定 10% 账户。下表列中位数，分位数及有效样本数见「分布明细」。",
        [22, 14] + [16] * 7,
    )
    for j, p in enumerate(PER):
        start = 4 + 11 * j
        band(w, start, PERIODS[p] + "   /   波动指标不含观察当日", bg=TEAL)
        line(
            w,
            start + 1,
            [
                "阶段",
                "股票日",
                "普通20日",
                "上涨20日",
                "下行20日",
                "普通R",
                "上涨R",
                "下行R",
                "普通R>1",
            ],
            header=True,
        )
        for i, g in enumerate(STAGES, start + 2):
            z = idx[p, g, "sigma_ratio"]
            line(
                w,
                i,
                [STAGES[g], int(z["observations"])]
                + [
                    float(idx[p, g, f + suffix]["median"])
                    for suffix in ("", "_ratio")
                    for f in KINDS
                ]
                + [float(z["over1"])],
                [None, None, PCT, PCT, PCT, SR, SR, SR, PCT],
            )
    note(
        w,
        26,
        "实际买入日使用截至前一有效交易日的数据，通常已含突破日。持仓按日终持有计，长持仓在此处权重较高。上涨和下行为相对于零的半波动。",
    )
    tab(
        "事件前后",
        "同股事件窗口   /   突破前、含突破当日、突破后",
        "取三窗均可观察的同一批事件。前后窗口各 20 个有效收益，均排除事件日。变化为每笔后减前的中位数，单位与波动一致。信号日涨幅单列。",
        [
            "期间",
            "事件",
            "指标",
            "完整数",
            "总数",
            "此前20日",
            "含当日20日",
            "此后20日",
            "配对变化",
            "上升占比",
            "当日涨幅中位",
        ],
        [
            [PERIODS[r["period"]], STAGES[r["stage"]], KINDS[r["metric"]]]
            + nums(r, "n total pre incl post change rise jump")
            for r in events
        ],
        [None] * 5 + [PCT] * 6,
        [17, 21, 12, 12, 12, 15, 16, 15, 15, 15, 19],
    )
    dist = []
    for r in stages:
        f = r["metric"]
        label = KINDS[f.split("_")[0].replace("120", "")] + (
            " / 候选中位"
            if f.endswith("pool")
            else " 20/120"
            if f.endswith("ratio")
            else " 120日"
            if f.endswith("120")
            else " 20日"
        )
        dist.append(
            [PERIODS[r["period"]], STAGES[r["stage"]], label]
            + nums(r, "observations n p10 p25 median p75 p90 avg")
            + [float(r["over1"]) if "_" in f else None]
        )
    w = tab(
        "分布明细",
        "各阶段的波动分布",
        "20、120 日为未年化波动。20/120 取个股自身长短比，候选中位取同日横截面比。比值统计只使用有效记录。",
        [
            "期间",
            "阶段",
            "指标",
            "总数",
            "有效数",
            "10分位",
            "25分位",
            "中位数",
            "75分位",
            "90分位",
            "均值",
            "大于1占比",
        ],
        dist,
        [None] * 11 + [PCT],
        [17, 20, 23, 12, 12] + [14] * 7,
    )
    for i, r in enumerate(stages, 5):
        for j in range(6, 12):
            w.cell(i, j).number_format = SR if "_" in r["metric"] else PCT
    tab(
        "账户明细",
        "独立资金与固定入场   /   收益、回吐和资金占用",
        "金额为万元，仓位为持仓市值占权益的日均比例。缺口是日终负现金最大绝对额。卖早比例分母为盈利平仓中具备完整观察期的笔数。",
        ["账户", "编号", "期间", "交易日数", "期初万元", "期末万元", "累计收益"]
        + LABELS
        + [
            "开仓",
            "平仓",
            "盈利",
            "可观察",
            "卖早",
            "峰值万元",
            "回吐万元",
            "日均仓位",
            "缺钱日数",
            "缺口万元",
            "期末仓数",
            "买单拒绝",
            "部分成交",
        ],
        [
            [LEDGER[m], k, PERIODS[p], int(r["n"])]
            + [v / 1e4 for v in nums(r, "opening closing")]
            + nums(r, "total " + METRICS + " buys closed wins observed hit")
            + [v / 1e4 for v in nums(r, "peak_pnl lost")]
            + nums(r, "usage short_days")
            + [float(r["deficit"]) / 1e4]
            + nums(r, "positions rejected partial")
            for (m, k, p), r in a.items()
        ],
        [None] * 4
        + [AMT, AMT, PCT]
        + FMTS
        + [None] * 5
        + [AMT, AMT, PCT, None, AMT, None, None, None],
    )
    tab(
        "机会拆分",
        "相对固定 10% 的净损益差   /   万元",
        "账户差额等于卖点差加后续合计。后续含共同买入的金额变化、新增买入的净损益和未买入的反向损益。损益含跨期持仓，笔数按买入日。",
        [
            "期间",
            "编号",
            "账户差额",
            "卖点差",
            "后续合计",
            "股数变化",
            "新增买入",
            "未买入影响",
            "买入数",
            "基准数",
            "共同数",
            "新增数",
            "错过数",
        ],
        [
            [PERIODS[r["period"]], r["case"]]
            + [
                v / 1e4
                for v in nums(r, "delta exit_effect residual size added foregone")
            ]
            + nums(r, "buys base_buys overlap new missed")
            for r in data("attribution")
        ],
        [None] * 2 + [AMT] * 6 + [None] * 5,
    )
    tab(
        "单笔回放",
        "固定买入日、价格、股数和初始止损   /   等权单笔收益",
        "按买入日分期，未平仓按期末估值。放大指买入当日开盘前 R 大于 1。盈亏变化与同一批买入采用 B 比较。末三列只看五组均已平仓的买入。",
        [
            "入场来源",
            "期间",
            "编号",
            "买入时状态",
            "买入笔数",
            "均值",
            "中位数",
            "均值差",
            "改善笔数",
            "变差笔数",
            "卖日变化",
            "未平仓",
            "自然日",
            "交易日",
            "共同平仓",
            "平仓均值",
            "平仓回吐率",
        ],
        [
            [ANCHOR[r["anchor"]], PERIODS[r["period"]], r["case"], GROUP[r["group"]]]
            + nums(
                r,
                "n marked median difference better worse changed open days sessions common closed_ret ratio",
            )
            for r in data("matched")
        ],
        [None] * 5 + [PCT] * 3 + [None] * 4 + [AMT, AMT, None, PCT, PCT],
        [20, 17, 12, 18] + [14] * 13,
    )
    tab(
        "共同盈利",
        "只比较五组都盈利且卖后可观察的同一批交易",
        "按买入日分期。第 20 日涨幅以卖出日开盘为基准并调整除权息。卖早以窗口内最高收盘涨幅至少 10% 计。",
        [
            "入场来源",
            "期间",
            "编号",
            "共同盈利",
            "卖早数",
            "卖早比例",
            "20日仍上涨",
            "20日涨幅中位",
            "20日涨幅均值",
        ],
        [
            [ANCHOR[r["anchor"]], PERIODS[r["period"]], r["case"]]
            + nums(r, "observed hit rate still_up end_median end_mean")
            for r in data("common_follow")
        ],
        [None] * 5 + [PCT] * 4,
        [20, 17, 12, 15, 15, 15, 19, 21, 21],
    )
    decisions = {
        (r["case"], r["control"]): "通过" if r["passed"] == "True" else "未通过"
        for r in data("decisions")
    }
    tab(
        "方向检验",
        "独立账户   /   放宽减收紧，以及变体减固定 10%",
        "各差值均用左组减右组。回撤差为正表示跌幅更小，回吐差为负表示回吐更少。滚动和剔除比较夏普。最终判据综合两段与全期校正区间。",
        [
            "期间",
            "左组",
            "右组",
            "年化差",
            "夏普差",
            "回撤差",
            "回吐差",
            "卖早差",
            "占用天数差",
            "滚动窗口数",
            "滚动胜数",
            "滚动胜率",
            "剔除年数",
            "剔除后胜数",
            "综合判据",
        ],
        [
            [PERIODS[r["period"]], r["case"], r["control"]]
            + nums(
                r,
                "annual sharpe drawdown ratio rate avg_hold windows win roll_fraction years omitted_win",
            )
            + [decisions[r["case"], r["control"]]]
            for r in data("comparisons")
        ],
        [None] * 3 + [PCT, SR, PCT, PCT, PCT, AMT, None, None, PCT, None, None, None],
    )
    tab(
        "稳定性",
        "夏普差   /   95% 区间",
        "60 日为主，20 和 120 日做敏感性分析。配对循环分块 5,000 次。独立账户校正六轮 65 条不同净值曲线的两两比较。固定入场列为普通区间。",
        [
            "期间",
            "块长",
            "左组",
            "右组",
            "独立差值",
            "普通下界",
            "普通上界",
            "校正下界",
            "校正上界",
            "固定差值",
            "固定下界",
            "固定上界",
        ],
        [
            [PERIODS[r["period"]], int(r["block"]), r["case"], r["control"]]
            + nums(r, "diff lo hi adj_lo adj_hi fixed fixed_lo fixed_hi")
            for r in data("intervals")
        ],
        [None] * 4 + [SR] * 8,
    )
    tab(
        "退出距离",
        "公式设定与实际移动线   /   独立账户",
        "按有移动线计算的持仓日统计。实际距离为高点至移动线的百分比。受限表示前期上移的线令实际距离更窄。初始止损另行生效。",
        [
            "期间",
            "编号",
            "观察数",
            "退回10%",
            "至少100%",
            "公式10分位",
            "公式中位",
            "公式90分位",
            "实际中位",
            "高于初始线",
            "受限比例",
        ],
        [
            [PERIODS[r["period"]], r["case"]]
            + nums(r, "n missing over p10 p50 p90 actual binding limited")
            for r in read(run / "widths.csv")
        ],
        [None] * 5 + [PCT] * 6,
    )
    tab(
        "逐年表现",
        "独立账户   /   分年回报与风险",
        "继承前一年度的权益和持仓。2026 年截至 12 月 16 日，收益率不做年化处理。",
        ["年份", "编号", "移动退出", "年度收益率", "年度夏普", "年内最大回撤"],
        [
            [int(r["year"]), r["case"], NAMES[r["case"]]]
            + nums(r, "total sharpe drawdown")
            for r in data("annual")
        ],
        [None] * 3 + [PCT, SR, PCT],
        [16, 14, 23, 19, 18, 21],
    )
    for f, name, head, desc in [
        (
            "rolling",
            "滚动夏普",
            ["首日", "末日"],
            "按月末及研究末日取 756 个交易日的窗口。重叠窗口不能视为独立观测。",
        ),
        (
            "omit",
            "剔除单年",
            ["剔除年份"],
            "逐次从原账户日收益中剔除一个日历年，保留其他年份。此处没有重新改变买卖路径。",
        ),
    ]:
        tab(
            name,
            "独立账户   /   " + name,
            desc,
            ["期间"] + head + list(NAMES),
            [
                [PERIODS[r["period"]]]
                + ([r["start"], r["end"]] if f == "rolling" else [int(r["exclude"])])
                + [float(r[k]) for k in NAMES]
                for r in data(f)
            ],
            [None] * (1 + len(head)) + [SR] * 5,
            [18] * (6 + len(head)),
        )
    curves(b, data("daily"), a)
    changes = []
    locked = {k: read(run / "single" / f"fixed_{k}.csv") for k in NAMES}
    for r in data("attribution"):
        k, p = r["case"], r["period"]
        if k == "B":
            continue
        field = {"all": "net", "post": "post_pnl", "pre": "prior"}[p]
        delta = [
            (float(t[field]) - float(z[field])) / 1e4
            for t, z in zip(locked[k], locked["B"], strict=True)
        ]
        better = [x for x in delta if x > 1e-10]
        worse = [x for x in delta if x < -1e-10]
        assert isclose(
            sum(better) + sum(worse), float(r["exit_effect"]) / 1e4, abs_tol=1e-7
        )
        changes.append(
            [
                PERIODS[p],
                k,
                len(better),
                len(worse),
                sum(better),
                sum(worse),
                sum(delta),
                sum(better) / len(better),
                sum(worse) / len(worse),
            ]
        )
    tab(
        "卖点得失",
        "同一批 243 笔买入   /   改变卖点带来的收益与损失",
        "金额为万元。按区间内净损益与 B 比较，含期初持仓与期末估值。仅列有变化的记录。净额对应「机会拆分」的卖点差。",
        [
            "期间",
            "编号",
            "改善笔数",
            "变差笔数",
            "改善合计",
            "变差合计",
            "净额",
            "平均改善",
            "平均变差",
        ],
        changes,
        [None] * 4 + [AMT] * 5,
        [17, 14, 16, 16, 18, 18, 18, 18, 18],
    )
    w = sheet(
        b,
        "研究摘要",
        "沪深 300   /   波动放大与退出时机   ·   cn_trade " + run.name,
        "2017-01-03 至 2026-12-16   /   冻结 cap80_v1   /   历史诊断，006 的冻结规则和前向计划保持原样",
        [17] * 9,
    )
    w.freeze_panes = "A3"
    w.sheet_properties.tabColor = TEAL
    for i, (title, first, second) in enumerate(
        [
            (
                "01    持仓的波动确实高于同期候选池",
                "全期按股票日等权，持仓的普通波动与同日可交易候选中位数之比，中位数为 1.26。与同一股票自身的 120 日波动相比，中位数为 1.07。两种比较回答不同的问题。",
                "243 笔实际买入中，普通波动放大 132 笔，下行波动放大 53 笔。突破前与突破后各取 20 个有效收益，83.1% 的成交信号对应股票下行波动上升。卖出计算只使用昨日及以前的收益。",
            ),
            (
                "02    两个期间，固定 10% 的独立账户年化、夏普均最高，回吐率也最低",
                "单看全期最大回撤，下行放宽较小。2022 年以来该组回撤却比基准深。四个变体均缩短了独立账户平均持有期，也有更低的卖早比例，但盈利交易的构成发生了变化。",
                "只看五组共同盈利且有后续观察的 63 笔固定买入，全期基准和普通放宽各有 10 笔卖后再涨，另外三组各有 11 至 12 笔。卖早指标只反映后来是否再涨，无法说明当时能否兑现。",
            ),
            (
                "03    少数交易的损失足以抵消多数交易的改善",
                "普通收紧的固定买入全期有 81 笔改善，合计约 1,584 万元。另有 25 笔变差，合计约 2,714 万元。共同买入的股数变化、新增和错过交易又合计减少约 918 万元。",
                "固定入场保留原数量和价格，可能出现负现金和同股重叠，只用于归因。账户差额按各自资金规模计算，各项不能当作独立可实现的收益，也不能直接相加得到年化差。",
            ),
            (
                "04    放宽与收紧的相对优势随时期改变",
                "两种波动指标下，放宽减收紧的独立账户夏普差在两个期间均变号。主块长 60 日的全期校正区间均含零。未通过预先登记的方向判据，四个变体也均未达到替代 B 的条件。",
                "观察过的历史不能验证未来表现。窗口有重叠，筛选校正仅覆盖已登记净值曲线。详见「方向检验」「稳定性」「滚动夏普」和「剔除单年」。",
            ),
            (
                "05    固定输入与读表方式",
                "初始 1,000 万元。55 日收盘突破，按权益 1% 风险预算下单，2 ATR20 初始止损。下个可交易日开盘撮合，单边佣金和滑点各 5 个基点。年化按 252 日复利，夏普的无风险利率为零。",
                "回吐率等于已平仓交易的峰值浮盈合计减实际正利润合计，再除以峰值浮盈合计。上涨、下行分别对日收益的正、负部分取均方根，普通波动用样本标准差。",
            ),
        ]
    ):
        row = 4 + i * 4
        band(w, row, title, bg=TEAL)
        for j, msg in enumerate([first, second], row + 1):
            note(w, j, msg)
            w.row_dimensions[j].height = 34
        w.row_dimensions[row + 3].height = 8
    b.move_sheet(w, offset=1 - len(b.sheetnames))
    b.move_sheet("净值与回撤", offset=3 - b.sheetnames.index("净值与回撤"))
    b.active = 0
    b.properties.creator = "cn_trade"
    b.properties.title = "沪深 300 / cap80_v1 / 第六轮退出机制研究"
    for ws in b:
        style = copy(ws["A2"].alignment)
        style.wrap_text = True
        ws["A2"].alignment = style
        ws.row_dimensions[2].height = 35
        for col in ws.column_dimensions.values():
            if col.width < 16 and ws.title not in ("净值与回撤", "曲线数据"):
                col.width = 16
    target = run / "CSI300_cap80_round6.xlsx"
    with target.open("xb") as f:
        b.save(f)
    result = load_workbook(target, data_only=True)
    assert result.sheetnames == b.sheetnames and result.active.title == "研究摘要"
    assert len(result["净值与回撤"]._charts) == 4
    assert all(len(plot.series) == 5 for plot in result["净值与回撤"]._charts)
    assert result["稳定性"].max_row == 40 and result["单笔回放"].max_row == 94
    for mode in LEDGER:
        for j, p in enumerate(PER):
            for i, k in enumerate(NAMES, start=6 + j * 9):
                for col, v in enumerate(nums(a[mode, k, p], METRICS), 3):
                    assert isclose(
                        result[LEDGER[mode]].cell(i, col).value, v, abs_tol=1e-12
                    )
    assert all(c.data_type != "e" for ws in result for row in ws for c in row)
    result.close()
    snap(
        run,
        "experiments/report_round6.py",
        "experiments/report_round1.py",
        "experiments/report_round2.py",
        *[f"validation/test_round{n}.py" for n in range(1, 7)],
    )
    print(len(b.sheetnames), "sheets, 4 charts and 140 key figures checked", target)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
