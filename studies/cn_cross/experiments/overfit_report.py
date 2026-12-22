"""Audit the fixed reconstruction, tabulate diagnostics and export both sealed runs."""

from pathlib import Path
import sys
import csv
import lzma
import json
import shutil
from hashlib import sha256
from io import BytesIO
from collections import defaultdict
from zipfile import ZipFile, ZIP_DEFLATED
import numpy as np
from openpyxl import Workbook, load_workbook
from studies.cn_cross.experiments.overfit_reset import P, PIN37
from studies.cn_cross.experiments.overfit import FOCUS, KEYS
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.experiments.replay import ROOT, CODE, REF
from studies.cn_cross.experiments.fill_report import tab
from studies.cn_cross.experiments.pursuit_report import chart
from studies.cn_cross.validation.refill import Inputs
from studies.manage import digest, verify


def validate(root, data):
    v = Inputs(ROOT / "028", data)
    members = defaultdict(set)
    for r in read(data / "CN_membership.csv"):
        members[r["effective"]].add(r["symbol"])
    dates = sorted(members)
    last = members[max(d for d in dates if d <= v.days[-1])]
    universe = set()
    weeks = read(REF / "cap_v1/selections.csv")
    for week in weeks:
        d = week["effective"]
        names = set(week["symbols"].split(","))
        assert v.days[v.ix[d] - 1] == week["as_of"]
        assert names <= members[max(t for t in dates if t <= d)]
        universe.update(names)
    fills = []
    outside = 0
    with lzma.open(root / "reset_orders.csv.xz", "rt") as f:
        for x in csv.DictReader(f):
            if x["scenario"] != "from2017" or x["strategy"] != FOCUS:
                continue
            day, s = x["day"], x["symbol"]
            i = v.ix[day]
            assert v.days[i - 1] == x["signal"]
            op, vol = map(float, v.px[s][i, [0, 4]])
            buy = x["side"] == "BUY"
            if buy:
                outside += int(s not in last)
                assert x["layer"] == "1" and s in v.pools["cap_v1"][i - 1]
            assert abs(float(x["price"]) - op * (1.0005 if buy else 0.9995)) < 1e-8
            fills.append(dict(**x, day_volume=vol, share=int(x["qty"]) / vol))
    assert len(fills) == 824
    buys = sum(x["side"] == "BUY" for x in fills)
    details = dict(
        weeks=len(weeks),
        symbols=len(universe),
        outside=len(universe - last),
        buys=buys,
        outside_buys=outside,
        fills=len(fills),
        heavy=sum(x["share"] > 0.1 for x in fills),
        peak=max(x["share"] for x in fills),
        membership=digest(data / "CN_membership.csv"),
    )
    assert buys == 289
    # Recompute the reset metrics independently from archived end-of-day equity.
    days = np.array(v.days[120:])
    with np.load(root / "reset_nav.npz") as series:
        assert len(series.files) == 54
        for row in read(root / "reset.csv"):
            a = series[row["year"] + "_" + row["strategy"]]
            ix = (days >= row["start"]) & (days <= row["end"])
            curve = np.r_[float(INITIAL), a[ix]]
            ret = curve[1:] / curve[:-1] - 1
            assert (
                len(ret) == int(row["days"])
                and (a[days <= row["start"]] == INITIAL).all()
            )
            assert (
                abs(float(row["sharpe"]) - np.sqrt(252) * ret.mean() / ret.std(ddof=1))
                < 1e-10
            )
            assert (
                abs(
                    float(row["drawdown"])
                    - (curve / np.maximum.accumulate(curve) - 1).min()
                )
                < 1e-10
            )
    for name in ["audit", "reset", "reset_joined"]:
        assert all(
            str(x).lower() not in ("nan", "inf", "-inf", "")
            for r in read(root / (name + ".csv"))
            for x in r.values()
        )
    return details, sorted(fills, key=lambda x: -x["share"])


def build(root, fills):
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = "沪深300 | 现有策略的过拟合与执行核查"
    wb.properties.creator = "cn_cross"

    def get(name):
        return read(
            (root if name.startswith("reset") or name == "audit" else P)
            / (name + ".csv")
        )

    def table(name, title, desc, rows, fmt):
        return tab(wb, name, title, desc, rows, fmt)

    def values(src, keys):
        return {tuple(x[k] for k in keys.split()): x for x in get(src)}

    strategy = "strategy/策略/t/18 "
    score = "sharpe/夏普/n annual/年化/p drawdown/最大回撤/p "
    term = "start/开始/t/17 end/结束/t/17 days/交易日/i "
    period = values("periods", "strategy segment")
    restart = values("reset", "year strategy window")
    cost = values("existing_stress", "strategy scenario")
    base = KEYS[1]
    rows = []
    for k in KEYS:
        rows.append(
            dict(
                **period[k, "full"],
                early=period[k, "earlier"]["sharpe"],
                later=period[k, "later"]["sharpe"],
                recent=period[k, "recent"]["sharpe"],
                cash=restart["2025", k, "through"]["sharpe"],
                double=cost[k, "double"]["sharpe"],
            )
        )
    ws = table(
        "总览",
        "01    当前策略的领先幅度不足以支持换版",
        "首行是本轮检验对象，第二行是原跟踪对照。所有时间段此前均已使用，截止日为 2026-12-16。回撤带负号，分段及压力列均为夏普。",
        rows,
        strategy
        + score
        + "early/2017–21/n later/2022起/n recent/2025起/n cash/2025空仓起/n/17 double/成本翻倍/n",
    )
    from studies.cn_cross.experiments.report import banner, GRAY, TEAL

    for i, msg in enumerate(
        [
            "历史最优的优势很小  |  相对原对照的夏普差为 +0.060，60 日配对区间从 −0.098 到 +0.230。",
            "逐年选参  |  2020 年起，按以往记录每年重选的拼接夏普为 1.349，固定原对照为 1.420。",
            "排名不稳定  |  10 个年份对半切分，93 次训练冠军在检验期排到中位或以下。8 段和 12 段结果有差异。",
            "回撤压力  |  5,000 条同步重抽路径中 583 条回撤超过 30%。此比例只描述历史收益重排情景。",
            "复核范围  |  主组含 123 条不同净值，扩展组 537 条。六项复算与原档逐日一致，当前策略没有阶梯加仓。",
            "建议  |  保留原对照，冻结参数和交易规则，在新数据上同步模拟。只有事后比较，无法确认未来表现。",
        ],
        12,
    ):
        banner(ws, i, 9, msg, TEAL if i == 12 else GRAY, 11, 32)
    z = get("cscv")
    for x in z:
        x["slice"] = {
            "years": "自然年",
            "equal8": "交易日8段",
            "equal12": "交易日12段",
        }[x["scheme"]]
    table(
        "对称切分",
        "02    每次用一半时间挑选最高夏普，观察另一半时间的排名",
        "123 条为主组，537 条含既往搜索。每组每行单独筛选。固定项为事后指定的 30A-26-VH。切分彼此重叠，比例不代表未来概率。",
        z,
        "paths/路径数/i slice/时间切分/t/16 splits/切分数/i below_count/中位及以下次数/i/19 pbo/中位及以下/p pbo_strict/严格低于/p mean_train/训练夏普/n mean_test/检验夏普/n mean_excess/超检验中位/n mean_rank/检验均排名/n focus_below/固定项中位及以下/p/20 focus_wins/固定项获选次数/i/20",
    )
    w = get("walk")
    normal = [x for x in w if x["gap"] == "0"]
    ws = table(
        "逐年表现",
        "03    只用上一年底前的收益选参，观察下一年",
        "每年沿用各自既有账户。逐年选择为训练期回撤不超过 30% 的最高夏普项。2026 年仅至 12 月 16 日。",
        normal,
        "year/年份/t/13 sharpe/逐年选择/n focus_sharpe/当前策略/n base_sharpe/原对照/n median/全组中位/n chosen/当年所选/t/18 rank/所选名次/i focus_rank/当前名次/i base_rank/原对照名次/i/15",
    )
    chart(ws, 2, 5, len(normal) + 4, "A14", "逐年夏普比较  ·  2020 至 2026")
    ws._charts[0].x_axis.tickLblSkip = 1
    table(
        "逐年选择",
        "04    训练样本和隔离期",
        "间隔只影响选参样本。60 日间隔从 2021 年开始，至少需要三个完整年度的训练日数。保留延续持仓，排名第 1 为最好。",
        w,
        "gap/隔离日数/i year/检验年度/t chosen/所选策略/t/18 train_start/训练起始/t/17 train_end/训练截止/t/17 train_n/训练日数/i eligible/合格项数/i pre_sharpe/训练夏普/n pre_drawdown/训练回撤/p "
        + score
        + "ret/当期收益/p rank/检验排名/i median/检验中位/n",
    )
    table(
        "跨年拼接",
        "05    年度选择是否优于一直持有同一策略",
        "逐年选参收益按时间拼接，不模拟年末换仓成本。中位为固定账户同期夏普的中位数。区间均至样本末。",
        get("stitched"),
        "start_year/起始年/t gap/隔离日数/i years/年度数/i sharpe/逐年选择/n median/中位夏普/n focus_sharpe/当前策略/n base_sharpe/原对照/n simple_sharpe/简化对照/n above_median/胜中位年数/i beat_base/胜原对照年数/i/17 focus_selected/当前获选年数/i/17",
    )
    table(
        "优势检验",
        "06    相对各个固定对照的夏普差",
        "差值为当前减对照。区间是单对 95% 百分位区间。搜索 p 值按单个对照同时比较全部候选，校正下界为单侧 95%。",
        get("search"),
        "paths/路径数/i block/块长/i reference/指定对照/t/19 delta/夏普差/n low/区间下限/n high/区间上限/n p_single/单项p/n p_search/搜索p/n cutoff/临界值/n lower_bound/校正下界/n",
    )
    table(
        "排名重抽",
        "07    当前策略在同期重抽中的相对位置",
        "各块长同步重抽 5,000 次。零均值检验只列扩展组，与无风险利率为零的现金比较，未检验市场超额收益。",
        get("maxima"),
        "paths/路径数/i block/块长/i maximum/原始最高夏普/n/18 focus_wins/重抽第一占比/p/18 top_decile/重抽前十分位占比/p/21 p_zero/零均值检验p/t/25",
    )
    table(
        "回撤压力",
        "08    以账户日收益重排历史顺序",
        "低位指带符号回撤的第 5 百分位，即较差情景。包含初始本金。没有按新价格路径重新模拟订单。",
        get("risk"),
        strategy
        + "block/块长/i draws/次数/i sharpe/原始夏普/n low/夏普下限/n high/夏普上限/n breach/回撤超30%/p dd05/回撤低位/p dd50/回撤中位/p dd95/回撤高位/p",
    )

    table(
        "分段表现",
        "09    固定账户在各段的表现",
        "分段保留原有持仓，按该段期初净值重新计算回撤。2022 年起与 2025 年起有重合。",
        get("periods"),
        strategy
        + term.replace("end/", "end_day/")
        + score
        + "vol/年化波动/p total/累计收益/p",
    )
    for key, label, flag in [
        ("连续重启", "10    指定年份空仓起步后一直持有到样本末", "through"),
        ("分年重启", "11    各年空仓起步并单独计分", "year"),
    ]:
        rr = [x for x in get("reset") if x["window"] == flag]
        table(
            key,
            label,
            "启动资金 1,000 万元。保留指标预热，屏蔽更早的交易。延续列为同一策略按历史持仓继续运行的结果。",
            rr,
            strategy
            + term
            + score
            + "carry_sharpe/延续夏普/n delta/重启减延续/n carry_drawdown/延续回撤/p",
        )
    joins = get("reset_joined")
    for r in joins:
        if r["strategy"] == "selection":
            r["strategy"] = "按年筛选"
    table(
        "重启拼接",
        "12    每年初均重置为现金后拼接日收益",
        "不计跨年清仓成本，仅用于隔离继承仓位和资金规模的影响。两种隔离期的固定策略相同。",
        joins,
        "start_year/起始年/t gap/隔离日数/i "
        + strategy
        + "days/交易日/i "
        + score
        + "total/累计收益/p",
    )
    scenes = dict(
        double="成本翻倍",
        common="统一剔除三股",
        pool="替换为R4_long",
        tw8="替换为TW8",
        reverse="首仓代码逆序",
        trend="首仓效率优先",
    )
    stress = get("existing_stress")
    for r in stress:
        r["scene"] = scenes[r["scenario"]]
    table(
        "原压力测试",
        "13    同一策略在原有情景下的表现",
        "沿用 035、036 记录。每次仅改变一项条件。成本翻倍指单边佣金和滑点各由 5 基点提高至 10 基点。",
        stress,
        strategy
        + "scene/条件/t/22 "
        + score
        + "post_sharpe/2022起夏普/n/17 post_drawdown/2022起回撤/p/17",
    )
    table(
        "成交额外核查",
        "14    交易量占比从高到低",
        "30A-26-VH 全期 824 笔。成交数量除以日行情记录的成交量。开盘可成交量未知，不能以日成交量保证足额执行。",
        fills,
        "day/成交日/t/16 symbol/股票/t/18 signal/信号日/t/16 side/方向/t/12 qty/股数/i price/成交价/n day_volume/当日量/i/19 share/占比/p reason/原因/t/19",
    )
    table(
        "重启核账",
        "15    独立核账与回放一致性",
        "from 后为现金重启年份。独立核账比较每个交易日现金、仓位和权益等记录。最大买入比例按单次实际买入资金统计。",
        get("audit"),
        "scenario/重启/t/16 "
        + strategy
        + "days/核账日数/i buys/买入/i sells/卖出/i actions/公司行动/i trims/减仓/i max_error/最大误差元/t/26 max_fund/最大买入比例/p/18 cap_checks/上限核对/i",
    )
    from openpyxl.styles import PatternFill, Font

    for ws in wb:
        for row in ws.iter_rows(min_row=5):
            if any(v.value == FOCUS for v in row) or (
                ws.title == "成交额外核查" and row[7].value > 0.10
            ):
                for v in row:
                    v.fill = PatternFill("solid", fgColor="D9F2E9")
                    v.font = Font(
                        name="Microsoft YaHei", size=10, bold=True, color="00685F"
                    )
    stream = BytesIO()
    wb.save(stream)
    out = stream.getvalue()
    wb = load_workbook(BytesIO(out))
    assert len(wb.worksheets) == 15 and len(wb["逐年表现"]._charts) == 1
    assert wb["总览"]["A5"].value == FOCUS and wb["总览"]["A6"].value == base
    assert abs(wb["总览"]["B5"].value - 1.46886124) < 1e-8
    assert abs(wb["回撤压力"]["G5"].value - 0.1166) < 1e-9
    assert sum(x[7].value > 0.1 for x in wb["成交额外核查"].iter_rows(min_row=5)) == 7
    for ws in wb:
        assert all(c.data_type not in ("e", "f") for cells in ws for c in cells)
    return out


def publish(root, data):
    root = root.resolve()
    assert (
        __debug__
        and root.parent == ROOT.resolve()
        and root.name.isdigit()
        and (root / "README.md").is_file()
    )
    assert seal(P)[0] == PIN37
    for d in (P, root):
        assert (
            verify("cn_cross")
            == json.loads((d / "run.json").read_bytes())["references"]
        )
    for name, h in json.loads((root / "source.json").read_bytes())["sources"].items():
        assert digest(root / "source" / name) == h
    assert digest(root / "plan.md") == digest(P / "plan.md")
    details, fills = validate(root, data)
    content = build(root, fills)
    write(root / "timing.csv", [details])
    write(root / "fills.csv", fills)
    archive = root / "source/experiments/overfit_report.py"
    assert not archive.exists()
    shutil.copyfile(CODE / "experiments/overfit_report.py", archive)
    book = root / "CSI300_overfit.xlsx"
    with book.open("xb") as output:
        output.write(content)
    packed = {
        str(f.relative_to(root.parent)): f
        for d in (P.resolve(), root)
        for f in sorted(d.rglob("*"))
        if f.is_file() and "tmp" not in f.relative_to(d).parts
    }
    assert all(not f.is_symlink() for f in packed.values())
    manifest = root / "SHA256SUMS"
    with manifest.open("x") as fp:
        for name, f in packed.items():
            print(digest(f), name, sep="  ", file=fp)
    export = Path("/mnt/data/cn_cross") / root.name
    export.mkdir(parents=True)
    pack = export / "CSI300_overfit.zip"
    with ZipFile(pack, "x", ZIP_DEFLATED) as z:
        z.write(manifest, "SHA256SUMS")
        for name, f in packed.items():
            z.write(f, name)
    with ZipFile(pack) as z:
        assert len(z.namelist()) == len(packed) + 1 and z.testzip() is None
        for item in z.read("SHA256SUMS").decode().splitlines():
            h, name = item.split("  ", 1)
            assert sha256(z.read(name)).hexdigest() == h
    for f in (root / "README.md", book):
        with (export / f.name).open("xb") as out:
            out.write(f.read_bytes())
        assert digest(f) == digest(export / f.name)
    print(export, len(packed), digest(pack))


if __name__ == "__main__":
    publish(Path(sys.argv[1]), Path(sys.argv[2]))
