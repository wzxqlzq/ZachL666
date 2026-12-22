"""Prepare a compact reconciliation workbook and independent aggregates from exported ledger rows."""

from common import args, close, read
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def main():
    run = args().run
    metrics = read(run / "summary.csv")
    adds = [
        r
        for r in read(run / "buy_sizing.csv")
        if r["side"] == "ADD" and int(r["shares"])
    ]
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = "cn_size · 逐层定仓与 ATR"
    wb.properties.creator = "cn_size"
    colors = ["13334C", "006D70", "076B8D"]
    names = {
        "2022+": "2022 年起",
        "full": "全期",
        "capital": "金额上限",
        "cash": "可用现金",
        "risk": "风险预算",
        "signal": "首单申请",
        "original": "原申请量",
        "equal": "并列",
        "ALL": "合计",
        "BUY": "首仓",
        "ADD": "加仓",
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
                16, 2 * len(label) + 5, 19 if kind in ("m", "s") else 0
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

    m = sorted(metrics, key=lambda r: r["period"] != "2022+")
    head = "区间/period/s 方案/scheme/s 风险上限/risk_pct/p 资金上限/cap_pct/p "
    sheet(
        "账户表现",
        "F0500L 为原阶梯。主方案 R050_C050。2022 年起承接 2021 年末权益和持仓，金额单位为元。",
        fields(
            head
            + "期初权益/start_equity/m 期末权益/final_equity/m 年化/annual_pct/p 夏普/sharpe/d 最大回撤/max_drawdown_pct/p 累计收益/return_pct/p 波动/vol_pct/p 加仓笔数/add_fills/n 首仓拒单率/reject_pct/p 加仓拒单率/add_reject_pct/p 回撤高点/dd_peak/s 回撤低点/dd_trough/s"
        ),
        m,
    )
    sheet(
        "集中度与现金",
        "股数、仓位及现金按全体交易日平均。有效数及股票内部占比按有仓日平均。成交后单股按 P 与前收权益计算。",
        fields(
            head
            + "持股数/mean_holdings/d 有效数/mean_effective/d 第一大/stock_top1_pct/p 前三/stock_top3_pct/p 仓位/usage_pct/p 平均现金比/cash_pct/p 平均现金/mean_cash/m 现金过半日/cash_over50_days/n 有拒单日/cash_rejection_days/n 拒单日现金比/cash_on_reject_days_pct/p 收盘单股峰值/max_top1_equity_pct/p 峰值日/max_top1_day/s 峰值股/max_top1_symbol/s 买后单股峰值/peak_at_buy_pct/p 买后峰值日/peak_buy_day/s 买后峰值股/peak_buy_symbol/s"
        ),
        m,
    )
    sheet(
        "逐层风险",
        "ATR% 为固定 N 除以含滑点买价。每层名义风险为买入股数乘 2N 除以前一交易日收盘净权益。",
        fields(
            head
            + "临界ATR/atr_threshold_pct/r 有效单/valid_buys/n 成交/filled_buys/n 计划金额限/plan_cap/n 计划风险限/plan_risk/n 金额限成交/actual_cap/n 风险限成交/actual_risk/n 现金缩量/cash_reduced/n 现金全拒/first_and_add_rejects/n 成交平均ATR/mean_atr_pct/r 每层平均金额/mean_layer_pct/r 每层最大金额/max_layer_pct/r 每层平均风险/mean_risk_used_pct/r 每层最大风险/max_risk_used_pct/r 超首仓实得/adds_above_first/n 超首单申请/adds_above_orig/n"
        ),
        m,
    )
    spec = "区间/period/s 方案/scheme/s 类型/side/s 波动区间/atr_band/s 有效单/eligible/n 成交/fills/n 计划金额限/plan_capital/n 计划风险限/plan_risk/n 整手相同/same_lot/n 现金全拒/reject_cash/n 现金缩量/final_cash/n 金额限成交/final_capital/n 风险限成交/final_risk/n 原申请成交/final_original/n 平均金额比/mean_layer_pct/r 平均风险比/mean_risk_used_pct/r 成交额/amount/m 该期买入损益/pnl_from_period_buys/m"
    sheet(
        "约束明细",
        "按执行日统计首单及加仓。计划先比较连续股数，实际成交分类再考虑首单上限、整手与现金。",
        fields(spec),
        read(run / "constraints.csv"),
    )
    sheet(
        "ATR分段",
        "区间以百分数为单位，左闭右开。损益只含期内买入的层，跨期存量另见分层贡献。",
        fields(spec),
        [r for r in read(run / "atr_bands.csv") if int(r["eligible"])],
    )
    sheet(
        "分层贡献",
        "收益贡献单位为百分点，含上年底持有至本段的持仓变化及期末浮盈亏。",
        fields(
            "区间/period/s 方案/scheme/s 层级/level/n 成交次数/fills/n 成交额/amount/m 损益/net_pnl/m 其中跨期/carry_net/m 贡献/contribution_pp/d"
        ),
        read(run / "layers.csv"),
    )
    sheet(
        "加仓清单",
        "核对 add_fills.csv 前五列。金额单位为元，股数单位为股。股价和止损均与对应交易日单位一致。",
        fields(
            "方案/scheme/s 日期/date/s 股票/symbol/s 层级/layer/n 股数/shares/n 首买日/first_date/s 信号日/signal/s 前收权益/E/m 固定N/N/v 买入价/P/v ATR占比/atr_pct/r 首申股数/original_signal_shares/n 首仓实得/first_filled/n 资金股数/capital_shares/n 现金股数/cash_shares/n 计划股数/target/n 实际限制/actual_limit/s 统一止损/stop/v 现金余额/cash_after/m 买入金额/amount/m 费用/commission/m 层损益/pnl/m"
        ),
        adds,
        3,
    )
    path = run / "dual.xlsx"
    assert not path.exists()
    wb.save(path)
    ck = load_workbook(path, read_only=True, data_only=True)
    got = list(ck["加仓清单"].iter_rows(min_row=4, max_col=5, values_only=True))
    expected = [
        (r["scheme"], r["date"], r["symbol"], int(r["layer"]), int(r["shares"]))
        for r in read(run / "add_fills.csv")
    ]
    assert got == expected
    table = list(ck["账户表现"].iter_rows(min_row=4, values_only=True))
    assert len(table) == 12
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
