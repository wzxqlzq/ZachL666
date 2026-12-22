"""Prepare a compact reconciliation workbook and independent aggregates from exported ledger rows."""

from math import fsum

from common import args, close, read, save
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def checks(run):
    m = read(run / "metrics.csv")
    add = read(run / "additions.csv")
    leg = {
        (t["account"], t["symbol"], t["day"]): t
        for t in read(run / "legs.csv")
        if int(t["level"]) >= 2
    }
    diag = []
    for a in add:
        t = leg.pop((a["account"], a["symbol"], a["day"]))
        assert (t["qty"], t["level"], t["entry"]) == (
            a["filled"],
            a["layer"],
            a["entry"],
        )
        for k, z in [
            ("price", "fill_price"),
            ("stop", "stop"),
            ("risk_pct", "net_pct"),
        ]:
            close(float(t[k]), float(a[z]))
        a.update(name=t["name"], exit=t["exit"], pnl=t["pnl"], post2021=t["post2021"])
        if a["account"] == "C_dyn" and a["reason"] == "risk_limited":
            no_limit = min(int(a["requested"]), int(a["cash_limit"]))
            omitted = no_limit - int(a["filled"])
            assert omitted > 0
            tr = next(
                r
                for r in read(run / "accounts/C_dyn/trades.csv")
                if r["symbol"] == a["symbol"] and r["entry_time"][:10] == a["entry"]
            )
            assert (
                tr["shares"] == tr["entry_shares"]
                and float(tr["dividends"]) == 0
                and tr["exit_time"]
            )
            saving = omitted * (
                float(a["fill_price"]) * 1.0005 - float(tr["exit_price"]) * 0.9995
            )
            close(saving, -float(t["pnl"]) * omitted / int(a["filled"]))
            diag.append(
                dict(
                    date=a["day"],
                    symbol=a["symbol"],
                    name=t["name"],
                    level=t["level"],
                    cash_only=no_limit,
                    bought=a["filled"],
                    avoided=omitted,
                    stop=t["stop"],
                    net_pct=t["risk_pct"],
                    freed_cash=omitted * float(t["price"]) * 1.0005,
                    direct_saving=saving,
                    exit=t["exit"],
                    whole_net=tr["net_pnl"],
                    seed=a["seed"],
                )
            )
    assert not leg
    save(run / "dynamic.csv", diag)
    save(run / "reconciliation.csv", add)
    print("direct marginal impact", fsum(r["direct_saving"] for r in diag))
    return m, add


def main():
    run = args().run
    metrics, adds = checks(run)
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = "cn_size · 盈利后的阶梯加仓"
    wb.properties.creator = "cn_size"
    colors = ["13334C", "006D70", "076B8D"]
    names = {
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
            "d": "0.000",
        }
        for i, r in enumerate(rows, 4):
            for j, (label, k, kind) in enumerate(fields, 1):
                v = r[k]
                if v != "":
                    if kind == "s":
                        v = "足额" if k == "reason" and v == "full" else names.get(v, v)
                    else:
                        v = float(v) / (100 if kind == "p" else 1)
                c = ws.cell(i, j, v)
                if kind in fmts:
                    c.number_format = fmts[kind] + ";[Red](" + fmts[kind] + ");0"
                c.font = Font(
                    name="Microsoft YaHei",
                    size=10,
                    bold=k in ("filled", "add_pnl", "sharpe", "diff_pp"),
                    color="14384D",
                )
                c.fill = PatternFill(
                    "solid",
                    fgColor="D8F2E9"
                    if k in ("filled", "add_pnl", "diff_pp")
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
        "C0、D0 为同首仓对照。C_dyn 只在 C 基础上限制净价差风险。2022 年起承接上年末持仓与权益。金额均为元。",
        fields(
            "区间/period/s 组别/account/s 期末权益/end/m 年化/annual/p 夏普/sharpe/d 最大回撤/dd/p 累计收益/cumulative/p 期初权益/start/m 净损益/pnl/m 加仓次数/adds/n 加仓净损益/add_pnl/m 峰值日期/peak/s 谷底日期/trough/s"
        ),
        metrics,
    )
    sheet(
        "同首仓差额",
        "测试组减对照组。收益、回撤、贡献均用百分点。回撤差额为正表示变浅。首层包含数量、入选交易和退出变化。",
        fields(
            "区间/period/s 测试组/account/s 对照组/control/s 年化差/annual/d 夏普差/sharpe/d 回撤差/dd/d 累计差额/cumulative/d 首层差/pp_1/d 二层差/pp_2/d 三层差/pp_3/d 四层差/pp_4/d 加仓贡献差/add_pp/d"
        ),
        read(run / "comparisons.csv"),
    )
    sheet(
        "逐笔加仓",
        "按账户、成交日和代码排列。股数为实际新增数量。空白退出日按期末盯市。金额为元，净风险为统一止损下全仓价差占首仓信号权益。",
        fields(
            "账户/account/s 日期/day/s 代码/symbol/s 新增股数/filled/n 层级/layer/n 名称/name/s 首仓日/entry/s 信号日/signal/s 限量原因/reason/s 层上限/requested/n 现金可买/cash_limit/n 固定N/N/v 前次买价/last/v 触发价/threshold/v 开盘价/open/v 买价/fill_price/v 原止损/old_stop/v 新止损/stop/v 净风险/net_pct/p 实际投入/amount/m 佣金/commission/m 买前现金/cash_before/m 买后现金/cash_after/m 退出日/exit/s 本层损益/pnl/m 后段损益/post2021/m"
        ),
        adds,
        3,
    )
    sheet(
        "分层贡献",
        "按区间实际成交计数，净损益含跨期盯市、公司行动和佣金。贡献单位为百分点。风险为买入后全仓净价差。",
        fields(
            "区间/period/s 账户/account/s 层级/level/n 成交次数/fills/n 缩量次数/partial/n 成交金额/amount/m 期间净损益/pnl/m 跨期部分/carried_pnl/m 本层贡献/pp/d 平均净风险/avg_net_pct/p 最高净风险/max_net_pct/p"
        ),
        read(run / "layers.csv"),
    )
    sheet(
        "现金与风险",
        "逐日权重以收盘市值除以权益。拒单率的分母为全部当期处理的首单。加仓按实际开盘执行日计数。",
        fields(
            "区间/period/s 账户/account/s 首单/new_orders/n 首笔成交/firsts/n 首笔缩量/first_partial/n 首单拒单率/new_reject_pct/p 加仓尝试/attempts/n 加仓成交/adds/n 加仓现金全拒/add_insufficient_cash/n 加仓现金缩量/add_cash_limited/n 加仓风险缩量/add_risk_limited/n 日均仓位/usage/p 日均第一/top1/p 日均前三/top3/p 最大单股/max_weight/p 过半天数/over50/n 加仓后净风险峰值/net_risk_max/p 超过1%笔数/over1/n"
        ),
        metrics,
    )
    sheet(
        "动态限制",
        "保持当次可用现金、成交价、后续退出不变，单算当次减量的影响。该数不能视为账户总差。",
        fields(
            "执行日/date/s 代码/symbol/s 名称/name/s 层级/level/n 原可买/cash_only/n 实买/bought/n 少买/avoided/n 释放现金/freed_cash/m 当笔少亏/direct_saving/m 退出日/exit/s 该持仓总损益/whole_net/m 首仓信号权益/seed/m"
        ),
        read(run / "dynamic.csv"),
    )
    sheet(
        "分股归因",
        "同一股票跨次交易合并。差额单位为百分点。按每个组对的差额绝对值降序。",
        fields(
            "区间/period/s 账户/account/s 对照/control/s 代码/symbol/s 名称/name/s 总贡献差/diff_pp/d 首层差/first_pp/d 加仓差/add_pp/d"
        ),
        read(run / "attribution.csv"),
    )
    path = run / "ladder.xlsx"
    assert not path.exists()
    wb.save(path)
    check = load_workbook(path, read_only=True, data_only=True)
    got = list(check["逐笔加仓"].iter_rows(min_row=4, max_col=5, values_only=True))
    want = [
        (r["account"], r["date"], r["symbol"], int(r["shares"]), int(r["layer"]))
        for r in read(run / "fills.csv")
    ]
    assert got == want
    print(len(got), "account, date, symbol, shares & layer records verified")
    check.close()


if __name__ == "__main__":
    main()
