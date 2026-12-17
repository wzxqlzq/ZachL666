# 三市场策略回测与组合对比

每种选股与交易配对在每个市场独立建账。同一账户内按时间同步回放全部标的，共用一笔本币现金。不会启动 vn.py 的 MainEngine、读写提醒账户或发送邮件。

## 运行

在项目根目录的 Python 虚拟环境中执行：

```bash
python -m pip install -e '.[research]'
vnpy-research run --config examples/strategy_matrix.json
```

也可用 `python -m vnpy_research` 代替 `vnpy-research`。只下载并检查用 `download`，仅读取本地缓存用 `backtest`：

```bash
vnpy-research download --config examples/strategy_matrix.json
vnpy-research backtest --config examples/strategy_matrix.json
```

打开终端打印目录中的 `report.html`。图表内嵌在文件中，断网也可打开，系统需要中文字体。报告内的 CSV 下载链接依赖相邻目录，分享时请保留目录结构。单策略模式仍可使用 `vnpy-research run --config examples/turtle_global.json`。

默认目录为 `research_data/<市场>/<代码>/<1d或1h>/<年份>.parquet` 和 `results/<name>/<运行ID>/`，可用 `--data-dir`、`--output-dir` 修改。数据按 UTC 秒存储，回放按当地时区。首次下载使用新浪财经（A 股小时线）和 Yahoo Finance（三地日线、港美股小时线），后续只补缺口，`--refresh` 显式请求全段并覆盖有效记录。免费源可能限流、限制历史跨度或修订行情，请遵守各数据源使用条件。不同数据集建议用不同缓存目录，不要同时写同一目录。

## 长区间回放和两条基准

[日线](../examples/long_daily.json)和[小时线](../examples/long_hourly.json)各有 A 股、港股、美股各 12 只，3 种选股 × 2 种交易，共 18 次独立模拟。固定样本用于验证链路，有幸存者及可得性偏差，并非当时的指数成分（例如港股候选 00011 缺行情，示例采用 00939）。两份配置跨度不同，比较频率时要先对齐起止日期。

```bash
vnpy-research run --config examples/long_daily.json
vnpy-research backtest --config examples/long_daily.json
vnpy-research run --config examples/long_hourly.json
```

- `interval: "1d"` 仅需日线。开盘先处理旧单，收盘再决策，下一有效交易日开盘执行；通道、均线和 ATR 都不看当天日线。`1h` 是日线指标、K 线收盘决策、下一有效时段开盘执行。两者都按本地交易日历，缺失不插值。
- 小时数据首次使用需先 `download` 或 `run`。免费源范围随时间滚动；港美股本次请求受最近 730 天限制，A 股新浪最多请求 1970 根，腾讯备用仅覆盖近期。固定示例超出可用区间时改用近期窗口或本地 CSV，勿用日线拼小时线。Yahoo 主接口失败或返回不全时用备用域名重试，不是独立数据供应商。沪深300价格指数走腾讯，缺口尝试东方财富；恒指和标普500用 Yahoo。各标的按年落盘，中断后可重新运行补缺；`backtest` 永远离线。
- 顶层 `"benchmarks": true` 启用对照（默认关闭）。价格指数从首日开盘到每日收盘，不含分红、佣金；期初等权用**初始股票池**等额分预算，首个有效日开盘买入，按相同费率、滑点和整手取整，余款留现金，现金分红不再投，不随成分变化调仓。两条每日净值在 `<市场>/benchmarks.csv`。超额为累计收益率相减，单位百分点。启用后若指数首日开盘缺失或覆盖不足，则拦截该市场。
- 可在市场内配置 `"suspensions":{"601088.SSE":[["2025-08-04","2025-08-15"]]}`，含首尾，仅用于已核实的全天停牌（[示例公告](https://big5.sse.com.cn/site/cht/www.sse.com.cn/disclosure/listedinfo/announcement/c/new/2025-08-16/601088_20250816_0ATF.pdf)）。停牌期间不撮合、不计入指标和小时线预期，日线仍校验数据及分红；如与正成交量数据冲突则报错。未知缺口不能当作停牌。

## 指数和自定义股票池

先独立保存名单。目标文件须不存在，不指定月份时是**固定池**。当前名单取自[中证](https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/cons/000300cons.xls)、[恒指公开表](https://zh.wikipedia.org/wiki/恒生指數)、[标普成分表](https://github.com/datasets/s-and-p-500-companies)，以[港交所证券表](https://www.hkex.com.hk/Services/Trading/Securities/Securities-Lists?sc_lang=en)和 Nasdaq Trader 的 nasdaqlisted、otherlisted 补交易单位、交易所。公开整理表可能滞后，使用前核对日期及成分。

```bash
vnpy-research universe --index csi300 --output research_data/universes/csi300-current.csv
vnpy-research universe --index hsi --output research_data/universes/hsi-current.csv
vnpy-research universe --index sp500 --output research_data/universes/sp500-current.csv
vnpy-research universe --index csi300 --months 2026-08 2026-09 --output research_data/universes/csi300-monthly.csv
```

在示例中，把对应市场的 `symbols`、`lot_sizes` 和无关的 `suspensions` 换成 `"universe_csv": "../research_data/universes/csi300-monthly.csv"`，路径相对配置文件，例中起止日期可设为 2026-09-01 至 2026-10-30。自定义 CSV 格式如下：

```csv
effective,symbol,lot_size
2025-01-01,600519.SSE,100
2025-01-01,600036.SSE,100
2025-02-01,600036.SSE,100
```

每个生效日是完整名单，不是增量；`effective` 整列省略或全空为固定池。首份快照须不晚于回测开始日，选股前仅取当日已生效的最新一期；周中调出立即禁买且撤未成交买单，调入要等下一次选股。快照和手数写入结果配置，复跑无需原始名单文件。

`--months` 使用[按月存档](https://github.com/yfiua/index-constituents)，每期保守地从次月 1 日起生效，未指定的月份沿用上一期；不等同于逐日历史成分或精确公告时间。当前的交易所和整手数不一定适用于历史；如历史代码已失效，传 `--metadata` 指向含 `symbol,lot_size` 的覆盖表。历史交易单位暂按每只股票固定值处理。行情从首次生效前预热至回测结束，覆盖退选后仍持仓的可能；新股预热不足、退市后缺行情等会拦截市场，不静默剔除。建议先 `download` 看质量报告。

## 组合实验

[strategy_matrix.json](../examples/strategy_matrix.json) 定义三个市场、三种选股和两种交易策略。每个市场只准备一次行情，按本次所有配对需要的最长窗口预热。每个选股方案只生成一次候选快照，配对的各交易策略共享相同快照，不共享持仓、资金、挂单或信号去重状态。

- `selectors` 和 `strategies` 是以方案 ID 为键的对象。ID 以小写字母开头，可用小写字母、数字、短横线及单个下划线，最长 48 字符，不能以下划线结尾。相同算法可以用不同 ID 定义多组参数。
- 默认跑全部配对。如下是替换示例配置对应字段的片段，保留 `markets` 等其余字段。只指定三组配对，三个市场共九次回测。删除 `pairs` 则自动跑全部配对。不要混用旧版单数 `strategy`。

```json
{
  "selectors": {
    "all": {"name": "fixed"},
    "mom20": {"name": "momentum", "frequency": "weekly", "lookback": 20, "top_n": 2}
  },
  "strategies": {
    "turtle": {"name": "turtle", "risk_per_trade": 0.01},
    "ma10_30": {"name": "dual_ma", "fast": 10, "slow": 30}
  },
  "pairs": [["all", "turtle"], ["mom20", "turtle"], ["all", "ma10_30"]]
}
```

### 选股与交易口径

| 类型 | name | 规则 |
|---|---|---|
| 选股 | fixed | 保留配置的全部股票。 |
| 选股 | momentum | 按最近收盘价除以 `lookback` 个交易日前的收盘价减一，降序取前 `top_n` 名；同分按代码升序。默认 20 日、2 名，允许负收益。 |
| 选股 | trend | 最近收盘价严格高于快均线，快均线严格高于慢均线，默认 50/120 日。 |
| 交易 | turtle | K 线收盘严格突破前 55 日高点买入，严格跌破前 20 日低点退出。 |
| 交易 | dual_ma | 此前已完成日线的快均线高于慢均线且 K 线收盘高于快均线时买入；快均线低于慢均线退出。默认 10/30 日，判断均线状态，不要求当日首次交叉。 |

选股在固定池或当期成分中进行，不内置历史全市场市值或 ST 数据。动态选股在区间首个交易日开盘前初始化，随后按 `frequency` 每交易日（默认 `daily`）或每个自然周首个交易日（`weekly`）更新。只看截至上一交易日的日线，缺少上一交易日行情的股票不参加当次动态筛选。落选取消待成交买单；已有持仓继续估值并按原策略退出，不因落选强制清仓。

两种交易策略都在各自配置里设置 `atr_window`、`risk_per_trade` 和 `stop_atr_multiple`，默认使用 ATR20、1% 单笔风险和 2 ATR 固定止损。止损也只在 K 线收盘判定。配置不同风险参数时，“交易差”会包含仓位差异。

### 读懂对比

- 总览中点击任一市场的数值，可切到该组合；筛选同一选股或同一交易策略，查看净值曲线和排名。无成交与亏盈相抵的零收益可通过成交次数区分。
- `comparison.csv` 每行是一组配对在一个市场的结果。首个配对定义两条对照轴。例如首组为 `all × turtle`，则 `mom20 × ma10_30` 的选股差是相对 `all × ma10_30` 的变化，交易差是相对 `mom20 × turtle` 的变化。缺少对应配对时留空，收益与回撤差用百分点表示，夏普差用绝对值之差表示。两项是独立对照，不能直接相加。
- `<市场>/selections_<选股ID>.csv` 保存选股依据日期、实际生效日、候选数和代码。各组合的交易文件在 `<市场>/<选股ID>__<交易ID>/`。复跑请保留行情和结果目录中的配置快照。

## 修改示例

- 编辑 [turtle_global.json](../examples/turtle_global.json)。可以删除整个市场，或更改各自的 `symbols` 和 `initial_cash`。A 股使用六位代码加 SSE/SZSE，默认 100 股；港股用五位代码加 SEHK，必须在 `lot_sizes` 逐只配置；美股用 NASDAQ/NYSE/BATS，默认 1 股。
- 默认最近六个自然月，截止各市场均已过去的日期。用顶层 `"start": "2026-06-17", "end": "2026-12-16"` 指定固定区间（含首尾），优先于 `lookback_months`。复现请指向输出目录的 `config.json` 并保留当时的数据缓存。
- `strategy` 设置日线窗口、ATR 倍数和风险比例，`execution` 以基点指定单边费用与滑点。可在某个市场内设置如 `"execution": {"commission_bps": 8}` 覆盖全局值。

## 使用自己的数据

```bash
vnpy-research run --config examples/turtle_global.json --csv-dir ./quotes --data-dir ./my_cache
```

在目录中提供每只股票的 `<代码>.1d.csv`，如 `00700.SEHK.1d.csv`；小时模式还需 `<代码>.1h.csv`。启用基准时另提供对应的 `CSI300.1d.csv`、`HSI.1d.csv`、`SP500.1d.csv`。UTF-8 编码，首行列名如下，最后两列可选：

```csv
datetime,open,high,low,close,volume,dividend,split
2026-06-17,100.0,103.0,98.0,101.5,500000,0.50,0
```

日线提供交易日期，含起始日前至少 120 个交易日（策略需要更长历史时相应增加）。小时线提供当地时段**起始时间**，例如 `2026-06-17T09:30:00+08:00`，无时区时视为当地时间。正常交易日的起点：

- A 股：09:30、10:30、13:00、14:00。
- 港股：09:30、10:30、11:30、13:00、13:30、14:30、15:30。与 Yahoo 小时标签对齐并剔除午休，保留短时段。
- 美股：09:30 至 15:30，每小时一根。按纽约时间处理夏令时和提前收市。

CSV 日线使用未调整的 OHLC 和除息日每股本币 `dividend`。`split` 为每旧股对应的新股数（如 1 股拆为 4 股填 4，0 或 1 表示无事件）。导入时按完整文件中的事件将此前价格和每股分红除以比率、成交量乘以比率。Yahoo 的 OHLC 及每股分红按已折算拆股处理，不再二次调整；不使用含分红的调整收盘价。持仓和手数均按统一折算单位模拟，不复原当年的真实股数、碎股及逐次手数变动。若原始小时线跨拆并股，先在外部统一日线和小时线口径，去掉已处理的事件，使用独立缓存目录。发现新拆股时应在新目录重建整段历史，避免增量混用旧价格。

## 解释结果

- `data_quality.csv` 按市场、股票、周期列出覆盖率、异常和缺失时间。相同重复记录去重，冲突重复拒绝。执行时段缺失或成交量为零时跳过信号和撮合，挂单等待下一有效开盘，已有持仓沿用最新价格，权益表的 `stale` 标出相应股票。缺失日线不填造，指标仅使用已获得的历史日线。
- 覆盖率低于 95%、连续缺失超过三个完整交易日、预热不足或拆股比率未知时阻止整个对应市场，其他市场继续，进程退出码为 1。可补齐 CSV 再跑。数据警告不等同于停牌认定。
- `comparison.csv` 和每个市场的 `summary.json` 汇总本币表现。净值含未平仓估值；年化收益率用 252 个交易日复利换算，夏普用日收益样本标准差和零无风险利率，最大回撤按每根执行 K 线计算。胜率、平均盈利/平均亏损绝对值之比及自然日持仓天数只看已平仓交易，未定义值留空。
- `signals.csv` 记录信号价、通道、ATR 和风险预算。以 K 线收盘价严格突破此前 55 日日高点买入，严格跌破此前 20 日日低点或不高于固定止损时退出。ATR 为 20 日真实波幅算术平均，仓位按信号时权益的 1% 除以 2 ATR 向下取整手。固定止损为成交价减信号时 2 ATR。每股每日每方向最多一次。
- `orders.csv` 记录建议与实际股数、拒绝原因及到期委托。相邻两根线可能有相同的收盘和下一开盘时间，成交使用下一根的开盘价加减滑点。卖出优先，同向按代码排序，现金不足缩量，A 股当日买入不得卖出。分红在除息日开盘前按隔夜持仓入账。
- `trades.csv` 记录每笔开仓及其平仓或期末估值，`equity_curve.csv` 保存每个时段的现金、持仓市值、资金利用率和权益。期末不强制卖出。

只做多、不加仓。首版不模拟集合竞价、停牌原因、涨跌停排队、盘口流动性、真实税率、结算细节、人工操作延迟和跨币种换汇。自选样本和简化成本仅供研究，不能代表市场整体表现。
