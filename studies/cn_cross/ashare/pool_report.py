"""Produce a Chinese workbook, offline risk chart and portable research record."""

from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from io import BytesIO
from hashlib import sha256
import sys
import shutil
import json
from math import isclose
from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill
from studies.manage import verify, digest
from studies.cn_cross.experiments.replay import ROOT, CODE
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.experiments.drawdown import read
from studies.cn_cross.experiments.report import banner, TEAL, GRAY, PCT
from studies.cn_cross.experiments.fill_report import tab
from .pool_chart import chart

PARENTS = {
    "068": "13cf1399b8b946b35e6e944c32c27148426f1f1bb1ed7cfcedb8573d35e6339b",
    "069": "579de5098094e6751ce212cd739c9590e31c1536feb7e2407b1cbd08b2734391",
    "070": "0f1acf766025d91df6e857e9939164cb9cdc475c2970a7c2c53a7b90829f51af",
    "071": "e2ea5d40f085f272b53d80129e6e59e0f89815891282264cf50a8c70264a56af",
}
SOURCE = "071"
MECH = {"auction": "开盘竞价", "guard02": "限价保护"}
GROUP = {"original": "原池 cap80", "weekly": "每周随机", "matched": "匹配留存率"}
SPAN = {
    "full": "全期",
    "early": "2017–2021",
    "late": "2022 年起",
    "recent": "2025 年起",
}
LABELS = dict(
    annual="复合年化",
    sharpe="夏普",
    mdd="最大回撤幅度",
    sortino="Sortino",
    mar="全期 MAR",
    ulcer="Ulcer 指数",
    cvar95="日 CVaR 95%",
    vol="年化波动",
    ir="信息比率",
    roll_median="滚动夏普中位数",
    roll_positive="滚动收益为正占比",
    mean_exposure="日均仓位",
    mean_count="日均持股数",
    mean_effective="有效持股数",
    buys="买入成交次数",
    cancelled="出池撤单数",
    signals="已处理信号总数",
    cancel_rate="出池撤单比例",
    names="曾买入股票数",
    closed_trades="已平仓笔数",
    win_rate="已平仓胜率",
    pf="利润因子",
    up_limit="涨停拒买次数",
    above_bid="超价拒买次数",
    no_size="无可用数量的委托",
)
LABELS.update({"2022_sharpe": "2022 年起夏普", "2025_sharpe": "2025 年起夏普"})
PERCENT = set(
    "annual mdd ulcer cvar95 vol roll_positive mean_exposure cancel_rate win_rate".split()
)
BASE = "basket/股票池/t/18 engine/成交机制/t/16 "
ID = BASE + "trial/路径号/i/10 "
MAIN = "annual/复合年化/p sharpe/夏普/n mdd/回撤幅度/p sortino/Sortino/n mar/全期MAR/n ulcer/Ulcer/p cvar95/日CVaR/p ir/信息比率/n "
QUANT = "min/最小/n p10/P10/n p25/P25/n median/中位数/n p75/P75/n p90/P90/n max/最大/n "


def data(name):
    rows = read(ROOT / SOURCE / (name + ".csv"))
    for r in rows:
        if "case" in r:
            r["engine"] = MECH[r["case"]]
        if "group" in r:
            r["basket"] = GROUP[r["group"]]
        if "span" in r:
            r["window"] = SPAN.get(r["span"], r["span"])
        if "metric" in r:
            r["label"] = LABELS[r["metric"]]
        if "effect" in r:
            r["pair"] = (
                "匹配留存率减每周随机"
                if r["effect"] == "matched-weekly"
                else "限价保护减开盘竞价"
            )
            r["key"] = (MECH | GROUP)[r["item"]]
    return rows


def table(wb, name, title, desc, rows, fields, freeze="C5"):
    ws = tab(wb, name, title, desc, rows, fields, freeze)
    for i, r in enumerate(rows, 5):
        for j, c in enumerate(fields.split(), 1):
            k = c.split("/")[0]
            cell = ws.cell(i, j)
            if r.get("group") == "original":
                cell.fill = PatternFill("solid", fgColor="D3EEE7")
            if k in ("eligible", "both") and float(r[k]) == 0:
                cell.fill = PatternFill("solid", fgColor="FDE5D6")
            if k in ("mdd", "dd0", "dd50") and float(r[k]) > 0.30 + 1e-12:
                cell.fill = PatternFill("solid", fgColor="FDE5D6")
            if r.get("metric") in PERCENT and k in (
                "control",
                "min",
                "p10",
                "p25",
                "median",
                "p75",
                "p90",
                "max",
            ):
                cell.number_format = PCT
    return ws


def build(root):
    wb = Workbook()
    wb.remove(wb.active)
    acct = data("accounts")
    chart(root, acct)
    counts = data("counts")
    pairs = data("paired")
    per = data("periods")
    dist = data("distribution")
    lookup = {(r["group"], r["case"], r["metric"]): r for r in dist}
    axes = []
    for m in MECH:
        for g in GROUP:
            orig = g == "original"
            rec = next(
                r
                for r in counts
                if r["case"] == m and r["group"] == ("weekly" if orig else g)
            )
            med = {
                k: lookup[rec["group"], m, k]["control" if orig else "median"]
                for k in LABELS
            }
            axes.append(
                dict(
                    basket=GROUP[g],
                    engine=MECH[m],
                    group=g,
                    n=1 if orig else 100,
                    eligible=1
                    if orig and float(med["mdd"]) <= 0.30
                    else (0 if orig else rec["eligible"]),
                    **med,
                )
            )
    ws = table(
        wb,
        "核心结果",
        "30A-26-VH   /   换掉 cap80 后的表现",
        "2017-01-03 至 2026-12-16 · 原池展示实值，随机两组为全部 100 户各列中位数。回撤为正的损失幅度，橙色表示回撤超过 30% 或无账户达标。",
        axes,
        BASE
        + "n/账户数/i/10 annual/复合年化/p sharpe/夏普/n mdd/最大回撤/p eligible/回撤达标户数/i/16 mean_exposure/日均仓位/p buys/买入次数/n cancel_rate/出池撤单率/p",
    )
    for i, t in enumerate(
        [
            "原股票池每周从当时的沪深 300 成分中选择 10 只。换出后取消未执行买单，现有持仓按原交易规则退出。",
            "每周随机组使用全部预先固定的随机周排名，留存匹配组让上周股票尽量按原池的数量留到下一周。两组按路径号配对。",
            "回撤门槛按日末净值判断。两套机制均过线的路径数见「双机制达标」。分位数和年度表现保留全部路径。",
            "总共 402 户。账户起始资金各 1,000 万元，仅做多，突破后单次建仓。全部指标扣除交易费用和滑点。",
            "2,417 个交易日完全相同，2026 年截至 12 月 16 日。横向换池无法检验未见过的市场时期，达标比例只描述本批回放。",
        ],
        12,
    ):
        banner(ws, i, 10, t, TEAL if i == 12 else GRAY, 10, 31)
    table(
        wb,
        "双机制达标",
        "同一条随机路径必须在两套成交机制下都满足条件",
        "每行共 100 条路径。夏普、年化分别比较对应机制的原池，均包含相等的情况。",
        pairs,
        "basket/股票池/t/20 both/双回撤达标/i/17 both_positive/双年化为正/i/17 both_one/双达标且双夏普≥1/i/24 both_high/双夏普≥原池/i/20 both_annual/双年化≥原池/i/20 both_risk_high/双达标且双夏普≥原池/i/29",
        "B5",
    )
    table(
        wb,
        "单机制达标",
        "回撤、收益和原池比较",
        "分母均为 100。指数采用固定的沪深 300 全收益序列。相关系数为日收益相关系数中位数。",
        counts,
        BASE
        + "eligible/回撤达标/i annual_positive/年化为正/i exceed_index/年化超过指数/i/18 high/夏普≥原池/i both_goals/达标且夏普≥原池/i/22 paired_corr/组内相关/n orig_corr/与原池相关/n",
    )
    table(
        wb,
        "原池位置",
        "固定策略下的各项指标分布",
        "右侧三列分别统计指标数值小于、等于和大于原池的账户数。回撤、波动与尾部损失以小为优。",
        dist,
        BASE
        + "label/比较指标/t/23 control/原池/n "
        + QUANT
        + "lt/小于/i/9 eq/相等/i/9 gt/大于/i/9",
        "D5",
    )

    for label, year in [("分段检验", False), ("逐年检验", True)]:
        t = (
            "当年累计收益，2026 年截至 12 月 16 日"
            if year
            else "各段为复合年化，按 252 个交易日计算"
        )
        table(
            wb,
            label,
            label + "   /   " + t,
            "承接上一交易日的权益、持仓和未完成委托，窗口内重新计算回撤。每项分位数单独计算，低于原池为严格小于。",
            [r for r in per if r["span"].isdigit() == year],
            BASE
            + "window/期间/t/16 first/首日/t last/末日/t n/日数/i/10 benchmark/指数收益/p ret0/原池收益/p ret10/收益P10/p ret50/收益中位数/p ret90/收益P90/p retless/收益低于原池/i/18 sr0/原池夏普/n sr10/夏普P10/n sr50/夏普中位数/n sr90/夏普P90/n srless/夏普低于原池/i/18 dd0/原池回撤/p dd10/回撤P10/p dd50/回撤中位数/p dd90/回撤P90/p eligible/回撤达标/i positive/正收益/i",
            "D5",
        )
    table(
        wb,
        "配对差值",
        "按相同的路径号计算差异",
        "共 100 对。先对每对路径做减法，再统计差值分布。正值表示左侧的数值更大，回撤差为负时风险更小。",
        data("change"),
        "pair/差值方向/t/27 key/固定条件/t/18 label/指标/t/24 "
        + QUANT
        + "higher/正值数/i equal/持平数/i",
        "D5",
    )
    table(
        wb,
        "账户明细",
        "402 个独立资金账户",
        "路径 0 为原池。同组同号的两套机制共享一条周名单。回撤达标记 1。36 个月滚动窗口按月推进。",
        acct,
        ID
        + MAIN
        + "eligible/回撤达标/i vol/年化波动/p 2022_sharpe/2022起夏普/n 2025_sharpe/2025起夏普/n roll_median/滚动夏普中位数/n/20 roll_positive/滚动正收益占比/p/19 mean_exposure/日均仓位/p mean_count/日均持股数/n mean_effective/有效持股数/n names/买入股票数/i win_rate/已平仓胜率/p pf/利润因子/n end/期末资产元/i/18",
        "D5",
    )
    table(
        wb,
        "执行核账",
        "出池撤单及成交执行",
        "统计有处理结果的不同买入信号。出池撤单包含候单期间丧失资格的信号，只撤委托，不强平。账户日逐日核对现金、持股、应收与净值。",
        acct,
        ID
        + "signals/已处理信号/i cancelled/出池撤单/i cancel_rate/出池撤单率/p checked/复核买单/i buys/买入成交/i sells/卖出成交/i up_limit/涨停拒买/i down_limit/跌停拒卖/i above_bid/超价拒买/i no_reference/缺参考价/i risk_warning/风险警示/i no_quote/缺行情委托/i locked/锁定/i rights/持仓配股/i subscribed/实际认购/i paid/认购额元/i/16 conversions/终止结算/i days/核账日数/i",
        "D5",
    )
    table(
        wb,
        "周名单",
        "每周选取 10 只股票，510 个生效周",
        "留存率为相邻周交集数除以 10 的平均值。缺口为因资格变化无法按目标留存的总席位。名单重合率按 510 周计算。",
        [r for r in acct if r["case"] == "auction"],
        "basket/股票池/t/19 trial/路径号/i unique_names/曾入选股票数/i/19 retention/平均周留存率/p/19 overlap/与原池同期重合率/p/23 shortfall/留存缺口席位/i/18 midweek/周中变更数/i/17",
    )
    table(
        wb,
        "股票覆盖",
        "按两套机制的并集统计",
        "覆盖当时生效的沪深 300 历史成分股。新增为原池两套机制均未买入过的股票。",
        data("coverage"),
        "basket/股票池/t/23 applied/入选过的股票数/i/23 traded/买入过的股票数/i/23 extra/相对原池新增买入股票数/i/32",
        "B5",
    )
    stream = BytesIO()
    wb.save(stream)
    copy = load_workbook(BytesIO(stream.getvalue()))
    assert wb.sheetnames == copy.sheetnames and len(wb.sheetnames) == 11
    for a, b in zip(wb, copy, strict=True):
        assert a.max_row == b.max_row and a.max_column == b.max_column
        for row in a:
            for cell in row:
                x = cell.value
                y = b[cell.coordinate].value
                assert x == y or (
                    isinstance(x, (int, float)) and isclose(x, y, abs_tol=1e-11)
                ), (a.title, cell.coordinate, x, y)
    print("Workbook verified", len(wb.sheetnames))
    return stream.getvalue()


def publish(root):
    root = root.resolve()
    assert __debug__ and root.parent == ROOT.resolve() and root.name.isdigit()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    assert (root / "README.md").is_file()
    for key, sig in PARENTS.items():
        assert seal(ROOT / key)[0] == sig
    shutil.copyfile(ROOT / SOURCE / "accounts.csv", root / "accounts.csv")
    content = build(root)
    export = Path("/mnt/data/cn_cross") / root.name
    assert not export.exists()
    where = CODE / "ashare"
    shutil.copytree(
        where, root / "source", ignore=shutil.ignore_patterns("__pycache__")
    )
    shutil.copyfile(Path("AGENTS.md"), root / "project_rules.md")
    for d in ("experiments", "validation", "strategies"):
        out = root / "source" / d
        out.mkdir()
        for p in (CODE / d).glob("*.py"):
            shutil.copyfile(p, out / p.name)
    book = root / "CSI300_pools.xlsx"
    with book.open("xb") as f:
        f.write(content)
    items = {
        str(f.relative_to(root.parent)): f
        for d in [*(root.parent / name for name in PARENTS), root]
        for f in sorted(d.rglob("*"))
        if f.is_file()
        and "tmp" not in f.relative_to(d).parts
        and f.name not in ("publish.log", "bars.npy", "reference.npy")
    }
    manifest = root / "SHA256SUMS"
    with manifest.open("x") as f:
        for n, x in items.items():
            print(digest(x), n, sep="  ", file=f)
    export.mkdir(parents=True)
    out = export / "CSI300_pools.zip"
    with ZipFile(out, "x", ZIP_DEFLATED) as z:
        z.write(manifest, manifest.name)
        for n, x in items.items():
            z.write(x, n)
    with ZipFile(out) as z:
        assert z.testzip() is None and len(z.namelist()) == len(items) + 1
        for r in z.read(manifest.name).decode().splitlines():
            h, n = r.split("  ", 1)
            assert sha256(z.read(n)).hexdigest() == h
    for src in (book, root / "README.md", root / "pools.html", root / "accounts.csv"):
        with (export / src.name).open("xb") as f:
            f.write(src.read_bytes())
        assert digest(export / src.name) == digest(src)
    print(export, len(items), digest(out))


if __name__ == "__main__":
    publish(Path(sys.argv[1]))
