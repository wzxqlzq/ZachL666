# 回测模块

## 两种回测模式

项目当前有两套主要回测入口。

- 固定候选池回测: 给定一组股票，对海龟交易策略做离线回放。
- 选股 + 交易一体化回测: 每周先跑一次历史时点下的选股，再只对当周选中的股票和已有持仓做交易回放。

## 固定候选池回测

新版实现集中在 `backtest/`。

- `backtest/types.py`: 回测配置、持仓、成交、净值曲线、周期收益等类型。
- `backtest/engine.py`: 回测引擎本体。
- `backtest/reporting.py`: 报表输出。
- `backtest/cli.py`: CLI 入口。
- `backtest.py`: 兼容 `python -m backtest.cli` 的入口锚点。

常用命令：

```bash
python -m backtest.cli --symbols-csv data/candidates.csv --start-date 2025-01-01 --end-date 2025-12-31
```

## 一体化选股回测

`selector_strategy_backtest.py` 会在历史时间轴上模拟以下过程。

1. 以周为单位切换选股快照。
2. 每个新周开始时，用上一个交易日的数据跑配置指定的 selector profile。
3. 只在“当周入选股票 + 当前持仓股票”上继续跑海龟交易规则。
4. 记录每周选股快照和最终交易结果。

这个模式更接近实盘，因为它同时考虑了“当时能看到哪些股票”和“当时是否满足交易条件”。

常用命令：

```bash
python selector_strategy_backtest.py --selector-profile rule_based --universe-csv data/offline/stock_universe.csv --start-date 2022-07-11 --end-date 2026-07-10
```

## 多选股策略对比回测

`selector_strategy_compare.py` 会通过 selector 适配层批量构建多个 selector profile，并逐个运行同一套交易策略回测，最后输出一张 `comparison.csv`。

默认会对 `selector.profiles` 下的所有 profile 做对比：

```bash
python selector_strategy_compare.py --universe-csv data/offline/stock_universe.csv --start-date 2022-07-11 --end-date 2026-07-10
```

也可以只指定部分 profile：

```bash
python selector_strategy_compare.py --selector-profiles rule_based candidate_pool --universe-csv data/offline/stock_universe.csv --start-date 2022-07-11 --end-date 2026-07-10
```

每个 profile 都会生成独立的完整回测文件，顶层目录额外生成 `comparison.csv`，包含收益、回撤、胜率、交易数、周选股数量等核心指标。

## 撮合口径

两套回测都使用相同的交易时序。

- 当天收盘价用于判定是否触发信号。
- 真正成交发生在下一个可交易日开盘价。
- 同一天先处理 `SELL`，再处理 `BUY`。
- 买入会受现金约束。
- 买入股数会重新按当时权益、ATR、手数限制计算。
- 支持手续费和滑点参数。

## 收益口径

当前结果会同时输出：

- `CLOSED` 交易: 已平仓交易，包含 `gross_pnl`、`net_pnl`、`return_pct`。
- `OPEN` 持仓: 截止回测结束日仍未平仓的仓位，带最新估值和浮动收益。

`summary.json` 里的总收益和净值曲线基于期末总权益计算，因此会包含未平仓仓位的浮盈浮亏。若只看已实现收益，应以 `trades.csv` 中 `status=CLOSED` 的 `net_pnl` 汇总为准。

## 输出文件

新版回测输出目录通常包含：

- `summary.json`
- `trades.csv`
- `equity_curve.csv`
- `monthly_returns.csv`
- `yearly_returns.csv`

一体化回测还会额外输出：

- `weekly_selections.csv`

## 兼容脚本

`backtest_turtle.py` 仍然保留，主要为了兼容旧调用方式。它内部已经复用新版回测引擎，并输出旧格式 CSV。

## 测试覆盖

当前与回测强相关的测试主要在：

- `tests/test_backtest.py`
- `tests/test_selector_strategy_backtest.py`

这些测试重点验证：

- 候选池加载兼容性。
- 海龟规则在实时与回测中的一致性。
- 次日开盘成交。
- 资金不足时跳过买入。
- 同日先卖后买。
- 周度选股刷新逻辑。
