"""Verified exports for paired Shanghai and Shenzhen research only."""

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
from studies.cn_cross.experiments.drawdown import read
from studies.cn_cross.experiments.report import banner, TEAL, GRAY
from studies.cn_cross.experiments.fill_report import tab
from studies.cn_cross.experiments.pursuit_report import chart
from .paired_compare import PARENTS as PRIOR
from .paired import KEYS, MECHANISMS

PARENTS = {
    **PRIOR,
    "055": "b3c531b582ab5746b1d83339a1e8bfc75a1bc22c0498ac2ed0f079df5f7a9010",
    "056": "548020e39d5d153ff22c2375f3d271dfd21a18b8c4a9f7f22323d756cc8a74ce",
}
MECH = dict(auction="竞价基础", guard02="限价 +2%")
NAMES = dict(
    main="原设定",
    risk08="风险 0.8%",
    risk12="风险 1.2%",
    pool_r4="R4_long",
    pool_tw8="TW8",
    trail11="移动 11%",
    trail13="移动 13%",
    slip10="滑点翻倍",
    cap01="容量 1%",
    cap03="容量 3%",
    cap03_double="3% ＋ 双滑点",
    cap01_double="1% ＋ 双滑点",
)
BASE = "strategy/候选方案/t/18 mech/委托机制/t/16 "
PERF = "annual/年化收益/p sharpe/净夏普/n drawdown/最大回撤/p "
VAR = "scenario/对照条件/t/19 "


def rows(tag, run="055"):
    for x in read(ROOT / run / (tag + ".csv")):
        x["strategy"] = x.get("strategy", x.get("key", ""))
        x["mech"] = MECH.get(x.get("case", x.get("mechanism")), "")
        x["scenario"] = NAMES.get(x.get("shock", x.get("variant")), "")
        if "against" in x:
            x["peer"] = MECH[x["against"]]
        yield x


def build(root):
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = "沪深300｜三候选与两种开盘申报"
    accounts = list(rows("accounts"))
    ws = tab(
        wb,
        "总览",
        "沪深300    /    三个冻结候选 × 两种开盘申报",
        "2017-01-03 至 2026-12-16    ·    初始 1,000 万元    ·    日末回撤幅度 ≤ 30% 后按年化净夏普排序    ·    绿色为本机制第一名。交易成本及滑点均已扣除。",
        accounts,
        BASE
        + "rank/排名/i/10 "
        + PERF
        + "end/期末万元/w/16 vol/年化波动/p wins/滚动第一次数/i/17 minstress/压力最低夏普/n/17",
    )
    for i in [5, 8]:
        for c in ws[i]:
            c.fill = PatternFill("solid", fgColor="D9F2E9")
    for i, t in enumerate(
        [
            "01    两种机制的全期夏普都由 30A 领先。与 22N 的差值为 0.017 和 0.023，重抽样区间都包含零。保留两者并行观察，24A 作为简化对照。",
            "02    2022 年起空仓的六种组合均为 30A 居首。2025 年起空仓的六种组合均为 22N 居首。详见「起点压力」和「分段」。",
            "03    两版均在开盘前预留资金及风险。基础版按涨停价申报买入，保护版按参考价上浮 2% 并受涨停价限制。模型均按原始开盘价成交，涨停不买、跌停不卖。",
            "04    36 个月窗口每月滚动，共 84 个，高度重叠。压力最低夏普取六个成本及容量情景中的最低值。日线无法判断真实竞价排队和可成交量。",
            "05    同一历史已反复用于研究。所有结果用于比较模拟假设，不能保证未来回撤。详见同目录研究记录及核验包。",
        ],
        12,
    ):
        banner(ws, i, 10, t, TEAL if i % 2 == 0 else GRAY, 11, 37)
    tab(
        wb,
        "起点对照",
        "延续持仓与空仓起步的夏普",
        "延续账户保留之前持仓和累计权益。空仓账户保留指标预热，以 1,000 万元重新开始，不带入旧订单。近期从 2025 年首个交易日起。",
        accounts,
        BASE
        + "earlier/2017–21年/n later/2022起延续/n/16 cash2022/2022起空仓/n/16 recent/2025起延续/n/16 cash2025/2025起空仓/n/16 minrolling/滚动最低/n wins/滚动第一次数/i/16 windows/窗口数/i",
    )
    tab(
        wb,
        "起点压力",
        "不同起点的开盘容量压力",
        "按起点、场景、机制分别排名。容量按此前 20 个有效日成交股数中位数计算。部分成交为双边委托次数，滑点由 5 基点加至 10 基点。",
        rows("cash_stress", "056"),
        "start/现金起点/t/16 "
        + VAR
        + BASE
        + "rank/排名/i/9 "
        + PERF
        + "partial/部分成交/i buys/买成/i sells/卖成/i",
    )
    tab(
        wb,
        "压力全期",
        "全期容量与滑点对照",
        "在 050 的封存曲线上复算指标，含两套基础对照。1% 和 3% 均为假定容量，未使用当日总量决定申报。",
        rows("stress"),
        VAR
        + BASE
        + "rank/排名/i/9 "
        + PERF
        + "later/2022起夏普/n/17 recent/2025起夏普/n/17",
    )
    tab(
        wb,
        "夏普差",
        "两账户夏普差的 95% 区间",
        "左侧减右侧。同交易日同步循环分块 5,000 次，主块 60 日。单项用百分位，九项同时区间用最大绝对偏差。适用于本轮九项比较。",
        rows("intervals"),
        "block/块长/i/10 "
        + BASE
        + "other/右侧候选/t/18 peer/右侧机制/t/16 diff/夏普差/n low/单项下限/n high/单项上限/n lower/同时下限/n upper/同时上限/n",
    )
    seg = (
        "window/区间/t/14 start/首日/t/15 end_date/末日/t/15 "
        + BASE
        + "rank/排名/i/9 "
        + PERF
        + "days/交易日/i"
    )
    tab(
        wb,
        "分段",
        "延续账户的自然年与分段表现",
        "2026 年截至 12 月 16 日。每个区间从前一交易日收盘计收益，各自计算局部回撤。历史分段均有参数筛选影响。",
        rows("segments"),
        seg,
    )
    tab(
        wb,
        "回撤",
        "最深日末回撤的发生和修复",
        "修复天数按从净值高点至首次收复该高点的交易日间隔计算。盘中回撤未计入。",
        accounts,
        BASE
        + "peak/前高/t/16 bottom/谷底/t/16 recovery/收复日/t/16 duration/修复交易日/i/16 drawdown/最深回撤/p worst_stress_dd/压力最深回撤/p/18",
    )
    roll = list(rows("rolling"))
    for m in MECHANISMS:
        points = {}
        for x in roll:
            if x["case"] == m:
                points.setdefault(x["window"], dict(month=x["window"]))[
                    x["strategy"]
                ] = x["sharpe"]
        w = tab(
            wb,
            "滚动" + MECH[m].split(" ")[0],
            "36 个月滚动夏普 · " + MECH[m],
            "不含未结束的 2026 年 12 月。横轴为窗口末月。",
            points.values(),
            "month/末月/t/16 " + " ".join(k + "/" + k + "/n/18" for k in KEYS),
            "B5",
        )
        chart(w, 2, 4, len(points) + 4, "F4", "36 个月净夏普 · " + MECH[m])
    tab(
        wb,
        "滚动明细",
        "逐月滚动的完整对照",
        "每月最后一个交易日止，取过去 36 个完整自然月。各个窗口相互重叠，不能当作 84 次独立试验。",
        roll,
        seg,
    )
    changes = list(rows("both"))
    for x in changes:
        x["passdd"] = "达标" if x["eligible"] == "1" else "超限"
    w = tab(
        wb,
        "单项变动",
        "单独改变选股、移动线或风险上限",
        "变化量相对各自的冻结设定。双达标要求两套机制的回撤幅度都不超过 30%。变动方案仅用于敏感性复核。",
        changes,
        "strategy/方案/t/17 "
        + VAR
        + "auction/竞价夏普/n guard02/限价夏普/n auction_dd/竞价回撤/p guard_dd/限价回撤/p change_a/竞价夏普变化/n/16 change_g/限价夏普变化/n/16 floor/较低夏普/n worst/较深回撤/p passdd/双达标/t",
    )
    for i, x in enumerate(changes, 5):
        if x["eligible"] == "0":
            w.cell(i, 11).fill = PatternFill("solid", fgColor="FBD9CB")
    tab(
        wb,
        "执行",
        "原候选的成交和拒单",
        "按每个证券日汇总单计数。超买价不包括开盘涨停。成交量占比超过 10% 只用于事后核查。",
        [x for x in rows("execution", "051") if x["variant"] == "main"],
        BASE
        + "attempts/总尝试/i buys/买成/i sells/卖成/i up_limit/开盘涨停/i above_bid/超买价/i down_limit/开盘跌停/i no_size/零股数/i no_quote/无报价/i avg_weight/平均仓位/p same_day_large/超日量10%/i/16",
    )
    tab(
        wb,
        "选股",
        "三套名单中两种委托的首仓重合度",
        "共有要求同交易日同一只股票。重合率为交集笔数除以并集笔数。净贡献含期末浮盈亏，各组资金路径独立。",
        rows("selection_pairs", "054"),
        "strategy/候选/t/18 "
        + VAR
        + "common/共有/i auction_only/仅竞价/i guard_only/仅限价/i jaccard/重合率/p same_qty/同股数/i auction_common_net/竞价共有万元/w/17 guard_common_net/限价共有万元/w/17 auction_only_net/竞价独有万元/w/17 guard_only_net/限价独有万元/w/17",
    )
    misses = list(rows("selection_misses", "054"))
    for x in misses:
        x["why"] = "涨停" if x["status"] == "up_limit" else "高于买价"
    tab(
        wb,
        "漏单",
        "价格限制触发后的新信号",
        "观察后续 20 个交易日，剩余历史不足则截断。多次未成交可能对应同一笔后续成交。空白表示在观察期内没有该事件。",
        misses,
        BASE
        + VAR
        + "symbol/股票/t/16 day/漏单日/t/16 why/原因/t limit/委托上限/a open/开盘价/a upper/涨停价/a observed_days/观察天数/i next_signal/下个信号/t/16 fill_day/后续买入/t/16",
    )
    tab(
        wb,
        "退出",
        "初始止损与移动退出",
        "统计止损与移动线，不含市值和预算减仓。跳空以信号收盘价为基准，净额含费用与期间应收分红。最差权益影响按信号日账户权益计算。",
        rows("exit_summary", "054"),
        BASE
        + "trail/移动线/p "
        + PERF
        + "fills/成交/i pending/待退出/i net_mean/平均净跳空/p/16 net_p05/净跳空5%分位/p/18 worst_gap/最差净跳空/p/16 worst_symbol/对应证券/t/16 min_nav_effect/最差权益影响/p/17",
    )
    tab(
        wb,
        "仓位",
        "风险额度、有效持股与现金约束",
        "有效持股数按非空仓日持仓权重平方和的倒数计算。现金及预算削减率以目标买入金额为分母。单股峰值为日末持股市值占净值比例。",
        rows("size_summary", "054"),
        BASE
        + "risk/风险上限/p "
        + PERF
        + "mean_count/平均持股/n mean_effective/有效持股/n mean_gross/平均仓位/p max_top1/单股峰值/p cash_cut_share/现金削减率/p/16 budget_cut_share/预算削减率/p/16 max_close_risk/日末风险峰值/p/17",
    )
    stream = BytesIO()
    wb.save(stream)
    data = stream.getvalue()
    back = load_workbook(BytesIO(data))
    assert len(back.sheetnames) == 16 and back.sheetnames == wb.sheetnames
    assert sum(len(w._charts) for w in back) == 2
    for ws in wb:
        other = back[ws.title]
        assert (ws.max_column, ws.max_row) == (other.max_column, other.max_row)
        for row in ws.iter_rows():
            for cell in row:
                t = other[cell.coordinate].value
                if isinstance(cell.value, (float, int)):
                    assert np.isclose(t, cell.value, rtol=1e-12, atol=1e-12)
                else:
                    assert (t or "") == (cell.value or "")
    print(
        "validated workbook", len(back.sheetnames), "tabs", sum(w.max_row for w in back)
    )
    return data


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
    shutil.copyfile(Path("AGENTS.md"), root / "project_rules.md")
    book = root / "CSI300_paired.xlsx"
    with book.open("xb") as f:
        f.write(content)
    items = {
        str(f.relative_to(root.parent)): f
        for d in [*(root.parent / name for name in PARENTS), root]
        for f in sorted(d.rglob("*"))
        if f.is_file()
        and "tmp" not in f.relative_to(d).parts
        and f.name not in ("publish.log", "sample.csv", "minute.csv.gz")
    }
    manifest = root / "SHA256SUMS"
    with manifest.open("x") as f:
        for n, x in items.items():
            print(digest(x), n, sep="  ", file=f)
    export.mkdir(parents=True)
    out = export / "CSI300_paired.zip"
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
