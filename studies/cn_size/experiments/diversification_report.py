"""Produce the numbered research note from verified paired account summaries."""

import json

from common import args, read, sha


def main():
    root = args().run

    def data(name):
        return read(root / (name + ".csv"))

    metrics = data("summary")
    pairs = data("pairs")
    paired = data("joint_days")
    credit = data("credit_diagnostic")
    verified = sum(
        (json.loads((root / f"verified{i}.json").read_text()) for i in range(4)), []
    )
    fills = data("fills")
    text = [
        f"# cn_size/{root.name}　首仓风险、持仓分散与阶梯加仓",
        (root / "discussion.md").read_text().strip(),
    ]

    def add(x):
        text.append(x)

    def table(rows, cols):
        cells = [k.split("/") for k in cols.split()]

        def fmt(x, key, kind="s"):
            if kind == "s":
                return x[key]
            if kind == "w":
                return f"{float(x[key]) / 10000:,.2f}"
            if kind == "%":
                return f"{float(x[key]):.2f}%"
            if kind == "r":
                return f"{float(x[key]):g}%"
            return f"{float(x[key]):.{kind}f}"

        lines = [
            "| " + " | ".join(c[0] for c in cells) + " |",
            "|---" + "|---:" * (len(cells) - 1) + "|",
        ]
        for r in rows:
            lines.append("| " + " | ".join(fmt(r, *c[1:]) for c in cells) + " |")
        add("\n".join(lines))

    add("## 读表与计算口径")
    add(
        "主工作树 main，基于 17e7de51d。沿用 R4_long 冻结的 510 周沪深 300 名单，每周 10 只。2017-01-03 至 2026-12-16 共 2,417 个交易日，初始 1,000 万元。2022 年以来的 1,200 天承接各自 2021 年末净权益和持仓。期末净权益在两段相同。年化按 252 日复利，零利率夏普使用日简单收益和样本标准差，回撤把区间起点计入高水位。期末未售持仓按收盘盯市。"
    )
    add(
        "F 代表有限现金，U 允许现金为负。中间四位除以 1,000 得到首仓风险百分数，末位 0 为不加仓、L 为阶梯。F10000、F1000L、F05000、F0500L、F02500、F0250L 依次对应 006 的 A、B、C0、C、D0、D。"
    )
    add(
        "原 55 日收盘突破，次开先卖、按代码新开、再按代码加仓。首单股数按信号日净权益乘风险比例除以 2 ATR20，100 股向下取整。每层上限按首单开盘申请量，步长 0.5N，N 固定为首笔实际开盘时调整后止损距离的一半，最多四层。加仓成交才上移全仓统一止损，首仓之后遇该股除权息永久终止本仓加仓资格。保留 20 日低点退出和止损优先。佣金、滑点均为单边 5 基点。其余细节见 plan.md。"
    )
    add(
        "每只股票在收盘合并各层。日均持股和仓位含空仓日。股票内部权重为个股市值除以全部股票市值，有效持股数为当日权重平方和的倒数。有效数、第一和前三占比在有仓日取平均。汇总另列空仓按零计和占净权益口径。股数分散仅描述股票权重，未衡量行业或相关性风险。"
    )
    add(
        "首仓拒单率为按信号日计的资金全拒数除以全部首仓买单数，含撤单和过期单作分母。重复信号分开统计。首仓成交、缩量和加仓尝试按执行日统计。加仓拒单比例用全部已到执行日的加仓委托作分母。U 在首仓和加仓都不设现金上限，负现金记负债，零利息且无强平。每日净权益为股票市值加带符号现金，本样本应收余额均为零。"
    )
    for p, label in [("2022+", "2022 年以来"), ("full", "全期")]:

        def period(rows):
            return [r for r in rows if r["period"] == p]

        m = period(metrics)
        add("## " + label)
        add("### 净权益和绩效")
        table(
            m,
            "方案/scheme 风险/risk_pct/r 期初万元/start_equity/w 期末万元/final_equity/w 累计/return_pct/% 年化/annual_pct/% 波动/vol_pct/% 夏普/sharpe/4 最大回撤/max_drawdown_pct/% 峰值日/dd_peak 谷底日/dd_trough",
        )
        add("### 持仓与集中度")
        table(
            m,
            "方案/scheme 有仓天数/invested_days 日均持股/mean_holdings/2 有效持股/mean_effective/2 第一/stock_top1_pct/% 前三/stock_top3_pct/% 平均仓位/usage_pct/% 第一占净值/top1_equity_pct/% 最大单股占净值/max_top1_equity_pct/%",
        )
        add("### 现金和成交")
        table(
            m,
            "方案/scheme 首单/first_orders 全拒/cash_reject 首单拒单率/reject_pct/% 首仓成交/first_fills 首仓缩量/first_partial 加仓尝试/add_attempts 加仓成交/add_fills 加仓全拒/add_cash_reject 加仓缩量/add_partial",
        )
        add("### 同风险比较")
        add(
            "阶梯减不加仓。收益、回撤、仓位及贡献差为百分点，正回撤差表示变浅。组合累计收益差等于首层贡献差加上第 2 至 4 层贡献。各层按实际成本、分红与卖出费用计入，跨期仓只计本段变化。首层差包含退出时点、后续重入、股数复利及现金竞争的影响。"
        )
        table(
            period(pairs),
            "阶梯/scheme 年化差/delta_annual_pct/2 夏普差/delta_sharpe/4 回撤差/delta_max_drawdown_pct/2 仓位差/delta_usage_pct/2 累计差/delta_return_pct/2 首层差/delta_pp1/2 加仓贡献/delta_add_pp/2",
        )
        add("### 只看双方同时持股的交易日")
        table(
            period(paired),
            "阶梯/scheme 共同天数/joint_days 持股数差/delta_names/2 有效数差/delta_effective/2 第一占比差/delta_stock_top1/2 前三占比差/delta_stock_top3/2 阶梯有效数更低的天数占比/effective_lower_pct/%",
        )
        add("### 允许借款的诊断")
        table(
            [r for r in m if r["cash_mode"] == "credit"],
            "方案/scheme 借款天数/debt_days 平均借款万元/mean_debt/w 峰值借款万元/max_debt/w 期末借款万元/end_debt/w 平均仓位/usage_pct/% 最高仓位/max_usage_pct/% 最高仓位日/max_usage_day",
        )
        add(
            "下表只看两边同股、同日首买且都已平仓的交易，再筛选阶梯侧实际加仓者。按开仓日分段。对照和阶梯收益分别按对应的含费总买入金额计算，均值等权。阶梯中的首层收益只用首仓成本。以实际加仓为条件会筛出先上涨的股票，仅用于观察退出与投入变化。"
        )
        table(
            period(credit),
            "方案/scheme 共同已平仓/paired_closed 已加仓/paired_added 提早退出/exited_sooner 按总投入改善/improved_per_total 对照平均/avg_control_pct/% 阶梯首层平均/avg_first_only/% 阶梯合计平均/avg_per_total/%",
        )
    add("## 审计与归档")
    add(
        f"独立核对 {len(verified)} 个账户、{sum(r['days'] for r in verified):,} 个账户交易日、{sum(r['verified_orders'] for r in verified):,} 笔委托和 {len(fills):,} 笔加仓。按逐笔成交、股数、成本、公司行动与现金重建收盘净权益，每日绝对误差最大 {max(r['max_abs_equity_error'] for r in verified):.10f} 元。七个既有对照的名单和六份账表均逐字节一致。"
    )
    add(
        "summary.csv 含 16 组各两段，金额单位元，百分数字段按 0 到 100 的尺度保存，允许超过 100。fills.csv 五列按方案、日期、股票、层级、股数核对。additions.csv 补充首买日、成交价、现金、止损与损益。daily.csv.gz 为逐日序列。pairs.csv、joint_days.csv、layers.csv、stocks.csv 分别记录同档差额、共同持股日差额、分层和分股贡献。credit_diagnostic.csv 和 matched_credit.csv 给出借款诊断及其配对明细。accounts 下保留各账户原始订单与核验数据。"
    )
    for filename in ["plan.md", "selections.csv", "summary.csv", "fills.csv"]:
        add(f"{filename} 的 SHA256 为 `{sha(root / filename)}`。")
    add(
        "固定引用版本为 r4_v1、pit_cn_us_20261216 与 random_pit_weekly_v1。输入、代码、执行日志与校验清单见压缩包。使用主工作树的原环境并保留 001、006 和固定参考，运行 bash studies/cn_size/experiments/diversification_run.sh 另取编号。分析及封存方式见课题 README。"
    )
    with (root / "README.md").open("x") as f:
        f.write("\n\n".join(text) + "\n")


if __name__ == "__main__":
    main()
