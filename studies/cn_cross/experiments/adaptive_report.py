"""Audit tables, paired matrix comparisons and verified local export."""

from pathlib import Path
from hashlib import sha256
from zipfile import ZipFile, ZIP_DEFLATED
from io import BytesIO
import sys
import json
import shutil
import numpy as np
from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import PatternFill
from studies.manage import digest, verify
from studies.cn_cross.experiments.adaptive import grid, label, ANCHORS
from studies.cn_cross.experiments.drawdown import read, INITIAL
from studies.cn_cross.experiments.adaptive_check import P, PIN35, seal
from studies.cn_cross.experiments.fill_report import tab
from studies.cn_cross.experiments.report import banner, TEAL, GRAY
from studies.cn_cross.experiments.pursuit_report import chart
from studies.cn_cross.experiments.replay import ROOT, CODE

RULE = dict(
    F="固定市值线",
    V="ATR%调整",
    T="方向效率调整",
    B="ATR%与趋势相加",
    W="低波动强趋势放宽",
)
ALIGN = dict(R="原买量", L="限至前收线", H="预留2个百分点")
SCENES = dict(
    normal="正常",
    double="成本翻倍",
    common="同删三股",
    pool="R4_long",
    tw8="TW8",
    reverse="代码倒序",
    trend="强趋势先买",
)
HEAD = "strategy/编号/t/18 "
TERMS = "booklabel/首仓及加仓/t/16 risklabel/主动预算/t centerlabel/市值中心/t signal/调节规则/t/23 guard/新增限制/t/20 "
PERF = "sharpe/全期夏普/n annual/年化/p drawdown/最大回撤/p post_sharpe/后段夏普/n post_drawdown/后段回撤/p "
TRADE = "peak/单股峰值/p effective/有效股数/n usage/平均仓位/p entries/首仓数/i adds/加仓数/i next_any/次日减仓/i trim_events/减仓事件/i turnover/双边年换手/n "


def desc(x):
    p = grid()[x["strategy"]]
    return dict(
        x,
        booklabel="18%＋2%" if p["entry"] == 18 else str(p["entry"]) + "%",
        risklabel="10%" if p["active"] else "无",
        centerlabel=str(p["center"]) + "%",
        signal=RULE[p["rule"]],
        guard=ALIGN[p["align"]],
    )


def color(ws, region):
    ws.conditional_formatting.add(
        region,
        ColorScaleRule(
            start_type="min",
            start_color="F5C4A0",
            mid_type="percentile",
            mid_value=50,
            mid_color="F9F9F7",
            end_type="max",
            end_color="6EC4AB",
        ),
    )


def build(root):
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = "沪深300 · 首仓额度与波动及趋势调仓"
    wb.properties.creator = "cn_cross"

    def get(s):
        return read(P / (s + ".csv"))

    ranked = get("ranked")
    rows = {x["strategy"]: desc(x) for x in ranked}
    stress = get("stress_summary")
    smap = {x["strategy"]: x for x in stress}
    supplemental = read(root / "supplement.csv")
    for k in {x["strategy"] for x in supplemental}:
        z = {x["scenario"]: x for x in supplemental if x["strategy"] == k}
        smap[k] = dict(
            double_sharpe=z["double"]["sharpe"],
            reverse_sharpe=z["reverse"]["sharpe"],
            worst=min(float(y["sharpe"]) for y in z.values()),
            maxdd=min(float(y["drawdown"]) for y in z.values()),
        )
    shortlist = json.loads((root / "highlights.json").read_bytes())
    keys = list(shortlist["keys"])
    focus = []
    for k in keys:
        y = smap[k]
        focus.append(
            dict(
                rows[k],
                role=shortlist["keys"][k],
                double=y["double_sharpe"],
                reverse=y["reverse_sharpe"],
                worst=y["worst"],
                worstdd=y["maxdd"],
            )
        )
    ws = tab(
        wb,
        "总览",
        "沪深300  /  首仓资金上限与持仓市值上限",
        "2017年1月3日至2026年12月16日 · 2022年起为后段 · 全期日末最大回撤幅度不超过30%，按全期夏普排序。此页为代表性方案。",
        focus,
        "role/用途/t/21 "
        + HEAD
        + PERF
        + "double/双倍成本/n reverse/代码倒序/n worst/最低夏普/n worstdd/最深回撤/p peak/单股峰值/p next_any/次日减仓/i trim_events/减仓事件/i "
        + TERMS,
        "C5",
    )
    for cell in ws[5]:
        cell.fill = PatternFill("solid", fgColor="D8F1E6")
    for n, t in enumerate(shortlist["notes"], 6 + len(keys)):
        banner(ws, n, 11, t, TEAL if n == 6 + len(keys) else GRAY, 11, 29)
    for field, title in [("sharpe", "首仓与上限"), ("next_any", "次日减仓")]:
        data = []
        for e in (18, 20, 22, 23, 24, 25, 26, 28, 30):
            item = dict(name="18%＋2%" if e == 18 else str(e) + "%")
            for suffix in "NA":
                for c in (25, 26, 28, 30):
                    item[suffix + str(c)] = rows[label(str(e) + suffix, c)][field]
            data.append(item)
        fmt = "n" if field == "sharpe" else "i"
        ws = tab(
            wb,
            title,
            "固定市值线  /  "
            + ("全期夏普" if field == "sharpe" else "首仓成交后下一交易日就减仓的次数"),
            "左四列无额外风险预算，右四列启用10%主动预算。均沿用原买量，收盘超过市值线后次日按前收估算减至线下2个百分点。",
            data,
            "name/首仓/t/18 "
            + " ".join(
                s
                + str(c)
                + "/"
                + ("无预算" if s == "N" else "主动")
                + str(c)
                + "%/"
                + fmt
                + "/16"
                for s in "NA"
                for c in (25, 26, 28, 30)
            ),
            "B5",
        )
        if field == "sharpe":
            color(ws, "B5:I13")
    matrix = []
    for b in ANCHORS:
        for c in (25, 26):
            for a in "RLH":
                x = desc(rows[label(b, c, "F", a)])
                row = {
                    k: x[k] for k in ["booklabel", "risklabel", "centerlabel", "guard"]
                }
                for m in "FVTBW":
                    y = rows[label(b, c, m, a)]
                    row[m] = y["sharpe"]
                    row["count" + m] = y["next_any"]
                matrix.append(row)
    ws = tab(
        wb,
        "自适应矩阵",
        "同一首仓、中心和买入办法  /  五种持仓规则",
        "单行从左至右为固定市值线、ATR%、趋势、两项相加和限定放宽。右五列按相同规则给出次日减仓次数。",
        matrix,
        "booklabel/首仓/t risklabel/预算/t centerlabel/中心/t guard/买入规则/t/20 F/固定/n V/波动/n T/趋势/n B/两项相加/n W/限定放宽/n countF/固定次数/i countV/波动次数/i countT/趋势次数/i countB/相加次数/i countW/放宽次数/i",
        "E5",
    )
    color(ws, "E5:I28")
    table = [dict(x, name=(RULE | ALIGN)[x["category"]]) for x in get("aggregates")]
    tab(
        wb,
        "配对结论",
        "控制其他因素，比较修改一项的夏普差",
        "前四行与同设置的固定线比，末两行与未对齐买量比。零差计为相同。后段为2022年起。相同路径可能由多组参数产生，不能作为独立样本。",
        table,
        "name/改动/t/24 count/配对总数/i wins/全期改善/i both/全期与后段均改善/i/22 unchanged/不变/i mean/平均夏普差/n median/中位差/n post/后段平均差/n early/次日减仓次数差/n/18 events/减仓事件差/n/17",
        "B5",
    )
    tab(
        wb,
        "全期排名",
        "184项主试验  /  回撤达标后按全期夏普排序",
        "后段为2022年起。相同净值列是逐日权益完全相同的首个编号。风险峰值估算现价到有效止损的距离。",
        [rows[k] for k in rows],
        HEAD
        + TERMS
        + "eligible/合格/i "
        + PERF
        + TRADE
        + "pre_sharpe/前段夏普/n rank_post/后段排名/i heatmax/风险峰值/p t0/回撤起点/t t1/谷底/t back/收复日/t omit_min/删一年最低/n/18 identical/相同净值/t/18",
        "B5",
    )
    tab(
        wb,
        "六种压力",
        "再撮合  /  强趋势优先和代码逆序只改变同日首仓次序",
        "各场景独立运行。最低夏普及最深回撤覆盖正常及六个压力场景。正常对照组与入选方法使用同样的压力。",
        stress,
        HEAD
        + "normal_sharpe/正常夏普/n normal_drawdown/正常回撤/p normal_post_sharpe/后段夏普/n "
        + " ".join(
            f"{k}_sharpe/{SCENES[k]}/n/16"
            for k in ("double", "common", "pool", "tw8", "reverse", "trend")
        )
        + " worst/最低夏普/n maxdd/最深回撤/p wins/压力赢原版数/i/18 reference/原版/t/18",
        "B5",
    )
    long = [dict(desc(x), setting=SCENES[x["scenario"]]) for x in get("stress")]
    tab(
        wb,
        "压力明细",
        "每种情景单独从初始现金重新回放",
        "同删三股统一剔除600938、600025和601669，不补位。替换名单仍沿用同一段市场历史。",
        long,
        HEAD
        + "setting/情景/t/18 "
        + PERF
        + TRADE
        + "heatmax/风险峰值/p entry_eff/入场效率/n entry_atr_pct/入场ATR占比/p/18",
        "C5",
    )
    category = dict(
        orig="上轮25%对照", signal="同买量规则下的固定线", entry="同市值线下的原买量"
    )
    tab(
        wb,
        "夏普差异",
        "60日循环区块配对重抽5000次  /  95%区间",
        "同一对照可能属于多种口径。同时带按不同编号组合的最大绝对中心化差构造，未校正历史多轮搜索。回撤差为正代表变浅。",
        [dict(x, meaning=category[x["kind"]]) for x in get("matched")],
        HEAD
        + "reference/对照/t/18 meaning/配对规则/t/28 delta/夏普差/n low/单项下限/n high/单项上限/n sim_low/同时下限/n sim_high/同时上限/n post_sharpe/后段差/n annual/年化差百分点/d/17 drawdown/回撤差百分点/d/17 next_any/次日减仓差/i trim_events/减仓事件差/i",
        "C5",
    )
    tab(
        wb,
        "风险与减仓",
        "仓位、买入冲突与后续走势",
        "日末超限指实际持仓超过当日动态线。次日按市场交易日统计，市值和预算同时触发只计一次。加权涨幅为减仓开盘至其后第20个交易日。",
        list(rows.values()),
        HEAD
        + "capavg/平均上限/p capmin/最低上限/p capmax/最高上限/p capdays/超限天数/i over25/超25%天数/i over30/超30%天数/i heatmax/风险峰值/p breach/超预算日/i align_cuts/对齐缩量/i align_skips/其中归零/i entry_over/买入日超限/i next_cap/次日市值减/i next_budget/次日预算减/i next_any/次日合计/i next_rate/次日占比/p trim_events/减仓事件/i trim_n20/可观察笔数/i trim_wret20/加权涨幅/p",
        "B5",
    )
    tab(
        wb,
        "选股与成交",
        "同股同首仓日匹配  /  共同、新增与错过",
        "按净盈利对基准交易排序。前十覆盖按首仓占前收净值的权重交集计算，后验仅用于归因。金额含交易费用与期末持仓估值。",
        get("normal_attribution"),
        HEAD
        + "reference/对照/t/18 common/共同首仓/i new/新增/i lost/错过/i coverage/笔数覆盖/p size_coverage/权重覆盖/p top10_hit/前十命中/i top10_size/前十权重覆盖/p/18 common_pnl/共同差万元/w/19 new_pnl/新增万元/w/19 lost_pnl/错过差万元/w/19 delta_pnl/总差万元/w/19",
        "C5",
    )
    scope = {"all": "全部", "fixed": "固定线原买量", **RULE, **ALIGN}
    tab(
        wb,
        "分段验证",
        "仅截至2021年末选择参数，再跟踪后段",
        "前段按回撤不超过30%后夏普优先。后段沿用原仓位，按全部184条评分。全期赢家仅供比较。",
        [dict(x, label=scope.get(x["scope"], x["scope"])) for x in get("segments")],
        "label/范围/t/22 items/总数/i valid/全期合格/i winner/全期赢家/t/19 sharpe/全期夏普/n drawdown/全期回撤/p top_pre/前段入选/t/19 pre_sharpe/前段夏普/n later/后段夏普/n later_rank/后段排名/i later_base/对照后段夏普/n/18",
    )
    tab(
        wb,
        "逐年记录",
        "交易路径延续下的自然年表现",
        "2026年截至12月16日。删一年是从全期收益序列剔除当年，并未重跑现金账户。",
        get("years"),
        HEAD
        + "year/年份/t/16 ret/年内收益/p/20 sharpe/年内夏普/n/20 omit/删一年后的夏普/n/25",
    )

    def extra(s):
        return read(root / (s + ".csv"))

    subset = extra("supplement")
    info = {}
    for x in subset:
        k = x["strategy"]
        info.setdefault(k, {"strategy": k})[x["scenario"]] = x["sharpe"]
    for k in info:
        info[k].update(
            worstdd=min(float(r["drawdown"]) for r in subset if r["strategy"] == k),
            early=rows[k]["next_any"],
            post=rows[k]["post_sharpe"],
        )
    ws = tab(
        wb,
        "补充对照",
        "036  /  固定24%首仓与同设置下的调节方法",
        "追加复核未增加参数。最深回撤列为七条路径最深回撤。035和036中的共同路径逐日相同。",
        list(info.values()),
        HEAD
        + " ".join(f"{k}/{SCENES[k]}/n/16" for k in SCENES)
        + " post/正常后段夏普/n/17 worstdd/最深回撤/p early/次日减仓/i",
        "B5",
    )
    wb.move_sheet(ws, offset=6 - wb.index(ws))
    tab(
        wb,
        "补充明细",
        "036  /  相同压力条件补齐配对",
        "逐股风险、资金使用、买入冲突和减仓。无额外参数搜索。",
        [dict(desc(x), setting=SCENES[x["scenario"]]) for x in subset],
        HEAD
        + "setting/情景/t/18 "
        + PERF
        + TRADE
        + "heatmax/风险峰值/p next_cap/市值触发/i next_budget/风险触发/i",
        "C5",
    )
    gaplabel = dict(
        over="首仓高于线", same="两者相同", one="相差1个百分点", space="至少留2个百分点"
    )
    ws = tab(
        wb,
        "首仓间距",
        "72组固定线  /  首仓低于动态线多少",
        "按各配置合并笔数。18%加2%以首层18%计间距。组内同时包含不同资金、预算与市值档，均值不能解释为因果效应。",
        [dict(x, bandlabel=gaplabel[x["band"]]) for x in extra("gap_summary")],
        "bandlabel/间距/t/28 paths/配置数/i n/有后续交易日的首仓/i/23 cap/次日市值触发/i/19 risk/次日预算触发/i/19 either/去重次数/i avg/平均夏普/n/16",
        "B5",
    )
    wb.move_sheet(ws, offset=3 - wb.index(ws))
    tab(
        wb,
        "去重配对",
        "两侧净值同时去重后的结果",
        "按试验和对照的全期每日净值两侧同时去重。分母与原始配置口径不同。同一市场历史仍有大量交易重合。",
        [dict(x, name=(RULE | ALIGN)[x["code"]]) for x in extra("distinct_summary")],
        "name/改动/t/27 count/去重对数/i/18 up/改善对数/i/18 same/不变/i/15 avg/平均夏普差/n/22 median/中位夏普差/n/22",
        "B5",
    )
    tab(
        wb,
        "时段敏感性",
        "事后诊断  /  近两年和连续剔除两年",
        "2025年初至2026年12月16日另计。其余列在全期日收益中依次删除两年，保留原有交易和仓位。各列均为夏普，近段总收益除外。",
        extra("time"),
        HEAD
        + "recent/近段夏普/n recent_ret/近段总收益/p/17 minimum/删两年最低/n/17 "
        + " ".join(f"without{t}/删{t}至{t + 1}/n/18" for t in range(2017, 2026)),
        "B5",
    )
    audit = [
        dict(
            x,
            stage=stage,
            setting=SCENES[x["scenario"]],
            cash_error=format(float(x["max_error"]), ".3g"),
            line_error=format(float(x["max_line_error"]), ".3g"),
        )
        for stage, lines in [
            ("035", get("normal_audit") + get("stress_audit")),
            ("036", extra("audit")),
        ]
        for x in lines
    ]
    tab(
        wb,
        "核账",
        "交易重建与逐股上限  /  包含复算路径",
        "误差为元和持仓比例。按层计成交，以股日计上限核对项。开盘已有风险超标时不得增加新风险。",
        audit,
        "stage/编号/t/11 "
        + HEAD
        + "setting/场景/t/18 days/天数/i buys/买入/i sells/卖出/i cap_checks/逐股核对/i/18 cash_error/账差元/t/17 line_error/上限差/t/17 max_fund/最大买入额/p/17 max_buy_heat/买后风险峰值/p/17 align_cuts/买量对齐/i budget_cuts/预算缩量/i",
        "D5",
    )
    days = json.loads((P / "days.json").read_bytes())
    ix = [
        i for i, x in enumerate(days) if i == len(days) - 1 or x[:7] != days[i + 1][:7]
    ]
    monthly = [dict(day=days[i]) for i in ix]
    names = shortlist["curves"]
    with np.load(P / "normal_nav.npz") as data:
        for j, key in enumerate(names):
            nav = data["normal_" + key] / INITIAL
            dd = nav / np.maximum.accumulate(np.r_[1.0, nav])[1:] - 1
            for i, row in zip(ix, monthly, strict=True):
                row[f"v{j}"] = nav[i]
                row[f"d{j}"] = dd[i]
    ws = tab(
        wb,
        "月末曲线",
        "月末净值与回撤",
        "起始净值1。月末取截至当日的日频峰值，完整日频最大回撤见全期排名。",
        monthly,
        "day/日期/t/16 "
        + " ".join(f"v{j}/{t}/n/19" for j, t in enumerate(names.values()))
        + " "
        + " ".join(f"d{j}/{t}回撤/p/23" for j, t in enumerate(names.values())),
        "B5",
    )
    chart(ws, 2, 5, len(ix) + 4, "K4", "月末净值")
    chart(ws, 6, 9, len(ix) + 4, "K28", "月末回撤")
    wb.move_sheet(ws, offset=1 - wb.index(ws))
    wb.active = 0
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    z = load_workbook(buf)
    assert z.sheetnames == wb.sheetnames and sum(len(s._charts) for s in z) == 2
    assert not any(c.data_type == "e" for ws in z for row in ws for c in row)
    assert z["全期排名"].max_row == 188 and z["核账"].max_row == 396
    for r in z["全期排名"].iter_rows(min_row=5, values_only=True):
        for i, field in enumerate(
            ["sharpe", "annual", "drawdown", "post_sharpe", "post_drawdown"], 7
        ):
            assert abs(float(rows[r[0]][field]) - r[i]) < 1e-10
    print(z.sheetnames, len(buf.getvalue()))
    return buf.getvalue()


def publish(root):
    root = root.resolve()
    assert (
        __debug__
        and root.parent == ROOT.resolve()
        and root.name.isdigit()
        and (root / "README.md").is_file()
    )
    assert seal(P)[0] == PIN35
    for d in (P, root):
        assert (
            verify("cn_cross")
            == json.loads((d / "run.json").read_bytes())["references"]
        )
        for name, h in json.loads((d / "source.json").read_bytes())["sources"].items():
            assert digest(d / "source" / name) == h
    maintenance = (ROOT / "034").resolve()
    assert (
        json.loads((maintenance / "before.json").read_bytes())["roots"]
        == json.loads((maintenance / "after.json").read_bytes())["roots"]
    )
    content = build(root)
    archive = root / "source/experiments/adaptive_report.py"
    assert not archive.exists()
    shutil.copyfile(CODE / "experiments/adaptive_report.py", archive)
    book = root / "CSI300_adaptive.xlsx"
    with book.open("xb") as output:
        output.write(content)
    packed = {
        str(f.relative_to(root.parent)): f
        for d in (maintenance, P.resolve(), root)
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
    pack = export / "CSI300_adaptive.zip"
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
    publish(Path(sys.argv[1]))
