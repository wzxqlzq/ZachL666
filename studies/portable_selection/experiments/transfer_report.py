"""Audited workbook with one line per parameter test. No vendor price files."""

from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_DEFLATED
import shutil
from hashlib import sha256
from math import isclose
from openpyxl import Workbook, load_workbook
from openpyxl.chart import Reference, ScatterChart, Series
from openpyxl.styles import PatternFill
from studies.manage import digest
from .common import guard, seal, read, dump, ID
from .cn_report import MODE, table
from .transfer_replay import BOOKS

PINS = {
    "050": "6867c15d27cd99ff6cf30185016c0cb837aad4c52075529ca6b67bbbdf3f9778",
    "051": "441617649c2ef745d1f80f1a93d23d1f9733bafb4f03cabde683f22e2c1acf8e",
    "052": "eac27e55dc1f0502f0f940f4e56874efeb7691efb0226e7871f1a3efcef78e64",
    "053": "00d6a2e1a5931376b352e0dd3cf2cc548771128fc71d49b8463a4f85c9cb8b74",
    "054": "961446dd61ec2c3bc77b1e5dd45d91ae6a79133b37edfdf69603eece85360159",
    "055": "5c096cea16965d5c5379396ed3206f581a70da5e8af407c4a795c2845758ce59",
    "056": "abdf6cf750df839963294f7e96fb49ca91afc4666283f2eb623c8f97d95cd241",
    "057": "c321651f5a00d99699e2ecdfd7e517fdcebbf7395b343dabc7ab5147d7c8d27b",
    "058": "446b974c9620a8866e9500e48ee8bba1b2dafd5ac1c401026dada8366bc4af23",
    "059": "f2d7008a017f517a05c88f1ba3014b8bb48979ffc7c8417b4a409cd488635fa3",
    "060": "5be2c7564b7c02257cdd9824ea771311de5d507e65fb29937b450a8c0de6a91d",
    "061": "f1d50033be5fea982d2a96be0b61821ea8fd662438c3823af8078d5e3fe1c231",
}
POOL = {"CSI": "沪深300", "F300": "自主300"}
SPAN = {
    "full": "全期",
    "early": "截至2021",
    "late": "2022起",
    "recent": "2025起",
    "all": "2021至2026.9",
    "thru2025": "2021至2025",
}
WHAT = {"change_pool": "仅换股票池", "change_time": "仅换年份", "both": "同时换池换年"}
RULE = {
    "fixed": "固定 30A",
    "22N": "固定 22N",
    "24A": "固定 24A",
    "slots8": "30A 选8只",
    "slots12": "30A 选12只",
    "from_CSI": "按沪深300选参",
    "from_F300": "按自主300选参",
}
TAGS = {
    "risk08": "每笔风险 0.8%",
    "risk12": "每笔风险 1.2%",
    "trail11": "移动退出 11%",
    "trail13": "移动退出 13%",
    "break45": "45 日突破",
    "break65": "65 日突破",
    "atr15": "定仓和止损用 ATR15",
    "atr25": "定仓和止损用 ATR25",
    "stop175": "初始距离 1.75 ATR",
    "stop225": "初始距离 2.25 ATR",
    "atr8": "选股 ATR 权重 8",
    "atr12": "选股 ATR 权重 12",
    "atr0": "去掉低波动分量",
    "corr70": "相关上限 0.70",
    "corr90": "相关上限 0.90",
    "n8": "每周 8 个名额",
    "n12": "每周 12 个名额",
    "budget0": "关闭风险预算",
    "budget8": "组合风险预算 8%",
    "budget12": "组合风险预算 12%",
    "center27": "市值上限中心 27%",
    "cap27": "首仓上限 27%",
    "cap24": "首仓上限 24%",
}


def annotated(r):
    x = dict(r)
    for a, b, f in [
        ("pool", "universe", POOL),
        ("origin", "selectpool", POOL),
        ("case", "order", MODE),
        ("period", "span", SPAN),
        ("method", "rule", RULE),
        ("scenario", "test", WHAT),
        ("variant", "change", TAGS),
        ("account", "originaccount", {"cold": "年初空仓", "carry": "沿用持仓"}),
        ("kind", "category", {"execution": "交易参数", "selection": "周排名"}),
    ]:
        if a in x:
            x[b] = f.get(x[a], x[a])
    return x


def publish(root, storage, base):
    guard(root)
    for k, pin in PINS.items():
        assert seal(storage / k) == pin, k
    wb = Workbook()
    wb.remove(wb.active)
    audit = {}

    def rows(path):
        return [annotated(x) for x in read(storage / (path + ".csv"))]

    def add(name, title, remark, data, spec, n=2):
        assert data
        ws = table(wb, name, title, remark, data, spec, n)
        audit[name] = data, spec
        return ws

    basecols = "strategy/策略/s/18 universe/股票池/s/16 order/成交机制/s/18 "
    metrics = "cagr/净年化/p/13 sharpe/夏普/f/12 mdd/最大回撤/p/14 "
    base_data = rows("058/baseline")
    core = [x for x in base_data if x["strategy"] in BOOKS]
    prior = rows("055/audit")
    for r in core:
        (old,) = [
            x for x in prior if all(x[k] == r[k] for k in ("strategy", "pool", "case"))
        ]
        for k in ("cagr", "sharpe", "mdd"):
            assert isclose(float(r[k]), float(old[k]), abs_tol=1e-10)
    add(
        "三候选",
        "沪深300 × 自主300   |   原参数直接换池",
        "2017-01-03 至 2026-09-24。每组 1000 万元起，净年化按 252 日，夏普使用零无风险利率，最大回撤按收盘净值。",
        core,
        basecols
        + metrics
        + "buys/买入笔数/i/11 weight/日均仓位/p/14 early/前段夏普/f/14 late/2022起夏普/f/15 recent/2025起夏普/f/15 delay_s/延迟夏普/f/14 delay_dd/延迟回撤/p/14",
    )
    conf = "control/30A对照组/s/28 order/成交机制/s/18 block/块长/i/10 CSI/沪深优势/f/13 F300/自主优势/f/13 gap/优势差/f/12 lo/单项下界/f/13 hi/单项上界/f/13 sim_lo/同时下界/f/13 sim_hi/同时上界/f/13 CSI_lo/沪深下界/f/13 CSI_hi/沪深上界/f/13 F300_lo/自主下界/f/13 F300_hi/自主上界/f/13"
    add(
        "跨池效应",
        "30A 相对对照的优势是否依赖股票池",
        "各池优势为 30A 夏普减对照。优势差为沪深优势减自主优势。同日配对重抽 5000 次，95% 同时区间覆盖该块长的 6 组差值。",
        rows("058/interactions"),
        conf,
    )
    add(
        "交易与选股",
        "哪个参数最敏感   |   先看两种成交中较差的结果",
        "交易参数包括风险、突破、初始止损、ATR 天数、移动退出。周排名包括权重、相关性和名额。未计入去掉低波动分量。",
        rows("058/sensitivity"),
        "source/基准/s/18 universe/股票池/s/16 category/改动/s/16 span/时期/s/15 n/变体数/i/11 passnum/均过回撤/i/12 better/高于基准/i/13 ref/基准夏普/f/13 median/变体中位/f/13 low/最低夏普/f/13 high/最高夏普/f/13 worst/最深回撤/p/13",
    )
    detail = "source/基准/s/19 change/变化或整套替换/s/29 span/时期/s/16 CSI_s/沪深夏普/f/13 F300_s/自主夏普/f/13 CSI_diff/沪深变化/f/14 F300_diff/自主变化/f/14 CSI_dd/沪深回撤/p/14 F300_dd/自主回撤/p/14 same/全期委托相同/i/16"
    add(
        "逐项改动",
        "逐项比较   |   改动后减去原始值",
        "夏普取两套成交较低值，回撤取较大值。注意这里的变化方向与跨池效应表相反。委托相同为四个账户完整委托一致。",
        rows("058/local"),
        detail,
    )
    add(
        "名额",
        "每周入选 8 至 12 只   |   三候选",
        "8、10、12 为原检验。9 和 11 为事后补充，来自同一序列。不同名额只影响买入候选，不强制卖出持仓。",
        rows("060/scores"),
        "strategy/交易策略/s/20 universe/股票池/s/16 span/区间/s/16 slots/名额/i/12 auction/竞价夏普/f/14 guard02/限价夏普/f/14 score/较低夏普/f/15 dd/较大回撤/p/15",
    )
    add(
        "分年检验",
        "用部分年份选出参数，再更换股票池或年份",
        "按两种成交的较低夏普选参。没有参数满足训练回撤门槛的切分记为跳过。未超中位比例仅统计有参数入选的切分。",
        rows("058/split_stats"),
        "selectpool/选参池/s/16 test/改变条件/s/23 years/年份数/i/10 n/有效组/i/11 skipped/跳过/i/10 low/未超中位/i/12 low_rate/未超中位比例/p/17 raw_rate/未去重比例/p/15 median/超中位幅度中位数/f/21 failed/回撤超标组/i/15",
    )
    add(
        "历年选参",
        "历史扩展训练   |   各池单独选择",
        "仅按上一年结束前留空 60 个交易日的历史选参。训练从 2017 年开始，2026 年检验截止 9 月 24 日。",
        rows("057/winners"),
        "year/检验年/i/13 universe/选参池/s/17 train_last/训练末日/s/16 gap/间隔交易日/i/14 key/入选策略/s/20 npass/合格数/i/11 score/训练夏普/f/14 dd/训练回撤/p/14 start/检验起点/s/16 end/检验终点/s/16",
    )
    add(
        "下一年",
        "按年验证   |   六段和五个完整年度分别展示",
        "每年第一天重开或延续各自策略的持仓，逐年日收益拼接。未另计年末清仓或切换成本。胜平负均对同池同机制的固定30A。",
        rows("057/joined"),
        "span/检验期/s/18 originaccount/起点/s/16 universe/检验池/s/16 rule/选参来源/s/20 order/成交机制/s/18 "
        + metrics
        + "wins/胜年/i/10 tied/平年/i/10 loss/负年/i/10",
    )
    add(
        "年度明细",
        "各年度验证   |   区间收益按年段计算",
        "仅年初空仓使用重开的独立账户。沿用持仓时各年从相应完整回放切片。",
        rows("057/one_year"),
        "year/年度/i/11 originaccount/起点/s/15 universe/检验池/s/16 rule/规则/s/20 key/具体参数/s/19 order/成交/s/18 total/区间收益/p/14 sharpe/夏普/f/12 mdd/区间回撤/p/14",
    )
    add(
        "网格汇总",
        "120 套历史单次开仓配置   |   跨池排名一致性",
        "按四条完全相同的全期日净值去重。合格需要该池两机制回撤均在30%以内。相关系数按较低夏普的名次计算。",
        rows("058/grid_stats"),
        "span/区间/s/16 raw/原始组/i/11 unique/去重组/i/11 CSI/沪深合格/i/13 F300/自主合格/i/13 common/共同合格/i/13 corr/去重秩相关/f/16 raw_corr/原始秩相关/f/16",
    )
    grid = rows("058/grid")
    g = [
        x
        for x in grid
        if x["period"] == "full" and x["strategy"] == x["representative"]
    ]
    g.sort(key=lambda r: float(r["CSI_rank"]))
    ws = add(
        "两池排名",
        "同一参数在两池的排名   |   名次越小越好",
        "98 组去重结果。散点图的横、纵轴分别是沪深 300 和自主 300 的夏普排名。",
        g,
        "strategy/参数代表/s/20 CSI_rank/沪深排名/f/14 F300_rank/自主排名/f/14 CSI_score/沪深夏普/f/14 F300_score/自主夏普/f/14 CSI_dd/沪深回撤/p/14 F300_dd/自主回撤/p/14",
        1,
    )
    for i, r in enumerate(g, 5):
        if r["strategy"] in BOOKS:
            for cell in ws[i]:
                cell.fill = PatternFill("solid", fgColor="CCECE6")
    chart = ScatterChart()
    chart.title = "仓位参数在两个股票池的排名"
    chart.x_axis.title = "沪深 300 排名"
    chart.y_axis.title = "自主 300 排名"
    chart.width = 17
    chart.height = 13
    chart.legend = None
    line = Series(
        Reference(ws, min_col=3, min_row=5, max_row=ws.max_row),
        Reference(ws, min_col=2, min_row=5, max_row=ws.max_row),
    )
    line.marker.symbol = "circle"
    line.marker.size = 5
    line.marker.graphicalProperties.solidFill = "007C77"
    line.graphicalProperties.line.noFill = True
    chart.series.append(line)
    ws.add_chart(chart, "I5")
    add(
        "历史网格",
        "全部历史单次开仓策略   |   不剔除重复项",
        "代表项相同表示两个池子两种成交共四条净值完全相同。排名采用去重后的同分平均名次。",
        grid,
        "strategy/策略/s/20 span/时期/s/15 representative/代表项/s/20 CSI_score/沪深夏普/f/14 CSI_rank/沪深排名/f/14 CSI_dd/沪深回撤/p/14 F300_score/自主夏普/f/14 F300_rank/自主排名/f/14 F300_dd/自主回撤/p/14",
    )
    add(
        "历史对照",
        "固定市值、动态市值及其他旧候选",
        "扩大对照只用于评估参数是否可转移。已见全期表现，无法将事后选中的组合视作未见样本。",
        base_data,
        basecols
        + metrics
        + "early/前段夏普/f/13 late/2022起夏普/f/15 recent/2025起夏普/f/15",
    )
    add(
        "相邻参数区间",
        "事后诊断   |   主策略减改动后的夏普差",
        "每池优势为原参数减改动参数。优势差为沪深优势减自主优势。95% 同时区间覆盖 22 组变动与两套成交。",
        rows("058/posthoc"),
        conf,
    )
    add(
        "各年起步",
        "更换起始资金路径   |   每年独立空仓起步至样本末",
        "已生效的候选名单保留。各次回放终点为 2026-09-24，彼此重叠。n8 和 n12 表示每周 8 和 12 个名额。",
        rows("057/starts"),
        "start/开始/s/17 " + basecols + metrics,
    )
    add(
        "权益核验",
        "移动退出 13%   |   同一末期持仓的两种价格假设",
        "base 按继受证券首日开盘和换股比率，last 按原证券末次成交收盘价，结算日相同。",
        rows("059/terminal_test"),
        basecols
        + "scenario/情景/s/12 symbol/证券/s/18 settlement/结算日/s/16 price/折算价格/f/13 qty/持有股数/i/13 "
        + metrics,
    )
    add(
        "剔除年份",
        "名额敏感性   |   剔除指定年度的收益再复利",
        "按两种成交的较低夏普展示。全期、早段、后段、近期直接截取。删年沿用原始持仓路径，只作诊断。",
        [
            dict(x, range=SPAN.get(x["span"], x["span"].replace("drop", "删去")))
            for x in rows("061/omissions")
        ],
        "strategy/策略/s/20 universe/股票池/s/16 range/区间/s/17 n8/8只/f/12 n9/9只/f/12 n10/10只/f/12 n11/11只/f/12 n12/12只/f/12 delta/10减8/f/14 peak/10减相邻均值/f/17 d8/8只回撤/p/13 d10/10只回撤/p/13",
    )
    add(
        "名额配对",
        "主策略   |   周选 10 只减周选 8 只",
        "同日配对抽样 5000 次，块长 60。两池内的 95% 区间是逐项结果，仅用于事后诊断。",
        rows("061/intervals"),
        "span/区间/s/15 order/成交机制/s/19 CSI/沪深差/f/14 CSI_lo/下界/f/12 CSI_hi/上界/f/12 F300/自主差/f/14 F300_lo/下界/f/12 F300_hi/上界/f/12 gap/跨池差/f/14",
    )
    report = root / "README.md"
    wbfile = root / "参数跨池验证.xlsx"
    wb.save(wbfile)
    check = load_workbook(wbfile)
    assert check.sheetnames == list(audit) and len(check["两池排名"]._charts) == 1
    for name, (records, spec) in audit.items():
        w = check[name]
        assert w.max_row == 4 + len(records)
        for i, r in enumerate(records, 5):
            for j, z in enumerate(spec.split(), 1):
                key, label, fmt, _ = z.split("/")
                got = w.cell(i, j).value
                if fmt == "s":
                    assert got == r[key], (name, key, r[key], got)
                else:
                    assert isclose(got, float(r[key]), rel_tol=1e-12, abs_tol=1e-12)
    print("checked", len(audit), sum(len(x) for x, s in audit.values()))

    summary = root / "manifest.json"
    dump(
        summary,
        dict(study=ID, inputs=PINS, rows={k: len(v[0]) for k, v in audit.items()}),
    )
    files = {
        x.name: x
        for x in [
            report,
            wbfile,
            summary,
            root / "config.json",
            root / "run.json",
            root / "tests.log",
        ]
    }
    for p in (root / "source").rglob("*"):
        if p.is_file() and p.suffix in {".py", ".md", ".json", ".toml", ".sha256"}:
            files[str(p.relative_to(root))] = p
    for k in PINS:
        for p in (storage / k).iterdir():
            if (
                p.is_file()
                and p.suffix in {".csv", ".npz", ".json", ".gz", ".log"}
                and p.name
                not in {
                    "aux.npz",
                    "cn_actions.csv",
                    "delay.csv",
                    "catalog.json",
                    "gaps.json",
                    "cn_event_audit.json",
                    "added.csv",
                    "diff.json",
                }
            ):
                files[k + "/" + p.name] = p
    archive = root / "参数迁移核验.zip"
    with ZipFile(archive, "x", ZIP_DEFLATED) as z:
        for k, p in sorted(files.items()):
            z.write(p, k)
        z.writestr(
            "SHA256SUMS",
            "".join(digest(p) + "  " + k + "\n" for k, p in sorted(files.items())),
        )
    with ZipFile(archive) as z:
        for t in z.read("SHA256SUMS").decode().splitlines():
            val, path = t.split("  ", 1)
            assert val == sha256(z.read(path)).hexdigest()
    dest = base / root.name
    assert base.resolve() == Path("/mnt/data") / ID
    dest.mkdir(parents=True, exist_ok=False)
    for p in [report, wbfile, archive]:
        with p.open("rb") as old, (dest / p.name).open("xb") as new:
            shutil.copyfileobj(old, new)
        assert digest(p) == digest(dest / p.name)
    print("verified", len(files), digest(archive))


if __name__ == "__main__":
    publish(*map(Path, sys.argv[1:]))
