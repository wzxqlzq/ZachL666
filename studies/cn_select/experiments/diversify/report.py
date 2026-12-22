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


names.update(
    R4_long="R4_long",
    TW8="TW8",
    A="A · 1%不加",
    C0="C0 · 0.5%不加",
    C="C · 0.5%阶梯",
    D0="D0 · 0.25%不加",
    D="D · 0.25%阶梯",
    CX="CX · 离池可加",
    unlimited="无限（借款）",
    finite="有限",
    partial="部分成交",
    left_pool="换周取消",
    winner="共同大赢家",
    actual50="实际达50%",
    all="全部持仓",
)
data = rows("summary")


def order(q):
    return (
        q["period"],
        q["fund"],
        q["key"],
        ["A", "C0", "C", "D0", "D", "CX"].index(q["arm"]),
    )


data.sort(key=order)
for r in data:
    for field in (
        "initial",
        "final",
        "profit",
        "w_amount",
        "w_pnl",
        "w_add_pnl",
        "off_amount",
        "off_pnl",
        "max_debt",
    ):
        r[field] = float(r[field]) / 10000
core = "key:选股:t:14 arm:方案:t:21 fund:资金:t:17 period:区间:t:16 "
sheet(
    "绩效",
    "沪深300   /   015     阶梯加仓、分散与现金约束     2017-01-03 至 2026-12-16",
    "金额为万元。2022年以来以2021年末实际净权益接续。无限资金按净权益记收益，负现金为零息负债，仅用于归因。CX沿用C的0.5%首仓，仅放开离池加仓。",
    core
    + "initial:期初净权益:m:16 final:期末净权益:m:16 profit:区间净收益:m:16 ret:累计收益:p:14 sharpe:夏普:s:13 dd:最大回撤:p:15 hits:夏普超1窗口:n:15 windows:总窗口:n:13 med_roll:滚动中位:s:13 worst_roll:滚动最低:s:13",
    data,
)
sheet(
    "分散与借款",
    "01     每天持有多少只，实际风险集中在哪几只",
    "持股数和总市值占比均含空仓日。有效持股数为股票权重平方和的倒数，与最大股及前三股权重均仅统计有仓日。债务占比以净权益为分母。",
    core
    + "names:日均持股:d:14 effective:有效持股:d:13 top_pct:最大股/股票:p:15 top3_pct:前三股/股票:p:15 top_nav_pct:最大股/权益:p:15 flat:空仓天数:n:14 usage:市值/权益:p:14 max_usage:最高市值/权益:p:18 debt_days:负债天数:n:15 avg_debt_pct:日均负债率:p:16 max_debt_pct:最高负债率:p:16 max_debt:最高负债万元:m:18",
    data,
)
sheet(
    "共同大赢家",
    "02     同一次突破能否买到，能否加到第4层",
    "共同事件独立于选股。固定参考持仓内最高复权收盘涨幅达50%，仅限已结束的事件。按同股同日首仓匹配。达到层数为累计计数。金额为万元。",
    core
    + "w_denom:机会:n:12 w_not_selected:未选:n:12 w_cash:现金拒单:n:13 w_held:已持有:n:12 w_left_pool:换周取消:n:13 w_l1:同日买到:n:14 w_l2:至少2层:n:14 w_l3:至少3层:n:14 w_l4:满4层:n:14 w_actual50:实达50%:n:14 w_amount:累计投入:m:16 w_pnl:净利润:m:16 w_add_pnl:加仓分摊:m:16",
    data,
)
sheet(
    "现金与离池",
    "03     首单拒绝、加仓现金不足与周名单",
    "按首仓日期分段。尝试次数含反复申请，拒单分为卖出后已不足一手、新开仓耗尽现金和在先加仓耗尽现金。收盘离池按触线日计，开盘离池按待执行订单计。",
    core
    + "cohort:交易范围:t:16 attempts:申请:n:12 full:足额:n:12 partial:缩量:n:12 cash:现金拒单:n:13 pre_short:卖后不足:n:13 new_crowd:新开耗尽:n:13 earlier_add:先加耗尽:n:13 left_close:收盘离池:n:13 left_open:开盘离池:n:13 ex_close:除权后触线:n:14 ex_open:开盘除权:n:14",
    sorted(rows("cash"), key=order),
)
sheet(
    "离池成交",
    "04     CX放开离池加仓的实际成交",
    "按加仓日分段。离池成交指申请或执行时至少一次不在周名单。损益按实际退出分摊，含期末浮盈亏。单层分摊与整个账户净值的变化分别核算。金额为万元。",
    core
    + "add_fills:加仓成交:n:14 off_fills:离池成交:n:14 off_positions:涉及持仓:n:14 off_amount:离池投入:m:16 off_pnl:离池分摊:m:16 first_reject:首仓拒单:n:14",
    [r for r in data if r["arm"] in ("C", "CX")],
)
p = rows("switches")
for r in p:
    for f in ("lost_pnl", "added_pnl", "same_pnl_delta"):
        r[f] = float(r[f]) / 10000
sheet(
    "首仓变化",
    "05     逐笔核对替换、挤出与已持有",
    "按首仓成交日归组，后者相对前者同股同日配对。损益单位万元，保留期末浮盈亏，跨期交易按归组完整计入。现金漏买依照未买入账户的原始委托认定。",
    "key:选股:t:14 period:区间:t:16 cohort:范围:t:16 base:原方案:t:21 fund0:原资金:t:17 test:新方案:t:21 fund1:新资金:t:17 same:相同:n:12 lost:失去:n:12 cash_lost:因现金失去:n:14 added:新增:n:12 cash_added:原现金漏买:n:15 extra_layers:层数增加:n:13 fewer_layers:层数减少:n:13 earlier_exit:更早退出:n:13 lost_pnl:失去损益:m:16 added_pnl:新增损益:m:16 same_pnl_delta:共同损益差:m:16",
    p,
)
w = rows("winners")
for t in w:
    if t["status"] == "full":
        t["status"] = "足额成交"
    for f in ("amount", "pnl"):
        if t[f]:
            t[f] = float(t[f]) / 10000
sheet(
    "大赢家逐笔",
    "06     40个固定事件 × 24个账户",
    "同股同日未能买入时实际层数留空，较晚开仓不回填捕获。实际达标日按该账户首仓价计算。离池层数指在申请或成交时已离池的加仓笔数。金额为万元。",
    "key:选股:t:14 arm:方案:t:21 fund:资金:t:17 symbol:证券:t:17 entry:参考买点:t:16 ref_day50:参考达标:t:16 status:首仓状态:t:15 levels:达到层数:n:13 outside:离池层数:n:13 day50:实际达标:t:16 exit:实际退出:t:16 amount:累计投入:m:16 pnl:净利润:m:16 later:其后入场:t:16",
    w,
)
dest = ROOT / "Risk.xlsx"
bk.save(dest)
test = load_workbook(dest, read_only=True)
assert [t.max_row - 4 for t in test.worksheets] == [48, 48, 48, 72, 16, 88, 960]
assert test.worksheets[0].cell(5, 6).value > 0
test.close()
print("7 sheets verified")
