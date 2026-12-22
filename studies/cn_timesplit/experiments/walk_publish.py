"""Report for the frozen calendar and grid of cn_timesplit."""

from pathlib import Path
import sys
from shutil import copyfileobj
from zipfile import ZipFile, ZIP_DEFLATED

from .base import ROOT, ID, guard, seal, digest, read, load, dump
from .walk_book import build, title
from .run import CASES


def report(ev, weather):
    rows = read(ev / "results.csv")

    def table(stage, keys):
        out = ["|规则|年化收益|夏普|最大回撤|", "|:--|--:|--:|--:|"]
        for k in keys.split():
            rr = [r for r in rows if r["stage"] == stage and r["k"] == k]
            assert tuple(r["mode"] for r in rr) == tuple(CASES)
            cells = [
                " / ".join(format(float(r[f]), fmt) for r in rr)
                for f, fmt in (("cagr", ".2%"), ("sharpe", ".3f"), ("dd", ".2%"))
            ]
            out.append("|" + "|".join([title(k), *cells]) + "|")
        return "\n".join(out)

    ranks = [r for r in read(ev / "ranks.csv") if r["family"] == "all"]
    folds = read(ev / "folds.csv")
    assert len(folds) == len(ranks) == 11
    by_year = [
        "|次年|训练年份|三套择一|27 组择一|次年名次|排名相关|",
        "|--:|:--|:--|:--|--:|--:|",
    ]
    for f, r in zip(folds, ranks, strict=True):
        y = f["year"]
        assert (
            y == r["year"]
            and f["center"] == f["median"] == ("C" if y < "2021" else "A")
            and f["local"] == r["chosen"]
        )
        by_year.append(
            f"|{y}|{f['start'][:4]}–{f['end'][:4]}|{f['center']}|{title(f['local'])}|{r['rank']}|{float(r['rank_corr']):.3f}|"
        )
    points = read(ev / "nearby.csv")
    ok = [
        r["k"]
        for r in points
        if max(float(r[st + "_dd"]) for st in ["history", "early", "live"]) <= 0.30
    ]
    assert [sum(k.startswith(x) for k in ok) for x in "ABC"] == [0, 2, 9]
    alerts = read(weather / "conditions.csv")
    assert len(alerts) == 2608 and sum(int(a["bad"]) for a in alerts) == 1339
    return f"""# A 股海龟策略能否沿用旧参数

**保留三套原参数用于比较，暂缓扩大搜索。** 以 30% 为最大收盘回撤上限，三套固定策略中，C 是唯一在两个长历史起点、两种成交下都通过的原方案。A 的近十年夏普最高，但更早开始时回撤超过上限。每年在 A、B、C 中重选能降低本段回撤，证据只有一次实际切换。建议保留为模拟观察项。没有更改现行账户。

## 1　五年训练，次年验证

首次用 2011–2015 五个完整年份决定 2016 年，最后用 2021–2025 决定 2026 年。验证从 2016-01-04 至 2026-09-24，共 2,608 个交易日。2026 年只计到各候选名单共同截止日。所有成对数字依次为**集合竞价基础版 / 买入限价上浮 2% 版**，两种成交各使用独立的 1,000 万元账户。

{table("live", "A B C center local")}

三套择一相对 A 的年化少 2.58 / 3.18 个百分点，最大回撤减轻 7.74 / 6.38 个百分点。最差连续 252 个交易日的收益由 −24.16% / −21.51% 改善到 −16.43% / −16.09%。27 组中择一进一步减轻回撤，同时降低收益和夏普。

三套择一减去 A 的夏普差为 −0.063 / −0.096。配对 95% 同时区间分别为 [−0.406, 0.280] 和 [−0.443, 0.251]，覆盖零。按共同交易日同步循环抽取 60 日连续区块，重复 5,000 次，以 132 项比较的最大标准化偏差校正。这只能描述已生成路径的抽样不确定性，不能校正历次策略研发对历史的使用。

## 2　切换究竟发生在何时

A 在前五个训练窗口的最大回撤均高于 30%。2016–2020 进入训练窗后，A 的较低夏普为 0.873，超过 B 的 0.827 和 C 的 0.818，且双回撤达标。下一年度开始使用 A，沿用至截止日。按组内九点夏普中位数再选中心得到相同路径。这两种方法只提供一次切换的证据。

{chr(10).join(by_year)}

名次只评价训练选中的那一组。每年另开 27 组独立空仓账户，以两种成交中较低夏普排序，平分同名次。相关系数为当期训练与次年验证全部 27 组夏普的秩相关。11 次中 6 次为正，前 10 个完整年份没有一次进入前三名。上表的独立账户仅用于排名，主表始终跨年持仓。

## 3　30% 上限能否承受较长历史

下面每组固定参数都从现金开始连续运行到同一截止日。这里包括训练年份，只用于风险检查。五年滚动规则在早期还没有足够的历史，未向前填入任何规则。

### 2010-11-08 起

{table("history", "A B C B_risk_lo B_trail_lo")}

### 2010-07-05 起

{table("early", "A B C B_risk_lo B_trail_lo")}

A 的两轮最深回撤都落在 2014-05-30，主验证起点避开了这一阶段。B 只提前约四个月起跑，两个版本就都超过 30%。含中心在内，每组 9 项同时过三种起点、两种成交的数量分别为 A 组 0、B 组 2、C 组 9。B 的两个邻近值为首仓风险降至 0.60% 或移动退出收窄至 11%，属于事后看到的诊断结果，不能据此直接换参数。

A 的资金上限 28%、30%、32% 在主验证两种成交下净值逐日相同。原动态市值上限和开仓预留先约束了仓位。这三项不提供三份独立证据。C 的结果说明风险控制在这批扰动下较稳定，仍无法保证未来回撤。

## 4　环境信号能否抵挡下跌

开盘前取上一个交易日已知的数据。沪深300低于 200 日均线、当时可算的成分股中不足一半站上各自 50 日均线、20 日波动高于此前 252 个读数的中位数，各计一项。历史成分每日最少有 276 只有效。至少两项触发共 1,339 日，只调整新单风险和资金上限。已有持仓按原退出条件运行。单项行则只按该项信号减半。

{table("live", "A A__bad A__trend A__breadth A__vol A__half A__pause center center__bad")}

对不调整的 A 观察此后 20 日，竞价版发生亏损的比例由 37.30% 升至 44.89%，亏超 5% 的比例却从 4.26% 降至 2.20%。限价版对应为 35.96% 至 42.69%、4.26% 至 2.35%。这些重叠窗口适合描述信号，不能当作独立预测样本。预警没有集中识别大额损失，减半后的 A 回撤也没有改善。

## 5　训练长度、交易成本和起点

### 三种长度统一在 2018 年初开账

{table("length", "A W3 W5 W7")}

五年规则的两种夏普仅比固定 A 高约 0.01。三年和七年都未提高。五年在 2016 年初和 2020 年初开账都落后于 A，无法断言它是最佳训练长度。

### 2016 年初开账，佣金、最低佣金和滑点翻倍

{table("cost", "A B C center local")}

### 2020 年初重新空仓开账

{table("restart", "A B C center local")}

另从 2017-01-03 收盘到 2026-09-24 对齐中证500 ETF（510500）含息复投。ETF 年化 3.69%、夏普 0.275、最大回撤 39.48%。同期三套择一年化 16.25% / 16.67%，夏普 1.198 / 1.201，最大回撤 17.41% / 16.84%。ETF 未扣交易费，策略沿用持仓。两者风险暴露不同。

## 6　如何复核

三套都是单仓突破，沿用沪深300历史名单和原排名规则。突破前 55 日高点后下一交易日参与开盘竞价。N 为此前 20 日 ATR。周选数量、首仓资金上限、首仓风险、初始止损和移动退出如下。

|方案|周选|资金|风险|止损|移动退出|
|:--|--:|--:|--:|--:|--:|
|A · 30A-26-VH_n8|8|30%|1.00%|2N|12%|
|B · step_n8_NT12|8|18%|0.75%|2N|12%|
|C · split_ref_10_N001|10|12%|0.35%|3N|10%|

A 保留 26% 动态市值中枢和 10% 组合风险预算。每组另测一次只改变一项的八个参数，风险乘 0.8 或 1.2，首仓上限加减 2 个百分点，初始止损加减 0.25N，移动退出加减 1 个百分点。训练期每窗重置本金。两种成交最大回撤均不超过 30% 才可入选，再取较低夏普最高者，依次按较低年化、更浅回撤和编号破同分。分组中位数规则另要求中心和至少五个设置达标。年度换规则时撤销待买单，旧仓保留原止损和移动退出条件，已发卖单继续，组合预算按当年规则执行。

基础版和限价版均盘前定量，符合条件时按开盘价模拟，限价版另设前收参考价上浮 2% 的买入限价。开盘涨停不买、跌停不卖。按每日收盘净值计算回撤，含初始现金。年化与夏普每年按 252 天，夏普使用日收益样本标准差、无风险利率为零。费用和滑点计入净值。日线无法重建真实竞价排队、深度及盘中最大损失，早期历史成分日期、权益处理与税费存在近似。

本批是旧策略的滚动复核。候选本身曾参考后段行情，选择偏差仍存在。若要继续模拟，可以保留 A 作收益对照，C 作回撤对照，另记三套择一的决策。按现有记录，2026 年滚动选择仍为 A，只有以后发生分歧时才会提供新的切换证据。用冻结规则积累新数据，比在这段历史上继续扩大搜索更有判断价值。

工作簿提供训练、验证、回撤、逐年剔除与月末净值。核验包内 {ev.name} 为汇总表，原始行情未打包。前一批固定切分结果用于复核，六条原账户路径均逐日匹配。
"""


def run(root, ref, ev, train, weather, duration):
    guard(root, ref)
    pins = load(ev / "pins.json")
    for k, h in pins.items():
        assert seal(ROOT / k) == h
    for f in [train, weather, duration]:
        assert f == ROOT / f.name and f.name in pins
    assert ev == ROOT / ev.name
    pins[ev.name] = seal(ev)
    dump(root / "pins.json", pins)
    note = root / "walk_forward.md"
    with note.open("x", encoding="utf-8") as f:
        f.write(report(ev, weather))
    excel = root / "walk_forward.xlsx"
    build(excel, ev, train, weather, duration)
    bundle = root / "audit.zip"
    with ZipFile(bundle, "x", ZIP_DEFLATED, compresslevel=3) as z:
        for key in [*pins, root.name]:
            for f in sorted((ROOT / key).rglob("*")):
                if (
                    not f.is_file()
                    or "tmp" in f.relative_to(ROOT).parts
                    or f in (bundle, root / "main.log", weather / "index.json")
                ):
                    continue
                if f.suffix in (
                    ".json",
                    ".npz",
                    ".csv",
                    ".log",
                    ".py",
                    ".md",
                    ".gz",
                    ".sha256",
                    ".xlsx",
                ):
                    z.write(f, f.relative_to(ROOT))
        for f in [*sorted(ref.glob("*/source.json")), *sorted(ref.rglob("*.py"))]:
            z.write(f, f.relative_to(ROOT))
    with ZipFile(bundle) as z:
        assert z.testzip() is None and len(z.namelist()) == len(set(z.namelist()))
    files = [note, excel, bundle]
    manifest = root / "checksums.json"
    dump(
        manifest,
        {f.name: dict(bytes=f.stat().st_size, sha256=digest(f)) for f in files},
    )
    dest = Path("/mnt/data") / ID / root.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.mkdir()
    for f in [*files, manifest]:
        with (dest / f.name).open("xb") as out, f.open("rb") as src:
            copyfileobj(src, out)
        assert digest(dest / f.name) == digest(f)
    print(dest, load(manifest))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
