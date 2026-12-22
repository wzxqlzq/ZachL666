"""Tables of paired results for a single numbered run. No strategy code runs here."""

import csv
import gzip
import json
import sys
from pathlib import Path

root = Path(sys.argv[2] if sys.argv[1] == "--run" else sys.argv[1]).resolve()
assert root.parent == Path("/root/ZachL666/results/cn_size") and root.name.isdecimal()


def read(k):
    with (root / f"{k}.csv").open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


out = [
    f"# cn_size/{root.name}　提高首仓比例与分层止损",
    (root / "discussion.md").read_text().strip(),
]


def table(rows, spec):
    cols = [x.split("/") for x in spec.split()]

    def fmt(row, c):
        v = row[c[1]]
        kind = c[-1] if len(c) == 3 else "s"
        if kind == "s":
            return str(v)
        if kind == "w":
            return f"{float(v) / 10000:,.2f}"
        if kind == "p":
            return f"{float(v):.2%}"
        if kind == "r":
            return f"{float(v):.3%}"
        if kind == "d":
            return f"{float(v) * 100:+.2f}"
        return f"{float(v):.{kind}f}"

    lines = [
        "| " + " | ".join(c[0] for c in cols) + " |",
        "|---" + "|---:" * (len(cols) - 1) + "|",
    ]
    lines.extend("| " + " | ".join(fmt(row, c) for c in cols) + " |" for row in rows)
    out.append("\n".join(lines))


out.append("## 账户和规则")
out.append(
    "U 表示统一上移止损，L 表示各层独立止损。E、T、H、K、B、S 的分层资金百分比分别是 5/5/5/5、8/6/4/2、10/5/3/2、12/4/2/2、15/5、20。US 只开首仓。总名义风险预算 1%，总买入金额上限 20%，按相同比例逐层分配，额度不结转。"
)
out.append(
    "取首笔信号日与执行前一交易日收盘权益较小值 E。N 为首笔信号 ATR20，经待单权息调整后固定。每层按 E 乘该层风险率除以 2N、E 乘该层金额上限除以含滑点买价、现金含佣金可买量取小，向下整百股。首仓另不超过该层信号申请量。首笔实际名义风险用 2N 乘实买股数除以 E，不含隔夜跳空。"
)
out.append(
    "沪深 300 冻结 R4_long 510 周名单。沿用收盘严格突破此前 55 日高点、前 20 日低点退出、0.5N 收盘门槛、仍在池且次开买价不低于最近实买价、除权息后停止加仓。卖出、新开、加仓分组依次按代码成交。佣金及滑点各单边 5 基点。U 按最高已成交层统一上移 2N 止损。L 在收盘不高于各自止损时次开只卖触发层，首层触发或通用退出清仓。首次减仓后永久停加。送转按总股数计，最大余数分配，并列时早层优先。原始高点与权益处理详见计划。"
)
out.append(
    "2017-01-03 至 2026-12-16，初始 1,000 万元。后段承接 2021 年末持仓与权益，重算区间回撤。按 252 个交易日年化，夏普使用日简单收益样本标准差与零无风险利率。最大回撤含区间期初权益。仅全期回撤幅度不超过 30% 的方案按全期夏普排序，滚动指标及 2022 年起结果不否决。"
)
order = [x["scheme"] for x in read("ranking")]
for t in read("summary"):
    if t["scheme"] not in order:
        order.append(t["scheme"])
for period, label in [("all", "全期"), ("post", "2022 年以来")]:

    def section(k):
        return sorted(
            (r for r in read(k) if r["period"] == period),
            key=lambda r: order.index(r["scheme"]),
        )

    out.append("## " + label + "　按全期顺序")
    table(
        section("summary"),
        "账户/scheme 期初万元/opening/w 期末万元/closing/w 年化/annual/p 夏普/sharpe/4 最大回撤/drawdown/p",
    )
    out.append("### 首仓和资金使用")
    out.append(
        "首仓实际金额和风险只对正成交首单等权。首仓全拒率以按信号日计的全部新开买单为分母，资金不足全拒为分子。平均仓位按每日收盘股票市值占净权益计算，包含空仓日。"
    )
    table(
        section("exposure"),
        "账户/scheme 首层金额上限/first_cap/p 首层预算/nominal/r 平均实投/first_weight/p 实际风险/first_risk/r 首仓成交/first_fills 全拒率/reject_rate/p 加仓/adds 部分退出/reductions 平均仓位/usage/p",
    )
    out.append("### 分散度")
    out.append(
        "日均持股含空仓日。有效持股按有仓日股票内部市值权重平方和的倒数逐日平均。第一及前三占股票市值，单股峰值占收盘净权益。"
    )
    table(
        section("exposure"),
        "账户/scheme 日均持股/names/2 有效持股/effective/2 第一/top1/p 前三/top3/p 最高单股/peak_name/p 峰值日/peak_date 代码/peak_symbol",
    )
    out.append("### 尾部及贡献")
    out.append(
        "以同股票同首买日合并各层。计入手续费、分红及期末持仓市值，跨期按边界盯市。按对期初净权益贡献排序，头尾各取 5% 向上整取。剔除前五笔为静态去掉五笔最大正贡献，未重新配置资金。日尾均值为最低 5% 日收益的均值。"
    )
    table(
        section("tails"),
        "账户/scheme 持仓段/trades 单侧笔数/tail_n 最差5%/worst5/p 最好5%/best5/p 中间90%/middle/p 合计/total/p 剔除前五笔/ex_top5/p 日尾均值/daily_es5/r",
    )
    out.append("### 相同预算下分层止损减统一止损")
    out.append(
        "夏普差为数值差，其余各项为百分点，回撤差为正表示变浅。共同持仓按股票和首买日配对，包含加仓和退出变化。独有持仓差为双方各自独有持仓的贡献之差。"
    )
    table(
        [
            r
            for r in section("paired")
            if r["scheme"][0] == "L" and r["scheme"][1] == r["reference"][1]
        ],
        "分层/scheme 统一/reference 夏普差/sharpe_diff/4 回撤差/dd_diff/d 累计差/total_diff/d 最差5%差/worst5_diff/d 最好5%差/best5_diff/d 中间差/middle_diff/d 共同持仓差/common_diff/d 独有持仓差/unique_diff/d",
    )
    out.append("### 滚动稳定性")
    out.append("逐日移动，窗口完全在区间内。各窗口大量重叠，分位数描述历史分布。")
    table(
        section("rolling"),
        "账户/scheme 窗口天数/window 窗口数/windows 正收益占比/positive/p 夏普中位/median/3 夏普十分位/q10/3 最差回撤/worst_drawdown/p 最差收益/min_return/p",
    )
v = sum((json.loads((root / f"verified{i}.json").read_text()) for i in range(3)), [])
out.append("## 核验与复现")
out.append(
    f"009 旧口径控制回放核对 2,417 个交易日和 1,304 笔成交。11 户独立逐股重建信号、委托队列、权益基数、止损、成本和权息。核对 {sum(r['orders'] for r in v):,} 笔执行或撤销委托、{sum(r['added'] for r in v):,} 笔加仓、{sum(r['reductions'] for r in v)} 次部分卖出，最大日净权益误差 {max(r['abs_error'] for r in v):.10f} 元。"
)
out.append(
    "summary.csv 的 all 与 post 分别为全期与后段，年化和回撤为小数。add_fills.csv 只含正股数加仓，层号从 2 起。add_detail.csv 另附持仓键、首买日、各层卖出日期、原因、股价与净损益。各方案目录下的压缩 orders、layers、actions、daily 为逐笔委托、逐层、权息和日账户，另列末日待单。positions.csv.gz 为合并到持仓的区间贡献。层级记录中 exit 为空表示尚未出售，sell 使用末日收盘估值。其余 CSV 的收益、权重、贡献、回撤均为小数。"
)
out.append(
    "使用 main 17e7de51d、cn_size/009、r4_v1、pit_cn_us_20261216 与 random_pit_weekly_v1 只读版本。原工作树按课题 README 另取编号复现。仅作历史样本比较，不更改前向冻结。"
)
with (root / "README.md").open("x") as f:
    f.write("\n\n".join(out) + "\n")

detail = []
for scheme in dict.fromkeys(x["scheme"] for x in read("summary")):
    with gzip.open(root / scheme / "layers.csv.gz", "rt", encoding="utf-8-sig") as f:
        for leg in csv.DictReader(f):
            if int(leg["layer"]) <= 1:
                continue
            key = "|".join((scheme, leg["symbol"], leg["entry"]))
            detail.append(
                dict(
                    scheme=scheme,
                    **{k: leg[k] for k in ("date", "symbol", "layer", "shares")},
                    key=key,
                    **{
                        k: leg[k]
                        for k in (
                            "entry",
                            "exit",
                            "reason",
                            "signal",
                            "price",
                            "N",
                            "E",
                            "pnl",
                            "post",
                        )
                    },
                )
            )
assert [
    {k: x[k] for k in ("scheme", "date", "symbol", "layer", "shares")} for x in detail
] == read("add_fills")
with (root / "add_detail.csv").open("x", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(detail[0]))
    w.writeheader()
    w.writerows(detail)
