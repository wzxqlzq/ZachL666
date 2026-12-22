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
names.update(
    {
        "R4_long": "R4_long",
        "TW8": "TW8",
        "code": "代码序",
        "rank": "排名序",
        "partial": "部分成交",
        "complete": "足额成交",
        "all": "合计",
        "added": "新增",
        "lost": "失去",
        "same": "不变",
        "both": "共同交易",
        "up": "增量",
        "down": "减量",
        "promoted": "从零成交转为买到",
        "displaced": "从买到转为零成交",
        "no_order": "基准无可执行单",
    }
)
mode = "mode:执行顺序:t:14 "
base = key + period + mode


def ordered(name):
    return sorted(
        rows(name), key=lambda r: (r.get("period", ""), r["key"], r.get("mode", ""))
    )


s = ordered("summary")
ws = page(
    "结论",
    "01    沪深300   /   新开仓按周排名优先，能否提高大赢家投入？     cn_select · 012",
    "2017-01-03 至 2026-12-16  |  海龟风险1%  |  不补仓  |  同一名单，只改买单执行顺序  |  金额为元，均为历史模拟结果",
    12,
)
table(
    ws,
    4,
    base
    + "ret:累计收益:p:14 sharpe:夏普:s:13 dd:最大回撤:p:15 exact:同日捕获:n:14 exact_amount:共同赢家投入:m:20 exact_pnl:共同赢家净利:m:20 profit:账户增值:m:20 hits:滚动达标数:n:14 windows:滚动窗口数:n:14",
    s,
    False,
)
for i, note in enumerate(
    [
        "结论    保留代码序。2022年以来，R4_long排名序的区间收益率略高，期初权益更低。两套排名序均减少了共同大赢家的实际投入和净利润。",
        "开盘重分配    相同开盘现金与订单，分别按两种顺序计算可买股数。代码序基准下，2022年以来R4_long有29次真实冲突，21次改变成交。",
        "完整账户    重新从2017年连续回放。后续可用资金、信号及委托数量都会随之前的成交改变。成交金额不含佣金，净利润计入费用和公司行动。",
        "共同大赢家    沿用011的W4前30名机会池，按股票和首次买入日匹配。全期40笔，2022年起16笔。部分成交也算捕获。35笔未平仓事件单列。",
        "复核示例    在“逐单重分配”筛选2024-09-25，核对600030的成交变化。在“交易配对”筛选600938，查看两次突破与不补仓规则的影响。",
    ],
    14,
):
    band(ws, i, 12, note, slate if i % 2 == 0 else teal, ht=32)
ws.freeze_panes = "D5"
sheet(
    "开盘冲突",
    "02    同一开盘中有多少次现金会被其他订单占用？",
    "按所选账户的每个开盘分别冻结现金和订单。至少两只各自买得起一手且合计需求超现金才算真实冲突。增、减金额各算一次。",
    base
    + "opens:有买单的开盘:n:15 multi:多买单:n:13 shortage:需求超现金:n:15 none:零只可买:n:14 only_one:仅一只可买:n:15 conflict:真实冲突:n:13 reordered_conflict:冲突且顺序变:n:16 changed:成交改变:n:14 orders_changed:股数变动单数:n:16 promoted:由零转有:n:14 displaced:被挤出:n:14 add:增配金额:m:21 cut:减配金额:m:21 net:成交总额净变化:m:20 different_week:跨周买单:n:14",
    ordered("conflicts"),
)
sheet(
    "逐单重分配",
    "03    固定代码序账户开盘状态，逐单换序",
    "只列真实冲突。两列数量由同一开盘可用现金分别计算。现金按开盘重复列示，不能跨订单累加。全量见 swaps.csv。",
    key
    + "day:开盘日:x:15 symbol:股票:x:16 signal:信号日:x:15 week:生效周:x:15 rank:周名次:n:13 requested:申请股数:n:15 available:开盘可用现金:m:19 code_pos:代码顺位:n:13 rank_pos:排名顺位:n:13 code_qty:代码序股数:n:15 rank_qty:排名序股数:n:15 change:变化:t:23 code_amount:代码序成交额:m:19 rank_amount:排名序成交额:m:19 delta:成交额差:m:19",
    [q for q in rows("swaps") if q["mode"] == "code" and q["conflict"] == "1"],
)
sheet(
    "共同机会",
    "04    共同机会池的大赢家捕获",
    "分母为011去重后持有期最高复权收盘涨幅达到50%的平仓事件。后来买入为首次漏买的子集。投入与净利只计同日买入。",
    base
    + "total:独立赢家:n:14 caught:同日捕获:n:13 rate:捕获率:p:14 full:足额:n:13 partial:部分成交:n:13 not_selected:未入选:n:13 cash:现金拒单:n:13 held:已持有:n:13 dropped:换周取消:n:13 later:后续买入:n:14 amount:实际买入额:m:20 pnl:平仓净利:m:19",
    ordered("capture"),
)
wins = rows("winner_change")
for q in wins:
    for field in ("rank_state", "code_state"):
        if q[field] == "full":
            q[field] = "complete"
sheet(
    "大赢家逐笔",
    "05    同一股票、同一首次开仓日的大赢家",
    "代码序和排名序均为完整回放。固定现金差仅重排代码序原账户当天买单，完整投入差包含路径变化。零投入指当日未成交。",
    key
    + "symbol:股票:x:16 entry:买入日:x:15 peak_pct:最高涨幅:p:14 code_state:代码序结果:t:14 rank_state:排名序结果:t:14 code_rank:周排名:n:13 code_filled:代码序股数:n:14 rank_filled:排名序股数:n:14 code_amount:代码序投入:m:19 rank_amount:排名序投入:m:19 direct_delta:固定现金差:m:19 delta_amount:完整投入差:m:19 code_pnl:代码序净利:m:19 rank_pnl:排名序净利:m:19 delta_pnl:净利润差:m:19",
    wins,
)
sheet(
    "实际交易",
    "06    所有实际入场的交易",
    "按实际开仓日分组，曾涨50%含不同日期入场的赢家，净收益按平仓交易等权平均。下单次数按执行日，部分成交与拒单分开统计。",
    base
    + "closed:平仓:n:13 open:未平仓:n:13 mean_net_pct:净期望:p:14 loss_pct:亏损率:p:14 peak50:曾涨50%:n:14 net50:净赚50%:n:14 winner_amount:曾涨50%投入:m:19 winner_pnl:曾涨50%净利:m:19 amount:全部成交买入额:m:21 rejected:拒单:n:13 partial:部分成交:n:14 avg_usage:平均使用率:p:14",
    s,
)
pairs = rows("pairs")
changes = rows("changes")
for q in pairs + changes:
    if q["pair"] == "same":
        q["pair"] = "both"
sheet(
    "新增失去",
    "07    完整账户中的共同、新增、失去交易",
    "排名序相对代码序。实际增减包含跨日影响。损益变化按买入时期归组，年初已有持仓的影响另见“利润核对”。",
    key
    + period
    + "pair:分类:t:14 n:全部交易:n:13 closed:平仓:n:13 own50:曾涨50%:n:14 exact50:共同大赢家:n:15 code_amount:代码序投入:m:21 rank_amount:排名序投入:m:21 delta_amount:投入变化:m:20 realized_delta:平仓净利变化:m:20 marked_delta:未平仓损益变化:m:20",
    changes,
)
sheet(
    "交易配对",
    "08    两次连续回放的实际交易逐笔配对",
    "同股同买入日为共同交易。空白退出日的损益为期末浮动损益。固定现金变化列对应原账户当日换序，可能与实际交易变化不同。",
    key
    + "symbol:股票:x:16 entry:开仓日:x:15 exit:退出日:x:15 pair:配对:t:15 peak_pct:最高涨幅:p:14 exact50:共同大赢家:n:14 code_shadow_change:固定现金变化:t:23 code_amount:原投入:m:19 rank_amount:新投入:m:19 delta_amount:投入变化:m:19 code_pnl:原损益:m:19 rank_pnl:新损益:m:19 delta_pnl:损益变化:m:19",
    pairs,
)
sheet(
    "利润核对",
    "09    归因核对",
    "所有差额均为排名序减去代码序。账户增值差等于本期新开平仓、未平仓损益差与期初已有持仓损益差之和。共同赢家净利已经计入平仓净利。",
    key
    + period
    + "direct_winner_delta:固定现金赢家投入差:m:21 other_winner_delta:其余赢家投入差:m:21 exact_amount_delta:赢家投入总差:m:21 exact_pnl_delta:赢家净利差:m:20 realized_delta:平仓净利差:m:20 open_delta:未平仓损益差:m:20 carry_delta:期初持仓损益差:m:20 total_profit_delta:账户增值差:m:20",
    ordered("attribution"),
)
sheet(
    "年度收益",
    "10    连续账户分年结果",
    "年初权益取上年末净值。2026年截至12月16日。",
    key + mode + "year:年份:x:14 start:年初权益:m:23 end:期末权益:m:23 ret:收益率:p:17",
    sorted(rows("annual"), key=lambda r: (r["key"], r["year"], r["mode"])),
)
sheet(
    "滚动夏普",
    "11    每月最后一个交易日回看756个交易日",
    "仅列窗口起止都在观察期内的样本。后段与全期重叠，不能叠加。达标条件为年化夏普严格大于1。",
    base + "start:起始日:x:16 end:截止日:x:16 sharpe:年化夏普:s:15",
    ordered("rolling"),
)
path = ROOT / "Priority.xlsx"
bk.save(path)
saved = load_workbook(path, read_only=True, data_only=True)
assert len(saved.sheetnames) == 11
for ws in saved:
    assert ws.max_row > 4
    assert not any(c.data_type == "e" for row in ws for c in row if c.value is not None)
    print(ws.title, ws.max_row, ws.max_column)
saved.close()
