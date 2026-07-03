# 系统总览

## 定位

系统把“股票池维护”“交易信号生成”“状态落地”“离线回测”拆成几个独立模块。这样实时扫描、周度刷新、历史回测可以共享同一套规则，但不强耦合到单一脚本。

## 模块分层

- 数据模型层: `models.py` 定义 `Bar`、`Quote`、`Position`、`Signal` 等核心对象。
- 协议接口层: `interfaces.py` 约束选股器、行情源、策略引擎、交易网关。
- 领域规则层: `stock_selector.py`、`strategy.py`、`turtle_rules.py`、`position_sizing.py`。
- 基础设施层: `market_data.py`、`offline_data.py`、`notifier.py`、`signal_store.py`、`portfolio.py`、`candidate_pool.py`。
- 编排层: `runner.py`、`service.py`、`main.py`、`web_app.py`。
- 回测层: `backtest/`、`selector_strategy_backtest.py`、`backtest_turtle.py`。

## 运行模式

- `main.py --once`: 做一次完整扫描，适合手动验证。
- `main.py --loop`: 按固定间隔持续扫描。
- `main.py --service`: 启用周度更新和盘中扫描调度。
- `main.py --web`: 暴露跟踪标的和 K 线 API。

## 运行数据流

1. 加载配置和环境变量覆盖。
2. 组装行情源、选股器、策略引擎、交易网关。
3. 选股器给出候选标的。
4. 行情源加载历史日线和当前报价。
5. 策略引擎根据历史日线与当前报价生成信号。
6. 交易网关记录信号、发送通知、写入订单意图。
7. `Runner` 把策略状态回写到持仓文件。

## 目录职责

- `bin/`: 启动脚本。
- `backtest/`: 新版回测引擎、类型定义、CLI、报表输出。
- `tests/`: 当前主要覆盖回测和一体化选股回测。
- `data/offline/`: 离线股票池和日线缓存。
- `selection_results/`: 周选股输出目录。
- `backtests/`: 回测结果目录。
- `logs/`: 周度更新等任务日志。

## 设计边界

- 选股与交易信号分离。`RuleBasedStockSelector` 决定“看哪些票”，`TurtleStrategyEngine` 决定“何时买卖”。
- 实时与回测共享同一套海龟规则。核心逻辑集中在 `turtle_rules.py`，避免两套实现漂移。
- 持仓文件记录的是“策略状态”，不是券商账户真值。实际成交、可卖数量、T+1 可用性仍需要人工或外部交易系统确认。
