# vn.py A股选股与海龟提醒

`vnpy_ashare` 是 vn.py 4.4.0 的独立扩展包。它不修改 `vnpy.trader` 或
`vnpy.event`，通过 `BaseApp`、`BaseEngine`、`BaseGateway` 和 `BaseDatafeed`
接入：

- 周线计划默认在 `Asia/Shanghai` 周日 00:30 运行，进程恢复后补跑最近一期；
- 选股规则保留原有严格不等号、均线/成交额/ATR 和海龟趋势过滤口径；
- Tick 只与其日期之前已经完成的日线比较，交易信号只生成邮件提醒；
- `ASHARE_MD` 负责股票合约、日线和轮询行情，`EMAIL_ALERT` 负责 CSV 审计、
  SMTP 和持久化去重，不产生 `TradeData`；
- 标准 K 线存入 `vnpy_sqlite`，应用状态单独存入
  `.vntrader/ashare_turtle.db`。

## 首次运行

从准备作为 Trader 目录的工作目录执行（vn.py 会在其中使用 `.vntrader`）：

```bash
ashare-turtle migrate-config /path/to/legacy-project
ashare-turtle bootstrap
ashare-turtle service
```

转换命令只迁移 `config.json/.env` 中的配置；旧行情、`portfolio.json`、候选池、
信号记录和运行状态不会迁移。`bootstrap` 会重新获取股票池、市值和默认 500 日
日线，并生成首次候选快照。未成功完成 bootstrap 时，`service` 和扫描会拒绝启动。

可用命令：

```bash
ashare-turtle weekly-once [--as-of YYYY-MM-DD]
ashare-turtle scan-once [--dry-run]
ashare-turtle service [--dry-run]
```

`--dry-run` 会生成已撤销的 vn.py 订单结果并写订单意图 CSV，但不会发送邮件、
写去重状态或改变策略的 `LONG/FLAT` 状态。

## 配置

App 配置位于 `.vntrader/ashare_turtle_setting.json`，未配置项使用
`config.DEFAULT_APP_SETTINGS`。SMTP 与数据库继续使用
`.vntrader/vt_setting.json` 的 `email.*` 和 `database.*` 设置。

行情源名称为 `akshare`、`eastmoney`、`csv`、`offline`。`akshare` 实时行情按
原系统的顺序尝试 `stock_zh_a_spot_em`、`stock_zh_a_minute`、
`stock_zh_a_spot`、`stock_zh_a_tick_tx_js`、`stock_individual_spot_xq`，外层再
回退到配置的 `fallback_provider`。

股票列表与市值源相互独立：默认 `universe.provider=akshare`，市值使用
`universe.market_cap_provider=eastmoney`，缺失项再回退到 Tencent。

自定义类放在以下目录，会在 Engine 创建时自动发现：

- `.vntrader/ashare_factors/*.py`：继承 `FactorTemplate`
- `.vntrader/ashare_selectors/*.py`：继承 `SelectorTemplate`
- `.vntrader/ashare_strategies/*.py`：继承 `SignalStrategyTemplate`

`selection.class_name` 和 `strategy.class_name` 选择激活类，同一段 JSON 中声明的
模板参数会传入类。组合因子还可用 `selection.preselection_factors` 和
`selection.final_factors` 配置，每项包含 `class_name` 与 `parameters`。

## 运行边界

首版只支持日线数据和一个激活的信号策略。旧 Web、旧回测、旧 CSV 行情缓存与
旧运行状态不在迁移范围。订单是提醒意图：最终状态为 `CANCELLED`（发送成功、
重复、dry-run）或 `REJECTED`（邮件失败），永远不会产生虚假成交。
