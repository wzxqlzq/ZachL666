"""Prepare a compact reconciliation workbook and independent aggregates from exported ledger rows."""

from common import args, close, read
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def main():
    run = args().run
    metrics = read(run / "summary.csv")
    adds = read(run / "additions.csv")
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = "cn_size · 风险梯度与持仓分散"
    wb.properties.creator = "cn_size"
    colors = ["13334C", "006D70", "076B8D"]
    names = {
        "finite": "有限",
        "credit": "借款",
        "0": "不加仓",
        "1": "阶梯",
        "2022+": "2022 年起",
        "full": "全期",
        "risk_limited": "风险限制",
        "cash_limited": "现金限制",
    }

    def sheet(title, note, fields, rows, pin=2):
        ws = wb.create_sheet(title)
        ws.sheet_view.showGridLines = False
        theme = colors[(len(wb.worksheets) - 1) % 3]
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.tabColor = theme
        ws.freeze_panes = get_column_letter(pin + 1) + "4"
        ws.auto_filter.ref = f"A3:{get_column_letter(len(fields))}{len(rows) + 3}"
        for i, txt in [(1, "CN_SIZE   /   " + run.name + "      " + title), (2, note)]:
            ws.merge_cells(
                start_row=i, end_row=i, start_column=1, end_column=min(len(fields), 10)
            )
            c = ws.cell(i, 1, txt)
            c.fill = PatternFill("solid", fgColor=theme if i == 1 else "DCEFF0")
            c.font = Font(
                name="Microsoft YaHei",
                bold=i == 1,
                size=14 if i == 1 else 10,
                color="FFFFFF" if i == 1 else "153750",
            )
            c.alignment = Alignment(vertical="center", indent=1)
            ws.row_dimensions[i].height = 29 if i == 1 else 23
        for j, f in enumerate(fields, 1):
            label, key, kind = f
            c = ws.cell(3, j, label)
            c.font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor=theme)
            c.alignment = Alignment(horizontal="center", vertical="center")
            ws.column_dimensions[get_column_letter(j)].width = max(
                16, 2 * len(label) + 5, 19 if kind == "m" else 0
            )
        ws.row_dimensions[3].height = 25
        fmts = {
            "p": "0.00%",
            "n": "#,##0",
            "m": "#,##0.00",
            "v": "0.000000",
            "r": "0.000%",
            "d": "0.000",
        }
        for i, r in enumerate(rows, 4):
            for j, (label, k, kind) in enumerate(fields, 1):
                v = r[k]
                if v != "":
                    if kind == "s":
                        v = "足额" if k == "reason" and v == "full" else names.get(v, v)
                    else:
                        v = float(v) / (100 if kind in ("p", "r") else 1)
                c = ws.cell(i, j, v)
                if kind in fmts:
                    c.number_format = fmts[kind] + ";[Red](" + fmts[kind] + ");0"
                c.font = Font(
                    name="Microsoft YaHei",
                    size=10,
                    bold=k in ("shares", "mean_effective", "sharpe", "delta_sharpe"),
                    color="14384D",
                )
                c.fill = PatternFill(
                    "solid",
                    fgColor="D8F2E9"
                    if k in ("shares", "mean_effective", "delta_sharpe")
                    else "F0F5F9"
                    if i % 2 == 0
                    else "FFFFFF",
                )
                c.alignment = Alignment(
                    horizontal="center" if kind == "s" else "right", vertical="center"
                )
            ws.row_dimensions[i].height = 19

    def fields(spec):
        return [f.split("/") for f in spec.split()]

    for r in metrics:
        r["cash_mode"] = "有限" if r["cash_mode"] == "finite" else "借款"
        r["ladder"] = "阶梯" if r["ladder"] == "1" else "不加仓"
    m = sorted(
        metrics,
        key=lambda r: (
            r["period"] != "2022+",
            r["cash_mode"] != "有限",
            -float(r["risk_pct"]),
            r["ladder"] == "阶梯",
        ),
    )
    head = "区间/period/s 方案/scheme/s 资金/cash_mode/s 首仓风险/risk_pct/r 方式/ladder/s "
    sheet(
        "账户表现",
        "2022 年起承接各自年末持仓与净值。年化和夏普按 252 日计算，金额均为元。U 组为零息无限借款诊断。",
        fields(
            head
            + "期末净权益/final_equity/m 年化/annual_pct/p 夏普/sharpe/d 最大回撤/max_drawdown_pct/p 累计收益/return_pct/p 年化波动率/vol_pct/p 期初净权益/start_equity/m 净损益/net_pnl/m 平均仓位/usage_pct/p 回撤高点/dd_peak/s 回撤低点/dd_trough/s"
        ),
        m,
    )
    sheet(
        "每日分散度均值",
        "持股数取全日均值。有效持股数和股票内部占比按有仓日平均。占净权益的比例取全部交易日平均。",
        fields(
            head
            + "持股数/mean_holdings/d 有效持股数/mean_effective/d 股票内第一/stock_top1_pct/p 股票内前三/stock_top3_pct/p 第一占净值/top1_equity_pct/p 前三占净值/top3_equity_pct/p 仓位/usage_pct/p 单股最高占净值/max_top1_equity_pct/p 单股过半日/days_top1_gt50/n 有仓日数/invested_days/n 有仓日持股数/mean_invested_names/d 含空仓有效数/mean_effective_all/d"
        ),
        m,
    )
    sheet(
        "同风险差额",
        "阶梯减同风险无加仓。收益与回撤差为百分点，回撤差为正代表变浅。有效持股数按有仓日算。",
        fields(
            "区间/period/s 阶梯/scheme/s 对照/control/s 年化差/delta_annual_pct/d 夏普差/delta_sharpe/d 回撤差/delta_max_drawdown_pct/d 累计收益差/delta_return_pct/d 首层贡献差/delta_pp1/d 加仓贡献/delta_add_pp/d 仓位差/delta_usage_pct/d 持股数差/delta_mean_holdings/d 有效持股数差/delta_mean_effective/d"
        ),
        read(run / "pairs.csv"),
    )
    sheet(
        "资金约束",
        "首单和资金全拒按信号日统计。实际成交、缩量及加仓按执行日统计。首笔小于 1% 按首笔金额除以信号日净权益。",
        fields(
            head
            + "首单/first_orders/n 现金全拒/cash_reject/n 全拒率/reject_pct/p 首笔成交/first_fills/n 首笔缩量/first_partial/n 首笔不足1%/first_tiny/n 加仓尝试/add_attempts/n 加仓成交/add_fills/n 加仓全拒/add_cash_reject/n 加仓缩量/add_partial/n 加仓金额/add_value/m"
        ),
        m,
    )
    sheet(
        "借款诊断",
        "负现金作为负债，从股票市值中扣除。无利息、无强平。最高仓位和最大借款各自按日收盘取最大值。",
        fields(
            head
            + "仓位均值/usage_pct/p 仓位峰值/max_usage_pct/p 峰值日期/max_usage_day/s 借款天数/debt_days/n 平均借款/mean_debt/m 最高借款/max_debt/m 期末借款/end_debt/m 期末净权益/final_equity/m 最低净权益/min_equity/m"
        ),
        [r for r in m if r["cash_mode"] == "借款"],
    )
    sheet(
        "加仓清单",
        "按方案、成交日期、代码排列。股数只含新增层。价格含滑点，金额单位为元，未退出持仓按末日收盘盯市。",
        fields(
            "方案/scheme/s 日期/date/s 股票/symbol/s 层级/layer/n 股数/shares/n 风险/risk_pct/r 首买日/entry/s 信号日/signal/s 层上限/requested/n 成交价/price/v 统一止损/new_stop/v 固定N/N/v 买前现金/cash_before/m 买后现金/cash_after/m 金额/amount/m 佣金/commission/m 退出日/exit/s 净损益/pnl/m 后段损益/post2021/m"
        ),
        adds,
        3,
    )
    sheet(
        "各层贡献",
        "贡献为百分点，含未退出持仓和跨期净损益。各层成交次数只统计实际执行日落在区间内的交易。",
        fields(
            "区间/period/s 方案/scheme/s 层级/level/n 成交笔数/fills/n 累计金额/amount/m 净损益/net_pnl/m 跨期损益/carry_net/m 贡献/contribution_pp/d"
        ),
        read(run / "layers.csv"),
    )
    path = run / "diversification.xlsx"
    assert not path.exists()
    wb.save(path)
    ck = load_workbook(path, read_only=True, data_only=True)
    got = list(ck["加仓清单"].iter_rows(min_row=4, max_col=5, values_only=True))
    expected = [
        (r["scheme"], r["date"], r["symbol"], int(r["layer"]), int(r["shares"]))
        for r in read(run / "fills.csv")
    ]
    assert got == expected
    table = list(ck["账户表现"].iter_rows(min_row=4, values_only=True))
    assert len(table) == 32
    for r, v in zip(m, table, strict=True):
        for j, key, den in [
            (5, "final_equity", 1),
            (6, "annual_pct", 100),
            (7, "sharpe", 1),
            (8, "max_drawdown_pct", 100),
        ]:
            close(float(r[key]) / den, v[j])
    ck.close()
    print(
        "verified all summary cells for equity and performance and",
        len(got),
        "new layer fills",
    )


if __name__ == "__main__":
    main()
