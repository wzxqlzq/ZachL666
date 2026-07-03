# 策略与风控模块

## 目标

策略模块负责把“某只股票当前是否该买/卖”转成标准化信号，并给出建议仓位、ATR、止损位等辅助信息。

## 主要文件

- `strategy.py`: 实时策略引擎 `TurtleStrategyEngine`。
- `turtle_rules.py`: 实时和回测共享的海龟规则。
- `position_sizing.py`: ATR 仓位控制。

## 核心规则

当前策略是经典海龟突破的简化实现。

- 无仓位时，如果最新价格突破前 `entry_window` 日最高价，则触发 `BUY`。
- 有仓位时，如果最新价格跌破前 `exit_window` 日最低价，则触发 `SELL`。
- 有仓位时，如果最新价格跌破固定止损位，也会触发 `SELL`。

信号计算统一走 `evaluate_turtle_signal(...)`，这样实时扫描和回测不会出现两套规则不一致。

## 历史数据口径

`TurtleStrategyEngine.on_quote(...)` 只会使用 `quote.timestamp.date()` 之前已经完成的日线。

- 当天盘中的报价不会参与当天日线高低点计算。
- 这避免了把“尚未收盘的数据”误当成完整历史。

## 确认机制

`confirm_minutes` 用来做简单的盘中确认。

- 为 `0` 时，满足条件立即发信号。
- 大于 `0` 时，必须在条件首次出现后持续到确认窗口结束才真正发信号。

引擎内部还维护两个内存状态。

- `_pending`: 某个信号第一次出现的时间。
- `_emitted`: 当天已经发过的 `symbol + action`，防止重复提醒。

## 仓位控制

`AtrPositionSizer` 用账户权益和 ATR 计算建议仓位。

- 单笔风险金额 = `account_equity * risk_per_trade`
- 单股风险 = `ATR * stop_atr_multiple`
- 建议股数会按 `lot_size` 向下取整
- 固定止损位 = `price - stop_atr_multiple * ATR`

生成的 `Signal` 会附带：

- `suggested_shares`
- `suggested_notional`
- `atr`
- `stop_loss`
- `risk_amount`

## 当前边界

- 当前是一票一仓的状态模型，不包含分批加仓。
- `SELL` 信号会提示人工确认 T+1 可卖限制。
- 止损位保存在 `Position.strategy_stop_loss` 中，由策略状态持久化模块维护。
