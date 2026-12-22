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
                v = (
                    "足额成交"
                    if v == "full" and key in ("C0_reason", "C_reason")
                    else names.get(v, v)
                )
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
        "C0": "C0 · 0.5%不加",
        "A": "A · 1%不加",
        "C": "C · 0.5%阶梯",
        "partial": "部分成交",
        "filled_all": "足额成交",
        "left_pool": "离池",
        "fixed_stop": "固定止损",
        "breakdown": "跌破通道",
        "all": "所有持仓",
        "actual50": "实际曾涨50%",
        "winner": "共同大赢家",
        "added": "C新增",
        "lost": "C失去",
        "same": "两者都有",
    }
)
fmt["px"] = "0.000000"


def ordered(n):
    return sorted(
        rows(n),
        key=lambda q: (
            q.get("period", ""),
            q["key"],
            ["A", "C0", "C"].index(q.get("arm", "A")),
        ),
    )


arm = "arm:方案:t:20 "
base = key + period + arm
day = "symbol:股票:x:17 entry:首仓日:x:16 "
depth = "l1:第1层:n:13 l2:到第2层:n:13 l3:到第3层:n:13 l4:到第4层:n:13 "
summary = ordered("summary")
ws = page(
    "账户表现",
    "01    沪深300   /   盈利后每上涨0.5N加一层     cn_select · " + ROOT.name,
    "2017-01-03 至 2026-12-16    |    全部金额为人民币元，累计投入可重复使用资金。2022年以来按上年末实际权益连续计算。",
    13,
)
table(
    ws,
    4,
    base
    + "initial:期初权益:m:20 final:期末权益:m:20 profit:账户增值:m:20 ret:累计收益:p:15 sharpe:夏普:s:13 dd:最大回撤:p:15 usage:平均使用率:p:15 hits:达标窗口:n:13 windows:窗口数:n:13 loss_pct:平仓亏损率:p:14",
    summary,
    False,
)
for i, t in enumerate(
    [
        "A为012原代码序账户。C0将首仓风险减半，C在相同首仓风险下加至最多四层。首仓和加仓均可因现金不足缩量。",
        "共同大赢家沿用011中已结束且最高复权收盘涨幅达到50%的独立W4事件。严格匹配股票与首仓日期。实际账户可能提前卖出。",
        "实测共401次加仓成交。详见“逐笔加仓”，全部申请与未成交原因见归档 add_orders.csv。每个有效成交日每只股票最多加一层。",
        "夏普按252个交易日年化。达标窗口取月末向前756个交易日，要求夏普严格大于1。两段历史重叠。",
    ],
    18,
):
    band(ws, i, 13, t, slate if i % 2 == 0 else teal, ht=29)
ws.freeze_panes = "D5"
sheet(
    "共同大赢家",
    "02    同股同日买入的共同大赢家",
    "分母与股票身份固定。投入按含滑点成交价乘股数，不含佣金。净利扣除费用并计入公司行动。实际达标指账户退出前从首仓成交价起也曾涨50%。",
    base
    + "denom:共同机会:n:14 selected:信号日入选:n:15 cash:首仓现金拒单:n:16 left_pool:首仓离池:n:14 "
    + depth
    + "actual50:实际达标:n:14 first_amount:首仓投入:m:20 add_amount:加仓投入:m:20 amount:总投入:m:20 pnl:平仓净利:m:20 add_pnl:加仓分摊净利:m:20",
    ordered("common"),
)
details = rows("winners")
for q in details:
    if q["status"] == "full":
        q["status"] = "filled_all"
sheet(
    "逐笔共同事件",
    "03    40个参考大赢家在六个账户中的结果",
    "按首仓匹配。未成交的持仓字段留空。后买日期仅供了解同一事件后续是否入场。离池日为首次持仓期间移出，除权日为首仓之后首次除权息。",
    key
    + arm
    + day
    + "ref_day50:参考首达日:x:16 status:首仓结果:t:15 later:后买日期:x:16 levels:达到层数:n:14 exit:实际退出:x:16 reason:退出原因:t:15 day50:实际首达日:x:16 peak_pct:最高涨幅:p:14 leave:离池日:x:16 ex:除权日:x:16 first_amount:首仓投入:m:19 add_amount:加仓投入:m:19 pnl:净利:m:19 cash:加仓现金拒单:n:16",
    details,
)
sheet(
    "逐笔加仓",
    "04    C方案所有实际加仓成交",
    "成交股数为本次新增。该层损益按实际退出或期末计价分摊，整笔损益重复显示，不能按行相加。1为是，0为否。",
    key
    + "day:成交日:x:16 "
    + day
    + "level:层号:n:13 signal:信号日:x:16 filled:成交股数:n:15 requested:每层上限:n:15 n:固定N:px:15 last:上次买价:px:16 line:触发线:px:15 close:信号收盘价:d:15 op:次开盘价:d:14 price:成交价:px:15 amount:买入额:m:19 commission:佣金:m:15 before:加仓前现金:m:19 after:加仓后现金:m:19 old_stop:旧止损:px:16 stop:新止损:px:16 winner:共同大赢家:n:16 actual50:实际曾涨50%:n:16 exit:退出日:x:16 layer_pnl:该层损益:m:18 position_pnl:整笔损益:m:18",
    rows("add_fills"),
)
sheet(
    "持仓层数",
    "05    C方案每层有多少笔持仓能继续加仓",
    "按首仓日分段。前一层成交后才有资格进入下一层。触线、离池、除权息和现金受限可以发生在同一持仓，不能相加。",
    key
    + period
    + "cohort:持仓范围:t:19 level:目标层:n:14 eligible:到达前一层:n:15 touched:曾触线:n:13 sent:曾发单:n:13 reached:成交:n:13 partial:缩量:n:13 any_out:曾因离池受阻:n:17 any_ex:曾因除权受阻:n:17 any_cash:曾被现金拒单:n:17 amount:本层投入:m:19",
    rows("stages"),
)
sheet(
    "现金与离池",
    "06    C方案加仓申请按首仓日归组",
    "同一层可反复发单。收盘因离池或除权受阻的次数未进入申请数。后三种现金原因之和等于现金拒单数。",
    key
    + period
    + "cohort:持仓范围:t:19 trigger_days:触线次数:n:13 left_close:收盘离池:n:14 ex_close:收盘除权受阻:n:16 attempts:发单次数:n:13 full:足额成交:n:13 partial:缩量成交:n:13 left_open:次开离池:n:13 ex_open:次开除权:n:13 below:低于上次买价:n:17 expired:期末到期:n:14 cash:现金拒单:n:13 pre_short:卖出后仍不足:n:17 new_crowd:新开仓挤出:n:16 earlier_add:先前加仓挤出:n:17",
    rows("cash"),
)
sheet(
    "实际持仓",
    "07    各账户全部持仓",
    "层数含未平仓，实际曾涨50%和单笔净期望基于各自平仓交易。持有期最高复权收盘涨幅从首仓含滑点成交价起算。",
    base
    + depth
    + "open:未平仓:n:13 closed:平仓:n:13 mean_net:净期望:p:14 peak50:曾涨50%:n:14 peak50_l2:其中到2层:n:15 peak50_l3:其中到3层:n:15 peak50_l4:其中到4层:n:15 add_amount:所有加仓额:m:20 add_realized:已平仓加仓损益:m:21 first_reject:新开仓拒单:n:15",
    summary,
)
sheet(
    "首仓变化",
    "08    C与同风险不加仓C0的首仓配对",
    "同股同日配对。C失去交易包含此前现金与持仓的变化，原路径未做补足假设。失去交易净利按C0原平仓结果。",
    key
    + period
    + "same:共同首仓:n:14 added:C新增:n:13 lost:C失去:n:13 cash_lost:失去中现金拒单:n:18 held_lost:失去中已持有:n:17 winner_added:新增共同赢家:n:16 winner_lost:失去共同赢家:n:16 lost_closed_pnl:失去交易净利:m:19 added_closed_pnl:新增交易净利:m:19",
    rows("switches"),
)
sheet(
    "逐笔配对",
    "09    同股同日首仓的实际变动",
    "共同赢家列按011固定身份。退出日为空且有股数时，损益为期末浮动损益。",
    key
    + day
    + "group:配对:t:16 winner:共同赢家:n:14 C0_reason:C0开仓:t:15 C_reason:C开仓:t:15 C0_first_qty:C0股数:n:15 C_first_qty:C股数:n:15 C_levels:C层数:n:13 C0_exit:C0退出日:x:16 C_exit:C退出日:x:16 C0_pnl:C0损益:m:18 C_pnl:C损益:m:18",
    rows("pairs"),
)
path = ROOT / "Pyramid.xlsx"
bk.save(path)
saved = load_workbook(path, read_only=True, data_only=True)
assert len(saved.sheetnames) == 9 and saved["逐笔加仓"].max_row == 405
for ws in saved:
    assert ws.max_row > 4
    assert not any(c.data_type == "e" for row in ws for c in row if c.value is not None)
    print(ws.title, ws.max_row, ws.max_column)
saved.close()
