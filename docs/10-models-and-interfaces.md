# 核心模型与接口

## 数据模型

`models.py` 是系统的公共语言，主要对象如下。

- `Bar`: 单根日线，包含 `symbol`、`trade_date`、`open/high/low/close`、`volume`、`amount`。
- `Quote`: 当前报价快照，包含 `symbol`、`timestamp`、`price`。
- `StockCandidate`: 候选股票，包含 `symbol`、`name`、`reason`。
- `StockSelectionDetails`: 选股明细，包含 `before_trend_filter`、`selected`、`excluded_by_active_trend`。
- `Position`: 策略侧持仓状态，除了 `shares`、`avg_cost`，还包含 `strategy_status`、`strategy_entry_date`、`strategy_stop_loss`。
- `Signal`: 策略信号，包含 `action`、`trade_date`、`price`、`reason`、`risk_note`，以及建议仓位字段。
- `OrderIntent`: 交易网关落地后的订单意图，描述是否是新信号、重复信号或 dry-run。

`Signal.key` 由 `trade_date:symbol:action` 组成，是去重存档的基础主键。

## 协议接口

`interfaces.py` 用 `Protocol` 定义了几类可替换组件。

- `StockSelector.select(as_of) -> list[StockCandidate]`
- `StockSelector.select_with_details(as_of) -> StockSelectionDetails`
- `MarketDataProvider.load_daily_bars(symbol, end_date=None) -> list[Bar]`
- `MarketDataProvider.get_quote(symbol, at=None) -> Quote`
- `StrategyEngine.on_quote(candidate, daily_bars, quote, position) -> list[Signal]`
- `TradeGateway.submit_signal(signal) -> OrderIntent`

## 依赖方向

- 领域模块只依赖模型和接口，不直接依赖具体行情源或通知实现。
- 编排模块通过接口拼装组件，所以可以在实时、离线、回测之间切换不同实现。
- 回测层复用同一套 `Bar`、`Position`、`Signal` 语义，减少实盘与回测口径偏差。

## 实际意义

- 想替换行情源时，优先实现 `MarketDataProvider`。
- 想替换选股规则时，优先实现 `StockSelector`。
- 想替换通知或落单方式时，优先实现 `TradeGateway` 或邮件发送器。
