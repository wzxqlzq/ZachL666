"""Chinese workbook with account and trade metrics in different panels."""

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, PatternFill, Font
from openpyxl.utils import get_column_letter as L
from openpyxl.chart import LineChart, Reference
from openpyxl.formatting.rule import DataBarRule
from settings import OUT, ROOT, read, specs


def rows(name):
    return read(OUT / (name + ".csv"))


names = {
    "R4_long": "80日相对强度",
    "T4": "T4 由弱转强",
    "L4": "L4 低波动反转",
    "F4": "F4 突破质量",
    "T2": "T2 轻度转强",
    "T8": "T8 加重转强",
    "Tfirst": "T优先 转强优先",
    "T10": "T10 前70近10",
    "T30": "T30 前50近30",
    "TA4": "TA4 同时上涨",
    "TW4": "TW4 多周跑赢",
    "Rpos": "R+ 仅近期跑赢",
    "L2": "L2 低波动反转",
    "L8": "L8 低波动反转",
    "F2": "F2 突破质量",
    "F8": "F8 突破质量",
    "shared": "与原版名单共有",
    "added": "原版名单以外",
    "new_added": "新增且原名单未选",
    "new_shared": "新增且原名单也有",
    "turn": "由弱转强",
    "others": "未出现由弱转强",
    "strong": "其中 · 持续跑赢或持平后跑赢",
    "weak": "其中 · 持续跑输或跑输后持平",
    "fade": "其中 · 前段不弱后段未跑赢",
    "turn_new": "转强 · 原版无同日买入",
    "turn_shared": "转强 · 原版同日买入",
    "added_turn": "转强 · 原名单未选",
    "new": "仅本方案买入",
    "missed": "仅参照买入",
    "random": "随机中位数",
    "original": "原名单",
    "swap": "交换一周",
    "index": "沪深300指数",
    "overall": "最大盈利股",
    "pair": "两个案例股",
    "restart": "空仓起跑",
    "pre": "2017–2021",
    "post": "2022年以来",
    "all": "全期",
    "down": "下跌",
    "up": "上涨",
    "flat": "震荡",
    "fixed_stop": "固定止损",
    "breakdown": "跌破通道",
    "True": "是",
    "False": "否",
    "CLOSED": "已平仓",
    "OPEN": "未平仓",
    "matched": "同股同日买入",
    "removed": "原版买入且被移出名单",
    "other_missing": "其他仅原版买入",
    "carry": "跨年仓位差异",
}
keys = list(specs) + ["random"]
comp = rows("comparison")


def lookup(k, p="post"):
    return next(r for r in comp if r["period"] == p and r["key"] == k)


def order(data):
    seq = list(dict.fromkeys(keys + list(specs) + ["index"]))
    return sorted(
        data,
        key=lambda r: (
            {"post": 0, "all": 1, "pre": 2}.get(r.get("period"), 3),
            r.get("period", ""),
            seq.index(r["key"]),
        ),
    )


navy = "15344D"
teal = "006F69"
slate = "355D77"
gold = "AA5919"
white = "FFFFFF"
bk = Workbook()
bk.remove(bk.active)


def styl(c, bg, fg=navy, bold=False, sz=10, align="center", wrap=False):
    c.font = Font(name="Microsoft YaHei", size=sz, bold=bold, color=fg)
    c.fill = PatternFill("solid", fgColor=bg)
    c.alignment = Alignment(
        horizontal=align,
        vertical="center",
        wrap_text=wrap,
        indent=0 if align == "center" else 1,
    )


def band(ws, i, n, text, bg=navy, fg=white, ht=31, sz=11):
    ws.merge_cells(start_row=i, end_row=i, start_column=1, end_column=n)
    c = ws.cell(i, 1, text)
    styl(c, bg, fg, True, sz, "left", True)
    ws.row_dimensions[i].height = ht


def page(name, title, desc, n):
    ws = bk.create_sheet(name)
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 88
    ws.sheet_properties.tabColor = teal
    ws.page_setup.orientation = "landscape"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    band(ws, 1, n, title, ht=36, sz=14)
    band(ws, 2, n, desc, slate, ht=35, sz=10)
    return ws


fmt = {
    "p": "0.00%;[Red]-0.00%;0.00%",
    "q": "0.0000%;[Red]-0.0000%;0.0000%",
    "s": "0.000;[Red]-0.000;0.000",
    "d": "0.00;[Red]-0.00;0.00",
    "n": "#,##0",
    "m": "#,##0.00;[Red]-#,##0.00;0.00",
    "count": "0.0",
}


def table(ws, start, spec, data, tab=True, color=None):
    cols = [i.split(":") for i in spec.split()]
    for j, (_key, head, _typ, width) in enumerate(cols, 1):
        ws.column_dimensions[L(j)].width = max(
            float(width), ws.column_dimensions[L(j)].width
        )
        styl(ws.cell(start, j, head), teal, white, True, 10, wrap=True)
    ws.row_dimensions[start].height = 31
    for i, row in enumerate(data, start + 1):
        ck = row.get("key", "")
        focus = ck in ("T4", "R4_long")
        bg = {"T4": "E0EBF5", "R4_long": "DBF3EA", "random": "FCEFD8"}.get(
            ck, "F0F5F7" if i % 2 == 0 else white
        )
        for j, (key, _head, typ, _width) in enumerate(cols, 1):
            v = row.get(key, "")
            if v == "" or v is None:
                v = None
            elif typ == "t":
                v = names.get(v, v)
            elif typ in fmt:
                v = float(v) / (100 if typ in ["p", "q"] else 1)
            cell = ws.cell(i, j, v)
            styl(
                cell,
                bg,
                teal if ck == "R4_long" and j < 3 else navy,
                focus and j < 3,
                align="right" if typ in fmt else "center",
            )
            if typ in fmt:
                cell.number_format = fmt[typ]
        ws.row_dimensions[i].height = 21
    if tab:
        ws.auto_filter.ref = f"A{start}:{L(len(cols))}{start + len(data)}"
        ws.freeze_panes = "C" + str(start + 1)
        ws.print_title_rows = "1:" + str(start)
    if color:
        for col in color:
            ws.conditional_formatting.add(
                f"{col}{start + 1}:{col}{start + len(data)}",
                DataBarRule(
                    start_type="num", start_value=0, end_type="max", color="8ACCC0"
                ),
            )


def sheet(name, title, desc, spec, data, color=None):
    ws = page(name, title, desc, len(spec.split()))
    table(ws, 4, spec, data, color=color)
    return ws


account = "key:方案:t:22 "
kp = account + "period:区间:t:16 "
perf = "ret:累计收益:p:14 annual:年化收益:p:14 sharpe:夏普:s:13 dd:最大回撤:p:14 "
th = "peak30pct:曾涨30%:p:13 peak50pct:曾涨50%:p:13 peak100pct:曾翻倍:p:13 "
net = "net30pct:净赚30%:p:13 net50pct:净赚50%:p:13 net100pct:净翻倍:p:13 "
primary = ["R4_long", "T4", "L4", "F4", "random"]
turns = ["R4_long", "T2", "T4", "T8", "Tfirst", "T10", "T30", "TA4", "TW4", "Rpos"]
ws = page(
    "结论",
    "沪深300   /   三种选股思路与 80 日相对强度     ·     2022.01.04 – 2026.12.16",
    "海龟规则与每周10个候选名额固定。按实际买入日期选择已平仓交易，曾涨幅度按持仓复权最高收盘价计算。账户收益计入未平仓市值。随机行按100个账户逐项取中位数。",
    9,
)
table(
    ws,
    4,
    account + "closed:已平仓:n:12 " + th + perf,
    [lookup(k) for k in primary],
    False,
)
band(ws, 11, 9, "相对强度由弱转强   /   权重、窗口与只看近期跑赢指数的对照", teal)
table(
    ws,
    12,
    account + "closed:已平仓:n:12 " + th + perf,
    [lookup(k) for k in turns],
    False,
)
ws.freeze_panes = "B5"
summary = rows("selection")
gated = [r for r in summary if r["passed"] == "True"]
band(
    ws,
    23,
    9,
    f"共测试15个新版本，通过全部稳定性条件的方案有 {len(gated)} 个。全期和2022年以来夏普均须大于1，两个区间的滚动756日夏普达标率均须至少80%，且全期最大回撤幅度不超过25%。",
    gold,
    ht=44,
)
band(
    ws,
    24,
    9,
    "T2、T4、T8分别优先2、4、8个名次分，T优先将转强股排在最前。T10和T30改变比较窗口，TA4要求股票近20日上涨，TW4要求近4个5日段至少3段跑赢。R+只要求近20日跑赢。",
    slate,
    ht=44,
)
band(
    ws,
    25,
    9,
    "账户从2017年连续回测至样本末。2022年以来共1,200个交易日。多个版本使用同一历史样本，按月观察的窗口彼此重叠。请结合单股剔除、年份剔除和同本金复核解读结果。",
    navy,
    ht=44,
)
band(
    ws,
    26,
    9,
    "「转强交易」对照入选、实际成交、平仓与新增交易的差别。「剔股后命中率」额外列出全期移除特变电工和中国海油两只案例股、重新选股后的表现。",
    teal,
    ht=44,
)
sheet(
    "区间收益",
    "01   /   每个版本的连续账户",
    "金额为区间净损益，单位为人民币元。起始资金1,000万元，后段继承2021年末权益和持仓。胜过随机为夏普严格超过的随机路径数。",
    kp
    + perf
    + "vol:年化波动:p:14 avg_usage:平均仓位:p:14 amount:账户净损益:m:20 balance:期末权益:m:20 wins:胜过随机:n:14",
    order(comp),
)
sheet(
    "持仓与落袋",
    "02   /   持仓最高涨幅与最终交易净收益",
    "两组比例均以当期买入且在样本末已平仓的笔数为分母。按收盘价判断曾经达到，退出净收益含成交成本与分红。",
    kp
    + "closed:已平仓:n:11 open:未平仓:n:11 "
    + th
    + net
    + "peak30:曾涨30%笔数:n:15 peak50:曾涨50%笔数:n:15 peak100:曾翻倍笔数:n:14 net30:净赚30%笔数:n:14 net50:净赚50%笔数:n:14 net100:净翻倍笔数:n:14 win:盈利比例:p:13 mean_net:平均净收益:p:14 median_net:中位净收益:p:14",
    order(comp),
)
sheet(
    "仓位敏感性",
    "03   /   只统计买入金额至少占前收权益1%的已平仓交易",
    "不改变账户。后三列按买入金额加权，分母为全部已平仓交易的买入金额，含小于1%的交易。",
    kp
    + "closed:全部平仓:n:13 big:至少1%笔数:n:14 big30:曾涨30%:p:13 big50:曾涨50%:p:13 big100:曾翻倍:p:13 money30:加权曾涨30%:p:16 money50:加权曾涨50%:p:16 money100:加权曾翻倍:p:16",
    [q for q in order(comp) if q["key"] != "random"],
)
sheet(
    "稳定性判断",
    "04   /   夏普达标、前期选择与名单重合度",
    "前期为2017–2021年。新版本优先保留前期最大回撤不超过25%者，再按前期滚动达标率、夏普、代码排序。名单变化仅指后段相对原版的变化。",
    account
    + "passed:全部达标:t:12 full:全期夏普:s:12 post:后段夏普:s:12 full_dd:全期回撤:p:13 hits_full:全期达标/83:n:14 hits_post:后段达标/23:n:14 beats:后段胜原版/23:n:16 priority:仅前期排名:n:13 pre:前期夏普:s:13 pre_rate:前期达标率:p:15 pre_dd:前期回撤:p:14 weeks:有变化周数:n:13 mean_change:周均替换名额:d:16",
    summary,
)
stats = (
    "entries:买入:n:12 closed:已平仓:n:11 "
    + th
    + "win:胜率:p:13 mean_net:平均净收益:p:14 median_net:中位净收益:p:14 mean_weight:平均初始占比:p:15 pnl:平仓损益（元）:m:20 "
)
sheet(
    "转强分组",
    "05   /   入场信号周的相对强度分组",
    "由弱转强要求前60日跑输、近20日跑赢沪深300。其余三类合计为未出现由弱转强。最后三行分别观察同日成交和当周名单，分组会重叠。",
    kp + "state:相对表现:t:32 " + stats,
    order(rows("turn_groups")),
)
sheet(
    "转强交易",
    "从周名单到最后平仓   /   统一按前60日与近20日识别由弱转强",
    "周均转强股指每周10个名额中满足条件的数量。转强交易和新增交易均只看已平仓。新增指80日原版在同一天没有买入同一股票。",
    kp
    + "avg_turn:周均转强股:d:14 filled:买入:n:10 closed:平仓:n:10 turn_closed:转强平仓:n:13 turn_rate:转强占比:p:13 hit30:曾涨30%:n:12 hit50:曾涨50%:n:12 hit100:曾翻倍:n:12 new:新增转强平仓:n:16 new30:新增曾涨30%:n:16 new50:新增曾涨50%:n:16 new100:新增曾翻倍:n:14",
    order(rows("turn_fills")),
)
sheet(
    "入场与止损",
    "选股质量与实际交易   /   资金限制和早期止损",
    "历史站稳率为候选股过去突破后第10日站稳比例的平滑值。早期止损统计持有不超过10个交易日且以固定止损退出的交易。拒单数含重复信号。",
    kp
    + "avg_quality:历史站稳率:p:15 lowturn_slots:低波动反转名额:n:18 slots:总名额:n:12 filled:买入:n:12 limited:缩量成交:n:13 rejected:资金拒单:n:13 closed:已平仓:n:13 early:早期止损:n:13 earlyrate:早期止损率:p:16 stoprate:全部固定止损率:p:18",
    order(rows("turn_fills")),
)
sheet(
    "配对买入",
    "06   /   2022年以来，按股票与实际买入日期匹配",
    "共同买入取本方案数据。仅参照买入取参照账户数据。成交日变化也会形成不匹配。T4 额外与只要求近期跑赢的 R+ 比较。",
    account + "reference:参照方案:t:21 side:配对分组:t:19 " + stats,
    rows("paired"),
)
sheet(
    "收益差分解",
    "07   /   2022年以来相对80日版的净收益差",
    "按股票和入场日期配对，净损益各除以自身2021年末权益再相减。六项相加还原总收益差，含未平仓。数量与贡献会受资金占用影响。",
    account
    + "kind:交易分组:t:26 n:交易数:n:15 points:差值贡献（百分点）:d:21 gap:总差距（百分点）:d:21",
    rows("return_bridge"),
)
sheet(
    "交易差异",
    "08   /   2022年以来每笔交易的账户贡献差",
    "原版为80日相对强度。初始仓位为买入金额占前收盘权益的比例。未平仓收益取期末估值。",
    account
    + "kind:交易分组:t:25 symbol:代码:x:17 entry:买入日:x:16 base_weight:原版仓位:q:15 actual_weight:方案仓位:q:15 base_ret:原版单笔收益:p:17 actual_ret:方案单笔收益:p:17 delta:贡献差（百分点）:d:19",
    sorted(
        rows("trade_differences"),
        key=lambda q: (keys.index(q["key"]), -abs(float(q["delta"]))),
    ),
)
sheet(
    "资金贡献",
    "09   /   原版周名单内外的资金占用与净损益",
    "以入场信号周的名单归属标记交易。贡献按期间每日净损益合计除以期初账户权益，包含跨期仓位。平均仓位含空仓日。",
    kp
    + "role:名单归属:t:20 fills:买入笔数:n:13 limited:部分成交:n:13 rejected:现金不足拒单:n:15 weight:平均仓位:p:14 max_weight:最高仓位:p:14 amount:净损益（元）:m:20 points:贡献百分点:d:15 start:期初权益（元）:m:21",
    order([r for r in rows("contribution") if r["period"] in ["post", "all", "pre"]]),
)
sheet(
    "分年对比",
    "10  /  年度表现",
    "2026年不完整。每年按上一年最后一个交易日的权益起算，包含持仓浮动盈亏。",
    kp + perf + "vol:年化波动:p:13 avg_usage:平均仓位:p:13 amount:净损益（元）:m:20",
    order(rows("annual")),
)
sheet(
    "市场环境",
    "11  /  按前一收盘时的指数走势分组",
    "沪深300近60日上涨超过5%为上涨，跌超5%为下跌，其余为震荡。每组仅复合对应交易日的收益。",
    kp
    + "state:环境:t:13 n:天数:n:10 linked:分组收益:p:15 sharpe:条件夏普:s:14 vol:年化波动:p:14 avg_usage:平均仓位:p:14",
    order([r for r in rows("conditions") if r["method"] == "market"]),
)
sheet(
    "滚动稳定性",
    "12  /  滚动夏普",
    "每月最后交易日及样本末日观察。窗口从区间内开始，存在重叠。随机行先在每个时点取夏普中位数，再统计达标次数。",
    kp
    + "n:交易日数:n:13 count:窗口数:n:11 hits:超过1次数:n:13 rate:达标率:p:14 minimum:最低:s:12 median:中位数:s:12 maximum:最高:s:12 latest:最后值:s:12",
    order(rows("rolling")),
)
for title, length, per in [("后段三年夏普", 756, "post"), ("全期三年夏普", 756, "all")]:
    ts = [
        dict(r, target=1)
        for r in rows("windows")
        if r["period"] == per and r["n"] == str(length)
    ]
    sc = sheet(
        title,
        title + "  /  窗口明细",
        "每个值由连续756个交易日计算。灰色虚线为夏普1.0。",
        "first:起点:x:16 end:终点:x:16 R4_long:80日原版:s:15 T4:T4转强:s:13 L4:L4反转:s:13 F4:F4突破:s:13 target:目标:s:12",
        ts,
    )
    g = LineChart()
    g.width = 19
    g.height = 11
    g.title = "滚动三年夏普"
    g.legend.position = "b"
    g.add_data(
        Reference(sc, min_col=3, max_col=7, min_row=4, max_row=len(ts) + 4),
        titles_from_data=True,
    )
    g.set_categories(Reference(sc, min_col=2, min_row=5, max_row=len(ts) + 4))
    g.x_axis.tickLblSkip = 4 if per == "post" else 12
    g.x_axis.tickLblPos = "low"
    g.y_axis.numFmt = "0.00"
    for i, (s, col) in enumerate(
        zip(g.series, ["007A70", "285185", "C28725", "A04456", "737D82"], strict=True)
    ):
        s.graphicalProperties.line.solidFill = col
        s.graphicalProperties.line.width = 25500 if i == 0 else 18000
        if i == 4:
            s.graphicalProperties.line.prstDash = "dash"
    sc.add_chart(g, "I4")
sheet(
    "同本金复核",
    "13  /  2022年首日全部从空仓起跑",
    "仅用于检查跨年持仓影响。各组从1,000万元重新起跑，沿用相同253周名单，仍用原海龟与费用。",
    account
    + perf
    + "vol:年化波动:p:13 amount:净损益（元）:m:19 hits:三年达标数:n:13 n:窗口数:n:12 minimum:最低三年夏普:s:16",
    rows("restart"),
)
sheet(
    "压力测试",
    "14  /  单股、两只案例股或年份剔除",
    "按后段买入的合计净损益选出最大盈利股。另同时去掉特变电工和中国海油，均全期重选回放。末列独立删除原路径的2024年日收益。仅做事后压力检验。",
    kp
    + "test:选取范围:t:16 symbol:剔除个股:x:30 ret:剔股收益:p:14 sharpe:剔股夏普:s:13 dd:剔股回撤:p:14 wins:三年达标数:n:13 n:窗口数:n:12 no2024:单独剔除2024夏普:s:21",
    order(
        [
            dict(q, no2024=lookup(q["key"], q["period"])["no2024"])
            for q in rows("stress")
        ]
    ),
)
sheet(
    "逐年剔除",
    "15   /   删除单一年度的日收益",
    "剔除仅用于计算敏感度，保留其余各年的实际交易路径。",
    kp + "year:删除年度:x:17 ret:剩余累计收益:p:20 sharpe:剩余日收益夏普:s:20",
    order([q for q in rows("omit_year") if q["key"] in specs and q["period"] != "pre"]),
)
sheet(
    "夏普不确定性",
    "16   /   单账户夏普与配对夏普差",
    "循环抽取连续20或60个交易日的日收益块，共10,000次。差值按左边方案减右边参照计算，未做多次检验校正。",
    "period:区间:t:16 metric:方案或差值:x:26 block:块长:n:13 value:估计值:s:14 lo:2.5%分位:s:14 median:中位数:s:14 hi:97.5%分位:s:15 n:抽样次数:n:14",
    sorted(
        rows("bootstrap"), key=lambda q: (q["period"] != "post", q["block"] != "60")
    ),
)
sheet(
    "命中率差异",
    "17   /   2022年以来持仓涨幅命中率相对原版的变化",
    "单位为百分点。以买入月归组，同步重抽连续3个自然月，合计10,000次。翻倍笔数很少，区间仅反映现有样本。",
    account
    + "threshold:涨幅阈值（%）:n:17 delta:命中率差:d:15 lo:2.5%分位:d:16 mid:中位数:d:15 hi:97.5%分位:d:16",
    order(rows("hit_delta")),
)
sheet(
    "逐笔交易",
    "18   /   每笔买入与选股时的相对收益",
    "相对收益为各段股票价格与指数之比的涨跌幅。初始权重为成交额除以前收权益，未平仓净收益为期末估值。",
    account
    + "symbol:代码:x:16 week:信号周:x:16 entry:买入:x:16 exit:卖出:x:16 status:状态:t:12 weight:初始权重:q:14 peak_pct:最高涨幅:p:14 net_pct:净收益:p:14 pnl:净损益（元）:m:19 peak_date:最高涨幅日:x:16 day30:首达30%:x:16 day50:首达50%:x:16 day100:首次翻倍:x:16 prior60pct:前60日相对:p:16 recent20pct:近20日相对:p:16 qualified:由弱转强:t:14 stock20pct:近20日涨幅:p:16 wins20:跑赢段数:n:14 n_break:历史突破次数:n:15 held:站稳次数:n:14 role:名单归属:t:19 reason:退出原因:t:15 limited:部分成交:t:13",
    sorted(
        rows("signal_details"),
        key=lambda r: (
            r["entry"] < "2022",
            keys.index(r["key"]),
            -float(r["peak_pct"]),
        ),
    ),
)
sheet(
    "剔股后命中率",
    "19   /   2022年以来的交易与账户压力检查",
    "最大盈利股按后段买入的累计损益选取。两只案例股为中国海油和特变电工。两种剔除分别从2017年重新选股和回放。空仓起跑保留所有股票。",
    account
    + "test:检查方式:t:18 closed:平仓:n:12 "
    + th
    + "peak30:曾涨30%笔数:n:16 peak50:曾涨50%笔数:n:16 peak100:翻倍笔数:n:14 ret:累计净收益:p:16 sharpe:夏普:s:14 dd:最大回撤:p:16",
    rows("stress_hits"),
)
dst = ROOT / "CSI300_Turn.xlsx"
bk.save(dst)
check = load_workbook(dst)
assert check["结论"]["B5"].value == 119
assert abs(check["结论"]["H5"].value - 1.113159337) < 1.0e-8
assert all(len(check[s]._charts) == 1 for s in ["后段三年夏普", "全期三年夏普"])
assert not any(c.data_type == "e" for sht in check for line in sht for c in line)
for col, f in zip(
    "BCDEFGHI",
    ["closed", "peak30pct", "peak50pct", "peak100pct", "ret", "annual", "sharpe", "dd"],
    strict=True,
):
    for i, key in enumerate(primary, 5):
        assert (
            abs(
                check["结论"][col + str(i)].value
                - float(lookup(key)[f]) / (1 if f in ["closed", "sharpe"] else 100)
            )
            < 1.0e-8
        )
print("Workbook verified", len(check.sheetnames), dst.stat().st_size)
