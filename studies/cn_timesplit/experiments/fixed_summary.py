"""Read only sealed accounts for the fixed parameter report."""

import sys
from pathlib import Path
from shutil import copyfileobj
from zipfile import ZipFile, ZIP_DEFLATED
import gzip
import json
from hashlib import sha256
import numpy as np
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter as col
from openpyxl.chart import LineChart, Reference

from studies import mining
from .base import ID, ROOT, load, read, digest, dump, write, guard, REF
from .run import CASES, perf
from .fixed_setup import KEY


def validate(directory):
    scope = mining.opened(ID, directory.name)
    assert scope["round"] in (KEY, "turtle_heat", "turtle_sleeves")
    mining.check_pin(
        ID, scope["round"], directory.name + ".next", directory / "decision.json"
    )
    dec = load(directory / "decision.json")
    evidence = load(directory / "evidence.json")
    assert digest(directory / "evidence.json") == dec["evidence_sha256"]
    assert digest(directory / "scope.json") == evidence["scope_sha256"]
    assert all(dec[k] == v for k, v in mining.decide(scope, evidence).items())
    table = read(directory / "accounts.csv")
    with np.load(directory / "curves.npz") as arr:
        for r in table:
            if r["segment"].endswith("_cost"):
                continue
            x = arr[r["segment"] + "_" + r["k"]][CASES.index(r["mode"])]
            assert sha256(x.tobytes()).hexdigest() == r["nav_hash"]
            assert all(abs(float(r[k]) - v) < 1e-10 for k, v in perf(x).items())
            if r["k"] not in ("B", "C") and r["segment"] != "early":
                a = evidence["segments"][r["segment"]]["accounts"][r["k"]][r["mode"]]
                assert np.array_equal(a["nav"], x[1:]) and int(r["fills"]) == a["fills"]
    return scope, dec


STAGE = dict(
    train="训练",
    train_cost="训练成本翻倍",
    validation="验证",
    test="历史测试",
    test_cost="测试成本翻倍",
    full="全程风险",
    early="提前起跑",
)
MODE = dict(auction="集合竞价", guard02="限价上浮2%", ETF="含息参照")
NAMES = dict(baseline="原 A", B="原 B", C="原 C", **{"510500": "中证500 ETF"})


def alias(name):
    return NAMES.get(name, name)


def sheet(book, title, columns, rows):
    ws = book.create_sheet(title)
    ws.freeze_panes = "C2"
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 88
    cols = [f.split("/") for f in columns.split()]
    for i, r in enumerate([None, *rows], 1):
        ws.row_dimensions[i].height = 28 if i == 1 else 22
        for j, (k, label, kind) in enumerate(cols, 1):
            if i == 1:
                value = label
                ws.column_dimensions[col(j)].width = 21 if kind == "t" else 15
            else:
                value = r[k]
                if k == "mode":
                    value = MODE[value]
                if k in ("k", "other"):
                    value = alias(value)
                if k == "segment":
                    value = STAGE[value]
                if kind in ("s", "p", "i", "y", "f"):
                    value = float(value)
                if k == "stable":
                    value = {"True": "通过", "False": "否决"}[value]
            c = ws.cell(i, j, value)
            c.alignment = Alignment(horizontal="center", vertical="center")
            bg = "133449" if i == 1 else ("E5F2F3" if i % 2 == 0 else "FFFFFF")
            if i != 1 and k in ("dd", "cost_dd") and value > 0.3:
                bg = "FFD6BE"
            c.fill = PatternFill("solid", fgColor=bg)
            c.font = Font(
                name="Microsoft YaHei",
                size=10,
                bold=i == 1,
                color="FFFFFF" if i == 1 else "143A52",
            )
            if i > 1:
                c.number_format = dict(
                    s="0.000", p="0.00%", i="#,##0", y="0", f="0.00E+00"
                ).get(kind, "General")
    ws.auto_filter.ref = ws.dimensions
    return ws


def chart(book, d, winner):
    scope = load(d / "scope.json")
    days = scope["dates"]["test"]
    ws = book.create_sheet("测试净值")
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 80
    for j in range(1, 12):
        ws.column_dimensions[col(j)].width = 18
    days = ["起始现金"] + days
    last = [
        i for i, d in enumerate(days) if i == len(days) - 1 or days[i + 1][:7] != d[:7]
    ]
    nav = np.load(d / "curves.npz")
    for j, m in enumerate(CASES):
        data = [
            *[
                (name, nav["test_" + key][j] / 1e7)
                for name, key in (
                    ("新方案", winner),
                    ("原 A", "baseline"),
                    ("原 B", "B"),
                    ("原 C", "C"),
                )
            ],
            ("中证500 ETF", np.load(d / "benchmark.npy")),
        ]
        start = 2 + j * 5
        for i, k in enumerate(last, 26):
            ws.cell(i, 1, days[k][:7])
        for ix, (name, path) in enumerate(data, start):
            ws.cell(24, ix, MODE[m])
            ws.cell(25, ix, name)
            for i, k in enumerate(last, 26):
                ws.cell(i, ix, float(path[k])).number_format = "0.000"
        graph = LineChart()
        graph.width = 19
        graph.height = 11
        graph.title = MODE[m] + " · 历史测试月末净值"
        graph.legend.position = "b"
        graph.x_axis.tickLblSkip = 12
        graph.add_data(
            Reference(
                ws, min_col=start, max_col=start + 4, min_row=25, max_row=25 + len(last)
            ),
            titles_from_data=True,
        )
        graph.set_categories(
            Reference(ws, min_col=1, min_row=26, max_row=25 + len(last))
        )
        for s, color in zip(
            graph.series,
            ["00685A", "DC7733", "54708B", "824DA3", "928675"],
            strict=True,
        ):
            s.graphicalProperties.line.solidFill = color
            s.smooth = False
        graph.series[0].graphicalProperties.line.width = 33000
        ws.add_chart(graph, "G1" if j else "A1")
    nav.close()


def continuation(test, winner):
    """Compare a cold start against the same dates sliced out of full history."""
    windows = load(test / "scope.json")["dates"]
    k = windows["full"].index(windows["test"][0])
    assert windows["full"][k:] == windows["test"]
    result = []
    records = read(test / "accounts.csv")
    with np.load(test / "curves.npz") as x:
        for m, mode in enumerate(CASES):
            for tag, label, lo in (("test", "空仓新开", 0), ("full", "延续持仓", k)):
                a = next(
                    r
                    for r in records
                    if (r["k"], r["segment"], r["mode"]) == (winner, tag, mode)
                )
                path = test / tag / (winner + "_" + mode)
                with gzip.open(str(path) + ".json.gz") as f:
                    tape = f.read()
                assert sha256(tape).hexdigest() == a["order_hash"]
                assert sum(
                    o["qty"] > 0 for orders in json.loads(tape).values() for o in orders
                ) == int(a["fills"])
                with gzip.open(str(path) + "_daily.json.gz") as f:
                    legs = json.load(f)
                for part in legs.values():
                    assert [r["day"] for r in part] == windows[tag]
                    assert all(
                        abs(r["cash"] + r["receivable"] + r["mv"] - r["nav"]) < 1e-5
                        for r in part
                    )
                nav = x[tag + "_" + winner][m]
                anav = np.r_[4e6, [r["nav"] for r in legs["A"]]]
                cnav = np.r_[6e6, [r["nav"] for r in legs["C"]]]
                assert np.array_equal(anav + cnav, nav)
                result.append(
                    dict(
                        mode=mode,
                        method=label,
                        a_start=anav[lo] / nav[lo],
                        a_end=anav[-1] / nav[-1],
                        **perf(nav[lo:]),
                    )
                )
    return result


def build(dst, train, validation, test, winner, carry):
    b = Workbook()
    b.remove(b.active)
    allrows = [r for f in (train, validation, test) for r in read(f / "accounts.csv")]
    main = [
        r
        for s in ("train", "validation", "test", "full", "early", "test_cost")
        for k in (winner, "baseline", "B", "C")
        for r in allrows
        if r["k"] == k and r["segment"] == s
    ]
    key = "k/方案/t mode/成交机制/t "
    pos = "segment/区间/t " + key
    perfcols = (
        "cagr/年化收益/p sharpe/净夏普/s dd/最大回撤/p total/区间收益/p vol/年化波动/p "
    )
    details = "exposure/平均持仓/p max_weight/最大单股/p turnover/年换手/p orders/委托/i fills/成交/i unfilled/未成交/i partial/部分成交/i fees/成本元/i approx/代理权益/i max_error/核账差元/f start/开始/t end/截止/t"
    sheet(b, "主结果", pos + perfcols + details, main)
    chart(b, test, winner)
    sheet(
        b,
        "2020起点对比",
        "method/起跑方式/t mode/机制/t a_start/期初A占比/p a_end/期末A占比/p "
        + perfcols,
        carry,
    )
    sheet(b, "同期基准", key + perfcols, read(test / "benchmark.csv"))
    sheet(
        b,
        "夏普差与同时区间",
        "k/候选/t other/对照/t mode/机制/t delta/候选减对照/s low/95%下界/s high/95%上界/s",
        read(test / "comparison.csv"),
    )
    sheet(b, "验证入围", key + perfcols + details, read(validation / "accounts.csv"))
    stable = "k/方案/t sharpe/较低夏普/s dd/较深回撤/p neighbours/邻点数/i qualified/合格邻点/i median/邻点中位/s low/邻点最低/s high/邻点最高/s cost_sharpe/加倍夏普/s cost_dd/加倍回撤/p min_fills/成交至少/i stable/稳定性/t"
    sheet(b, "相邻参数", stable, read(train / "stability.csv"))
    sheet(
        b,
        "训练与压力",
        key.replace("k/", "segment/情形/t k/") + perfcols + details,
        read(train / "accounts.csv"),
    )
    sheet(
        b,
        "训练内检查",
        "year/次年/y "
        + key
        + "selected/选中/i fit_end/窗口截止/t fit_sharpe/窗口夏普/s fit_dd/窗口回撤/p "
        + perfcols,
        read(train / "folds.csv"),
    )
    sheet(
        b,
        "逐年表现",
        pos + "year/年份/y total/当期收益/p sharpe/夏普/s dd/年内回撤/p vol/年化波动/p",
        [
            r
            for f in (train, validation, test)
            for r in read(f / "annual.csv")
            if r["k"] in (winner, "baseline", "B", "C")
        ],
    )
    sheet(
        b,
        "回撤和恢复",
        pos
        + "drawdown/最大回撤/p peak/前高日期/t bottom/低点/t recovery/恢复日/t worst/最差252日/p positive/252日盈利率/p",
        [
            r
            for f in (train, validation, test)
            for r in read(f / "risk.csv")
            if r["k"] in (winner, "baseline", "B", "C")
        ],
    )
    sheet(
        b,
        "分账与重叠",
        pos
        + "a_start/A初始/p a_end/A期末/p a_min/A最低/p a_max/A最高/p overlap_days/同股持有天数/i opposite/同股反向次数/i a_final/A期末元/i c_final/C期末元/i",
        [r for f in (train, validation, test) for r in read(f / "mix.csv")],
    )
    sheet(b, "首轮81组", stable, read(ROOT / "044/stability.csv"))
    sheet(
        b,
        "首轮验证与淘汰",
        pos + perfcols + details,
        [r for s in ("045", "046") for r in read(ROOT / s / "accounts.csv")],
    )
    sheet(b, "风险预算5组", stable, read(ROOT / "047/stability.csv"))
    sheet(
        b,
        "风险预算干预",
        pos + "limited/限仓次数/i reductions/减仓次数/i sold/减仓金额元/i",
        read(ROOT / "047/budget.csv"),
    )
    with dst.open("xb") as f:
        b.save(f)
    book = load_workbook(dst)
    assert len(book.sheetnames) == 16 and len(book["测试净值"]._charts) == 2
    assert book["相邻参数"].max_row == 4 and book["训练与压力"].max_row == 25
    assert book["首轮81组"].max_row == 82 and book["风险预算5组"].max_row == 6
    for i, r in enumerate(main, 2):
        assert abs(book["主结果"].cell(i, 5).value - float(r["sharpe"])) < 1e-9
    book.close()
    return main


def table(items):
    lines = [
        "|区间或方案|成交机制|年化收益|净夏普|最大收盘回撤|累计收益|",
        "|---|---|---:|---:|---:|---:|",
    ]
    for name, r in items:
        lines.append(
            f"|{name}|{MODE[r['mode']]}|{float(r['cagr']):.2%}|{float(r['sharpe']):.3f}|{float(r['dd']):.2%}|{float(r['total']):.2%}|"
        )
    return "\n".join(lines)


def note(root, main, carry, paper):
    test = ROOT / "050"
    comparison = read(test / "benchmark.csv")
    days = load(test / "scope.json")["dates"]["test"]
    assert len(days) == 1633
    text = f"""# 沪深 A 股海龟 · 2026-12-22 固定参数评审

**结论为启动独立模拟观察，冻结 Mix40。** 在 30% 最大收盘回撤约束下，按两套机制中较低的净夏普筛选。原 A、B、C 保留作对照。三次登记合计 89 个新增候选，前两轮否决。第三轮考察的是已有 A、C 规则的初始资金分配。历史测试沿用固定日历，过去研究看过相同年份，且后两次登记时已知较早轮次的结果。历史表现可能受多次选择影响。

## 1　冻结的组合

每个成交机制单独用 1,000 万元模拟，各分配一次。A 400 万，C 600 万。其后按各自权益复投，无资金互转、订单合并或定期调回。金额均为模拟初值。

|子账户|每周候选|首仓资金硬上限|单笔初始风险上限|初始止损|跟踪回撤|
|---|---:|---:|---:|---:|---:|
|A|8|30%|1.00%|2 倍 ATR|12%|
|C|10|12%|0.35%|3 倍 ATR|10%|

限额以本子账户权益为分母。A 还有按 ATR 比例调整的单股市值上限 23% 至 29%，新开仓再减 2 个百分点，组合止损距离预算 10%，超限触发减仓。C 不另设组合预算。两者均为单次入场，未启用阶梯加仓。

每周按当时有效的沪深300成分，使用前一交易日及以前的信息。40 日 ATR 占比越低、越接近百日高点、60 日回撤均方根越小越优，名次权重依次为 10、4、4。先取前 30，再按 60 日收益相关性不超过 0.80 依序选取，若无人合格则选最大相关性最低者。A 用前 8 只，C 用 10 只。两组可能同时持有同股。

收盘严格突破此前 55 个交易日最高价才发信号，止损距离用信号日前 20 个交易日的 ATR。盘前按可用现金、参考价、保护价和整手约束定量。集合竞价基础版与买入参考价上浮 2% 限价版平行核算，符合条件时按实际开盘价模拟成交。遵守 T+1、涨停拒买和跌停拒卖等限制。万五佣金每笔最低 5 元，另计万五滑点、印花税及过户费。成本压力将佣金率、最低佣金和滑点翻倍。

## 2　按登记顺序逐段验收

{table((STAGE[r["segment"]], r) for r in main if r["k"] == "Mix40")}

训练为 2010-11-08 至 2015-12-31，验证为 2016-01-04 至 2019-12-31，历史测试为 {days[0]} 至 {days[-1]}。各段独立从现金启动。全程独立从 2010-11-08 连续运行到共同截止日，提前起跑从 2010-07-05 开始。全程不拼接各段收益。年化按 252 日，夏普按扣费后日收益样本标准差计算，无风险利率取零。

- 044–046 在 81 个突破、止损、跟踪和风险组合中，验证选出 65 日突破、3 倍 ATR、9% 跟踪和 0.40% 风险。测试净夏普 0.638 / 0.630，低于本次预先设定的 0.80 门槛，终止，未递补。
- 047 在原 B 上试 3% 至 7% 组合风险预算。3% 档训练较低夏普为负，4% 至 7% 档翻倍成本回撤超限，全部训练否决。
- 048–050 只改变 A 的初始比例，40%、50%、60% 都通过训练。验证较低夏普依次为 1.175967、1.175759、1.155400。40% 与 50% 差距仅 0.000208。按登记排序锁定 40% 后只测试这一档。三个对照不参与晋级。

## 3　历史测试的代价与收益

{table((alias(r["k"]), r) for r in comparison)}

中证500 ETF 为 510500 含息同期参照。A 的测试净夏普最高，但两轨全程回撤达 37.24% 和 35.16%。B 在 7 月提前起跑时回撤为 30.50% 和 30.68%。C 全程回撤仅 17.42% 和 16.84%，净夏普 0.898 和 0.897。Mix40 的优势体现在兼顾全程回撤和夏普，若只看较近年份表现会落后于 A 和 B。

对历史测试做 5,000 次同步 60 日循环分块，计算 6 个夏普差的同时 95% 区间。两轨相对 A 的区间全为负，相对 B 都含零，相对 C 都为正。区间只覆盖列出的比较，未校正历次选题和已见样本。详情见工作簿的「夏普差与同时区间」。

## 4　长期运行对起点敏感

{table((r["method"], r) for r in carry)}

封存后另从全程净值截取同一测试期，以 2019 年末权益重设比较起点，保留原持仓和资金比例。延续持仓时 A 的起始比重分别仅为 {carry[1]["a_start"]:.2%} 和 {carry[3]["a_start"]:.2%}。这一诊断不参与选参。全程最大回撤从 2013-02-05 前高到 2014-05-20 谷底，2014-11-12 才恢复。最差滚动 252 日约为 −18.84% 和 −17.95%。

空仓启动的历史测试中，A 权重最后为 58.15% 和 60.58%。1,633 个交易日中，两轨分别有 1,502 和 1,497 天持有至少一只相同股票，各有 1 次同股同日反向成交。合并后最大单股权重 19.53% 和 21.21%。两本账都使用沪深300，分散程度有限。日线无法还原竞价排队和两账共用流动性。早期权益处理及税费存在近似，收盘回撤约束不能保证未来或盘中损失上限。

## 5　模拟盘交接

053 为观察登记，{paper.name} 为独立前向账本的预热状态。已核对 2026-12-22 的 300 只成分股及两源开高低收。交易日数、持仓、信号、委托和成交均为零，旧账户保持原样。观察期从 2026-12-23 到 2027-12-23，首日收盘才可产生首个信号。每月核对，每轨至少 30 笔模拟成交，期满双轨回撤不超 30% 且扣费夏普均为正才进入评审。样本不足继续观察，期间参数冻结。

在项目根目录手动执行第一笔收盘记账的命令为 `bash studies/cn_timesplit/mix_close.sh {paper.name} 2026-12-23`。仅在对应交易日北京时间 16 点后使用。以后须明确指定上一次成功的模拟编号和当日日期。没有后台定时服务或券商连接。换样、停牌缺数、无法解释的权益调整、漏日或核账异常时停止写入有效账本，先保留证据并复核。任一机制收盘回撤超过 30% 时暂停后续新增风险。合成验证 056 与正式账户隔离。

工作簿列出 16 张明细表和两张月末净值图。审计包包含登记、阶段判定、净值、固定代码副本、模拟预热及测试记录。完整原始数据和早期试验逐笔订单留在本地，未打入审计包。
"""
    with (root / "Mix40.md").open("x", encoding="utf-8") as f:
        f.write(text)


def publish(root, paper):
    guard(root, REF)
    scopes = {}
    for i, status in enumerate(
        ("pass", "pass", "reject", "reject", "pass", "pass", "pass"), 44
    ):
        d = ROOT / f"{i:03}"
        sc, dec = validate(d)
        assert dec["status"] == status and not dec["duplicates"]
        scopes[d.name] = dict(
            stage=sc["stage"],
            status=status,
            selected=dec["selected"],
            sealed=dec["sealed"],
            sha256=digest(d / "decision.json"),
        )
    assert scopes["050"]["selected"] == ["Mix40"]
    ticket = mining.opened(ID, "053")
    assert ticket["previous"] == "050" and ticket["candidates"] == ["Mix40"]
    assert ticket["registration"] == mining.registration(ID, "turtle_sleeves")
    for f, h in load(paper / "paper.sha256.json").items():
        assert digest(paper / f) == h
    state = load(paper / "paper.json")
    assert (
        state["sessions"] == 0
        and state["mode"] == "warmup"
        and state["registration"] == "053"
    )
    assert all(digest(root / "source" / f) == h for f, h in state["code"].items())
    assert set(state["accounts"]) == set(CASES)
    for a in state["accounts"].values():
        assert a["total"] == 10000000 and not a["fills"]
        assert all(
            not v["positions"] and not v["orders"] and not any(v["signals"].values())
            for v in a["parts"].values()
        )
    assert "51 passed" in (ROOT / "056/pytest.log").read_text()
    assert (ROOT / "056/smoke.log").read_text().count(" OK") == 4
    carry = continuation(ROOT / "050", "Mix40")
    write(root / "carry.csv", carry)
    dump(root / "checked.json", scopes)
    main = build(
        root / "Mix40.xlsx", ROOT / "048", ROOT / "049", ROOT / "050", "Mix40", carry
    )
    note(root, main, carry, paper)
    study = Path("studies") / ID
    with ZipFile(
        root / "audit.zip", "x", compression=ZIP_DEFLATED, compresslevel=5
    ) as z:
        for folder in [ROOT / f"{i:03}" for i in range(43, 58)]:
            for f in sorted(folder.iterdir()):
                if f.is_file() and f.suffix in (
                    ".log",
                    ".json",
                    ".csv",
                    ".npz",
                    ".npy",
                ):
                    z.write(f, str(f.relative_to(ROOT)))
        for f in sorted((ROOT / "050").glob("*/Mix40_*.json.gz")):
            z.write(f, str(f.relative_to(ROOT)))
        for f in [
            study / "README.md",
            study / "mix_close.sh",
            Path("studies/MINING.md"),
            Path("studies/mining.py"),
            Path("studies/manage.py"),
            *sorted((study / "mining").rglob("*")),
        ]:
            if f.is_file():
                z.write(f)
        for f in sorted((root / "source").glob("*")):
            if f.name.startswith("mix_") or f.name == "fixed_summary.py":
                z.write(f, "paper_and_report/" + f.name)
        for d in ("044", "047", "050"):
            for f in sorted((ROOT / d / "source").rglob("*.py")):
                z.write(f, str(f.relative_to(ROOT)))
        for f in ("checked.json", "run.json", "carry.csv", "Mix40.md", "config.json"):
            z.write(root / f, "report/" + f)
    with ZipFile(root / "audit.zip") as z:
        assert z.testzip() is None and len(set(z.namelist())) == len(z.namelist())
    files = [root / name for name in ("Mix40.md", "Mix40.xlsx", "audit.zip")]
    hashes = {f.name: digest(f) for f in files}
    dump(root / "sha256.json", hashes)
    out = Path("/mnt/data") / ID / root.name
    out.mkdir(parents=True, exist_ok=False)
    for f in [*files, root / "sha256.json"]:
        with f.open("rb") as src, (out / f.name).open("xb") as dst:
            copyfileobj(src, dst)
        assert digest(f) == digest(out / f.name)
    print(out, hashes, flush=True)


if __name__ == "__main__":
    publish(Path(sys.argv[1]), ROOT / sys.argv[2])
