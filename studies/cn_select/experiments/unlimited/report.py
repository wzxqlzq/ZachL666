"""Chinese workbook with account and trade metrics in different panels."""

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, PatternFill, Font
from openpyxl.utils import get_column_letter as L
from openpyxl.formatting.rule import DataBarRule
from settings import OUT, ROOT, read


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


names.update(
    {
        "finite": "原资金",
        "unlimited": "无限资金",
        "full": "全期",
        "2022+": "2022年以来",
        "2017-21": "2017–2021",
        "partial": "原账户缩量",
        "refused": "原账户拒单",
        "later": "其中 · 后来买入",
        "never": "其中 · 始终未买",
        "shift": "其他日期差异",
        "finite_only": "只在原账户买入",
        "matched": "两组同日成交",
        "multi": "转强且多周跑赢",
        "not_multi": "其他（多周口径）",
        "others": "未由弱转强",
        "added": "仅本策略同日买入",
        "removed": "仅原版同日买入",
        "shared": "同股同日买入",
        "mean_net_pct": "单笔平均净收益",
        "peak30": "曾涨30%",
        "peak50": "曾涨50%",
        "peak100": "曾翻倍",
    }
)
idata = rows("summary")


def find(k, f, p="2022+"):
    return next(
        q for q in idata if q["key"] == k and q["fund"] == f and q["period"] == p
    )


key = "key:选股方案:t:22 "
fund = "fund:资金条件:t:14 "
kf = key + fund
period = "period:区间:t:16 "
cnt = "closed:平仓笔数:n:13 open:未平仓:n:12 "
peak = "peak30_pct:曾涨30%:p:13 peak50_pct:曾涨50%:p:13 peak100_pct:曾翻倍:p:13 "
net = "net30_pct:净赚30%:p:13 net50_pct:净赚50%:p:13 net100_pct:净翻倍:p:13 "
totals = "peak30:曾涨30%笔数:n:14 peak50:曾涨50%笔数:n:14 peak100:曾翻倍笔数:n:13 "
profit = "mean_net_pct:单笔均值:p:13 win_pct:胜率:p:13 "
nav = "ret:累计收益:p:14 sharpe:夏普:s:13 dd:最大回撤:p:14 "
usage = "avg_usage:平均市值/权益:p:16 max_usage:最高市值/权益:p:16 debt_days:负现金天数:n:14 "
ws = page(
    "研究结论",
    "沪深300   /   选股与现金约束     ·     2022.01.04 – 2026.12.16",
    "每周固定10只候选股。原资金组考察账户结果，无限资金组考察全部可执行突破。随机行对同一批100条路径逐列取中位数。",
    10,
)
focus = ["R4_long", "TW4", "T4", "T8", "F8", "random"]
band(
    ws,
    4,
    10,
    "01    原资金    /    80日原版与 TW4 的后段夏普超过 1，两者均未通过全期稳定性检验。",
    teal,
)
table(
    ws,
    5,
    key
    + "closed:已平仓:count:13 "
    + peak
    + "mean_net_pct:单笔均值:p:14 "
    + nav
    + "win_pct:胜率:p:13 ",
    [find(k, "finite") for k in focus],
    False,
)
band(
    ws,
    13,
    10,
    "02    无限资金    /    先看涨幅和单笔净收益。允许零息负现金，账户杠杆随市场变化，收益不宜直接与原账户比较。",
    gold,
)
table(
    ws,
    14,
    key
    + "closed:已平仓:count:13 "
    + peak
    + profit
    + "avg_usage:平均市值/权益:p:16 sharpe:夏普:s:13 dd:最大回撤:p:14 ",
    [find(k, "unlimited") for k in focus],
    False,
)
for i, txt in enumerate(
    [
        "80日原版有123笔因资金不足未能当天买入的已结束交易。其中27笔后来买到，96笔始终没买到。后者7笔曾涨30%，3笔曾涨50%，没有翻倍，单笔净收益均值为0.12%。",
        "T8 提高转强股优先级。允许足额成交后，它比原版多3笔曾涨50%的交易。两组同时剔除000792的交易后，T8单笔均值降至2.69%，原版为2.79%。",
        "曾涨按成交后至卖出前的复权最高收盘价计算。净赚按平仓净收益计算，计入交易成本及公司行动。账户收益计入期末持仓市值。两个口径分别查看「交易质量」和「账户表现」。",
        "原账户和诊断账户均从2017年连续回放。无限资金只取消现金上限，保留净权益风险预算。后段统计按买入日期分组，未平仓不参加概率计算。",
    ]
):
    band(ws, 22 + i, 10, txt, "E5F1F3" if i % 2 == 0 else "F1F5F8", navy, 38, 10)
ws.freeze_panes = "B5"
sheet(
    "交易质量",
    "01   /   按买入日统计已平仓交易",
    "每笔等权。曾涨指持仓期复权最高收盘涨幅，净赚指海龟退出后净收益。随机组各列分别取100条路径中位数，笔数可为半数。",
    kf
    + period
    + "closed:已平仓:count:13 open:未平仓:count:13 "
    + peak
    + profit
    + net
    + totals.replace(":n:", ":count:")
    + "net30:净赚30%笔数:count:14 net50:净赚50%笔数:count:14 net100:净翻倍笔数:count:14 median_net_pct:单笔中位数:p:14",
    idata,
)
sheet(
    "账户表现",
    "02   /   连续账户与杠杆",
    "2017年初本金1,000万元。无限资金允许负现金，不计融资利息和强平，权益已扣除欠款。随机原资金组按冻结净值计算，市值及负现金字段留空。",
    kf
    + period
    + nav
    + "annual:年化收益:p:14 "
    + usage.replace(":n:", ":count:")
    + "opening:区间期初权益:m:20 balance:期末权益:m:20",
    idata,
)
sheet(
    "稳定性",
    "03   /   旧有稳定性标准",
    "全期和2022年以来的夏普均须大于1，月末滚动756日夏普大于1的比例均须至少80%，全期最大回撤幅度不超过25%。全期83个窗口，后段23个。",
    kf
    + "full:全期夏普:s:14 post:后段夏普:s:14 full_rate:全期达标率:p:15 post_rate:后段达标率:p:15 full_dd:全期回撤:p:15 post_dd:后段回撤:p:15 passed:全部通过:t:14",
    rows("selection_gates"),
)
sheet(
    "资金拒单",
    "04   /   2022年以来可执行买单",
    "剔除取消或过期的委托。持仓期间不会再次开仓，因此原账户重复拒单数不能直接用作错失交易数。",
    kf
    + "attempts:买单数:n:15 full:足额成交:n:15 limited:部分成交:n:15 reject:资金拒单:n:15 entries:买入合计:n:15",
    rows("order_stats"),
)
matched = [
    dict(q, group="原账户足额" if q["group"] == "full" else q["group"])
    for q in rows("funding_matches")
    if q["group"] != "shift"
]
group = "group:分组:t:23 "
sheet(
    "拒单后续",
    "05   /   同一策略逐笔匹配   ·   2022年以来",
    "按股票与买入日匹配。两组同日成交含足额及缩量。原账户拒单按诊断账户持有期间是否补买再拆分。除「只在原账户买入」外，各行按无限资金成交统计。分项有重叠。",
    key + group + cnt + totals + profit + peak + net,
    matched,
)
sheet(
    "与原版差异",
    "06   /   相同资金条件下，同股同日与不同日交易",
    "与同资金条件的80日原版逐笔对照，按股票代码和买入日配对。换日成交也会被列入各自独有交易。仅显示2022年以来开仓。",
    kf + group + cnt + totals + profit + peak + net,
    [q for q in rows("differences") if q["key"] != "R4_long"],
)
sheet(
    "转强分组",
    "07   /   按周名单形成时的信息区分转强特征",
    "转强要求前60交易日跑输、近20日跑赢沪深300。多周跑赢还要求最近4个五日区间至少3段跑赢。前两行与后两行为不同划分。",
    kf + group + cnt + totals + profit + peak,
    rows("turn_groups"),
)
sheet(
    "剔除个股",
    "08   /   逐股剔除后，对新方案最不利的情形",
    "2022年以来，分别从两组平仓样本删除同一股票的全部交易，再计算单笔平均净收益差。只检验个股影响，不重选、不改交易。所有差值单位为百分点。",
    kf
    + "symbol:剔除代码:x:17 obs:原均值差:s:14 selector:剔除后本方案:p:16 reference:剔除后原版:p:16 remaining:剔除后均值差:s:17 count:股票总数:n:13 positive:剔除后领先次数:n:16",
    rows("exclude_summary"),
)
sheet(
    "差值区间",
    "09   /   2022年以来与80日原版的配对差值，单位为百分点",
    "同资金条件，按买入月以连续3个月为块，配对循环重抽10,000次，列示中间95%范围。结果用于描述历史样本，未校正多重比较。",
    kf + "metric:指标:t:20 diff:实际差值:s:16 low:下界:s:16 high:上界:s:16",
    rows("intervals"),
)
sheet(
    "与随机比较",
    "10   /   2022年以来超过多少条随机路径",
    "每列的值介于0与100之间。例如均值列的83表示该方案的单笔平仓净收益均值高于同等资金条件下的83条固定随机路径。",
    kf
    + "mean_net_pct:单笔均值:n:15 win_pct:胜率:n:15 peak30_pct:曾涨30%:n:14 peak50_pct:曾涨50%:n:14 peak100_pct:曾翻倍:n:14 net30_pct:净赚30%:n:14 net50_pct:净赚50%:n:14 net100_pct:净翻倍:n:14 ret:账户收益:n:14 sharpe:夏普:n:14",
    rows("versus_random"),
)
sheet(
    "逐年账户",
    "11   /   分年净值表现",
    "2026年截至12月16日，收益为年内累计。回撤按当年期初权益重新计算。",
    kf
    + "year:年度:x:13 "
    + nav
    + "avg_usage:平均市值/权益:p:16 debt_days:负现金天数:n:14",
    rows("annual"),
)
sheet(
    "市场环境",
    "12   /   2022年以来按前收盘信息分组",
    "沪深300过去60日涨幅超过5%为上涨，跌幅超过5%为下跌，其余为震荡。仅复合该状态下交易日的收益。",
    kf
    + "state:市场:t:13 days:交易日:n:13 linked:状态累计收益:p:16 sharpe:夏普:s:14 avg_usage:平均市值/权益:p:16",
    rows("states"),
)
details = [
    dict(q, bucket="原账户足额" if q["bucket"] == "full" else q["bucket"])
    for q in rows("matched_trades")
    if q["entry"] >= "2022" and q["key"] in focus
]
details.sort(key=lambda r: (focus.index(r["key"]), r["fund"], r["entry"], r["symbol"]))
sheet(
    "重点逐笔",
    "13   /   重点策略的2022年以来全部成交",
    "依代码与买入日匹配两组。原版同日指在同一资金条件下与80日原版同股同日买入。未平仓行显示截至期末的浮动收益。复现包保留全部16套方案明细。",
    kf
    + "symbol:代码:x:16 entry:买入:x:15 exit:退出:x:15 status:状态:t:13 peak_pct:最高收盘涨幅:p:16 net_pct:净收益:q:15 bucket:与另一组对照:t:20 later:原账户补买日:x:17 common:原版同日:t:13 turn20:转强标记:n:13 multi:多周确认:n:13 signal:信号日:x:15 week:名单生效:x:15 day30:首达30%:x:15 day50:首达50%:x:15 day100:首次翻倍:x:15 reason:退出原因:t:15",
    details,
)
file = ROOT / "CSI300_selection.xlsx"
bk.save(file)
ck = load_workbook(file, read_only=True, data_only=True)
assert (
    len(ck.sheetnames) == 14
    and ck["交易质量"].max_row == 106
    and ck["重点逐笔"].max_row == 4 + len(details)
)
assert ck.worksheets[0]["B6"].value == 119 and ck.worksheets[0]["B15"].value == 215
print("Verified workbook", len(ck.sheetnames), len(details))
ck.close()
