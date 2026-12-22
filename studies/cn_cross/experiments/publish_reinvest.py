"""Build the two traceable workbooks and export the run-specific artifacts."""

from collections import defaultdict
import hashlib
import json
from pathlib import Path
import shutil
import sys
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook, load_workbook
from openpyxl.chart import LineChart, BarChart, Reference
from studies.cn_cross.experiments.report import (
    sheet,
    banner,
    TEAL,
    GRAY,
    TEXT,
    PCT,
    AMT,
    INT,
    FLOAT,
    TERMS,
)
from studies.cn_cross.experiments.drawdown import read
from studies.manage import digest, verify

NAMES = {
    "A": "A  cap80 海龟",
    "B": "B  cap80 移动10%",
    "C": "C  R4_long 海龟",
    "D": "D  R4_long 移动10%",
}
MODE = {"base": "原始", "local": "峰后才延迟", "hold": "全程延迟"}
RULE = {"ratio": "按比例", "FIFO": "先进先出", "LIFO": "后进先出"}
REASONS = {
    "fixed_stop": "初始止损",
    "percent_trail": "10%移动",
    "breakdown": "20日低点",
    "": "未平仓",
}
MAP = {
    "case": NAMES,
    "mode": MODE,
    "period": TERMS,
    "reason": REASONS,
    "rule": RULE,
    "category": {
        "old": "原持仓",
        "both": "同日同股",
        "original": "仅原始",
        "delayed": "仅延迟",
    },
    "old": {"True": "期初持仓", "False": "期内新增"},
    "kind": {"new": "期内买入", "all": "全部平仓"},
}
FORM = {"i": INT, "n": FLOAT, "m": AMT, "p": PCT, "t": TEXT, "w": AMT, "b": PCT}


def render(wb, name, caption, desc, rows, columns, freeze="C5"):
    fields = []
    for col in columns.split():
        key, label, kind, *width = col.split("/")
        fields.append((key, label, kind, int(width[0]) if width else 15))

    def get(r, key, kind):
        v = r[key]
        if key in MAP:
            return MAP[key][v]
        if kind == "t":
            return v
        return float(v) / {"w": 10000, "b": 10000}.get(kind, 1)

    values = [[get(r, key, kind) for key, label, kind, size in fields] for r in rows]
    return sheet(
        wb,
        name,
        caption,
        desc,
        [c[1] for c in fields],
        values,
        [c[3] for c in fields],
        [FORM[c[2]] for c in fields],
        freeze,
    )


def chart(ws, kind, title, left, right, cat, top, last, where):
    c = LineChart() if kind == "line" else BarChart()
    c.title = title
    c.width = 22
    c.height = 8.0
    if kind == "line":
        c.y_axis.numFmt = "0%"
        c.y_axis.scaling.max = 0
        c.y_axis.scaling.min = -0.3
        c.x_axis.tickLblSkip = 2
    else:
        c.type = "col"
        c.grouping = "stacked"
        c.overlap = 100
    c.x_axis.tickLblPos = "low"
    c.legend.position = "b"
    c.add_data(
        Reference(ws, min_col=left, max_col=right, min_row=top, max_row=last),
        titles_from_data=True,
    )
    c.set_categories(Reference(ws, min_col=cat, min_row=top + 1, max_row=last))
    for j, s in enumerate(c.series):
        color = ["266484", "008773", "D38B32", "C05248"][j]
        if kind == "line":
            s.graphicalProperties.line.solidFill = color
            s.graphicalProperties.line.width = 24500
            s.smooth = False
        else:
            s.graphicalProperties.solidFill = color
            s.graphicalProperties.line.noFill = True
    ws.add_chart(c, where)


def workbook7(wb, get):
    base = "case/组合/t/24 mode/卖款处理/t/17 "
    eps = get("episodes")
    focus = sorted(
        [r for r in eps if r["start"] == "2019-04-08" and r["case"] in "BD"],
        key=lambda r: (r["case"], ["base", "local", "hold"].index(r["mode"])),
    )
    epcols = "initial/起点万元/w final/终点万元/w ret/区间收益/p usage/平均仓位/p locked/平均待用占比/p days_locked/有待用款天数/i buys/新买入笔数/i"
    ws = render(
        wb,
        "总览",
        "资金再投入   /   2019年4月8日至2020年3月27日",
        "收盘至收盘共237个交易日。原始与峰后才延迟账户从完全相同的持仓和现金出发。全程延迟从2017年起执行，起点权益与持仓会不同。",
        focus,
        base + epcols,
    )
    for i, t in enumerate(
        [
            "10%退出若先于同笔海龟成交，延迟账户将卖款保留为现金，待海龟本可成交的开盘才允许买入。其他买单和仓位按账户当时的可用资金重算。",
            "2019年4月起的同起点实验中，延迟账户少亏6.88和3.44个百分点。全程延迟降低两组全期年化和夏普，且2022年起回撤更深。",
            "资金流向属于会计分摊。相同起点对照包含成交机会与仓位变化，两个口径不可相加。A、C的海龟账户仅在完整绩效和明细中列出。",
        ],
        12,
    ):
        banner(ws, i, 9, t, GRAY if i == 13 else TEAL, 10, 30)
    monthly = defaultdict(dict)
    for r in get("months"):
        if r["case"] in "BD" and r["mode"] in ("base", "local"):
            monthly[r["end"]][r["case"] + r["mode"]] = r["cumulative"]
    path = [dict(day="2019-04-08", Bbase=0, Blocal=0, Dbase=0, Dlocal=0)] + [
        dict(day=d, **r) for d, r in sorted(monthly.items())
    ]
    ws = render(
        wb,
        "回撤路径",
        "同一起点   /   各月末累计收益",
        "统一使用2019年4月8日收盘为初始权益。终点为2020年3月27日。图中展示相对起点损益。",
        path,
        "day/日期/t/17 Bbase/B原始/p/17 Blocal/B峰后延迟/p/18 Dbase/D原始/p/17 Dlocal/D峰后延迟/p/18",
        "B5",
    )
    chart(ws, "line", "cap80   /   累计收益", 2, 3, 1, 4, 4 + len(path), "A20")
    chart(ws, "line", "R4_long   /   累计收益", 4, 5, 1, 4, 4 + len(path), "A38")
    rows = [r for r in get("metrics") if r["mode"] != "local"]
    render(
        wb,
        "完整绩效",
        "全程资金政策   /   账户表现",
        "2022年起承接上期持仓与权益，回撤在区间内重算。按月末和区间末观察756日夏普大于1的窗口数量。局部对照只分析指定回撤。",
        rows,
        base
        + "period/期间/t/17 annual/年化收益/p sharpe/夏普/n drawdown/最大回撤/p usage/平均仓位/p locked/平均待用/p buys/买入笔数/i delayed/延迟卖款笔数/i hits/达标数/i n/总窗口/i rate/达标率/p",
    )
    render(
        wb,
        "持仓拆分",
        "期初持仓与新增交易   /   幅度以区间期初权益为基准",
        "期初持仓从峰值日收盘开始计价，期内新增自买入起计。持仓到谷底尚未卖出时按谷底市值计。所有金额变化仅取指定区间内的部分。",
        get("summary"),
        base
        + "old/买入时期/t n/笔数/i losses/负贡献数/i closed/已平仓数/i loss/负贡献/p gain/正贡献/p net/净贡献/p unclosed/未平贡献/p",
    )
    render(
        wb,
        "连亏记录",
        "连续亏损的卖出日   /   按同日平仓总额计算",
        "无卖出日跳过，同日合并后净损益非负即结束。整笔净额按历史成本，区间贡献以峰值日收盘权益为基准。区间为2019年4月8日收盘至2020年3月27日收盘。",
        get("runs"),
        base
        + "kind/纳入交易/t start/首次卖出/t end/末次卖出/t sell_days/亏损卖出日/i trades/平仓数/i negative/亏损笔数/i net/整笔净额万元/w/18 contrib/区间贡献/p symbols/按卖日列股票/t/88",
    )
    render(
        wb,
        "同起点对照",
        "允许立即使用卖款   /   同股票同买入日配对",
        "差额为原始减峰后才延迟。仅原始表示延迟方案同日没有这笔成交，换日成交各自另列。买入额含佣金。正值有利于立即再投入。",
        sorted(get("bridge"), key=lambda r: (r["case"], float(r["delta"]))),
        "case/组合/t/24 symbol/股票/t/18 buy/买入/t category/类别/t base_cost/原投入万元/w local_cost/延迟投入万元/w base/原始贡献/p local/延迟贡献/p delta/贡献差/p",
    )
    render(
        wb,
        "资金分摊",
        "提前释放的资金   /   对三种记账方式的敏感性",
        "只计海龟本可卖出前首次再用、且在区间内有持仓或损益的买入。资金累计额可包含多次周转。单笔回报按其资金来源比例分摊，不能视为不买该笔的反事实收益。",
        get("funds"),
        "case/组合/t/24 rule/分摊方法/t old/目标买入/t allocated/分摊万元/w loss/负贡献/p gain/正贡献/p net/净贡献/p",
    )
    render(
        wb,
        "资金去向",
        "资金来源与下一笔买入   /   按金额降序",
        "原股卖出后的可用现金在每次买入时分配，目标股票卖出后作为新的资金来源。海龟卖出日当天及以后不再算提前再用。含微小尾款，0.00可代表四舍五入。",
        sorted(
            get("trace"),
            key=lambda r: (
                r["case"],
                r["rule"] != "ratio",
                r["rule"],
                -float(r["allocated"]),
            ),
        ),
        "case/组合/t/24 rule/分摊方法/t source/来源股/t/17 sale/原卖出/t release/海龟可卖/t target/买入股/t/17 target_buy/新买入/t target_exit/新卖出/t allocated/分摊万元/w fraction/新买入占比/p contrib/分摊贡献/p",
    )
    render(
        wb,
        "逐笔盈亏",
        "回撤区间内的逐笔损益",
        "卖出日可能晚于谷底，区间贡献一律截至谷底。0.00可能为非零小额。",
        get("trades"),
        base
        + "symbol/股票/t/17 buy/买入/t exit/实际卖出/t old/来源/t basis/整笔成本万元/w/17 weight/期初权重/p profit/区间损益万元/w/17 contrib/贡献/p",
    )
    render(
        wb,
        "配对检验",
        "原始减全程延迟   /   夏普差",
        "日历配对循环分块5,000次，主块长60日，区间为逐项95%分位数，未校正历次研究筛选。",
        get("paired"),
        "case/组合/t/24 period/期间/t/18 block/块长/i delta/夏普差/n low/区间下界/n high/区间上界/n",
    )
    render(
        wb,
        "指定区间",
        "相同日期   /   三段历史",
        "从起点收盘到终点收盘的区间收益。包含两个先前海龟退出回撤较深的时段。",
        [r for r in eps if r["mode"] != "local"],
        base + "start/起始收盘/t end/终点收盘/t " + epcols,
    )
    render(
        wb,
        "年度",
        "各年收益   /   原始减全程延迟",
        "各年承接真实账户。2026年截至12月16日。",
        get("annual"),
        "case/组合/t/24 year/年份/t/17 base/原始/p/18 hold/全程延迟/p/18 delta/收益差/p/18",
    )


def workbook8(wb, get):
    cols = "bp/风险/b/11 case/组合/t/24 "
    summary = get("summary")
    ws = render(
        wb,
        "总览",
        "风险预算   /   平仓损失超过预算的频率",
        "按实际平仓日分期。所有平仓均纳入分母，实际净亏损除以买入信号日预算。超1倍和超2倍均按严格大于计，超2倍是超1倍的子集。同一事件在多账户中会重复。",
        summary,
        cols
        + "period/期间/t/17 n/总笔数/i fixed/初始止损数/i over/超1倍/i over2/超2倍/i over2_fixed/其中初始止损/i/17 worst/最大倍数/n ticker/最大损失股/t/17 day/该笔平仓日/t",
    )
    for i, text in enumerate(
        [
            "1%风险的B、D各有4笔交易亏损超过2倍预算。其中3笔集中在2020年2月3日和4日。两账户2022年起均没有超过2倍预算的平仓。",
            "预算按信号日权益计算，实际股数受整手及现金限制。收盘触发时可能已越过止损线，下一可交易开盘价格仍会变化。",
            "50个基点代表0.5%风险。风险下调后交易、仓位和预算分母均变化，倍数高低不等于账户损失大小。",
        ],
        22,
    ):
        banner(ws, i, 11, text, TEAL if i % 2 == 0 else GRAY, 10, 28)
    parts = "distance/初始距离/w adjustment/权息调整/w line/退出线差/w breach/收盘越线/w gap/收盘至开盘/w slip/卖出滑点/w fees/双边佣金/w"
    cluster = get("cluster")
    rows = []
    for r in cluster:
        if r["reason"] == "fixed_stop":
            rows.append(
                dict(
                    r, cost=float(r["slip"]) + float(r["fees"]), ticker=r["symbol"][:6]
                )
            )
    assert all(abs(float(r["adjustment"])) < 1e-5 for r in rows)
    ws = render(
        wb,
        "止损拆分图",
        "七笔连亏中的五笔初始止损   /   金额单位为万元",
        "两个账户各五笔，先列cap80，再列R4_long。仅展示实际净亏损的加总项。卖出费用列含滑点和双边佣金。微小数值按两位小数展示。",
        rows,
        "case/组合/t/23 ticker/股票/t/13 distance/初始距离/w breach/收盘越线/w gap/至次日开盘/w cost/费用及滑点/w actual/净亏损/w multiple/预算倍数/n",
    )
    chart(ws, "bar", "cap80   /   五笔初始止损损失（万元）", 3, 6, 2, 4, 9, "A17")
    chart(ws, "bar", "R4_long   /   五笔初始止损损失（万元）", 3, 6, 2, 4, 14, "A34")
    for s in ws._charts[-1].series:
        s.val.numRef.f = s.val.numRef.f.replace("$5:", "$10:")
        s.cat.numRef.f = s.cat.numRef.f.replace("$5:", "$10:")
    cols2 = (
        cols
        + "symbol/股票/t/17 buy/买入/t signal/卖出信号/t exit/平仓/t reason/原因/t/16 weight/初始成交占比/p/17 budget/计划预算/w actual/实际净亏损/w multiple/预算倍数/n "
    )
    render(
        wb,
        "两组七笔",
        "2020年2月3日至3月13日   /   连续五个亏损卖出日",
        "分项及预算单位万元。净亏损按正数显示，最后一列以2019年4月8日权益为分母。收盘越线相对于当日实际触发线，包含10%移动退出。",
        cluster,
        cols2 + parts + " fraction/占峰值权益/p",
        "D5",
    )
    severe = [r for r in get("closed") if float(r["multiple"]) > 2]
    render(
        wb,
        "超过两倍",
        "平仓损失严格超过预算两倍   /   所有账户",
        "金额单位万元。按计划预算倍数降序排列。倍数以原始风险金额为分母，不按缩量后的实际止损金额计算。",
        sorted(severe, key=lambda r: -float(r["multiple"])),
        cols2 + parts,
        "D5",
    )
    render(
        wb,
        "价格核对",
        "从初始止损到实际成交   /   超2倍交易",
        "价格单位为元，实际买入和实际卖出含滑点。触发收盘和退出线均已转换到卖出日单位，初始止损列也按权息调整。",
        severe,
        cols
        + "symbol/股票/t/17 buy/买入/t signal/触发日/t exit/卖出日/t units/买入股数/i shares/卖出股数/i entry/实际买入/n stop/初始止损/n trigger/退出线/n close/触发收盘/n open/卖出开盘/n sell/实际卖出/n",
        "D5",
    )
    render(
        wb,
        "初始止损汇总",
        "只看初始止损成交   /   账面金额合计",
        "单位为万元。各项以亏损为正，改善为负。汇总金额来自不同时间的真实仓位，不是账户收益率。初始距离按实际成交量计算。",
        summary,
        cols + "period/期间/t/17 fixed/笔数/i actual/净损失/w " + parts,
    )
    render(
        wb,
        "逐日集中",
        "同一平仓日内的严重损失   /   按账户分别统计",
        "本表仅统计净亏损超过2倍预算的交易。金额单位万元。其他同期持仓和交易的盈亏不计入。",
        get("severe_days"),
        cols + "day/平仓日/t count/笔数/i amount/净损失万元/w symbols/涉及股票/t/44",
    )
    render(
        wb,
        "逐笔账表",
        "八套账本   /   全部已平仓交易",
        "金额单位万元。净亏损为负数表示有盈利。分项完整精度和原始价格见归档内的 tables/closed.csv。",
        get("closed"),
        cols2 + parts,
        "D5",
    )


def publish(run, mode):
    assert (
        __debug__
        and run.resolve().parent == Path("results/cn_cross").resolve()
        and not run.is_symlink()
    )
    info = json.loads((run / "run.json").read_bytes())
    assert run.name == info["run"] and verify("cn_cross") == info["references"]
    src = run / "source/experiments"
    src.mkdir(exist_ok=True)
    for p in (
        Path(__file__),
        Path(__file__).with_name("report.py"),
        Path(__file__).with_name("drawdown.py"),
    ):
        if (src / p.name).exists():
            assert digest(src / p.name) == digest(p)
        else:
            shutil.copyfile(p, src / p.name)
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.creator = "cn_cross"

    def get(name):
        return read(run / "tables" / (name + ".csv"))

    if mode == "reinvest":
        assert (
            len(read(run / "checked.csv")) == 24 and len(read(run / "audit.csv")) == 8
        )
        assert "47 passed" in (run / "tests.log").read_text()
        workbook7(wb, get)
        assert len(wb.sheetnames) == 12
    else:
        assert mode == "stops" and json.loads((run / "audit.json").read_bytes())[
            "verified_exits"
        ] == len(get("closed"))
        workbook8(wb, get)
        assert len(wb.sheetnames) == 8
    assert (run / "README.md").is_file()
    book = run / f"CSI300_{mode}.xlsx"
    pack = book.with_suffix(".zip")
    assert not book.exists() and not pack.exists()
    wb.save(book)
    replica = load_workbook(book)
    assert replica.sheetnames == wb.sheetnames
    for original, copy in zip(wb, replica, strict=True):
        assert (
            original.max_row == copy.max_row and original.max_column == copy.max_column
        )
        assert all(v.data_type != "e" for row in copy for v in row)
    assert sum(len(s._charts) for s in replica) == 2
    replica.close()
    with ZipFile(book) as z:
        assert z.testzip() is None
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
    print(export, wb.sheetnames, len(files), digest(pack))


if __name__ == "__main__":
    publish(Path(sys.argv[1]), sys.argv[2])
