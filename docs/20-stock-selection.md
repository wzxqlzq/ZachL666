# 选股模块

## 目标

选股模块负责给出“需要被实时跟踪的一组股票”。它不直接决定买卖时点，而是负责先把 universe 缩小到适合海龟策略观察的范围。

## 主要实现

- `CsvStockSelector`: 从固定 CSV 直接读取候选池，适合手工指定股票。
- `RuleBasedStockSelector`: 从全市场股票池中按规则筛选，适合周度自动更新。
- `MovingAverageGuardRuleBasedStockSelector`: 复用 `RuleBasedStockSelector`，并增加近期低点必须守住均线的约束。

当前运行时不会直接在业务脚本里写死某个具体类，而是通过 selector profile 构建选股器。默认内置的 profile type 包括 `csv`、`rule_based` 和 `rule_based_ma_guard`。

## `CsvStockSelector`

这个实现会读取 CSV，并自动剔除以下标的。

- 名称中含 `ST`。
- `status` 为 `suspended`、`delisted`、`exclude`。

适合 `data/candidates.csv` 这类“已经筛好的候选池”输入。

它同时支持：

- `select(as_of)`: 返回最终候选列表。
- `select_with_details(as_of)`: 返回 `StockSelectionDetails`，其中 `before_trend_filter` 与 `selected` 相同。

## `RuleBasedStockSelector`

`RuleBasedStockSelector` 的输入是股票池 CSV 加行情源，核心参数包括：

- `min_avg_amount_20`
- `min_atr_ratio`
- `max_atr_ratio`
- `min_market_cap`
- `eligible_symbols`

当前实现的过滤流程如下。

1. 从股票池 CSV 读取基础信息。
2. 排除 `ST`、停牌、退市、显式排除的股票。
3. 排除北交所股票。
4. 排除市值低于阈值的股票。
5. 读取该股票历史日线，要求至少有约 120 根以上数据。
6. 做价格和成交额初筛。
7. 做“是否仍处于上一轮突破趋势中”的状态过滤。

## 初选规则

当前价格/波动/成交筛选条件如下。

- 最新收盘价高于 `MA50`。
- `MA50 > MA120`。
- 最近 20 日平均成交额高于 `min_avg_amount_20`。
- `ATR20 / 最新收盘价` 在 `[min_atr_ratio, max_atr_ratio]` 区间内。
- 最新最高价低于前 55 日高点，意味着还没有重新突破。

## 均线低点保护策略

`rule_based_ma_guard` profile 使用 `MovingAverageGuardRuleBasedStockSelector`。它在 `RuleBasedStockSelector` 的全部条件上额外增加：

- 近 20 日最低价高于 `MA120`。
- 近 10 日最低价高于 `MA50`。

这两个条件用于过滤已经回踩跌破关键均线的候选股，让候选池更偏向均线结构保持完整的标的。

## 趋势状态过滤

`_is_waiting_for_next_breakout` 会模拟一段“活跃趋势”。

- 如果某天最高价突破前 55 日高点，则认为趋势启动。
- 趋势启动后，若后续某天最低价跌破前 20 日低点，则认为趋势结束。
- 只有“不在活跃趋势中的股票”才会进入最终候选列表。

这一步的目的，是避免把已经在上一轮趋势中的股票继续当成“等待下一次突破”的新候选。

## 输出

- `select(as_of)`: 返回最终候选列表。
- `select_with_details(as_of)`: 返回 `StockSelectionDetails`。
- `before_trend_filter`: 初选通过、但尚未做趋势状态过滤的列表。
- `selected`: 最终候选列表。
- `excluded_by_active_trend`: 因为仍处于活跃趋势中而被剔除的列表。

周度任务和一体化回测通常优先使用 `select_with_details`，因为它能输出更完整的统计与诊断信息。
