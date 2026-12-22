"""Verified outputs, no redistributed vendor bars."""

from pathlib import Path
import shutil
import sys
from zipfile import ZipFile, ZIP_DEFLATED
from hashlib import sha256
from math import isclose
from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.styles import PatternFill, Font, Alignment
from studies.manage import digest
from .common import ROOT, CODE, ID, guard, read, seal

PINS = {
    "001": "bc6beba08fb2447b99055aa3b094a0a5815a3a496a6994923f546a40e59a357c",
    "002": "559fa8de01d5549e36c976f0af8d9e1ff8807e7e7fa27a82dd4de08d0b5eac18",
    "003": "65d5d22f4169ed2c75adcfef4f726b95a599d964980769a147e252218ada607d",
    "004": "b5e4b45ec67ab307fcef67b8b2ba820741a54244ba4f64b86e18352759f59948",
    "006": "40919cb5581cf3150750484942475ce60736f6e4856a405b57477f0a83ddab03",
    "005": "5b6ada729a36b23e7beabe1026821c1595ed32b6d9f842495b995edaec1e5dfe",
}
NAMES = {
    "CSI": "沪深300",
    "bridge": "沪深300 · 宽表",
    "NDX": "纳斯达克100",
    "liquid": "成交额前300",
    "exliq": "300外成交额前300",
    "outside": "沪深300之外",
    "all": "沪深全池",
}
FILTER = {"auction": "竞价", "guard02": "限价保护", "local": "美股开盘"}
LABEL = {"open20": "周初起20日", "open60": "周初起60日", "break20": "突破后20日"}
SPAN = {
    "full": "全期",
    "early": "2017–2021",
    "late": "2022 年起",
    "inside": "300成分",
    "outside": "300之外",
}
NAVY = "17304B"
TEAL = "116D69"


def rows(run, name):
    result = read(ROOT / run / (name + ".csv"))
    for x in result:
        x["pool"] = NAMES[x["universe"]]
        x["method"] = FILTER.get(x.get("execution"))
        x["window"] = LABEL.get(x.get("measure"))
        for k in ["period", "source"]:
            if k in x:
                x[k] = SPAN.get(x[k], x[k])
    return result


def color(c):
    return PatternFill("solid", fgColor=c)


def sheet(wb, name, title, subtitle, data, cols, c=2):
    ws = wb.create_sheet(name)
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 85
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.page_setup.orientation = "landscape"
    ws.freeze_panes = get_column_letter(c + 1) + "5"
    ws.print_title_rows = "1:4"
    definitions = [s.split("/") for s in cols.split()]
    n = len(definitions)
    for i, (text, shade) in enumerate([(title, NAVY), (subtitle, "496475")], 1):
        ws.merge_cells(start_row=i, end_row=i, start_column=1, end_column=n)
        cell = ws.cell(i, 1, text)
        cell.fill = color(shade)
        cell.font = Font(
            name="Microsoft YaHei",
            color="FFFFFF",
            bold=i == 1,
            size=15 if i == 1 else 10,
        )
        cell.alignment = Alignment(vertical="center", indent=1, wrap_text=True)
        ws.row_dimensions[i].height = 36
    ws.row_dimensions[3].height = 5
    ws.row_dimensions[4].height = 35
    for j, (_, label, _fmt, width) in enumerate(definitions, 1):
        ws.column_dimensions[get_column_letter(j)].width = int(width)
        cell = ws.cell(4, j, label)
        cell.fill = color(TEAL)
        cell.font = Font(name="Microsoft YaHei", color="FFFFFF", bold=True)
        cell.alignment = Alignment(
            vertical="center", horizontal="center", wrap_text=True
        )
    for i, r in enumerate(data, 5):
        for j, (field, _head, kind, _w) in enumerate(definitions, 1):
            v = r[field]
            if v == "":
                v = None
            if v is not None and kind != "s":
                v = float(v)
            cell = ws.cell(i, j, v)
            cell.number_format = {
                "s": "@",
                "i": "#,##0",
                "p": "0.00%;[Red]-0.00%;0.00%",
                "d": "+0.00%;[Red]-0.00%;0.00%",
                "f": "0.0",
            }[kind]
            cell.alignment = Alignment(
                vertical="center",
                horizontal="left" if kind == "s" else "right",
                indent=1,
                wrap_text=kind == "s",
            )
            cell.font = Font(
                name="Microsoft YaHei",
                color=NAVY,
                size=10,
                bold=field in ("adv", "main"),
            )
            bg = "F1F5F8" if i % 2 else "FFFFFF"
            if field in ("adv", "main", "post", "exposure") and v is not None:
                bg = "D5F2E8" if v > 0 else "FBE4D7"
            cell.fill = color(bg)
        ws.row_dimensions[i].height = 46 if name == "历史周名单" else 22
    ws.auto_filter.ref = f"A4:{get_column_letter(n)}{len(data) + 4}"
    ws.sheet_properties.tabColor = TEAL


BASE = "pool/范围/s/23 method/价格条件/s/14 "
TAG = BASE + "window/观察窗口/s/17 period/期间/s/15 "
VALUE = "picked/入选涨跌/p/14 base/对照涨跌/p/14 adv/相对差值/d/14 "
RANGE = "lo13/13周区间下限/p/16 hi13/13周区间上限/p/16 lo26/26周区间下限/p/16 hi26/26周区间上限/p/16 "


def build(root):
    wb = Workbook()
    wb.remove(wb.active)
    summary = rows("003", "summary")
    a = {(r["universe"], r["execution"], r["measure"], r["period"]): r for r in summary}
    data = []
    for u in NAMES:
        for m in ["local"] if u == "NDX" else ["auction", "guard02"]:
            first, second, signal = [a[u, m, f, "全期"] for f in LABEL]
            data.append(
                dict(
                    first,
                    si=signal["picked"],
                    sb=signal["base"],
                    post=signal["adv"],
                    long=second["adv"],
                    recent=a[u, m, "open20", "2022 年起"]["adv"],
                    rs=a[u, m, "break20", "2022 年起"]["adv"],
                )
            )
    sheet(
        wb,
        "跨池比较",
        "01   同一选股规则在不同股票池的表现",
        "入选与对照均为固定期限、费用前价格变化。差值为入选减对照，百分数相减读作百分点。颜色仅表示正负。2026 年截至 9 月 24 日。",
        data,
        BASE
        + VALUE
        + "long/60日差值/d/14 si/突破后20日入选/p/18 sb/突破后20日对照/p/18 post/突破后20日差值/d/18 recent/2022起20日差值/d/18 rs/2022起突破差值/d/18",
    )
    profile = rows("003", "profile")
    info = {r["universe"]: r for r in rows("005", "attribution")}
    for r in profile:
        x = info[r["universe"]]
        r.update(
            share=x["in_index"] if r["universe"] != "NDX" else "",
            poolshare=x["pool_in_index"] if r["universe"] != "NDX" else "",
        )
    sheet(
        wb,
        "名单依赖",
        "02   入选股与同期沪深 300 的关系",
        "成分占比表示当期属于指数的比例。与原名单重合表示与原策略入选 10 只重合的比例。宽表使用沪深全市场数据源，桥接结果对照相同的成分名单。",
        profile,
        "pool/范围/s/23 weeks/周数/i/10 size/平均合格数/f/15 unique/入选代码数/i/15 poolshare/池内300成分占比/p/19 share/入选300成分占比/p/19 overlap/与原名单重合/p/18 retention/平均周留存率/p/18 atr/入选ATR占比/p/16 raw_atr/池内ATR占比/p/16 rank_overlap/与未限相关前十重合/p/22 relaxed/相关性补位数/i/18",
        1,
    )
    sheet(
        wb,
        "分期与区间",
        "03   主检验与时间稳定性",
        "同一周配对，按 13 和 26 周循环分块 5,000 次，显示 95% 区间。观察数在周初项为周数，突破项为可匹配事件数。",
        summary,
        TAG
        + VALUE
        + RANGE
        + "weeks/观察周数/i/14 matched_weeks/有效周数/i/14 observations/观察数/i/13 win/周差值为正占比/p/18 median/周差中位数/d/16 stress/终止归零差值/d/18",
        4,
    )
    sheet(
        wb,
        "排名敏感性",
        "04   后备名单与波动率对照",
        "前十和前三十按加权评分直接选取，未应用相关性限制。波动率对照以 ATR40 占比划分五组，按入选股所在分组的权重形成基准。",
        [r for r in summary if r["measure"] != "break20"],
        TAG
        + "adv/原规则差值/d/17 r10/直接前十差值/d/18 r30/直接前三十差值/d/20 vol_peer/相同波动组差值/d/22",
        4,
    )
    ab = rows("005", "no_atr")
    for r in ab:
        old = a[r["universe"], r["execution"], r["measure"], r["period"]]
        r.update(main=old["adv"], delta=float(r["adv"]) - float(old["adv"]))
    sheet(
        wb,
        "去掉低波动项",
        "05   补充检验 · 仅删除 ATR 排名分量",
        "研究主结果后追加。原分数权重 10、4、4，删除后为 0、4、4。保留相关性限制，其余规则和同一股票池均不变。",
        ab,
        TAG
        + "main/原规则差值/d/18 adv/删除后差值/d/18 delta/两者变化/d/16 picked/删除后入选/p/18 base/删除后对照/p/18 "
        + RANGE,
        4,
    )

    sheet(
        wb,
        "指数内外拆分",
        "06   依照生效日成分拆解平均差值",
        "对同一组已选股按当周是否为沪深 300 成分拆分。在同一观察期同一成交条件下，两行贡献相加得到总体差值。比较基准保持与主检验一致。",
        rows("006", "by_member"),
        BASE
        + "window/观察窗口/s/18 source/成分归属/s/16 available/观察席位/i/15 share/观察权重/p/15 own/入选涨跌/p/15 base/对照涨跌/p/15 adv/分组差值/d/16 contribution/贡献/d/15 combined/总体差值/d/15 lo/13周下限/p/15 hi/13周上限/p/15",
    )
    sheet(
        wb,
        "美股终止处理",
        "07   纳指 100 并购、清算与最后交易价",
        "主检验采用最后交易价。此处在观察期末前已结算的终止证券改用现金或换股对价，未结算沿用最后价格，不据此改变历史入选名单。",
        rows("006", "us_review"),
        "window/观察窗口/s/20 period/期间/s/15 marked_adv/原差值/d/14 adv/结算差值/d/15 delta_adv/差值变化/d/16 picked/结算入选/p/15 base/结算对照/p/15 settled_picked/入选结算次数/i/19 settled_pool/池内结算次数/i/19 "
        + RANGE,
    )
    sheet(
        wb,
        "观察覆盖",
        "08   入选席位和价格筛查",
        "入选机会为原始候选席位或周内首次突破信号，可用数指通过当地开盘价格条件的观察，突破还须匹配同日其他股票。末日缺价沿用最后观察价。",
        summary,
        TAG
        + "opportunities/入选机会/i/14 available/可用数/i/14 observations/周或配对事件数/i/18 stale/末日无价/i/14 terminated/期内终止/i/14 base_count/池内可用数/i/16 stopped_pool/池内终止数/i/16",
        4,
    )
    sheet(
        wb,
        "按起始年",
        "09   固定期限的年度分组",
        "按周名单生效日所属年份分组，允许持有窗口跨年。表内为各年信号平均涨跌，不能将重叠的 20 或 60 日观察连乘为账户收益。",
        rows("003", "annual"),
        TAG
        + VALUE
        + "observations/观察数/i/14 win/周差值为正占比/p/20 median/周差中位数/d/17",
        4,
    )
    sheet(
        wb,
        "历史周名单",
        "10   独立复现的历史候选名单",
        "周初按当日资格，使用依据日及更早行情。每行按选中先后排列十只股票，历史名单只供复核。",
        rows("003", "picks"),
        "pool/范围/s/24 week/生效日/s/15 asof/依据日/s/15 size/合格数/i/12 selected/入选证券标识/s/79 relaxed/放宽相关性席位/i/20 retained/留存只数/i/13 atr/入选ATR占比/p/17",
    )
    out = root / "selection.xlsx"
    assert not out.exists()
    wb.save(out)
    check = load_workbook(out, read_only=True)
    assert check.sheetnames == wb.sheetnames
    for a, b in zip(wb, check, strict=True):
        for left, right in zip(a.values, b.values, strict=True):
            for x, y in zip(left, right, strict=True):
                assert (
                    x == y
                    or isinstance(x, (float, int))
                    and isclose(x, y, abs_tol=1e-12)
                ), (a.title, x, y)
    check.close()
    print("checked workbook sheets", len(wb.sheetnames))


def publish(root):
    guard(root)
    for k, v in PINS.items():
        assert seal(ROOT / k) == v, k
    build(root)
    shutil.copyfile(CODE / "strategies/cap.py", root / "cap.py")
    shutil.copyfile(ROOT / "003/summary.csv", root / "summary.csv")
    dest = Path("/mnt/data") / ID / root.name
    dest.mkdir(parents=True, exist_ok=False)
    items = {
        str(f.relative_to(ROOT.resolve())): f
        for src in [*(ROOT.resolve() / r for r in PINS), root.resolve()]
        for f in sorted(src.rglob("*"))
        if f.is_file()
        and "tmp" not in f.relative_to(src).parts
        and f.suffix not in (".npy", ".npz")
        and f.name != "publish.log"
    }
    target = dest / "portable_selection.zip"
    with ZipFile(target, "x", ZIP_DEFLATED) as z:
        for k, v in items.items():
            z.write(v, k)
        z.writestr(
            "SHA256SUMS",
            "".join(f"{digest(v)}  {k}\\n" for k, v in items.items()).replace(
                "\\n", chr(10)
            ),
        )
    with ZipFile(target) as z:
        assert z.testzip() is None
        for line in z.read("SHA256SUMS").decode().splitlines():
            sig, f = line.split("  ", 1)
            assert sha256(z.read(f)).hexdigest() == sig
    for name in ("README.md", "selection.xlsx", "cap.py", "summary.csv"):
        with (dest / name).open("xb") as f:
            f.write((root / name).read_bytes())
        assert digest(root / name) == digest(dest / name)
    print(dest, len(items), digest(target))


if __name__ == "__main__":
    publish(Path(sys.argv[1]))
