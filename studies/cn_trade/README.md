# 沪深 300 固定周名单的交易策略比较

**已完成十四轮交易研究，最近一次为 023 两层独立预算与止损距离。** 研究问题是，在每周允许开仓的股票完全相同、交易成本和风险预算一致的条件下，改变买入和卖出规则能否改善海龟组合的风险调整后收益？如果有改善，分别有多少证据支持入场时机、退出时机和资金调度这三种解释？

## 隔离范围

- 遵守[研究隔离与复现](../README.md)。本课题 ID 为 `cn_trade`。通过 `python studies/manage.py verify cn_trade` 核验参考副本，通过 `python studies/manage.py new-run cn_trade` 申请实验目录。
- 本研究的规则、实验、核验程序分别放在本目录的 `strategies/`、`experiments/`、`validation/`。通过现有 `vnpy_research.engine.replay` 传入名单和交易规则。沿用本地环境，不改公共引擎、原对话文件或数据发布包。
- 只读参考副本位于 `results/cn_trade/reference/cap80_v1/`。`source.json` 记录原始位置和校验值。只有 `selections.csv` 可作为策略输入，其余六个文件只供复核原海龟账户。以后即使另一项研究更新选股，也不自动跟随。
- 新实验按 `results/cn_trade/001/` 等编号新建，保存规则、代码版本、输入指纹、逐日账户、信号、订单、交易和核验记录。缓存和报告也归入当次目录。结果目录由 Git 忽略，复现时须保留参考副本。导出另用 `/mnt/data/cn_trade/<编号>/`。

## 第一轮固定基线

仅用本地 `research_data/pit_cn_us_20261216/` 的 A 股部分，限沪深 300 各期真实在池的候选股。2017-01-03 至 2026-12-16 共 2,417 个交易日。使用原研究的 cap80，每周按 10/4/4 排名，从前 30 名中按近 60 日相关性上限 0.80 优先选 10 只，沿用原有补位。核对依据日早于生效日、周初历史成分资格和 510 周逐只名单。名单 SHA-256 为 `cb05a389ac16cb59ff70f408676c8f5d30e9249b026e5a642255f777f5cb7ac6`。

候选只约束开仓。每周首个交易日开盘前更新，周中调出只删不补，撤掉失去资格的待买单。已持仓股票按各自规则退出。各账户独立维护资金、持仓和挂单，实际持股可以超过 10 只。

初始资金 1,000 万元。只做多，不加仓。按信号时权益的 1% 除以两倍 ATR20 计算股数并向下取整手。固定止损设在成交价下方两倍信号 ATR，收盘触及或跌破才发出卖单。跳空可能使实际损失超过预算。所有指标窗口用此前已完成的交易日，不含信号日。收盘发信号，下个可交易开盘成交，先卖后买，同向按代码顺序处理。沿用 A 股 T+1、停牌、权息、终止及现金不足处理。单边佣金与滑点各 5 个基点，这是可比性假设，未完整模拟税费和涨跌停排队。

运行前先复现原海龟，逐日对权益、逐笔对成交、部分成交、拒单、撤单、未平仓头寸及公司行动，差异需查明。参考年化收益 21.29%，夏普 1.088，最大回撤 −25.23%。共买入 256 笔，其中 168 笔受现金限制缩量，另有 539 次买单因现金不足被拒。拒单次数含重复信号。

## 第一轮实验

主比较只改一个条件，把 55 日突破改为 20 日突破，保留 20 日低点退出。检验提早参与趋势能否抵消更多假突破、交易成本和资金占用。其余组合探索机制，列出全部结果。

| 买入规则 | 当日条件 |
| --- | --- |
| 55 日突破 | 收盘价严格高于此前 55 日最高价 |
| 20 日突破 | 收盘价严格高于此前 20 日最高价 |
| 均线趋势 | 收盘价 > 10 日均线 > 30 日均线，不要求刚发生金叉 |
| 上升趋势回踩 | 20 日均线 > 60 日均线，当日最低价触及或低于 20 日均线，收盘站回其上 |

每种买入各配两种退出，共 8 个组合，包含海龟原版。两种退出都保留固定止损。第一种在收盘跌破此前 20 日最低价时退出，第二种在此前 10 日均线低于 30 日均线时退出。各条件均在收盘检查。另设一个不等突破的参照账户，在名单内、无仓、无挂单且可交易时即在收盘发买单，沿用 20 日低点退出和止损。该账户允许卖出后重新入场，单列反复交易成本。

## 如何区分卖点和资金影响

1. **固定成交看退出。** 对每种入场，取搭配 20 日低点退出时的全部实际买入，含期末还持有的交易。从同一买入日、成交价和股数出发，分别回放两种退出。只作单笔诊断，不循环使用资金。比较净损益、持有天数、盈利回吐和大赢家保留率。未平仓按期末估值分列，不伪造成交。这批买入受原退出规则影响，不能替代完整账户。
2. **独立账户看结果。** 各组合从头连续回放，逐日对齐，按股票和连续信号合并重复拒单，分解共同买入、提前或推迟、独有信号及受现金限制的成交。记录资金使用率、单股最大权重、前三大持仓占比、换手和成本。下一轮才单独检验单股上限、风险预算等仓位规则。

## 判断和复核

- 主指标用全期扣费后日收益夏普之差，年化按 252 日、样本标准差、无风险利率取 0。同时列出年化收益、最大回撤及修复时间。建议先观察全期和 2022 年以来夏普都高于海龟、两段回撤都不加深的方案。若牺牲收益换取回撤改善，单列取舍。没有满足条件的组合就保留海龟。
- 2017–2021 与 2022 年以来分段对照，后段继承 2021 年末持仓和权益。另报年度、完整 756 日滚动窗口按月末及期末抽样的夏普、最大回撤和胜过同期海龟的比例。重叠窗口只描述稳定性。检查去掉最佳年度、最大贡献个股以及成本翻倍后结论是否改变，另设疑似封板无法成交的压力情景。
- 两个账户的同日收益成对、按连续交易日分块重抽，报告主比较夏普差的 95% 区间，检查不同块长。若区间跨零，标记证据不足。探索组合不因排名第一就视为验证通过。可参考 [Ledoit 与 Wolf 的夏普差检验](https://www.econ.uzh.ch/apps/workingpapers/wp/iewwp320.pdf)和 [Bailey 与 López de Prado 对多次筛选偏差的分析](https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf)。
- 补充验证使用 `research_data/random_pit_weekly_v1/CN_rankings.csv` 同一批 100 条随机周名单的前 10 只，每条名单分别跑海龟和待验规则，比较配对差异。原随机净值仅核验海龟。随机账户共享同一市场历史，只检验交易改进对名单的依赖程度。
- cap80 已结合海龟在这段历史上筛选过。历史分段均为回顾性检验。待选股、交易和评价规则锁定后，再用未参与设计的新增行情做前向验证。后续改动另记版本，不能沿用原版本的未见样本标签。

## 实验记录

- 001 在验证名单后因服务器内存不足退出，没有完整账户，不纳入统计。
- 002 于 2026-12-19 完成。通过全量历史成分校验后，仅保留入选过的 183 只股票的全部日线与权息事件，落选后仍可持有、退出。九个账户使用统一持仓管理及止损规则。T0 原海龟的全部逐日权益、信号、订单、交易、权息记录及汇总均与原参考一致。
- 两段年化和夏普均以 T0 为最高。T2 减 T0 的全期夏普差为 −0.149，60 日循环分块配对重抽 5,000 次的 95% 分位区间为 [−0.492, 0.188]。未发现稳定改进。T6 回踩买入配 20 日低点退出的全期最大回撤最浅，2022 年以来年化 17.64%、夏普 1.069、最大回撤 −14.25%，期末尚未修复。保留 T0 为基准。
- 详见本地 `results/cn_trade/002/CSI300_cap80_round1.xlsx`、`metrics/periods.csv` 和 `accounts/T0` 至 `accounts/T8`。本轮只比较固定 cap80 的完整账户。固定成交后替换卖点、随机名单以及成本压力测试留作独立实验。

在项目根目录用本工作树的环境执行以下命令即可复跑。需要本地 PIT 数据、原参考副本和 openpyxl。工具为复跑分配新编号。代码中包含校验断言，使用默认 Python 模式。

```bash
set -e
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
python -m vnpy_research.datasets verify
RUN=$(python studies/manage.py new-run cn_trade)
mkdir "$RUN/tmp"
export TMPDIR="$RUN/tmp"
python -m studies.cn_trade.experiments.round1 "$RUN" > "$RUN/replay.log" 2>&1
python -m studies.cn_trade.validation.round1 "$RUN" > "$RUN/review.log" 2>&1
python -m studies.cn_trade.experiments.report_round1 "$RUN"
```

## 第二轮 · 固定 55 日突破，比较九种退出规则

003 在准备行情时因内存不足中止。004 改为分批读取并按日期、股票保存私有行情缓存。核验全部 510 周依据日和成分资格，只为 183 只候选股加载完整行情，账户连续回放 2,417 日。基准与原始参考逐日、逐笔匹配，9 个账户共 2,349 笔买入独立重放并逐笔对账。

- 固定 cap80_v1、55 日突破、1% 风险预算、2 ATR20 初始止损与原有交易成本。S0、S1、S2 按此前 20、10、30 日最低价退出。S3、S4 按持仓最高价减去此前 ATR20 的 3、4 倍退出，止损线只上移。S5、S6 按持仓高点回撤 10%、15% 退出。S7 起初允许回撤 15%，持仓高点相对调整后的买价上涨 20%、50% 时收紧至 10%、7%。S8 在 S0 上叠加第 20 个有效持仓日起每日收盘不高于调整后买价即卖出。所有规则收盘发单、下一可交易开盘执行，初始止损优先。
- 回吐率按平仓日分组，取各笔回吐额合计除以各笔峰值净浮盈合计。峰值比较从买入日到卖出前一日最高价按原滑点及佣金估算的净利润、实际平仓净利润及零，计及现金分红及股数变化。回吐额为峰值减实际正利润，最多回吐全部峰值。开仓日高点仅用于测量。另计最高收盘价口径。期末未平仓计入权益但不作平仓统计。
- 原基准的 256 笔成交在各规则下分别回放，239 笔共同平仓，其中 109 笔于 2022 年以来买入。固定成交只评估单笔退出效果，不用来计算账户收益。
- S5 两段夏普最高，后段年化 20.77%、夏普 1.302、最大回撤 −9.93%，全期回撤 −27.72% 比 S0 更深。S7 两段回吐率最低，且两段夏普和最大回撤均优于 S0，但两段年化均较低。两者夏普差的 60 日分块重抽区间均含零。结果见 `results/cn_trade/004/CSI300_cap80_exits.xlsx`、`metrics/`、`accounts/` 和 `single/`。

第二轮复跑使用本机数据包、独立参考副本和第一轮代码。在仓库根目录执行。

```bash
set -e
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
python -m vnpy_research.datasets verify
RUN=$(python studies/manage.py new-run cn_trade)
mkdir "$RUN/tmp"
export TMPDIR="$RUN/tmp"
python -m studies.cn_trade.experiments.prepare_round2 "$RUN" > "$RUN/prepare.log" 2>&1
python -m studies.cn_trade.experiments.round2 "$RUN" > "$RUN/simulate.log" 2>&1
python -m studies.cn_trade.validation.replay_round2 "$RUN" > "$RUN/trades.log" 2>&1
python -m studies.cn_trade.validation.round2 "$RUN" > "$RUN/audit.log" 2>&1
python -m studies.cn_trade.experiments.report_round2 "$RUN"
```

## 第三轮 · 何时启动移动止盈

005 于 2026-12-19 完成。读取 cap80_v1 固定名单和同一版 PIT 数据，沿用第二轮的 55 日突破、按 1% 风险预算取整手、2 ATR20 初始止损、成交时序和成本。报告及全部明细保存在 `results/cn_trade/005/`。实验登记见 `run.json`、`inputs.json`、`design.json` 与 `source/`。本轮未改变选股、仓位或公共引擎。

**主比较**为 S0 原海龟、F10 买入即按最高价回撤 10% 退出，以及 A10_10、A20_10、A30_10。后三组仅改变启动门槛，等待时只保留初始止损。以自实际买入日起的最高价相对含滑点买价的涨幅判断能否启动，除权息时调整买价、高点和退出线。允许启动当日收盘触发卖出。收盘不高于回撤线时发单，在下一可交易日开盘成交。固定止损优先。最高浮盈达到门槛不保证平仓盈利。

- F 组从买入即跟踪，允许回撤 6%、8%、10%、12%、15%、18%、20%。A 组交叉测试最高浮盈 10%、20%、30% 和全部七档回撤。每组均与同幅度的 F 组配对。
- G 组从买入开始分级跟踪。涨幅两档分别取 10% 和 30%、20% 和 50%、30% 和 60%，各自测试三套从宽到紧的回撤幅度 12%→8%→6%、15%→10%→7%、18%→12%→8%。
- 补充 H 组在等待时另保留原海龟 20 日低点退出，达到 10%、20%、30% 后改用持仓高点回撤 10%。合计 41 个账户，38 条不同净值曲线。F15、F18、F20 与对应 A10 组各自净值相同。

**核验与统计**沿用第二轮按平仓日归组的回吐率，并另列最高收盘价回吐率和每笔回吐占成本的均值。全期 2017-01-03 至 2026-12-16，2022 年以来从 2021-12-31 的收盘权益及原有持仓接续。逐笔重放 9,323 笔实际买入，对账无差异。S0、F10、F15、G2B 各 6 个账户文件与 004 的 S0、S5、S6、S7 逐字节一致。单独锁定原海龟 256 笔成交，按买入日分组，后段 126 笔。41 组均平仓的共同样本分别有 230 和 103 笔。全部成交单笔均益按期末标记未平仓，不能视作账户收益。相关测试 97 项通过。

**判断**在 10% 固定幅度下，三个启动门槛两段均减少回吐比例，但后段三组年化、夏普均低于 F10，且回撤更深。21 个同幅度比较中有 13 个两段回吐率均降低，只有 3 个两段年化、夏普均改善。G3C 是两段四项指标均优于 S0 的唯一参数组。2022 年以来 F10 年化 20.77%、夏普 1.302、最大回撤 −9.93%，三项均居首位。三档延后启动及 G3C 相对 F10 的 60 日配对分块夏普差区间两段均含零。参数比较基于同一段历史，留待前向验证。

第三轮复跑应在仓库根目录执行，保留 004 时会自动核对四个对照账户。第二轮单笔回放增加可替换退出类和附加诊断的接口，默认仍使用第二轮规则。部署时保留项目引擎、本地数据与参考副本，安装 openpyxl。

```bash
set -e
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
.venv/bin/python -m vnpy_research.datasets verify
RUN=$(.venv/bin/python studies/manage.py new-run cn_trade)
mkdir "$RUN/tmp"
export TMPDIR="$RUN/tmp"
.venv/bin/python -u -m studies.cn_trade.experiments.prepare_round2 "$RUN" > "$RUN/prepare.log" 2>&1
.venv/bin/python -u -m studies.cn_trade.experiments.round3 "$RUN" > "$RUN/replay.log" 2>&1
.venv/bin/python -u -m studies.cn_trade.validation.replay_round3 "$RUN" > "$RUN/trades.log" 2>&1
.venv/bin/python -u -m studies.cn_trade.validation.round3 "$RUN" > "$RUN/audit.log" 2>&1
.venv/bin/python -m pytest -q -p no:cacheprovider studies/cn_trade/validation/test_round*.py tests/test_research_{engine,actions,batch}.py > "$RUN/tests_final.log" 2>&1
.venv/bin/python -m studies.cn_trade.experiments.report_round3 "$RUN" > "$RUN/report.log" 2>&1
```

导出前运行 `.venv/bin/python -m studies.cn_trade.experiments.finish_round3 "$RUN"`。核对平仓原因后生成 `CSI300_cap80_round3_final.xlsx` 和 `CSI300_cap80_round3_details.zip`，按运行编号排他导出。四个 20% 回撤幅度的账户各有一次 600068 在 2021-09-28 的换股结算，沿用引擎的开盘价代理估值，已单独计数。该项损益已计入完整账户。

工作簿包含全部参数、持仓与退出、固定买入、分年表现、启动时机热图和两段净值回撤图。明细包内 `metrics/accounts.csv` 记录账户指标，`exits.csv` 对账退出原因，`widths.csv` 记录同幅度差值，`matched.csv` 比较固定入场，`bootstrap.csv` 为配对重抽区间。比例均用小数表达，0.10 表示 10%。`full.csv` 和账户汇总文件中以 pct 结尾的指标为百分数。各账户的 `single/*_actual.csv` 与 `single/*_fixed.csv` 分别为实际交易重放和固定原海龟入场回放。原始行情和私有缓存不随包导出。

## 第四轮 · 检验分级止盈对参数、费用和个股的敏感性

006 于 2026-12-19 完成。[回放前登记的方案](experiments/round4_plan.md) 固定了主比较、压力情景和判断标准。SHA-256 为 `f9f40ee12ef0e2a223aa43523f6794ab2e949e8b5acf8bea1a894eb3a5055935`。此前已研究过全期及 2022 年以来的样本，全部结果为回顾性诊断。

- 冻结 S0、F10、G3C、A30_12。围绕 G3C 只改初段允许回撤、首次收紧门槛或末档止盈方式，分别测试 W15、W20、T20、T40、V3。共九个账户，在原成本、成本翻倍、剔除 600938、剔除 601988、两股都剔除五个条件下复跑。沿用第三轮估值、切片与回吐口径。
- 45 个账户共 9,513 笔买入及 8,963 笔平仓。四个冻结规则的 24 个输出文件与 005 逐字节相同。原成本 1,895 笔实际买入独立重放。复核买单时，信号与成交间若有除权息，按当日调整因子重算下单数量与初始止损距离。按股数与现金分红重算峰值，与单笔回放核对。含分块抽样校验共 117 项测试通过。
- G3C 减 F10 的全期夏普差为 +0.120，60 日配对重抽 95% 区间为 [−0.256, 0.532]，纳入四轮共 68 个基础账户、56 条不同净值后的近似同时区间为 [−0.801, 1.041]。后段夏普差 −0.035，成本翻倍后 −0.441。未达到预定升级条件。对早期选股筛选及时间段选择的影响仍无法完全校正。
- 后段 T40 原成本年化 23.09%，同时剔除两只主要盈利股后年化 11.90%、最大回撤 −27.38%。G3C 的 193 笔原始买入只有 16 笔进入末档，其中换用 ATR 会改变 10 笔退出日期。保留两种对照及两个候选的冻结版本，五个参数变体仅供诊断。
- `results/cn_trade/006/forward.json` 保存四套规则、固定输入和原账户校验值。后续取得新数据后先重放至 2026-12-16 并比对旧账，再连续运行，满 252 个新增交易日时统一复核。没有启动自动运行或更新数据。

明细包中 `metrics/accounts.csv` 为三段账户指标，`closed.csv` 为平仓回吐，`criteria.csv` 为各情景判断，`cost.csv` 为保持原成交及每日权重的费用估算和真实重跑的比较。比率按小数保存，0.10 表示 10%。`prior/` 为前三轮原始账户权益，`metrics/screen.csv` 为去重对应关系，`intervals.csv` 为逐比较和同时区间，`selection.csv` 为往年排名第一者下一年表现。`single/G3C_to_V3.csv` 按相同入场对比末档 ATR。`source/` 为课题代码快照。运行仍需本机引擎、PIT 数据、参考副本及 002、004、005 的既有结果。

```bash
set -e
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
.venv/bin/python -m vnpy_research.datasets verify
RUN=$(.venv/bin/python studies/manage.py new-run cn_trade)
mkdir "$RUN/tmp"
export TMPDIR="$RUN/tmp"
.venv/bin/python -u -m studies.cn_trade.experiments.prepare_round2 "$RUN" > "$RUN/prepare.log" 2>&1
.venv/bin/python -u -m studies.cn_trade.experiments.round4 "$RUN" > "$RUN/replay.log" 2>&1
.venv/bin/python -u -m studies.cn_trade.validation.replay_round4 "$RUN" > "$RUN/trades.log" 2>&1
.venv/bin/python -u -m studies.cn_trade.validation.round4 "$RUN" > "$RUN/reconciled.log" 2>&1
.venv/bin/python -u -m studies.cn_trade.validation.stability_round4 "$RUN" > "$RUN/stability.log" 2>&1
.venv/bin/python -m pytest -q -p no:cacheprovider studies/cn_trade/validation/test*.py tests/test_research_{engine,actions,batch}.py > "$RUN/final_tests.log" 2>&1
.venv/bin/python -m studies.cn_trade.experiments.report_round4 "$RUN" > "$RUN/report.log" 2>&1
.venv/bin/python -m studies.cn_trade.experiments.finish_round4 "$RUN"
```

## 007 · 10% 回撤的波动尺度诊断

2026-12-19 使用与 006 相同的行情及冻结 F10 成交独立重放 243 笔，验证退出时间、价格、原因、权息及净收益。原策略与四个冻结版本均未改动。观察买入日和移动退出线首次高于初始止损线的日期，固定止损有优先权。当天持仓高点的 10% 除以前 20 个有效交易日真实波幅的算术均值，另用 10% 除以前 20 个简单日收益率的样本标准差。价格按除权息处理。按买入日期分组，不作单日触发概率解释。

- 原样本 243 笔买入中，124 笔曾在检查移动线时高于固定止损线，其中 106 笔最终按移动线退出。首次高于固定线时 10% 距离的 10%、50%、90% 分位分别为 3.19、5.17、6.95 倍 ATR20，以及 3.36、7.42、11.38 倍日收益标准差。97 笔距离大于 4 ATR20。该样本由 F10 原交易选择，不能推断替代规则的盈利能力。
- 对照结果引用 004 的 S3、S4、S5。未根据盈亏校准倍数。结果位于 `results/cn_trade/007/`，输入校验见 `inputs.json` 和 `method.json`，工作簿为 `cap80_volatility_scale.xlsx`。独立验证 60 个分位数，复读四个工作表。
- 复现时沿用第四轮环境和数据校验命令，申请新的 cn_trade 运行编号并设置该次 TMPDIR。依次运行 `studies.cn_trade.experiments.prepare_round2`、`studies.cn_trade.validation.volatility_scale`、`studies.cn_trade.experiments.report_volatility_scale` 三个 Python 模块，每个用新目录作为唯一位置参数。依赖既有 004 和 006 的固定结果。

## 第五轮 · 波动率自适应移动退出

008 在账户模拟前因重复登记同一源文件而停止。移除重复项后，009 于 2026-12-19 完成。[运行前的七组设计与判据](experiments/round5_plan.md) 校验值为 `2dcf497d080636130f8bc3fa0e5e2c85f83b3c24e2ed5c2b818bf55b9d9b2f63`。V0 至 V6 是本轮编号。继续使用 cap80_v1、55 日突破、1% 风险和 2 ATR20 初始止损，不改变第四轮的冻结版本。

- V0 原海龟，V1 固定回撤 10%。V2 至 V5 按相对 ATR、日标准差、EWMA 和下行波动调整，V6 取绝对日标准差的 5 倍。每日对持仓高点计算退出线，按除权息调整后只能上移。V3 有 1 个股票日、V5 有 4 个股票日公式回撤距离至少为 100%，已有移动线和初始止损继续生效。未调参。各期统计口径详见方案。
- 35 个账户共 8,903 笔买入，8,564 笔平仓。V0、V1 原成本输出的 12 个文件逐字节匹配 006。原成本 1,773 笔买入逐笔核对，再以 V1 的 243 笔、V0 的 256 笔固定买入回放七种退出。独立检查全部日中位数、逐日 EWMA 和 10,965 个股票日的四项指标。对账时因大额现金流相减的浮点误差，峰值以 0.000001 元绝对误差核验，最大实差约 0.0000000112 元。其余逐笔核验保持原标准，128 项测试通过。
- V3 减 V1 全期夏普差 −0.282，60 日普通区间 [−0.675, 0.111]，五轮 75 个原成本账户共 61 条不同净值曲线的近似同时区间 [−1.208, 0.644]。V5 两段年化最高，但夏普和回吐率两段均不如 V1。五个新模型均未通过升级条件。本轮为历史诊断，未触及第四轮前向验证。
- `results/cn_trade/009/CSI300_cap80_round5.xlsx` 为主报告。明细包中 `metrics/accounts.csv`、`metrics/closed.csv` 是账户与回吐，`widths.csv` 为公式距离与实际移动退出距离，`metrics/matched.csv`、`metrics/follow.csv` 和 `single/` 是固定入场与卖出后观察。固定入场按买入日期分期，实际平仓交易按退出日期分期。比例在指标 CSV 中用小数，0.10 表示 10%。`metrics/intervals.csv` 和 `metrics/decisions.csv` 为区间和判据，`source/` 为本轮课题代码。复跑需项目引擎、PIT 包、参考副本以及 002、004、005、006 账户结果。原始行情和可重建的波动矩阵未导出。

```bash
set -e
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
.venv/bin/python -m vnpy_research.datasets verify
RUN=$(.venv/bin/python studies/manage.py new-run cn_trade)
mkdir "$RUN/tmp"
export TMPDIR="$RUN/tmp"
.venv/bin/python -u -m studies.cn_trade.experiments.prepare_round2 "$RUN" > "$RUN/prepare.log" 2>&1
.venv/bin/python -u -m studies.cn_trade.experiments.round5 "$RUN" > "$RUN/replay.log" 2>&1
.venv/bin/python -u -m studies.cn_trade.validation.replay_round5 "$RUN" > "$RUN/trades.log" 2>&1
.venv/bin/python -u -m studies.cn_trade.validation.round5 "$RUN" > "$RUN/validate.log" 2>&1
.venv/bin/python -u -m studies.cn_trade.validation.diagnose_round5 "$RUN" > "$RUN/groups.log" 2>&1
.venv/bin/python -u -m studies.cn_trade.validation.stability_round5 "$RUN" > "$RUN/stability.log" 2>&1
.venv/bin/python -m pytest -q -p no:cacheprovider studies/cn_trade/validation/test*.py tests/test_research_{engine,actions,batch}.py > "$RUN/tests.log" 2>&1
.venv/bin/python -m studies.cn_trade.experiments.report_round5 "$RUN" > "$RUN/report.log" 2>&1
.venv/bin/python -m studies.cn_trade.experiments.finish_round5 "$RUN"
```

## 第六轮 · 波动放大时放宽或收紧移动退出

010 于 2026-12-19 完成。[分布比较和回放前登记的方案](experiments/round6_plan.md) 的 SHA-256 为 `560d6853bb5cc10ee91b8add49bc9eaa2df90bba63875de06b860c2ab333ae88`。历史覆盖 2017-01-03 至 2026-12-16，后段从 2021-12-31 收盘的原账户继续计算。名单、55 日突破、1% 权益风险预算、2 ATR20 初始止损、撮合与成本均沿用 006。前向计划未变。

- B 为持仓最高价回撤 10%。S 用日收益样本标准差，D 用负收益部分相对零的均方根。用截至昨日的同股 20 日波动除以 120 日波动得到 R。SW、DW 取 10% × R，ST、DT 取 10% ÷ R。R 小于 1 时方向反转。两者的移动线都只能上移。只比较登记的 5 组。本轮未出现因缺失退回 10% 或公式距离达到 100% 的持仓观察。
- 可交易候选共 24,151 个股票日，其中 1,436 次突破。基准买入 243 笔，持仓 10,053 个股票日。持仓相对同日候选普通波动中位数的比值中位数为 1.255，相对自身 120 日波动的比值中位数为 1.068。成交日普通 R 大于 1 的有 132 笔，下行 R 大于 1 的仅 53 笔。事件前后窗口排除突破日，含突破日的窗口另列。间隔样本按同一股票超过 40 个市场交易日取一次，遇停牌时有效收益窗口仍可能重叠。
- 5 个独立账户的 1,358 笔买入全部逐笔复核，其中平仓 1,312 笔。逐日核对现金、股票市值、应收和总权益，独立复核平仓峰值与净损益的最大误差不足 0.000001 元。B 的 6 个账户文件与 006 原成本 F10 完全一致。另固定 243 笔 F10 买入做每日账户回放，固定 256 笔原海龟买入复核单笔结果。固定成交允许同股重叠和现金缺口，不计融资费。全期四个变体最大现金缺口为 1,282 至 1,989 万元，不能作为可实现收益。
- B 的独立账户全期、后段年化为 20.86%、20.77%，夏普为 1.222、1.302，最大回撤为 −27.72%、−9.93%。四个变体在两段均缩短持仓，年化、夏普和回吐表现均弱于 B。SW 减 ST 的夏普差为 −0.010、+0.017，DW 减 DT 为 −0.121、+0.149。六轮原成本 80 个账户去重为 65 条路径，主块长 60 日的全期校正区间均含零。方向检验与替换判据均未通过。滚动观察重叠，已用历史只作回顾性分析。
- 结果目录为 `results/cn_trade/010/`。主报告 `CSI300_cap80_round6.xlsx`，核验包 `CSI300_cap80_round6_details.zip`。分布见 `stages.csv`、`events.csv` 及明细，实际退出距离见 `widths.csv`。独立和固定入场在 `metrics/accounts.csv` 分列，按平仓日统计回吐与卖早。固定单笔按买入日分期，见 `metrics/matched.csv`、`metrics/common_follow.csv`。日历期净损益差拆分见 `metrics/attribution.csv`，金额单位为元，比例均采用小数。共同买入按证券及成交日配对，新增、错过与股数变化的合计受资金路径影响。稳定性与预先登记判据见 `metrics/comparisons.csv`、`intervals.csv` 和 `decisions.csv`。测试 142 项通过，核验 006 原清单 334 项。导出不含原始行情、临时数据、可重建矩阵和环境。

复现依赖项目的原引擎、同版 PIT、冻结 cap80_v1 参考副本和 002、004、005、006、009 的本课题历史产物。从项目根目录申请新编号，各步骤使用同一私有目录，主机上以目录本身作锁。发生错误保留该编号，下次复跑另取编号。

```bash
set -eo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1
export NUMEXPR_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 POLARS_MAX_THREADS=1 RAYON_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
flock /root/ZachL666 .venv/bin/python -m vnpy_research.datasets verify
RUN=$(.venv/bin/python -B studies/manage.py new-run cn_trade)
mkdir "$RUN/tmp"
export TMPDIR="$RUN/tmp"
run_cn_trade_round6_stage() {
    flock /root/ZachL666 .venv/bin/python -u -m "studies.cn_trade.$1" "$RUN" > "$RUN/$2.log" 2>&1
}
run_cn_trade_round6_stage experiments.prepare_round2 prepare
run_cn_trade_round6_stage experiments.profile_round6 profile
run_cn_trade_round6_stage experiments.round6 replay
run_cn_trade_round6_stage validation.replay_round6 trades
flock /root/ZachL666 .venv/bin/python -m pytest -q -p no:cacheprovider studies/cn_trade/validation/test*.py tests/test_research_{engine,actions,batch}.py > "$RUN/tests.log" 2>&1
run_cn_trade_round6_stage validation.round6 validate
run_cn_trade_round6_stage validation.stability_round6 stability
flock /root/ZachL666 bash -eo pipefail -c 'cd results/cn_trade/006; sha256sum -c --quiet SHA256SUMS; sha256sum forward.json; wc -l SHA256SUMS; cd ../../..; .venv/bin/python -B studies/manage.py verify cn_trade' > "$RUN/frozen.log" 2>&1
run_cn_trade_round6_stage experiments.report_round6 report
flock /root/ZachL666 .venv/bin/python -m studies.cn_trade.experiments.finish_round6 "$RUN"
```

## 第七轮 · 突破失败后提前退出

沿用 010 的 cap80_v1、风险配置和费用。[五日早退方案](experiments/round7_plan.md) 的 SHA-256 为 `0751c905ad724e2587ae6083bdadf8428e7639094cfa6517c49e4a3350ffed88`。011 完成账户回测后，复算程序因未初始化交易日索引而中止。修正核验程序后在 012 从头复跑，四个账户 24 个输出文件与 011 相同。正式结果在 `results/cn_trade/012/`。没有调整策略或参数，未改变 006 的冻结与前向计划。

- S0 为原海龟，F10 为回撤 10%。后缀 E 表示成交日起前五个有效交易日内，收盘价严格跌破经权息调整的买入信号时 55 日通道上沿，下一可交易开盘退出。同日原退出优先。只测这四个账户。
- `accounts.csv` 中 all、pre、post 分别为全期、2017–2021、2022 年以来。收益含交易成本，后段继承原账户。turnover 为年化单边换手倍数，annual_cost 为佣金加滑点的年化成本率，cost 为期内总成本（元）。各项比率以小数表示。early 按实际成交日计。S0 和 F10 的六个输出文件分别与 006 逐字节一致，F10 另与 010 的 B 相同。四组共 1,170 笔买入，逐日复核权益、现金、持仓市值、仓数及应收，53 项测试通过。
- `fixed.csv` 按两种基准各自实际买入日分组，锁定原成交数量。loss_delta、winner_delta、open_delta 分别为原亏损、盈利、未平仓交易的人民币净损益变化。原未平仓以期末估值处理。提前退出共 123/256、120/243 笔，分别使 29、27 笔原盈利变为亏损。全期固定入场直接影响约 −2,027、−2,295 万元。独立账户全期及后段的年化与夏普均下降，两组均未通过预登记判据。
- `early.csv` 只列固定入场中真正早退的交易。next_open 是早退后原卖出前首次重新突破且符合名单的可买日，未考虑现金。aligned 指独立早退账户也在同一日买过该股，actual_rebuy 仅对此类记录核实原退出前实际再入，空白需结合 aligned 判断。再入与其他头寸的收益只计入完整账户。两类账户的样本会随资金使用发生变化。
- 单一下载包 `cap80_breakout_failure.zip` 保留三个 CSV、账户原始输出、配置、日志、课题源码及校验值，不含私有缓存和原始行情。解压后可在包根目录运行 `sha256sum -c SHA256SUMS`。

复现依赖同版公共引擎、行情、cap80_v1 及同课题 006、010 结果。在项目根目录申请新编号，各阶段均在目录锁下单线程执行。分批读取在 prepare_round2 中完成。

```bash
set -eo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
export VECLIB_MAXIMUM_THREADS=1 POLARS_MAX_THREADS=1 RAYON_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
RUN=$(.venv/bin/python -B studies/manage.py new-run cn_trade)
mkdir "$RUN/tmp"
export TMPDIR="$RUN/tmp"
flock /root/ZachL666 .venv/bin/python -m vnpy_research.datasets verify
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.prepare_round2 "$RUN" > "$RUN/input.log" 2>&1
flock /root/ZachL666 .venv/bin/python -m pytest -q -p no:cacheprovider studies/cn_trade/validation/test_round{2,7}.py tests/test_research_{engine,actions,batch}.py > "$RUN/tests.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.round7 "$RUN" > "$RUN/replay.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.round7 "$RUN" > "$RUN/verify.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.finish_round7 "$RUN"
```

## 第八轮 · 收盘确认盈利 10% 后切换移动保护

013 于 2026-12-19 完成。[预登记方案](experiments/round8_plan.md) 的 SHA-256 为 `87a948b68979d498592991b67a6ac544416234eb5980b0fb8139d7f327bd8427`。沿用 012 的 cap80_v1、风险与成本，不启用五日早退。仅测 C10 这一项变化。S0、F10、H10 复现 005，S0 和 F10 另核验 012。006 前向冻结不变。

- H10 以当日或此前最高价确认，C10 以首次收盘价确认。均相对于按除权息换算的含滑点买入价上涨至少 10%。等待期间采用海龟 20 日低点退出。达标当日切换至从成交日起含等待期的最高价回撤 10%，移动线只上移，次一可交易开盘成交。2 ATR20 初始止损优先。佣金在净损益中扣除。信号规则和实际触发日期均经独立行情计算核对。
- 完整账户全期 C10 相对 H10 的年化收益由 21.13% 降至 20.13%，夏普由 1.247 降至 1.194。2022 年以来年化由 16.16% 降至 14.31%，夏普由 1.088 降至 0.971。两段夏普差的 60 日分块区间均含零。2019-04-08 至 2020-03-27 收盘到收盘的同日收益为 S0 −12.79%、F10 −27.72%、H10 −24.16%、C10 −24.08%。C10 未通过预登记判据。
- 锁定 S0 的 256 笔买入，在原已平仓峰值净浮盈达到 30% 的 35 笔中，四组最终保住至少 30% 收益的均有 15 笔。锁定 H10 的 262 笔买入，启动记录不同 45 笔，真正改变卖点 12 笔，5 笔改善、7 笔变差，净额 −337.32 万元。其余账户路径差 −143.05 万元，合计 −480.37 万元。历史复用，不据此推断未来表现。
- 成果在 `results/cn_trade/013/`。下载包 `cap80_close_confirmation.zip` 可用包内 `SHA256SUMS` 核验，原始行情与缓存未导出。101 项测试通过。四个完整账户的 1,042 笔买入逐笔回放，权益、现金、应收、市值与仓数逐日核对。对照账户与 005 共 18 个文件逐字节一致。
- `accounts.csv` 分 actual 独立账户和 fixed 固定 S0 全部买入的诊断净值，后段从 2021 年末收盘权益连续计算。回吐、peak30 和 keep30 按各法实际平仓日统计。固定入场可出现负现金及同股重叠，不计融资费，缺口见 deficit。指定窗口收盘值与区间收益见 `same_dates.csv`，所有日账见 `daily.csv`。金额单位元，比例为小数。夏普差区间见 `intervals.csv`。
- `matched.csv` 与 `fixed_trades.csv` 由 anchor 指定固定的买入来源，按买入日分期。大涨样本由同一 anchor 的已平仓交易确定，kept 仅计最终平仓收益至少 30%，未平仓单独列数，净损益按期末估值。H10 与 C10 的卖点变化见 `changed_exits.csv`。分期按日历净损益的拆分见 `attribution.csv`，固定每个对照的实际买入只改卖点，余额归于后续头寸变化。两类分期在跨期交易上可能不同。

复现需同版项目引擎、PIT、cap80_v1 及本课题 005、006、012。项目根目录执行以下命令，重试另取实验编号。

```bash
set -eo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
export VECLIB_MAXIMUM_THREADS=1 POLARS_MAX_THREADS=1 RAYON_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
RUN=$(.venv/bin/python -B studies/manage.py new-run cn_trade)
mkdir "$RUN/tmp"
export TMPDIR="$RUN/tmp"
flock /root/ZachL666 .venv/bin/python -m vnpy_research.datasets verify
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.prepare_round2 "$RUN" > "$RUN/input.log" 2>&1
flock /root/ZachL666 .venv/bin/python -m pytest -q -p no:cacheprovider studies/cn_trade/validation/test_round{2,3,8}.py tests/test_research_{engine,actions,batch}.py > "$RUN/tests.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.round8 "$RUN" > "$RUN/replay.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.round8 "$RUN" > "$RUN/verify.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.finish_round8 "$RUN"
```

## 第九轮 · 大赢家盈利保护

014 于 2026-12-19 完成。[预登记方案](experiments/round9_plan.md) 的 SHA-256 为 `25ca324fabde9b4db1b4230c9c1c2153a3276a64e5cd68fc3850bc40c0cab4c0`。沿用 013 的 A 股 cap80_v1、55 日突破、1% 权益风险、2 ATR20 初始止损与原执行成本，不补仓。只测一项变化，不扫参。006 前向冻结保留。

- 以 B 表示除权息调整的含滑点成交价，H 表示从成交当日开始的权息调整盘中最高价。两组均保留 F10 最高价回撤 10% 退出。P80 首次收盘达到 1.30 B 后，将移动线提高至至少 B + 0.8 × (H − B)，初始止损优先，移动线不下移。收盘触发，次一可交易开盘执行。80% 是价格浮盈保护线的位置，受收盘穿越、隔夜跳空及费用影响，实际可能少于 80%。
- 全期及 2022 年以来，P80 对 F10 年化分别为 17.84% 对 20.86%、17.06% 对 20.77%，夏普为 1.113 对 1.222、1.151 对 1.302。全期最大回撤略有改善，后段加深。两段夏普差的 60 日分块区间均含零。未达到预登记条件。
- 固定 F10 的 243 笔买入，按原买入日归组。全期有 37 笔已平仓峰值净浮盈率至少 30%，24 笔首次盘中达标当日收盘确认，13 笔稍后确认。31 笔改变卖点，23 笔改善、8 笔变差。足额买入的 21 笔大赢家合计少赚 860.99 万元，现金受限的 16 笔多赚 86.14 万元，两组合计 −774.85 万元。两组仓位及股票不同，不能据此推断限制成交会提高收益。完整账户另受后续交易影响，最后相差 −1,326.38 万元。
- 37 笔按各自持有期峰值算的回吐率从 33.04% 降至 28.70%，统一使用原 F10 峰值则升至 41.66%。盈利卖出后 20 个交易日内最高复权收盘相对卖出日开盘再涨至少 10% 计卖飞，需要第 20 日收盘。共同可观察大赢家的卖飞数从 9 增至 10，2022 年以来从 6 降至 4。后段剔除最大绝对影响的一笔后，固定买入净损益差从 −212.66 万元变为 +252.80 万元。样本小且受个股影响，仍属历史诊断。
- 结果在 `results/cn_trade/014/`，归档为 `cap80_winner_protection.zip`。审核 F10 与 006、013 的 6 个账户文件一致性。两账户 498 笔实际买入逐笔复放，按行情独立复算权息、移动线、买入是否足额、信号和退出、两种净浮盈峰值。逐日重建并核对现金、市值、应收、持仓数与权益。62 项测试通过。包内含源文件、配置、日志、逐笔结果及 SHA256SUMS，行情和私有缓存不导出。

文件索引如下。金额为元，比率用小数，后段从 2021 年末账户接续。

| 文件 | 使用方式 |
|---|---|
| accounts.csv、daily.csv | actual 为独立账户，fixed 为锁定 F10 全部买单的诊断净值。后者允许同股重叠和负现金、不计融资费，最大现金缺口见 deficit。收益按日历期，回吐与卖飞按平仓日。 |
| actual_groups.csv | 各账户自己的平仓、大赢家、价格收盘确认样本，full 为足额，partial 为现金限制。 |
| matched.csv、transitions.csv | 固定买入日分期，winner 为 F10 已平仓峰值净浮盈率至少 30%。price_high 和 price_close 分别看盘中、收盘涨幅，net_close 看扣费后最高收盘净浮盈率。original_peak_lost 对照原 F10 峰值。paired 字段只看两组均盈利且卖出后可观察的配对。 |
| trades.csv、fixed_changes.csv | 全部逐笔记录与改变退出日期的配对。post_max 和 post_end 分别为卖出后最高收盘及第 20 日收盘涨幅。 |
| attribution.csv、by_symbol.csv、intervals.csv | 账户日历期差额拆为卖点和后续交易，另列按买入日归组的股票贡献及两段夏普差区间。 |

复现需同版公共引擎、PIT、cap80_v1 及 006、013。项目根目录执行，分批读取，重试重新申请编号。

```bash
set -eo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
export VECLIB_MAXIMUM_THREADS=1 POLARS_MAX_THREADS=1 RAYON_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
RUN=$(.venv/bin/python -B studies/manage.py new-run cn_trade)
mkdir "$RUN/tmp"
export TMPDIR="$RUN/tmp"
flock /root/ZachL666 .venv/bin/python -m vnpy_research.datasets verify
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.prepare_round2 "$RUN" > "$RUN/input.log" 2>&1
flock /root/ZachL666 .venv/bin/python -m pytest -q -p no:cacheprovider studies/cn_trade/validation/test_round{2,8,9}.py tests/test_research_{engine,actions,batch}.py > "$RUN/tests.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.round9 "$RUN" > "$RUN/replay.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.round9 "$RUN" > "$RUN/verify.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.finish_round9 "$RUN"
```

## 第十轮 · 盈利阶梯加仓和统一止损

正式结果为 `results/cn_trade/017/`，2026-12-19 完成。[预登记](experiments/round10_plan.md) 的 SHA-256 为 `e98cddf9886a9759de2302c060ff12238c106f0749d0dd562a720d7e9fe1cc48`。沿用 cap80_v1 和 014 的 PIT 输入，未加 014 保盈线。006 前向冻结不变。015 因日账缺少空的 close_only 列中止。016 主账户和独立核验完成后，汇总引用了内部字段 raised_hit，导出名为 raised_exit，故另取编号修复。两次未完成目录均保留，交易规则未改。017 与 016 的 84 个账户文件、加仓申请及成交、日账和持仓完全一致。

### 账户和口径

2017-01-03 至 2026-12-16 共 2,417 日，后段从 2021 年最后一个收盘接续。沪深 300 每期成分，510 周每周 10 股，55 日收盘突破，原始止损为 2 ATR20，首仓按信号日权益计风险，初始 1000 万元，100 股整手。单边佣金、滑点各 5 基点。S0 为前 20 日低点退出，F10 为自首仓日盘中最高价回撤 10% 的收盘退出。每日开盘先执行卖单，再按代码新开，最后按代码加仓。收盘止损优先，下一可交易开盘整仓卖出。

A、Half 分别为 1%、0.5% 无加仓。C_flat、C 均以 0.5% 首仓每 0.5N 加一层，前者保留初始止损，后者每次加仓将全仓止损提高到旧线与新成交价减 2N 的较大值。另列 B、D、E 三组辅助比较，都抬止损，按首仓风险与间隔分别为 1% / 0.5N、0.25% / 0.5N、0.5% / 1N。每笔首单实际开盘的 requested 为后续每层股数上限，首单实际止损距离的一半为固定 N。收盘信号后只在下一市场日开盘尝试一次。仍在池、有有效行情且含滑点买价不低于上次买价即可成交。首仓及加仓均只要正股数就算一层，最多四层。首仓之后首次除权息永久取消该笔持仓剩余加仓资格，高点和止损按权息调整。

| 账户 | 期末万元 | 全期年化 / 夏普 / 最大回撤 | 2022 年起年化 / 夏普 / 最大回撤 | 加仓全期 / 后段 |
|---|---:|---|---|---:|
| S0_A | 6369.90 | 21.29% / 1.088 / −25.23% | 18.70% / 1.093 / −18.47% | 0 / 0 |
| S0_Half | 3364.29 | 13.48% / 0.881 / −21.54% | 14.21% / 0.932 / −17.26% | 0 / 0 |
| S0_C_flat | 7828.84 | 23.93% / 1.024 / −31.23% | 23.92% / 1.068 / −18.00% | 165 / 73 |
| S0_C | 3465.71 | 13.84% / 0.769 / −27.64% | 18.65% / 0.932 / −18.32% | 191 / 74 |
| F10_A | 6156.43 | 20.86% / 1.222 / −27.72% | 20.77% / 1.302 / −9.93% | 0 / 0 |
| F10_Half | 3550.36 | 14.12% / 1.064 / −24.22% | 14.19% / 1.060 / −10.69% | 0 / 0 |
| F10_C_flat | 6428.56 | 21.41% / 1.157 / −23.36% | 18.69% / 1.098 / −12.44% | 165 / 63 |
| F10_C | 3724.02 | 14.69% / 0.909 / −25.52% | 17.58% / 1.039 / −15.31% | 206 / 83 |

年化和零利率夏普按每年 252 个交易日。抬止损组 C 相比 Half 的全期年化只增加 0.35 和 0.57 个百分点，夏普均降，回撤均加深。C_flat 的年化和夏普相对 Half 在两段都提高，但夏普仍低于各自的 A。辅助比较不用于选优。补充以同组日期、60 日循环分块重抽 5000 次，种子 20261219。两段 C 对 C_flat 和 C_flat 对 Half 的夏普差 95% 区间均含零。历史期间重叠且多次使用，不能据此断言以后稳定有效。

### 为什么抬止损后少赚

- 锁定 C_flat 首单和实际加仓至假设提前卖出，取消其后层数，不再投资。按原平仓日统计，全期 S0 提早卖出 52 笔，37 笔改善。原来盘中相对权息调整首仓含滑点买价曾涨 30% 的持仓中，11 笔提前退出，合计少赚 4373.06 万元。其余提前卖出净改善 463.48 万元。F10 提早卖出 50 笔，35 笔改善，涉及的 10 笔原大赢家少赚 2612.31 万元，其余改善 143.18 万元。2022 年起，原已平仓样本分别少赚 2665.34 和 1034.62 万元。全期各去掉一笔损失最大的配对，仍少赚 2581.67 和 1601.08 万元。
- 每套退出各有 8 笔原大赢家在假设提前退出时亏损。仅看盈利卖出后 20 个市场日内最高复权收盘较卖出日开盘再涨至少 10% 的指标会漏掉这些交易。该指标要求第 20 日有收盘。独立账户 S0 的 C_flat 和 C 各为 12/66、10/60，F10 各为 15/65、13/62。入场和持有期不同，须并看固定买入配对。
- 全期 C 减 C_flat 的期末差额分解为原已平仓的固定买入变化、原未平仓的到期市值变化，以及换股、层数、数量和复利等其余变化。S0 依次为 −3909.58、−570.72、+117.16 万元，合计 −4363.13 万元。F10 为 −2469.13、−196.34、−39.07 万元，合计 −2704.54 万元。逐笔金额未四舍五入，归因取决于锁定顺序。余项包含现金变化，不能单独解释为现金的因果效应。

### 风险和现金

- 本金风险按固定止损价估算扣除费用、含分红的可能本金损失，每股持仓单独取非负值后加总，除以当日权益。单笔风险和实亏除以首仓信号日权益。S0 和 F10 的 C_flat 日均本金风险分别为 3.70%、3.55%，抬止损后为 1.44%、1.30%。若按日末持仓市值到固定止损价计算，C 全期最大距离仍为权益的 39.75%、29.90%，其中包括未兑现盈利。两项均未计原退出可能更早发生，也未模拟跳空，不能作为亏损上限。
- C_flat 的最大单笔估算风险为 8.22%、14.58%，C 为 1.14%、1.13%。各层开盘可能跳过阈值，长时间缺钱后也可能在远高于原买价的位置加仓。C 两账户最差实际单笔均亏约 4.39%。例如 601828 于 2020-01-23 收盘触发统一止损 11.96116，2020-02-03 开盘含滑点成交价 10.504745。C_flat 的最差实际单笔分别亏 6.20%、4.85%。
- S0_C 和 F10_C 的实际开盘尝试分别为 1235、1257 次，现金不足零成交 971、973 次。191、206 次成交中，72、66 次缩量，48、38 次发生在首仓已缩量的持仓。实际到达第四层的只有 19、22 笔。S0 和 F10 从 Half 到 C_flat 再到 C，首仓成交笔数分别为 332 → 222 → 253、319 → 215 → 245。开盘新仓优先，前日加仓占用的资金仍会影响以后能买到哪些股票。

### 归档和独立核对

两组 A 与 006、013 各自 6 个文件逐字节一致。56 项测试通过。独立程序从原始 OHLC、权息和周名单重算 14 个账户，核验 3678 笔持仓和全部申请。33,838 条日账的现金、市值、应收、持仓数量和权益最大差为零。Excel 已回读核对。归档包不含原始数据和私有行情缓存。CSV 金额以元计、比率用小数，Excel 依列标题转换。

| 文件 | 内容 |
|---|---|
| summary.csv、cap80_pyramid.xlsx | 14 组各两期，all 为全期，post 为 2022 年起。收益按日历期，买入和加仓看实际成交日，已平仓看卖出日。分期接续持仓，两期终值相同。 |
| add_fills.csv、add_attempts.csv | 前者含 1973 次加仓实际成交。后者有 11624 条申请，包括期末 12 条无次日的 expired，统计表 attempts 只列实际到开盘的申请。按 case、date、symbol 核对 shares，price 已含滑点。 |
| accounts/、daily.csv、positions.csv | 各账户的 orders 和 signals 只列首仓和卖单，须合并独立加仓表。trades 中买价和股数合并各层。daily 记录风险敞口，positions 提供每笔往返及未平仓、权息调整后盘中及收盘达标、止损和卖早。 |
| stop_pairs.csv、stop_changes.csv | 实际同股同首仓日配对和锁定买入回放。后者列全部 104 笔提前退出，含两笔原账户未平仓。 |
| paths.csv、bridge.csv、layer_pnl.csv | 全期逐笔及合计的固定退出与其余路径分解。最后一表按买入股数比例分摊后续权息与卖出回款或期末市值，再减各层含费成本。除权息后不加仓。 |
| contrasts.csv、source/、SHA256SUMS | 两段配对差值与区间，源码和预登记快照，逐文件校验。 |

复现使用同版公共代码、PIT、冻结周名单及 006、013、014。项目根目录执行，失败重试另取编号。

```bash
set -eo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
export VECLIB_MAXIMUM_THREADS=1 POLARS_MAX_THREADS=1 RAYON_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
RUN=$(.venv/bin/python -B studies/manage.py new-run cn_trade)
mkdir "$RUN/tmp"
export TMPDIR="$RUN/tmp"
flock /root/ZachL666 .venv/bin/python -m vnpy_research.datasets verify
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.prepare_round2 "$RUN" > "$RUN/input.log" 2>&1
flock /root/ZachL666 .venv/bin/python -m pytest -q -p no:cacheprovider studies/cn_trade/validation/test_round{2,10}.py tests/test_research_{engine,actions,batch}.py > "$RUN/tests.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.round10 "$RUN" > "$RUN/replay.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.audit_round10 "$RUN" > "$RUN/audit.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.round10 "$RUN" > "$RUN/analysis.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.report_round10 "$RUN" > "$RUN/report.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.impact_round10 "$RUN" > "$RUN/impact.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.finish_round10 "$RUN"
```

## 第十一轮 · 现金限制、分散度与加仓收益

2026-12-20 完成，正式目录为 `results/cn_trade/018/`。[预登记](experiments/round11_plan.md) 的 SHA-256 为 `431c2432c8b4a1b81fda32fa16c51464bf7d36e391a9f6c51be61ac49f9fdb2e`。沿用 017 的 183 只历史候选、cap80_v1 的 510 周名单和 PIT 行情，006 前向冻结不变。2017-01-03 至 2026-12-16 共 2417 个交易日。后段从 2021-12-31 收盘净权益、持股、负债及待单接续。年化按 252 日、夏普按零利率，回撤在各段期初重新设峰值。

S0 为海龟前20日低点，F10 为自首仓以来盘中最高价回撤10%，收盘触发。Half、Quarter 分别以信号日净权益的 0.5%、0.25% 为首仓风险，不加仓。C、D 与它们各自同风险，第二层起抬统一止损。C3 按 0.5%，第二层不抬止损，从第三层起上移。其余固定 017 的 55 日收盘突破、2 ATR20 初始止损、0.5N 阶梯、首单实际开盘申请量上限、最多四层、首仓日后除权息永久取消未成交加仓资格、开盘先卖再按代码新开再按代码加仓。单边滑点和佣金各 5 基点，100 股整手，1000 万元起步。

后缀 `_U` 为无限融资，仅取消新开和加仓的现金约束，保持整手、价格、名单等条件。负现金是负债，零息且无强平，净权益等于股票市值、应收和带符号现金之和。每日收益及下一次风险预算均基于净权益。有限资金为原现金撮合。两种融资条件各运行十个独立账户。

|账户|期末万元|全期年化 / 夏普 / 最大回撤|2022 年起年化 / 夏普 / 最大回撤|平均持股 / 有效持股|加仓笔数|
|---|---:|---|---|---:|---:|
|S0_Half|3364.29|13.48% / 0.881 / -21.54%|14.21% / 0.932 / -17.26%|5.48 / 4.20|0|
|S0_C|3465.71|13.84% / 0.769 / -27.64%|18.65% / 0.932 / -18.32%|3.48 / 2.53|191|
|S0_Quarter|2180.14|8.47% / 0.736 / -16.96%|9.56% / 0.779 / -13.47%|6.69 / 5.87|0|
|S0_D|2158.60|8.35% / 0.606 / -25.31%|10.47% / 0.734 / -18.64%|4.10 / 3.12|350|
|S0_C3|3860.14|15.12% / 0.844 / -28.45%|17.46% / 0.974 / -17.06%|3.73 / 2.72|172|
|S0_Half_U|6294.65|21.14% / 0.833 / -33.92%|29.64% / 0.994 / -32.54%|7.28 / 6.89|0|
|S0_C_U|10147.84|27.33% / 0.728 / -55.96%|35.58% / 0.813 / -48.72%|5.31 / 4.24|643|
|S0_Quarter_U|2777.65|11.24% / 0.791 / -20.79%|15.03% / 0.917 / -20.79%|7.28 / 6.88|0|
|S0_D_U|4144.32|15.98% / 0.661 / -35.19%|20.05% / 0.718 / -35.19%|5.31 / 4.23|643|
|S0_C3_U|17434.60|34.72% / 0.817 / -55.40%|52.47% / 0.993 / -50.37%|5.97 / 4.73|644|
|F10_Half|3550.36|14.12% / 1.064 / -24.22%|14.19% / 1.060 / -10.69%|5.06 / 4.03|0|
|F10_C|3724.02|14.69% / 0.909 / -25.52%|17.58% / 1.039 / -15.31%|3.42 / 2.23|206|
|F10_Quarter|2281.11|8.98% / 0.889 / -17.89%|10.65% / 0.985 / -10.10%|6.18 / 5.51|0|
|F10_D|2205.65|8.60% / 0.703 / -17.18%|10.68% / 0.822 / -15.35%|3.82 / 2.88|349|
|F10_C3|3522.90|14.03% / 0.847 / -27.65%|14.68% / 0.885 / -13.69%|3.67 / 2.43|188|
|F10_Half_U|6975.08|22.45% / 0.952 / -33.19%|28.83% / 1.079 / -23.63%|7.06 / 6.73|0|
|F10_C_U|10325.77|27.56% / 0.760 / -53.51%|33.68% / 0.814 / -47.73%|4.88 / 3.90|632|
|F10_Quarter_U|2949.46|11.94% / 0.924 / -18.72%|14.65% / 1.013 / -14.78%|7.06 / 6.73|0|
|F10_D_U|4269.51|16.34% / 0.714 / -32.54%|18.99% / 0.730 / -32.54%|4.88 / 3.87|632|
|F10_C3_U|13481.18|31.16% / 0.805 / -53.02%|44.75% / 0.947 / -47.32%|5.41 / 4.34|632|

### 主要观察

1. 有限现金时从 C 降到 D，海龟日均持股数从 3.48 提至 4.10，有效持股数从 2.53 提至 3.12，前三大合计权重均值从 85.92% 降至 80.67%。F10 分别为 3.42 → 3.82、2.23 → 2.88、83.25% → 76.62%。海龟 10 个年度、F10 的 9 个年度中有效持股数增加。增幅有限，仍低于同风险无加仓的 5.87 和 5.51。C 到 D 的全期夏普均下降。
2. 无限融资时 C 和 D 在海龟下 507 笔首仓买卖及 643 次加仓的股票、日期和层级对应一致，F10 下 503 笔首仓买卖和 632 次加仓也一致。日均有效持股数海龟从 4.24 变为 4.23，F10 从 3.90 变为 3.87。降低首仓风险主要减少总仓位，股票组合几乎未变。
3. 同首仓风险下，无限融资 C、D 在两种退出、两段样本中均提升年化，但夏普均下降，最大回撤均加深。海龟 C 全期平均仓位 210.04%，最高 837.35%，F10 C 分别为 184.45%、804.21%。两组最深回撤为 55.96%、53.51%。全期同风险加仓与否的夏普差区间均含零。2022 年以来 F10 无限融资的 C、D 对应夏普差为 −0.265 和 −0.283，两区间上端分别为 −0.017、−0.053。
4. C3 对 C，有限资金海龟全期年化提高 1.29 个百分点，F10 降低 0.66 个百分点，后段年化均下降。锁定 C 的实际买入，延迟抬止损分别令 43 笔、40 笔推迟卖出，多得 369.15、452.88 万元。其余路径变化为 +25.28、−654.00 万元，最后多得 394.43、少得 201.12 万元。无限融资 C3 的夏普在两段均高于 C，全期仍低于同风险不加仓，两种退出全期回撤都超过 50%。诊断不改变原前向方案。

### 全期加仓损益分解

单位万元。各列用未取整数据对账。固定成交变化为实际加仓层净收益加首层卖点变化。举例，S0_C_U 的 213 笔提前退出有 151 笔改善，但涉及的 26 笔原大赢家中 20 笔在实际退出前未达到门槛。F10_C_U 的 212 笔有 147 笔改善，原大赢家 26 笔中 23 笔未达标。只看提前退出后改善的笔数会低估错过大赢家的影响。

|账户|对照|实际加仓层|首层卖点变化|固定成交变化|其余变化|账户损益差|
|---|---|---:|---:|---:|---:|---:|
|S0_C|S0_Half|+1046.12|-592.30|+453.83|-352.40|+101.42|
|S0_D|S0_Quarter|+435.65|-617.11|-181.46|+159.92|-21.55|
|S0_C3|S0_Half|+1426.85|-442.67|+984.18|-488.32|+495.86|
|S0_C_U|S0_Half_U|+2682.25|-2314.32|+367.93|+3485.25|+3853.19|
|S0_D_U|S0_Quarter_U|+1359.00|-904.01|+454.99|+911.68|+1366.67|
|S0_C3_U|S0_Half_U|+5378.57|-662.16|+4716.41|+6423.54|+11139.95|
|F10_C|F10_Half|+941.44|-795.06|+146.38|+27.28|+173.66|
|F10_D|F10_Quarter|+375.94|-531.38|-155.44|+79.98|-75.46|
|F10_C3|F10_Half|+859.49|-624.50|+234.99|-262.45|-27.46|
|F10_C_U|F10_Half_U|+3851.62|-3272.63|+578.99|+2771.70|+3350.69|
|F10_D_U|F10_Quarter_U|+1614.97|-1176.61|+438.36|+881.69|+1320.04|
|F10_C3_U|F10_Half_U|+5368.15|-2981.03|+2387.13|+4118.98|+6506.10|

20 个账户全部独立重建，7,872 笔持仓、11,582 条加仓申请、5,282 笔加仓成交，逐层复算两段净损益。48,340 条日账现金、应收、市值、持仓数和净权益最大差异为零。有限资金 Half、C、D 两种退出共 36 个文件与 017 逐字节一致，4,851 条原 C、D 申请匹配。62 项测试通过。运行与核验分段用项目根目录 flock 串行，行情 2048 行分批读取。

### 计算和复核说明

- 分散度按股票市值归一权重。每日有效持股数等于各股权重平方和的倒数。例如 4 股等权为 4，仓位集中时数值更小。实际持股数、有效持股数和前三大权重均为日均，空仓日按零，另列双方都持仓时的差异。权重只衡量资金集中度，不直接衡量行业或同涨同跌风险。总仓位与单股占净值的分母含负债。
- 固定加仓账户的首笔和各次实际加仓，保留初始止损及原退出，从原始行情独立推算卖点。按各层买入数量比例分摊加仓结束后发生的权息及卖出净款或期末市值，逐层扣实际含费成本。允许各笔重叠，不新增买入或再投资。提前退出以实际卖出更早为准，按实际卖出日数笔数。原路径盘中曾较权息调整首笔含滑点成交价涨 30% 标记大赢家。两段损益均逐层按估值日期切分，后段扣除 2021 年末累计损益。后段首日净值不同，比较累计收益率时按各自期初净值归一。
- 加仓账户减同首仓风险不加仓账户，净损益差等于实际加仓层净损益加首层卖点变化，加其余首单及数量变化。也等于原卖点下加仓层净损益加全仓卖点变化，加同一余项。余项包含再入场、股数、现金占用及复利，不能单解为融资收益。C3 的固定成交对照锁定 C，延迟后不追补新增层。由于 N 固定、买入价不降且除权息终止后续加仓，已经买到第三层时止损线重合，只有在第二层就提前退出的交易可能改变。
- 对日收益采用相同日期、60 日循环配对重抽 5000 次，种子 20261220。区间仅为重复使用历史的诊断，两段有重叠，未据此挑选新参数。
- 汇总和原始成交分别见 `summary.csv` 和 `add_fills.csv`。case 为唯一账户名，period 为 all 或 post，closing 为期末净权益，annual、sharpe、drawdown 为年化、夏普与负数回撤。CSV 金额为元，比率为小数。按 case、date、symbol、layer、shares 重放加仓，price 已含滑点，commission 另计。账户子目录的 orders、signals 只含首仓和退出，加仓申请单独见 `add_attempts.csv`。
- 逐日账户及全持仓见 daily、positions 两组分文件。逐笔分层和假设卖点见 lots，按 S0 和 F10 区分。impact 汇总两种加仓损益分解，delay 汇总延后抬止损，diversification 补列同日期持仓分散度和年度描述，contrasts 给出配对变化。中文工作簿为 `cap80_credit.xlsx`。校验包 `cap80_credit.zip` 含日志、源文件快照和 SHA256SUMS，不含行情或私有缓存。

复现需相同公共框架、PIT、cap80_v1、006 和 017。项目根目录执行，重试另取编号。

```bash
set -eo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
export VECLIB_MAXIMUM_THREADS=1 POLARS_MAX_THREADS=1 RAYON_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
RUN=$(.venv/bin/python -B studies/manage.py new-run cn_trade)
mkdir "$RUN/tmp"
export TMPDIR="$RUN/tmp"
flock /root/ZachL666 .venv/bin/python -m vnpy_research.datasets verify
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.prepare_round2 "$RUN" > "$RUN/input.log" 2>&1
flock /root/ZachL666 .venv/bin/python -m pytest -q -p no:cacheprovider studies/cn_trade/validation/test_round{2,10,11}.py tests/test_research_{engine,actions,batch}.py > "$RUN/tests.log" 2>&1
for k in S0 F10; do
  flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.round11 "$RUN" "$k" > "$RUN/replay_$k.log" 2>&1
done
for k in S0 F10; do
  flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.audit_round11 "$RUN" "$k" > "$RUN/audit_$k.log" 2>&1
done
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.round11 "$RUN" > "$RUN/analysis.log" 2>&1
for k in S0 F10; do
  flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.impact_round11 "$RUN" "$k" > "$RUN/impact_$k.log" 2>&1
done
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.report_round11 "$RUN" > "$RUN/report.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.finish_round11 "$RUN"
```

## 第十二轮 · ATR% 双限与分层退出

2026-12-20 完成，正式结果在 `results/cn_trade/020/`。[事前登记](experiments/round12_plan.md) 的 SHA-256 为 `460274ace08a4217f08bd9ababb7365bf1b056bdde98b8717e44cd25031ed231`。019 在初始化阶段尝试直接设置配置的只读策略属性，未运行账户。保留 019，改为先设配置字典再解析，增加配置测试，020 重新核验输入并执行。预登记内容和交易条件未改变。保留 006 前向冻结和 018 全部文件。

### 六个有限现金账户

固定 cap80_v1、沪深 300 历史成分、每周 10 股、55 日收盘突破，初始 1000 万元，单边佣金和滑点各 5 基点。S0 按前 20 日低点退出，F10 按自首仓当日起的盘中最高价回撤 10% 退出，均收盘判断。2017-01-03 至 2026-12-16 全期 2417 日，后段从 2021 年末接续，不重置账户。年化和零利率夏普按 252 日，最大回撤以各段初值开始计算。

- C 沿用 018 的 0.5% 风险、首单实际开盘申请股数为后续各层上限。Dual 和 Layer 在每次成交时，以前一交易日收盘净权益 E、首单信号 ATR20 经待单权息调整后的固定 N 及含滑点买价 P 计算股数。取 E×0.005/(2N)、E×0.05/P、当时可用现金/(P×1.0005) 的最小值，首仓额外受首单风险申请量限制，向下取整至 100 股。后续每层独立计算，资金限制不含佣金，没有额外单股上限。
- 开盘先卖，再按代码新开，最后按代码加仓。仍在池、无卖单、收盘达到上次实际含滑点买价加 0.5N，次市场日开盘尝试一次，要求仍在池且含滑点买价不低于上次买价。最多四层，每股每天最多买一层，成交日收盘可发下一层信号。首仓后遇除权息永久停止加仓。
- C 和 Dual 每次加仓将全仓止损抬到旧线与 P−2N 的较高者。Layer 按各笔 P−2N 独立判断，收盘不高于止损时次可交易开盘卖掉触发层。首次减仓后停止加仓，首仓止损或通用退出清全股。股数、止损、持有高点按权息调整，股票合计确认权益后按各层实有数量分摊，股数和分币余数按最大余数法，余数相同优先较早层。

|账户|期末万元|全期年化 / 夏普 / 最大回撤|2022 年起年化 / 夏普 / 最大回撤|平均仓位|有效持股数|加仓笔数|
|---|---:|---|---|---:|---:|---:|
|S0_C|3465.71|13.84% / 0.769 / -27.64%|18.65% / 0.932 / -18.32%|73.05%|2.53|191|
|S0_Dual|2038.45|7.71% / 0.600 / -20.02%|7.42% / 0.589 / -15.55%|52.85%|3.71|479|
|S0_Layer|2355.28|9.34% / 0.698 / -21.94%|7.53% / 0.620 / -15.31%|58.38%|4.69|412|
|F10_C|3724.02|14.69% / 0.909 / -25.52%|17.58% / 1.039 / -15.31%|69.61%|2.23|206|
|F10_Dual|1997.63|7.48% / 0.681 / -16.80%|7.76% / 0.698 / -13.80%|46.67%|3.39|498|
|F10_Layer|2565.34|10.32% / 0.865 / -20.47%|10.05% / 0.853 / -12.32%|53.79%|4.57|402|

### 哪条限制改变了股数

两条数量上限在 N/P 等于 5% 时相交。四个双限账户合计 3431 次实际买入，只有 F10 两个账户在 2020-08-07 买入 601216 时超过 5%，且首仓申请量已经限制了股数。1791 次加仓的最高 N/P 为 3.95%。在 6056 次通过在池、报价和买价等检查并进入数量计算的申请中，锁定当时权益和现金，单独移除执行日的 0.5% 风险限制没有一次改变整手股数。移除 5% 资金上限会改变 2958 次。后者是逐单诊断，未重新分配之后的现金。实际每笔买入按 2N 计算的平均预算使用约为权益的 0.14% 至 0.15%。有 231 次加仓超过首仓实得，样本中没有加仓超过首单风险申请量。首仓申请、加仓间隔和止损仍使用 ATR。

### 提前退出及尾部

固定 Dual 的首仓及实际加仓，逐笔重放 Layer 卖点。统一止损第一次触发时，至少最新一层也会触发独立止损，或已触发通用退出。首仓保留期间不追补后续买单。按固定成交口径统计，海龟和 F10 分别有 157 和 163 笔原统一止损更早卖掉首仓，分层后只有 50 和 60 笔损益改善。以分层路径权息调整首仓价为基准，持有期间盘中曾涨 30% 定义大赢家，提早清仓中有 20 和 23 笔在统一退出前未达到该标准。

|全期变化，万元|海龟|F10|
|---|---:|---:|
|固定成交的首仓卖点变化|+481.99|+569.93|
|固定成交的加仓层变化|+344.92|+448.09|
|固定成交净变化|+826.92|+1018.02|
|其中大赢家贡献|+985.21|+1056.09|
|去掉绝对变化最大的一笔后，固定成交净变化|+646.21|+893.95|
|后续交易、数量和复利等变化|−510.09|−450.30|
|独立账户期末权益差|+316.83|+567.71|

早退笔数按统一组卖出日分期，分层后至期末仍持有首仓的有 5 和 9 笔。损益计入期末市值并在后段扣除 2021 年末已经产生的损益。固定成交诊断允许同股交易时间重叠，不能独立实盘执行。两组后段起始权益不同，比较收益率用各自期初，金额变化另列。独立账户的其余影响包括换股、后续是否买到和实际股数变化，无法单独归为现金影响。

每笔持仓从首仓到最后一层退出合并计损益。按最终平仓日分期，取已平仓笔数 5% 向上取整。最差按净损益除以首仓信号日权益排序，最优按净利润金额排序。费用合计含买卖佣金及相对于开盘价的滑点，净损益中已经计入，未重复扣费。

|账户|最差一笔|最差 5% 均值|最优 5% 合计万元|佣金及滑点万元|除权息记录|减仓次数|
|---|---:|---:|---:|---:|---:|---:|
|S0_C|-4.39%|-1.57%|2649.31|181.47|51|0|
|S0_Dual|-1.32%|-0.74%|1502.85|126.26|75|0|
|S0_Layer|-1.60%|-0.92%|1569.69|120.29|98|175|
|F10_C|-4.39%|-1.76%|2751.77|186.80|52|0|
|F10_Dual|-1.32%|-0.73%|1338.24|124.94|67|0|
|F10_Layer|-1.83%|-0.94%|1494.23|117.17|88|186|

分层与统一双限相比，年化和夏普在两种退出及两个期间均有改善，全期最大回撤和最差 5% 均值均恶化。2022 年起海龟年化只提高约 0.11 个百分点，F10 提高约 2.29 个百分点。按 60 日循环分块、相同日期配对重抽 5000 次，种子 20261220，四项夏普差的 95% 区间均含零。两段重叠且历史多次使用，结果仅作机制诊断。

### 归档及重放

- 原 C 两账户逐日权益、持仓数、现金、市值、应收和加仓成交与 018 一致，两段费用也与原账一致。52 项测试通过。独立程序从原始价、权息和周名单重算 14502 条日账，最大误差为零，逐笔核对 2138 笔持仓、4326 个买入层及 431 条账户权息记录，其中 27 条有新增股数。
- `summary.csv` 的 case 标识方案，period 为 all 或 post，opening、closing 为期初和期末权益，annual、sharpe、drawdown 为年化、夏普和负值最大回撤。金额用元，比率为小数。effective_avg 是股票市值权重平方和倒数的日均，空仓日取零。partial_days 按股票与日期去重，partial_legs 按层计数。
- `add_fills.csv` 前五列为 case、date、symbol、layer、shares，分别是方案、成交日、股票、层级、股数。E 为成交日前收盘权益，price 为含滑点成交价，commission 为另扣佣金。first_cap 是首笔开盘时风险申请量，requested 是本层计入现金之前的申请量。Layer 的 stop_after 是首仓线，layer_stop 是本层止损。C 的 risk_cap、funding_cap 仅供核对。
- `buy_orders.csv` 含未成交、取消和到期申请，`lots.csv` 包含各层卖出或期末估值及费用，`positions.csv` 汇总整笔，`actions.csv` 记录权息，`daily.csv` 记录净值。limits 列约束次数，fixed 列 519 笔双限加仓持仓的固定买入配对，attribution 汇总分解，tails 列尾部样本，contrasts 列配对差及区间。归档包 `cap80_layers.zip` 含代码快照和校验清单，不导出行情和缓存。

从项目根目录复现，保留同版公共代码、PIT、cap80_v1、006 和 018。每次另取编号。以下步骤按目录锁串行，行情每批 2048 行。

```bash
set -eo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
export VECLIB_MAXIMUM_THREADS=1 POLARS_MAX_THREADS=1 RAYON_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
RUN=$(.venv/bin/python -B studies/manage.py new-run cn_trade)
mkdir "$RUN/tmp"
export TMPDIR="$RUN/tmp"
flock /root/ZachL666 .venv/bin/python -m vnpy_research.datasets verify
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.prepare_round2 "$RUN" > "$RUN/input.log" 2>&1
flock /root/ZachL666 .venv/bin/python -m pytest -q -p no:cacheprovider studies/cn_trade/validation/test_round{2,12}.py tests/test_research_{engine,actions,batch}.py > "$RUN/tests.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.round12 "$RUN" > "$RUN/replay.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.audit_round12 "$RUN" > "$RUN/audit.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.round12 "$RUN" > "$RUN/analysis.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.limits_round12 "$RUN" > "$RUN/limits.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.finish_round12 "$RUN"
```

## 第十三轮 · 提高首仓占比与分层止损

2026-12-20 完成，正式结果在 `results/cn_trade/021/`。[事前登记](experiments/round13_plan.md) 的 SHA-256 为 `a2f895d2ee74db910e654080025b5a95cd2da9c47621161bbb4d624056735518`。沿用 020 的沪深 300 PIT、cap80_v1 每周 10 股、55 日收盘突破、前 20 日 ATR、1000 万元、100 股整手、佣金及滑点单边各 5 基点。海龟 S0 为跌破前 20 日低点，F10 为较持仓盘中高点回撤 10%，均收盘确认。先卖，再按代码新开，最后按代码加仓。保留 006 冻结。

每笔持仓买入名义风险合计至多 1%，买入额至多 20%，按比例分给各层。E、T、H、K、B、S 的各层资金百分数分别为 5/5/5/5、8/6/4/2、10/5/3/2、12/4/2/2、15/5、20。末档只运行 US。与 020 相比，均分的每层风险从 0.5% 变成 0.25%，两条限制在 N/P 为 2.5% 时相交。原信号日权益和执行前一市场日收盘权益取小值，按本层风险、资金和可用现金三项限制向下取整手。首仓另限当层风险申请量，待单权息调整 N 和股数，首笔成交后固定 N。加仓不继承首单股数，空余预算不转移。按 0.5N 阶梯，仍须在池，首仓成交后遇权息停止加仓。U 统一上移止损，L 各层按实际含滑点买价减 2N 独立止损，次开卖触发层，首层止损或通用退出卖全股。减仓后不重开或加仓，不重置高点。送转和分红按股票合计，最大余数分摊，余数并列先早层。

### 排名

全期 2017-01-03 至 2026-12-16，2417 日。后段自 2022-01-04 接续 2021 年末净权益及持仓，1200 日。年化和零利率夏普按 252 日，回撤自各段期初计算。仅全期最大回撤幅度超过 30% 的账户不排名，其余按全期夏普降序排列，未用稳定度过滤。表内前后段绩效依次为年化、夏普及最大回撤。2026 年只计至 12 月 16 日。

|总名次|账户|期末万元|全期绩效|2022 年起绩效|盈利年数，全期/后段|剔除一年全期夏普范围|加仓笔数|
|---:|---|---:|---|---|---|---|---:|
|1|F10_US|4618.14|17.29% / 1.1436 / -26.99%|15.64% / 1.1007 / -11.66%|8/10、4/5|1.013 至 1.349|0|
|2|F10_LB|4431.33|16.79% / 1.1418 / -25.04%|15.66% / 1.1145 / -10.88%|8/10、4/5|1.012 至 1.353|160|
|3|F10_UB|4036.49|15.66% / 1.1021 / -23.42%|13.70% / 1.0288 / -11.25%|8/10、4/5|0.936 至 1.293|167|
|4|F10_LK|3740.54|14.75% / 1.0668 / -25.77%|13.09% / 1.0128 / -10.90%|8/10、4/5|0.912 至 1.271|296|
|5|S0_US|5036.92|18.36% / 1.0354 / -24.17%|16.69% / 1.0382 / -16.43%|8/10、4/5|0.871 至 1.226|0|
|6|F10_LH|3314.34|13.31% / 1.0026 / -24.18%|11.74% / 0.9332 / -12.52%|8/10、4/5|0.827 至 1.217|323|
|7|S0_UB|4115.43|15.89% / 0.9689 / -24.97%|13.72% / 0.9219 / -18.12%|7/10、3/5|0.847 至 1.136|169|
|8|F10_LT|2995.61|12.12% / 0.9392 / -23.43%|10.31% / 0.8403 / -11.35%|8/10、4/5|0.769 至 1.139|353|
|9|S0_LB|3963.43|15.44% / 0.9287 / -24.10%|14.15% / 0.9241 / -17.42%|8/10、4/5|0.817 至 1.116|155|
|10|S0_LK|3372.37|13.51% / 0.8721 / -23.50%|12.25% / 0.8463 / -17.64%|8/10、4/5|0.728 至 1.055|307|
|11|F10_UK|2503.04|10.04% / 0.8259 / -16.89%|11.73% / 0.9266 / -10.51%|7/10、3/5|0.612 至 0.990|385|
|12|F10_LE|2385.99|9.49% / 0.8179 / -20.27%|9.69% / 0.8273 / -12.31%|7/10、4/5|0.658 至 1.007|412|
|13|S0_LH|2970.81|12.02% / 0.8034 / -23.53%|9.96% / 0.7228 / -17.37%|7/10、3/5|0.639 至 0.981|329|
|14|F10_UH|2343.67|9.29% / 0.7810 / -18.41%|10.52% / 0.8663 / -11.04%|8/10、4/5|0.565 至 0.945|410|
|15|S0_UH|2638.32|10.64% / 0.7622 / -20.91%|13.10% / 0.9031 / -17.25%|7/10、4/5|0.576 至 0.926|385|
|16|S0_LT|2590.07|10.43% / 0.7363 / -23.67%|9.11% / 0.7012 / -15.73%|7/10、3/5|0.572 至 0.918|352|
|17|S0_UK|2543.13|10.22% / 0.7358 / -22.60%|13.53% / 0.9348 / -17.57%|6/10、3/5|0.559 至 0.886|360|
|18|F10_UT|2180.21|8.47% / 0.7346 / -17.63%|9.67% / 0.8129 / -11.56%|8/10、4/5|0.512 至 0.920|434|
|19|S0_UT|2227.28|8.71% / 0.6660 / -22.52%|10.40% / 0.7792 / -15.10%|7/10、4/5|0.465 至 0.831|432|
|20|S0_LE|2073.70|7.90% / 0.6232 / -21.93%|7.33% / 0.6087 / -15.48%|6/10、3/5|0.441 至 0.794|429|
|21|F10_UE|1824.75|6.47% / 0.6048 / -16.36%|7.02% / 0.6333 / -13.89%|7/10、3/5|0.440 至 0.773|502|
|22|S0_UE|1888.73|6.85% / 0.5702 / -19.92%|8.01% / 0.6417 / -14.88%|6/10、3/5|0.397 至 0.729|480|

22 户全部合格。两种退出的 11 户内均由 US 排第一。分层止损中，首仓从 5% 提高到 15% 后，海龟夏普由 0.6232 提至 0.9287，F10 由 0.8179 提至 1.1418。分配同时改变了后续层的预算和层数，无法将全部增益单独归因于首仓大小。F10 的 LE、LB 和 US 实际首仓平均资金占比分别为 4.43%、11.10%、13.97%，平均账户仓位为 52.6%、66.5%、68.7%。有效持股数从 4.58 降至 3.94 和 3.49。

全期 F10 的 LB 与 US 夏普差为 −0.0018，60 日循环分块 5000 次配对重抽的 95% 区间为 [−0.123, 0.124]。后段差为 +0.0138，区间 [−0.125, 0.182]。两户的全期回撤峰谷均为 2019-04-08 至 2020-03-27。逐年剔除后两者始终占 F10 组前二，US 取第一 6 次，LB 4 次。后段单独剔除时，US 取第一 1 次，LB 4 次。海龟 US 在该组全期 10 次剔除中均列第一。剔除年度只删除相应日收益，不重新启动账户。两个期间重叠，区间未对多方案选择调整，仅为历史描述。

### 分层卖点与后续交易

固定 U 的首仓及实际加仓，改按 L 退出，允许同股多笔持有时间重叠，不另追买。按 U 卖出日归组计算早退笔数，分层持仓在数据截止时仍未退出的部分按市值计。表内早退为 U 更早卖出首层的笔数，改善为其中整笔净损益上升的笔数。挽回赢家指 U 退出时尚未达到涨幅 30%，按调整后的首仓价计算，L 持有期间盘中达到。金额单位为万元，独立账户差额等于固定卖点差额加其余路径变化，包含后续交易、股数、现金占用与复利。

|退出|配对|早退/改善|挽回赢家|首层变化|新增层变化|固定合计|去掉绝对影响最大一笔|其余路径|独立账户差额|
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
|S0|LE−UE|159/47|19|+433.19|+355.58|+788.77|+605.98|-603.80|+184.97|
|S0|LT−UT|149/46|19|+753.99|+423.80|+1177.79|+906.31|-815.00|+362.79|
|S0|LH−UH|125/39|18|+885.92|+319.04|+1204.96|+911.30|-872.47|+332.49|
|S0|LK−UK|117/34|17|+951.87|+239.46|+1191.33|+877.90|-362.10|+829.23|
|S0|LB−UB|76/16|6|+419.41|+0.00|+419.41|+210.91|-571.42|-152.00|
|F10|LE−UE|165/60|23|+567.13|+420.17|+987.30|+870.24|-426.06|+561.24|
|F10|LT−UT|150/51|21|+797.46|+486.64|+1284.10|+1113.12|-468.70|+815.40|
|F10|LH−UH|139/48|19|+960.69|+314.70|+1275.40|+1085.13|-304.73|+970.67|
|F10|LK−UK|133/43|19|+965.51|+240.69|+1206.20|+995.02|+31.30|+1237.50|
|F10|LB−UB|77/19|2|+206.81|+0.00|+206.81|+81.89|+188.03|+394.85|

全期同分配对比，10 对有 9 对分层夏普较高，后段 6 对较高。B 仅有两层，U 触发时第二层在 L 也触发，所以固定成交下差额全部来自首仓。F10 的 LB 比 UB 增加 394.85 万元，海龟 LB 比 UB 减少 152.00 万元。后者固定交易的首仓延后退出仍增加 419.41 万元，后续路径变化抵消了这一改善。F10 的 LK 对 UK 全期夏普增幅最大（+0.2409），同时回撤加深 8.87 个百分点。F10 的 LB 比 UB 夏普提高 0.0397，配对 95% 区间为 [−0.062, 0.143]。

### 整笔交易尾部与费用

每笔从首仓到最后一层退出，合并权息和买卖净损益。已平仓按最后卖出日归期，最差按损益除以原首仓信号权益排序，最优按净利润金额排序，均取笔数 5% 向上取整。全期 10 对中分层的最差 5% 均值均更低。1% 是基于成交股数与 2N 的名义风险预算，次开跳空等会使实际损失超过该值。

|账户|最差单笔|最差 5% 均值|最优 5% 合计万元|总佣金与滑点万元|减仓股日|有效持股数|平均持仓占比|
|---|---:|---:|---:|---:|---:|---:|---:|
|S0_UE|-1.32%|-0.72%|1307.75|116.55|0|3.72|50.84%|
|S0_LE|-1.60%|-0.90%|1384.13|110.91|185|4.76|56.85%|
|S0_UT|-1.82%|-0.82%|1619.85|140.67|0|3.87|56.45%|
|S0_LT|-2.26%|-1.07%|1637.97|134.34|160|4.88|64.35%|
|S0_UH|-1.90%|-0.83%|1756.69|146.76|0|3.96|59.92%|
|S0_LH|-2.45%|-1.10%|1891.88|149.71|149|4.72|66.01%|
|S0_UK|-1.98%|-0.92%|1581.91|142.17|0|3.90|59.99%|
|S0_LK|-2.65%|-1.15%|2084.63|154.97|133|4.59|68.18%|
|S0_UB|-2.48%|-1.14%|2836.06|194.60|0|3.79|67.31%|
|S0_LB|-3.31%|-1.40%|2500.12|164.68|67|4.18|71.14%|
|S0_US|-3.42%|-1.63%|3086.81|180.38|0|3.75|73.35%|
|F10_UE|-1.32%|-0.72%|1185.04|117.77|0|3.39|45.99%|
|F10_LE|-1.83%|-0.94%|1365.50|110.56|191|4.58|52.56%|
|F10_UT|-1.82%|-0.79%|1388.87|140.10|0|3.48|50.97%|
|F10_LT|-2.26%|-1.07%|1892.97|142.88|166|4.47|59.09%|
|F10_UH|-1.90%|-0.82%|1475.45|149.80|0|3.49|52.86%|
|F10_LH|-2.45%|-1.16%|1960.88|150.64|153|4.49|60.93%|
|F10_UK|-1.98%|-0.92%|1577.96|150.21|0|3.53|54.72%|
|F10_LK|-2.65%|-1.24%|2140.67|160.37|129|4.38|63.07%|
|F10_UB|-2.48%|-1.22%|2863.26|197.60|0|3.68|62.91%|
|F10_LB|-3.31%|-1.42%|2841.29|179.64|71|3.94|66.45%|
|F10_US|-3.42%|-1.64%|2872.95|183.31|0|3.49|68.65%|

### 核验、文件与复现

- 独立程序按原始开高低收、周名单和权息重建信号、买卖顺序、股数、减仓、次开价格、费用、应收及日账。56 项测试通过，53174 条日账最大差异为零。35380 条买入申请，14771 次买入，7931 笔持仓，6840 笔加仓，1626 条账户权息记录，其中 102 条新增股数。2174 笔有加仓的 U 持仓固定买入配对。累计名义风险与累计买入额逐笔核对，均在预算内。
- `summary.csv` 每户两行，exit 取 S0 或 F10，key 为退出与方案合并键，period 取 all 或 post。金额用元，收益和带负号回撤为小数。rank_all、rank_exit 均按全期排名，后段只列指标。first_weight、first_risk 是实际首笔买入额及 2N 名义风险除以当次适用权益的均值。effective_avg 采用股票持仓内部权重平方和倒数，空仓日为零。
- `add_fills.csv` 逐笔导出 scheme、date、symbol、layer、shares、exit、key。US 没有加仓行。各户压缩订单含 N、origin、prior、E、含滑点买价、股数上限、可用现金和止损。压缩日账、各层买卖、权息和合并持仓均在 books 子目录。固定回放与差额见 fixed、attribution，后段损益扣除 2021 年末已计部分。tails 为两端样本。stability、annual 记录分年与剔除结果，contrasts 含配对夏普差区间，种子 20261220。
- 复现须保留原版项目、冻结行情和参考副本及 006、020。每批 5 或 6 户，线程限制为 1，以下命令从项目根目录另取编号。完整包 cap80_weights.zip 包含源码快照、账户与校验清单，行情和临时文件不入包。

```bash
set -eo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
export VECLIB_MAXIMUM_THREADS=1 POLARS_MAX_THREADS=1 RAYON_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
RUN=$(flock /root/ZachL666 .venv/bin/python -B studies/manage.py new-run cn_trade)
mkdir -p "$RUN/tmp" "$RUN/source/experiments"
export TMPDIR="$RUN/tmp"
cp -n studies/cn_trade/experiments/round13_plan.md "$RUN/source/experiments/"
flock /root/ZachL666 .venv/bin/python -m vnpy_research.datasets verify > "$RUN/dataset.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.prepare_round2 "$RUN" > "$RUN/input.log" 2>&1
flock /root/ZachL666 .venv/bin/python -m pytest -q -p no:cacheprovider studies/cn_trade/validation/test_round{2,12,13}.py tests/test_research_{engine,actions,batch}.py > "$RUN/tests.log" 2>&1
flock /root/ZachL666 .venv/bin/python -m studies.cn_trade.experiments.round13 "$RUN" > "$RUN/freeze.log" 2>&1
for k in S0 F10; do
  for b in 0 1; do
    flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.round13 "$RUN" "$k" "$b" > "$RUN/replay_${k}_$b.log" 2>&1
    flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.audit_round13 "$RUN" "$k" "$b" > "$RUN/audit_${k}_$b.log" 2>&1
  done
done
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.round13 "$RUN" > "$RUN/analysis.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.finish_round13 "$RUN"
```

## 第十四轮 · 两层独立预算与止损距离

2026-12-20 完成，正式结果在 `results/cn_trade/023/`。[事前登记](experiments/round14_plan.md) 的 SHA-256 为 `f37e7c5cf4cdb0323e6c1b2f7b3cf21ee89639cddc0e6ae42cfdd0cd4988b229`。沿用 021 的 cap80_v1 510 周、沪深 300 PIT、183 只历史入选股票。全期 2017-01-03 至 2026-12-16，2417 日，后段自 2022-01-04 接续 2021 年末持仓和权益，1200 日。初始资金 1000 万元，有限现金，单边佣金和滑点各 5 基点。候选股收盘突破此前 55 日最高价，S0 跌破前 20 日低点、F10 自建仓日最高价回撤 10% 退出，均次可交易开盘执行。开盘先卖再按代码开仓再按代码加仓。仍在池、收盘达到首笔含滑点买价加 0.5N、无待卖单才尝试次市场日加仓，开盘含滑点价不低于上次买价，最多加一次。首仓后权息或减仓永久停止本笔加仓。

六位编码从左到右分别取首仓资金 12/18%、加仓资金 2/5%、首仓风险 0.35/0.75%、加仓风险 0.10/0.25%、首仓止损 2/3N、加仓止损 1/2N，0 取左、1 取右。LB 为 15/5%、0.75/0.25%、2/2N。各层均以首仓信号日与执行前一市场日净权益的较小值 E，按资金、风险和可用现金独立计算，买入向下取整手。首仓另限原风险申请量。N 是首单信号 ATR20，经待单权息调整，成交后固定。以各层自身含滑点买价减 kN 为止损线，收盘触发次开卖相应层，首层或通用退出清全股。高点不重置。股票总权息按实有数量最大余数分摊，并列优先早层。无额外 20% 总额上限，不转移未用预算。

### 主组排名

仅全期最大回撤幅度不超过 30% 的账户按全期夏普排名。绩效按年化、夏普、最大回撤排列。年化与夏普按 252 个交易日，零利率、样本标准差。分段回撤以段初权益开始计算。盈利年份中 2026 年截至 12 月 16 日。尾部为按最终卖出日统计的已平仓整笔，净损益除以原信号权益后排序，取最差 5% 的均值，笔数向上取整。

|名次|账户|期末万元|全期绩效|2022 年起绩效|盈利年份，全期及后段|最差 5%|加仓次数|
|---:|---|---:|---|---|---|---:|---:|
|1|F10_G111101|4988.79|18.24% / 1.1761 / -27.51%|17.38% / 1.1911 / -12.19%|8/10、4/5|-1.58%|140|
|2|F10_G101101|4679.06|17.46% / 1.1711 / -25.83%|15.76% / 1.1204 / -11.06%|8/10、4/5|-1.43%|151|
|3|F10_G111001|4623.36|17.31% / 1.1510 / -26.46%|15.82% / 1.1131 / -11.77%|8/10、4/5|-1.46%|145|
|4|F10_LB|4431.33|16.79% / 1.1418 / -25.04%|15.66% / 1.1145 / -10.88%|8/10、4/5|-1.42%|160|
|5|F10_G111100|4434.29|16.80% / 1.1235 / -25.45%|15.47% / 1.0951 / -11.31%|8/10、4/5|-1.46%|148|
|6|F10_G111111|4032.11|15.65% / 1.0914 / -25.03%|14.79% / 1.0710 / -12.15%|8/10、4/5|-1.48%|149|
|7|F10_G011101|3861.67|15.13% / 1.0882 / -24.48%|14.22% / 1.0618 / -11.09%|8/10、4/5|-1.24%|176|
|8|F10_G111110|3701.33|14.62% / 1.0470 / -24.89%|14.39% / 1.0517 / -11.42%|8/10、4/5|-1.36%|156|
|9|F10_G101110|3572.43|14.20% / 1.0384 / -24.75%|14.25% / 1.0477 / -10.98%|7/10、4/5|-1.34%|163|
|10|S0_G111101|4880.18|17.97% / 1.0097 / -24.82%|16.32% / 1.0095 / -17.01%|8/10、4/5|-1.60%|145|
|11|F10_G110101|3144.38|12.69% / 1.0003 / -22.89%|13.03% / 1.0247 / -10.84%|7/10、4/5|-1.03%|182|
|12|S0_G111001|4540.36|17.09% / 0.9929 / -23.92%|15.88% / 0.9955 / -16.90%|8/10、4/5|-1.52%|147|
|13|S0_G101101|4435.93|16.80% / 0.9844 / -23.59%|15.90% / 1.0034 / -16.66%|8/10、4/5|-1.48%|152|
|14|F10_G000000|2827.45|11.45% / 0.9774 / -21.09%|12.38% / 1.0315 / -10.40%|7/10、4/5|-0.87%|209|
|15|S0_G111100|4181.63|16.09% / 0.9460 / -24.91%|14.92% / 0.9493 / -16.88%|8/10、4/5|-1.54%|146|
|16|S0_LB|3963.43|15.44% / 0.9287 / -24.10%|14.15% / 0.9241 / -17.42%|8/10、4/5|-1.40%|155|
|17|S0_G101110|3465.80|13.84% / 0.8803 / -23.36%|14.95% / 0.9760 / -17.98%|8/10、4/5|-1.36%|166|
|18|S0_G011101|3316.31|13.31% / 0.8644 / -23.33%|12.44% / 0.8592 / -17.55%|8/10、4/5|-1.21%|171|
|19|S0_G111111|3536.26|14.08% / 0.8616 / -25.72%|13.89% / 0.9016 / -18.45%|8/10、4/5|-1.50%|156|
|20|S0_G110101|3097.77|12.51% / 0.8507 / -21.62%|13.61% / 0.9271 / -16.66%|8/10、4/5|-0.96%|183|
|21|S0_G111110|3282.30|13.19% / 0.8313 / -24.41%|13.63% / 0.8886 / -18.66%|8/10、4/5|-1.43%|165|
|22|S0_G000000|2670.31|10.78% / 0.7996 / -20.54%|11.83% / 0.8607 / -15.49%|8/10、4/5|-0.84%|208|

22 户均满足回撤目标。两种退出下全期夏普最高的都是 G111101。F10 以 1.1761 居首，2022 年起为 1.1911；海龟全期为 1.0097，后段为 1.0095。G111101 两层买入额超过原始信号日权益 20% 的持仓在海龟、F10 各有 76、80 笔，预算允许合计 23%。相对于 LB，F10 的首仓资金上限由 15% 提至 18%，实际首仓均值从 11.10% 增至 12.28%。全期夏普提高 0.0342，最大回撤加深 2.46 个百分点，最差 5% 平均亏损从 1.42% 增至 1.58%。

F10 的第二名 G101101 缩小加仓资金上限至 2%，全期夏普比第一名低 0.0049，最大回撤浅 1.68 个百分点。第一名减第二名的配对夏普差 95% 区间为 [−0.0710, 0.0943]。第一名减 LB 的区间为 [−0.0575, 0.1295]。全期逐年剔除 10 次，G111101 在 F10 组 9 次居首，在海龟组 10 次居首。后段 F10 单独逐年剔除 5 次有 4 次居首。名次由全期夏普决定，历史差异尚不足以分辨这两种加仓额度的稳定优劣。


### 止损与定量的分解

基准 G111101 的两层分别为 18% 和 5% 资金、0.75% 和 0.25% 风险，均取 2N。以下只改变止损倍数与相应的风险定量。诊断 D32、D21、D31 的数字对应首仓与加仓止损倍数，股数分母仍用 2N。它们会受现金、权益和再入影响，实际股数可变，放宽止损后也可能超过指定风险。诊断账户不参与排名。

1. 固定原始成交日期、股数及价格，逐层重放卖点并处理权息、费用与期末市值。其他交易不占用现金，同一股票可能有重叠持仓，仅用于解释卖点。
2. D 相对基准的账户损益变化扣除固定成交差额，得到资金占用、重新入场、后续股数和复利等路径变化。
3. 主组减 D 得到改用 kN 定量的增量，包含重新定量引发的后续交易变化。分解与应用顺序有关。三个金额相加为实际账户损益差。后段按 2021 年末切开损益，两端权益不同，金额不直接代表收益率变化。

|退出|方案|止损|同股数卖点万元|后续变化万元|重新定量及后续万元|全期合计万元|D 夏普变化|定量夏普变化|
|---|---|---|---:|---:|---:|---:|---:|---:|
|S0|G111111|3/2N|-207.47|-812.33|-324.12|-1343.92|-0.1382|-0.0100|
|S0|G111100|2/1N|-319.15|-364.45|-14.95|-698.55|-0.0589|-0.0048|
|S0|G111110|3/1N|-526.62|-1129.64|+58.38|-1597.88|-0.2230|+0.0446|
|F10|G111111|3/2N|+0.90|-553.06|-404.52|-956.68|-0.0766|-0.0081|
|F10|G111100|2/1N|-213.50|-328.31|-12.69|-554.50|-0.0483|-0.0042|
|F10|G111110|3/1N|-212.60|-406.59|-668.27|-1287.46|-0.0664|-0.0627|

### 同股数卖点与尾部贡献

固定 572 笔原始持仓，857 个买入层。每笔先复现 2/2N 的原始退出，再替换止损。首仓放宽只改变首仓卖点，加仓收紧只改变新层卖点，两者同改的卖点影响相加。浮点差绝对值不超过 0.000001 元计持平。下表中改善与恶化金额按两组分别合计。大赢家指按权息调整的首仓买价计算，基准持有期间盘中曾涨 30% 的股票。

|退出|变化|改期数|改善/持平/恶化|改善万元|恶化万元|其中大赢家的恶化万元|最差三笔万元|去掉最差一笔后净变化万元|
|---|---|---:|---|---:|---:|---:|---:|---:|
|S0|首仓 3N|102|22/2/78|+187.11|-394.58|+0.00|-82.05|-178.19|
|S0|加仓 1N|82|55/1/26|+83.45|-402.60|-336.68|-219.75|-226.84|
|F10|首仓 3N|121|27/1/93|+496.98|-496.08|+0.00|-84.51|+36.22|
|F10|加仓 1N|71|56/1/14|+100.96|-314.46|-299.51|-239.59|-101.23|

限制加仓亏损的同时，提前卖出部分大赢家降低了总利润。F10 中损失最大的三笔合计超过了全部提前卖出交易的净损失。单独删除最大负贡献后，两种退出下加仓收紧的同股数差额仍为负。以下单独冻结基准每笔申请的权益、资金预算、买价和可用现金，对同一申请替换风险分母。统计包括合格报价后的零成交申请，不把本笔变化传到后续订单。

|退出|变化|申请次数|股数变化次数|原合计买入额万元|替换后万元|变化比例|
|---|---|---:|---:|---:|---:|---:|
|S0|首仓 3N|732|121|80217.03|70134.12|-12.57%|
|S0|加仓 1N|685|10|11693.12|11866.12|+1.48%|
|F10|首仓 3N|721|140|82836.71|71263.25|-13.97%|
|F10|加仓 1N|708|14|12273.21|12552.12|+2.27%|

F10 的首仓放宽到 3N，同股数的直接卖点净变化接近零。完整账户相对基准减少 956.68 万元，其中保留 2N 定量时已经少了 552.17 万元，另有 404.52 万元来自改用 3N 定量及其后续影响。海龟在同股数下即损失 207.47 万元，独立账户少 1343.92 万元。两种退出下，首仓 3N 在冻结订单环境中使买入总额下降约 13% 至 14%。加仓收紧到 1N 会放大风险定量的股数上限，但实际买入总额增幅很小，主要损失发生在退出和后续资金路径。两项同时变更在两种退出中都没有改善全期夏普。

本次历史检验仅覆盖预先指定的 10 个编码和 LB，无新增参数筛选。固定买入回放和 D 账户均为诊断，不能将其中一项收益直接外推至可执行的组合。006 前向冻结保持不变。

### 核验与复现

022 已完成全部回测和逐日独立核验，逐单定量汇总因零成交申请没有实际成交价中止。保留 022，按规则新取 023，将 142 个压缩账本文件逐一校验并独立复制，lineage.json 记录来源校验值。修正汇总时的报价读取，使用开盘价乘 1.0005 处理有报价但未成交的申请，成交单与实际价格核对。重做汇总，不改成交、策略或预登记。以下命令从冻结输入复现全程。

8 项针对性测试通过。主组从原始行情独立重算 53174 条日账、6931 笔整股持仓、10504 次买入及 1725 条账户权息记录，另核验 6 个诊断账户，合计 67676 条日账，最大权益差为零。两户 LB 与 021 的全部日账、订单、实际成交和权息一致，两段收益、夏普、回撤、佣金、滑点、买卖分层净利与尾部统计也已复核。主组订单检查包含可用现金、原始首仓权益上限、除权后的加仓取消、每层资金与风险上限和实际成交股数。诊断 D 的定量分母独立于实际止损距离。

- `summary.csv` 共 44 行，period 取 all/post，exit 取 S0/F10，key 由 exit 与 scheme 拼接。金额用元，年化和带负号回撤均为小数。over20 为两笔含滑点买入额合计超过原信号权益 20% 的持仓笔数，分期按加仓日计。first_weight 和 added_weight 为每层实际买入额除适用权益的均值。first_risk 按实际股数乘首仓止损距离计算。排名均按全期。
- `add_fills.csv` 为主组全部 3573 笔加仓，层级固定 2。诊断账户的汇总独立存于 diagnostics。attribution 分解卖点、后续交易和重新定量，locked_effects 统计同股数改变卖点的贡献，sizing 固定订单环境核对数量。正文和各表均按未四舍五入数计算。
- `annual.csv` 按自然年列收益与剔除该年日收益后的夏普及组内名次，不重启账户。contrasts 为同一退出相对 G111101 或 LB 的差额与 60 日循环分块重抽 5000 次的配对夏普差 95% 区间，种子 20261220。未作多方案筛选校正，后段与全期重叠。tails 为最优和最差交易，最优按净利润金额。books 存账户明细和同股数逐层回放，均为 gzip 压缩 CSV。
- 源码和明细以 cap80_stops.zip 归档，包内 SHA256SUMS 校验研究材料。导出目录的 SHA256SUMS 单独校验交叉验证文件及整包。复现保留同版项目、006、021（含只读价格数组）、原始 PIT 和 cap80_v1，不改原目录。每批 3 至 6 个账户，以下命令在项目根目录执行。

```bash
set -eo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
export VECLIB_MAXIMUM_THREADS=1 POLARS_MAX_THREADS=1 RAYON_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
RUN=$(flock /root/ZachL666 .venv/bin/python -B studies/manage.py new-run cn_trade)
mkdir -p "$RUN/tmp" "$RUN/source/experiments"
export TMPDIR="$RUN/tmp"
cp -n studies/cn_trade/experiments/round14_plan.md "$RUN/source/experiments/"
flock /root/ZachL666 .venv/bin/python -m vnpy_research.datasets verify > "$RUN/input.log" 2>&1
flock /root/ZachL666 .venv/bin/python -m pytest -q -p no:cacheprovider studies/cn_trade/validation/test_round{12,14}.py > "$RUN/tests.log" 2>&1
flock /root/ZachL666 .venv/bin/python -m studies.cn_trade.experiments.round14 "$RUN" > "$RUN/freeze.log" 2>&1
for b in 0 1 2; do
  for k in S0 F10; do
    flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.round14 "$RUN" "$k" "$b" > "$RUN/replay_${k}_$b.log" 2>&1
    flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.audit_round14 "$RUN" "$k" "$b" > "$RUN/audit_${k}_$b.log" 2>&1
  done
done
flock /root/ZachL666 .venv/bin/python -m studies.cn_trade.validation.locked_round14 "$RUN"
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.validation.round14 "$RUN" > "$RUN/analysis.log" 2>&1
flock /root/ZachL666 .venv/bin/python -u -m studies.cn_trade.experiments.finish_round14 "$RUN"
```
