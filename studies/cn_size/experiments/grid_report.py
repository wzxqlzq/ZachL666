"""Tables of paired results for a single numbered run. No strategy code runs here."""

import csv
import json
import sys
from pathlib import Path

root = Path(sys.argv[2] if sys.argv[1] == "--run" else sys.argv[1]).resolve()
assert root.parent == Path("/root/ZachL666/results/cn_size") and root.name.isdecimal()


def read(k):
    with (root / f"{k}.csv").open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


out = [
    f"# cn_size/{root.name}　两层分开定仓与止损",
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
    "沪深 300 R4_long 冻结 510 周、每周 10 股。所有组合均按层止损，最多首买和加仓各一次。G 后六位依次为首仓资金 12% 或 18%、加仓资金 2% 或 5%、首仓风险 0.35% 或 0.75%、加仓风险 0.10% 或 0.25%、首仓止损 2N 或 3N、加仓止损 1N 或 2N。每位 0 取前项，1 取后项。LB 为上一轮 15% 和 5%、0.75% 和 0.25%、各 2N。额度互相独立，未用预算不转移，无另设的 20% 合计上限。"
)
out.append(
    "每层取首仓原信号日与本次执行前一日收盘权益较小值 E。N 为首笔信号 ATR20，经待单权息调整后固定。以 E×资金比例÷含滑点买价 P、E×风险比例÷止损距离 kN、现金÷(1.0005P) 取小，向下整百。首仓另不超过原信号申请。名义风险以实买股数乘 kN 除以 E 计算，跳空和费用会使实际损益偏离。"
)
out.append(
    "收盘严格突破前 55 个有效交易日高点后次开执行。收盘达到首笔实价加 0.5N 可发加单，仍在池，次开含滑点买价不低于上次实价且可交易。先卖、再开、再加，各按代码执行。买卖单边佣金和滑点各 5 基点，T+1。收盘不高于本层买价减 kN 时次开卖出该层，首层触发或收盘跌破此前 20 日低点清全股。减仓或建仓后发生权息均停止再加。送股按总持股计算后最大余数分配，同余数早层优先。"
)
out.append(
    "2017-01-03 至 2026-12-16，初始 1,000 万元。后段承接 2021 年末持仓与权益，重算区间回撤。按 252 个交易日年化，夏普使用日简单收益样本标准差与零无风险利率。最大回撤含区间期初权益。仅全期回撤幅度不超过 30% 的方案按全期夏普排序，滚动指标及 2022 年起结果不否决。"
)
order = [x["scheme"] for x in read("ranking")]
out.append(
    f"共有 {len(order)} 户通过全期回撤条件。下表先列通过者，再列其余账户。分期表沿用该顺序。"
)
out.append("## 2N 和 2N 下的四因素配对")
out.append(
    "固定其他三项，分别将一项从低值升到高值，每项含全部 8 对。first_cap、add_cap、first_risk、add_risk 依次表示首仓金额、加仓金额、首仓风险、加仓风险。列出高档减低档的均值，夏普及有效股数为数值差，其余为百分点，回撤差为正表示变浅。增加的组合共享历史行情，各对不独立。"
)
table(
    read("effects"),
    "区间/period 因素/factor 夏普改善对数/improved 夏普差/d_sharpe/4 最小差/min_sharpe/4 最大差/max_sharpe/4 年化差/d_annual/d 回撤差/d_drawdown/d 平均仓位差/d_usage/d 有效股数差/d_effective/2 首仓全拒差/d_reject/d",
)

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
    out.append("### 实际生效的约束")
    out.append(
        "按执行日分期。可执行委托为通过名单、交易和价格检查的订单。金额较紧和风险较紧在现金约束前按未取整数量比较。足额两列为最终成交且未受现金挤压，缩量与全拒均为现金不足。整手后同量见 limits.csv。实投与名义风险为当层成交均值。首仓信号日拒单率在上表，分母包含撤单。"
    )
    table(
        section("limits"),
        "账户/scheme 层/layer 可执行/priced 金额较紧/money 风险较紧/risk 足额金额约束/full_money 足额风险约束/full_risk 缩量/cash_partial 全拒/cash_reject 全拒占比/exec_reject_rate/p 平均实投/weight/p 名义风险/risk_real/r",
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
    out.append("### 与 LB 的净贡献比较及额外止损配对")
    out.append(
        "夏普差为数值差，其余各项为百分点，回撤差为正表示变浅。共同持仓按股票和首买日配对，包含加仓和退出变化。独有持仓差为双方各自独有持仓的贡献之差。"
    )
    table(
        [
            r
            for r in section("paired")
            if r["reference"] == "LB" or r["scheme"][-2:] != r["reference"][-2:]
        ],
        "方案/scheme 参照/reference 夏普差/sharpe_diff/4 回撤差/dd_diff/d 累计差/total_diff/d 最差5%差/worst5_diff/d 最好5%差/best5_diff/d 中间差/middle_diff/d 共同持仓差/common_diff/d 独有持仓差/unique_diff/d",
    )
    out.append("### 滚动稳定性")
    out.append("逐日移动，窗口完全在区间内。各窗口大量重叠，分位数描述历史分布。")
    table(
        section("rolling"),
        "账户/scheme 窗口天数/window 窗口数/windows 正收益占比/positive/p 夏普中位/median/3 夏普十分位/q10/3 最差回撤/worst_drawdown/p 最差收益/min_return/p",
    )
v = sum((json.loads((root / f"verified{i}.json").read_text()) for i in range(4)), [])
out.append("## 核验与复现")
out.append(
    f"LB 逐项复现 010 的 2,417 日、1,906 条委托、477 笔买入、79 条权息及期末待单。22 户独立逐股重建信号、委托队列、权益基数、止损、成本和权息。核对 {sum(r['orders'] for r in v):,} 笔执行或撤销委托、{sum(r['added'] for r in v):,} 笔加仓、{sum(r['reductions'] for r in v)} 次部分卖出，最大日净权益误差 {max(r['abs_error'] for r in v):.10f} 元。"
)
out.append(
    "summary.csv 的 all 与 post 分别为全期与后段，年化和回撤为小数。add_fills.csv 只含正股数加仓，层号均为 2。两张同名带 _keyed 后缀的表另含 key=R4_long。add_detail.csv 另附名单标识、首买日、各层卖出日期、原因、股价与净损益。各方案目录下的压缩 orders、layers、actions、daily 为逐笔委托、逐层、权息和日账户，另列末日待单。positions.csv.gz 为合并到持仓的区间贡献。层级记录中 exit 为空表示尚未出售，sell 使用末日收盘估值。其余 CSV 的收益、权重、贡献、回撤均为小数。"
)
out.append(
    "使用 main 17e7de51d、cn_size/010、r4_v1、pit_cn_us_20261216 与 random_pit_weekly_v1 只读版本。原工作树按课题 README 另取编号复现。仅作历史样本比较，不更改前向冻结。"
)
with (root / "README.md").open("x") as f:
    f.write("\n\n".join(out) + "\n")
