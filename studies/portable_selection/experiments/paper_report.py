"""Reconcile and export the immutable launch record. No vendor data caches included."""

from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import shutil
import sys
import numpy as np
from openpyxl import load_workbook
from studies.manage import digest
from .common import read, load, guard, seal, dump, ID, CODE, ROOT
from .paper_sheet import build
from .paper_session import previous
from .paper_stress import KEY
from .cn_analysis import MODES

PINS = {
    "063": "905ec9b182aee320d74a41cd3548759d0ea96705c317d9d050933152691dd41e",
    "067": "8b3a8c0f46bad955a1b9f62a33630221442e1fef8dde0994069eadff9c592ae4",
    "069": "ac270c046aec0b870f4c15adadc0f4327ad3af5537d91e113883765324422c4f",
    "070": "bbeeea8295569cb961c0c29ab94399f50676f469fada36771e238101b7372627",
    "074": "a2fce363e72e8e250b2fbda7d16efc3d63dda0bcfa56b136ce447014e1643a55",
    "075": "76f18b653ed23da71fb7a60c0f1af5f2aca9ed9370a0fc222cd17d4b2f58d9fc",
}


def exclusive(src, dest):
    with src.open("rb") as a, dest.open("xb") as b:
        shutil.copyfileobj(a, b)
    assert digest(src) == digest(dest)


def run(root, storage, base):
    guard(root)
    assert (
        storage.resolve() == ROOT.resolve() and base.resolve() == Path("/mnt/data") / ID
    )
    for num, pin in PINS.items():
        assert seal(storage / num) == pin, num
    a, feed, lock = previous(storage, "075")
    assert a["asof"] == "2026-12-21" and len(feed["rows"]) == 900
    assert digest(storage / "075/watch.csv") == digest(storage / "070/watch.csv")
    assert all(
        a[m]["daily"][0]["cash"] == 10000000
        and not a[m]["orders"]
        and not a[m]["conditional"]
        for m in MODES
    )
    assert sum(1 for _ in read(storage / "075/preopen_check.csv")) == 45
    rows = read(storage / "063/review.csv")
    assert (
        len(rows) == 52
        and sum(x["gate"] == "pass" for x in rows) == 12
        and not any(x["gate"] == "fail" for x in rows)
    )
    reboots = [x for x in rows if int(x["year"])]
    assert len(reboots) == 32
    with np.load(storage / "063/curves.npz") as z:
        for t in rows:
            if t["slice"] != t["year"]:
                continue
            k = f"{t['execution']}_{t['year']}_{t['pool']}_{KEY}_{t['mode']}"
            nav = z[k]
            if int(t["year"]):
                nav = nav[load(storage / "063/sessions.json").index(t["first"]) :]
            r = nav[1:] / nav[:-1] - 1
            np.testing.assert_allclose(
                [float(t[x]) for x in ["sharpe", "mdd", "cagr"]],
                [
                    r.mean() / r.std(ddof=1) * np.sqrt(252),
                    max(1 - nav / np.maximum.accumulate(nav)),
                    np.exp(np.log(nav[-1] / nav[0]) * 252 / len(r)) - 1,
                ],
                rtol=1e-10,
            )
    print("44 rechecked, days", len(load(storage / "063/sessions.json")))
    dump(root / "pins.json", dict(verified=PINS, account=lock))
    sheet = root / "模拟盘启动与验证.xlsx"
    build(sheet, storage)
    wb = load_workbook(sheet, data_only=True)
    assert len(wb.worksheets) == 6 and all(
        x.max_row >= 10 and x.protection.sheet and x.freeze_panes for x in wb.worksheets
    )
    assert wb.worksheets[0]["C5"].value == "华夏银行"
    for ws in wb.worksheets:
        assert not any(cell.data_type == "e" for row in ws for cell in row)
    wb.close()
    report = root / "验证结论.md"
    with report.open("x", encoding="utf-8") as f:
        f.write("""# 沪深 300 周选八只 · 模拟盘准入记录

**决定启动一个前瞻虚拟账户。** 版本 30A-26-VH_n8，主账户为 guard02，auction 同步记录成交差异。建账编号 075。2026 年 12 月 21 日收盘，两边各从虚拟现金 1,000 万元开始，零持仓，零挂单。八只均未触发，下一交易日开盘不买。下一次判断在新的完整交易日收盘后进行。

## 为什么只选这一版

研究记录 062 显示，周选十只在沪深 300 的全期较低夏普达到 1.409，高于周选八只的 1.239。换至自主 300，十只为 1.175，八只为 1.232。2021 至 2025 分年空仓重启，在两种成交下，八只相对十只的年度表现均在沪深池 5 年中赢 5 年、在自主池赢 4 年。由此选择八只进入观察，保持原仓位及退出参数。八只和十只都已使用历史研究，无法断言八只是最优值。

本次先在 paper_plan.md 登记候选与通过条件，再运行 063。仅复核一个候选。历史逐日净值和委托摘要与 053 一致，双池、双成交的全期、2022 年起及双倍滑点共 12 项准入检查均通过。通过只代表适合继续模拟观察。

## 可比历史与风险

2017-01-03 至 2026-09-24 共 2,364 个交易日。按 252 个交易日年化、零无风险利率和日收益样本标准差计算夏普。回撤以收盘净值计算。下列数据均扣除模拟费税及滑点。

|股票池和条件|成交方式|净年化|夏普|最大回撤|
|---|---|---:|---:|---:|
""")
        for x in rows:
            if x["slice"] != "0" or (x["pool"] == "F300" and x["execution"] != "base"):
                continue
            pool = "沪深 300" if x["pool"] == "CSI" else "自主 300"
            mode = "竞价基础" if x["mode"] == "auction" else "上浮 2% 封顶"
            env = {
                "base": "常规",
                "slip10": "双倍滑点",
                "cap01_slip10": "双倍滑点并限量",
            }[x["execution"]]
            f.write(
                f"|{pool} · {env}|{mode}|{float(x['cagr']):.2%}|{float(x['sharpe']):.3f}|{float(x['mdd']):.2%}|\n"
            )
        f.write(f"""
- 2018 至 2025 每年首日空仓重启，分别跑至共同终点，32 条路径中最低夏普 {min(float(x["sharpe"]) for x in reboots):.3f}，最大回撤 {max(float(x["mdd"]) for x in reboots):.2%}。这些区间相互重叠。
- 2025-01-02 至 2026-09-24 沿用原账户，主账户净年化 12.12%，夏普 0.874，回撤 8.87%。近期表现弱于全期。两个股票池高度重叠，不能当成两份独立证据。
- 常规单边滑点 5 个基点，双倍时 10 个基点。限量再将每次可成交量限制为此前 20 个有效日成交量中位数的 1%。主账户出现 153 次部分成交。该限制无法复原真实竞价排队。日线开盘价也可能来自开盘竞价之后的首笔交易。
- 事后对日收益做 60 日循环分块重抽，5,000 条同长度路径中，主账户 301 条最大回撤超过 30%，回撤第 95 百分位 30.76%。20 和 120 日块长的超限占比分别为 6.92% 和 6.26%。这是收益顺序的压力检查，未重新进行路径依赖的下单与成交，不可解释为未来风险概率。
- 观察期主账户达到 30% 收盘回撤即暂停新开仓，并继续管理已有持仓。跳空、跌停、停牌均可能使实际回撤超过门槛。不能据此认定未来能把回撤封在 30%。

## 从历史回放到第一天

1. 公开行情覆盖到 2026-12-21。使用[中证指数成分表](https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/cons/000300cons.xls)的 12 月 18 日快照，与 12 月 14 日生效的固定集合逐股核对一致。沿用至 21 日。12 月 16 日与冻结行情锚定，之后 17、18、21 日的 300 只日线在腾讯和新浪开高低收一致。股数成交量取新浪，日终腾讯快照核对最新参考价、价格上下限及状态。历史成分临时变动、未同步公告仍可能遗漏。
2. 按四份分派公告处理本次新增除息，包括[中航机载](https://static.cninfo.com.cn/finalpage/2026-12-10/1225717027.PDF)、[贵州茅台](https://static.cninfo.com.cn/finalpage/2026-12-12/1225720858.PDF)、[思源电气](https://static.cninfo.com.cn/finalpage/2026-12-12/1225720814.PDF)和[申万宏源](https://static.cninfo.com.cn/finalpage/2026-12-12/1225722481.PDF)。首两天除息参考价按前收减派息取分，最新交易日再与行情前收核对。
3. 2026 年内 50 周名单均由新程序按时点计算。此前已有八只名单的 37 周逐周顺序一致。年初空仓账户至 9 月 24 日的 178 个交易日与 057 一致，两种机制共 97 条委托摘要完整匹配。
4. 9 月 25 日空仓重开至 12 月 21 日共 56 个交易日，主账户区间收益 2.38%、最大回撤 3.76%，13 笔开仓只完整退出 1 笔。基础版区间收益 2.27%、最大回撤 3.57%。逐次屏蔽成交日 OHLCV，双机制 45 条盘前委托的方向、股数、限价、风险、预留资金等字段全部复现。这些都是历史演练。新账户前瞻天数仍为零。
5. 使用至少 6 个月且至少 30 笔完整退出作为首次评估的最低条件，12 个月复核。未达到条件则继续观察。先检查实际交易日、候选、参考价、成交和账户核算，再评价绩效。保留冻结版本，任何修改另立版本，避免追逐短期样本。

## 复核范围

工作簿内有启动名单、绩效、成交、冷启动、近期演练和回撤压力。核验包保留配置、校验值、策略代码、汇总和模拟流水，市场原始输入及项目依赖留在本地。执行入口见操作手册。日常运行只处理虚拟盘，未连接券商或安排定时运行。
""")
    manual = root / "操作手册.md"
    exclusive(CODE / "paper_manual.md", manual)
    note = root / "启动日收盘.md"
    exclusive(storage / "075/收盘.md", note)
    files = {x.name: x for x in (manual, note, report, root / "pins.json")}
    for src in [
        CODE / "paper_plan.md",
        CODE / "paper.sh",
        *CODE.glob("experiments/paper_*.py"),
        *CODE.glob("strategies/paper_*.py"),
        *CODE.glob("validation/test_paper_*.py"),
    ]:
        files[str(src)] = src
    for num, patterns in {
        "063": [
            "accounts.csv",
            "curves.npz",
            "review.csv",
            "gate.json",
            "sessions.json",
        ],
        "070": ["checks.csv", "2026-09-25*.csv"],
        "074": ["sequence.csv", "method.json"],
        "075": [
            "rules.json",
            "preopen_check.csv",
            "watch.csv",
            "paper.json",
            "guard02/*.csv",
            "auction/*.csv",
            "tests.log",
            "main.log",
            "account.sha256.json",
        ],
    }.items():
        for glob in patterns + ["config.json", "run.json"]:
            for src in (storage / num).glob(glob):
                files[str(src.relative_to(storage))] = src
    package = root / "模拟盘核验.zip"
    with ZipFile(package, "x", ZIP_DEFLATED) as z:
        for name, path in sorted(files.items()):
            z.write(path, name)
        z.writestr(
            "SHA256SUMS",
            "".join(digest(p) + "  " + k + "\n" for k, p in sorted(files.items())),
        )
    with ZipFile(package) as z:
        assert z.testzip() is None
        for k, p in files.items():
            assert sha256(z.read(k)).hexdigest() == digest(p)
    dest = base / root.name
    dest.mkdir(parents=True, exist_ok=False)
    for x in [report, manual, sheet, package, note]:
        exclusive(x, dest / x.name)
    print("validated", sheet.name, len(files), dest)


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
