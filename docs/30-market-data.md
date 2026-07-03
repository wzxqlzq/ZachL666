# 行情与数据源模块

## 目标

行情模块统一提供两类数据：

- 历史日线，用于选股、策略判断和回测。
- 当前报价，用于盘中信号触发。

## 主要实现

- `CsvMarketDataProvider`: 从单个 CSV 读取历史日线，`get_quote` 用最新收盘价近似。
- `AkshareMarketDataProvider`: 通过 AkShare 拉取日线与实时报价，支持多种接口回退。
- `EastmoneyMarketDataProvider`: 通过东财接口拉取日线与实时报价，支持重试。
- `OfflineMarketDataProvider`: 从 `data/offline/` 读取离线缓存，`get_quote` 使用最新日线 close。
- `FallbackMarketDataProvider`: 主数据源失败时切到备用数据源。
- `SplitMarketDataProvider`: 把“历史日线提供者”和“实时报价提供者”拼成一个统一接口。

## 常见组合

- 周度选股: 在线行情源 + `OfflineDataStore` 同步。
- 盘中扫描: `OfflineMarketDataProvider` 提供日线，AkShare/东财提供实时报价。
- 简单回测: `OfflineDataStore` 直接读取离线日线。
- 一体化回测: `HistoricalBarMarketData` 用内存中的历史日线模拟任意时点之前可见的数据。

## `AkshareMarketDataProvider`

特征如下。

- 历史数据优先走 `stock_zh_a_hist`，必要时回退到 `stock_zh_a_daily`。
- 实时报价有多级回退链，尽量提高可用性。
- 可导出全市场股票池 CSV，供周度选股作业使用。

## `EastmoneyMarketDataProvider`

特征如下。

- 历史日线通过东财 `kline` 接口读取。
- 实时报价通过东财行情列表接口读取。
- 支持 `adjust`、重试次数、重试间隔等配置。

## 数据约定

- 股票代码使用带交易所后缀的格式，例如 `000001.SZ`、`600000.SH`。
- 日线默认按 `trade_date` 升序使用。
- 离线或 CSV 模式下的 `get_quote` 不是实时成交价，只适合离线验证或回测近似。

## 选择建议

- 需要批量更新和较强容错时，优先用 `FallbackMarketDataProvider`。
- 需要稳定复盘时，优先依赖 `OfflineMarketDataProvider`。
- 需要盘中扫描时，不要只用离线行情源，因为 `Quote` 会退化成上一个收盘价。
