# 编排、调度与 Web 模块

## `Runner`

`runner.py` 中的 `Runner` 是实时执行链路的核心编排器。

`run_once(...)` 的流程如下。

1. 通过选股器拿到候选股票。
2. 自动把当前活跃持仓补进扫描列表。
3. 对每只股票读取历史日线和当前报价。
4. 从持仓仓库恢复当前 `Position`。
5. 调用策略引擎生成信号。
6. 把信号提交给交易网关。
7. 如果网关返回 `NEW`，则把策略状态写回持仓仓库。

这保证了“持仓中的股票即使不再入选，也仍然会继续被风控和止损逻辑跟踪”。

## `main.py`

`main.py` 负责构建所有组件并提供多个入口。

- `build_market_data(...)`
- `build_selector(...)`
- `build_runner(...)`
- `build_intraday_runner(...)`
- `build_service(...)`

当前比较重要的组装方式是：

- 普通扫描模式会按 `selector.active_profile` 通过统一工厂构建选股器。
- 盘中服务模式通常会使用 `SplitMarketDataProvider`，即“离线日线 + 在线报价”。

## 定时服务

`service.py` 中的 `ScheduledService` 负责按日历触发任务。

- 周度任务: 触发离线更新和周选股。
- 盘中任务: 在配置的交易时段内做扫描。

`TradingSession` 用于解析像 `09:30-11:30` 这样的时间段配置。默认会把上午和下午交易时段分开处理。

## 周度任务包装

`WeeklySelectionJob` 会在周度刷新完成后：

1. 读取本周选股结果。
2. 读取当前活跃持仓。
3. 生成新的候选池 CSV。

这一步把“周度 selector profile 选股”和“盘中 CSV 候选池扫描”真正串了起来。

## Web API

`web_app.py` 当前提供轻量只读接口。

- `/api/health`: 健康检查。
- `/api/tracked`: 返回候选池和持仓合并后的跟踪标的列表。
- `/api/bars/<symbol>?limit=N`: 返回日线和策略覆盖层信息。

`TrackedSymbolsService` 会把当前股票所处的策略状态也计算出来，例如等待突破、活跃趋势、入场位、出场位等，便于前端展示。
