"""Export the diagnostic; all PnL comparisons are from the existing round two."""

from pathlib import Path
import sys
from math import isclose
from statistics import quantiles, median
from openpyxl import Workbook, load_workbook
from studies.cn_trade.experiments.prepare_round2 import check, snap
from studies.cn_trade.experiments.report_round1 import (
    read,
    sheet,
    table,
    band,
    TEAL,
    PERIODS,
    SR,
    PCT,
    AMT,
)
from studies.cn_trade.experiments.report_round2 import note
from studies.manage import digest


def main(run):
    check(run)
    obs = read(run / "observations.csv")
    sample = {"first": "买入日", "binding": "移动线首次更高"}
    fields = {
        "atr_multiple": "10% 距离 ÷ ATR20",
        "sigma_multiple": "10% ÷ 日收益标准差",
        "normalized_atr": "ATR20 ÷ 持仓高点",
        "sigma": "20 日收益标准差",
        "initial_pct": "初始止损距离 ÷ 成交价",
    }
    book = Workbook()
    book.remove(book.active)
    w = sheet(
        book,
        "波动尺度",
        "固定 10% 回撤在不同股票上相当于多宽？",
        "原 F10 账户 243 笔买入逐笔重放。每笔在每种观察时点最多记录一次。按买入日分期，各列分位数独立计算。",
        [17, 23, 32, 14, 16, 16, 16],
    )
    data = []
    for r in read(run / "scales.csv"):
        p, t, k = r["period"], r["sample"], r["measure"]
        v = [
            float(x[k])
            for x in obs
            if x["sample"] == t and (p == "all" or x["entry"] >= "2022")
        ]
        q = quantiles(v, n=10, method="inclusive")
        assert len(v) == int(r["n"])
        assert all(
            isclose(float(r[f]), a)
            for f, a in zip(
                ["p10", "median", "p90"], [q[0], median(v), q[-1]], strict=True
            )
        )
        data.append([PERIODS[p], sample[t], fields[k], len(v), q[0], median(v), q[-1]])
    table(
        w,
        ["买入期间", "观察时点", "指标", "笔数", "10分位", "中位数", "90分位"],
        data,
        [],
    )
    for i, v in enumerate(data, 5):
        for j in range(5, 8):
            w.cell(i, j).number_format = (
                AMT if v[2] in list(fields.values())[:2] else PCT
            )
    band(w, 26, "读表提示", bg=TEAL)
    for i, msg in enumerate(
        [
            "移动线为持仓高点 × 90%。初始止损始终优先。124 笔出现过移动线高于初始止损线的情况，106 笔最终以移动退出成交。",
            "高点包含观察日。ATR20 与日收益标准差使用当日之前的有效行情，按权息调整。标准差取 20 个简单日收益率的样本标准差，未年化。",
            "波动倍数用于比较距离。多日从高点回落与单日涨跌的含义不同，不能据此推算触发概率。两类波动指标本身的尺度也不同。",
            "对照页直接引用第二轮既有结果。没有增加新策略、搜索参数或修改冻结规则。",
        ],
        27,
    ):
        note(w, i, msg)
        w.row_dimensions[i].height = 36
    w = sheet(
        book,
        "以往回测",
        "第二轮已测试的三种移动退出",
        "全部保留 2 ATR20 初始止损与相同仓位管理。完整账户从 2017-01-03 连续运行至 2026-12-16，后段继承先前仓位。",
        [24, 18, 17, 15, 16, 16, 16],
    )
    names = dict(S3="高点减 3 ATR20", S4="高点减 4 ATR20", S5="高点回撤 10%")
    table(
        w,
        ["移动退出", "期间", "年化收益", "夏普", "最大回撤", "回吐率", "平仓笔数"],
        [
            [names[r["case"]], PERIODS[r["period"]]]
            + [float(r[f]) for f in ("annual", "sharpe", "drawdown", "ratio", "closed")]
            for r in read(run / "comparators.csv")
        ],
        [None, None, PCT, SR, PCT, PCT],
    )
    for t, label in sample.items():
        w = sheet(
            book,
            label,
            label + "   /   每笔交易的波动数据",
            "10% 的价格距离为持仓高点 × 10%，以当天可观察的 ATR20 和日收益标准差换算。退出原因按最终成交统计，未平仓按期末状态标明。",
            [17, 16, 16, 16, 16, 16, 14, 17, 16, 16, 18],
        )
        reasons = {
            "open": "未平仓",
            "percent_trail": "移动退出",
            "fixed_stop": "初始止损",
        }
        table(
            w,
            [
                "股票",
                "买入日",
                "观察日",
                "持仓高点",
                "初始止损线",
                "10% 移动线",
                "ATR20",
                "日收益标准差",
                "ATR 倍数",
                "标准差倍数",
                "最终退出原因",
            ],
            [
                [
                    x["symbol"],
                    x["entry"],
                    x["day"],
                    float(x["high"]),
                    float(x["fixed"]),
                    0.9 * float(x["high"]),
                    float(x["atr"]),
                    float(x["sigma"]),
                    float(x["atr_multiple"]),
                    float(x["sigma_multiple"]),
                    reasons[x["exit_reason"]],
                ]
                for x in obs
                if x["sample"] == t
            ],
            [None] * 3 + [SR] * 4 + [PCT, AMT, AMT],
        )
    path = run / "cap80_volatility_scale.xlsx"
    with path.open("xb") as f:
        book.save(f)
    c = load_workbook(path, data_only=True)
    assert [x.max_row for x in c] == [30, 10, 247, 128]
    assert all(v.data_type != "e" for x in c for r in x for v in r)
    snap(
        run,
        "experiments/report_volatility_scale.py",
        "experiments/report_round1.py",
        "experiments/report_round2.py",
    )
    dst = Path("/mnt/data/cn_trade") / run.name
    dst.mkdir(parents=True, exist_ok=False, mode=0o700)
    with (dst / path.name).open("xb") as f:
        f.write(path.read_bytes())
    assert digest(path) == digest(dst / path.name)
    print("All 60 quantiles checked, 4 sheets verified", dst / path.name)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
