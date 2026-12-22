"""Prepare a compact reconciliation workbook and independent aggregates from exported ledger rows."""

from math import fsum, sqrt
from statistics import mean, stdev

from common import args, close, read, save
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def checks(run):
    orders = read(run / "execution.csv")
    metrics = read(run / "metrics.csv")
    adds = read(run / "additions.csv")
    data = read(run / "positions.csv")
    rows = []
    for m in metrics:
        t = m["account"]
        x = float(m["start"])
        v = x
        peak = v
        dd = 0
        rates = []
        start, end = m["from_close"], m["to_close"]
        for r in read(run / "accounts" / t / "equity_curve.csv"):
            if start < r["time"][:10] <= end:
                w = float(r["equity"])
                rates.append(w / v - 1)
                v = w
                peak = max(peak, v)
                dd = min(dd, v / peak - 1)
        for key, y in [
            ("cumulative", 100 * (v / x - 1)),
            ("annual", 100 * ((v / x) ** (252 / len(rates)) - 1)),
            ("sharpe", mean(rates) * sqrt(252) / stdev(rates)),
            ("dd", 100 * dd),
        ]:
            close(y, float(m[key]))
        entries = [
            r
            for r in orders
            if r["side"] == "BUY" and r["account"] == t and start < r["signal"] <= end
        ]
        rej = sum(r["reason"] == "insufficient_cash" for r in entries)
        partial = [
            r
            for r in data
            if r["account"] == t and start < r["entry"] <= end and int(r["partial"])
        ]
        bucket = [
            r
            for r in orders
            if r["account"] == t
            and start < r["day"] <= end
            and r["side"] == "ADD"
            and r["reason"] == "insufficient_cash"
        ]
        blocked = sum(
            float(r["after_sells"]) < 100 * 1.0005 * float(r["price"]) for r in bucket
        )
        behind = (
            sum(
                float(r["after_sells"]) - float(r["new_cost"])
                < 100 * 1.0005 * float(r["price"])
                for r in bucket
            )
            - blocked
        )
        events = [r for r in adds if start < r["date"] <= end and t == "refill"]
        cols = dict(
            period=m["period"],
            account=t,
            signal_orders=len(entries),
            signal_rejects=rej,
            signal_reject_pct=100 * rej / len(entries),
            cash_add_reject=len(bucket),
            cash_below_one_before_new=blocked,
            cash_spent_by_new=behind,
            cash_spent_by_add=len(bucket) - blocked - behind,
            retry_success=sum(int(r["attempts"]) > 1 for r in events),
            one_lot=sum(int(r["shares"]) == 100 for r in events),
            partial_entries=len(partial),
        )
        if end == metrics[0]["to_close"] and t == "refill":
            cols.update(
                attempted_positions=sum(int(r["tries"]) > 0 for r in partial),
                never_sent=sum(int(r["tries"]) == 0 for r in partial),
                initial_close_success=sum(r["signal"] == r["entry"] for r in events),
                only_cash_fail=sum(
                    not r["add_day"]
                    and int(r["tries"]) > 0
                    and r["tries"] == r["cash_rejects"]
                    for r in partial
                ),
                pending_positions=sum(
                    not r["exit"] and not r["add_day"] for r in partial
                ),
            )
            close(
                fsum(float(r["add_pnl"]) for r in events),
                next(
                    float(x["add_pnl"])
                    for x in read(run / "attribution.csv")
                    if x["period"] == m["period"]
                ),
            )
        rows.append(cols)
    save(run / "diagnostics.csv", [{k: r.get(k, "") for k in rows[1]} for r in rows])
    return metrics, adds


def main():
    run = args().run
    metrics, adds = checks(run)
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = "cn_size · 部分成交后的补仓复核"
    wb.properties.creator = "cn_size"
    colors = ["13334C", "006D70", "076B8D"]
    names = {
        "base": "原账",
        "refill": "补仓",
        "2022+": "2022 年起",
        "full": "全期",
        "spring": "指定窗口",
        "inclusive": "含 4 月 8 日",
        "drawdown_base": "窗口峰谷",
        "cash_limited": "现金限制",
        "risk_limited": "风险限制",
        "insufficient_cash": "不足一手",
        "ex": "发生除权",
        "below_first": "低于首笔",
        "left_pool": "离开名单",
        "added": "已补入",
        "no_signal_closed": "无信号已退出",
        "no_signal_open": "无信号未退出",
        "ex_before_signal": "触发前已除权",
        "failed_attempts": "发单未成交",
        "common": "共同",
        "lost": "失去",
        "new": "新增",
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
            "d": "0.000",
        }
        for i, r in enumerate(rows, 4):
            for j, (label, k, kind) in enumerate(fields, 1):
                v = r[k]
                if v != "":
                    if kind == "s":
                        v = names.get(v, v)
                    else:
                        v = float(v) / (100 if kind == "p" else 1)
                c = ws.cell(i, j, v)
                if kind in fmts:
                    c.number_format = fmts[kind] + ";[Red](" + fmts[kind] + ");0"
                c.font = Font(
                    name="Microsoft YaHei",
                    size=10,
                    bold=k in ("shares", "add_pnl", "sharpe", "diff_pp"),
                    color="14384D",
                )
                c.fill = PatternFill(
                    "solid",
                    fgColor="D8F2E9"
                    if k in ("shares", "add_pnl", "diff_pp")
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

    sheet(
        "账户对照",
        "日收益按 252 日年化。金额单位为元，首笔缩量率按首笔成交数计算。窗口按起点收盘计。",
        fields(
            "区间/period/s 账户/account/s 累计收益/cumulative/p 年化/annual/p 夏普/sharpe/d 最大回撤/dd/p 起始权益/start/m 期末权益/end/m 期间净损益/pnl/m 平均仓位/usage/p 首笔笔数/buys/n 首笔缩量/partial/n 缩量比例/partial_pct/p 补单次数/attempts/n 补入次数/additions/n 峰值日/peak/s 谷底日/trough/s 佣金/commissions/m 滑点/slippage/m"
        ),
        metrics,
    )
    sheet(
        "实际补仓",
        "按成交日、代码升序。首笔价与补入价均含滑点。金额单位为元，空白卖出日表示以期末收盘盯市。",
        fields(
            "成交日/date/s 代码/symbol/s 补入股数/shares/n 名称/name/s 首笔日/entry/s 补单信号/signal/s 尝试次数/attempts/n 首笔计划/initial_requested/n 首笔已买/first/n 目标股数/target/n 风险可买/risk_limit/n 现金可买/cash_limit/n 限量原因/reason/s 首笔价/first_price/v 开盘价/open/v 补入价/fill_price/v 原止损/stop/v 补入金额/amount/m 补入佣金/commission/m 补前现金/cash_before/m 补后现金/cash_after/m 风险预算/budget/m 已用风险/risk/m 预算占比/used_risk_pct/p 持仓最高涨幅/peak_pct/p 卖出日/exit/s 首笔净损益/first_pnl/m 补入净损益/add_pnl/m 持仓净损益/position_pnl/m"
        ),
        adds,
        3,
    )
    sheet(
        "账户差额",
        "按股票与首笔日期匹配。贡献单位为百分点，金额单位为元。新开仓变化与补入部分分开归因。",
        fields(
            "区间/period/s 累计差额/diff_pp/d 首笔合计/first_pp/d 补入合计/add_pp/d 共同首笔/common_first_pp/d 新增首笔/new_first_pp/d 失去首笔/lost_first_pp/d 补入净损益/add_pnl/m 首笔损益差/first_pnl_diff/m 总净损益差/pnl_delta/m"
        ),
        read(run / "attribution.csv"),
        1,
    )
    sheet(
        "大赢家",
        "期内建仓且已平仓。最高涨幅相对首笔成交价，各档相互包含。贡献单位为百分点，金额单位为元。",
        fields(
            "区间/period/s 账户/account/s 涨幅门槛/level/p 已平仓/closed/n 达标笔数/trades/n 去重股票/names/n 首笔缩量/partial/n 补入笔数/added/n 首笔投入/first_cost/m 补入金额/add_cost/m 净利润/net/m 补入净损益/add_pnl/m 贡献/contrib/d"
        ),
        read(run / "winners.csv"),
    )
    sheet(
        "全部补单",
        "下一市场交易日一次有效。失效和零成交可重新触发，首笔后发生除权则终止资格。空白股数限制表示未进入定量步骤。",
        fields(
            "执行日/day/s 代码/symbol/s 首笔日/entry/s 信号日/signal/s 结果/reason/s 补入数量/filled/n 首笔股数/first_qty/n 剩余目标/requested/n 风险可买/risk_limit/n 现金可买/cash_limit/n 补前现金/cash_before/m 补后现金/cash_after/m 成交价/price/v 原止损/initial_stop/v 风险余额/remaining/m"
        ),
        read(run / "attempts.csv"),
    )
    sheet(
        "未补持仓",
        "一行一个首次现金缩量且未补入的持仓。末次失败只标记最后一张补单。空白退出日表示样本结束仍持仓。",
        fields(
            "代码/symbol/s 名称/name/s 买入日/entry/s 卖出日/exit/s 分类/outcome/s 末次失败/last_failure/s 尝试/tries/n 现金全拒/cash_rejects/n 除权日/ex/s 首笔计划/requested/n 首笔成交/first/n 符合前提日/eligible_closes/n 突破日/breakouts/n 最高涨幅/peak/p 净损益/net/m"
        ),
        read(run / "unfilled.csv"),
    )
    sheet(
        "持仓差额",
        "每个区间按贡献差额绝对值降序。按区间盯市，贡献单位为百分点，损益单位为元。",
        fields(
            "区间/period/s 代码/symbol/s 名称/name/s 首笔日/entry/s 退出日/exit/s 分类/group/s 补入日/add_day/s 原账净损益/base_first/m 补仓账首笔/refill_first/m 补入净损益/refill_add/m 首笔贡献差/first_pp/d 补入贡献/add_pp/d 合计差额/diff_pp/d"
        ),
        read(run / "matched.csv"),
    )
    path = run / "reconciliation.xlsx"
    assert not path.exists()
    wb.save(path)
    check = load_workbook(path, read_only=True, data_only=True)
    assert len(check.sheetnames) == 7
    got = list(check["实际补仓"].iter_rows(min_row=4, max_col=3, values_only=True))
    want = [(r["date"], r["symbol"], int(r["shares"])) for r in read(run / "fills.csv")]
    assert got == want
    print(
        len(got),
        "verified dates, symbols, shares and",
        len(metrics),
        "independent performance records",
    )
    check.close()


if __name__ == "__main__":
    main()
