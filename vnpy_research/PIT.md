# 历史成分与终止交易数据（PIT，schema 4）

适合比较基于沪深 300、纳斯达克 100 **当时成分**的日线策略，不是两地全市场、历史指数权重或带原始公告时间的证券主库。PIT 在这里指按生效日恢复交易资格；历史文件可能事后修订。不能保证完全没有幸存者偏差、公司行动偏差或前视偏差。

## 直接使用

在项目根目录安装 `.[research]` 后，使用本地发布目录和 [示例配置](../examples/pit_daily.json)：

```bash
python -m vnpy_research backtest --config examples/pit_daily.json \
  --data-dir research_data/pit_cn_us_20261216 --output-dir results/pit_cn_us_20261216
```

- 选股、策略、费用、起止日期可以换。示例是每周 20 日动量前 10 + 海龟，信号后下一可交易日开盘撮合。股票池 CSV 路径相对配置文件；回放时校验区间内的完整快照和手数，不能换成期末名单或删掉数据不全的标的。子区间用起始日前或当日最后一份快照初始化。仅支持 2017-01-01 至 2026-12-16，2016 年只用于预热。
- 若需要只看策略、排除等权基准上的未知清算事件，设 `benchmarks: false` 并将 `terminal_policy` 设为 `strict`。默认严格模式下，策略或启用的基准真正持有未核准终止证券时，该市场会被拦截，不因某支股票后来退市提前剔除。示例 CN 使用显式 `zero`，US 使用 `strict`。另跑 CN `last_mark` 可观察敏感性；前者按零回收，后者按最后账面价回收，都不代表真实成交，也不是数学上下界。
- `data_release.json` 记录本次发布清单；`data_quality.csv` 反映整个加载期（含预热及调出后），与仅统计在池期间的覆盖率不同。策略清算原因在 `trades.csv:exit_reason`，非市场成交不记撮合手续费；后续现金在 `entitlements.csv`。等权基准是**期初成分等额预算、买入持有**，并非随指数调仓；终止事件见 `benchmarks.csv:terminal_events`。指数基准为价格指数，并非含息收益。

## 文件与时序

目录 `research_data/pit_cn_us_20261216/` 的 `manifest.json` 记录两个市场的覆盖摘要及文件 SHA-256，`inputs.json` 记录本地原始输入摘要。下表的 M 表示 CN 或 US。文件应整体复制，避免混搭版本。

| 文件 | 含义 |
|---|---|
| M_membership.csv / M_changes.csv | 生效日开盘起的全量快照 / 增删与改名记录。2017-01-01 是初始锚点，非交易日。 |
| M_intervals.csv | `entry <= d < until`。多次入池、改名分段。censored 表示右端截断，非已知调出。 |
| M_securities.csv | 首末记录、最后成交、首个不可交易日、结算日、现金、换股比例与依据。first_bar 不一定是上市日。 |
| M.parquet | 当地日期 d、稳定 ID symbol、OHLCV、st、source、quality，含指数和调出后记录。 |
| M_sessions.csv / M_gaps.csv / M_review.csv | 每日成分覆盖、在池缺口或已停止交易、全时段待核对记录。 |
| cn_actions.csv / us_actions.csv / US_liquidations.csv | 权息及清算支付事件。 |

不要将 `until`、`last_trade`、`end_exclusive`、回收价或完整历史名单用于选股特征。开盘按当日生效名单、上一交易日已完成行情选股；周内调出立即取消新买入资格及待买单，不强平已有仓位。停牌、缺失和隔离日不撮合、不补造 K 线。到终止日撤单、停止交易；延期换股等到约定日才有现金，此前沿用上次估值，存在估值滞后。美股 ID 后缀 NASDAQ 是内部市场路由，不代表调出后一直在该交易所挂牌。

## 来源与已知限制

- 沪深 300：按 [BaoStock](https://baostock.com/) 的历史成分查询日期，从 2026-12-16 开始，按返回 updateDate 的前一天向前回溯。按 [中证名单](https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/cons/000300cons.xls) 2026-12-17 本地快照做期末集合校验，不用次日名单回填。历史中出现更新迟到，按定期调样和特殊摘牌日重建 6 个生效日，去除 2025-08 的一周反转，映射见 [membership.py](governance/membership.py)。例如 [2021 年 6 月调整](https://www.sse.com.cn/market/sseindex/diclosure/c/c_20210528_5476672.shtml)、[2022 年 12 月调整](https://finance.sina.com.cn/chanjing/cyxw/2022-11-27/doc-imqmmthc6122975.shtml)。未逐期取得官方全量历史文件，短期变动仍可能遗漏。
- A 股价格：[离线历史包](https://github.com/noblechang/a-share-data) 的原价和停牌标志，2026-09-24 拼接 BaoStock 后段并校验重叠行情。巨潮、新浪和东方财富权息；现金、送转、配股按事件分开处理。缺上市日或付款日用除权日近似（source 有 proxy），存在少数参考价与方案反推值差异；[庞大集团重整](https://file.finance.sina.com.cn/211.154.219.97%3A9494/MRGG/BOND/2019/2019-12/2019-12-27/13172540.PDF) 未把债权人受让股计作原股东送股。
- 纳指 100：从 [n100tickers](https://github.com/jmccarrell/n100tickers) 年初名单逐次增删，检查跨年连续性和期末 Nasdaq 快照。股类分开，数量可能多于 100。FB/META 等沿用同一证券 ID；[QVCA 改名](https://www.sec.gov/Archives/edgar/data/1355096/000110465918017857/a18-8242_1ex99d1.htm) 按 2018-03-12；[FOX/FOXA 代码复用](https://www.nasdaqtrader.com/TraderNews.aspx?id=dtn2019-05) 在 2019-03-19 分开新旧主体。ticker 是历史名单标识，symbol 是研究键，不是完整的历史路由表。
- 美股价格：仍有连续历史的使用 Yahoo/Nasdaq，终止交易的使用腾讯/新浪的历史段，按证券事件截断。拆股统一研究单位，股息为税前，通常按除息日入账。部分历史股息由新浪复权因子反推；旧 FOX 的历史股息不全。特殊分拆、合并、ADR 换算用单一价格序列近似，不能等同实际持有分拆后的所有股票。v4 的覆盖面大于 v3，**不意味着所有数据质量高于 v3**。
- [终止事件](governance/terminals.py)：现金收购按每旧股对价；换股按后继证券首个约定可交易日开盘价折现为立即变现的现金，不继续持有后继股票。可能与真实到账日、滑点、零股和税费不同。按 [ALXN 收购公告](https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2021-136) 使用原 ADR 单位；FOX 采用现金选择权近似；CELG、WBA、HOLX 不估未确定或有支付。QVC 按 [重整记录](https://www.sec.gov/Archives/edgar/data/1254699/000125469926000034/qvcg-20260930.htm) 于 2026-08-06 注销为零。YHOO/AABA 在 [解散前分配](https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2019-184) 后，将余下权益暂记零，之后只计 [实际支付的清算款](https://altaba.com/investor-faqs/)，不预估未来回款。后续现金会更新原持仓最终损益，不回写历史净值。

## 重建与验收

离线重建依赖已经冻结的文件，不会联网或覆盖现有发布目录；原始快照和大文件不入 Git。若只跑回测，复制完整发布目录就够了。

```bash
python -m vnpy_research govern pit \
  --data-dir research_data/offline_20261217 \
  --sources research_data/pit_sources_20261216 \
  --events research_data/rights_20261216 \
  --supplement results/cn_actions_20261217/supplement.csv \
  --index-reference research_data/us_references_20261216/NDX.json \
  --output research_data/pit_rebuilt_20261216
```

源目录含年度 YAML、中证 XLS、hs300 成分、tail 原价尾段、cninfo 权益，以及 yahoo、tencent、daily、factor 等历史文件。换日期不是仅改文件夹名：须重新冻结源、检查调样和证券生命周期、更新锚点和结算条款，再生成新版本。

- 发布时检查本地交易日历、每日成员唯一性与数量（CN 300，US 100–105）、成分早于行情首日、重复或非法 OHLCV、终止后仍有行情、基准缺口。成分日缺失或隔离超过 0.1% 拒绝发布。回放另查每只证券从首条记录至终止前、含预热的有效覆盖度，低于 99% 或连续缺失超过 3 日则拦截。明确停牌不当成缺失。
- 美股收盘差超过 max(0.0051 美元, 0.25%) 或 OHLC 最大差超过 max(0.0051 美元, 2% × 参考收盘) 时原则上隔离。对已列明的价格单位差异、低价股精度例外用 basis_watch、rounding_watch 单列；single 表示单源，price_watch、volume_watch 表示待观察，均不等于双源完全确认。成交量敏感策略需要再验。
- 覆盖率只回答“有多少成分日能解释”，不保证成分来源与价格逐条正确。比较策略时固定同一发布版本、区间、交易成本和终止假设。不能把期末名单漏掉的成分日比例当成收益高估比例。
