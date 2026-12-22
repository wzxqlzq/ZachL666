"""Generate reader-facing tables exclusively from sealed per-run ledgers."""

from collections import defaultdict
from datetime import datetime
from functools import lru_cache
from zipfile import ZipFile

from common import BP, args, close, read
from openpyxl import Workbook, load_workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter as col

a = args()
root = a.run
run = root.name
assert len(read(root / "verified.csv")) == 10


@lru_cache(None)
def data(name):
    return read(root / (name + ".csv"))


P = "0.00%;[Red]-0.00%;0.00%"
F = "#,##0.00;[Red]-#,##0.00;0.00"
H = "0.000;[Red]-0.000;0.000"
I = "#,##0"
D = "yyyy-mm-dd"
periods = ["2022+", "full"]
titles = {"2022+": "2022年以来", "full": "全期"}
bands = {
    "all": "全部",
    "a": "低于1.5%",
    "b": "1.5%至不足2%",
    "c": "2%至不足3%",
    "d": "3%及以上",
}
m = {(int(r["bp"]), r["period"]): r for r in data("metrics")}
winners = {(int(r["bp"]), r["period"], int(r["threshold"])): r for r in data("winners")}
rr = {(int(r["bp"]), r["period"], int(r["window"])): r for r in data("rolling_summary")}
vol = {(int(r["bp"]), r["period"], r["band"]): r for r in data("atr_groups")}
weeks = {r["period"]: r for r in data("weekly_summary")}
navy = "123449"
blue = "275D83"
teal = "0C796C"
wb = Workbook()
wb.remove(wb.active)


@lru_cache(None)
def font(c, b=False, n=10):
    return Font(name="Microsoft YaHei", size=n, bold=b, color=c)


@lru_cache(None)
def fill(c):
    return PatternFill("solid", fgColor=c)


@lru_cache(None)
def align(k, wrap=False):
    return Alignment(horizontal=k, vertical="center", wrap_text=wrap)


def section(w, i, title, color=blue):
    w.merge_cells(
        start_row=i, end_row=i, start_column=1, end_column=len(w.column_dimensions)
    )
    c = w.cell(i, 1, "  " + title)
    c.fill = fill(color)
    c.font = font("FFFFFF", True, 14 if i == 1 else 10)
    c.alignment = align("left")
    w.row_dimensions[i].height = 32 if i == 1 else 24


def sheet(name, caption, note, widths, freeze="C5"):
    w = wb.create_sheet(name)
    w.freeze_panes = freeze
    w.sheet_properties.tabColor = teal if len(wb.sheetnames) <= 5 else blue
    w.sheet_view.showGridLines = False
    w.sheet_view.zoomScale = 83
    w.page_setup.orientation = "landscape"
    w.page_setup.paperSize = w.PAPERSIZE_A3
    w.page_setup.fitToWidth = 1
    w.page_setup.fitToHeight = 0
    w.sheet_properties.pageSetUpPr.fitToPage = True
    for i, width in enumerate(widths, 1):
        w.column_dimensions[col(i)].width = width
    section(w, 1, f"CN_SIZE   /   {run}     {caption}", navy)
    section(w, 2, note, teal)
    w.row_dimensions[3].height = 9
    w.print_title_rows = "1:4"
    return w


def line(w, i, values, formats=(), head=False, ref=False):
    if formats:
        assert len(values) == len(formats), (w.title, len(values), len(formats), values)
    bg = blue if head else "D8E8F5" if ref else "F1F6FA" if i % 2 == 0 else "FFFFFF"
    w.row_dimensions[i].height = 29 if head else 21
    for j, v in enumerate(values, 1):
        c = w.cell(i, j, v)
        c.fill = fill(bg)
        c.font = font("FFFFFF" if head else navy, head or (ref and j <= 2))
        c.alignment = align(
            "center"
            if head or isinstance(v, datetime)
            else "left"
            if isinstance(v, str)
            else "right",
            head,
        )
        if formats and formats[j - 1]:
            c.number_format = formats[j - 1]


def head(w, i, labels):
    line(w, i, labels.split(), head=True)


def val(r, keys, d=1):
    return [float(r[k]) / d if r[k] else None for k in keys.split()]


def pc(r, keys):
    return val(r, keys, 100)


def money(r, keys):
    return val(r, keys, 10000)


def when(s):
    return datetime.fromisoformat(s) if s else None


def grid(w, labels, items, fmts):
    head(w, 4, labels)
    assert len(labels.split()) == len(fmts), (w.title, len(labels.split()), len(fmts))
    for i, row in enumerate(items, 5):
        line(w, i, row, fmts)
    w.auto_filter.ref = f"A4:{col(len(fmts))}{w.max_row}"


def each():
    for p in periods:
        for b in BP:
            yield p, b, m[b, p]


def summary(p):
    w = sheet(
        titles[p],
        "沪深300 · R4_long 固定周名单    /    " + titles[p],
        "2017年1月3日至2026年12月16日。2022年起以2021年末实际权益及在手持仓为起点。蓝底为已与原账核对的1%账户。",
        [14, 15, 15, 15, 14, 13, 13, 14, 15, 15, 14, 15],
        "B6",
    )
    blocks = [
        (
            "账户表现   /   本金与期末权益按万元列示，收益包含未平仓损益。",
            "风险 期初权益 期末权益 累计收益 年化收益 夏普 最大回撤 年化波动 平均仓位 平均持股 交易胜率 已平仓",
            [P, F, F, P, P, H, P, P, P, F, P, I],
            lambda b, r: [
                b / 1e4,
                *money(r, "start end"),
                *pc(r, "cumulative annual"),
                *val(r, "sharpe"),
                *pc(r, "dd vol usage"),
                *val(r, "positions"),
                *pc(r, "win"),
                *val(r, "closed"),
            ],
        ),
        (
            "委托执行    /    现金拒单率分母为全部买单。拒单段按首次拒单独立建仓至原海龟退出合并。后三列只统计已结束的拒单段及未结束段数。",
            "风险 买单 成交 现金拒单 拒单率 缩量 缩量率 离池撤单 拒单段 后来买到 仍未买到 未结束",
            [P, I, I, I, P, I, P, I, I, I, I, I],
            lambda b, r: [
                b / 1e4,
                *val(r, "orders fills rejected"),
                *pc(r, "reject_rate"),
                *val(r, "partial"),
                *pc(r, "partial_rate"),
                *val(r, "cancel cash_episodes later missed unresolved"),
            ],
        ),
        (
            "仓位与集中度    /    前一、前三均以每日账户权益为分母。实际入场以信号权益为分母。有效持股数为持仓市值归一化后权重平方和的倒数。",
            "风险 公式中位 实际入场 入场中位 仓位≥95% 首位均值 首位最高 前三均值 有效持股 首位P95 最高持股 资金达成率",
            [P, P, P, P, P, P, P, P, F, P, I, P],
            lambda b, r: [
                b / 1e4,
                *pc(vol[b, p, "all"], "med_target"),
                *pc(r, "entry_weight median_entry over95 top1 max_top1 top3"),
                *val(r, "effective"),
                *pc(r, "p95_top1"),
                *val(r, "max_positions"),
                *pc(r, "filled_value_pct"),
            ],
        ),
        (
            "滚动稳定性    /    每个窗口完全位于所示区间。滚动年化和夏普列为中位数，夏普低位取第10百分位。",
            "风险 252日正收益 504日正收益 756日正收益 252日年化 504日年化 756日年化 252日夏普 504日夏普 756日夏普 756日低位 756日夏普>1",
            [P] + [P] * 6 + [H] * 4 + [P],
            lambda b, r: [
                b / 1e4,
                *[
                    float(rr[b, p, n][k]) / 100
                    for k in ["positive", "median_ann"]
                    for n in [252, 504, 756]
                ],
                *[float(rr[b, p, n]["median_sr"]) for n in [252, 504, 756]],
                *val(rr[b, p, 756], "p10_sr"),
                *pc(rr[b, p, 756], "over1"),
            ],
        ),
        (
            "大涨交易    /    期间买入且样本末已平仓的最高有效收盘涨幅。各档相互包含。贡献以区间期初权益为分母。",
            "风险 30%股数 50%股数 翻倍股数 30%笔数 50%笔数 翻倍笔数 30%贡献 50%贡献 翻倍贡献 净涨50%笔 净翻倍笔",
            [P] + [I] * 6 + [P] * 3 + [I] * 2,
            lambda b, r: [
                b / 1e4,
                *[
                    int(winners[b, p, n][k])
                    for k in ["names", "trades"]
                    for n in [30, 50, 100]
                ],
                *[float(winners[b, p, n]["contrib"]) / 100 for n in [30, 50, 100]],
                *[int(winners[b, p, n]["net_hits"]) for n in [50, 100]],
            ],
        ),
    ]
    for j, (title, labels, fmts, build) in enumerate(blocks):
        start = 4 + 8 * j
        section(w, start, title, navy)
        head(w, start + 1, labels)
        for i, b in enumerate(BP):
            line(w, start + i + 2, build(b, m[b, p]), fmts, ref=b == 100)
    section(
        w,
        44,
        "单笔计划风险仅改变申请股数。实际入场按整手及可用资金执行。公式中位涵盖所有技术突破，实际入场只含成交。详见后续分表。",
        teal,
    )
    w.page_setup.fitToHeight = 1


for p in periods:
    summary(p)
w = sheet(
    "波动与仓位",
    "低波动与 ATR 仓位公式",
    "上表按各周中位数汇总。下表用共同技术突破计算公式目标，再对实际成交样本比较计划与执行。ATR区间边界左闭右开。",
    [17, 14, 18, 13, 14, 14, 14, 14, 14, 14, 14, 14, 14, 14, 14],
    "C12",
)
head(
    w,
    4,
    "区间 周数 沪深300样本 入选样本 300中位ATR 入选中位ATR ATR更低周 300波动 入选波动 波动更低周 突破数 突破中位ATR",
)
for i, p in enumerate(periods, 5):
    r = weeks[p]
    line(
        w,
        i,
        [
            titles[p],
            *val(r, "weeks universe observations"),
            *pc(r, "atr_all atr_pick atr_lower vol_all vol_pick vol_lower"),
            *val(r, "signals"),
            *pc(r, "technical_median_atr"),
        ],
        [None, I, I, I, P, P, P, P, P, P, I, P],
    )
section(
    w,
    8,
    "公式目标仓位 = 单笔风险比例 ÷ (2 × ATR20 / 收盘价)。周末波动为20个有效收盘收益的样本标准差。突破日 ATR 不含信号日。",
    navy,
)
section(
    w,
    9,
    "后七列只考察可撮合买单或实际成交。低于计划10%计入极小成交。目标仓位未截断到100%，可用现金不允许透支。",
    teal,
)
head(
    w,
    11,
    "区间 风险 ATR/价格 技术突破 公式中位 目标≥25% 目标≥50% 可撮合买单 成交 现金拒单率 缩量 成交目标均值 实买均值 实买中位 极小成交率",
)
for i, (p, b, k, r) in enumerate(
    ((p, b, k, vol[b, p, k]) for p, b, _ in each() for k in bands), 12
):
    line(
        w,
        i,
        [
            titles[p],
            b / 1e4,
            bands[k],
            *val(r, "technical"),
            *pc(r, "med_target over25 over50"),
            *val(r, "live fills"),
            *pc(r, "reject"),
            *val(r, "partial"),
            *pc(r, "planned_mean actual_mean actual_med under_pct"),
        ],
        [None, P, None, I, P, P, P, I, I, P, I, P, P, P, P],
        ref=k == "all",
    )
w.auto_filter.ref = "A11:O61"
w = sheet(
    "大涨股投入",
    "大涨股投入与利润贡献    /    金额为万元",
    "每笔实际投入为成交价乘股数，含滑点，不含佣金。累计投入允许资金重复使用。交易净利润已计手续费和已记账权益。各门槛相互包含。",
    [16, 12, 12, 11, 11, 11, 11, 11, 11, 13, 15, 15, 13, 13, 15, 14, 13, 13, 15, 15],
)
grid(
    w,
    "区间 风险 门槛 平仓数 达标笔数 不同股票 缩量 极小成交 净达标 交易达标率 累计投入 平均目标 平均实买 实买中位 投入达成率 平仓净利 贡献 投入回报 未平达标数 未平净损益",
    (
        [
            titles[p],
            b / 1e4,
            n / 100,
            *val(r, "closed trades names partial tiny net_hits"),
            *pc(r, "hit_rate"),
            *money(r, "invested"),
            *pc(r, "plan_weight avg_weight med_weight fraction"),
            *money(r, "pnl"),
            *pc(r, "contrib roc"),
            *val(r, "open_hits"),
            *money(r, "open_pnl"),
        ]
        for p, b, _ in each()
        for n in (30, 50, 100)
        for r in [winners[b, p, n]]
    ),
    [None, P, P] + [I] * 6 + [P, F, P, P, P, P, F, P, P, I, F],
)
w = sheet(
    "拒单去重",
    "资金不足与重复突破",
    "拒单段从首次现金拒单起算。全部段从首次可撮合信号起算，两种分组的起点不同。仅拒周指该股该周有资金拒单且无任何成交。",
    [16, 11] + [13] * 18,
)
grid(
    w,
    "区间 风险 全买单 全拒 拒单率 缩量 缩量率 极小成交 离池撤单 不足一手 全部段 首笔被拒 首拒率 拒单段 已结束 后买到 未买到 未结束 拒单股周 仅拒股周",
    (
        [
            titles[p],
            b / 1e4,
            *val(r, "orders rejected"),
            *pc(r, "reject_rate"),
            *val(r, "partial"),
            *pc(r, "partial_rate"),
            *val(r, "tiny cancel belowlot episodes initial_cash_rejected"),
            *pc(r, "episode_rate"),
            *val(
                r,
                "cash_episodes ended later missed unresolved cash_weeks entire_week_rejected",
            ),
        ]
        for p, b, r in each()
    ),
    [None, P, I, I, P, I, P] + [I] * 5 + [P] + [I] * 7,
)
w = sheet(
    "滚动窗口",
    "按日移动的固定长度窗口",
    "起止日均在对应区间内。正收益与夏普大于1按窗口数量统计，低位是第10百分位。重叠窗口不代表独立试验。",
    [16, 12, 12, 13, 14, 14, 14, 14, 13, 13, 13, 14, 14],
)
grid(
    w,
    "区间 风险 窗口日数 窗口数 正收益比例 夏普>1比例 年化中位 最差年化 夏普中位 夏普低位 最差夏普 回撤中位 最差回撤",
    (
        [
            titles[p],
            b / 1e4,
            n,
            *val(r, "count"),
            *pc(r, "positive over1 median_ann worst_ann"),
            *val(r, "median_sr p10_sr worst_sr"),
            *pc(r, "median_dd worst_dd"),
        ]
        for p, b, _ in each()
        for n in (252, 504, 756)
        for r in [rr[b, p, n]]
    ),
    [None, P, I, I, P, P, P, P, H, H, H, P, P],
)
w = sheet(
    "净值走势",
    "月末权益走势    /    各段起点为1",
    "区间起点归一化，月末采样，2026年12月截至16日。使用连续账户，2022年初保留前期的持仓。",
    [15] + [13] * 5 + [10] * 11,
    "B5",
)
series = defaultdict(dict)
for r in data("daily"):
    series[int(r["bp"])][r["day"][:7]] = float(r["equity"])
labels = [f"{b / 100:.2f}%" for b in BP]
for idx, p in enumerate(periods):
    start = 4 if idx == 0 else 71
    section(w, start, titles[p], navy)
    line(w, start + 1, ["月份", *labels], head=True)
    line(w, start + 2, ["起点", 1.0, 1.0, 1.0, 1.0, 1.0], [None] + [H] * 5)
    months = [d for d in series[100] if p == "full" or d >= "2022"]
    for i, d in enumerate(months, start + 3):
        line(
            w,
            i,
            [d, *[series[b][d] / float(m[b, p]["start"]) for b in BP]],
            [None] + [H] * 5,
        )
    chart = LineChart()
    chart.title = titles[p] + " · 账户净值"
    chart.height = 12
    chart.width = 21
    chart.add_data(
        Reference(w, min_col=2, max_col=6, min_row=start + 1, max_row=i),
        titles_from_data=True,
    )
    chart.set_categories(Reference(w, min_col=1, min_row=start + 2, max_row=i))
    chart.legend.position = "b"
    chart.x_axis.tickLblPos = "low"
    chart.x_axis.tickLblSkip = 12
    chart.y_axis.numFmt = "0.00"
    for l, color in zip(
        chart.series, ["0B7667", "B97923", "3157A3", "AB414D", "814A9E"]
    ):
        l.graphicalProperties.line.solidFill = color
        l.graphicalProperties.line.width = 24500
        l.smooth = False
    w.add_chart(chart, "H" + str(start + 2))
w = sheet(
    "分年表现",
    "自然年账户收益    /    2026年至12月16日",
    "每年按上年最后一个交易日的权益起算。回撤在各自然年内重新计算。金额单位为万元。",
    [13, 13, 16, 16, 15, 15, 15, 15, 15, 15],
)
grid(
    w,
    "风险 年份 期初权益 期末权益 净损益 累计收益 区间年化 年化波动 夏普 最大回撤",
    (
        [
            int(t["bp"]) / 1e4,
            int(t["year"]),
            *money(t, "start end pnl"),
            *pc(t, "cumulative annual vol"),
            *val(t, "sharpe"),
            *pc(t, "dd"),
        ]
        for t in data("annual")
    ),
    [P, I, F, F, F, P, P, P, H, P],
)
w = sheet(
    "收益变动",
    "与1%账户比较    /    收益差拆解",
    "按相同股票和信号日匹配买入且已平仓的交易。后五列均为占各自期初权益的百分点。失去交易为原交易贡献的相反数。",
    [17, 13, 13, 13, 13, 18, 17, 17, 17, 17],
)
grid(
    w,
    "区间 风险 共同交易 新增交易 失去交易 共同交易变化 新增贡献 失去影响 跨期及未平 收益差合计",
    (
        [
            titles[t["period"]],
            int(t["bp"]) / 1e4,
            *val(t, "same added lost resize_pp new_pp lost_pp carry_pp diff_pp"),
        ]
        for t in data("matched")
    ),
    [None, P, I, I, I] + [F] * 5,
)
w = sheet(
    "损益来源",
    "区间收益归因    /    单位为万元",
    "新开已平、期前持仓在区间内的损益及期末新开未平之和为账户净损益。贡献最大的股票按期内新开已平仓交易汇总。",
    [17, 12, 12, 15, 13, 15, 13, 15, 15, 16, 15, 15, 15],
)
grid(
    w,
    "区间 风险 已平仓 新开已平 期前笔数 期前持仓损益 未平笔数 新开未平 净损益 贡献最大股票 该股净赚 该股贡献 前三股贡献",
    (
        [
            titles[p],
            b / 1e4,
            *val(r, "closed"),
            *money(r, "closed_pnl"),
            *val(r, "carry"),
            *money(r, "old_delta"),
            *val(r, "open"),
            *money(r, "open_pnl pnl"),
            r["top_stock"],
            *money(r, "top_pnl"),
            *pc(r, "top_pct top3_pct"),
        ]
        for p, b, r in each()
    ),
    [None, P, I, F, I, F, I, F, F, None, F, P, P],
)
w = sheet(
    "大涨股逐笔",
    "交易明细    /    曾涨30%及以上",
    "金额为万元。按入场日期排序，包括样本末仍持有的股票，未平仓在状态列标明。名称只作显示。信号仓位和实际投入的分母均为信号日权益。",
    [12, 17, 18, 14, 14, 13, 14, 14, 14, 13, 14, 13, 15, 14, 14, 15, 14, 14],
    "D5",
)


def details():
    for r in sorted(
        data("trades"), key=lambda u: (u["entry"], u["symbol"], -int(u["bp"]))
    ):
        if float(r["peak_pct"]) < 30 - 1e-9:
            continue
        yield [
            int(r["bp"]) / 1e4,
            r["symbol"],
            r["name"],
            when(r["entry"]),
            when(r["exit"]),
            "已平仓" if r["exit"] else "未平仓",
            *pc(r, "atr_pct target_pct weight_pct"),
            *val(r, "requested shares"),
            *pc(r, "fill_ratio"),
            *money(r, "invested"),
            *pc(r, "peak_pct net_pct"),
            *money(r, "pnl"),
            when(r["peak_day"]),
            *pc(r, "risk_pct"),
        ]


grid(
    w,
    "单笔风险 股票代码 名称 入场日 卖出日 状态 ATR占比 目标仓位 实际仓位 申请股数 成交股数 成交比例 投入本金 最高涨幅 净收益率 净损益 峰值日 实际风险",
    details(),
    [P, None, None, D, D, None, P, P, P, I, I, P, F, P, P, F, D, P],
)
w = sheet(
    "拒单逐段",
    "同股首次现金不足至海龟独立退出",
    "相同股票在独立持仓期内的后续拒单合并。退出日为空即尚未结束。后来成交必须在该段结束前。独立峰值只用于描述错过机会。",
    [13, 18, 18, 15, 15, 15, 16, 13, 15, 14, 15, 15],
    "D5",
)
grid(
    w,
    "单笔风险 代码 名称 信号日 首次被拒 独立退出 期间再买入 拒单次数 目标仓位 ATR占比 独立峰值 后买仓位",
    (
        [
            int(t["bp"]) / 1e4,
            t["symbol"],
            t["name"],
            when(t["signal"]),
            when(t["entry"]),
            when(t["exit"]),
            when(t["later"]),
            *val(t, "rejects"),
            *pc(t, "target_pct atr_pct peak_pct later_weight"),
        ]
        for t in data("cash_episodes")
    ),
    [P, None, None, D, D, D, D, I, P, P, P, P],
)
w = sheet(
    "口径",
    "固定条件与复核",
    "独立研究 cn_size。固定版本 r4_v1。原始账户、其他选股或退出研究均未改动。",
    [22, 121],
)
head(w, 4, "项目 说明")
for i, items in enumerate(
    [
        (
            "股票池",
            "沪深300 PIT。510周每周10只，使用冻结的R4_long原始名单。只调整计划单笔风险，按原引擎顺序先卖后买，买单按代码顺序执行。",
        ),
        (
            "执行",
            "收盘突破此前55日高点，跌破此前20日低点或触及2 ATR20初始固定止损产生卖单。下一可交易开盘成交，单边佣金与滑点各5个基点。",
        ),
        (
            "单笔风险",
            "按信号日权益乘风险，再除以2 ATR20，股数按交易手数向下取整。成交受现金、公司行动和跳空影响，计划风险不保证最大损失。",
        ),
        (
            "技术突破",
            "周名单内技术上突破的股票日，包括已经持有时的重复突破。比较公式目标的固定样本，和真实委托数量分开。",
        ),
        (
            "波动",
            "选股观察日用截至该日的有效20日真实波幅均值除以最新有效收盘，并列20个日收益的样本标准差。技术突破日的ATR使用信号日前20日。",
        ),
        (
            "集中度",
            "仓位和单股权重按每日权益统计，空仓日为零。持仓集中度HHI按个股占已投资市值的权重平方求和，仅在有持股时统计。有效持股数逐日取其倒数后平均。",
        ),
        (
            "资金不足",
            "现金不足完全拒绝占全部买单的比例，缩量成交占成功买入的比例。极小成交指股数不足申请的10%。资金达成率按可撮合买单的实际金额与申请金额合计之比。",
        ),
        (
            "去重",
            "首次现金拒单按该日开盘独立入场，至原海龟独立退出前合并同股后续现金拒单，按首拒日期归组。全部段从首次可成交或资金不足的委托开始，另按同股同周核对。",
        ),
        (
            "大涨股",
            "按实际入场日归组。以买入成交价为基准计算最高有效收盘涨幅，含入场日、排除退出日，跨除权日调整。不同代码只计一次。未平仓单列。",
        ),
        (
            "净贡献",
            "净收益额计入佣金、滑点与权益分配。贡献按各自区间期初权益计算。持仓期可能重叠，累计投入会重复使用资金，不能视为同时占用的资本。",
        ),
        (
            "收益风险",
            "日简单收益，年化252日，夏普按样本标准差、无风险收益为零。最大回撤在各区间及各窗口从起始权益重新计算。跨年持仓保留。",
        ),
        (
            "核验",
            "1%账表与原始文件字节核对。逐日重建现金、应收、持仓市值及权益，逐笔核验计划股数、实际成交、止损距离、独立交易退出及峰值。",
        ),
        (
            "边界",
            "同一历史样本重复研究，不能作为独立样本外验证。未改变选股与退出规则。原行情及成本模型没有加入额外涨跌停排队、成交量冲击及税费。",
        ),
    ],
    5,
):
    line(w, i, items)
    w.cell(i, 2).alignment = align("left", True)
    w.row_dimensions[i].height = 42
dest = root / f"cn_size_{run}.xlsx"
assert not dest.exists()
wb.save(dest)
with ZipFile(dest) as z:
    assert (
        z.testzip() is None
        and sum(f.startswith("xl/charts/chart") for f in z.namelist()) == 2
    )
book = load_workbook(dest, read_only=True)
for p in periods:
    sheet0 = book[titles[p]]
    for i, b in enumerate(BP, 6):
        for j, k, scale in [
            (4, "cumulative", 100),
            (5, "annual", 100),
            (6, "sharpe", 1),
            (7, "dd", 100),
        ]:
            close(sheet0.cell(i, j).value, float(m[b, p][k]) / scale)
print("Verified workbook", book.sheetnames, flush=True)
book.close()
