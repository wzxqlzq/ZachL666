"""Report and verify the paired sizing and exit experiments."""

from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from hashlib import sha256
from io import BytesIO
import json
import sys
import shutil
import numpy as np
from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill
from openpyxl.formatting.rule import ColorScaleRule
from studies.manage import digest, verify
from studies.cn_cross.experiments.dynamic import BOOKS, null
from studies.cn_cross.experiments.dynamic_near import P, PARENT, seal
from studies.cn_cross.experiments.dynamic_confirm import Q, PIN31
from studies.cn_cross.experiments.drawdown import INITIAL, read
from studies.cn_cross.experiments.fill_report import tab
from studies.cn_cross.experiments.report import TEAL, GRAY, banner
from studies.cn_cross.experiments.pursuit_report import chart
from studies.cn_cross.validation.metrics import sharpe

BASE = {"S22": "22%首仓", "S30": "30%首仓", "P20": "18%＋2%"}
SCENE = dict(
    normal="正常",
    double="双倍费用",
    drop3="各去前三",
    pool="换R4_long",
    tw8="换TW8",
    common="同去三股",
)
CAT = dict(N="无", G="仅限新增", A="主动减仓")
NAME = "strategy/策略编号/t/21 "
PERF = "sharpe/全期夏普/n annual/年化/p drawdown/最大回撤/p post_sharpe/后段夏普/n post_drawdown/后段回撤/p "
RISK = "peak/单股峰值/p over25/超25%天数/i heatmax/风险峰值/p heat95/风险95分位/p usage/平均仓位/p effective/有效持股/n "
K = {"S30_C25_A10": "全期最高", "S22_C25_N00": "优先跟踪", "P20_C25_A10": "加仓组最高"}


def describe(r):
    c = int(r["cap"])
    v = int(r["limit"])
    return dict(
        r,
        book=BASE[r["base"]],
        ceiling=f"{c}%" if c else "无",
        policy=CAT[r["kind"]] + (f"{v}%" if v else ""),
    )


def overview(wb, allrows, stress, extra):
    combo = {x["strategy"]: x for x in stress}
    ids = [null(k) for k in BOOKS]
    for key in BOOKS:
        ids.extend([key + "_C25_N00", key + "_C25_A10"])
    group = []
    for key in sorted(ids, key=lambda k: -float(allrows[k]["sharpe"])):
        x = allrows[key]
        common = next(
            z for z in extra if z["scenario"] == "common" and z["strategy"] == key
        )
        group.append(
            dict(
                describe(x),
                role=K.get(key, "原版" if x["group"] == "base" else "对照"),
                double=combo[key]["double_sharpe"],
                drops=common["sharpe"],
            )
        )
    ws = tab(
        wb,
        "总览",
        "沪深300突破  /  三个固定候选与两项动态限制",
        "按全期夏普排序 · 2017年1月3日至2026年12月16日 · 后段从2022年起 · 回撤均为收盘权益计算的负值。",
        group,
        "role/研究用途/t/16 book/原始候选/t/15 ceiling/市值线/t policy/风险预算/t/19 "
        + PERF
        + "double/双倍夏普/n drops/同去三股/n peak/单股峰值/p trim_events/减仓事件/i "
        + NAME,
        "C5",
    )
    for i in (5, 6):
        for cell in ws[i]:
            cell.fill = PatternFill("solid", fgColor="D7F0E7" if i == 5 else "E2EFFB")
    for i, txt in enumerate(
        [
            "先看全期排名，再比较同一首仓的原版、单独市值控制及联合控制。总览只列这九个核心组合，完整108项见主试验。",
            "25%市值线在收盘触发，次日按前收测算的股数卖至约23%。组合风险按持仓到有效止损的距离合计。",
            "同去三股统一排除600938、600025、601669。030各去前三按各账户自身的事后排序，两项结果应分别解读。",
            "S22和S30是两种单开，P20是18%首仓加2%。C为市值线，G只限制新增，A也减存量，N00不设组合预算。",
        ],
        15,
    ):
        banner(ws, i, 11, txt, TEAL if i == 15 else GRAY, 11, 28)


def build(wb, root):
    wb.properties.title = "沪深300 · 组合风险预算与单股市值动态控制"
    wb.properties.creator = "cn_cross"

    def get(key):
        return read(P / (key + ".csv"))

    rows = {x["strategy"]: x for x in get("normal")}
    rank = sorted(rows, key=lambda k: (-float(rows[k]["sharpe"]), k))
    new = read(Q / "near.csv")
    stress = get("comparison")
    overview(wb, rows, stress, new)
    for sheet, field, title in [
        ("夏普矩阵", "sharpe", "全期年化夏普"),
        ("后段矩阵", "post_sharpe", "2022年起夏普"),
    ]:
        cols = ["N00", "G04", "G06", "G08", "G10", "A04", "A06", "A08", "A10"]
        matrix = [
            dict(
                book=BASE[k],
                threshold=f"{c}%" if c else "无",
                **{col: rows[f"{k}_C{c:02}_{col}"][field] for col in cols},
            )
            for k in BOOKS
            for c in (0, 20, 25, 30)
        ]
        ws = tab(
            wb,
            sheet,
            title + "  /  108项固定组合",
            "每行只变组合风险控制。市值线为单股占当日权益的比例，G限制新增、A同时主动减仓。深绿色对应更高夏普。",
            matrix,
            "book/候选/t/17 threshold/市值线/t N00/无预算/n "
            + " ".join(
                col + "/" + ("G" if col[0] == "G" else "A") + str(int(col[1:])) + "%/n"
                for col in cols[1:]
            ),
        )
        ws.conditional_formatting.add(
            "C5:K16",
            ColorScaleRule(
                start_type="min",
                start_color="F6CCA3",
                mid_type="percentile",
                mid_value=50,
                mid_color="FAFAF7",
                end_type="max",
                end_color="66C5AB",
            ),
        )
    tab(
        wb,
        "主试验",
        "030  /  108条资金路径",
        "所有参数在试验前确定。风险95分位取全期各收盘的组合风险占净值比。年换手为双边成交金额除以前收权益的日均值乘252。",
        [describe(rows[k]) for k in rank],
        NAME
        + "book/原始候选/t/15 ceiling/市值线/t policy/风险预算/t/18 eligible/回撤合格/i "
        + PERF
        + RISK
        + "turnover/年换手倍数/n entries/首仓/i adds/加仓/i trim_events/减仓事件/i pre_sharpe/前段夏普/n rate/三年窗过1/p top3/净贡献前三/t/41",
        "B5",
    )
    tab(
        wb,
        "相对原版",
        "同首仓配对  /  夏普差和同时区间",
        "60日区块同步重抽5000次。交互为联合减市值单项减预算单项再加原版。回撤差为正代表变浅，以百分点列示。",
        get("contrasts"),
        NAME
        + "reference/原版/t/21 sharpe/夏普/n delta/夏普差/n low/单项下限/n high/单项上限/n simlow/同时下限/n simhigh/同时上限/n post/后段差/n annual/年化差/d drawdown/回撤差/d cross/交互/n post_rank/后段排名/i omit_min/删一年最低/n",
    )
    tab(
        wb,
        "压力对照",
        "030  /  13条入选路径的三项压力测试",
        "双倍为佣金与滑点同时翻倍。各去前三为删除各自净利润前三不补位。差值均相对同一首仓在该场景的原版。",
        sorted(stress, key=lambda x: -float(x["normal_sharpe"])),
        NAME
        + "normal_sharpe/全期夏普/n "
        + " ".join(
            f"{k}_sharpe/{label}夏普/n/17 {k}_drawdown/{label}回撤/p/17 {k}_delta/{label}差/n/17 {k}_post_sharpe/{label}后段/n/17"
            for k, label in [
                ("double", "双倍"),
                ("drop3", "各去前三"),
                ("pool", "R4_long"),
            ]
        ),
        "B5",
    )
    near = [describe(r) for r in new if r["scenario"] == "normal"]
    tab(
        wb,
        "追加邻域",
        "031  /  24%至26%市值线与相邻预算",
        "事后敏感性分析。39项中9项是030对照，追加配置只有最高分补做全套压力测试。次日减仓仅计首仓次一交易日。",
        sorted(near, key=lambda x: (x["base"], int(x["cap"]), int(x["limit"]))),
        NAME
        + "ceiling/市值线/t policy/预算/t/19 "
        + PERF
        + "peak/单股峰值/p heatmax/风险峰值/p entries/首仓数/i early/次日减仓/i early_amount/次日减仓万元/w/19 trim_events/减仓事件/i cap_events/市值触发/i budget_events/风险触发/i both_events/两者同时/i",
        "B5",
    )
    detail = {(x["scenario"], x["strategy"]): x for x in new}
    checks = []
    for k in rank:
        if ("common", k) not in detail:
            continue
        item = dict(strategy=k)
        for sc in ["normal", "common", "tw8"]:
            a = detail[sc, k]
            b = detail[sc, null(a["base"])]
            item.update(
                {
                    sc + "_" + key: a[key]
                    for key in ["sharpe", "drawdown", "post_sharpe"]
                }
            )
            item[sc + "_diff"] = float(a["sharpe"]) - float(b["sharpe"])
        checks.append(item)
    tab(
        wb,
        "统一压力",
        "031  /  相同三只股票与另一个周名单",
        "统一移除600938、600025、601669。TW8单独替换周名单，保留原信号规则。差为相对同组同情景原版。",
        checks,
        NAME
        + " ".join(
            f"{k}_sharpe/{label}夏普/n/17 {k}_drawdown/{label}回撤/p/16 {k}_diff/{label}差/n {k}_post_sharpe/{label}后段/n"
            for k, label in [("normal", "正常"), ("common", "同去三股"), ("tw8", "TW8")]
        ),
        "B5",
    )
    risk = {x["strategy"]: x for x in get("audit") if x["scenario"] == "normal"}
    tab(
        wb,
        "仓位管理",
        "日末持仓与开盘风险限制",
        "超市值及超预算按各自阈值，未启用时记0。开盘超标统计原退出和减仓成交后、买入前。缩量含归零。",
        [
            dict(
                rows[k],
                **{
                    name: risk[k][name]
                    for name in [
                        "open_above",
                        "budget_cuts",
                        "budget_skips",
                        "max_buy_heat",
                    ]
                },
            )
            for k in rank
        ],
        NAME
        + RISK
        + "heat/平均风险/p above8/超8%天数/i capdays/超市值天数/i breach/超预算天数/i open_above/开盘超标日/i budget_cuts/预算缩量/i budget_skips/其中归零/i max_buy_heat/买后最高风险/p/18",
        "B5",
    )
    sel = {x["strategy"]: x for x in get("selection")}
    tab(
        wb,
        "选股归因",
        "周名单固定，现金改变后实际买到哪些交易",
        "同股同首仓日匹配。前三项差额合计为期末净利变化，错过的交易按基准损益取负。前十按原版单笔净盈利排序，只做事后解释。",
        [sel[k] for k in rank],
        NAME
        + "common/共同笔数/i new/新增/i lost/错过/i coverage/原版覆盖/p size_coverage/权重覆盖/p top10_hit/前十命中/i top10_size/前十权重覆盖/p/18 common_pnl/共同差万元/w/17 new_pnl/新增差万元/w/17 lost_pnl/错过差万元/w/17 delta_pnl/总差万元/w/17 hhi/平均集中度/n",
        "B5",
    )
    tab(
        wb,
        "减仓后走势",
        "退出分析  /  减仓后20个交易日价格变化",
        "同日同股合并，按卖出成交额加权，从卖出日开盘到第20个交易日复权收盘。无有效事件时比例留空。该变化不等于账户损益。",
        [rows[k] for k in rank],
        NAME
        + "trim_events/事件数/i trim_amount/减仓万元/w/18 trim_cap_amount/市值减仓万元/w/18 trim_budget_amount/预算减仓万元/w/18 trim_n20/可观察数/i trim_tail/期末不足/i trim_missing/缺行情/i trim_up20/上涨占比/p trim_down20/下跌占比/p trim_wret20/加权涨幅/p/17",
        "B5",
    )
    for i in range(5, 113):
        ws = wb["减仓后走势"]
        if not ws.cell(i, 6).value:
            for j in (9, 10, 11):
                ws.cell(i, j).value = None
    tab(
        wb,
        "历史分段",
        "只用截至2021年收盘数据选配置",
        "后段从2022年首日开始，继承原持仓和待单，区间回撤重新计峰。排名按108项后段夏普。",
        get("periods"),
        "family/范围/t chosen/前段入选/t/21 eligible/前段合格/i pre/前段夏普/n pre_dd/前段回撤/p post/后段夏普/n post_dd/后段回撤/p rank/后段排名/i post_base/原版后段夏普/n/19",
    )
    tab(
        wb,
        "逐年表现",
        "108项逐年拆解",
        "2026年至12月16日。删除一年指从日收益序列删除当年，不改变原始交易。",
        get("years"),
        NAME
        + "year/年份/t ret/当年回报/p/18 sharpe/当年夏普/n/18 delta/较原版夏普差/n/21 omit/删除该年后夏普/n/22",
    )
    audit = [
        dict(
            x,
            stage=stage,
            setting=SCENE[x["scenario"]],
            error=format(float(x["max_error"]), ".3g"),
            diff=format(float(x["max_heat_error"]), ".3g"),
        )
        for stage, xx in [
            ("030", get("audit")),
            ("031", read(Q / "audit.csv")),
            ("032", read(root / "audit.csv")),
        ]
        for x in xx
    ]
    tab(
        wb,
        "核账",
        "264次独立重建  /  含相同对照",
        "误差以元和权益比例表示。减仓成交条数按层记录，与按天按股合并的减仓事件数不同。",
        audit,
        "stage/轮次/t/11 setting/场景/t/17 "
        + NAME
        + "days/天数/i buys/买入/i sells/卖出/i trims/减仓/i actions/公司行动/i error/最大账差元/t/19 diff/风险误差/t/18 max_fund/最大分层额/p max_risk/最大层风险/p",
        "D5",
    )
    days = json.loads((P / "days.json").read_bytes())
    ix = [
        i for i, x in enumerate(days) if i == len(days) - 1 or x[:7] != days[i + 1][:7]
    ]
    curves = [dict(day=days[i]) for i in ix]
    keys = ["S22_C00_N00", "S22_C25_N00", "S30_C25_A10", "P20_C25_A10"]
    labels = ["22原版", "22限市值", "30联合", "加仓联合"]
    with np.load(P / "nav.npz") as data:
        for j, key in enumerate(keys):
            nav = data["normal_" + key] / INITIAL
            dd = nav / np.maximum.accumulate(np.r_[1.0, nav])[1:] - 1
            for v, i in zip(curves, ix, strict=True):
                v["v" + str(j)] = nav[i]
                v["d" + str(j)] = dd[i]
    ws = tab(
        wb,
        "月末走势",
        "月末累计净值与回撤",
        "净值起点1。月末回撤按截至该日的日末历史最高权益计算，最大回撤参见主试验。",
        curves,
        "day/日期/t/16 "
        + " ".join(f"v{i}/{t}/n/16" for i, t in enumerate(labels))
        + " "
        + " ".join(f"d{i}/{t}回撤/p/19" for i, t in enumerate(labels)),
        "B5",
    )
    chart(ws, 2, 5, len(ix) + 4, "K4", "月末净值")
    chart(ws, 6, 9, len(ix) + 4, "K28", "月末回撤")
    wb.move_sheet(ws, offset=1 - wb.index(ws))
    with np.load(Q / "nav.npz") as latest:
        assert len(latest.files) == len(new)
        for x in new:
            nav = np.r_[INITIAL, latest[x["scenario"] + "_" + x["strategy"]]]
            assert abs(sharpe(np.diff(nav) / nav[:-1]) - float(x["sharpe"])) < 1e-10
    assert len(checks) == 9 and len(audit) == 264 and len(rows) == 108
    repeated = read(root / "repeat.csv")
    with np.load(root / "nav.npz") as nv:
        assert len(repeated) == len(nv.files) == 60
        for x in repeated:
            nav = np.r_[INITIAL, nv[x["scenario"] + "_" + x["strategy"]]]
            assert abs(sharpe(np.diff(nav) / nav[:-1]) - float(x["sharpe"])) < 1e-10
            assert (
                abs((nav / np.maximum.accumulate(nav) - 1).min() - float(x["drawdown"]))
                < 1e-10
            )
    extra = tab(
        wb,
        "追加复验",
        "032  /  十项策略的六种情景",
        "S30_C26_A10 是031事后最高分，未更改030排名。其余九项与030或031逐日复现。按编号筛选查看不同压力下的表现。",
        [dict(x, setting=SCENE[x["scenario"]]) for x in repeated],
        NAME
        + "setting/情景/t/18 "
        + PERF
        + "peak/单股峰值/p heatmax/风险峰值/p trim_events/减仓事件/i early/次日减仓/i entries/首仓次数/i excluded/剔除名单/t/41",
    )
    wb.move_sheet(extra, offset=2 - wb.index(extra))
    wb.active = 0


def workbook(root):
    wb = Workbook()
    wb.remove(wb.active)
    build(wb, root)
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    check = load_workbook(buffer)
    assert check.active.title == "总览"
    assert sum(len(ws._charts) for ws in check) == 2
    assert (
        check["主试验"].max_row == 112
        and check["核账"].max_row == 268
        and check["逐年表现"].max_row == 1084
    )
    assert not any(c.data_type == "e" for ws in check for row in ws for c in row)
    print(check.sheetnames, len(buffer.getvalue()))
    return buffer.getvalue()


def publish(root):
    assert (
        __debug__
        and root.resolve().parent == P.resolve().parent
        and root.name.isdigit()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    assert seal(P)[0] == PARENT and (root / "README.md").exists()
    assert seal(Q)[0] == PIN31
    for folder in (P, Q, root):
        for key, h in json.loads((folder / "design.json").read_bytes())[
            "sources"
        ].items():
            assert digest(folder / "source" / key) == h
    assert not (root / "source/report_final").exists()
    (root / "source/report_final").mkdir()
    shutil.copyfile(__file__, root / "source/report_final/dynamic_report.py")
    book = root / "CSI300_dynamic.xlsx"
    data = workbook(root)
    with book.open("xb") as stream:
        stream.write(data)
    files = {
        str(f.resolve().relative_to(root.resolve().parent)): f
        for path in (P, Q, root)
        for f in sorted(path.rglob("*"))
        if f.is_file() and "tmp" not in f.relative_to(path).parts
    }
    assert all(not f.is_symlink() for f in files.values())
    manifest = root / "SHA256SUMS"
    with manifest.open("x") as stream:
        for k, f in files.items():
            print(digest(f), k, sep="  ", file=stream)
    export = Path("/mnt/data/cn_cross") / root.name
    export.mkdir(parents=True)
    pack = export / "CSI300_dynamic.zip"
    with ZipFile(pack, "x", ZIP_DEFLATED) as out:
        out.write(manifest, "SHA256SUMS")
        for key, path in files.items():
            out.write(path, key)
    with ZipFile(pack) as z:
        assert z.testzip() is None and len(z.namelist()) == len(files) + 1
        for item in z.read("SHA256SUMS").decode().splitlines():
            sha, name = item.split("  ", 1)
            assert sha256(z.read(name)).hexdigest() == sha
    for source in (root / "README.md", book):
        with (export / source.name).open("xb") as f:
            f.write(source.read_bytes())
        assert digest(source) == digest(export / source.name)
    print(export, len(files), digest(pack))


if __name__ == "__main__":
    publish(Path(sys.argv[1]))
