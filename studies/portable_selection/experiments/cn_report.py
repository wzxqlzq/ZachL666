"""Private, China-only report of unchanged cap80 signal and A-share execution paths."""

from hashlib import sha256
from math import isclose
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import sys
import shutil
from openpyxl import Workbook, load_workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.styles import Font, PatternFill
from studies.manage import digest
from .common import guard, read, seal, ID
from .cn_drivers import PIN13
from .cn_analysis import PINS, MODES
from .report import sheet

FINALPINS = {
    **PINS,
    "013": PIN13,
    "014": "0c89f23cc0a3746aaaeb156649a7d30700e6e314b12fe50d148315e7f9f0af0f",
}
NAME = {
    "CSI": "沪深300",
    "all": "沪深合格全池",
    "outside": "沪深300以外",
    "liquid": "成交额前300",
    "exliq": "300外成交额前300",
    "inside10": "全池入选后仅留300内",
    "outside10": "全池入选后仅留300外",
}
MODE = {"auction": "集合竞价", "guard02": "买入限价 +2%"}
DATES = {
    "full": "全期",
    "early": "2017至2021",
    "late": "2022年起",
    "recent": "2025年起",
    "dd": "最大回撤期",
}
BASE = "pool/选股范围/s/25 method/成交规则/s/18 "
METRIC = "cagr/净年化/p/14 sharpe/夏普/f/12 mdd/最大回撤/p/14 "


def label(rows):
    for r in rows:
        r.update(
            pool=NAME.get(r.get("arm")),
            method=MODE[r["case"]],
            phase=DATES.get(r.get("period"), r.get("period")),
        )
        if "member" in r:
            r["identity"] = "300成分" if r["member"] == "1" else "300以外"
    return rows


def table(wb, name, title, note, data, spec, freeze=2):
    sheet(wb, name, title, note, data, spec, freeze)
    ws = wb[name]
    for j, s in enumerate(spec.split(), 1):
        k, _, fmt, _ = s.split("/")
        for i, r in enumerate(data, 5):
            cell = ws.cell(i, j)
            if fmt == "f":
                cell.number_format = "#,##0.000;[Red]-#,##0.000;0.000"
            if k == "mdd" and cell.value > 0.30:
                cell.fill = PatternFill("solid", fgColor="FDE4D9")
            if k == "pass" and r[k] == "通过":
                cell.fill = PatternFill("solid", fgColor="BCE8DD")
            if k == "sharpe":
                cell.font = Font(name="Microsoft YaHei", color="17304B", bold=True)
    return ws


def plots(wb, stats):
    monthly = {}
    for r in stats:
        monthly[r["date"][:7]] = r
    colors = ["126960", "CE643B", "923765", "317AC1", "806E3C"]
    for m in MODES:
        keys = ["CSI", "all", "outside", "liquid", "exliq"]
        records = [
            dict(date=d, **{g: x["base__" + g + "__" + m] for g in keys})
            for d, x in monthly.items()
        ]
        name = "竞价净值" if m == "auction" else "限价净值"
        ws = table(
            wb,
            name,
            MODE[m] + "   |   月末净值",
            "期初为 1，最后一个月截至 2026-09-24。按月取最后一日的净值作图，实际最大回撤按逐日净值计算。",
            records,
            "date/年月/s/16 " + " ".join(g + "/" + NAME[g] + "/f/22" for g in keys),
            1,
        )
        chart = LineChart()
        chart.title = MODE[m] + "   ·   扣费后账户净值"
        chart.height = 13
        chart.width = 24
        chart.legend.position = "b"
        chart.add_data(
            Reference(ws, min_col=2, max_col=6, min_row=4, max_row=len(records) + 4),
            titles_from_data=True,
        )
        chart.set_categories(
            Reference(ws, min_col=1, min_row=5, max_row=len(records) + 4)
        )
        chart.x_axis.tickLblSkip = 12
        chart.y_axis.scaling.min = 0
        chart.y_axis.numFmt = "0.0"
        for line, color in zip(chart.series, colors, strict=True):
            line.graphicalProperties.line.solidFill = color
            line.graphicalProperties.line.width = 26500
            line.smooth = False
        ws.add_chart(chart, "H4")


def build(root, storage):
    wb = Workbook()
    wb.remove(wb.active)
    p = storage / "013"
    full = label(read(p / "summary.csv"))
    base = [x for x in full if x["scenario"] == "base"]
    stress = [x for x in full if x["scenario"] == "delay"]
    for x in full:
        x["pass"] = "通过" if x["passpair"] == "1" else "超出"
        x["ending"] = float(x["end"]) / 10000
        x["fees"] = float(x["cumfees"]) / 10000
    s = table(
        wb,
        "五个股票池",
        "01    同一套 cap80 选股，五个沪深股票池中仅沪深 300 满足两套回撤约束",
        "2017-01-03 至 2026-09-24   /   初始 1,000 万元   /   30A-26-VH   /   周选 10 只   /   双机制日末最大回撤均须在 30% 以内。扩展池为估算。",
        base[:10],
        BASE
        + METRIC
        + "pass/双机制30%/s/15 vol/年化波动/p/14 ending/期末万元/f/18 avg_weight/平均仓位/p/14 avg_hold/平均持股数/f/14 buys/买入笔数/i/13 names/买入标的数/i/14 start/回撤峰值日/s/17 trough/回撤谷底日/s/17",
    )
    for i, txt in enumerate(
        [
            "实际买入时，沪深300以外的股票占全池买入笔数的64.52%。两套成交机制下，它们对全池最大回撤分别贡献69.24、57.33个百分点。",
            "2025年起，沪深300的夏普降至0.508和0.504。样本曾用于设计选股规则，结果只用于历史比较。",
            "只需查看研究结果，可先读五个股票池、选股本身和回撤归因。两张净值表的图在数字区右侧。",
        ],
        17,
    ):
        s.merge_cells(start_row=i, end_row=i, start_column=1, end_column=12)
        cell = s.cell(i, 1, txt)
        cell.font = Font(name="Microsoft YaHei", size=11, color="17304B")
        s.row_dimensions[i].height = 27
    scores = label(read(p / "scores.csv"))
    for v in scores:
        v["horizon"] = {
            "open20": "周初起20日",
            "open60": "周初起60日",
            "break20": "突破后20日",
        }[v["measure"]]
    table(
        wb,
        "选股本身",
        "02    看同一股票池中，入选者后续表现比可比股票高多少",
        "周初按周比较，突破后按同一开盘日的可比突破样本比较。差值按价格口径计算，尚未计入仓位、止损和费用。95% 区间按 13 周循环分块重抽。",
        scores,
        BASE
        + "horizon/窗口/s/17 picked/入选涨跌/p/13 base/对照涨跌/p/13 adv/相对差值/d/14 lo13/区间下限/d/13 hi13/区间上限/d/13 matched_weeks/配对周数/i/13 members/入选中300占比/p/18 eligible/池中300占比/p/17 width/每周可选数/f/16 same/与原池重合只数/f/18",
    )
    d = label(read(storage / "014/daily_attribution.csv"))
    d.sort(key=lambda x: (0 if x["period"] == "dd" else 1, x["case"], x["first"]))
    table(
        wb,
        "回撤归因",
        "03    全池单一账户的每日损益，按实际买入时的成分身份拆分",
        "净贡献为各组损益除以该段期初全账户资产。两组相加等于账户区间收益，含浮盈亏。回撤归因从前高的下一交易日起算，费滑为正数扣项。",
        d,
        "method/成交规则/s/18 phase/期间/s/17 identity/买入归属/s/15 first/起始交易日/s/17 last/末日/s/17 mv/平均市值占比/p/17 gross/费前贡献/d/16 fees/费滑占期初/p/16 net/净贡献/d/16 total/账户区间收益/d/17",
    )
    table(
        wb,
        "买入归属",
        "04    全池账户在不同成分身份上的累计损益",
        "按每笔买入的实际成交日归属，持仓期间的指数调整不改变归属。全期金额单位为万元，期末持仓按收盘标记。",
        label(read(p / "attribution.csv")),
        "method/成交规则/s/18 identity/买入归属/s/18 count/买入笔数/i/15 share/笔数占比/p/16 names/股票数/i/14 open/未平仓数/i/15 profit_10k/累计净损益万元/f/24",
    )
    table(
        wb,
        "拆分对照",
        "05    全池十只中拆出两组，分别运行独立账户",
        "按周名单生效时的沪深300身份分组，空位不补。账户共享相同的起始条件，各自使用资金，收益不能相加。",
        base[10:],
        BASE
        + METRIC
        + "seats/平均候选数/f/16 avg_weight/平均仓位/p/15 avg_hold/平均持股数/f/16 buys/买入笔数/i/14 ending/期末万元/f/18",
    )
    periods = label(read(p / "periods.csv"))
    sp = "phase/期间/s/17 begin/首日/s/17 end/末日/s/17 total/区间收益/d/14 "
    table(
        wb,
        "分段",
        "06    延续之前的账户持仓，各段单独计算回撤",
        "2025 年起是 2022 年起的子区间。历史尾段只用于观察近期表现，尚未独立验证。",
        [x for x in periods if not x["period"].isdigit()],
        BASE + sp + METRIC,
    )
    table(
        wb,
        "逐年",
        "07    逐年扣费后收益",
        "2026 年只到 9 月 24 日。年内最大回撤从上一年最后一个交易日的净值起算，可能低于跨年最大回撤。",
        [x for x in periods if x["period"].isdigit()],
        BASE + sp + "sharpe/夏普/f/13 mdd/年内回撤/p/14 vol/年化波动/p/14",
    )
    plots(wb, read(p / "daily.csv"))
    table(
        wb,
        "委托执行",
        "08    按两种开盘委托分别检查执行约束",
        "大单指成交股数超过当日总量 10% 的次数，只作诊断。两套模拟均无开盘排队或真实竞价容量数据，使用到价可成交的假设。",
        base,
        BASE
        + "attempts/委托笔数/i/14 fills/成交笔数/i/14 cancelled/出池撤销/i/14 up_limit/涨停阻买/i/13 down_limit/跌停阻卖/i/13 above_bid/超限价/i/13 no_size/无可买量/i/13 no_quote/无报价/i/13 same_day_large/大单笔数/i/14 fees/总费滑万元/f/16 win/平仓胜率/p/14",
    )
    table(
        wb,
        "权益日期敏感性",
        "09    代理支付日及上市日统一推迟五个交易日",
        "原池与扩展池一并推迟。无确认方案且只改价格的事件均未落在隔夜持仓上。300773 在 2021-05-17 有一项前收差异，影响 300 外成交额前 300 的限价账户。",
        stress,
        BASE
        + METRIC
        + "pass/双机制30%/s/15 proxy/代理事件数/i/15 gaps/仅复权事件数/i/16 watch/待查事件数/i/15",
    )
    table(
        wb,
        "配对区间",
        "10    相对原池的差值及历史敏感区间",
        "同一批交易日同步抽取 5,000 次，主口径 60 日循环分块，另列 20 日与 120 日。负值表示低于原池。未校正多重比较。",
        label(read(p / "paired.csv")),
        BASE
        + "block/块长交易日/i/15 sharpe/夏普差/f/13 sharpe_lo/95%下限/f/14 sharpe_hi/95%上限/f/14 cagr/净年化差/d/16 cagr_lo/95%下限/d/14 cagr_hi/95%上限/d/14",
    )
    table(
        wb,
        "逐年剔除",
        "11    依次去掉一整年日收益，再连接其余历史路径",
        "事后敏感性检查，仓位仍取原回测，只解释年份影响。2026 年为部分年度。",
        label(read(storage / "014/drop_year.csv")),
        BASE + "year/剔除年份/s/14 " + METRIC + "delta/相对原池夏普差/f/21",
    )
    table(
        wb,
        "权益补录",
        "12    补齐旧分红页前后的差别",
        "初版仅在方案未明时按前收调整价格，不确认现金和股数。后续核对并补录 78 条，包含初版持仓遇到的所有缺失方案。",
        base,
        BASE
        + "prior_cagr/初版年化/p/16 prior_sharpe/初版夏普/f/15 prior_mdd/初版最大回撤/p/17 "
        + METRIC,
    )
    file = root / "A股选股验证.xlsx"
    wb.save(file)
    new = load_workbook(file)
    assert wb.sheetnames == new.sheetnames and len(new.sheetnames) == 14
    for ws in wb:
        other = new[ws.title]
        assert (
            ws.max_row == other.max_row
            and ws.max_column == other.max_column
            and len(ws._charts) == len(other._charts)
        )
        for row in ws.rows:
            for cell in row:
                v = cell.value
                w = other[cell.coordinate].value
                if isinstance(v, (float, int)):
                    assert isclose(v, w, abs_tol=1e-12, rel_tol=1e-12)
                else:
                    assert v == w, (cell.coordinate, v, w)
    print("workbook checked", len(wb.sheetnames))


def publish(root, storage, base):
    guard(root)
    assert base == Path("/mnt/data") / ID
    for k, sig in FINALPINS.items():
        assert seal(storage / k) == sig, k
    build(root, storage)
    dest = base / root.name
    dest.mkdir(parents=True, exist_ok=False)
    files = {}
    for i in ["008", "009", "010", "011", "012", "013", "014"]:
        src = storage / i
        for f in sorted(src.iterdir()):
            if not f.is_file():
                continue
            if (
                f.name
                in (
                    "run.json",
                    "main.log",
                    "config.json",
                    "tests.log",
                    "choices.csv",
                    "accounts.csv",
                )
                or (
                    i == "012"
                    and (f.suffix in {".gz", ".csv"} or f.name == "meta.json")
                )
                or (i in ("013", "014") and f.suffix in {".csv", ".json"})
            ):
                files[i + "/" + f.name] = f
    for i in ("008", "009", "010", "011", "012", "013", "014", root.name):
        src = storage / i / "source"
        for f in [
            *src.glob("experiments/cn*.py"),
            *src.glob("validation/test_cn*.py"),
            src / "strategies/cap.py",
            src / "cn_plan.md",
        ]:
            if f.exists():
                files[i + "/source/" + str(f.relative_to(src))] = f
    for name in (
        "A股选股验证.xlsx",
        "README.md",
        "run.json",
        "tests.log",
        "config.json",
    ):
        files[name] = root / name
    target = dest / "cap80_A股核验.zip"
    with ZipFile(target, "x", ZIP_DEFLATED) as z:
        for k, f in files.items():
            z.write(f, k)
        z.writestr(
            "SHA256SUMS",
            "".join(f"{digest(f)}  {k}" + chr(10) for k, f in files.items()),
        )
    with ZipFile(target) as z:
        assert z.testzip() is None
        for line in z.read("SHA256SUMS").decode().splitlines():
            s, f = line.split("  ", 1)
            assert sha256(z.read(f)).hexdigest() == s
    for f in [
        root / "A股选股验证.xlsx",
        root / "README.md",
        storage / "013/summary.csv",
        storage / "013/daily.csv",
    ]:
        with (dest / f.name).open("xb") as stream:
            shutil.copyfileobj(f.open("rb"), stream)
        assert digest(dest / f.name) == digest(f)
    print("verified", len(files), "entries", digest(target), dest)


if __name__ == "__main__":
    publish(*map(Path, sys.argv[1:]))
