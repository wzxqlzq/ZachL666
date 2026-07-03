# 项目文档

本项目是一个面向 A 股的策略系统，核心是“周度选股 + 盘中海龟突破信号 + 离线数据缓存 + 回测复盘”。

## 主流程

1. `run_weekly_update.py` 更新离线股票池、补齐日线数据、产出周选股结果。
2. `main.py --service` 将周选股结果和当前持仓合并成候选池，在交易时段内做盘中扫描。
3. `strategy.py` 基于海龟突破规则生成 `BUY`/`SELL` 信号。
4. `trade_gateway.py` 负责信号去重、落地订单意图、邮件通知，并把策略状态写回持仓。
5. `backtest/`、`selector_strategy_backtest.py`、`backtest_turtle.py` 负责离线回放。

## 文档索引

- [01-system-overview.md](01-system-overview.md): 系统分层、入口脚本、目录与状态文件。
- [10-models-and-interfaces.md](10-models-and-interfaces.md): 核心数据模型与协议接口。
- [20-stock-selection.md](20-stock-selection.md): 初选/终选规则、候选池来源、输出格式。
- [30-market-data.md](30-market-data.md): 行情源、离线数据、实时与历史行情的组合方式。
- [40-strategy-and-risk.md](40-strategy-and-risk.md): 海龟突破规则、ATR 仓位控制、止损与确认机制。
- [50-execution-state-and-notification.md](50-execution-state-and-notification.md): 信号落地、持仓状态、候选池文件、通知链路。
- [60-orchestration-service-and-web.md](60-orchestration-service-and-web.md): `Runner`、定时服务、Web API。
- [70-offline-sync-and-weekly-selection.md](70-offline-sync-and-weekly-selection.md): 离线存储、批量同步、周选股作业。
- [80-backtest.md](80-backtest.md): 两套回测模式、事件时序、输出文件、测试覆盖。

## 常用入口

- `python main.py --once --dry-run`: 执行一次扫描，不发送真实通知。
- `python main.py --service`: 启动周度作业和盘中扫描调度。
- `python main.py --web --host 127.0.0.1 --port 8000`: 启动跟踪标的 API。
- `python run_weekly_update.py`: 单独跑离线更新和周选股。
- `python -m backtest.cli`: 对固定候选池做策略回测。
- `python selector_strategy_backtest.py --start-date YYYY-MM-DD --end-date YYYY-MM-DD`: 选股和交易策略一体化回测。
- `python backtest_turtle.py`: 兼容旧的单脚本回测入口。

## 关键输入与状态文件

- `config.example.json`: 默认配置模板。
- `config.json`: 本地运行配置，通常覆盖 `config.example.json` 的部分字段。
- `data/offline/stock_universe.csv`: 离线股票池。
- `data/offline/daily_bars/<symbol>.csv`: 单标的离线日线。
- `selection_results/*.csv`: 周选股结果与预选结果。
- `data/candidate_pool.csv`: 盘中扫描使用的候选池。
- `data/portfolio.json`: 策略状态持仓。
- `data/signals.json`: 已发送信号去重存档。
- `orders/*.csv`: 订单意图记录。
