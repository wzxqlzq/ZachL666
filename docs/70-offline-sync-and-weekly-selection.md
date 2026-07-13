# 离线数据与周度更新模块

## 目标

实时扫描依赖稳定的历史日线，因此系统把大部分历史数据预先落到本地，再由周度任务负责维护完整性。

## `OfflineDataStore`

`offline_data.py` 中的 `OfflineDataStore` 约定了离线目录结构。

- `stock_universe.csv`: 全市场股票池。
- `daily_bars/<symbol>.csv`: 单标的日线缓存。

它提供以下能力。

- 保存和读取股票池。
- 合并写入单标的日线。
- 过滤明显异常或损坏的 K 线行。
- 查询某只股票是否已有离线数据、最新更新到哪一天。

## `OfflineDataSync`

`OfflineDataSync` 负责批量同步。

- `sync_universe()`: 拉取全市场股票池。
- `sync_market_caps(...)`: 更新市值信息。
- `sync_bars(...)`: 批量更新历史日线。

当前实现支持：

- 并发批量拉取。
- 跳过已是最新的数据。
- 重试与失败统计。
- 进度回调。

## `run_weekly_update.py`

这是周度更新的主脚本，职责比单纯选股更广。

1. 构建主行情源与回退行情源。
2. 同步或刷新股票池。
3. 解析目标交易日。
4. 更新缺失或过期的市值数据。
5. 校验离线日线完整性。
6. 对需要更新的股票补齐历史日线。
7. 按配置的 selector profile 跑选股，默认是 `rule_based`，生成预选和终选结果。
8. 可选发送周选股邮件。

## 输出文件

- `selection_results/weekly_YYYY-MM-DD.csv`: 最终选股结果。
- 与最终结果同目录的 preselection CSV: 初选但未经过趋势状态过滤的列表。
- `data/offline/sync_failures.csv`: 同步失败记录。
- `logs/weekly_update_*.log`: 周任务日志。

## 与盘中扫描的衔接

周度任务本身只负责产出选股结果。真正让盘中扫描使用这些结果的是 `WeeklySelectionJob`。

它会把以下两类数据合并成盘中候选池。

- 本周终选列表。
- 当前活跃持仓。

合并成 `candidates.csv`，供 `CsvStockSelector` 在盘中模式下读取。

## 运行建议

- 批量更新阶段优先保证离线数据完整，再做回测或实时扫描。
- 如果实时报价接口不稳定，优先保住离线日线链路，因为选股和回测都依赖它。
- 需要做历史复盘时，先确认 `data/offline/daily_bars/` 的覆盖区间足够长。
