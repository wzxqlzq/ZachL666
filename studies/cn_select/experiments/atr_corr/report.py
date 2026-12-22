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
    C="C 原阶梯",
    F="F 双限",
    FI="FI 行业",
    FR="FR 相关",
    FIR="FIR 两项",
    industry="行业限制",
    correlation="相关限制",
    partial="缩量成交",
    left_pool="离池取消",
)
names["industry+correlation"] = "两项限制"
spec = "key:选股:t:15 arm:方案:t:15 period:区间:t:16 "


def ordered(table):
    return sorted(rows(table), key=lambda r: (r["period"], r["key"], r["arm"]))


accounts = ordered("summary")
for r in accounts:
    for key in (
        "start_equity",
        "end_equity",
        "profit",
        "w_amount",
        "w_pnl",
        "w_add_pnl",
    ):
        r[key] = float(r[key]) / 10000
sheet(
    "账户表现",
    "沪深300  /  016     每层风险与资金双限，行业和收益相关性",
    "单位为万元。2022年以来接续2021年末净权益。C按原首单申请量加仓，F每层独立按0.5%风险和5%资金限量。FI、FR、FIR仅在F的新开仓增加约束。",
    spec
    + "start_equity:期初权益:m:15 end_equity:期末权益:m:15 profit:区间利润:m:15 return_pct:累计收益:p:14 sharpe:年化夏普:s:14 max_drawdown_pct:最大回撤:p:15 annual_vol_pct:年化波动:p:15 usage:资金使用率:p:14 hits:夏普超1窗口:n:15 windows:滚动窗口:n:14",
    accounts,
)
sheet(
    "分散程度",
    "持股集中度、行业集中度与相关性",
    "持股数含空仓日，其他权重按有仓日计算。行业按至少滞后31日的月度快照。股票对按市值乘积加权，过去60日共同收益至少40对，相关达到0.70计为高相关。",
    spec
    + "names:日均持股:d:14 effective:有效持股:d:14 top3_pct:前三股市值:p:15 top_nav_pct:最大股/权益:p:15 industries:行业数:d:13 industry_top_pct:最大行业权重:p:17 industry_hhi:行业HHI:s:13 corr:加权相关:s:14 high_pair_pct:高相关权重:p:15 flat:空仓日:n:13",
    accounts,
)
sheet(
    "共同机会",
    "独立共同大赢家的首次买点",
    "参考持有期最高复权收盘涨幅达50%，仅限已结束的参考交易。同日首仓才计为捕获。达到层数为累计计数。投入和损益单位为万元。",
    spec
    + "w_denom:参考机会:n:13 w_not_selected:未入选:n:13 w_cash:现金拒绝:n:13 w_gated:规则拦截:n:13 w_l1:首次买到:n:13 w_l2:至少2层:n:13 w_l3:至少3层:n:13 w_l4:达到4层:n:13 w_actual50:实达50%:n:13 w_amount:投入:m:15 w_pnl:净利润:m:15 w_add_pnl:加仓分摊:m:15",
    accounts,
)
sheet(
    "限量来源",
    "逐笔执行前的上限比较",
    "按买入成交日分段，首仓与加仓合计。资金上限与风险上限在ATR%等于5%时相等。现金缩量可与前两者重叠。C执行旧规则，故不分配至双限档的限制来源。",
    spec
    + "fills:买入笔数:n:14 median_atr_pct:中位ATR%:p:15 atr_ge_5:ATR%达5%:n:15 capital_limit:资金先限:n:13 risk_limit:风险先限:n:13 cash_reduced:现金缩量:n:13 mean_risk_pct:平均风险:q:15 max_risk_pct:最大风险:q:15 mean_cost_pct:平均占资:p:15 over_first_fill:超首仓实得:n:15",
    [q for q in ordered("limits") if q["scope"] == "all"],
)
sheet(
    "委托与现金",
    "逐笔申请的直接结果",
    "行业、相关、两者拦截分列且互斥。拦截优先于现金测试。申请可多次发生。加仓拒单中，卖后不足指卖出后已经无力买一手，新开耗尽指当日新开仓后才不足。",
    spec
    + "first_attempts:首仓申请:n:13 first_fill:首仓成交:n:13 first_cash:首仓缺钱:n:13 industry_only:仅行业:n:13 corr_only:仅相关:n:13 both:两者:n:13 gated_affordable:可买但拦截:n:15 add_fills:加仓成交:n:13 add_cash:加仓缺钱:n:13 pre_short:卖后不足:n:14 new_crowd:新开耗尽:n:14 earlier_add:先加耗尽:n:14",
    accounts,
)
sheet(
    "首仓挤出",
    "同股同日首仓配对",
    "原方案到新方案。失去按新账户的直接原因分类。新增中原现金不足说明原账户当日实际拒单。参考赢家按固定首次入场日判断。",
    "key:选股:t:15 base:原方案:t:15 test:新方案:t:15 period:区间:t:16 same:共同:n:13 lost:失去:n:13 lost_cash:现金拒绝:n:13 lost_gate:规则拦截:n:13 lost_held:已持有:n:13 added:新增:n:13 added_base_cash:原现金不足:n:15 winner_lost:失去赢家:n:14 winner_added:新增赢家:n:14",
    rows("switches"),
)
wins = rows("winners")
for t in wins:
    if t["status"] == "full":
        t["status"] = "足额成交"
    for col in ("amount", "pnl", "add_pnl"):
        if t[col]:
            t[col] = float(t[col]) / 10000
sheet(
    "逐笔大赢家",
    "40次独立事件 × 10个账户",
    "实际首次成交日不匹配则留空。其后入场不回填首次捕获。金额为万元。净利润含交易费用、滑点和公司行动。加仓分摊采用交易的实际退出时点。",
    "key:选股:t:15 arm:方案:t:15 symbol:股票:t:16 entry:参考买点:t:16 ref_day50:参考达标:t:16 status:首次状态:t:17 levels:层数:n:13 day50:实际达标:t:16 exit:实际退出:t:16 amount:投入:m:15 pnl:净利润:m:14 add_pnl:加仓分摊:m:14 later:其后入场:t:16",
    wins,
)
dest = ROOT / "ATR.xlsx"
bk.save(dest)
test = load_workbook(dest, read_only=True)
assert [w.max_row - 4 for w in test.worksheets] == [20, 20, 20, 20, 20, 16, 400]
test.close()
print("7 tables verified")
