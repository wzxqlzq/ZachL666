# BTCUSDT U 本位永续合约

遵守[研究隔离规则](../README.md)。本阶段只采集和核验币安 BTCUSDT USDT 本位永续历史行情。无策略评测、选参或交易。后续若比较业绩，须先按[固定参数研究流程](../MINING.md)登记本市场时间边界、已见范围与成交机制。

## 固定版本 006

数据目录为 `results/btc_usdt/006/data/`，共 92 个数据文件，75,206,958 字节。截止点为 2026-12-22 13:10 UTC，不含该时刻。表中首末时间均为 UTC，K 线取开盘时刻。首日、首小时和首根标记价格覆盖的交易时段不足完整周期。

| 文件 | 记录数 | 第一条 | 最后一条 | 时间缺口 |
| --- | ---: | --- | --- | ---: |
| `1m/*.npy.xz` 成交 | 3,832,992 | 2019-09-08 17:57 | 2026-12-22 13:09 | 1 |
| `BTCUSDT-1h.parquet` 成交 | 63,884 | 2019-09-08 17:00 | 2026-12-22 12:00 | 0 |
| `BTCUSDT-1d.parquet` 成交 | 2,662 | 2019-09-08 | 2026-12-21 | 0 |
| `BTCUSDT-mark-15m.parquet` 标记价 | 245,379 | 2019-12-23 11:45 | 2026-12-22 12:45 | 2 |
| `BTCUSDT-funding.csv` 资金费率 | 7,981 | 2019-09-10 08:00 | 2026-12-22 08:00:00.001 | 0 |

### 回测前需知

- 2019-09-08 19:00 缺 1 根成交分钟线。该分钟所在的官方 3 分钟 K 线没有成交。原始序列另有 712 根成交量为零的分钟线，原样保留。
- 15 分钟标记价缺 2020-01-19 13:15 和 2023-11-10 03:45。后者可用 010 的单行补充文件还原，前者查不到完整的更细粒度标记价。资金费率本身连续，4,536 条记录未附结算标记价。
- 分钟汇总与官方独立周期之间有 27 个小时和 22 个日历日存在差异，其中 11 个小时、5 天涉及价格字段，其余仅涉及成交统计。详见 `results/btc_usdt/006/quality.json`。使用某一周期时应固定数据来源，不要把不同来源来回拼接。
- 这批数据覆盖 K 线及资金费率，未采集逐笔成交和深度盘口。所有文件只在本地保存，未向共享数据目录写入。

### 从项目根目录读取

```python
from pathlib import Path
import polars as pl
from studies.btc_usdt.experiments.bars import read_month, iter_months

data = Path("results/btc_usdt/006/data")
hour = pl.read_parquet(data / "BTCUSDT-1h.parquet")
day = pl.read_parquet(data / "BTCUSDT-1d.parquet")
mark = pl.read_parquet(data / "BTCUSDT-mark-15m.parquet")
funding = pl.read_csv(data / "BTCUSDT-funding.csv", try_parse_dates=True)
minute = read_month(data, "2025-01")
for month in iter_months(data, "2025-01", "2025-02"):
    print(month.shape)
```

在根目录执行以下只读校验。失败时应恢复本地对应版本并查明差异。

```bash
sha256sum -c studies/btc_usdt/checksums.sha256
(cd results/btc_usdt/006 && sha256sum -c SHA256SUMS)
.venv/bin/python -B studies/btc_usdt/validation/verify.py --run results/btc_usdt/006 --sha256 0e298456bc25387d8f26f33af35bd14bdf28a978f66a9ab07f803208dbcc94be
```

## 数据口径与验收

- 固定品种为 Binance USDⓈ-M 永续 BTCUSDT。统一 UTC，按开盘时间标识 K 线。保留交易所真实零成交行，剔除尚未收盘的时间段，禁止前值补价。唯一变化量是数据截止点。
- 以 1 分钟成交 K 线为主，另取历史资金费率和 15 分钟标记价格。来源为[币安公开档案](https://github.com/binance/binance-public-data)以及同一市场的 fapi/v1/klines、fundingRate、markPriceKlines。按接口可查的第一根开始收集。历史 ZIP 在内存校验官方 SHA-256，早期、近期及档案空档通过 REST 获取并保留响应摘要。
- 检查严格递增、时间对齐、首尾边界、缺口、OHLC 关系、数量、重复和压缩前后数值一致性。逐日与官方日 K 独立核对。标记价格与成交价、资金费结算时间分开保存，不向前补标记价格。
- 运行参数和未提交代码副本随编号存放于本地。只读使用该编号与校验值，来源变更须另起编号。

## 字段与用法

成交 K 线按 UTC 开盘时间 `open_time` 升序排列。价格 `open/high/low/close` 的单位为 USDT/BTC，`volume` 和 `taker_buy_volume` 的单位为 BTC，`quote_volume` 和 `taker_buy_quote_volume` 的单位为 USDT，`trades` 为成交笔数。时间戳精确到毫秒。只在收盘后使用该根行情，收盘时间为开盘时间加周期长度减 1 毫秒。原始数据中的保留列 ignore 不参与研究。

1 分钟文件每个 UTC 月一份，首尾月为实际可用区间。使用 [bars.py](experiments/bars.py) 解码为 Polars DataFrame。为节约空间，价格按 0.01、数量按 0.001、成交额按 0.00001 转为精确整数，先保存差分和成交额余量，再做可逆字节重排与 XZ 压缩。直接解压得到的是编码数组，读取时应使用 `read_month` 或 `iter_months`。小时与日线来自交易所独立周期接口，标记价来自 markPriceKlines，三者均为标准 Parquet。资金费率 CSV 中 `funding_time` 是实际结算时刻，`funding_rate` 是小数费率，`mark_price` 为空表示接口未提供，勿按零处理。

### 下载与复现

从项目根目录使用现有 Python 3.11 虚拟环境。下面的命令仅用于另开编号重新采集，已下载数据直接按上文读取。启动脚本会新建独立编号。默认截到启动时交易所最后一个已结束的整分钟，可用 `--until` 指定不含的 UTC 右端点。时间一致时仍需核对各源内容校验值，交易所后续修订不能覆盖原版本。

```bash
bash studies/btc_usdt/experiments/run.sh
```

每次成功下载含 `config.json`、`sources.jsonl`、`quality.json`、`code/` 和 `SHA256SUMS`。源码快照以实际编号内版本为准。迁移须备份整个编号。后续做业绩择优前应按项目要求在空间足够时另建固定输入快照，并登记已查看范围。本轮没有比较策略业绩。

## 实验记录

- 001 数据源与容量探查。初查现货后按用户确认固定为 U 本位永续。成交月包从 2020-01 起，接口首根为 2019-09-08 17:57 UTC。工作盘空间有限，采用按月无损存储，不保留第二套原始压缩包。
- 002 采样检查。分钟成交线样本的压缩与解码、标记价格精度验证通过。发现交易首日与早期标记 K 线存在空档。
- 003 复查 2019-09-08 19:00 UTC，普通与连续永续分钟接口均无该行，所在 3 分钟 K 线无成交。未构造替代行。早期聚合成交接口有时间限制。
- 004 首次全量采集。分钟与标记序列已读取，日线接口一条成交额超出分钟成交额的 5 位小数精度，按预设检查停止。未写入行情。
- 005 独立检查 2,662 根日线和 63,884 根小时线的原始精度。日线有一条成交额需要 8 位小数，小时线最多 5 位。后续按各周期原精度存储，按 8 位小数精确比较日线成交额。
- 006 下载成功。208 个 ZIP 全部通过官方 SHA-256 校验，与 004 对应档案的校验值相同。接口补回 864 根标记价格。所有分钟数据按月逐字段无损还原。数据截止点由交易所时钟确定，复跑可加 `--until 2026-12-22T13:10:00Z`。
- 007 两项离线回归测试通过，覆盖缺口、零成交、变换可逆性与 8 位小数成交额。
- 008 全部 92 个行情文件通过清单、回读和时间核验。缺口的独立来源证据保存在 `results/btc_usdt/008/gap_review.json`。
- 009 对上述周期差异涉及的 23 个日期整日重查官方分钟接口。6 天共 208 行与档案版本不同，其中 205 行涉及价格。此次只检查了差异日，不能据此推断其余日期两个来源完全相同。接口原值另存 `results/btc_usdt/009/rest_variants.parquet`，日期及字段见同目录 `review.json`。006 未改动。
- 010 复核 1、3、5 分钟标记价日包及接口。2023-11-10 03:45 的 15 根分钟标记价完整，两个来源聚合出的四个价格一致。另存 `results/btc_usdt/010/mark_15m_supplement.csv`，明确标为聚合结果，不覆盖官方序列。2020-01-19 13:15 仍缺。
