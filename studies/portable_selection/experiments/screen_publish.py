"""A-share-only workbook, study notes and reproducible supporting tables."""

import sys
import shutil
from pathlib import Path
from hashlib import sha256
from zipfile import ZipFile, ZIP_DEFLATED
from math import isclose
from openpyxl import Workbook, load_workbook
from studies.manage import digest
from .common import guard, read, seal, ID
from .cn_report import table
from .screen_review import VERIFY

PIN = "04357451cd9b679f3c9420675156ce6958bb7038234a11be603d606a0e6ecc9d"
EXTRA = {
    "016": "015ec0a9e023420dfdbed892b88102273f490f6cd3626d64063f9a09362b234f",
    "018": "a8b965f587f5a4483c181aac6cd929a0ba86ecf956e66cd420634d0544d1b0e0",
    "019": "84f5258d5ac52386d07aecac9f45f48574344fd3c4c6304d8f861cb66e300be0",
    "020": "8323fbc4816019181f5a6a7269861027f04a39f4c44a5575859d596f4cfabdb7",
    "021": "b5e61d9981e7d0a52b493e87fec497f79b294cb742c7eb6ed5f3a1d24921f740",
    "026": "10f9b9b3984560423c22d6f3bcd4bd1ea7fab2f6405ba26b39a5ee7549a930b1",
    "029": "676e3b9d4028ed3fe137688855a44463c015fcc87dcc5f84a8cb291f82ee15bd",
}
LABELS = {
    "visible": "市值可查",
    "CSI": "沪深300 原池",
    "all": "沪深合格全池",
    "outside": "300 以外",
    "cash": "仅成交额 >5亿",
    "ma": "仅均线多头",
    "floor": "均线多头和两条低点",
    "wait": "仅等待突破",
    "band": "仅 ATR 区间",
    "cashfloor": "成交额、均线、低点",
    "setup": "成交额、均线、低点、等待",
    "allgates": "旧条件去掉市值",
    "excash": "300 外 · 仅成交额",
    "exsetup": "300 外 · 无市值、无 ATR",
    "exgates": "300 外 · 旧条件去掉市值",
    "incash": "300 内 · 仅成交额",
    "inband": "300 内 · 仅 ATR 区间",
    "known": "仅须市值可查",
    "knowncash": "市值可查 · 成交额",
    "knownsetup": "市值可查 · 无市值及 ATR 门槛",
    "knowngates": "市值可查 · 旧条件去掉市值",
    "size": "仅总市值 >200亿",
    "sizecash": "市值和成交额",
    "sizesetup": "旧条件去掉 ATR",
    "sizegates": "全部旧条件",
    "exsizecash": "300 外 · 市值和成交额",
    "exsizegates": "300 外 · 全部旧条件",
    "admitcash": "放行市值未知 · 市值和成交额",
    "admitgates": "放行市值未知 · 全部旧条件",
    "admitsize": "放行市值未知 · 仅市值",
}
BASE = "label/排序前筛选/s/37 method/成交规则/s/18 "
CORE = "cagr/净年化/p/14 sharpe/夏普/f/13 mdd/最大回撤/p/15 "
MODES = {"auction": "集合竞价", "guard02": "买入限价 +2%"}


def label(data):
    for r in data:
        r["label"] = LABELS.get(r.get("arm"))
        r["method"] = MODES[r["case"]]
        if "passpair" in r:
            r["pass"] = "通过" if int(r["passpair"]) else "超出"
    return data


def book(root, storage, src):
    wb = Workbook()
    wb.remove(wb.active)
    performance = label(read(src / "performance.csv"))
    main = [r for r in performance if r["scenario"] == "base"]
    paired = label(read(src / "intervals.csv"))
    periods = label(read(src / "phases.csv"))
    for r in paired:
        r["relative"] = LABELS[r["control"]]
    for year, count, span, tab in [
        ("2018", 446, "2018-01-08", "含市值条件"),
        ("2017", 498, "2017-01-03", "逐项拆分"),
    ]:
        data = [r for r in main if r["sample"] == year]
        table(
            wb,
            tab,
            tab + "   /   " + span + " 至 2026-09-24   /   " + str(count) + " 周",
            "同日起跑，股票不足10只留空。双机制回撤均不超过30%才通过。年化及夏普均按252个交易日。候选和买入占比各自按入选时及买入时的沪深300身份统计。",
            data,
            BASE
            + CORE
            + "pass/双机制30%/s/15 exposure/平均仓位/p/14 buys/开仓笔数/i/13 indexpick/候选中300/p/16 indexbuy/买入中300/p/16 same/周均重合只数/f/16 full/选满周数/i/13 empty/无候选周数/i/15 slots/周均入选/f/14 eligible/周均合格数/f/16 ending/期末万元/f/17",
        )
    rates = read(storage / "017/filters.csv")
    terms = [
        ("amount", "20日均额 >5亿"),
        ("ma", "收盘 > MA50 > MA120"),
        ("lo20", "20日最低 > MA120"),
        ("lo10", "10日最低 > MA50"),
        ("floor", "多头和两条低点"),
        ("wait", "尚未突破此前55日高点"),
        ("atrmin", "ATR20占比 >3%"),
        ("atrmax", "ATR20占比 <7%"),
        ("band", "ATR 区间"),
        ("setup", "成交额、均线、低点、等待"),
        ("allgates", "旧条件去掉总市值"),
    ]
    cross = []
    for k, title in terms:
        vals = {r["group"]: int(r[k]) / int(r["n"]) for r in rates}
        cross.append(
            dict(
                factor=title,
                count=next(int(r[k]) for r in rates if r["group"] == "pick_CSI"),
                **vals,
            )
        )
    table(
        wb,
        "条件通过率",
        "原池入选后能留下多少    /    498 周",
        "按周与证券组合计数。原池与全池各有4,980个入选名额。通过率描述原名单和条件的交集，账户回测会先过滤再重排。",
        cross,
        "factor/筛选条件/s/33 all/全池可选/p/16 bridge/300可选/p/16 outside/300外可选/p/16 pick_CSI/原池入选/p/16 pick_all/全池入选/p/16 pick_outside/300外入选/p/16 count/原池通过名额/i/18",
        1,
    )
    split = [
        dict(r, phase="主口径" if r["scenario"] == "base" else "日期后移5日")
        for r in performance
    ]
    table(
        wb,
        "盈亏拆分",
        "按实际买入日的沪深300成分资格拆分净损益",
        "两组损益相加等于期末账户资产减初始1,000万元，含期末未平仓浮动盈亏。按累计金额展示，受仓位和资金路径影响。",
        main,
        "sample/起始年/s/13 "
        + BASE
        + "inside/成分股净损益万元/f/22 outside/成分外净损益万元/f/22 fees/累计费滑万元/f/19 large/大额成交笔数/i/17 peakday/回撤起点/s/17 lowday/回撤低点/s/17",
    )
    table(
        wb,
        "分段和年度",
        "分段观察    /    各段继承原持仓",
        "带 + 表示从该年起至共同截止日。年内回撤以年初资金作为初始值。2026年为部分年度。",
        periods,
        "sample/起始年/s/12 "
        + BASE
        + "period/期间/s/13 begin/首日/s/17 end/末日/s/17 total/期间收益/d/15 "
        + CORE,
    )
    table(
        wb,
        "增量比较",
        "两种策略相减    /    同日配对重抽",
        "同一起始年内取左侧方案减对照，60日循环分块5,000次。95%区间用于检查历史路径敏感性，未作多重比较校正。",
        paired,
        "sample/起始年/s/12 "
        + BASE
        + "relative/对照/s/38 sharpe/夏普差/f/14 sharpe_lo/下限/f/13 sharpe_hi/上限/f/13 cagr/年化差/d/14 cagr_lo/下限/d/14 cagr_hi/上限/d/14",
    )
    table(
        wb,
        "公司行动",
        "代理日期后移五个交易日的压力情景",
        "标记未确认支付日和上市日，统一延后。待核事件包括前收价与方案不完全吻合的记录。两个账本都保留。",
        split,
        "sample/起始年/s/12 "
        + BASE
        + "phase/权益口径/s/18 "
        + CORE
        + "pass/双机制30%/s/15 watch/持仓待核/i/13 gaps/仅调价次数/i/13 proxy/代理日期次数/i/16",
    )
    traced = label(read(storage / "029/traced.csv"))
    for r in traced:
        if r["arm"] == "visible":
            r["label"] = "市值可查"
    table(
        wb,
        "原池持仓归因",
        "2018 年起原池实际买入    /    突破信号日所属周的资格",
        "条件不通过含缺数据。累计损益为原仓位的事后分组，未重新分配资金。原池4,460个周名额，分组损益含期末浮盈亏。",
        traced,
        BASE
        + "passed/通过名额数/i/14 buys/原买入笔数/i/15 kept/符合笔数/i/15 passed_net/符合者净损益万元/f/23 other_net/其余净损益万元/f/22 total/合计万元/f/17",
    )
    a = label(read(storage / "025/matching.csv"))
    for r in a:
        r["grp"] = "原池所选" if r["group"] == "cap80" else "全部成分股"
        r["stage"] = {
            "any": "同周",
            "amount": "加成交额",
            "size": "加市值",
            "both": "加成交额和市值",
            "traits": "再加波动和趋势",
        }[r["match"]]
        r["cohort"] = (
            "各步能匹配的样本" if r["sample"] == "available" else "只看最严可比样本"
        )
    table(
        wb,
        "同周匹配",
        "成分股与同周可比的非成分股    /    从周初起 20 日价格涨跌",
        "市值及均额档各为相邻约1.414倍，ATR每0.5个百分点，趋势状态含均线、低点和等待条件。先对每个成分股的同档对照等权，再按股和周等权。差值未扣费。",
        a,
        "grp/成分股组/s/17 method/开盘规则/s/18 stage/同周配对条件/s/22 cohort/样本/s/23 weeks/匹配周数/i/14 n/匹配名额/i/14 coverage/覆盖率/p/14 stock/入组表现/p/14 peer/同档对照/p/14 diff/差值/d/14 lo/95%下限/d/14 hi/95%上限/d/14",
    )
    table(
        wb,
        "市值覆盖",
        "历史总市值    /    当日未复权价格与股本交叉校验",
        "来源为东方财富估值分析。仅保留收盘与本地相符且股本乘以股价可复核的记录。终止标识可能涉及代码变更。后续是否终止只用于缺失检查。",
        read(storage / "023/coverage.csv"),
        "day/依据日/s/18 all/全池合格/i/14 all_seen/市值可用/i/13 all_big/超200亿/i/14 in/成分合格/i/14 in_seen/成分可用/i/15 ended/后来终止/i/14 ended_seen/终止中有值/i/16 cash/通过均额/i/15 cash_big/通过两门槛/i/16 gates/通过其余条件/i/16 gates_big/通过全部条件/i/17",
        1,
    )
    f = root / "沪深300与旧选股条件.xlsx"
    wb.save(f)
    saved = load_workbook(f)
    assert saved.sheetnames == wb.sheetnames
    for ws in wb:
        other = saved[ws.title]
        assert (ws.max_row, ws.max_column) == (other.max_row, other.max_column)
        for row in ws.rows:
            for cell in row:
                a = cell.value
                b = other[cell.coordinate].value
                if isinstance(a, (float, int)):
                    assert isclose(a, b, rel_tol=1e-12, abs_tol=1e-12)
                else:
                    assert a == b
    print("cells checked", len(saved.sheetnames))
    return f


def publish(root, storage, dest):
    guard(root)
    assert dest == Path("/mnt/data") / ID
    for i, p in {**VERIFY, **EXTRA, "028": PIN}.items():
        assert seal(storage / i) == p, i
    wb = book(root, storage, storage / "028")
    dest = dest / root.name
    dest.mkdir(parents=True, exist_ok=False)
    include = {
        f.name: f
        for f in (
            wb,
            root / "README.md",
            root / "run.json",
            root / "tests.log",
            root / "config.json",
        )
    }
    for key in sorted(set(VERIFY) | set(EXTRA) | {"028"}):
        src = storage / key
        for f in src.iterdir():
            if f.name in (
                "run.json",
                "tests.log",
                "config.json",
                "arms.json",
                "filters.csv",
                "choices.csv",
                "claims.json",
                "coverage.csv",
                "meta.json",
                "accounts.csv",
                "caps.csv",
                "catalog.json",
                "cn_event_audit.json",
            ) or (key in ("025", "028", "029") and f.suffix == ".csv"):
                include[key + "/" + f.name] = f
            if key in ("022", "027") and f.name in ("trades.csv", "entitlements.csv"):
                include[key + "/" + f.name] = f
    src = root / "source"
    for f in [
        *src.glob("experiments/screen*.py"),
        *src.glob("validation/test_screen*.py"),
        src / "screen_plan.md",
        src / "strategies/cap.py",
        src / "experiments/cn_ledger.py",
    ]:
        include["study/" + str(f.relative_to(src))] = f
    target = dest / "沪深300选股核验.zip"
    with ZipFile(target, "x", ZIP_DEFLATED) as z:
        for k, f in include.items():
            z.write(f, k)
        z.writestr(
            "SHA256SUMS",
            "".join(f"{digest(f)}  {k}" + chr(10) for k, f in include.items()),
        )
    with ZipFile(target) as z:
        assert z.testzip() is None
        for row in z.read("SHA256SUMS").decode().splitlines():
            h, name = row.split("  ", 1)
            assert sha256(z.read(name)).hexdigest() == h
    for f in (wb, root / "README.md", storage / "028/performance.csv"):
        with (dest / f.name).open("xb") as out:
            shutil.copyfileobj(f.open("rb"), out)
        assert digest(dest / f.name) == digest(f)
    print("verified", len(include), digest(target), dest)


if __name__ == "__main__":
    publish(*map(Path, sys.argv[1:]))
