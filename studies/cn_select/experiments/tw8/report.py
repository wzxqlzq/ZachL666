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
    "TW4": "TW4 多周确认",
    "TW8": "TW8 多周确认",
    "T8": "T8 转强",
    "random": "随机中位数",
    "finite": "原资金",
    "unlimited": "无限资金",
    "full": "全期",
    "2022+": "2022年以来",
    "2017-21": "2017–2021",
    "new": "TW8新增",
    "lost": "TW8失去",
    "common": "共同交易",
    "same": "两组同日成交",
    "never": "退出前未买入",
    "later": "原账户后来买入",
    "funded_only": "仅原账户当日买入",
    "other": "其他时间差异",
    "selected": "对方当周也入选",
    "not_selected": "对方当周未入选",
    "confirmed": "转强且多周跑赢",
    "turn_only": "转强但未确认",
    "others": "未转强",
    "True": "是",
    "False": "否",
    "peak30_pct": "曾涨30%",
    "peak50_pct": "曾涨50%",
    "peak100_pct": "曾翻倍",
    "low_pct": "未达10%",
    "loss_pct": "亏损率",
    "low_loss_pct": "未达10%且亏损",
    "mean_net_pct": "单笔均值",
    "sharpe": "原资金夏普",
    "fixed_stop": "固定止损",
    "breakdown": "跌破通道",
    "OPEN": "未平仓",
    "CLOSED": "已平仓",
    "down": "下跌",
    "flat": "震荡",
    "up": "上涨",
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
        focus = ck in ("TW8", "R4_long")
        bg = {"TW8": "E0EBF5", "R4_long": "DBF3EA", "random": "FCEFD8"}.get(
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


order = ["R4_long", "T8", "TW4", "TW8", "random"]
funds = ["finite", "unlimited"]
periods = ["2022+", "full", "2017-21"]
data = rows("summary")


def point(k, f, p):
    return next(
        q for q in data if q["key"] == k and q["fund"] == f and q["period"] == p
    )


key = "key:策略:t:20 "
fund = "fund:资金:t:15 "
period = "period:买入区间:t:16 "
ref = "ref:对照:t:20 "
kfp = key + fund + period
group = "group:分组:t:22 "
n = "closed:平仓数:n:12 open:未平仓:n:12 "
peak = "peak30_pct:曾涨30%:p:13 peak50_pct:曾涨50%:p:13 peak100_pct:曾翻倍:p:13 "
counts = "peak30:曾涨30%笔数:n:14 peak50:曾涨50%笔数:n:14 peak100:曾翻倍笔数:n:14 "
net = "net30_pct:净赚30%:p:13 net50_pct:净赚50%:p:13 net100_pct:净翻倍:p:13 "
netn = "net30:净赚30%笔数:n:14 net50:净赚50%笔数:n:14 net100:净翻倍笔数:n:14 "
quality = "mean_net_pct:单笔均值:p:13 loss_pct:亏损率:p:13 low_pct:未达10%:p:13 low_loss_pct:未达且亏损:p:14 "
pnl = "pnl:平仓净损益（元）:m:21 losses:亏损合计（元）:m:20 "
acc = "ret:累计收益:p:14 sharpe:夏普:s:13 dd:最大回撤:p:14 "
usage = "avg_usage:平均市值/权益:p:17 max_usage:最高市值/权益:p:17 debt_days:负现金天数:n:14 "
rank = "prior60:前60日相对:p:15 recent20:近20日相对:p:15 wins20:跑赢段数:n:13 multi:符合TW8:n:13 "
omit = "omit:剔除代码:x:29 "
ws = page(
    "研究结论",
    "沪深300   /   TW8 转强与多周确认    ·    006",
    "前60日相对指数走弱，最近20日走强，且4段五日区间中至少3段跑赢，排名加8分。仅改变周选股排序。两组均沿用固定海龟和100条历史随机路径。",
    12,
)
for i, (p, f) in enumerate(
    [
        ("2022+", "finite"),
        ("full", "finite"),
        ("2022+", "unlimited"),
        ("full", "unlimited"),
    ]
):
    start = 4 + 8 * i
    band(
        ws,
        start,
        12,
        names[p]
        + "    /    "
        + names[f]
        + (
            "   ·   账户考核"
            if f == "finite"
            else "   ·   允许零息负现金，收益与回撤受杠杆影响，仅作归因"
        ),
        teal if f == "finite" else gold,
    )
    table(
        ws,
        start + 1,
        key + "closed:平仓数:count:12 " + peak + quality + acc,
        [point(k, f, p) for k in order],
        False,
    )
band(
    ws,
    36,
    12,
    "业绩按连续账户净权益计算。交易比例按买入时点和已平仓交易计算。未达10%指持有期复权最高收盘涨幅不足10%。未达且亏损的分母也是全部已平仓交易。随机行逐列取中位数。",
    "E8F2F4",
    navy,
    41,
)
band(
    ws,
    37,
    12,
    "稳定性要求全期与2022年以来夏普均超过1，滚动756交易日夏普达标率均至少80%，全期最大回撤幅度不超过25%。TW8不满足全期回撤限制。",
    "E8F2F4",
    navy,
    34,
)
ws.freeze_panes = "B4"
sheet(
    "原资金账户",
    "01    原资金账户  /  从2017年连续回放",
    "含未实现损益，2022年以前持有的头寸继续计算收益。年化采用252交易日。随机账户为逐项中位数。",
    key
    + "period:净值区间:t:16 "
    + acc
    + "annual:年化收益:p:14 opening:期初权益（元）:m:21 balance:期末权益（元）:m:21 hits:达标窗口:count:13 windows:窗口数:n:13 rate:达标率:p:13 minimum:最低滚动夏普:s:16 ",
    [q for q in data if q["fund"] == "finite"],
)
sheet(
    "涨幅与兑现",
    "02    持有期最高涨幅与净收益",
    "按实际买入时间归组。曾涨以成交价至最高复权收盘价计算，净赚以退出后净收益计算。随机为100条路径分别取中位数。",
    kfp
    + (n + peak + net + counts + netn).replace(":n:", ":count:")
    + "mean_net_pct:单笔均值:p:13 median_net_pct:单笔中位数:p:14",
    data,
)
sheet(
    "假突破与亏损",
    "03    未达10%与实际亏损",
    "均为事后标签。快止损为最高涨幅不足10%且20个交易日内触发固定止损退出。各发生率分母为全部已平仓交易，亏损额占比的分母为所有亏损交易亏损额。",
    kfp
    + n.replace(":n:", ":count:")
    + quality
    + "low:未达笔数:count:13 low_loss:未达且亏损笔数:count:14 fast:快止损笔数:count:14 fast_pct:快止损率:p:13 loss:亏损笔数:count:13 mean_loss_pct:亏损单均值:p:14 "
    + pnl
    + "low_losses:未达亏损合计（元）:m:21 low_loss_share:亏损额占比:p:14 low_pnl:未达组净损益（元）:m:22",
    data,
)
sheet(
    "共同与差异",
    "04    TW8与三套对照分别按同股同日匹配",
    "共同交易取TW8的单笔表现，另列对照净损益。新增为TW8独有，失去为对照独有。重叠指同股持有区间与另一策略相交。对方也选按信号周统计，仅用于差异交易。",
    ref
    + fund
    + period
    + group
    + n
    + counts
    + quality
    + "low:未达笔数:n:12 low_loss:未达且亏损:n:13 loss:亏损数:n:12 also_selected:对方也选:n:12 overlap:持有重叠:n:13 "
    + pnl
    + "peer_pnl:共同交易对照净损益:m:22",
    rows("pairs"),
)
sheet(
    "差异来源",
    "05    差异交易与信号周名单",
    "只看新增或失去的交易。对方也选但未同日买入，可能来自资金拒单、已经持有或进场日期变化。对方未入选按信号周的名单判定。",
    ref + fund + period + group + "why:对方信号周:t:21 " + n + counts + quality + pnl,
    rows("direct"),
)
sheet(
    "周名单",
    "06    两套策略每周10只股票的重合程度",
    "新增名额数为每周TW8有而对照没有的股票数之和。按候选名额计数，包含多周重复入选。",
    ref
    + period
    + "weeks:周数:n:14 changed:不同周数:n:14 added:新增名额:n:14 shared:共同名额:n:14 share:新增占比:p:15",
    rows("weekly_overlap"),
)
sheet(
    "信号分组",
    "07    成交按周末已知信号拆分",
    "各策略均采用同一转强及多周标准分组。仅用候选名单生效日前的数据确定特征，未来涨幅和止损只作结果标签。",
    kfp + group + n + counts + peak + quality + pnl,
    rows("features"),
)
sheet(
    "拒单与补买",
    "08    同策略下两种资金条件逐笔匹配",
    "原账户后来买入和退出前未买入均以无限资金入场时原账户资金拒单为前提。若未平仓，统计到期末。已平仓交易用于命中率。",
    kfp + group + n + counts + quality + pnl,
    rows("cash_matches"),
)
sheet(
    "买单",
    "09    开盘实际进入撮合的买单",
    "只计已成交或被拒买单。未成交后可能再次发单，按委托计数会重复计算同一机会。",
    kfp
    + "orders:买单:n:13 filled:买入:n:13 full:足额成交:n:13 partial:部分成交:n:13 refused:资金拒单:n:13",
    rows("orders"),
)
sheet(
    "贡献最大股",
    "10    压力检验剔除对象",
    "各区间按买入日起算，汇总同一股票所有净损益，包括期末浮动损益。仅在原始账户完成后确定，禁止用于主检验选股。",
    kfp + "symbol:最大贡献股:x:18 pnl:贡献（元）:m:22",
    rows("winners"),
)
sheet(
    "剔股重选",
    "11    从周候选池剔除后重选，重放完整账户",
    "保持市场W4得分，截取前30名前排除指定股票，重新进行相对强度排序和相关性限制。每种情景四套策略同样剔除。无限资金仅用于归因。",
    kfp + omit + acc + "rate:滚动达标率:p:15 " + n + peak + quality + pnl,
    [q for q in rows("stress") if q["period"] != "2017-21"],
)
sheet(
    "只删除交易",
    "12    从已平仓样本中去掉指定股票",
    "删除已有交易，无替补，不重放。此表诊断个股对单笔收益的影响，账户收益和夏普请查看剔股重选表。",
    kfp + omit + n + peak + quality + pnl,
    [q for q in rows("delete_only") if q["period"] != "2017-21"],
)
sheet(
    "稳定性",
    "13    只用原资金判断稳定性",
    "滚动窗口采用连续756个交易日，以月末及样本末日为终点。全期83个，后段23个。",
    key
    + "full:全期夏普:s:14 post:后段夏普:s:14 full_dd:全期回撤:p:14 post_dd:后段回撤:p:14 full_rate:全期达标率:p:15 post_rate:后段达标率:p:15 full_min:全期最低:s:14 post_min:后段最低:s:14 passed:通过:t:14",
    rows("gates"),
)
sheet(
    "重抽区间",
    "14    TW8减对照的样本差值",
    "同一批日收益按60交易日为块、同一批入场月按3个月为块循环配对重抽10,000次。区间为中间95%。夏普用原数值，其他差值用百分点。正差比例仅描述重抽分布。",
    ref
    + fund
    + "period:区间:t:16 metric:指标:t:20 delta:差值:s:14 lo:下界:s:14 hi:上界:s:14 positive:正差占比:p:14",
    rows("intervals"),
)
sheet(
    "逐年剔除",
    "15    单独删除各年度日收益",
    "账户按原路径持仓，计算剩余交易日的夏普及收益。仅检查结果是否集中在某一年。原资金的差值相对80日原版。",
    key
    + "period:区间:t:16 omitted:删除年份:x:14 sharpe:剩余夏普:s:14 advantage:夏普差:s:14 ret:剩余收益:p:15 ",
    rows("leave_year"),
)
sheet(
    "逐年表现",
    "16    逐年账户收益及回撤",
    "2026年截至12月16日。年内回撤自年初权益计算。",
    key
    + fund
    + "year:年度:x:14 "
    + acc
    + "avg_usage:平均市值/权益:p:17 debt_days:负现金天数:n:15",
    rows("annual"),
)
sheet(
    "无限资金",
    "17    零息负现金的假设账户",
    "固定净权益风险预算，持仓市值可超过净资产，现金借款冲减权益。收益受杠杆和复利影响，仅作归因。",
    key + "period:净值区间:t:16 " + acc + usage.replace(":n:", ":count:"),
    [q for q in data if q["fund"] == "unlimited"],
)
sheet(
    "超过随机数",
    "18    优于多少条随机路径",
    "每项取值为0到100。亏损和假突破发生率按严格低于随机计数，其余按严格高于随机计数。",
    kfp
    + "mean_net_pct:单笔均值:n:13 low_pct:未达10%:n:13 low_loss_pct:未达且亏损:n:14 loss_pct:亏损率:n:13 peak30_pct:曾涨30%:n:13 peak50_pct:曾涨50%:n:13 peak100_pct:曾翻倍:n:13 ret:累计收益:n:13 sharpe:夏普:n:13",
    rows("control_beats"),
)
tr = (
    "symbol:股票:x:16 entry:开仓:x:15 exit:退出:x:15 status:状态:t:13 peak_pct:最高涨幅:p:14 net_pct:净收益:q:14 pnl:净损益（元）:m:19 low:未达10%:n:12 low_loss:未达且亏损:n:14 fast:快止损:n:12 reason:退出原因:t:14 asof:特征截止:x:15 week:名单生效:x:15 signal:突破日:x:15 "
    + rank
)
sheet(
    "差异逐笔",
    "19    新增及失去交易   /   全期",
    "对方重叠日为同股存在相交持仓时另一策略的买入日。标签1为满足，0为不满足，空白表示尚未平仓。",
    ref + fund + group + "why:对应名单:t:19 overlap:对方重叠日:x:16 " + tr,
    [r for r in rows("pair_rows") if r["group"] != "common"],
)
sheet(
    "TW8逐笔",
    "20    TW8全部交易与信号",
    "未平仓交易显示期末浮动净收益，不计入事后标签。资金匹配列描述同一股票在两种资金条件下的成交。",
    fund
    + tr
    + "funding:资金匹配:t:22 later:原账户补买日:x:16 day30:首次达30%:x:15 day50:首次达50%:x:15 day100:首次翻倍:x:15",
    [q for q in rows("annotated") if q["key"] == "TW8"],
)
path = ROOT / "TW8_CSI300.xlsx"
bk.save(path)
ck = load_workbook(path, read_only=True, data_only=True)
assert len(ck.sheetnames) == 21 and ck["涨幅与兑现"].max_row == 34
for i, (p, f) in enumerate(
    [
        ("2022+", "finite"),
        ("full", "finite"),
        ("2022+", "unlimited"),
        ("full", "unlimited"),
    ]
):
    for j, k in enumerate(order):
        assert (
            abs(
                ck.worksheets[0].cell(6 + i * 8 + j, 11).value
                - float(point(k, f, p)["sharpe"])
            )
            < 1e-9
        )
print("Workbook comparison checks passed", len(ck.sheetnames), "tabs.")
ck.close()
