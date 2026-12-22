"""Export verified local A-share research tables. Does not install execution defaults."""

from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from io import BytesIO
from hashlib import sha256
import sys
import shutil
import json
import numpy as np
from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill
from studies.manage import verify, digest
from studies.cn_cross.experiments.replay import ROOT, CODE
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.experiments.drawdown import read, INITIAL
from studies.cn_cross.experiments.report import banner, TEAL, GRAY
from studies.cn_cross.experiments.fill_report import tab
from studies.cn_cross.experiments.pursuit_report import chart
from studies.cn_cross.ashare.compare import PARENTS
from studies.cn_cross.ashare.replay import KEYS

NAMES = dict(
    original="原始回测",
    known_open="已知开盘价定量（诊断）",
    auction="竞价基础版",
    guard02="买入限价 +2%",
    guard05="买入限价 +5%",
    capacity01="基础版 · 量限 1%",
    capacity03="基础版 · 量限 3%",
    slip10="基础版 · 滑点翻倍",
    repeat="买入限价 +2%（复现）",
    guard02_slip10="+2% · 滑点翻倍",
    guard02_cap01="+2% · 量限 1%",
    guard02_cap03="+2% · 量限 3%",
    guard02_cap01_slip10="+2% · 量限 1% · 滑点翻倍",
    guard02_cap03_slip10="+2% · 量限 3% · 滑点翻倍",
    base_cap01_slip10="基础版 · 量限 1% · 滑点翻倍",
    base_cap03_slip10="基础版 · 量限 3% · 滑点翻倍",
)
K = "strategy/策略/t/19 "
A = K + "profile/成交假设/t/34 "
B = "annual/年化/p sharpe/净夏普/n drawdown/最大回撤/p later/2022起夏普/n/16 recent/2025起夏普/n/16 "


def build(root):
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = "沪深 A 股   竞价与延迟成交研究"
    wb.properties.creator = "cn_cross"

    def rows(run, name):
        arr = read(ROOT / run / (name + ".csv"))
        return [dict(r, profile=NAMES[r["case"]]) if "case" in r else r for r in arr]

    main = rows("047", "accounts")
    follow = rows("049", "accounts")
    summary = [r for r in main if r["case"] in ("original", "auction", "guard02")]
    ws = tab(
        wb,
        "总览",
        "01   沪深 A 股   |   开盘前定量的历史对照",
        "2017-01-03 至 2026-12-16。各账户从 1,000 万元开始，净夏普按 252 日年化，回撤带负号。所有区间都用于过研究。",
        summary,
        A + B,
    )
    for i, msg in enumerate(
        [
            "仅用于沪深 A 股。需显式启用。没有修改跨市场默认撮合或实盘设置。",
            "基础版按涨停价预留买单。+2% 按当日参考价上浮 2% 下取整至分，开盘高于申报价时放弃。",
            "当前策略的 +2% 与基础版夏普差为 +0.038，95% 配对区间为 −0.038 至 +0.129。",
            "分钟检验使用原订单。主策略只有 379 笔可配对，结果不能换算成新的账户夏普。",
            "费用以元记录，工作簿费用页换算成万元。拥挤程度与成交队列只能作情景假设。",
        ],
        15,
    ):
        banner(ws, i, 7, msg, TEAL if i == 15 else GRAY, 10, 31)
    tab(
        wb,
        "竞价回放",
        "02   固定三个策略，单项变更成交规则",
        "已知开盘价定量仍沿用同一开盘卖款，作为诊断。其余新版本先冻结申报资金，再核算开盘成交。",
        main,
        A + B + "vol/年化波动/p total/累计收益/p",
    )
    tab(
        wb,
        "追加压力",
        "03   保留原排名，复核价格保护和容量约束",
        "量限按此前 20 个有效交易日股数中位数估算，滑点翻倍为单边 10 个基点。每组首行复算原 +2% 净值。",
        follow,
        A + B + "vol/年化波动/p",
    )
    pairs = read(root / "paired.csv")
    for x in pairs:
        x.update(left=NAMES[x["case_a"]], right=NAMES[x["case_b"]])
    tab(
        wb,
        "配对差",
        "04   各组净夏普差及区间",
        "A 减 B。同步循环分块重抽 5,000 次，主块长 60 日，20 与 120 日作敏感性。各区间单独计算，未校正事后选择。",
        pairs,
        K
        + "left/A方案/t/34 right/B方案/t/34 block/块长/i difference/夏普差/n low/95%下限/n high/95%上限/n",
    )
    trades = rows("047", "execution") + rows("049", "execution")
    tab(
        wb,
        "委托记录",
        "05   汇总成交和未成原因",
        "尝试数包含额度不足而无法申报的信号。成交数按同股票同日合计，包含部分成交。大单为股数超过该股票当日成交量 10%。",
        trades,
        A
        + "attempts/尝试数/i buys/买入/i sells/卖出/i partial/部分成交/i up_limit/涨停阻买/i down_limit/跌停阻卖/i above_bid/高于买价/i no_size/不足手数/i no_quote/无报价/i same_day_large/大单/i avg_weight/平均仓位/p",
    )
    tab(
        wb,
        "成本",
        "06   每个账户的累计执行成本",
        "单位为万元，按周转金额分别列出佣金、印花税、过户费和滑点。拆单按子单分别计费。",
        trades,
        A
        + "traded/成交金额/a/22 commission/佣金/a stamp/印花税/a transfer/过户费/a slippage/滑点/a",
    )
    mins = rows("048", "minute_summary")
    for x in mins:
        x.update(
            direction={"BUY": "买入", "SELL": "卖出", "ALL": "合计"}[x["side"]],
            when="09:35 起三批"
            if x["slices"] == "3"
            else {"5": "09:35", "15": "09:45", "30": "10:00"}[x["delay"]],
        )
    tab(
        wb,
        "分钟成交",
        "07   相同订单，比较延迟和分批成交",
        "成交金额比例以通过核验的目标金额计算，按原开盘价加权。有向价差单位为基点，正值表示不利。纯价差忽略容量限制。",
        mins,
        K
        + "direction/方向/t/11 when/执行时点/t/18 participation/参与率/p orders/全部笔数/i paired/配对笔数/i value_coverage/金额覆盖/p full/足额单数/i partial/部分单数/i unfilled/未成单数/i fill_rate/成交金额比例/p/18 delay_bps/有向价差/n pure_bps/纯价差/n",
    )
    tab(
        wb,
        "分钟覆盖",
        "08   按股票日核对 5 分钟数据",
        "ok 为通过，missing 为未返回，ohlc 为价格未对齐，volume 为量差超标，invalid_bar 为单根价格或数量异常。",
        rows("048", "minute_coverage"),
        "symbol/股票/t/19 day/日期/t/16 status/核查/t/19 bars/分钟条数/i daily_volume/日线股数/i/19 daily_open/开盘价/n daily_high/最高价/n daily_low/最低价/n daily_close/收盘价/n",
    )
    data = []
    days = json.loads((ROOT / "047/days.json").read_bytes())
    with np.load(ROOT / "047/curves.npz") as a:
        for i, d in enumerate(days):
            if i + 1 == len(days) or days[i + 1][:7] != d[:7]:
                data.append(
                    dict(
                        month=d[:7],
                        **{
                            t: a[KEYS[0] + "__" + t][i] / INITIAL
                            for t in ["original", "auction", "guard02", "capacity01"]
                        },
                    )
                )
    ws = tab(
        wb,
        "净值",
        "09   30A-26-VH 月末权益倍数",
        "初始 1.00，2026 年 12 月截至 16 日。",
        data,
        "month/月份/t/18 original/原回测/n/17 auction/竞价基础/n/17 guard02/买价+2%/n/17 capacity01/基础量限1%/n/17",
    )
    chart(ws, 2, 5, len(data) + 4, "G4", "月末权益倍数")
    checks = rows("047", "checks") + rows("049", "checks")
    tab(
        wb,
        "独立核账",
        "10   日末现金、持股、应收与净值逐项复算",
        "两轮共 45 个新模型回放，含 3 次逐值相等的重复对照。",
        checks,
        A
        + "days/交易日/i fills/成交数/i actions/权益事件/i max_error/最大误差（元）/t/29",
    )
    for ws in wb:
        for row in ws.iter_rows(min_row=5):
            if row[0].value == KEYS[0] and row[1].value in (
                "买入限价 +2%",
                "竞价基础版",
            ):
                for cell in row:
                    cell.fill = PatternFill("solid", fgColor="D9F2E9")
    file = BytesIO()
    wb.save(file)
    checked = load_workbook(BytesIO(file.getvalue()))
    assert len(checked.worksheets) == 10 and len(checked["净值"]._charts) == 1
    assert checked["分钟成交"].max_row == 76 and checked["分钟覆盖"].max_row == 1042
    assert all(c.data_type != "e" for w in checked for row in w for c in row)
    return file.getvalue()


def publish(root):
    root = root.resolve()
    assert __debug__ and root.parent == ROOT.resolve() and root.name.isdigit()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    assert (root / "README.md").is_file()
    for key, sig in PARENTS.items():
        assert seal(ROOT / key)[0] == sig
    content = build(root)
    export = Path("/mnt/data/cn_cross") / root.name
    assert not export.exists()
    where = CODE / "ashare"
    shutil.copytree(
        where, root / "source", ignore=shutil.ignore_patterns("__pycache__")
    )
    book = root / "CSI300_execution.xlsx"
    with book.open("xb") as f:
        f.write(content)
    items = {
        str(f.relative_to(root.parent)): f
        for d in [*(root.parent / name for name in PARENTS), root]
        for f in sorted(d.rglob("*"))
        if f.is_file()
        and "tmp" not in f.relative_to(d).parts
        and f.name not in ("sample.csv", "minute.csv.gz")
    }
    manifest = root / "SHA256SUMS"
    with manifest.open("x") as f:
        for n, x in items.items():
            print(digest(x), n, sep="  ", file=f)
    export.mkdir(parents=True)
    out = export / "CSI300_execution.zip"
    with ZipFile(out, "x", ZIP_DEFLATED) as z:
        z.write(manifest, manifest.name)
        for n, x in items.items():
            z.write(x, n)
    with ZipFile(out) as z:
        assert z.testzip() is None and len(z.namelist()) == len(items) + 1
        for r in z.read(manifest.name).decode().splitlines():
            h, n = r.split("  ", 1)
            assert sha256(z.read(n)).hexdigest() == h
    for src in (book, root / "README.md"):
        with (export / src.name).open("xb") as f:
            f.write(src.read_bytes())
        assert digest(export / src.name) == digest(src)
    print(export, len(items), digest(out))


if __name__ == "__main__":
    publish(Path(sys.argv[1]))
