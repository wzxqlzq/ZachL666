"""Render the frozen comparisons, stress tests and selection diagnostics."""

from math import isclose
from pathlib import Path
import sys
import json

from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import ColorScaleRule
from studies.cn_trade.experiments.prepare_round2 import check, snap
from studies.cn_trade.experiments.report_round1 import (
    sheet,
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
from studies.cn_trade.strategies.round4 import CASES, SCENARIOS, FROZEN
from studies.manage import digest


SCENES = dict(
    base="原始条件",
    double="成本翻倍",
    drop938="剔除 600938",
    drop988="剔除 601988",
    dropBoth="同时剔除两股",
)
METRICS = ["annual", "sharpe", "drawdown", "ratio"]
LABELS = ["年化收益", "夏普", "最大回撤", "利润回吐率"]
FORMATS = [PCT, SR, PCT, PCT]
NAMES = [
    "海龟 · 20 日低点",
    "买入即回撤 10%",
    "分级 18% → 12% → 8%",
    "涨 30% 后回撤 12%",
    "初段回撤改为 15%",
    "初段回撤改为 20%",
    "首次收紧改在涨 20%",
    "首次收紧改在涨 40%",
    "涨 60% 后改用 3 ATR20",
]
NAMES = dict(zip(CASES, NAMES, strict=True))


def nums(r, fields):
    return [float(r[f]) for f in fields]


def shade(ws, area):
    ws.conditional_formatting.add(
        area,
        ColorScaleRule(
            start_type="min",
            start_color="F9CAA7",
            mid_type="percentile",
            mid_value=50,
            mid_color="F6F8FB",
            end_type="max",
            end_color="A7E2D2",
        ),
    )


def main(run):
    check(run)
    d = json.loads((run / "design.json").read_bytes())

    def data(name):
        return read(run / "metrics" / (name + ".csv"))

    a = {(r["scenario"], r["case"], r["period"]): r for r in data("accounts")}
    b = Workbook()
    b.remove(b.active)

    def tab(name, title, subtitle, labels, values, fmts, widths=None):
        w = sheet(
            b,
            name,
            title,
            subtitle,
            widths or [max(14, 2.4 * len(x) + 4) for x in labels],
        )
        table(w, labels, values, fmts)
        w.freeze_panes = "C5"
        return w

    title = "沪深 300   /   cap80   /   第四轮   ·   分级止盈的优势能否重复？"
    w = tab(
        "结论",
        title,
        "前四项冻结自第三轮。后五项每次只改 G3C 一个条件，用于检查参数敏感性。本轮检验未支持用 G3C 替换 F10。",
        ["编号", "原始条件 / 单项变动"] + LABELS * 2,
        [
            [k, NAMES[k]]
            + sum((nums(a["base", k, p], METRICS) for p in ("all", "post")), [])
            for k in CASES
        ],
        [None] * 2 + FORMATS * 2,
        [14, 32] + [14] * 8,
    )
    band(w, 3, "固定选股、入场与风险预算", 1, 2)
    band(w, 3, "全期   2017-01-03 至 2026-12-16", 3, 6, TEAL)
    band(w, 3, "2022 年以来   2022-01-04 至 2026-12-16", 7, 10, TEAL)
    for i in [6, 7]:
        for cell in w[i]:
            cell.fill = fill("D3F1E8")
    band(w, 15, "为什么本轮不改规则", bg=TEAL)
    comments = [
        "G3C 的全期夏普领先 F10 约 0.120，后段落后约 0.035，后段最大回撤深约 7.76 个百分点。两段夏普差的不确定区间都覆盖零。",
        "G3C 的首次收紧门槛从 20% 改到 40% 时，全期夏普几乎相同，后段年化却从 19.20% 变为 23.09%。不能据此把 40% 认作最佳门槛。",
        "T40 后段原成本年化 23.09%，同时去掉两只主要盈利股后降到 11.90%，最大回撤从 −13.62% 加深至 −27.38%。",
        "G3C 后段只补扣费用时年化约 19.85%，按翻倍成本重跑账户后为 12.32%。持仓、成交数量和后续买入机会都会变化。详见「费用拆分」。",
        "G3C 的 193 笔买入里只有 16 笔真正进入最后一档。换成 3 ATR20 后 4 笔更好、6 笔更差、6 笔不变。后段买入中仅 4 笔进入该档。",
        "全部历史都已参与研究。继续保留原海龟与 F10 作参照，冻结 G3C 和 A30_12 观察新增行情。下一次正式复核设在新增 252 个交易日后。",
    ]
    for i, s in enumerate(comments, 16):
        note(w, i, s)
        w.row_dimensions[i].height = 34
    w = tab(
        "主比较",
        "预设判据   /   G3C 减去 F10",
        "原始条件要求年化与夏普均提高、回撤不加深。压力情景只检验夏普差为正。另要求全期校正区间下限大于零。所有条件同时满足才支持升级。",
        ["情景", "期间", "年化差", "夏普差", "回撤差", "回吐率差", "本项判定"],
        [
            [SCENES[r["scenario"]], PERIODS[r["period"]]]
            + nums(r, METRICS)
            + ["通过" if r["passed"] == "True" else "未通过"]
            for r in data("criteria")
        ],
        [None, None] + FORMATS + [None],
        [22, 18, 18, 18, 18, 18, 18],
    )
    for i in range(5, 15):
        w.cell(i, 7).fill = fill("D3F1E8" if w.cell(i, 7).value == "通过" else "FCE1C9")
    note(
        w,
        16,
        "回撤差为正代表组合回撤变浅，回吐率差为负代表回吐比例减少。百分点差以百分比格式显示。",
    )
    note(
        w,
        17,
        "第三轮及前三轮其他参数的筛选影响见「夏普差」。原始全期 G3C 减 F10 调整后的区间为 [−0.801, 1.041]，未通过。",
    )
    w = sheet(
        b,
        "压力对照",
        "压力测试   /   2022 年以来",
        "每一行是一套冻结参数。颜色只在每个矩阵内比较，绿色代表年化或夏普更高，或最大回撤更浅。删股仅作集中度诊断。",
        [16, 31] + [19] * 5,
    )
    from studies.cn_trade.experiments.report_round1 import line

    for j, (f, label, fmt) in enumerate(
        zip(METRICS[:3], LABELS[:3], FORMATS[:3], strict=True)
    ):
        i = 4 + 12 * j
        band(w, i, label, bg=TEAL)
        line(w, i + 1, ["编号", "规则"] + list(SCENES.values()), header=True)
        for n, k in enumerate(CASES, i + 2):
            line(
                w,
                n,
                [k, NAMES[k]] + [float(a[t, k, "post"][f]) for t in SCENARIOS],
                [None, None] + [fmt] * 5,
            )
        shade(w, f"C{i + 2}:G{i + 10}")
    w.freeze_panes = "C4"
    tab(
        "账户明细",
        "全部账户   /   9 种规则 × 5 个情景 × 3 个期间",
        "按情景和期间筛选。回吐率以净利润峰值加权，另列最高收盘价口径和每笔回吐占成本的算术平均。持仓天数为自然日。",
        ["编号", "情景", "期间"]
        + LABELS
        + [
            "收盘价回吐率",
            "平均回吐占成本",
            "平均持有天数",
            "平均仓位",
            "买入数",
            "平仓数",
            "期末持仓",
            "回撤峰值",
            "回撤谷底",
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
        "费用拆分",
        "固定原成交的额外费用与完整账户重跑",
        "中列按原日期、价格基准、成交量和每日权益补扣新增费用，属于估算。重跑列重新计算资金、仓位、信号和权息。相同买入按股票和买入日匹配。",
        [
            "编号",
            "期间",
            "原始年化",
            "仅补扣费用",
            "重跑年化",
            "原买入数",
            "重跑买入数",
            "相同买入",
            "仅原账户",
            "仅重跑账户",
        ],
        [
            [r["case"], PERIODS[r["period"]]]
            + nums(
                r,
                "base same_weights rerun base_buys double_buys common base_only double_only".split(),
            )
            for r in data("cost")
        ],
        [None, None] + [PCT] * 3,
    )
    matched = read(run / "single/G3C_to_V3.csv")
    final = [r for r in matched if r["stage"]]
    w = tab(
        "最后一档",
        "达到浮盈 60% 后   /   8% 回撤与 3 ATR20",
        "固定 G3C 的 193 笔买入，仅显示实际进入最后一档的 16 笔。逐笔收益按各自成本计算，收益差为 V3 减 G3C，不循环占用资金。",
        [
            "股票",
            "买入日",
            "进入末档",
            "G3C 退出",
            "V3 退出",
            "G3C 收益",
            "V3 收益",
            "收益差",
            "G3C 回吐额",
            "V3 回吐额",
        ],
        [
            [r[f] for f in ("symbol", "entry", "stage", "g_exit", "v_exit")]
            + nums(r, ["g_ret", "v_ret", "diff", "g_lost", "v_lost"])
            for r in final
        ],
        [None] * 5 + [PCT] * 3 + [AMT] * 2,
        [17] * 10,
    )
    for i, r in enumerate(final, 5):
        if float(r["diff"]):
            w.cell(i, 8).fill = fill("D3F1E8" if float(r["diff"]) > 0 else "FCE1C9")
    note(
        w,
        22,
        "两组到浮盈 60% 前规则相同。末档把高点的 92% 改为高点减去此前 3 ATR20，退出线只上移。回吐额单位为元。",
    )
    tab(
        "夏普差",
        "同日分块重抽   /   夏普差的 95% 区间",
        "每个期间和块长单独计算。主块长 60 日。普通区间取配对分位数，校正区间同时覆盖已试曲线两两比较的近似误差范围，详见「口径」。",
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
            "净值路径数",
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
        "剔除年度",
        "逐个剔除年度后的夏普   /   原成本",
        "用已有账户剔除该年度日收益后重算夏普，其他年份仍保留原交易和持仓。检查优势是否依赖某个年份。",
        ["期间", "剔除年", "G3C 减 F10"] + list(CASES),
        [
            [PERIODS[r["period"]], r["exclude"], float(r["G3C"]) - float(r["F10"])]
            + nums(r, CASES)
            for r in data("omit")
        ],
        [None, None] + [SR] * 10,
    )
    tab(
        "逐年",
        "自然年度表现   /   原成本",
        "直接列示当年累计收益，2026 年截至 12 月 16 日。各年最大回撤从年初权益计峰，账户全年连续运作。",
        ["编号", "规则描述", "年度", "年内收益", "夏普", "最大回撤"],
        [
            [r["case"], NAMES[r["case"]], r["year"]]
            + nums(r, ["total", "sharpe", "drawdown"])
            for r in data("annual")
        ],
        [None] * 3 + [PCT, SR, PCT],
        [16, 34, 16, 22, 22, 22],
    )
    w = tab(
        "追踪往年第一",
        "每年只用上年底前的历史夏普排名，下一年表现如何？",
        "只在第三轮 41 组内按 2017 年起累计夏普排名。读取获选账户原持仓下一年的表现。候选规则本身受全期数据影响，不能当作独立样本外测试。",
        [
            "观察年",
            "排名截止",
            "入选规则",
            "历史夏普",
            "次年收益",
            "次年夏普",
            "次年回撤",
            "F10 收益",
            "海龟收益",
            "F10 夏普",
            "海龟夏普",
        ],
        [
            [r["year"], r["fit_end"], r["winner"]]
            + nums(r, "fit_sharpe total sharpe drawdown F10 S0 F10_sr S0_sr".split())
            for r in data("selection")
        ],
        [None] * 3 + [SR, PCT, SR, PCT, PCT, PCT, SR, SR],
    )
    note(
        w,
        11,
        "五个观察年入选的都是 A20_12，即最高浮盈达到 20% 后启动 12% 回撤。它在 2022–2024 年收益领先两个参照，随后两个观察年落后。",
    )
    note(
        w,
        12,
        "各年各自观察，2026 年并非完整自然年。此表没有合并净值，也没有假设跨年可以无成本换仓。",
    )
    w = sheet(
        b,
        "口径",
        "样本、规则和未见数据的安排",
        "cn_trade / "
        + run.name
        + "   ·   本轮没有新增未看过的行情。结果只能反映已观察历史下的变化，不能推断未来收益。",
        [17] * 8,
    )
    for i, t in enumerate(
        [
            "基础账户使用沪深 300 历史成分，cap80_v1 每周固定 10 只候选，调出不强平。全期 2,417 个交易日，后段 1,200 日，继承 2021 年底仓位和权益。",
            "初始 1,000 万元人民币，只做多不加仓。收盘突破前 55 日高点后下一可交易开盘买入。按权益 1% 除以信号日此前的 2 ATR20 计算股数并向下取整手。",
            "初始止损始终优先。收盘触及固定止损、移动退出线或跌破原海龟的前 20 日低点时，按各自规则在下一可交易开盘卖出。单边佣金与滑点原为各 5 个基点。",
            "G3C 从买入起允许回撤 18%，最高价相对买价上涨 30% 和 60% 时分别收紧至 12% 和 8%。按权息调整，移动线只上移。A30_12 启动前只用初始止损。",
            "剔除股票按第三轮四个原账户各自净盈利最大的股票取并集，计入期末未平仓估值。各账户都排除相同股票，不补位。仅用于诊断集中度，严禁按事后盈利选股。",
            "年化收益按 252 日复利，夏普按日收益样本标准差年化，无风险利率取零。在各期间内含期初权益计算最大回撤。未完整模拟印花税、其他税费或涨跌停排队。",
            "回吐率为全体已平仓交易回吐总额除以峰值净浮盈总额。峰值取从买入日到卖出前一日的盘中最高价估算净利润、实际平仓净利润与零的最大值。",
            "回吐额为峰值减正的已实现净利润，不再计入本金亏损。考虑分红、股数变化与费用。按平仓日分段，期末未平仓计入权益但不计入回吐。",
            "68 个历史和本轮原成本账户去重后有 56 条路径。按相同交易日循环分块，配对重抽 5,000 次。各次计算所有路径的夏普估计值减原估计值。",
            "取每次夏普误差的最大值减最小值，再取其第 95 百分位作为同时区间半宽。只对已记录规则的比较作近似调整，未覆盖选股搜索、期间筛选或后续数据变化。",
            "本轮预先约定的规则与标准在明细包 source/experiments/round4_plan.md。冻结四项参照，满 252 个后续新交易日再集中复核，保留原持仓和待成交订单。",
        ],
        4,
    ):
        note(w, i, t)
        w.row_dimensions[i].height = 40
    report = run / "CSI300_cap80_round4.xlsx"
    with report.open("xb") as f:
        b.save(f)
    workbook = load_workbook(report, data_only=True)
    assert len(workbook.sheetnames) == 11
    for i, (t, k, p) in enumerate(a, 5):
        r = workbook["账户明细"][i]
        assert r[0].value == k
        for cell, x in zip(r[3:7], nums(a[t, k, p], METRICS), strict=True):
            assert isclose(cell.value, x, abs_tol=1e-12)
    for i, k in enumerate(CASES, 5):
        line = workbook["结论"][i]
        for cell, v in zip(
            line[2:],
            nums(a["base", k, "all"], METRICS) + nums(a["base", k, "post"], METRICS),
            strict=True,
        ):
            assert isclose(cell.value, v, abs_tol=1e-12)
    assert len(final) == 16 and workbook["夏普差"].max_row == 148
    assert all(c.data_type != "e" for w in workbook for row in w for c in row)
    snap(
        run,
        "experiments/report_round1.py",
        "experiments/report_round2.py",
        "experiments/report_round4.py",
    )
    freeze = dict(
        cutoff="2026-12-16",
        new_sessions_before_review=252,
        config=d["config"],
        inputs=json.loads((run / "inputs.json").read_bytes()),
        plan=d["plan"],
        rules={k: d["rules"][k] for k in FROZEN},
        history_hashes=json.loads((run / "controls.json").read_bytes()),
        strategy_hashes={
            p.name: digest(p) for p in (run / "source/strategies").glob("*.py")
        },
    )
    with (run / "forward.json").open("x") as f:
        json.dump(freeze, f, indent=2, ensure_ascii=False)
    print("11 sheets, 540 detailed and 72 summary values checked")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
