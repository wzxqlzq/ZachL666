"""Export the historical partial-fill experiments with checked tables and raw audit logs."""

from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import hashlib
import json
import shutil
import sys
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from studies.cn_cross.experiments.drawdown import read
from studies.cn_cross.experiments.report import (
    sheet,
    banner,
    TEAL,
    GRAY,
    TEXT,
    AMT,
    PCT,
    FLOAT,
    INT,
)
from studies.manage import verify, digest

MODE = {
    "base": "原始",
    "refill": "再突破补仓",
    "first": "补仓优先",
    "ready": "无需再突破",
    "rank": "周排名",
    "both": "周排名＋补仓",
    "skip": "取消该笔补仓",
}
NAMES = {
    k: k + "  " + p + " · " + ("海龟" if k in "ACE" else "移动10%")
    for k, p in zip(
        "ABCDEF", ["cap80"] * 2 + ["R4_long"] * 2 + ["TW8"] * 2, strict=True
    )
}
LABEL = {
    "mode": MODE,
    "period": {"all": "全期", "post": "2022年起"},
    "case": NAMES,
    "category": {"common": "共同首仓", "new": "仅试验", "miss": "仅原始"},
}
FMT = {
    "p": PCT,
    "n": FLOAT,
    "t": TEXT,
    "i": INT,
    "w": AMT,
    "a": AMT,
    "d": "0.00;[Red]−0.00;0.00",
}
COMMON = "case/组合/t/27 mode/方案/t/18 "
PERIOD = "period/期间/t/16 " + COMMON


def tab(wb, name, title, desc, rows, definition, freeze="C5"):
    fields = []
    for s in definition.split():
        k, label, typ, *w = s.split("/")
        fields.append((k, label, typ, int(w[0]) if w else 14))

    def val(r, k, typ):
        v = r[k]
        if k in LABEL:
            return LABEL[k][v]
        if typ == "t":
            return v
        return float(v) * dict(w=0.0001, d=100).get(typ, 1)

    lines = [[val(r, k, typ) for k, _, typ, _ in fields] for r in rows]
    return sheet(
        wb,
        name,
        title,
        desc,
        [f[1] for f in fields],
        lines,
        [f[3] for f in fields],
        [FMT[f[2]] for f in fields],
        freeze,
    )


def chart(ws, title, c1, c2, last, cat, anchor):
    c = BarChart()
    c.type = "bar"
    c.title = title
    c.width = 22
    c.height = 10
    c.grouping = "clustered"
    c.legend.position = "b"
    c.add_data(
        Reference(ws, min_col=c1, max_col=c2, min_row=4, max_row=last),
        titles_from_data=True,
    )
    c.set_categories(Reference(ws, min_col=cat, min_row=5, max_row=last))
    c.x_axis.tickLblPos = "low"
    for j, s in enumerate(c.series):
        s.graphicalProperties.solidFill = ["297886", "DA873E", "416591"][j]
        s.graphicalProperties.line.noFill = True
    ws.add_chart(c, anchor)


def fill(wb, run):
    def get(name):
        return read(run / "tables" / (name + ".csv"))

    effects = get("effect")
    lookup = {(r["case"], r["mode"], r["period"]): r for r in effects}
    data = []
    for k in "ABCDEF":
        x, y = [lookup[k, "refill", p] for p in ("all", "post")]
        data.append(
            dict(
                case=k,
                a=x["annual"],
                b=y["annual"],
                sh1=x["sharpe"],
                sh2=y["sharpe"],
                dd1=x["drawdown"],
                dd2=y["drawdown"],
            )
        )
    ws = tab(
        wb,
        "总览",
        "部分成交后再突破   /   加一次仓，对账户有什么影响",
        "同一名单、退出和风险预算。主方案先新开，再以剩余现金补仓。各列为补仓减原始。年化和回撤的变化以百分点计，回撤差为正代表变浅。",
        data,
        "case/组合/t/27 a/全期年化差/d/17 b/后段年化差/d/17 sh1/全期夏普差/n/16 sh2/后段夏普差/n/16 dd1/全期回撤差/d/16 dd2/后段回撤差/d/16",
        "B5",
    )
    for i, t in enumerate(
        [
            "后段指2022年起。六组全期夏普三升三降。取消再次突破条件后，六组全期夏普均低于原始账户。",
            "六个主方案合计883笔首仓因现金不足而缩量，519笔发出补单，145笔实际补入。各组使用同一市场历史，交易有重叠。",
            "每笔持仓最多补一次。沿用首笔止损与初始风险预算，实际可补量通常低于首笔数量缺口。成本和跳空仍可令损失超过预算。",
        ],
        12,
    ):
        banner(ws, i, 7, t, TEAL if i != 13 else GRAY, 10, 27)
    chart(ws, "年化收益变化（百分点）", 2, 3, 10, 1, "A17")
    tab(
        wb,
        "账户表现",
        "24个账户   /   交易、资金与风险",
        "初始1000万元。区间内重算最高权益。滚动采用月末和期末完整756日窗口，达标为年化夏普大于1。首仓及补仓按各自成交日计。",
        get("metrics"),
        PERIOD
        + "annual/年化/p sharpe/夏普/n drawdown/最大回撤/p total/累计收益/p usage/平均仓位/p buys/首仓数/i partial/首仓缩量/i filled/补入数/i orders_rejected/新开资金拒单/i/17 hits/达标窗口/i windows/窗口总数/i rate/达标率/p",
        "D5",
    )
    tab(
        wb,
        "触发与成交",
        "首仓缺口有多少能补上",
        "前七项以首仓日归期。比例为部分成交持仓的等权平均，未补到也计入。小额指首笔低于申请股数10%。最后七项按补单执行日统计，允许零成交重试。",
        get("completion"),
        PERIOD
        + "partial/首仓缩量/i attempted/曾尝试/i added/后来补入/i partial_mean/初始满足率/p final_mean/最终满足率/p small/小额笔数/i small_added/小额获补/i attempts/补单次数/i filled/成交/i cash/现金不足/i left_pool/移出名单/i ex/除权取消/i price/价格不符/i risk/预算不足/i no_quote/无行情/i",
        "D5",
    )
    tab(
        wb,
        "大赢家",
        "相同日期买入的共同机会   /   W4周前30",
        "以原海龟持有期内复权收盘曾涨50%且已平仓的交易作为统一标签。同日买到计一次。覆盖率为首次达标收盘持仓占原申请量，未买及已卖按零，按全部事件等权。整笔盈亏按入场期归组。",
        get("coverage"),
        PERIOD
        + "n/机会数/i hit/同日买到/i alive/达标仍持有/i improved/达标前已补/i avg/平均覆盖率/p profit/整笔净额万元/w/18 extra/补入净额万元/w/18",
        "D5",
    )
    tab(
        wb,
        "大赢家明细",
        "统一标签的逐笔成交",
        "首仓与补仓均来自完整回放。同日买到但提前退出者，达标日覆盖为零。未在指定日建仓的后来买入未计。买入日有重叠的账户并非独立样本。",
        [r for r in get("winners") if r["mode"] in ("base", "refill")],
        COMMON
        + "symbol/股票/t/17 entry/标准买日/t/16 day50/首次达标/t/16 hit/同日买到/i initial/初始满足/p add_day/补入日/t/16 cover/达标日覆盖/p exit/本账户退出/t/16 profit/整笔万元/w extra/补入万元/w",
    )
    tab(
        wb,
        "账户差归因",
        "允许补仓与不补仓   /   区间累计收益差",
        "单位为百分点。合计等于补入股份贡献加共同首仓投入差、仅试验首仓和被挤出首仓的反向贡献。分母按各自实际期初权益，跨期只计当段变化。",
        get("bridge"),
        PERIOD
        + "extra/补入股数/d common/共同首仓差/d new/新增首仓/d miss/原有首仓流失/d/17 total/累计差/d",
        "D5",
    )
    tab(
        wb,
        "买入变化",
        "再突破主方案   /   按全期贡献差排序",
        "同一股票同一首次成交日为共同首仓。原始组、主方案首仓和新增股数均按各自全期初始权益折算为贡献百分点。表内保留所有交易。",
        sorted(
            [
                r
                for r in get("detail")
                if r["period"] == "all" and r["mode"] == "refill"
            ],
            key=lambda r: (r["case"], -abs(float(r["delta"]))),
        ),
        "case/组合/t/27 symbol/股票/t/17 entry/首次买入/t/16 category/配对/t qty0/原始股数/i qty1/主首仓股数/i topup/补股数/i original/原始贡献/d first/主首仓贡献/d extra/补股贡献/d delta/贡献差/d",
    )
    tab(
        wb,
        "补仓流水",
        "实际补仓   /   每笔持仓只可补入一次",
        "原计划为首笔开盘申请股数。补仓后未改变止损线。补股净额从整笔净额中分离，包含新增权息、成本和期末估值，不含挤出效应。",
        [r for r in read(run / "audit/trades.csv") if r["add_day"]],
        COMMON
        + "symbol/股票/t/17 entry/首笔日/t/16 target/原计划/i initial/首笔股数/i add_day/补入日/t/16 added/补入股数/i fraction0/首笔比例/p fraction1/最终比例/p risk_used/风险用量/p exit/平仓日/t/16 cost/补入万元/w extra/补股净额万元/w/18 profit/整笔万元/w",
    )
    tab(
        wb,
        "夏普差",
        "同日配对分块重抽   /   方案减原始",
        "5,000次循环分块重抽，主块长60个交易日，列出逐项95%分位区间。没有针对历史多次比较做修正。",
        get("paired"),
        PERIOD + "block/块长/i delta/夏普差/n low/下界/n high/上界/n",
    )
    tab(
        wb,
        "年度",
        "连续账户逐年收益",
        "2026年截至12月16日，年度数据沿用实际持仓。",
        get("annual"),
        COMMON + "year/年份/t/18 ret/年度收益/p/22",
    )
    tab(
        wb,
        "审计",
        "独立复算   /   24个账户",
        "订单是新开和退出委托。补仓另列。逐日验证现金、股票市值、权益和持仓数量。最高单股为最高收盘市值占比。",
        read(run / "audit/checks.csv"),
        COMMON
        + "days/交易日/i orders/订单/i trades/持仓笔数/i attempts/补单尝试/i fills/补入/i max_stock/最高单股/p",
    )


def publish(run, mode, builder, charts):
    assert (
        __debug__
        and run.resolve().parent == Path("results/cn_cross").resolve()
        and not run.is_symlink()
    )
    info = json.loads((run / "run.json").read_bytes())
    assert info["run"] == run.name and info["references"] == verify("cn_cross")
    assert (run / "README.md").is_file()
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.creator = "cn_cross"
    builder(wb, run)
    book = run / f"CSI300_{mode}.xlsx"
    pack = book.with_suffix(".zip")
    assert not pack.exists() and not book.exists()
    wb.save(book)
    replica = load_workbook(book)
    assert (
        replica.sheetnames == wb.sheetnames
        and sum(len(s._charts) for s in replica) == charts
    )
    for p, q in zip(wb, replica, strict=True):
        assert (p.max_row, p.max_column) == (q.max_row, q.max_column)
        assert not any(x.data_type == "e" for row in q for x in row)
    replica.close()
    src = run / "source/experiments" / Path(__file__).name
    if src.exists():
        assert digest(src) == digest(Path(__file__))
    else:
        shutil.copyfile(__file__, src)
    files = [
        p
        for p in sorted(run.rglob("*"))
        if p.is_file()
        and p.name != "bars.npy"
        and "tmp" not in p.relative_to(run).parts
    ]
    assert all(not p.is_symlink() for p in files)
    manifest = run / "SHA256SUMS"
    with manifest.open("x", encoding="utf-8") as f:
        for p in files:
            print(digest(p), p.relative_to(run), sep="  ", file=f)
    with ZipFile(pack, "x", ZIP_DEFLATED) as z:
        for p in [manifest, *files]:
            z.write(p, p.relative_to(run))
    with ZipFile(pack) as z:
        assert z.testzip() is None
        for line in z.read("SHA256SUMS").decode().splitlines():
            sha, name = line.split("  ", 1)
            assert hashlib.sha256(z.read(name)).hexdigest() == sha
    export = Path("/mnt/data/cn_cross") / run.name
    export.mkdir(parents=True)
    for p in (run / "README.md", book, pack):
        shutil.copyfile(p, export / p.name)
        assert digest(export / p.name) == digest(p)
    print(export, len(wb.sheetnames), len(files), digest(pack))


if __name__ == "__main__":
    publish(Path(sys.argv[1]), "refill", fill, 1)
