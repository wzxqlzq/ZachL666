"""Chinese workbook with account and trade metrics in different panels."""

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, PatternFill, Font
from openpyxl.utils import get_column_letter as L
from openpyxl.formatting.rule import DataBarRule
from settings import OUT, ROOT, read


def rows(name):
    return read(OUT / (name + ".csv"))


names = {
    "R4_long": "80日原版",
    "TW8": "TW8 多周转强",
    "DS4": "DS4 下行波动",
    "finite": "原资金",
    "unlimited": "无限资金",
    "full": "全期",
    "2022+": "2022年以来",
    "not_selected": "未入选",
    "cash": "现金拒单",
    "held": "已经持有",
    "exact": "同日买到",
    "filled": "同日买到",
    "dropped": "换周取消",
    "all_missed": "全部未同日成交",
    "above": "高于中点",
    "rest": "其余",
    "all": "全部突破",
    "repeat": "其中重复突破",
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


key = "key:策略:t:19 "
period = "period:区间:t:17 "
fund = "fund:资金条件:t:14 "
labels = key + fund + period
net = "mean_net:净期望:p:14 loss_pct:亏损率:p:13 mean_loss:亏损单均值:p:15 loss_drag:亏损摊至每笔:p:17 "
n = "closed:平仓:n:13 peak50:曾涨50%:n:14 peak50_pct:大涨占比:p:13 net50:净赚50%笔数:n:14 "


def sorted_rows(name):
    return sorted(
        rows(name),
        key=lambda r: (
            r.get("period", ""),
            r.get("fund", ""),
            ["R4_long", "TW8", "DS4"].index(r.get("key", "R4_long")),
        ),
    )


def data(s):
    return [q for q in sorted_rows("capture") if q["period"] == s]


ws = page(
    "捕获概览",
    "沪深300  /  共同机会池中的50%大赢家    ·    cn_select 011",
    "分母为W4每周前30中已结束、曾涨50%的独立海龟事件。分子要求同一股票同一买入日成交，缩量成交也计入。迟买后仍参与行情单列。",
    12,
)
for j, p in enumerate(("2022+", "full")):
    start = 4 + 10 * j
    band(
        ws,
        start,
        12,
        (
            "2022.01.04 至 2026.12.16    /    501笔平仓，16笔大赢家"
            if j == 0
            else "2017.01.03 至 2026.12.16    /    1,029笔平仓，40笔大赢家"
        ),
        teal,
    )
    table(
        ws,
        start + 1,
        key
        + fund
        + "winners:同日捕获:n:13 total:大赢家数:n:13 rate:捕获率:p:13 not_selected:未入选:n:13 cash:现金拒单:n:13 held:已持有:n:13 dropped:换周取消:n:13 late:后来买到:n:14 never:始终未持有:n:16 participating:首达时持有:n:15",
        data(p),
        False,
    )
for j, txt in enumerate(
    [
        "同日捕获、未入选、现金拒单、已持有及换周取消为互斥分类。后三列补充说明持仓时点，不参与加总。部分成交不代表足额获取收益。",
        "TW8在后段原资金下同日捕获6笔。其余10笔中，4笔后来买到，6笔直到这段趋势结束都未持有。全期TW8和原版各捕获13笔。",
        "机会池只覆盖W4每周前30。原100条随机路径从整个沪深300抽取，覆盖同一机会池的概率较低。无限资金允许负现金且不计利息，只用于归因。",
        "净期望是扣除费用并计入公司行动后的逐笔净收益率算术平均。账户净值包含未平仓持仓。所有按交易统计的涨幅与损益均排除35笔未平仓事件。",
    ]
):
    band(ws, 24 + j, 12, txt, "EBF3F5", navy, 35, 10)
ws.freeze_panes = "C5"
sheet(
    "大赢家逐笔",
    "01    40笔已结束大赢家 × 3套策略",
    "共同事件口径。原资金和无限资金的结果同列。补买日表示原账户在这段事件期间的首次晚买。首达时持有指事件首次涨50%当日收盘持股。",
    key
    + "symbol:代码:x:16 signal:突破日:x:16 entry:事件买入日:x:16 exit:事件退出日:x:16 first50:首次涨50%:x:16 peak_pct:最高收盘涨幅:p:16 net_pct:事件净收益:p:15 finite:原资金:t:15 unlimited:无限资金:t:15 partial:原资金缩量:n:14 later:原资金补买日:x:17 held_at50:首达时持有:n:15",
    sorted(rows("winner_matrix"), key=lambda q: (q["entry"], q["symbol"], q["key"])),
)
sheet(
    "同日事件",
    "02    所有同日买入的共同事件",
    "包含未涨50%的平仓交易，按共同事件的标准化成交计算。亏损摊至每笔为所有负收益率之和除以平仓总笔数。",
    labels + n + net + "partial_wins:缩量捕获:n:14 low_loss_pct:未达10%且亏损:p:17 ",
    sorted_rows("capture"),
)
sheet(
    "未买原因",
    "03    各类机会的交易结果",
    "未成交各组按事件假设交易的结果计算，仅用于诊断。全部未同日成交为汇总行。未入选与换周取消分别表示信号周名单缺席、买单在下一次换周时撤销。",
    labels + "reason:归因:t:23 " + n + net + "open:未完结:n:13",
    sorted_rows("by_reason"),
)
sheet(
    "完整账户",
    "04    冻结名单下的所有实际模拟交易",
    "包含以不同日期进场的交易。单笔均值按买入日期归组，净值从2017年连续运行。无限资金可能产生高杠杆。",
    labels
    + n
    + "same:同日大赢家:n:14 off_date:其他日期大赢家:n:17 "
    + net
    + "ret:累计收益:p:15 sharpe:夏普:s:13 dd:最大回撤:p:14 avg_usage:平均敞口:p:14 rate:756日达标率:p:16",
    sorted_rows("actual"),
)
sheet(
    "资金影响",
    "05    以每套策略自己的无限资金大赢家为分母",
    "这里保留各策略实际触发的日期。补买指原账户在无限资金该笔交易退出前又买入同股，补买达标要求新的成交价至最高收盘涨幅也达到50%。",
    key
    + period
    + "unlimited:无限资金大赢家:n:18 common:两组同日:n:14 cash:现金拒单:n:14 held:已持有:n:14 later:后来买到:n:14 delayed50:补买也达标:n:15 never:始终未持有:n:16 finite_only:原账户独有大赢家:n:20",
    sorted_rows("budget"),
)
sheet(
    "资金影响逐笔",
    "06    所有策略自身的无限资金大赢家",
    "事件首日一列为1表示与共同事件同股同日。原账户参与包括错开日期的持有。",
    key
    + "symbol:代码:x:16 entry:无限资金买入日:x:19 exit:退出日:x:16 peak:最高涨幅:p:14 net:净收益:p:14 on_pool_date:事件首日:n:14 why:原资金结果:t:15 held:原账户参与:n:14 later:补买日:x:16 delayed50:补买也达标:n:15",
    rows("budget_winners"),
)
sheet(
    "去重前信号",
    "07    逐日55日突破记录",
    "按信号日期统计。重复突破是共同事件已持有期间的信号。已持有列按各自策略信号日收盘持仓判定，与未入选互斥。重复信号不能计作独立机会。",
    labels
    + "group:统计范围:t:20 signals:信号数:n:14 filled:成交:n:13 held:已持有:n:14 not_selected:未入选:n:14 cash:现金拒单:n:14 dropped:换周撤单:n:14 expired:期末过期:n:14",
    sorted_rows("raw_states"),
)
sheet(
    "固定随机对照",
    "08    100条原始路径与同一事件全集的交集",
    "中位数与分位数均按各组100条路径计算。随机路径在更宽的股票池内抽取，不能当作在相同30只股票内抽10只。",
    fund
    + period
    + "total:大赢家数:n:13 matched:同日平仓中位数:count:19 median:同日捕获中位数:count:19 rate:捕获率中位数:p:18 min:最低笔数:n:13 max:最高笔数:n:13 p10:10%分位:count:13 p90:90%分位:count:13",
    sorted_rows("controls"),
)
sheet(
    "单一假设",
    "09    周选股前的20日平均收盘位置",
    "每日用收盘价减最低价，再除以最高价与最低价之差。无振幅日取0.5。预先固定高于0.5及其余两组，无调参，不影响名单。",
    period + "group:收盘位置:t:18 " + n + net + "low_loss_pct:未达10%且亏损:p:17",
    rows("location"),
)
sheet(
    "共同事件",
    "10    独立追踪的全部可买突破",
    "每笔事件独立使用原始本金的风险预算。空白退出日表示尚未结束，列示期末浮动收益。重复信号数为同一股票在该持仓期间再次符合入场突破的次数。",
    "symbol:代码:x:16 asof:特征截止:x:15 week:名单生效:x:15 signal:突破日:x:15 entry:开仓日:x:15 exit:退出日:x:15 repeated:重复信号数:n:14 peak_pct:最高涨幅:p:15 net_pct:净收益:p:15 day50:首次涨50%:x:16 location:20日收盘位置:p:16 ",
    rows("events"),
)
p = ROOT / "W4_capture.xlsx"
bk.save(p)
ck = load_workbook(p, read_only=True, data_only=True)
assert len(ck.sheetnames) == 11 and ck["大赢家逐笔"].max_row == 4 + len(
    rows("winner_matrix")
)
assert ck["共同事件"].max_row == 4 + len(rows("events"))
assert ck["捕获概览"]["C6"].value == int(data("2022+")[0]["winners"])
print("Workbook verified", len(ck.sheetnames))
ck.close()
