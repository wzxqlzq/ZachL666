"""Offline report and audit zip for the family comparison."""

from pathlib import Path
from argparse import ArgumentParser
from zipfile import ZipFile, ZIP_DEFLATED
import json
from shutil import copyfileobj
from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import ColorScaleRule
from studies.manage import digest
from .grid_summary import W, S, H, YEARS, CHECKS, validate, verify, consolidate
from .atr_report import sheet, CNY, INT, PCT, DEC


def xlsx(path, methods, acc, summary, profiles, events, paired):
    wb = Workbook()
    wb.remove(wb.active)
    meta = {r["design"]: r for r in summary}

    def x(k, w="all", s="through", h="intraday"):
        return acc[w, s, h, k]

    def name(k):
        return methods[k]["name"]

    def fmt(r, fields):
        return [r[t] for t in fields.split()]

    def tint(ws, letters):
        for letter in letters:
            ws.conditional_formatting.add(
                f"{letter}5:{letter}{ws.max_row}",
                ColorScaleRule(
                    start_type="min",
                    start_color="FBE4D7",
                    mid_type="num",
                    mid_value=0,
                    mid_color="FFFFFF",
                    end_type="max",
                    end_color="97DBCA",
                ),
            )

    keys = sorted(methods, key=lambda k: -x(k)["end"])
    who = [("分类", 16, None), ("做法", 21, None)]
    how = [("时段", 15, None), ("盘中条件", 13, None), ("执行", 14, None)]

    def ident(k):
        return [methods[k]["group"], name(k)]

    def info(r):
        return [W.get(r["window"], r["window"]), S[r["scenario"]], H[r["method"]]]

    notes = [
        (
            "样本",
            "601288.SSE。2017 年 1 月 3 日至 2026 年 12 月 16 日，2,417 个交易日。100 万元起步。所有方案均为历史筛查，前后两段各自独立起算。",
        ),
        (
            "怎么比较",
            "先看穿一分主表。用全仓直接复投衡量机会成本，再用各方法同等建仓预算的静态复投账户衡量交易贡献。全期、前段、后段分列。",
        ),
        (
            "重点结果",
            "三日分批复投每次只改变派息后的买入节奏。比较直接复投、第五日复投与分档低吸，逐次派息表保留五个交易日窗口的实际表现。",
        ),
        (
            "分批规则",
            "将税前现金分红加原建仓余款，到账日和随后两个交易日 10 点分别用可用余额的三分之一、二分之一、全部买整手，按当时价上浮 2% 设买入限价，未用完留至下一次派息。",
        ),
        (
            "成交",
            "30 分钟形成信号，10 点之后至 14:30 用 5 分钟行情核验。穿一分为买低卖高一分才认定成交，按限价或更好开盘价成交。各半为两个 50 万账户各自计费。",
        ),
        (
            "资金与持仓",
            "普通网格首仓预算 90%，默认每边三档，一档初始价差约 1%，每档按初始本金 1/30 定股数。只卖隔夜可用股。反 T 及股息策略用全部预算建仓。档价在除息日扣息。",
        ),
        (
            "费税",
            "沿用交割单估算佣金万 0.84，每笔至少 5 元，历史过户费及卖出印花税，额外滑点为零。股息按税前，未建模个人红利税、排队、真实盘口容量或冲击。",
        ),
        (
            "折算股数",
            "实持股数加期末余款按收盘价扣买费可买的百股整手数。未强制买入或平仓。独立分账分别向下取整。",
        ),
        (
            "双机制",
            "次日开盘执行盘中日末净变化。基础按涨停价预留，保护版按参考价上浮 2% 且不越涨停预留，均按实际开盘价成交。红利按各自余额。日内抵消的委托不延至次日。",
        ),
        (
            "风险排序",
            "按每个时段、成交条件及机制分别计算年化净夏普，最大回撤未超过 30% 的主动方法参与排名。夏普使用日净收益、零无风险利率、252 日折年。",
        ),
        (
            "稳定性",
            "年初重启每年单独从现金开始。连续分年不重置持股。滚动 36 个月比较月末到账户月末的区间收益，共 83 个重叠窗口。2026 年数据未满一年。",
        ),
        (
            "归因",
            "持有涨跌是隔夜股数乘收盘价格变动。成交至收盘是当日每笔净买股数乘收盘价减成交价的差。两项加股息减费税与净利润逐日核对。",
        ),
        (
            "局限",
            "固定网格可能在单边上涨时卖完三档，长期持有现金。追加的五种仓位与动态规则单列来源。规则按类型指定，不作参数搜索。并列收益可能来自相同成交。",
        ),
    ]
    sheet(
        wb,
        "阅读说明",
        "农业银行   /   阶梯交易方法比较",
        "35 种交易规则  ·  4 个对照  ·  3 种成交条件  ·  两种次日竞价核验",
        [("主题", 20, None), ("口径与限制", 106, None)],
        notes,
        "B5",
    )
    rows = []
    for k in keys:
        q = x(k)
        rows.append(
            ident(k)
            + [
                q["total"],
                x(k, "pre")["total"],
                x(k, "post")["total"],
                q["net_drip"],
                q["eq_drip"],
                q["drawdown"],
                q["sharpe"],
                q["rank"],
                q["exposure"],
                q["fills"],
                q["fees"],
                q["net_base"],
                name(q["base"]),
                meta[k]["year_wins"],
                meta[k]["ties"],
                q["wins36"],
            ]
        )
    ws = sheet(
        wb,
        "穿一分主表",
        "01   全部方法   /   盘中穿一分",
        "按全期末净值排序。三段均为各自累计收益。相对复投为净权益差与折算股数差，正数代表领先。成交笔数包括底仓和红利。",
        who
        + [
            ("全期收益", 14, PCT),
            ("2017–22", 14, PCT),
            ("2023 起", 14, PCT),
            ("较复投 元", 18, CNY),
            ("较复投 股", 15, INT),
            ("最大回撤", 14, PCT),
            ("净夏普", 11, DEC),
            ("夏普排名", 13, INT),
            ("平均仓位", 14, PCT),
            ("总成交笔", 13, INT),
            ("费税 元", 14, CNY),
            ("较同预算 元", 18, CNY),
            ("预算对照", 19, None),
            ("年度胜/10", 13, INT),
            ("年度并列", 12, INT),
            ("滚动胜/83", 14, INT),
        ],
        rows,
    )
    tint(ws, "FG")
    sheet(
        wb,
        "方法目录",
        "02   方法及实施方式",
        "以每种规则为单位。波动、档距、持仓方式等均为事先约定的一种实现。A 为首轮，B 为补充，参照组不参与排名。",
        who + [("组别", 11, None), ("预算对照", 19, None), ("规则摘要", 87, None)],
        [
            ident(k)
            + [
                "对照" if k in CHECKS else ("B" if i >= 34 else "A"),
                name(r["control"]),
                r["detail"],
            ]
            for i, (k, r) in enumerate(methods.items())
        ],
    )
    rows = []
    for k in keys:
        for w in W:
            rows.append(
                ident(k)
                + [W[w]]
                + [x(k, w, s)["net_drip"] for s in S]
                + [x(k, w, s)["eq_drip"] for s in S]
                + [x(k, w, s)["net_base"] for s in S]
            )
    ws = sheet(
        wb,
        "成交敏感性",
        "03   对成交假设敏感吗",
        "同一时段和相同成交条件的对照。各半情景独立起账，最低佣金和整手约束分别生效。",
        who
        + [("时段", 13, None)]
        + [
            (S[s] + suffix, 17, fmt)
            for suffix, fmt in ((" 元", CNY), (" 股", INT), (" 较同预算", CNY))
            for s in S
        ],
        rows,
    )
    tint(ws, "DEF")
    rows = []
    for k in keys:
        data = meta[k]
        rows.append(
            ident(k)
            + [
                data["year_wins"],
                data["ties"],
                data["year_base_wins"],
                data["median_year"],
            ]
            + [x(k, y)["net_drip"] for y in YEARS]
        )
    ws = sheet(
        wb,
        "年初重启",
        "04   同一方法从不同年份的首日启动",
        "每年本金重置为 100 万元，只做当年。单元格为盘中穿一分较直接复投净权益差，单位元。2026 年截止 12 月 16 日。",
        who
        + [
            ("胜复投", 11, INT),
            ("持平", 10, INT),
            ("胜同预算", 12, INT),
            ("差额中位 元", 17, CNY),
        ]
        + [(y, 15, CNY) for y in YEARS],
        rows,
    )
    tint(ws, "GHIJKLMNOP")
    p = {
        (r["design"], r["period"]): r
        for r in profiles
        if r["scenario"] == "through" and r["span"] == "year"
    }
    sheet(
        wb,
        "连续分年",
        "05   同一账户跨年持有",
        "按上期末净值计算本期收益，年初不重置。分段收益不能与独立起算的前后两段直接相加。",
        who + [(y, 14, PCT) for y in (*YEARS, "2017–22", "2023 起")],
        [
            ident(k) + [p[k, y]["total"] for y in (*YEARS, "first", "second")]
            for k in keys
        ],
    )
    sheet(
        wb,
        "逐次股息",
        "06   股息到账后五个交易日",
        "账户窗口收益从到账前一日收盘起算，至第五日收盘。差值以基点计，1 基点为 0.01 个百分点。成本为买入手续费计入后的平均每股付出。",
        [
            ("到账日", 16, None),
            ("第五日", 16, None),
            ("直接复投", 14, PCT),
            ("三日分批 bp", 16, CNY),
            ("分档低吸 bp", 16, CNY),
            ("第五日 bp", 15, CNY),
        ]
        + [
            (name(k) + " 元", 21, "0.0000")
            for k in ("drip", "divtime", "divgrid", "delay")
        ]
        + [("分批笔数", 13, INT), ("低吸笔数", 13, INT), ("实持股差", 13, INT)],
        [
            [r["day"], r["end"], r["drip_r"]]
            + [r[k + "_excess"] * 10000 for k in ("divtime", "divgrid", "delay")]
            + [r[k + "_cost"] for k in ("drip", "divtime", "divgrid", "delay")]
            + [
                r["divtime_fills"],
                r["divgrid_fills"],
                r["divtime_end_shares"] - r["drip_end_shares"],
            ]
            for r in events
        ],
    )
    sheet(
        wb,
        "持仓与归因",
        "07   净利润从哪里来",
        "盘中穿一分。期末净利润等于持有涨跌加成交到收盘、加股息、减费用。已平档、开放档只适用于按档配对的方法。",
        who
        + [
            ("时期", 13, None),
            ("期末权益", 19, CNY),
            ("持有涨跌", 18, CNY),
            ("成交到收盘", 17, CNY),
            ("现金股息", 17, CNY),
            ("费税", 15, CNY),
            ("首仓股", 14, INT),
            ("红利及余款买股", 19, INT),
            ("其他净买股", 15, INT),
            ("实持股", 14, INT),
            ("现金 元", 17, CNY),
            ("折算股", 14, INT),
            ("已平档", 11, INT),
            ("开放档", 11, INT),
            ("最长天数", 13, INT),
        ],
        [
            ident(k)
            + [W[w]]
            + fmt(
                x(k, w),
                "end holding execution dividend fees core reinvested net_shares shares cash equiv closed open_slots longest",
            )
            for k in keys
            for w in W
        ],
    )
    sheet(
        wb,
        "竞价配对",
        "08   次日基础竞价与上浮 2%",
        "两版均使用实际开盘价成交。较复投差额采用各自相同执行口径的复投对照。仅比较当期完整账户。",
        who
        + [
            ("时段", 14, None),
            ("信号来源", 13, None),
            ("基础收益", 14, PCT),
            ("上浮收益", 14, PCT),
            ("收益差", 13, PCT),
            ("基础较复投", 17, CNY),
            ("上浮较复投", 17, CNY),
            ("较低夏普", 13, DEC),
            ("较深回撤", 13, PCT),
            ("基础排名", 12, INT),
            ("上浮排名", 12, INT),
        ],
        [
            ident(r["design"])
            + [W.get(r["window"], r["window"]), S[r["scenario"]]]
            + fmt(r, "auction guard02 delta vsA vsG low_sharpe worst rankA rankG")
            for r in paired
        ],
    )
    sheet(
        wb,
        "全部账户",
        "09   所有账户汇总",
        "复投与预算对照按同一时段、成交假设和执行机制匹配。未成交包含撤单。年度编号表示该年单独重启，2026 年不满全年。",
        who
        + how
        + [
            ("收益率", 14, PCT),
            ("回撤", 14, PCT),
            ("夏普", 12, DEC),
            ("排名", 11, INT),
            ("期末权益", 19, CNY),
            ("较复投 元", 17, CNY),
            ("较同预算 元", 17, CNY),
            ("折算股", 13, INT),
            ("较复投 股", 15, INT),
            ("成交笔", 12, INT),
            ("未成交", 12, INT),
            ("部分成交", 12, INT),
            ("缩量", 11, INT),
            ("资金受限等", 15, INT),
            ("超限价", 11, INT),
            ("同根双触", 12, INT),
            ("平均仓位", 14, PCT),
            ("成交额", 20, CNY),
            ("费税", 14, CNY),
        ],
        [
            ident(k)
            + info(r)
            + fmt(
                r,
                "total drawdown sharpe rank end net_drip net_base equiv eq_drip fills unfilled partial reduced blocked rejected ambiguity exposure turnover fees",
            )
            for (w, s, h, k), r in acc.items()
        ],
        "F5",
    )
    with path.open("xb") as stream:
        wb.save(stream)
    copy = load_workbook(path, read_only=True, data_only=True)
    for sh in copy:
        verify(
            sh.max_row == wb[sh.title].max_row
            and sh.max_column == wb[sh.title].max_column,
            sh.title,
        )
    verify(
        copy["穿一分主表"].max_row == 43 and copy["全部账户"].max_row == 2227,
        "Excel coverage",
    )
    verify(
        abs(copy["穿一分主表"]["C5"].value - x(keys[0])["total"]) < 1e-9, "Excel lead"
    )
    copy.close()


def html(path, source, methods, acc, summary):
    fields = "window scenario method design total end exposure shares cash equiv net_drip net_base eq_drip base dividend drawdown sharpe fills fees".split()
    rows = [{k: r[k] for k in fields} for r in acc.values() if r["window"] in W]
    verify(len(rows) == 1053, "display")
    data = json.dumps(
        dict(rows=rows, methods=methods, annual={r["design"]: r for r in summary}),
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    with path.open("x") as f:
        f.write(
            (source / "experiments" / "grid.html")
            .read_text()
            .replace("__GRID_DATA__", data)
        )


def deliver(a):
    from subprocess import run

    verify(
        a.root.parent.resolve() == a.base.resolve()
        and a.out == Path("/mnt/data/cn_rollsix") / a.root.name,
        "locations",
    )
    primary, extra = validate(a.base, a.root)
    verify(digest(primary / "quality.csv") == digest(extra / "quality.csv"), "data")
    methods, acc, summary, profiles, events, pairs = consolidate(primary, extra, a.root)
    print(
        "Both cold starts plus full vs DRIP",
        [r["design"] for r in summary if r["cash_and_shares"]],
        flush=True,
    )
    print(
        "Both opening methods on three periods",
        [r["design"] for r in summary if r["both_opens"]],
        flush=True,
    )
    x, h, z = [
        a.root / name
        for name in ("ABC_Grids.xlsx", "ABC_Grids.html", "ABC_Grids_audit.zip")
    ]
    source = a.root / "source"
    html(h, source, methods, acc, summary)
    run(["node", str(source / "validation" / "grid_view.js"), str(h)], check=True)
    xlsx(x, methods, acc, summary, profiles, events, pairs)
    with ZipFile(z, "x", compression=ZIP_DEFLATED, compresslevel=3) as ar:
        for folder in (primary, extra):
            for item in sorted(folder.rglob("*")):
                rel = item.relative_to(folder)
                if item.is_file() and rel.parts[0] not in {"tmp", "lab"}:
                    ar.write(item, Path(folder.name) / rel)
        for f in sorted(a.root.glob("*.csv")):
            ar.write(f, "summary/" + f.name)
        for name in (
            "grid_pins.json",
            "grid_family_plan.md",
            "publish_grid.sh",
            "experiments/grid_summary.py",
            "experiments/grid_report.py",
            "experiments/grid.html",
            "validation/grid_view.js",
        ):
            ar.write(source / name, "publish/" + name)
    with ZipFile(z) as ar:
        verify(ar.testzip() is None, "archive")
        print("Audit entries", len(ar.namelist()), flush=True)
    a.out.mkdir(parents=True, exist_ok=False)
    for f in (x, h, z):
        dest = a.out / f.name
        with dest.open("xb") as out, f.open("rb") as inp:
            copyfileobj(inp, out)
        verify(digest(f) == digest(dest), "copy")
        print(f.name, digest(dest), flush=True)
    with (a.root / "SHA256SUMS").open("x") as out:
        for f in sorted(a.root.rglob("*")):
            if f.is_file() and f.relative_to(a.root).parts[0] not in {
                "export.log",
                "tmp",
                "SHA256SUMS",
            }:
                print(digest(f), str(f.relative_to(a.root)), sep="  ", file=out)


if __name__ == "__main__":
    p = ArgumentParser()
    for key in ("base", "root", "out"):
        p.add_argument("--" + key, type=Path, required=True)
    deliver(p.parse_args())
