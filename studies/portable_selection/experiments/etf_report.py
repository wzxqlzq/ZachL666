"""Publish the two cutoff dates and annual ETF comparison without changing the live ledger."""

from pathlib import Path
from datetime import date
import shutil
import sys
import numpy as np
from openpyxl import Workbook, load_workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.chart.axis import DateAxis
from openpyxl.styles import Font, PatternFill
from studies.manage import digest
from .common import guard, read, seal, dump, ID, ROOT
from .paper_sheet import _sheet, PCT, SHARPE
from .etf_match import BASE

LOCK = {
    "079": "49ce12857e94e5732f6d70bf47c651f18cf956cb0273c800256784448bb786dd",
    "080": "f1e035c9e130205cf66ddc4d9ac34c3e0a68615417395ec02b209fb31be6cdf1",
    "081": "2ad6b4b262554a90a7c193dc058d0e483218b1dbbc4c7e2b6a1de18ffd8f303d",
    "075": "76f18b653ed23da71fb7a60c0f1af5f2aca9ed9370a0fc222cd17d4b2f58d9fc",
}
NAMES = {
    "guard02": "主策略 · 限价 2%",
    "auction": "策略 · 竞价基础",
    "510500": "510500 · 含分红",
    "510500_cost": "510500 · 现金到账复投",
}


def run(root, storage, base):
    guard(root)
    assert (
        storage.resolve() == ROOT.resolve() and base.resolve() == Path("/mnt/data") / ID
    )
    for k, h in LOCK.items():
        assert seal(storage / k) == h
    dump(root / "locks.json", LOCK)
    a, b = storage / "079", storage / "080"
    daily = read(b / "curves.csv")
    assert daily[:2364] == read(a / "curves.csv")
    bars = np.load(a / "etf.npy")
    q = (storage / "081/qt.txt").read_text(encoding="gb18030").split("~")
    assert (
        q[2] == "510500"
        and q[30].startswith("20261221")
        and [float(q[i]) for i in (5, 33, 34, 3)] == bars[-1].tolist()
    )
    data = {
        (x["period"], x["asset"]): x
        for src in (a, b)
        for x in read(src / "metrics.csv")
    }
    values = {k: np.array([BASE] + [float(x[k]) for x in daily]) for k in NAMES}
    idx = {x["day"]: i for i, x in enumerate(daily)}
    assert len(idx) == 2420
    for (period, k), x in data.items():
        if period.startswith("restart"):
            continue
        path = values[k][idx[x["first"]] : idx[x["last"]] + 2]
        r = path[1:] / path[:-1] - 1
        assert len(r) == int(x["n"])
        np.testing.assert_allclose(
            [
                np.prod(1 + r) - 1,
                np.expm1(np.log1p(r).mean() * 252),
                r.mean() / r.std(ddof=1) * np.sqrt(252),
                max(1 - path / np.maximum.accumulate(path)),
            ],
            [float(x[s]) for s in ["total", "cagr", "sharpe", "mdd"]],
            rtol=1e-10,
        )
    wb = Workbook()
    wb.remove(wb.active)
    main = []
    for period in ["main", "extended"]:
        for k, name in NAMES.items():
            x = data[period, k]
            main.append(
                (
                    name,
                    x["last"],
                    *[float(x[s]) for s in ["total", "cagr", "sharpe", "mdd", "vol"]],
                    float(x["edge"]) if k in ("guard02", "auction") else None,
                    1000 * (1 + float(x["total"])),
                )
            )
    ws = _sheet(
        wb,
        "收益对比",
        "沪深 300 周选八只    /    中证 500 ETF 南方",
        "2017-01-03 起    ·    同期各投入 1,000 万元    ·    上半区沿用原回测截止日，下半区连续持仓至模拟盘建账日",
        [
            "账户",
            "截至",
            "累计收益",
            "年化收益",
            "夏普",
            "收盘回撤",
            "年化波动",
            "累计收益差",
            "期末万元",
        ],
        [27, 16, 15, 15, 11, 15, 15, 16, 16],
        main,
        {3: PCT, 4: PCT, 5: SHARPE, 6: PCT, 7: PCT, 8: PCT, 9: "#,##0.00"},
        [
            "策略收益均已扣模拟成本。累计收益差按策略累计收益减去含分红 ETF 累计收益计算。数据为历史回放，未计入模拟盘业绩。",
            "主基准按首日开盘价买入，按收盘价计值，2022 年份额拆分已计入。除息日按收盘价将分红复投，允许零碎份额，不扣额外交易费。",
            "现金到账复投为敏感性检查。按百份买入，计万五佣金且最低 5 元、万五滑点，分红到账后的下一交易日开盘复投，期末均不强制卖出。",
            "两种方法的再投资日期及价格不同。夏普取零无风险利率，252 个交易日年化，回撤为区间内最大收盘回撤幅度。",
        ],
        [0, 4],
    )

    def interval(period, title):
        x = data[period, "guard02"]
        u, v, w = [
            float(data[period, k]["total"]) for k in ("guard02", "auction", "510500")
        ]
        return (
            title,
            x["first"],
            x["last"],
            u,
            v,
            w,
            u - w,
            float(x["mdd"]),
            float(data[period, "510500"]["mdd"]),
        )

    dates = [interval(str(y), str(y)) for y in range(2017, 2026)] + [
        interval("from2026-01-01", "2026 年至建账日")
    ]
    dates += [
        interval(k, t)
        for k, t in [
            ("since2025", "近段 · 原截止日"),
            ("from2025-01-01", "近段 · 延长后"),
            ("from2026-09-25", "新增 56 日"),
        ]
    ]
    wins = sum(x[6] > 0 for x in dates[:9])
    assert wins == 6
    _sheet(
        wb,
        "分年与近段",
        "分年度与不同截止日    /    累计收益",
        "沿用已有持仓    ·    各段累计收益从上一交易日收盘起计    ·    2017 年首段从初始资金起计",
        [
            "区间",
            "首日",
            "末日",
            "主策略",
            "竞价基础",
            "510500 含分红",
            "主策略收益差",
            "主策略回撤",
            "ETF 回撤",
        ],
        [23, 16, 16, 15, 15, 18, 17, 15, 15],
        dates,
        {i: PCT for i in range(4, 10)},
        [
            "2017 至 2025 九个完整自然年，主策略六年领先、三年落后。2026 年尚未结束。回撤按各段起点净值重新计算。",
            "2025 年初起算，延长最后 56 个交易日后相对收益由负转正。各区间有重叠，不能按独立样本计数。",
            "主动策略主要选自沪深 300，两边股票暴露和仓位不同，收益差同时包含风格、现金比例与交易规则的影响。",
        ],
        [10, 11, 12],
    )
    ws = wb.create_sheet("日净值")
    ws.freeze_panes = "B2"
    ws.sheet_view.showGridLines = False
    ws.append(
        [
            "交易日",
            "主策略 · 限价 2%",
            "策略 · 竞价基础",
            "510500 · 含分红",
            "510500 · 现金到账复投",
        ]
    )
    for c in ws[1]:
        c.fill = PatternFill("solid", fgColor="14324A")
        c.font = Font(color="FFFFFF", bold=True)
        ws.column_dimensions[c.column_letter].width = 26
    ws.row_dimensions[1].height = 25
    for j, x in enumerate(daily, 2):
        ws.append([date.fromisoformat(x["day"]), *[float(x[k]) / BASE for k in NAMES]])
        for c in ws[j][1:]:
            c.number_format = "0.0000"
    ws.auto_filter.ref = ws.dimensions
    graph = wb.create_sheet("净值图", 1)
    graph.sheet_view.showGridLines = False
    graph["B2"] = "历史累计净值 · 首日开盘前归一为 1，按每日收盘计值"
    graph["B2"].font = Font(size=15, bold=True, color="14324A")
    for pos, lo, title in [
        ("B4", 2, "全期至 2026 年 12 月 21 日"),
        ("B24", idx["2025-01-02"] + 1, "2025 年起的净值走势 · 纵轴仍为全期净值"),
    ]:
        chart = LineChart()
        chart.title = title
        chart.height = 9
        chart.width = 25
        chart.legend.position = "b"
        chart.x_axis = DateAxis(
            axId=10,
            crossAx=100,
            numFmt="yyyy-mm",
            majorTimeUnit="months",
            majorUnit=12 if lo == 2 else 3,
        )
        chart.y_axis.crossAx = 10
        chart.add_data(
            Reference(ws, min_col=2, max_col=4, min_row=lo, max_row=len(daily) + 1)
        )
        from openpyxl.chart.series import SeriesLabel

        for series, k, c in zip(
            chart.series, list(NAMES)[:3], ["006E68", "8195B3", "C06318"], strict=True
        ):
            series.tx = SeriesLabel(v=NAMES[k])
            series.graphicalProperties.line.solidFill = c
            series.graphicalProperties.line.width = 21000
            series.smooth = False
        chart.set_categories(
            Reference(ws, min_col=1, min_row=lo, max_row=len(daily) + 1)
        )
        graph.add_chart(chart, pos)
    graph.sheet_view.zoomScale = 85
    _sheet(
        wb,
        "核验记录",
        "口径与核验    /    510500.SH",
        "冻结主账户 30A-26-VH_n8     ·     仅历史对照，未重选参数或更改 075 模拟账户",
        ["检查对象", "记录", "详情"],
        [29, 51, 68],
        [
            (
                "原比较期",
                "2017-01-03 至 2026-09-24",
                "2,364 日，原策略两套成交日净值与委托摘要逐一复现",
            ),
            (
                "延长比较期",
                "2017-01-03 至 2026-12-21",
                "2,420 日，连续持仓追加 56 日，未拼接空仓账户",
            ),
            (
                "场内价格",
                "本地 etf_daily 与新浪不复权日线",
                "原 2,364 日开高低收一致，新增日期用新浪，末日另核腾讯",
            ),
            (
                "份额拆分",
                "2022-08-26 收盘后每份变为 1.14539 份",
                "2022-08-29 起按新份额及实际场内价计值",
            ),
            (
                "现金分红",
                "2024-05-17 与 2025-01-16",
                "除息日每份分别派 0.087 元、0.091 元",
            ),
            (
                "现金分红",
                "2026-01-16 与 2026-07-15",
                "除息日每份分别派 0.062 元、0.149 元",
            ),
            (
                "基金信息",
                "上交所基金档案",
                "https://www.sse.com.cn/assortment/fund/list/etfinfo/basic/index.shtml?FUNDID=510500",
            ),
            (
                "分红明细",
                "天天基金 · 南方中证 500 ETF",
                "https://fundf10.eastmoney.com/fhsp_510500.html",
            ),
            (
                "拆分公告",
                "南方基金 · 上交所披露",
                "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2022-08-23/510500_20220823_1_aMMa3ZNB.pdf",
            ),
        ],
        {},
        [
            "本工作簿是对已有研究的事后复核。原股票池和策略使用了历史研究结果，不能直接当作独立样本外业绩。"
        ],
    )
    for i in (11, 12, 13):
        cell = wb["核验记录"].cell(i, 3)
        cell.hyperlink = cell.value
        cell.value = "打开原始页面"
        cell.style = "Hyperlink"
    path = root / "主策略与中证500ETF.xlsx"
    with path.open("xb") as f:
        wb.save(f)
    test = load_workbook(path)
    assert (
        test["日净值"].max_row == 2421
        and len(test["净值图"]._charts) == 2
        and len(test.worksheets) == 5
    )
    assert abs(test["收益对比"]["C5"].value - 4.376057238716003) < 1e-12
    test.close()
    dest = base / root.name
    dest.mkdir(parents=True, exist_ok=False)
    with path.open("rb") as src, (dest / path.name).open("xb") as out:
        shutil.copyfileobj(src, out)
    assert digest(path) == digest(dest / path.name)
    print("ok", dest, wins, digest(path))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
