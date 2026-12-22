"""Build and read back the fifth comparison. All tables are derived from run-local CSVs."""

from math import isclose
from pathlib import Path
import sys

from openpyxl import Workbook, load_workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.chart.series import SeriesLabel
from openpyxl.formatting.rule import ColorScaleRule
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
from studies.cn_trade.strategies.round5 import NAMES, SCENARIOS
from studies.cn_trade.validation.round1 import save

SCENES = dict(
    base="原始条件",
    double="成本翻倍",
    drop938="剔除 600938",
    drop988="剔除 601988",
    dropBoth="同时剔除两股",
)
GROUPS = dict(all="全部", low="低波动", mid="中波动", high="高波动")
COHORT = dict(actual="实际账户", V1="固定 V1 买入", V0="固定 V0 买入")
METRICS = ["annual", "sharpe", "drawdown", "ratio"]
LABELS = ["年化收益", "夏普", "最大回撤", "利润回吐率"]
FORMATS = [PCT, SR, PCT, PCT]
PER = ("all", "post")


def nums(r, fields):
    return [float(r[f]) if r[f] else None for f in fields]


def charts(book, data, a):
    keys = ["V0", "V1", "V3", "V5"]
    w = sheet(
        book,
        "曲线",
        "账户净值与回撤   /   原海龟、固定比例、相对标准差、相对下行波动",
        "以月末或最后交易日为取点。按日计算回撤再取月末值，月中极值见账户明细。后段从 2021 年末重新归一。",
        [15] * 15,
    )
    w.freeze_panes = "A3"
    src = sheet(
        book,
        "月度数据",
        "图表数据   /   净值与回撤",
        "全期和 2022 年以来各自以期初权益为 1，后段保留原有持仓。",
        [16, 16] + [14] * 8,
    )
    rec = []
    for p in PER:
        start = len(rec) + 5
        rec.append([PERIODS[p], "期初"] + [1.0] * 4 + [0.0] * 4)
        high = [1.0] * 4
        opening = [float(a["base", k, p]["opening"]) for k in keys]
        for i, row in enumerate(data):
            if p == "post" and row["day"] < "2022":
                continue
            nav = [
                float(row["base_" + k]) / v for k, v in zip(keys, opening, strict=True)
            ]
            high = [max(x, y) for x, y in zip(high, nav, strict=True)]
            dd = [x / h - 1 for x, h in zip(nav, high, strict=True)]
            if i + 1 == len(data) or data[i + 1]["day"][:7] != row["day"][:7]:
                rec.append([PERIODS[p], row["day"][:7]] + nav + dd)
        end = 4 + len(rec)
        for drawdown in [False, True]:
            ch = LineChart()
            ch.title = PERIODS[p] + (" · 回撤" if drawdown else " · 净值")
            ch.width, ch.height = 18.2, 10
            ch.legend.position = "b"
            ch.y_axis.numFmt = "0%" if drawdown else "0.0"
            ch.x_axis.tickLblSkip = 22 if p == "all" else 11
            ch.x_axis.tickLblPos = "low"
            for j, c in enumerate(["8295A6", "007369", "426BB4", "D77E31"]):
                ch.add_data(
                    Reference(
                        src, min_row=start, max_row=end, min_col=3 + j + 4 * drawdown
                    )
                )
                obj = ch.series[-1]
                obj.tx = SeriesLabel(v=keys[j])
                obj.graphicalProperties.line.solidFill = c
                obj.graphicalProperties.line.width = 29000 if j == 1 else 19500
                obj.smooth = False
            ch.set_categories(Reference(src, min_col=2, min_row=start, max_row=end))
            w.add_chart(ch, ("I" if drawdown else "A") + ("4" if p == "all" else "25"))
    table(
        src,
        ["期间", "月份"] + keys + [k + " 回撤" for k in keys],
        rec,
        [None, None] + [SR] * 4 + [PCT] * 4,
    )


def main(run):
    check(run)

    def data(name):
        return read(run / "metrics" / (name + ".csv"))

    a = {(r["scenario"], r["case"], r["period"]): r for r in data("accounts")}
    matches = {
        (r["cohort"], r["period"], r["case"], r["group"]): r for r in data("matched")
    }
    b = Workbook()
    b.remove(b.active)

    def tab(name, title, subtitle, labels, values, fmts, widths=None):
        w = sheet(
            b,
            name,
            title,
            subtitle,
            widths or [max(15, 2.3 * len(x) + 4) for x in labels],
        )
        table(w, labels, values, fmts)
        w.freeze_panes = "C5"
        return w

    w = tab(
        "结论",
        "沪深 300   /   cap80   /   第五轮   ·   移动止盈需要按波动率调整吗？",
        "固定 55 日突破、1% 风险预算及 2 ATR20 初始止损。绿色为固定比例基准，蓝色为主比较，浅橙为年化最高的探索方案。",
        ["编号", "退出规则"] + LABELS * 2,
        [
            [k, NAMES[k]] + sum((nums(a["base", k, p], METRICS) for p in PER), [])
            for k in NAMES
        ],
        [None] * 2 + FORMATS * 2,
        [13, 27] + [15] * 8,
    )
    band(w, 3, "原成本独立账户", 1, 2)
    band(w, 3, "全期   2017-01-03 至 2026-12-16", 3, 6, TEAL)
    band(w, 3, "2022 年以来   2022-01-04 至 2026-12-16", 7, 10, TEAL)
    for i, c in [(6, "D1F0E8"), (8, "DDEAF9"), (10, "FDEBD7")]:
        for cell in w[i]:
            cell.fill = fill(c)
    band(w, 13, "结论   /   五种新退出规则均未达到预先登记的替换条件", bg=TEAL)
    for i, s in enumerate(
        [
            "V1 在两个期间均取得最高夏普，2022 年以来最大回撤最浅。V3 相对 V1 的全期夏普差为 −0.282，60 日分块普通 95% 区间覆盖零。",
            "V3 对中波动入场有一定帮助。固定 V1 的 243 笔买入，中波动组平均单笔收益从 5.57% 提高到 6.64%。同一批低波动和高波动买入均未改善。",
            "V5 两段年化最高，但近期回撤从 V1 的 −9.93% 加深到 −16.85%。固定相同买入时，V5 平均单笔收益在两种入场样本中均低于 V1。",
            "V5 与 V1 后段分别有 129 和 106 笔买入，其中 84 笔同股同日。完整账户还包含仓位、资金释放、再入场和复利的影响，不能直接解释成卖点改善。",
            "盈利卖出后 20 个市场交易日内，V3 全期有 11 / 71 笔再涨至少 10%，V1 为 15 / 81 笔。样本小，且卖出后再涨不代表延迟卖出就能获得这段收益。",
            "历次测试的 75 个原成本账户共 61 条不同净值路径。未引入未见行情，任何历史区段均不作独立样本外验证。本轮编号与前轮同名策略无关。",
        ],
        14,
    ):
        note(w, i, s)
        w.row_dimensions[i].height = 34

    w = sheet(
        b,
        "波动分组",
        "固定入场   /   低、中、高波动股票的单笔收益",
        "每笔等权，含期末按市价估值的未平仓。按买入信号日前的 20 日标准差在当期十只名单内排名分组。色阶仅在同一列的七种卖法内比较。",
        [14, 28, 17, 17, 17, 17, 18, 18],
    )
    for j, (cohort, p) in enumerate([(c, p) for c in ("V1", "V0") for p in PER]):
        n = 4 + 11 * j
        ref = [matches[cohort, p, cohort, g] for g in GROUPS]
        band(
            w,
            n,
            COHORT[cohort] + "   /   " + PERIODS[p] + "   ·   按买入日分期",
            bg=TEAL,
        )
        line(
            w,
            n + 1,
            ["编号", "退出规则"]
            + [f"{GROUPS[g]} {r['n']} 笔" for g, r in zip(GROUPS, ref, strict=True)]
            + ["平均持有天数", "共同平仓均益"],
            header=True,
        )
        for i, k in enumerate(NAMES, n + 2):
            z = matches[cohort, p, k, "all"]
            line(
                w,
                i,
                [k, NAMES[k]]
                + [float(matches[cohort, p, k, g]["marked"]) for g in GROUPS]
                + nums(z, ["days", "avg_ret"]),
                [None, None] + [PCT] * 4 + [AMT, PCT],
            )
        for col in "CDEF":
            w.conditional_formatting.add(
                f"{col}{n + 2}:{col}{n + 8}",
                ColorScaleRule(
                    start_type="min",
                    start_color="F8CEB1",
                    mid_type="percentile",
                    mid_value=50,
                    mid_color="FAFAFA",
                    end_type="max",
                    end_color="AFE4D7",
                ),
            )
    w.freeze_panes = "C4"
    tab(
        "盈利卖出后",
        "盈利卖出后 20 日内是否继续上涨？",
        "按实际账户平仓日统计。固定买入行按入场日分期，只比较所有七种方案均盈利且观察完整的买入。参照为卖出日开盘价，采用权息调整后的收盘价。",
        [
            "样本",
            "编号",
            "期间",
            "盈利样本",
            "可观察",
            "排除",
            "再涨≥10%笔数",
            "再涨比例",
            "20日末仍上涨",
            "期末收益中位数",
            "期末平均收益",
        ],
        [
            [COHORT[r["cohort"]], r["case"], PERIODS[r["period"]]]
            + nums(
                r,
                "wins observed excluded hit rate still_up end_median end_mean".split(),
            )
            for r in data("follow")
        ],
        [None] * 7 + [PCT] * 4,
        [20, 11, 16, 14, 13, 11, 18, 14, 17, 20, 18],
    )
    w = tab(
        "判据",
        "五种新模型与固定回撤 10% 的比较",
        "前四列要求全期与后段同时满足。压力测试要求四种情景、两个时期的夏普都高于 V1。最后还要求全期校正后夏普差下界大于零。",
        [
            "编号",
            "两段年化提高",
            "两段夏普提高",
            "两段回撤不加深",
            "回吐率均不增加",
            "压力胜出 / 8",
            "校正后下界",
            "通过全部",
        ],
        [
            [r["case"]]
            + [
                "是" if r[f] == "True" else "否"
                for f in ["annual", "sharpe", "drawdown", "ratio"]
            ]
            + [
                int(r["stress"]),
                float(r["lower"]),
                "是" if r["passed"] == "True" else "否",
            ]
            for r in data("decisions")
        ],
        [None] * 6 + [SR],
    )
    note(
        w,
        12,
        "提前登记的主比较为 V3 对 V1。其他参数作为次要比较。区间覆盖零表示证据不足，不能据此判定某种规则在未来必然落后。",
    )
    w = sheet(
        b,
        "压力测试",
        "成本和盈利集中度   /   年化收益与夏普",
        "翻倍成本指佣金和滑点均从单边 5 基点增至 10 基点。剔除股票只限制开仓，不补位，仍以原 10 只名单计算波动中位数。",
        [14, 25] + [18] * 5,
    )
    for j, (p, f) in enumerate([(p, f) for p in PER for f in METRICS[:2]]):
        n = 4 + 11 * j
        band(
            w,
            n,
            PERIODS[p] + "   /   " + ("年化收益" if f == "annual" else "夏普"),
            bg=TEAL,
        )
        line(w, n + 1, ["编号", "退出规则"] + list(SCENES.values()), header=True)
        for i, k in enumerate(NAMES, n + 2):
            line(
                w,
                i,
                [k, NAMES[k]] + [float(a[t, k, p][f]) for t in SCENARIOS],
                [None, None] + [PCT if f == "annual" else SR] * 5,
            )
    w.freeze_panes = "C4"
    tab(
        "账户明细",
        "全部 35 个账户   /   三个期间的账户指标与利润回吐",
        "原始成本与四种压力情景均为独立账户。回吐率按交易金额加权，平均回吐占成本按每笔等权。持仓天数为自然日。",
        ["编号", "情景", "期间"]
        + LABELS
        + [
            "收盘回吐率",
            "平均回吐占成本",
            "平均持有天数",
            "平均仓位",
            "买入数",
            "平仓数",
            "期末持仓",
            "峰值日",
            "谷底日",
            "修复日",
        ],
        [
            [k, SCENES[t], PERIODS[p]]
            + nums(
                r,
                METRICS
                + [
                    "close_ratio",
                    "avg_lost",
                    "avg_hold",
                    "usage",
                    "buys",
                    "closed",
                    "ending_open",
                ],
            )
            + [r["peak"], r["trough"], r["recovery"]]
            for (t, k, p), r in a.items()
        ],
        [None] * 3 + FORMATS + [PCT, PCT, AMT, PCT],
        [13, 20, 16] + [15] * 4 + [18, 20, 18, 15, 12, 12, 14, 16, 16, 17],
    )
    tab(
        "退出距离",
        "当天公式给出的回撤幅度与移动线实际距离",
        "以持仓中进入移动线检查的股票日为样本。实际距离为 1 减移动线除以高点，尚未叠加初始止损。初始止损优先触发的当日不再重算移动线。",
        [
            "编号",
            "期间",
            "股票日",
            "公式10分位",
            "公式中位数",
            "公式90分位",
            "实际距离中位数",
            "旧线更紧占比",
            "高于初始线占比",
            "零距离数",
            "公式≥100%数",
        ],
        [
            [r["case"], PERIODS[r["period"]]]
            + nums(
                r, "n p10 median p90 ratchet_median tightened binding zero over".split()
            )
            for r in read(run / "widths.csv")
        ],
        [None] * 3 + [PCT] * 6,
    )
    tab(
        "同笔买入",
        "固定入场后单独替换卖出   /   逐波动组",
        "入场日、股数、买入价与初始止损相同。收益差相对同一批原账户规则。共同平仓只纳入七种规则均已卖出的买入。天数含未平仓持有至期末。",
        [
            "样本",
            "编号",
            "期间",
            "分组",
            "笔数",
            "平均收益",
            "中位收益",
            "平均收益差",
            "更优笔数",
            "更差笔数",
            "退出日改变",
            "未平仓",
            "平均天数",
            "共同平仓",
            "共同均益",
            "共同回吐率",
        ],
        [
            [COHORT[c], k, PERIODS[p], GROUPS[g]]
            + nums(
                r,
                "n marked median advantage better worse changed open days common avg_ret ratio".split(),
            )
            for (c, p, k, g), r in matches.items()
        ],
        [None] * 5 + [PCT] * 3 + [None] * 4 + [AMT, None, PCT, PCT],
        [20, 11, 16, 13, 12] + [15] * 11,
    )
    overlap = []
    for p in PER:
        buys = {
            k: {
                (r["entry"], r["symbol"])
                for r in read(run / f"single/{k}.csv")
                if p == "all" or r["entry"] >= "2022"
            }
            for k in NAMES
        }
        base = buys["V1"]
        for k, x in buys.items():
            assert len(x) == int(a["base", k, p]["buys"])
            overlap.append(
                [
                    k,
                    PERIODS[p],
                    len(x),
                    len(base),
                    len(x & base),
                    len(x - base),
                    len(base - x),
                ]
            )
    tab(
        "实际买入重合",
        "卖点改变后，买入机会也会改变",
        "原成本账户按股票与实际买入日期匹配。相同买入不保证成交股数相同。固定入场诊断请看「同笔买入」。",
        ["编号", "期间", "本组买入", "V1 买入", "同股同日", "本组独有", "V1 独有"],
        overlap,
        [],
        [15, 18, 17, 17, 17, 17, 17],
    )
    tab(
        "夏普差",
        "夏普差   /   5,000 次同日循环分块重抽",
        "夏普差取测试组减对照组。主块长 60 日。两个期间分别校正。只对交易规则筛选作近似校正，未覆盖选股规则和时间段的选择。",
        [
            "期间",
            "测试组",
            "对照组",
            "块长（日）",
            "夏普差",
            "普通下界",
            "普通上界",
            "校正下界",
            "校正上界",
            "不同曲线数",
        ],
        [
            [PERIODS[r["period"]], r["case"], r["control"], int(r["block"])]
            + nums(r, ["diff", "lo", "hi", "adjusted_lo", "adjusted_hi"])
            + [int(r["paths"])]
            for r in data("intervals")
        ],
        [None] * 4 + [SR] * 5,
    )
    tab(
        "逐年",
        "自然年度收益   /   原成本账户",
        "按年度重新计回撤峰值，持仓连续。2026 年截至 12 月 16 日，未进行年化外推。",
        ["编号", "策略", "年份", "年内收益", "夏普", "最大回撤"],
        [
            [r["case"], NAMES[r["case"]], r["year"]]
            + nums(r, ["total", "sharpe", "drawdown"])
            for r in data("annual")
        ],
        [None] * 3 + [PCT, SR, PCT],
        [14, 30, 15, 20, 20, 20],
    )
    charts(b, data("daily"), a)
    w = sheet(
        b,
        "方法",
        "信号、计算口径与验证边界",
        "cn_trade / "
        + run.name
        + "   ·   规则在账户回放前登记。数据集与 cap80 名单保持不变。此前冻结方案仍独立保存。",
        [18] * 8,
    )
    for i, t in enumerate(
        [
            "沪深 300 历史成分。每周 cap80 固定十只候选，调出不强平。起始 1,000 万元，收盘严格突破此前 55 日高点买入，只做多不加仓。单边佣金和滑点各 5 个基点。",
            "每笔风险预算为权益 1%，除以 2 ATR20 后取整手。成交价下方 2 ATR20 固定止损优先，收盘发单，下一可交易开盘执行。未完整模拟税费和涨跌停排队。",
            "V0 收盘跌破前 20 日低点退出。V1 固定高点回撤 10%。V2 至 V5 的公式距离为 10% 乘以该股波动指标除以当期原名单的同指标中位数。",
            "V2 用前 20 日平均真实波幅除以前收。V3 用前 20 个简单日收益的样本标准差。V4 首 20 个收益以均方开始，按 0.94 和 0.06 递推方差后取平方根。",
            "V5 用 20 个收益各自负值部分平方的平均值开根号。V6 用日标准差的 5 倍直接确定百分比距离。全部用此前已完成的有效行情，跨除权息调整，停牌不填零。",
            "以当日和历史高点更新持仓峰值，取旧线和峰值乘以 1 减回撤幅度后的较高值。即使波动放大也不下调退出线。若宽度超过 100%，此前移动线和固定止损仍生效。",
            "账户按平仓日计算回吐率，跨期取整笔浮盈峰值。逐笔回吐额为峰值净浮盈减已实现正利润。峰值取按持有期盘中最高价估算的扣费净利润、实际净利润和零的最大值。",
            "回吐率分母为各笔峰值净浮盈之和。峰值计分红及股数变化，覆盖买入日至卖出前一日，未平仓只计入账户权益。固定入场的单笔收益则按期末持仓估值纳入。",
            "卖出后再涨以随后 20 个市场交易日判断，不含卖出日。第 20 天也必须有报价。统计最高复权收盘价是否高于卖出日开盘价至少 10%，不能用于事前发单。",
            "年化按 252 日复利，夏普按日收益样本标准差、无风险利率零计算。后段继承 2021 年末权益及持仓。全期与后段互相重叠。",
            "同时区间半宽取每次重抽中 61 条净值曲线夏普估计误差的极差，再取其第 95 百分位。历史样本已被多次研究，组内差异仅作诊断，不据此新增分组交易规则。",
        ],
        4,
    ):
        note(w, i, t)
        w.row_dimensions[i].height = 38
    target = run / "CSI300_cap80_round5.xlsx"
    with target.open("xb") as f:
        b.save(f)
    wb = load_workbook(target, data_only=True)
    assert len(wb["曲线"]._charts) == 4 and len(wb["同笔买入"]["A"]) == 116
    assert wb["盈利卖出后"].max_row == 46
    for i, k in enumerate(NAMES, 5):
        for cell, v in zip(
            wb["结论"][i][2:],
            nums(a["base", k, "all"], METRICS) + nums(a["base", k, "post"], METRICS),
            strict=True,
        ):
            assert isclose(cell.value, v, abs_tol=1e-12)
    for i, r in enumerate(a.values(), 5):
        for cell, v in zip(wb["账户明细"][i][3:7], nums(r, METRICS), strict=True):
            assert isclose(cell.value, v, abs_tol=1e-12)
    assert all(c.data_type != "e" for s in wb for row in s for c in row)
    save(
        run / "metrics/overlap.csv",
        [
            dict(
                zip(
                    ["case", "period", "buys", "ref_buys", "same", "new", "ref_only"],
                    r,
                    strict=True,
                )
            )
            for r in overlap
        ],
    )
    snap(
        run,
        "experiments/report_round5.py",
        "experiments/report_round1.py",
        "experiments/report_round2.py",
    )
    print(len(wb.sheetnames), "sheets, 4 charts, 476 account values verified")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
