# 三市场策略回测与组合对比

开展独立课题时请遵守[研究隔离与复现](../studies/README.md)。下文演示公共命令。实际实验请显式指定本课题的数据与输出目录，避免多个任务写入同一缓存或结果路径。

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

## 行情核验、修复与复跑

保留原始缓存，另建版本库。第一次使用 `--download` 会访问外部行情服务，只补充参考目录中不存在的文件。已有参考快照时去掉此选项即可离线重建。新一轮下载请换空参考目录，避免混用过期快照。修复库和对比目录必须是新路径。

```bash
vnpy-research govern build --data-dir research_data --references results/governance/references --download --output results/governance/v1
vnpy-research backtest --config results/long_daily/原运行ID/config.json --data-dir results/governance/v1 --output-dir results/governance/v1_runs
vnpy-research govern compare --pair results/long_daily/原运行ID results/governance/v1_runs/long_daily/新运行ID --output results/governance/v1_comparison
```

把运行 ID 换成对应的实际目录名。可重复传入 `--pair 原目录 新目录` 合并多个批次。对比要求配置快照相同、市场和策略组合完整、成交数与订单文件一致。输出 `report.html`、`comparison.csv` 和逐笔 `fills.csv`；同一市场和组合内按时间、代码、方向、成交量和成交价配对，一笔变更计一次移除和一次新增。不同版本间的差异包括行情与回放规则两部分。

如需区分规则和数据的影响，用新版 `backtest` 对原配置及原缓存另跑一遍，再按配对顺序为每个 `--pair` 追加一个 `--control 对照报告目录`。结果分为原收益 → 对照（排除零成交指标）→ 修复后收益（含小时收盘估值）。这是依次替换的差值，不是相互独立的归因。

**使用修复库时须显式传 `--data-dir results/governance/v1`**。默认仍是原缓存。`backtest` 验证版本库中全部 Parquet 的 SHA-256 并将清单复制到结果目录的 `data_release.json`；下载或导入仅应操作原始缓存。清单也记录原始输入、参考快照的哈希和来源。构建时只处理各原序列首尾之间的交易日，不推断上市、退市或停牌。

- `quality.csv` 按标的和周期汇总覆盖、修复、差异与不可用数。`changes.csv` 记录逐条修订、参考值和未解决问题。`actions.csv` 列出拆股、配股、实物分派系数及现金分红修订。行内 `source/quality/factor/updated_at` 分别表示来源、核验结果、日线价格换算乘数和写入时间。旧库来源不明时标为 legacy，不能从行标记推断数据在历史时点已可获得。
- 股票日线按本地日历核验新浪、腾讯不复权价。按拆股及已列明的中信证券配股、腾讯实物分派系数换到原缓存的研究单位，现金分红单独入账。系数用于复现现有口径，不是完整权息库；不额外计配股或获派股票收入。各调整区间先检查重叠收盘价，不能识别时中止。适用于示例股票池及相同价格口径，不用于未经核对的复权 CSV。
- 参考源开高低收差不超过 0.0051，且成交量相差不超过 1% 才可补缺或替换误零；修订已有有效价格还要求参考量不低于原量的 99%。两源可能共用上游，不是交易所认证。不确定时保留原值、记录冲突；[纽交所开盘故障日](https://www.sec.gov/enforcement-litigation/administrative-proceedings/34-104934-s)不自动覆盖。沪深 300 用中证数据，恒指核对新浪及腾讯，标普 500 用 [FRED](https://fred.stlouisfed.org/series/SP500) 校验可用日期的收盘价。
- 港美股按本地交易时段尝试补回完整的 Yahoo 30 分钟子线或有效小时记录。港股半日市 12:06 错标记录需与当日收盘及合计成交量（误差不超过 0.1%）吻合。缺口不插值、不用日线生成信号或成交；使用版本库时，小时回测每日收盘以有效日线收盘价估值，缺失末段的持仓记入 `equity_curve.csv` 的 `close_only`。日线零成交记录保留分红信息，不计入指标或撮合；`data_quality.csv` 的 valid 表示有效记录数，tradable 另列正成交量记录数。

## 沪深 300 与纳斯达克 100 历史动态成分（v4）

研究历史指数选股请优先使用这个版本。它在每个交易日开盘前确定当期股票池，保留后来被调出、被合并或退市的股票。适用区间 2017-01-01 至 2026-12-16，只支持离线日线。

```bash
python -m vnpy_research backtest --config examples/pit_daily.json --data-dir research_data/pit_cn_us_20261216 --output-dir results/pit_cn_us_20261216
```

示例中美股使用严格结算，A 股对未知终止回收额显式采用归零情景。**归零是压力测试，不是已证实的清算结果。** 详见 [数据来源、重建与验收](PIT.md)。本地提交含[研究压缩包及恢复说明](../datasets/README.md)，原始数据库另行归档。下方 v3 是旧的固定名单版本。

## 美股原始资料归档（2026-12-18）

独立目录 `research_data/us_raw_20261218/` 保存下载时的源文件。**不作为 backtest 的 --data-dir**。它与上面的 v4 动态成分库及 `pit-weekly-v1` 随机基准互不覆盖。文件只保存在本机，迁移时须连同 manifest.json 一起备份。

本次 7,020 个输入文件的清单 SHA-256 为 `48325a0a09f1f7334edf4f9aa9d1a3800748b0c4504790636a850f9e7dac1529`。恢复该版本时先比对清单指纹，再执行下方 verify。只用于本地研究，未核实所有源的再分发权限。

| 路径 | 来源与口径 |
|---|---|
| `history/*.parquet` | [us-stocks-daily-all](https://huggingface.co/datasets/younginpiniti/us-stocks-daily-all)，首段 train 与 114 个历史分片。价格表现接近复权序列，不作为原始成交价，不能再叠加现金分红。 |
| `yahoo/*.parquet` | [AmirTrader/YahooFinance](https://huggingface.co/datasets/AmirTrader/YahooFinance)，按文件名识别代码，保留 close 和 adj_close 两列。close 也可能已按拆股调整。 |
| `all_sp500_prices_2000_2024_delisted_include.csv` | [FINSABER](https://huggingface.co/datasets/finsaber-team/FINSABER-reproduce)，包含部分历史退出证券；不代表完整历史成分或全市场退市库。 |
| `nasdaqtraded.txt` | [Nasdaq Trader](https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqtraded.txt) 当日证券目录，不能反推历史上市资格。 |
| `delisted_companies.csv` | [Quotelinks](https://www.quotelinks.com/delisted-stocks-report.html) 大型公司退市事件线索（[研究字段 CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)），不等于最终结算条款。 |

```bash
# 离线核验、生成独立报告（输出须为新目录）
python -m vnpy_research.governance.us_raw verify --root research_data/us_raw_20261218
python -m vnpy_research.governance.us_raw audit --root research_data/us_raw_20261218 --output results/us_raw_audit_01
# 仅需联网重新取得公开数据时使用。中断可在同目录续传，不覆盖已冻结目录。
python -m vnpy_research.governance.us_raw fetch --root research_data/us_raw_new
```

三份价格档案固定上游版本和校验值；证券目录和退市事件为动态文件，重新下载不能还原旧快照。用 `summary.json` 查汇总，`quality.csv` 查每个代码的起止日期、重复日、价格和成交量异常，`coverage.csv` 查原始代码在各源的最后日期。仅按代码原样对照，不推断代码复用、改名、证券类型及存续期间。2025 年首尾交易日端点收益对比只使用两天均有正成交量和正价格的交集；相近不证明各源独立或已通过全历史价格验收。

## 美股离线日线：纳斯达克 100（2026-12-16 快照）

这是**当前证券名单的历史行情**，不是点时成分库。不要用它声称“当年投资纳指成分”的收益。每只证券有各自的起点，交易所后缀表示快照时归属。未将已退出的证券、含息历史档案、分钟数据混入回测库。港股和 A 股不走此入口。

### 读取与重建

直接使用已发布目录（断网运行），在项目根目录执行：

```bash
.venv/bin/python -m vnpy_research backtest --config examples/us_ndx_daily.json --data-dir research_data/us_ndx_20261216
```

[示例](../examples/us_ndx_daily.json)中可换股票或策略。先查 `quality.csv`：`first` 是保留区间起点；`earliest_start` 是具备连续 120 日预热的首个交易日，空白表示暂不能跑。指定其他起点时仍检查当天之前的预热完整性，窗口超过 120 日的策略按最长窗口检查。以报告的 `data_quality.csv` 为准。超出日期范围、预热不足或小时线请求不能运行。基准为 NDX 价格指数 + 初始股票池等权持有，并非默认缓存的标普 500。

输入是本地已冻结并含 SHA-256 清单的 `offline_20261217`（名单、两源日线、Yahoo 权益、Nasdaq 指数），以及独立的 Yahoo NDX 快照。仅在指数参考文件缺失时可追加 `--download-index` 联网补取。重建必须选择新的发布目录：

```bash
.venv/bin/python -m vnpy_research govern us-ndx --data-dir research_data/offline_20261217 --index-reference research_data/us_references_20261216/NDX.json --output research_data/ndx_rebuild
```

发布层为 `US/<代码>.NASDAQ/1d/<年份>.parquet`，索引另放 `US/NDX`。本地查询不需要数据库服务。例如 DuckDB SQL：

```sql
SELECT timezone('America/New_York',to_timestamp(stamp))::DATE AS session_date,
       open, high, low, close, volume, split, source, quality
FROM read_parquet('research_data/us_ndx_20261216/US/AAPL.NASDAQ/1d/*.parquet')
ORDER BY stamp DESC LIMIT 5;
```

### 验收标准

- 发布只针对 2016-12-16 至 2026-12-16 的冻结样本。依据上市、合并、分拆及双源一致区间截断历史，边界见 manifest.cutoffs。例如 [HON](https://investor.honeywell.com/news-releases/news-release-details/honeywell-technologies-launches-independent-pure-play-automation)、[CMCSA](https://www.cmcsa.com/node/44806)、[EXC](https://www.exeloncorp.com/newsroom/exelon-completes-separation-of-constellation)、[WDC](https://investor.wdc.com/stock-information/dividend-history)、[TRI](https://www.thomsonreuters.com/en/press-releases/2026/may/thomson-reuters-announces-cash-distribution-per-share-and-share-consolidation-ratio-for-return-of-capital-and-share-consolidation-transactions)。不把股票分拆、返现并股误当普通拆股。切换新快照需重新审核边界。
- 校验源哈希、代码、交易日、重复键、有限正价、OHLC 包含关系和股票正成交量。每股可信期发布率至少 99%，连续缺口最多 3 个交易日；无可用源、无法解释的分红因子或事件日严重冲突均拒绝发布。指数只取交易日，不要求成交量；收盘相差超过 0.03 点时用 [FRED](https://fred.stlouisfed.org/data/NASDAQ100) 已核对的收盘选择整根日线，见 `index_check.csv`。
- 与 Nasdaq 比较，默认采用 Yahoo 整根日线。收盘差 > max(0.0051 美元，Nasdaq 收盘 × 0.25%) 或任一 OHLC 差 > max(0.0051 美元，Nasdaq 收盘 × 2%) 则隔离整日，不插值。其余 OHLC 差超过 0.0051 美元记 price_watch，仅成交量差超过 1% 记 volume_watch；单源有效则显式标识来源。阈值为本项目**日线价格策略**研究容差，不适用于量价、流动性或高频策略。详见 `exceptions.csv`。
- 美元、统一拆股单位，普通拆股 `split` 只留痕、不重复增股，历史可买股数存在近似。[Yahoo Adj Close](https://help.yahoo.com/kb/SLN28256.html) 仅用于校验股息和价格因子的一致性（误差上限 0.00002，非独立股息核验）。`us_actions.csv` 是唯一分红入口；record/payment 为模拟的前交易日和除息日，不是实际登记/支付日。除息日按隔夜持仓计税前股息，换算已完成 OHLC、止损和待成交单，不再用含息价格计算收益。
- `sensitivity.json` 是无持仓条件的输入敏感度测试。两源同时有连续 55 日历史及当日有效行情才比较。published 为窗口完全未触及隔离日，review 为包含隔离日的窗口。突破/跌破不一致率分母是至少一源触发的窗口，ATR20 相对差异以 Nasdaq 为分母。另对 Yahoo 当日决策收盘价做 ±5、10、25 bp 边界试验，统计任一方向会翻转判断的窗口，不改历史、成交或基准。窗口重叠，不能解释为独立样本、实际下单率或净值鲁棒性。逐日源间差异见 `sensitivity.csv`。

## A 股动态前复权（v2）

对已治理的沪深股票池单独构建。需要 v1、相应的新浪和腾讯原始参考行情、[A 股 PIT 快照](https://github.com/noblechang/a-share-data)及公司行为快照。以下在项目根目录运行；目标目录必须不存在。首次联网追加 `--download-through 2026-12-16`，后续去掉该选项即可完全离线重建。不要混用不同截止日期的快照。

```bash
vnpy-research govern cn-actions --data-dir results/governance/v1 --pit research_data/offline_20261217/cn/ashare_pit.duckdb --references results/governance/references --events research_data/rights_20261216 --output results/cn_v2
vnpy-research backtest --config examples/cn_adjusted.json --data-dir results/cn_v2 --output-dir results/adjusted
```

**显式选择 v2 数据目录才启用**。原缓存、v1、其他市场维持旧口径；不要直接对 v2 使用 download/run。用同一份配置及 `--data-dir results/governance/v1` 作对照，再 `govern compare --pair 旧运行目录 新运行目录 --output 新对比目录`。清单记录输入哈希、每只股票核验区间和日线来源；回测校验行情与事件文件哈希。v2 不包含港美股，基准指数和原价小时线沿用 v1。

- `bonus.parquet`、`rights.parquet` 是东方财富全市场方案底稿（送股、转增、派现、配股比例为**每十股**）；`market_review.csv` 是沪深与 PIT 因子日期不一致或重复的初筛清单，不代表全部错误或已通过验收。不会从底稿自动推断现金或入账。只加载 `cn_actions.csv` 核准事件，金额与比例均按**每一登记股**，普通及特别股息同日合并；巨潮与东方财富不一致须有实施公告佐证。缺失上市日、因子变动与事件无法匹配、行情口径冲突则拒绝发布。
- 原始日线以 PIT 未复权价为主；超出快照部分使用新浪、腾讯一致的 OHLC。除权乘数取当日除权参考价 / 上日收盘，与 PIT 累计因子比值核对（消除因子截位误差）；快照后用新浪相邻后复权因子比值还原到分，标注 `Sina:hfq_rounded`。参考价不等于实派金额，差异化分红也不例外。
- 选股窗口截至上一交易日，交易窗口在当天开盘前再纳入当天生效的除权。仅换算此前 OHLC、止损及跨日挂单风险距离，原始成交量不变。信号不使用当日日线作历史。实际开盘价加滑点撮合，按原价估值；停牌时换算陈旧估值，不造交易。等权基准同样按真实股数和事件记账。
- 登记日收盘锁定资格，除息确认税前应收款，支付日开盘入可用现金；未模拟税费差异及日内到账时刻。送转与配股按整股向下取整。配股在首缴款日现金够则全额认购，否则放弃；缴款至除权按预付款计，除权增加股份和成本。只支持全仓退出，新增股份未上市时整笔退出等到上市后执行，未模拟原股先行部分卖出。分红及配股款以分为单位四舍五入。每组发生的权益流水见 `entitlements.csv`，未到账金额见 `equity_curve.csv` 的 `receivable`。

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

### 固定海龟，比较选股的影响

使用 [turtle_selectors.json](../examples/turtle_selectors.json) 和 [历史成分库](PIT.md)：

```bash
python -m vnpy_research backtest --config examples/turtle_selectors.json \
  --data-dir research_data/pit_cn_us_20261216 --output-dir results/pit_cn_us_20261216
```

每个市场单独比较 6 组。前 4 组每周排名选 10 只：20 日动量（对照）、60 日动量、20 日低波动、接近 55 日高点。另两组使用 50/120 日均线过滤或不做二次筛选，候选数量可变。每组都使用同一 55/20 海龟规则、ATR20、1% 风险、2 ATR 固定止损、单边各 5 bp 的佣金与滑点。每周只更新候选，不按周强制卖出或调为等权；持仓数量可能多于 10 只。

打开 `report.html` 对照同市场的累计收益、分年度收益、回撤、平均仓位和拒单。选股差为相对 20 日动量的累计收益差（百分点）。平均仓位是每日股票市值占权益的比例的均值。多个信号争用现金时，先卖后买，同方向按代码顺序处理，可能部分成交或拒单，排名不决定资金分配顺序。指数收益、期初等权持有和全成分海龟是三种不同的参照。该实验比较完整策略组合，不能单独识别选股因子的因果效应。

### 每周随机抽股对照

先跑上面的 `turtle_selectors.json`。将 `--source` 指向这次包含 config.json 的结果目录（替换运行 ID），输出指向新目录：

```bash
python -m vnpy_research.random_control --config examples/turtle_selectors.json \
  --source results/pit_cn_us_20261216/turtle_selectors/运行ID \
  --data-dir research_data/pit_cn_us_20261216 --output results/random_control \
  --runs 100 --count 10 --seed 20261216
```

- 仅支持同一海龟参数的周选股 PIT 日线实验。逐市场检查配置和发布清单，按原快照重放所有策略，逐日权益和汇总必须吻合。每条路径独立维护持仓、委托、现金、公司行动和止损，日线窗口及当日海龟指标只算一次。
- 每市场每次试验使用 `SHA256(主种子:市场:试验序号)` 的十六进制字符串初始化 Python Random，试验从 1 开始。每周首个交易日前，将当期未终止且上一交易日有有效行情的成分按代码排序，等概率无放回抽样。周中调出只删除，不递补。抽样不要求动量、波动率等选股指标预热，海龟入场仍须有完整窗口。随机组不匹配换手、实际仓位、行业或波动率。
- `experiment.json` 记录配置和种子；`CN/US` 前缀的 `_selections.csv`、`_equity.csv`、`_trials.csv` 分别保存名单、每日权益、各试验指标。`distributions.csv` 是分位数，`comparison.csv` 的 random_below 为严格小于策略值的次数（回撤按负值比较），upper_tail_plus_one 为 (随机值不低于策略的次数 + 1) / (有效试验数 + 1)。同一次历史的不同抽样不等于独立市场样本；候选数不一致的组合只作参照。

### 固定选股基准 pit-weekly-v1

今后比较选股时直接使用这一版随机样本，**不重新抽股**。在仓库根目录运行 `python -m vnpy_research.datasets init`，将本地版本化的两个压缩包恢复到 `research_data/pit_cn_us_20261216/` 和 `research_data/random_pit_weekly_v1/`。日常用 `python -m vnpy_research.datasets verify` 离线核验。

```bash
python -m vnpy_research.breadth evaluate --config examples/turtle_selectors.json \
  --data-dir research_data/pit_cn_us_20261216 --baseline research_data/random_pit_weekly_v1 \
  --output results/selector_check_01
```

输出必须是新目录。复制示例配置到同目录，修改 `selectors` 即可复测，例如新增 `"mom40": {"name": "momentum", "frequency": "weekly", "lookback": 40}`。仅运行配置中参与配对的排名与趋势选股；跳过不限制数量的 fixed。此命令将 top_n 依次替换为 5、10、20、30、50，均线趋势先要求收盘价 > 快线 > 慢线，再按快线/慢线降序、代码升序取至多 N 只，不够不补。普通 backtest 未指定 top_n 的趋势过滤保持原样。当前版本需要 120 日预热、周频、同一 PIT 发布、区间、市场参数、交易成本和海龟规则，改动这些条件需另建基准。

- 主对照是每周 10 只，其他档位检查对候选数的敏感性。每市场 100 个独立账户路径，读 `{市场}_rankings.csv` 中每个试验、每周的有序名单前 N 只。前 10 只来自种子 20261216 的原实验，另用独立随机流在 10 只内打乱顺序并从剩余合格成分里无放回抽 40 只。周中调出或终止只删除，不补选；排名不改变订单优先级。使用清单及 22 个 CSV 的 SHA-256 校验完整性。
- 查看 `report.html`、`comparison.csv` 和 `random_summary.csv`。同市场同档位 `*_wins` 为严格胜过随机路径的条数，`*_delta` 为相对随机中位数的差值；回撤用负值。分段按 2021 年最后收盘权益切开，沿用持仓。随机组的 `above_10`、`median_diff_10` 对同编号 10 只组逐一比较。注意实际入选数、仓位、回撤与拒单差异，不能把同一段历史上的多次抽样当成独立市场样本。
- 仅当需要从原始实验恢复时，才使用 `python -m vnpy_research.breadth freeze --source results/random_control --baseline 新目录`。需要上文同版 10 只、100 次实验的原始输出。重建会核对原名单及 10 只组的权益和统计，不能覆盖已有目录。基准清单 SHA-256 已锁定在 `breadth.py`；交易引擎、公司行动等实现变化后应另外复核，不直接混用旧结果。

### 自定义组合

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
| 选股 | low_volatility | 用最近 `lookback + 1` 个有效收盘价计算简单日收益，按其方差升序取前 `top_n` 名。至少 2 个收益观测，同分按代码升序。 |
| 选股 | near_high | 按最近收盘价 / 最近 `lookback` 根已完成日线的最高价降序取前 `top_n` 名，同分按代码升序。此处包含最近完成日，买入仍需后续收盘突破。 |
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
