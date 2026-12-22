"""Compact review of six verified ledgers. Decompose normalized P&L by matched purchases."""

import json
from math import fsum

from common import args, close, read, save, sha


def matching(root, metrics):
    matched = []
    details = []
    for period, field, cut in [("full", "pnl", "2017"), ("2022+", "post2021", "2022")]:

        def ledger(tag):
            m = next(x for x in metrics if x["scheme"] == tag and x["period"] == period)
            start = float(m["start_equity"])
            stash = {}
            for r in read(root / "accounts" / tag / "legs.csv"):
                if r["exit"] and r["exit"] < cut:
                    continue
                key = r["symbol"], r["entry"], r["day"], r["level"]
                assert key not in stash
                stash[key] = dict(
                    q=int(r["qty"]),
                    p=float(r["price"]),
                    exit=r["exit"],
                    pp=100 * float(r[field]) / start,
                    normalized=int(r["qty"]) / start,
                )
            close(fsum(x["pp"] for x in stash.values()), float(m["return_pct"]))
            return stash

        left, right = ledger("F0500L"), ledger("R050_C050")
        for group, keys in [
            ("common", left.keys() & right.keys()),
            ("legacy_only", left.keys() - right.keys()),
            ("dual_only", right.keys() - left.keys()),
        ]:
            items = []
            for k in sorted(keys):
                a = left.get(k, {})
                b = right.get(k, {})
                old = a.get("pp", 0.0)
                new = b.get("pp", 0.0)
                size = other = 0.0
                if group == "common":
                    close(a["p"], b["p"])
                    size = old * (b["normalized"] / a["normalized"] - 1)
                    other = new - old - size
                items.append(
                    dict(
                        period=period,
                        group=group,
                        symbol=k[0],
                        entry=k[1],
                        date=k[2],
                        layer=k[3],
                        old_qty=a.get("q", ""),
                        dual_qty=b.get("q", ""),
                        old_exit=a.get("exit", ""),
                        dual_exit=b.get("exit", ""),
                        old_pp=old,
                        dual_pp=new,
                        diff_pp=new - old,
                        matched_size_pp=size,
                        matched_remainder_pp=other,
                    )
                )
            details.extend(items)
            matched.append(
                dict(
                    period=period,
                    group=group,
                    n=len(items),
                    carry=sum(r["date"] < cut for r in items),
                    **{
                        c: fsum(r[c] for r in items)
                        for c in [
                            "old_pp",
                            "dual_pp",
                            "diff_pp",
                            "matched_size_pp",
                            "matched_remainder_pp",
                        ]
                    },
                )
            )
            print(matched[-1])
        close(
            fsum(r["diff_pp"] for r in matched[-3:]),
            fsum(v["pp"] for v in right.values())
            - fsum(v["pp"] for v in left.values()),
        )
    save(root / "matched_detail.csv", details)
    save(root / "matched.csv", matched)
    return matched


def main():
    root = args().run
    metrics = read(root / "summary.csv")
    cs = read(root / "constraints.csv")
    bands = read(root / "atr_bands.csv")
    matched = matching(root, metrics)
    docs = [
        f"# cn_size/{root.name}　ATR 风险预算与逐层金额上限",
        (root / "discussion.md").read_text().strip(),
    ]

    def add(t):
        docs.append(t)

    def table(rows, spec):
        cols = [t.split("/") for t in spec.split()]

        def cell(row, c):
            v = row[c[1]]
            if v == "":
                return "—"
            if len(c) == 2:
                return str(v)
            if c[2] == "w":
                return f"{float(v) / 1e4:,.2f}"
            if c[2] == "%":
                return f"{float(v):.2f}%"
            return f"{float(v):.{c[2]}f}"

        ln = [
            "| " + " | ".join(c[0] for c in cols) + " |",
            "|---" + "|---:" * (len(cols) - 1) + "|",
        ]
        ln.extend("| " + " | ".join(cell(row, c) for c in cols) + " |" for row in rows)
        add("\n".join(ln))

    add("## 口径")
    add(
        "主工作树 main 的 17e7de51d，原 510 周 R4_long 沪深 300 名单，初始 1,000 万元。全期 2017-01-03 至 2026-12-16 共 2,417 日。2022 年起 1,200 日承接各自 2021 年末持仓和净权益。按 252 日复利年化，使用日简单收益与样本标准差计算零利率夏普，区间起点纳入回撤。含佣金及滑点各单边 5 基点，分红和未平仓损益计入净权益。"
    )
    add(
        "F0500L 为上轮 0.5% 风险阶梯，按首单开盘申请量限制每层。R 后数字按基点给出风险 r，C 后数字除以 10 为资金百分数 c。各档均为有限现金。原 55 日收盘突破、20 日低点退出、止损优先、0.5N 阶梯、至多四层，先卖后按代码新开，再按代码加仓。保留原在池、停牌、开盘价格与除权息规则。正成交后上移统一止损至旧值和 P−2N 的较高者。"
    )
    add(
        "双限组在执行开盘按前一交易日收盘净权益 E、含滑点买价 P、按待单权息调整的首笔信号 ATR20 即 N 计算。按 E×r/(2N)、E×c/P 和当前现金/(P×1.0005) 取小，向下整百股。首单另受原风险申请量限制，后续层独立计算。每层名义风险用新股数乘 2N 除以 E，资金上限只管买价金额。该名义风险不等于全仓损失，隔夜跳空也会改变实际亏损。"
    )
    add(
        "日均持股、仓位及现金占比含空仓日。有效持股按有仓日分别计算股票内部权重平方和的倒数再平均，第一和前三占比也按有仓日的股票总市值归一。买后峰值按该股新旧全部股数乘本次含滑点价除以 E，收盘峰值按当日股票市值除以当日账户净权益。首仓拒单率按信号日所有普通买单，阶梯拒单率按执行日全部加仓尝试，均仅计资金全拒。"
    )
    for label, p in [("2022 年以来", "2022+"), ("全期", "full")]:
        m = [r for r in metrics if r["period"] == p]
        add("## " + label)
        add("### 账户表现")
        table(
            m,
            "方案/scheme 风险/risk_pct/% 资金/cap_pct/% 期初万元/start_equity/w 期末万元/final_equity/w 累计/return_pct/% 年化/annual_pct/% 波动/vol_pct/% 夏普/sharpe/4 最大回撤/max_drawdown_pct/% 高点/dd_peak 低点/dd_trough",
        )
        add("### 持仓与成交")
        table(
            m,
            "方案/scheme 持股/mean_holdings/2 有效/mean_effective/2 第一/stock_top1_pct/% 前三/stock_top3_pct/% 平均仓位/usage_pct/% 首仓成交/first_fills 首单拒单率/reject_pct/% 加仓成交/add_fills 加仓拒单率/add_reject_pct/%",
        )
        add("### 闲置现金和峰值")
        add(
            "无有效单指现金过半日中没有进入股数计算阶段的买单。全拒日包含新开或加仓发生资金全拒的不同交易日。现金为收盘余额。"
        )
        table(
            m,
            "方案/scheme 平均现金万元/mean_cash/w 现金占比/cash_pct/% 现金过半日/cash_over50_days 其中无有效单/cash_over50_no_valid_buys 全拒日/cash_rejection_days 全拒日现金%/cash_on_reject_days_pct/4 买后峰值/peak_at_buy_pct/% 收盘峰值/max_top1_equity_pct/% 峰值日期/max_top1_day 峰值股/max_top1_symbol",
        )
        add("### 风险预算使用情况")
        add(
            "以下为实际买入的逐笔等权统计。原阶梯继续按首笔申请量定仓，按执行日前净权益换算的单层名义风险有时会超过首笔目标。"
        )
        table(
            m,
            "方案/scheme 临界ATR%/atr_threshold_pct/3 买入成交/filled_buys 平均ATR%/mean_atr_pct/3 平均金额%/mean_layer_pct/3 最高金额%/max_layer_pct/3 平均风险%/mean_risk_used_pct/4 最高风险%/max_risk_used_pct/4 超首仓实得/adds_above_first 超首单申请/adds_above_orig",
        )
        add("### 哪项约束生效")
        add(
            "有效买单为执行日通过名单、报价、权息及价格等校验的首仓与加仓委托。计划比较连续股数，风险与金额各自取整后相同另列。成交分类再考虑现金与首单申请量。现金缩量及全拒分别统计。旧阶梯原申请量单列于 constraints.csv。"
        )
        table(
            [
                r
                for r in cs
                if r["period"] == p and r["side"] == "ALL" and r["scheme"] != "F0500L"
            ],
            "方案/scheme 有效单/eligible 计划金额限/plan_capital 计划风险限/plan_risk 整手相同/same_lot 成交金额限/final_capital 成交风险限/final_risk 现金缩量/final_cash 现金全拒/reject_cash",
        )
        add("### 主双限档按 ATR% 分段")
        add(
            "以交易日 N/P 为准，左闭右开，仅列有有效单的区间。贡献按本段新买各层的含费净损益除以段初净权益，未包含段初已有持仓。"
        )
        table(
            [
                r
                for r in bands
                if r["period"] == p
                and r["side"] == "ALL"
                and r["scheme"] == "R050_C050"
                and int(r["eligible"])
            ],
            "ATR百分数/atr_band 有效/eligible 成交/fills 现金全拒/reject_cash 现金缩量/final_cash 平均金额%/mean_layer_pct/3 平均风险%/mean_risk_used_pct/4 贡献百分点/period_buys_pp/2",
        )
        add("### 收益差额")
        add(
            "按各自期初权益折算，单位为累计收益百分点。各层合计包含期初持仓在区间内的损益。"
        )
        table(
            m,
            "方案/scheme 首层/pp1/2 第二层/pp2/2 第三层/pp3/2 第四层/pp4/2 追加合计/add_pp/2 累计/return_pct/2",
        )
        add(
            "补充比较按同股票、同首买日、同层、同成交日配对。common、legacy_only、dual_only 分别为双方共同、仅旧阶梯、仅主双限。未配对层也可能源于加仓时间改变。共同层的数量影响在旧层每股损益保持不变时替换两边每元期初权益对应的股数，其余为退出、分红及单位损益差。该拆分是账面归因。"
        )
        table(
            [r for r in matched if r["period"] == p],
            "分组/group 层数/n 其中跨期/carry 旧阶梯/old_pp/2 主双限/dual_pp/2 差额/diff_pp/2 共同层数量影响/matched_size_pp/2 其余共同层差/matched_remainder_pp/2",
        )
    add("## 核验和复现")
    if (root / "snapshot.json").exists():
        add(
            "008 已完成回放、独立核验与 Excel 交叉验证。报告的配对表整数格式错误在新编号下修正。snapshot.json 锁定 008 已验证的文件，保留其原始运行清单。汇总及逐笔清单未重新计算，逐字节一致。"
        )
    v = sum(
        [json.loads((root / f"verified{i}.json").read_text()) for i in range(2)], []
    )
    add(
        f"七份旧账户文件和名单与 007 逐字节一致。独立重建 {sum(z['verified_orders'] for z in v):,} 笔委托、{sum(z['eligible_buys'] for z in v):,} 次有效定仓和 {sum(z['days'] for z in v):,} 个账户交易日。最大日净权益误差 {max(z['max_abs_equity_error'] for z in v):.10f} 元。工作簿交叉核对 {len(read(root / 'add_fills.csv')):,} 笔实际加仓。"
    )
    add(
        "summary.csv 为两个区间各六个账户。add_fills.csv 五列是方案、成交日、股票代码、层级、股数。buy_sizing.csv 含每个进入股数计算阶段的首仓与加仓，target 为现金限制前计划量，risk_shares 与 capital_shares 为各自整手上限，original_signal_shares 为调整后首单申请量，actual_limit 标明最终瓶颈。未进入定仓的撤单和过期单见各账户 orders.csv。金额单位为元，百分数字段 5 代表 5%。"
    )
    add(
        "固定 r4_v1、pit_cn_us_20261216 及 random_pit_weekly_v1。保留旧研究与前向冻结。本轮为历史描述，未额外搜索参数。原环境保留 007 和参考输入，在主工作树执行 bash studies/cn_size/experiments/dual_run.sh 另领编号复现。分析与封存流程见课题 README。"
    )
    for f in ["plan.md", "selections.csv", "summary.csv", "add_fills.csv"]:
        add(f"{f} 的 SHA256 为 `{sha(root / f)}`。")
    with (root / "README.md").open("x") as f:
        f.write("\n\n".join(docs) + "\n")


if __name__ == "__main__":
    main()
