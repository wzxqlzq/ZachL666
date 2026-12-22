# 沪深 A 股成交研究

**研究入口**　[双机制成对回放](paired.py) · [三方向复核](neighbours.py) · [交叉验证](paired_compare.py) · [资金起点与容量](capacity_start.py) · [研究方案](paired_plan.md) · [涨跌停、手数与费用](rules.py) · [委托和成交](book.py) · [分钟撮合](intraday.py) · [分钟重报价](panel.py) · [独立核账](terminal_ledger.py)

## 后续沪深 A 股研究默认同时比较两种委托方式

1. 固定信号、选股名单、持仓规则、数据、起点、初始资金、费用和压力条件，每一项都独立运行 `auction` 竞价基础版与 `guard02` 买入限价保护版。基础版以涨停价为买入申报上限，保护版以参考价上浮 2% 并向下取至分、再受涨停价限制。两者都在开盘前定量并预留全额。开盘价用于判断成交和记账，2% 不是滑点。开盘涨停拒绝买入，开盘跌停拒绝卖出是本研究的保守假设。日线无法还原排队、真实开盘供给和盘中补单。
2. 只接受显式市场 CN。两版分别核算净值、扣费夏普、回撤、未成交和部分成交。主表按各自回撤幅度不超过 30% 后的净夏普排名。标记双边达标、较低夏普和较深回撤，保留任一版超限、排序反转和差值区间。禁止按每段表现拼接最优收益。已知开盘价后定量、5% 限价或分钟诊断均不能替代这两列。
3. 本课题复用 `executions("CN")` 逐组构建、`validate_pairs(rows, keys)` 检查候选和机制完整性，并核验实际变量集合与事先登记完全相同。后续独立课题先按项目隔离规则用 snapshot 固定版本，再在各自课题实现成对回放和核账。公共引擎、其他市场、旧结果及模拟盘的执行配置不随之改变。
4. [历史版回放](replay.py)仅用于复原旧研究。新实验可使用 [PairedBook 和 terminal_schedule](neighbours.py) 与 [含终止事件的核账](terminal_ledger.py)。出现有对价的终止事件时，撤销委托并冻结原持股，等待期沿用最后估值，开盘定量完毕后才在结算日按已封存换股对价变现。未知对价按该版配置零回收。每次研究均应核对规则覆盖期和固定输入。

这是 cn_cross 的沪深 A 股专用模块。日线入口要求显式传入 `--market CN`，仅接受本课题沪深股票白名单类型。历史规则日期范围为 2017-01-01 至 2026-12-16。北交所、港股、美股、债券、ETF 以及无涨跌幅限制的特殊上市期不在此次验证范围。导入本模块不注册全局规则。公共回测引擎、既有研究和冻结的前向策略保持原样。

## 启动前先确定申报价和资金

- 沿用三套已封存账户。关注项 30A-26-VH，原对照 22N-25-FR，简化项 24A-25-FR。均使用 cap80、前 55 个有效日高点突破、2N 初始止损、12% 移动退出、不加仓。
- 按次日开盘前可得的行情参考价、前收权益与已知公司行动设置委托。基础版用涨停价作为买单上限，限价保护版用参考价上浮 2% 或 5% 后向下取至分并受涨停价约束。可用资金按委托上限预留，预留额包括费用。不使用同一轮卖出款、未成交买单返还款及预计卖出释放的风险。股数同时受首仓资金、ATR 风险、动态市值及组合预算约束。
- 开盘涨停不买，开盘跌停不卖。开盘价超出买入限价则放弃，不参考当天是否随后打开。没有报价的首仓保留到可交易或出池。有价但未买足的余单失效，下一次买入需新信号。未成止损卖单继续保留，超额减仓收盘重算。按板块手数、单笔申报上限和 T+1 处理，保留除权、派息和锁定期。ST 不新开仓。股票有首价也未必有足够对手盘。
- 成交以原始开盘价记账，模型滑点单列。券商佣金假设每个成交子单万五且最低 5 元，含规费，实际需按账户合同换入。卖方印花税从 2023-08-28 起由千分之一降至万五，双边过户费从 2022-04-29 起由十万分之二降至十万分之一。依据见[财政部公告](https://www.mof.gov.cn/jrttts/202308/t20230828_3904235.htm)、[中国结算过户费通知摘要](https://jrj.wuhan.gov.cn/ynzx_57/xwzx/202204/t20220429_1964160.shtml)、[上交所规则](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml)和[深交所规则](https://docs.static.szse.cn/www/lawrules/rule/trade/current/W020260424690713155663.pdf)。
- 日线容量情景用过去 20 个有效日成交股数中位数乘 1% 或 3%，只作为开盘容量压力代理。实际当日全日量仅作事后检查。独立分钟研究使用 043 版订单和 046 的历史行情，按先前已完成区间的成交量设申报上限、再按当前区间成交量限制实际模拟成交。先保留 048 全部未匹配记录，结果不混入账户绩效。

## 固定输入与运行命令

从项目根目录使用原虚拟环境。只读复用前期封存资料及 23 个参考副本。每一步单独分配新编号，失败重试也更换编号。下面的例子复现三个冻结候选、两种成交方式及三种起点。

```bash
set -Ceuo pipefail
py=.venv/bin/python
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
RUN=$("$py" -B studies/manage.py new-run cn_cross)
mkdir "$RUN/tmp"
export TMPDIR="$RUN/tmp"
"$py" -B -m vnpy_research.datasets verify > "$RUN/dataset.log" 2>&1
"$py" -B -m pytest -q -p no:cacheprovider --basetemp="$RUN/tmp/tests" studies/cn_cross/validation studies/cn_cross/ashare > "$RUN/tests.log" 2>&1
"$py" -B -m studies.cn_cross.ashare.paired --market CN --root "$RUN" \
  --data research_data/pit_cn_us_20261216 \
  --db research_data/offline_20261217/cn/ashare_pit.duckdb \
  --sources research_data/pit_sources_20261216 \
  --archive /mnt/data/cn_cross/050/CSI300_execution.zip > "$RUN/main.log" 2>&1
```

更换新编号，重复上例，将模块名末尾 `paired` 换成 `neighbours` 复核各单项变量。统计比较使用固定 051–054 的摘要，另取号运行 `"$py" -B -m studies.cn_cross.ashare.paired_compare "$RUN" /mnt/data/cn_cross/050/CSI300_execution.zip > "$RUN/main.log" 2>&1`。追加起点压力核查则重复上例，使用 `capacity_start` 模块，在启动前将封存的 `results/cn_cross/056/055_compare.py` 按原名复制到本次新目录，核对 055 代码摘要及各汇总表。以上均须设置私有临时目录和日志。校验不符时先恢复固定版本。

分钟对照在同一终端另取编号。原始数据固定为 046 的只读副本。校验失败恢复对应版本，不能自动下载替换。

```bash
RUN=$("$py" -B studies/manage.py new-run cn_cross)
mkdir "$RUN/tmp"
export TMPDIR="$RUN/tmp"
"$py" -B - "$RUN" > "$RUN/panel.log" 2>&1 <<'PY'
from pathlib import Path
import sys
from studies.cn_cross.ashare.panel import run
run(Path(sys.argv[1]), Path("results/cn_cross/046/minute.csv.gz"),
    "dcac99a5155bf51801cf965610a44dfe334e2e5fd62fb63f591a71ae51e8441f",
    Path("/mnt/data/cn_cross/043/CSI300_open.zip"))
PY
```

[追加压力](crosscheck.py) 对 044–048 树摘要和 047 全部版本文件校验后，只读复用原始输入。保持上方环境设置，另取号并设置私有 TMPDIR，使用 `"$py" -B -m studies.cn_cross.ashare.crosscheck "$RUN" research_data/pit_cn_us_20261216 research_data/offline_20261217/cn/ashare_pit.duckdb research_data/pit_sources_20261216`。另取编号运行 `"$py" -B -m studies.cn_cross.ashare.compare "$RUN"` 汇总固定 047 和 049，准备好该编号的 README.md 后运行 `"$py" -B -m studies.cn_cross.ashare.report "$RUN"`。将各步标准输出与错误都存入其相应目录。

## 查找记录

- 044 以中国能建单个交易日试取 48 根 5 分钟行情。045 在请求前因代码路径类型错误停止，保留日志。046 修复后按原订单的 1,038 个股票日取回 34,656 根记录。
- 047 日线原版复算和执行假设比较。accounts.csv 是绩效，execution.csv 是费用和未成交原因，checks.csv 是独立核账结果。每个账户的 daily 和 orders 压缩表记录逐日持仓及逐次委托。
- 048 分钟回放。minute_coverage.csv 记录每个股票日的可用性及剔除原因，minute_detail.csv 和 minute_summary.csv 分别是明细和汇总。
- 049 在已看过 047 排名后追加联合压力，不重写原排名。050 提供配对区间、工作簿和核验包。此前未启用模拟跟踪或实盘。
- 051 原六户逐笔复算及 2022、2025 空仓重启。052 合成订单测试失败。053 旧引擎遇换股持仓停止。054 补入延迟换股结算并复核三方向，查 selection_*、exit_*、size_* 及 conversions.json。
- 055 汇总九项双侧比较、历史分段、滚动窗口及单变量变动。056 追加分起点容量压力并复算 055，见 cash_stress.csv。057 导出至 /mnt/data/cn_cross/057，研究结论与摘要见[课题记录](../README.md#双机制默认研究与三候选复核)。

## 多指标与历史复测

[本轮方案](metric_plan.md) · [主账户](multi.py) · [旧策略](retest.py) · [压力交叉验证](metric_challenge.py) · [多重比较](multiple_check.py)

058 复核两档风险。059 取得中证 H00300、000300，保存请求和响应的摘要。使用固定 059 副本，禁止静默更新。060 对齐中止。061 将 2018-06-18 的额外零量指数观察排除后再按交易日收盘求收益，保留两端变化。061 测试有一项合成预期错误，062 修正。062、063、064、065、066 均使用固定上游。复跑产生新编号，归档校验依然指向原上游，不自动追踪新输出。

从项目根目录按上文的环境和日志约定，每个模块各取新编号、各自设置 TMPDIR，用 `"$py" -B -u -m studies.cn_cross.ashare.模块名` 加下表参数，标准输出和错误重定向至该编号。凡涉及行情回放先验证数据集。失败留存，重试用新号。以下的“全套参数”指上文 paired 命令中自 `--market CN` 起的所有参数。

|模块|参数|用途|
|---|---|---|
|metric_screen|`"$RUN" results/cn_cross/037 results/cn_cross/059`|核对 639 条历史记录与指数|
|multi|全套参数|复现六户并计算全套指标|
|retest|全套参数|329 个历史配置成对回放|
|multi_compare|`"$RUN" results/cn_cross/062`|账户配对区间与同股交易分解|
|metric_challenge|全套参数|历史代表与原候选的交叉复核|
|multiple_check|`"$RUN" results/cn_cross/063`|全体方案联合区间与逐年比较|
|metric_report|`"$RUN"`|在当前新编号准备报告 README.md 后排他导出|

单笔交易复核见 trade_metrics.py，回撤与退出见 path_metrics.py，市场与持仓见 exposure_metrics.py。投影到第一个交易日之前的初始净值只用于起点，不能算作有收益的额外一天。原交易逻辑与公共引擎未变更。


## 主策略随机构池

[预先固定的比较方法](pool_plan.md) · [周名单](pool_inputs.py) · [完整回放](pool_replay.py) · [配股及核账](pool_rights.py) · [复核及统计](pool_compare.py) · [图表](pool_chart.py) · [导出](pool_report.py)

仅对 30A-26-VH 进行比较。读取固定版本 random_pit_weekly_v1 的 CN_rankings.csv，抽样种子 20261216。依次校验所有 100 条路径的 510 个生效周和每周 50 只的资格，完成截取再排序。另一组同号路径按 cap80 当周实际留存数尽量保留上周名单，保留顺序的哈希输入详见预先固定的方案。两组均保持交易日、风险、退出、订单顺序和费用不变。按相同的交易日继承账户，2026 年截至 12 月 16 日。

沿用本页开头的终端设置和数据集校验。从仓库根目录运行，每一行命令均须先单独 new-run cn_cross，重新设置 RUN、TMPDIR。标准输出与错误输出保存到该次编号的 main.log，发布阶段用 publish.log。下游使用已封存的上游编号和校验和。复现时禁止将新编号自动替换为上游版本。

```bash
"$py" -B -u -m studies.cn_cross.ashare.pool_inputs --market CN --root "$RUN" --data research_data/pit_cn_us_20261216 --db research_data/offline_20261217/cn/ashare_pit.duckdb --sources research_data/pit_sources_20261216 --random research_data/random_pit_weekly_v1 --base results/cn_cross/028
"$py" -B -u -m studies.cn_cross.ashare.pool_replay --market CN --root "$RUN" --data research_data/pit_cn_us_20261216 --db research_data/offline_20261217/cn/ashare_pit.duckdb --sources research_data/pit_sources_20261216 --archive /mnt/data/cn_cross/050/CSI300_execution.zip --pool results/cn_cross/068
"$py" -B -u -m studies.cn_cross.ashare.pool_compare "$RUN" results/cn_cross/068 results/cn_cross/070 research_data/random_pit_weekly_v1/CN_rankings.csv
"$py" -B -u -m studies.cn_cross.ashare.pool_report "$RUN"
```

最后一行先在新编号内准备 README.md。068 保存全量私有行情、前收价和 ST，导出包只收录这两个原始数组的来源或校验值。069 因 302132.SZSE 暂停，保存完整日志。依据[深交所披露的公司公告](https://disc.static.szse.cn/disc/disk03/finalpage/2025-02-15/cedb693a-f5ee-4463-9682-ea33d406b569.PDF)，300114 于 2025-02-17 变更代码。固定数据中该证券首次成为样本成分为 2025-06-16。070 仅在本模块回放进程中用 300114 判断该代码所属板块，订单和行情沿用原证券标识。公共规则与过往快照不变。
