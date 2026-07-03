# 执行、状态与通知模块

## 目标

这部分模块负责把策略信号变成“可追踪的系统状态”。它不直接连券商，而是负责记录、去重、通知和策略侧持仓更新。

## `AlertTradeGateway`

`trade_gateway.py` 中的 `AlertTradeGateway` 是默认交易网关。

- 输入是标准 `Signal`。
- 输出是 `OrderIntent`。
- 非 `dry_run` 模式下会先查重，再写订单意图 CSV、发邮件、标记信号已处理。
- `dry_run` 模式下不会写入去重状态，主要用于验证策略逻辑。

订单意图状态有三种常见结果。

- `NEW`: 新信号，已落地。
- `DUPLICATE`: 同一个 `Signal.key` 之前已经处理过。
- `DRY_RUN`: 演练模式，只打印不落地。

## `SignalStore`

`signal_store.py` 负责去重，底层是一个 JSON 数组文件。

- `seen(signal)`: 判断信号是否出现过。
- `mark_seen(signal)`: 写入信号键。

默认主键是 `trade_date:symbol:action`。这意味着同一天同一标的同方向只会发送一次。

## `PortfolioRepository`

`portfolio.py` 维护的是“策略状态持仓”，不是成交回报。

- `BUY` 会把 `strategy_status` 写成 `LONG`，并记录入场日、入场价、止损位。
- `SELL` 会把 `strategy_status` 写成 `FLAT`，并记录离场日、离场价。

这个文件主要用于：

- 盘中扫描时判断某只股票当前是否视为已持仓。
- Web/API 页面展示策略持仓状态。
- 周度候选池合并时保留正在持有的股票。

## `CandidatePoolRepository`

`candidate_pool.py` 负责把两类来源合并成 `data/candidate_pool.csv`。

- 周选股结果。
- 当前仍处于策略持仓状态的股票。

这样即使某只股票已经不在本周新选股里，只要它仍在持仓中，盘中扫描也不会丢失它。

## 通知模块

`notifier.py` 包含：

- `SmtpEmailSender`: 基于 SMTP SSL 发邮件。
- `EmailNotificationService`: 发送交易信号邮件和周选股报告。

交易信号邮件会带上：

- 买卖方向
- 标的代码
- 价格与原因
- 建议仓位、ATR、止损位、风险金额

周选股报告会带上：

- 初选数量
- 终选数量
- 被活跃趋势过滤掉的股票
