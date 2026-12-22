"""Publish the Chinese decision workbook, pool builder and traceable experiments."""

import sys
import shutil
from zipfile import ZipFile, ZIP_DEFLATED
from pathlib import Path
from math import isclose
from hashlib import sha256
from openpyxl import Workbook, load_workbook
from openpyxl.chart import LineChart, Reference
from studies.manage import digest
from .common import guard, read, write, seal, ID, dump
from .cn_report import table, MODE

CHECK = {
    "032": "93481446b2a63b2f020c627d0288318c5b46cbd379cb5587bffb7f0627c521ad",
    "033": "d18fa9ad9b62c86c2e2fe04a5505977fa68fa13a90fbcb34d76e5f897bf920a5",
    "034": "883d44abd3e6ad6a14b1cee92bf83bec732650d88a520e9457503e5f19da563e",
    "035": "eb08aa81145fb8f7452ae44d1f44a7d3147a446d3fc10a51f428c4e761f0e3c7",
    "037": "809acfb1df7ba3530d389b70eb496cf9c5edc1bdb94fbfbaa29022afc34a1a38",
    "036": "9cac6f6755f900e204b7867cbe3aa714d8ebf3d00bcd5f664417bace8b49d8ad",
    "038": "59c9a9632511fdd390afc088f9d5cd797c875cf6b910102f64e4057017385f0a",
    "039": "9863ed92b1cb6df406b834b4babed018453512de23b77640ccb3fba09348b977",
    "040": "51eff4397b56b66a0c94be398fe95b9a8603dcd7edea3d6977ea3eb3b53f85ab",
    "041": "9f1b3bf6a60e23aa0caec773c27cd6a303a7ef1cf648269514761b4254610490",
    "042": "6bc9acaccc557331d1eaf1d43501abb7c45bdf9ab919ca931cf20ff52a2355fc",
    "043": "5f3f6fc7017f7a5ce3ebb1875dbf4fca428a04e877a395c73cae90452327d098",
    "044": "02b2109ff665bceb69428576136faf687c7855d3779358685969dbdc670a52d0",
    "045": "f9ccea33e89d40f5d1ffd6709ef9effcee09dcf41b443c9bbd9090c759d404a5",
    "046": "3e2f78c4268c1139cf869a04ed6f8c1c65247421241f24e698ff5d1d86d6b71d",
    "047": "e705ccefce7cd24a18971fb959c80c4c36532a9de15bc3f912db801d0f57ba38",
    "048": "3795e2ef63ccb1ca7a8e854ba85d6f891ec699e26410ac92c60c0654499a8fcd",
}
LABELS = {
    "CSI": "原策略 · 沪深300",
    "bridge": "当期成分股 · 宽表",
    "F300": "自主300 · 半年调池",
    "all": "沪深A股全部合格股",
    "external": "仅成分外股票",
    "in_pool": "自主池与成分交集重排",
    "in_pick": "自主选十只后仅留成分",
    "out_pick": "自主选十只后仅留成分外",
    "refill": "剔除成分再补至300",
    "nonmember": "自主池仅留成分外重排",
    **{
        "F" + str(k): "自主池取 " + str(k) + " 只"
        for k in (200, 250, 350, 500, 800, 1000)
    },
    "weekly": "自主300 · 每周",
    "monthly": "自主300 · 每月",
    "quarter": "自主300 · 每季",
    "offset": "自主300 · 改4月和10月",
    "buffer": "自主300 · 留任缓冲",
    "no_liq": "仅流通规模前300",
    "amount": "仅成交额前300",
    "liq60": "成交额窗口60日",
    "liq120": "成交额窗口120日",
    "float60": "流通市值窗口60日",
    "float_now": "依据日流通市值",
    "total": "近一年周均总市值",
    "total_now": "依据日总市值",
    "observed": "自主池限可查总市值",
    "lag4": "建池信息滞后四周",
    "post_all": "全池选十只后仅留成分",
    "post_csi": "成分选十只后仅留自主池",
    "market_C": "全池打分 · 限成分",
    "market_F": "全池打分 · 限自主池",
    "market_I": "全池打分 · 限交集",
    "csi_I": "成分打分 · 限交集",
    "float_I": "自主池打分 · 限交集",
}
BASE = "pool/股票池或步骤/s/32 method/成交/s/19 "
METRIC = "cagr/净年化/p/13 sharpe/夏普/f/12 mdd/最大回撤/p/14 "


def label(row):
    return dict(
        row,
        pool=LABELS[row["arm"].removeprefix("L_")],
        method=MODE[row["case"]],
        **{"pass": "通过" if row.get("passpair") == "1" else "超出"},
    )


def publish(root, storage, base):
    guard(root)
    for id, pin in CHECK.items():
        assert seal(storage / id) == pin, id
    book = Workbook()
    book.remove(book.active)
    audit = {}

    def add(name, title, note, rows, spec, n=2):
        assert rows
        audit[name] = (rows, spec)
        return table(book, name, title, note, rows, spec, n)

    main = [label(q) for q in read(storage / "039/report.csv")]
    headline = [
        "CSI",
        "F300",
        "all",
        "F250",
        "F350",
        "F500",
        "amount",
        "no_liq",
        "total",
        "in_pool",
        "refill",
    ]
    focus = [x for arm in headline for x in main if x["arm"] == arm]
    details = "pass/两种回撤均≤30%/s/17 buys/买入笔数/i/12 exposure/日均仓位/p/13 overlap/周均重合/f/14 bought_in/买入中成分股/p/16 late/2022起夏普/f/15 recent/2025起夏普/f/15"
    add(
        "核心比较",
        "全沪深 A 股建池   |   2019-01-02 至 2026-09-24",
        "主方案只按长期成交额和估算流通市值建池。周均重合为与原策略共用的候选数。最大回撤按每日收盘净值。",
        focus,
        BASE + METRIC + details,
    )
    for run, title in [("044", "2019"), ("048", "2017")]:
        comp = [label(x) for x in read(storage / run / "comparison.csv")]
        order = [
            "all",
            "market_C",
            "bridge",
            "market_F",
            "F300",
            "post_all",
            "in_pick",
            "in_pool",
            "market_I",
            "csi_I",
            "float_I",
            "post_csi",
            "CSI",
        ]
        comp = [x for a in order for x in comp if x["arm"] == a]
        add(
            "作用拆解" + title,
            title + " 年空仓起步   |   可买范围与评分范围分开",
            "全池打分后，先限制范围再取前30做相关性筛选。选十只后才删除的组不补位。交集为自主池与当期成分共同的合格股票。",
            comp,
            BASE
            + METRIC
            + "size/评分后可选数/f/16 slots/周均名额/f/14 overlap/周均重合/f/14 exposure/日均仓位/p/14 buys/买入笔数/i/14 late/2022起夏普/f/16 delay_mdd/延迟回撤/p/13 gaps/持仓缺口/i/14",
        )
    contrasts = []
    for r, y in [("044", "2019"), ("048", "2017")]:
        for x in read(storage / r / "effects.csv"):
            contrasts.append(dict(label(x), year=y, against=LABELS[x["peer"]]))
    add(
        "配对差值",
        "分解步骤的效果   |   第一组减去第二组",
        "同日配对，每段60个交易日，循环抽样5000次。95%为分位数区间。各项区间未经多重检验校正。",
        contrasts,
        "year/起点/s/10 pool/第一组/s/30 against/第二组/s/30 method/成交/s/19 sharpe/夏普差/f/12 sharpe_lo/下界/f/12 sharpe_hi/上界/f/12 cagr/年化差/d/13 cagr_lo/下界/d/13 cagr_hi/上界/d/13",
        3,
    )
    for islong, title in [(False, "2019"), (True, "2017")]:
        runs = [x for x in main if x["arm"].startswith("L_") == islong]
        add(
            "全表" + title,
            title + " 年起   |   所有预设方案与对照",
            "限价版仅在允许价格内成交。年化与夏普按252日。2022起及2025起延续原持仓。少量名额组须结合仓位阅读。",
            runs,
            BASE
            + METRIC
            + details
            + " total/净总收益/p/14 vol/年化波动/p/13 peakday/前高日/s/15 lowday/谷底日/s/15 arm/记录名/s/17",
        )
    for x in main:
        x["year"] = "2017" if x["arm"].startswith("L_") else "2019"
    add(
        "滚动与压力",
        "回撤敏感性   |   同一路径滚动与删年",
        "按月末及最后一天回看756个交易日。删年只移除该年日收益后重新复利。延迟对代理权益日后移5个交易日。",
        main,
        "year/起点/s/10 "
        + BASE
        + "windows/滚动期数/i/11 roll_pass/窗口达标率/p/14 roll_min_sharpe/最低滚动夏普/f/16 roll_max_mdd/最深滚动回撤/p/16 drop_min_sharpe/删年最低夏普/f/16 drop_max_mdd/删年最深回撤/p/16 delay_sharpe/延迟夏普/f/13 delay_mdd/延迟回撤/p/13",
    )
    add(
        "成分占比",
        "周初入选与实际买入   |   口径分列",
        "成分身份分别以周首和买入日为准。累计贡献含期末持仓。单位为万元。",
        main,
        "year/起点/s/10 "
        + BASE
        + "mean_n/周均可选数/f/16 mean_members/其中成分数/f/15 slots/周均名额/f/14 overlap/周均重合/f/14 candidate_in/候选中成分/p/14 buys/买入笔数/i/13 bought_in/买入中成分/p/15 net_in/成分净贡献/f/16 net_out/成分外净贡献/f/16",
    )
    for path, kind in [
        ("043/restart_summary", "起点摘要"),
        ("038/restarts", "起点明细"),
    ]:
        rows = [
            dict(label(x), span="至样本末" if x["period"] == "all" else "前三个自然年")
            for x in read(storage / (path + ".csv"))
        ]
        spec = (
            "count/起点数/i/11 passnum/回撤达标数/i/14 worst/最大回撤/p/15 year/夏普最低起点/i/16 low/最低夏普/f/13 median/中位夏普/f/13 high/最高夏普/f/13"
            if kind == "起点摘要"
            else "start/开始/s/16 end/结束/s/16 " + METRIC + "total/总收益/p/13"
        )
        add(
            kind,
            "每年首周重开账户   |   " + kind,
            "每次以1000万元空仓开始，沿用当时可得名单。2017至2025年起共9组，其中7组有完整三个自然年。不同起点的区间会重叠。",
            rows,
            BASE + "span/观察区间/s/19 " + spec,
        )
    diff = [
        dict(
            label(x),
            peername=LABELS[x["peer"]],
            kind={"eligibility": "对方池中不可选", "rank": "对方池中未选中"}[
                x["reason"]
            ],
        )
        for x in read(storage / "043/differences.csv")
    ]
    add(
        "独有名额",
        "不同周名单是怎样产生的   |   2019 年起",
        "逐周统计股票与周的组合。同一名额数在两种成交下重复展示，买入按信号日追溯。两种成交不可相加。",
        diff,
        BASE
        + "peername/对照池/s/29 kind/原因/s/22 slots/独有周名额/i/16 count/买入笔数/i/15 net/净贡献（万元）/f/18",
    )
    split = [
        dict(
            label(x),
            target_name=LABELS[x["target"]],
            kind={
                "both": "同股同信号均买入",
                "shared": "同周均入选仅该方买",
                "unique": "仅该方当周入选",
                "total": "该账户总计",
            }[x["bucket"]],
        )
        for x in read(storage / "039/split.csv")
    ]
    add(
        "成交归因",
        "相同信号与独有成交   |   2019 年起",
        "每个对照分别和沪深300配对。净贡献单位为万元。总计行已包含以上三类，跨组不能求和。",
        split,
        "target_name/对照对象/s/29 "
        + BASE
        + "kind/成交分类/s/26 buys/笔数/i/10 net/合计净贡献/f/15 inside_buys/成分笔数/i/12 inside_net/成分净贡献/f/15 outside_buys/成分外笔数/i/14 outside_net/成分外净贡献/f/16",
    )
    add(
        "调池记录",
        "20 次独立复算   |   从日行情到半年名单",
        "用生效周之前250个交易日，至少200日可估算流通市值。剔除长期成交额靠后的一半，从剩余股票按规模取300只。",
        read(storage / "043/roll.csv"),
        "week/生效日/s/16 asof/依据日/s/16 start/窗口起点/s/16 eligible/基础资格/i/13 valid/满足历史要求/i/17 liquid/成交额筛后/i/16 count/入池/i/12 retained/留任/i/12 changed/新进入/i/12 match/复算匹配/i/14",
    )
    weekly = [x for x in read(storage / "034/choices.csv") if x["universe"] == "L_F300"]
    add(
        "周名单",
        "自主池内每周十只   |   历史研究记录",
        "代码按原选择顺序展示。名单仅提供触发交易的资格，账户须另行满足突破、资金与交易条件。",
        weekly,
        "week/生效日/s/16 asof/依据日/s/16 size/合格数/i/10 overlap/重合数/i/11 inside/成分数/i/11 selected/入选代码/s/147",
    )
    annual = [
        label(r)
        for r in read(storage / "039/main/universe_periods.csv")
        if r["scenario"] == "base"
        and r["period"].isdigit()
        and r["arm"] in ("F300", "all", "CSI", "F250", "F350", "quarter", "in_pool")
    ]
    add(
        "年度",
        "逐年回报   |   从 2019 年账户截取",
        "保留跨年持仓，2026年仅至9月24日。自然年度比较请看区间回报列。",
        annual,
        BASE
        + "period/年份/s/10 days/交易日/i/11 total/区间回报/p/14 sharpe/夏普/f/12 mdd/年内回撤/p/14 vol/年化波动/p/13",
    )
    monthly = {}
    for x in read(storage / "039/daily.csv"):
        monthly[x["day"][:7]] = x
    for m in MODE:
        monthly_rows = [
            dict(day=v["day"], **{a: v[a + "__" + m] for a in ["CSI", "F300", "all"]})
            for v in monthly.values()
        ]
        ws = add(
            ("竞价" if m == "auction" else "限价") + "净值",
            MODE[m] + "   |   2019 年起的月末净值",
            "起点为 1，最大回撤请查看每日口径。",
            monthly_rows,
            "day/月末/s/16 CSI/沪深300/f/17 F300/自主300/f/17 all/全池/f/17",
            1,
        )
        chart = LineChart()
        chart.title = MODE[m] + " · 月末净值"
        chart.height = 12
        chart.width = 22
        chart.legend.position = "b"
        chart.add_data(
            Reference(ws, min_col=2, max_col=4, min_row=4, max_row=ws.max_row),
            titles_from_data=True,
        )
        chart.set_categories(Reference(ws, min_col=1, min_row=5, max_row=ws.max_row))
        chart.x_axis.tickLblSkip = 12
        for line, color in zip(
            chart.series, ["22689B", "0A9078", "C46A34"], strict=True
        ):
            line.graphicalProperties.line.solidFill = color
        ws.add_chart(chart, "F5")
    wb = root / "A股建池与沪深300的作用.xlsx"
    book.save(wb)
    second = load_workbook(wb)
    assert second.sheetnames == list(audit)
    for name, (rows, spec) in audit.items():
        ws = second[name]
        assert ws.max_row == len(rows) + 4
        if name.endswith("净值"):
            assert len(ws._charts) == 1
        for i, x in enumerate(rows, 5):
            for j, entry in enumerate(spec.split(), 1):
                key, _, fmt, _ = entry.split("/")
                got = ws.cell(i, j).value
                want = x[key]
                if want == "":
                    assert got is None
                elif fmt == "s":
                    assert got == want, (got, want)
                else:
                    assert isclose(got, float(want), rel_tol=1e-12, abs_tol=1e-12)
    print("Verified sheets", len(audit))

    roster = [r for r in read(storage / "034/reviews.csv") if r["universe"] == "F300"]
    raw = root / "自主池历次成分.csv"
    write(
        raw,
        [
            dict(week=r["week"], asof=r["asof"], symbol=s)
            for r in roster
            for s in r["members"].split(",")
        ],
    )
    rules = root / "universe.py"
    shutil.copyfile(root / "source/strategies/universe.py", rules)
    report = root / "README.md"
    summary = root / "校验记录.json"
    dump(
        summary,
        dict(
            pins=CHECK,
            study=ID,
            tables=len(audit),
            verified={k: len(v[0]) for k, v in audit.items()},
        ),
    )
    files = {
        x.name: x
        for x in [
            report,
            raw,
            rules,
            wb,
            summary,
            root / "config.json",
            root / "run.json",
            root / "tests.log",
        ]
    }
    for p in (root / "source").rglob("*"):
        if p.is_file() and p.suffix in {".py", ".md", ".json", ".toml"}:
            files[str(p.relative_to(root))] = p
    for k in CHECK:
        folder = storage / k
        for filename in ["run.json", "config.json", "main.log", "tests.log"]:
            if (folder / filename).exists():
                files[k + "/" + filename] = folder / filename
        for extension in ["*.csv", "*.npz", "*.json"]:
            for p in folder.rglob(extension):
                path = p.relative_to(folder)
                if path.parts[0] in ["tmp", "source", "reconciliation"] or p.name in [
                    "aux.npz",
                    "ranks.npz",
                    "scores.npz",
                    "cn_actions.csv",
                    "delay.csv",
                    "added.csv",
                    "catalog.json",
                    "gaps.json",
                    "meta.json",
                    "entitlements.csv",
                    "diff.json",
                    "cn_event_audit.json",
                ]:
                    continue
                if k in ["035", "041", "046"]:
                    continue
                files[k + "/" + str(path)] = p
    for mode in MODE:
        for key in ("F300", "CSI", "all", "L_F300", "L_CSI", "L_all"):
            for suffix in ("daily", "orders"):
                fname = f"base__{key}__{mode}_{suffix}.csv.gz"
                files["036/" + fname] = storage / "036" / fname
    archive = root / "A股建池核验.zip"
    with ZipFile(archive, "x", ZIP_DEFLATED) as z:
        for k, p in sorted(files.items()):
            z.write(p, k)
        z.writestr(
            "SHA256SUMS",
            "".join(digest(p) + "  " + k + "\n" for k, p in sorted(files.items())),
        )
    with ZipFile(archive) as z:
        for t in z.read("SHA256SUMS").decode().splitlines():
            key, path = t.split("  ", 1)
            assert key == sha256(z.read(path)).hexdigest()
    out = base / root.name
    assert base.resolve() == Path("/mnt/data") / ID
    out.mkdir(parents=True, exist_ok=False)
    for p in [report, wb, raw, rules, archive]:
        with (out / p.name).open("xb") as f, p.open("rb") as s:
            shutil.copyfileobj(s, f)
        assert digest(p) == digest(out / p.name)
    print("Verified entries", len(files), "archive", digest(archive))


if __name__ == "__main__":
    publish(*map(Path, sys.argv[1:]))
