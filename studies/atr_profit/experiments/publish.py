"""Table extracts, a workbook and a portable evidence bundle from immutable runs."""

from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import sys
from shutil import copyfileobj
import numpy as np
import openpyxl
from .common import guard, seal, read, load, dump, digest, ROOT, ID
from .sheet import build, STRATEGIES

PINS = {
    "001": "6f5c617ef106178fe290eed4f303df0ffcbc2d0911123f9f047313bba57fb91a",
    "002": "a07569978c76c1002e26586991c4020e5c89bfeef49c3475deb122d8dcf81fd5",
    "003": "aa1927532583ea44843d6ab6c69dbd002b4f93a98d675dc21cdfee288cc3bff2",
    "004": "a84b5537c341e99e300e08ed6f95f76491d796f56b520f048200926a1aa39c4a",
    "005": "54e942c7d0ab12a7e91c931029971d37f34eb987cced93106c4666b672f3b8a1",
    "006": "90bf566577859acf4b80db39269e8530086d128282a22b888f3ebbebd59499ae",
}
PRE = ("plain", "raw", "both", "lock", "layer")


def table(run, account="main", stop=2, variants=PRE):
    data = {r["tag"]: r for r in read(ROOT / run / "accounts.csv")}
    lines = [
        "| 规则 | 基础版年化 | 夏普 | 回撤 | 上浮 2% 版年化 | 夏普 | 回撤 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for k in variants:
        line = [STRATEGIES[k]]
        for m in ("auction", "guard02"):
            a = data[f"{account}_{stop}_{k}_{m}"]
            line.extend(
                [
                    f"{float(a['cagr']):.2%}",
                    f"{float(a['sharpe']):.3f}",
                    f"{float(a['dd']):.2%}",
                ]
            )
        lines.append("| " + " | ".join(line) + " |")
    return "\n".join(lines)


def report():
    return f"""# 浮盈达到 2 ATR 后，值得再加半仓吗？

沪深 A 股 · 2017-01-03 至 2026-12-21 · 2,420 个交易日 · atr_profit

**保留现有模拟盘。** 值得单独跟踪的是顺势加仓能否让大行情贡献更多收益。文章提出的“本金不承担风险”在我们的成交方式下不成立。把止损抬到加仓价下方半个 ATR 确实减少了很多整笔亏损，但只抬止损的对照在主账户两种成交方式下都取得了更高的净年化、夏普和更浅的回撤。

## 先算清楚 500 元的含义

把入场价格记作 P，固定的 20 日 ATR 记作 N。假设完全按示例建仓，底仓每波动 1N 变动 500 元，价格到 P + 2N 时浮盈 1,000 元。此时在同价买入底仓股数的一半，以后价格每变动 1N，整笔盈亏会变动 **750 元**。以下均暂忽略费用、跳空与整手约束。

| 全部股票的假设卖价 | 整笔盈亏 | 说明 |
|---|---:|---|
| P − 2N | −2,000 元 | 沿用现行首仓止损且移动线尚未抬高 |
| P − N | −1,250 元 | 假定文章的首仓止损为 1N |
| P | −500 元 | 即使底仓回到成本，加仓仍亏 |
| P + ⅔N | 0 元 | 两次买入后的加权成本 |
| P + 1.5N | +625 元 | 全仓能在加仓价下方 0.5N 按线卖完 |

如果只给新增的半仓设 0.5N 止损，新增部分按线退出时亏 125 元，底仓仍然承担后面的价格变化。两手底仓每 N 恰好变动 500 元还取决于每手股数和该股的 N。不能把两手套用在所有股票上。

现行 2N 止损、风险上限 1%，折算每 N 也是 0.5%。文章没有说明首仓止损，也没有明确 0.5N 是风险额度还是止损距离。因此分别保留现行 2N 和补设 1N，比较加半仓沿用原止损、抬高全仓止损、只收紧新增仓位，另设同等条件下只抬止损的对照。触发后均只尝试一次。

## 预先登记的比较

表中均为扣费后表现。基础版以涨停价作为买入申报上限，上浮 2% 版把上限进一步限制到参考价的 102% 向下取分。两版都以开盘价判断成交和入账。回撤取收盘净值从前高下跌的最大幅度，正数越小越好。

### 按文章的 10 万元起步，现行 2N 首仓

{table("003", "small")}

上浮 2% 版沿用原线加仓，46 次成交，45 笔已结束，其中 19 笔整笔亏损。平均只加到底仓的 14.41%，正好加一半的仅 2 次。只抬止损在两种成交下都有较浅回撤，但也会牺牲部分年化。把加仓和抬全仓止损一起做，两种成交方式下的夏普变化方向相反。

### 按现行 1,000 万元起步，现行 2N 首仓

{table("002")}

- **不收紧止损。** 上浮 2% 版出现 137 次合格机会。48 次无充足现金，3 次受市值上限约束，3 次不足一手，1 次受风险预算约束。82 次提交委托，3 次超出限价，79 次成交。加仓量平均为底仓的 15.18%，中位数 4.76%，按整手达到目标 17 次，其中精确达到 50% 的 11 次。按同一个加仓开盘价计算，到各层当时有效止损的金额风险 79 次全部增加。
- **浮盈仍可能转亏。** 沿用原线的 75 笔已平仓交易中，28 笔整笔亏损，24 笔新增部分亏损。基础版相应为 82 笔中的 29 笔和 34 笔。上浮 2% 版加仓层净损益占加仓前权益的均值为 10.11 基点，中位数仅 0.30 基点，去掉最好的三笔后均值为 2.13 基点。这只描述盈亏集中度，不能当作删去三笔后的组合回测。
- **加仓后把全仓止损抬至加仓价下方 0.5N。** 上浮 2% 版 97 笔已平仓交易中，只有 4 笔整笔亏损，但新增部分有 73 笔亏损。基础版为 111 笔中整笔亏损 5 笔、新增部分亏损 94 笔。对照“只抬全仓止损”可见，回撤下降主要和退出方式有关。两组资金路径改变后持仓会分化，不能逐笔一一相减。

### 补设 1N 初始止损，保持每 N 的目标仓位，1,000 万元

{table("002", stop=1)}

即使不加仓，1N 首仓的夏普已低于现行 2N。10 万元上浮 2% 版在 1N 下，不加仓年化 10.88%、夏普 0.822，同时加仓和抬全仓止损后降到 7.23%、0.605。整套替换没有依据。

## 对改善幅度有多大把握

现行 2N、1,000 万元，沿用原止损加仓相对不加仓的夏普差如下。区间用 60 个交易日的循环分块同时重抽 5,000 次，通过 20 项预登记比较的最大标准化偏差校准。

| 成交方式 | 全期 | 2017–2021 | 2022 年起连续持有 | 同时 95% 区间 |
|---|---:|---:|---:|---:|
| 基础版 | +0.042 | +0.095 | −0.013 | [−0.066, +0.150] |
| 上浮 2% 版 | +0.077 | +0.068 | +0.082 | [−0.055, +0.208] |

20 项同时区间均含零。上浮 2% 版单项区间为 [+0.0007, +0.1704]，多重比较后不能判定稳定提升。历史选股和原策略研发也曾使用这段数据，区间未校正早期选模，分期和重启都不能代替未来验证。

单边滑点从万五提高到千一，原线加仓相对不加仓的夏普仍有改善。首仓资金与风险均降到三分之二后，上浮 2% 版平均能加到 30.84%，夏普 1.279，仍低于现行不加仓的 1.287。2022 年空仓重起与原账户连续持有的结果也有差异。放宽加仓资格、成本、预留资金和空仓重开四项分别见工作簿。

## 事后诊断，单独看待

### 已赚利润能否覆盖加仓风险

{table("004", variants=("plain", "covered", "cost"))}

沿用 2N 首仓，1,000 万元起步。“原线覆盖才加仓”用盘前买单上限预估成本，只有假设立刻按原保护线卖完、计入费用后仍不亏，才买入满足要求的最大合法股数。基础版仅成交 4 次，上浮 2% 版仅 6 次，各有 1 次整笔净亏。10 万元账户两版各只有 1 次成交。样本太小，无法用这个比例估计将来的亏损概率。

“加仓抬至成本线”把保护线至少抬至整笔扣费后收支平衡价。主账户上浮 2% 版回撤较浅，但已平仓 86 笔中仍有 33 笔亏损。10 万元两版的年化都低于各自基准。该想法来自看完主结果后的追加诊断，不作为选用依据。

**两笔能核清的反例**，均取主账户上浮 2% 版，金额已扣交易成本。

| 股票 | 加仓情形 | 假定按加仓时的线卖出 | 触发日收盘 | 次日开盘卖出 | 实际模拟净损益 |
|---|---|---:|---:|---:|---:|
| 600886 | 2019-04-16，原线覆盖后加 5,700 股 | 8.0432 元，赚 991 元 | 05-06，7.86 元 | 05-07，7.83 元 | −8,414 元 |
| 601288 | 2017-06-02，加 30,800 股并抬全仓止损 | 3.559 元，赚 2,613 元 | 06-05，3.46 元 | 06-06，3.45 元 | −7,449 元 |

止损线可以用小数计算。收盘确认时价格可能已经跌穿保护线，下一交易日的开盘价还会继续改变结果。上表中的理论价格仅用于测算，不能视作已成交价格。两个案例都来自历史回放，非真实交易。

### 如果不接受缩量，必须按整手目标申报

先按 50% 向下取到合法手数，余额、单股上限或风险额度不够就放弃。仍由次日开盘判断成交。主账户与 10 万元账户分别如下，首仓均为 2N。

**1,000 万元**

{table("006", variants=("plain", "raw", "both", "lock"))}

**10 万元**

{table("006", "small", variants=("plain", "raw", "both", "lock"))}

上浮 2% 版沿用原线时，主账户成交 24 次，实际平均加仓比例 48.36%，23 笔已平仓中有 10 笔整笔亏损。10 万元账户只有 6 次，平均比例 41.30%，4 笔整笔亏损。10 万元两版夏普都低于相应的不加仓对照。允许缩量与足额申报会改变后续资金和持仓路径，不能直接在同一批成交中筛选整手交易估算结果。

## 回放口径与查证

- 固定原策略 30A-26-VH_n8，按历史当期沪深 300 成分每周选 8 只。收盘突破此前 55 根有效日线高点后次开尝试。N 取信号日前 20 根有效日线真实波幅的均值，持有期间冻结并按公司行动换算。保留 12% 移动退出、单股动态市值上限 23% 至 29%、首仓留 2 个百分点及组合 10% 风险预算。是否符合 30% 回撤限制的判断以历史收盘净值为准，不保证将来或盘中回撤。
- 首次满足条件且收盘价不低于底仓成交价加 2N，原仓仍有资格且无待退或减仓时，次开尝试一次。先给原策略首仓预留资金，剩余现金、手数、风险和市值上限共同约束追加量。禁止提前动用卖出款或按开盘价倒推股数。原线加仓沿用当时的有效保护线，此后移动退出照常生效。减仓优先扣新增股数，费用按股数分配。
- 模拟开盘涨停不买、跌停不卖，考虑 T+1、整手、交易费用和单边万五滑点。日线无法检验真实竞价排队、可成交深度或盘中补单。以上为研究假设，交易制度另见[上交所交易规则](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml)与[深交所交易规则](https://www.szse.cn/lawrules/rule/trade/current/t20260424_620190.html)。
- 采用 252 个交易日折年，夏普以日收益算术均值除以样本标准差再乘 √252，无风险率取零。期末未平仓持股按收盘计入净值，整笔亏损和新增层损益只看已平仓交易。不同资金均从首日开始复利，10 万账户的 500 元是初始每 N 目标。
- 001 复现 511 周名单与双版本各 2,420 日净值，截至 2026-09-24 的历史委托 869 和 873 条摘要一致。002 主比较，003 五类敏感性检验，004 利润覆盖与成本线，005 对前三批 152 条账户路径重算绩效并核对 126,006 条成交记录的开盘价、数量金额及费用，006 足额申报。重复对照不构成独立样本。各批实际持仓与资金均另行核账。
- 核验包内的 accounts.csv、probes.csv、nav.npz、books 和 paired.csv 分别保存账户、触发记录、日净值、委托与交易、配对区间。完整重跑需要原项目和六个私有快照及固定 PIT 数据，包中未复制原始行情。

**下一步建议**　若开展前向比较，只固定一个对照，保留原 2N 首仓和止损，在 +2N 处允许受限缩量加仓一次。逐笔记下可用现金、加仓股数、未成交原因和离场价格，分开看加仓层与整笔净损益。现有模拟盘保持原样。
"""


def run(root, ref, data):
    guard(root, ref, data)
    for k, v in PINS.items():
        assert seal(ROOT / k) == v
    dump(root / "pins.json", PINS)
    for run_id, n in zip(("002", "003", "004", "006"), (20, 100, 32, 40), strict=True):
        rows = read(ROOT / run_id / "accounts.csv")
        assert len(rows) == n
        with np.load(ROOT / run_id / "nav.npz") as nav:
            for r in rows:
                assert float(r["dd"]) <= 0.3 and float(r["max_error"]) < 1e-5
                t = load(ROOT / run_id / "days.json").index(r["start"])
                w = nav[r["tag"]][t:]
                ret = w[1:] / w[:-1] - 1
                assert (
                    abs(
                        ret.mean() / ret.std(ddof=1) * np.sqrt(252) - float(r["sharpe"])
                    )
                    < 1e-10
                )
                assert (
                    abs(np.expm1(np.log1p(ret).mean() * 252) - float(r["cagr"])) < 1e-10
                )
                assert (
                    abs(1 - np.min(w / np.maximum.accumulate(w)) - float(r["dd"]))
                    < 1e-10
                )
    assert all(
        float(x["sim_lo"]) <= 0 <= float(x["sim_hi"])
        for x in read(ROOT / "002/paired.csv")
    )
    book = root / "ATR_profit.xlsx"
    textfile = root / "ATR_profit.md"
    pack = root / "ATR_audit.zip"
    build(book, ROOT)
    wb = openpyxl.load_workbook(book, read_only=True, data_only=True)
    counts = [ws.max_row for ws in wb.worksheets]
    assert counts[:7] == [26, 26, 86, 38, 46, 26, 10], counts
    assert len(counts) == 8
    assert abs(wb.worksheets[0]["F8"].value - 1.36330076) < 1e-6
    assert abs(wb.worksheets[6]["M10"].value + 8413.603) < 1e-5
    wb.close()
    content = report()
    with textfile.open("x", encoding="utf8") as f:
        f.write(content)
    assert (
        "21.70%" in content and "18.33%" in content and content.count("| 规则 |") == 6
    )
    with ZipFile(pack, "x", compression=ZIP_DEFLATED, compresslevel=5) as z:
        for k in PINS:
            for f in sorted((ROOT / k).rglob("*")):
                if f.is_file() and "tmp" not in f.relative_to(ROOT).parts:
                    z.write(f, str(f.relative_to(ROOT)))
        for f in sorted((root / "source").rglob("*")):
            if f.is_file():
                z.write(f, str(f.relative_to(root)))
        for f in (
            textfile,
            book,
            root / "pins.json",
            root / "run.json",
            root / "config.json",
            root / "tests.log",
        ):
            z.write(f, f.name)
    with ZipFile(pack) as z:
        assert z.testzip() is None and len(z.namelist()) == len(set(z.namelist()))
        for k, v in PINS.items():
            assert seal(ROOT / k) == v
    artifacts = [textfile, book, pack]
    receipts = root / "sha256.json"
    dump(receipts, {f.name: digest(f) for f in artifacts})
    destination = Path("/mnt/data") / ID / root.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.mkdir()
    for f in [*artifacts, receipts]:
        with f.open("rb") as source, (destination / f.name).open("xb") as dest:
            copyfileobj(source, dest)
        assert digest(destination / f.name) == digest(f)
    print(destination, counts, load(receipts))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
