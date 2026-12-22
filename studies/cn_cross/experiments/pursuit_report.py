"""Reviewable screening decisions, cash replays, stress diagnostics and monthly curves."""

from pathlib import Path
import json
import sys
from studies.cn_cross.experiments.report import banner, TEAL, GRAY
from studies.cn_cross.validation.metrics import sharpe
from studies.cn_cross.validation.pyramid_stats import resample
from studies.cn_cross.experiments.funding import exclusive
import numpy as np
from openpyxl.chart import LineChart, Reference
from studies.cn_cross.experiments.fill_report import tab, publish
from studies.cn_cross.experiments.pursuit_near import PROBE
from studies.cn_cross.strategies.pursuit import PLANS, portfolios
from studies.cn_cross.experiments.drawdown import read, INITIAL

MAP = {"B": "cap80", "D": "R4_long", "F": "TW8"}
GROUPS = dict(
    All="全部",
    Single="单账户",
    Dual="均有资金上限",
    Cap20="预算不超过20%",
    Added="保留加仓",
    SimpleAdd="单账户加仓",
    NoAdd="只开首仓",
    Blend="分账户",
    BlendCap="分账户双限",
    Trigger="原触发对照",
)
SEQ = portfolios()
BASIC = "strategy/编号/t/21 "
SPEC = "rule/策略与资金分配/t/60 "
PERF = "sharpe/全期夏普/n annual/年化/p drawdown/最大回撤/p post_sharpe/后段夏普/n post_drawdown/后段回撤/p "
TRADE = "effective/有效持股/n usage/平均仓位/p peak/单股峰值/p entries/首仓数/i adds/加仓数/i added/有加仓占比/p rate/三年窗过1/p "


def params(p):
    def fmt(key, m=1):
        return "/".join(f"{x * m:g}" for x in p[key])

    if p["legacy"]:
        desc = "无上限 · 1 · 2"
    else:
        desc = f"{fmt('caps', 100)} · {fmt('risks', 100)} · {fmt('stops')}"
    if len(p["caps"]) == 2:
        desc += f" {'分层' if p['layered'] else '统一'}{p['step']:g}N"
    return desc + " " + (f"移动{p['trail'] * 100:g}%" if p["trail"] else "20日低点")


def name(key, probe=False):
    if probe:
        case, mode = key.split("_")
        return MAP[case] + " " + params(PROBE[mode])
    parts = SEQ[key]
    if len({m for k, m in parts}) == 1:
        return "+".join(MAP[k] for k, m in parts) + " " + params(PLANS[parts[0][1]])
    return " + ".join(MAP[k] + " " + params(PLANS[m]) for k, m in parts)


def chart(ws, c1, c2, limit, anchor, title):
    c = LineChart()
    c.width = 25
    c.height = 11
    c.title = title
    c.legend.position = "b"
    c.add_data(
        Reference(ws, min_col=c1, max_col=c2, min_row=4, max_row=limit),
        titles_from_data=True,
    )
    c.set_categories(Reference(ws, min_col=1, min_row=5, max_row=limit))
    c.x_axis.tickLblSkip = 12
    for i, s in enumerate(c.series):
        s.graphicalProperties.line.solidFill = ["127C78", "E4932E", "2F5793", "9B477D"][
            i
        ]
        s.graphicalProperties.line.width = 24000
        s.smooth = False
    ws.add_chart(c, anchor)


def build(wb, root):
    wb.properties.title = "沪深300 · 加仓时点、退出与资金上限验证记录"
    src = root / "prior" / "search"

    def get(key):
        return read(src / (key + ".csv"))

    def tagged(x, probe=False):
        return dict(x, rule=name(x["strategy"], probe))

    rank = get("tables/ranking")
    selected = read(root / "prior/decision.csv")
    primary = {x["strategy"]: x for x in get("scores")}
    winners = [
        dict(tagged(x), scope=GROUPS[x["group"]]) for x in rank if x["rank"] == "1"
    ]
    tab(
        wb,
        "初筛结论",
        "242项历史配置 · 最大回撤幅度≤30%后取最高全期夏普",
        "B为cap80，D为R4_long，F为TW8。策略依次列资金上限%、名义风险%、止损N和加仓门槛。后段为2022年起。",
        winners,
        "scope/筛选范围/t/22 "
        + BASIC
        + PERF
        + "count/入围/i tested/测试/i "
        + TRADE
        + SPEC,
        "C5",
    )
    stages = [
        ("027", "延后加仓", "同一首仓比较不加仓及四档触发间距。按周名单分别分析。"),
        ("027", "资金与止损", "比较资金上限、每笔风险、两层不同止损与多种移动退出。"),
        ("027", "分账户", "等额本金分别撮合，不做日常再平衡。同股合并计算持仓集中度。"),
        (
            "027",
            "回顾性分段",
            "仅使用前段择优，再评估延续至2022年后的表现。滚动选取不模拟实际换仓。",
        ),
        (
            "028",
            "独立压力回放",
            "冻结18个候选，重放正常、双倍成本、去第一贡献股、去前三贡献股。",
        ),
        ("029", "追加诊断", "另测11%、12%、13%移动退出及资金上限，原排名不变。"),
    ]
    tab(
        wb,
        "过程记录",
        "三次独立编号 · 预设筛选与追加诊断分开",
        "每轮计划、源码、输入哈希、每段净值和详细检查均见复现包。",
        [dict(run=n, title=t, why=w) for n, t, w in stages],
        "run/编号/t/12 title/阶段/t/22 why/验证内容/t/93",
    )
    tab(
        wb,
        "压力检验",
        "固定初筛名单重新下单 · 18个候选",
        "额外成本同时改变滑点和佣金，去股后按新现金路径重新下单。压力通过仅为辅助判断。",
        selected,
        BASIC
        + "base_sharpe/正常夏普/n base_drawdown/正常回撤/p base_post_sharpe/后段夏普/n double_sharpe/双倍夏普/n double_drawdown/双倍回撤/p drop1_sharpe/去一夏普/n drop1_drawdown/去一回撤/p drop3_sharpe/去三夏普/n drop3_drawdown/去三回撤/p top3/剔除顺序/t/39 robust/压力通过/i/14",
        "B5",
    )
    zones = read(root / "near.csv")
    for x in zones:
        x["book"] = MAP[x["case"]]
        x["method"] = params(PROBE[x["rule"] + "T12"]).split(" 移动")[0]
    tab(
        wb,
        "退出邻域",
        "追加诊断 · 11%、12%、13%移动退出",
        "同一行保持资金上限、风险、止损和加仓门槛不变。最大回撤以负值列示。",
        zones,
        "book/周名单/t/16 method/资金%·风险%·止损N及门槛/t/36 "
        + " ".join(
            f"sharpe{j}/{j}%夏普/n drawdown{j}/{j}%回撤/p post_sharpe{j}/{j}%后段夏普/n/16"
            for j in (11, 12, 13)
        )
        + " minimum/最低夏普/n worst/最深回撤/p",
    )
    probe = sorted(
        (tagged(x, True) for x in read(root / "scores.csv")),
        key=lambda x: (-int(x["eligible"]), -float(x["sharpe"])),
    )
    tab(
        wb,
        "追加明细",
        "66个参数配置 · 6个共同对照及60个新增",
        "按回撤合格在前、全期夏普降序展示。该表单独记录看过初筛后新增的探索。",
        probe,
        BASIC + SPEC + "eligible/合格/i " + PERF + TRADE,
        "C5",
    )
    for xn, xr, flag in [
        ("追加压力", root, True),
        ("初筛压力明细", root / "prior", False),
    ]:
        stress = [
            dict(
                tagged(x, flag),
                scenario_name=dict(
                    normal="正常",
                    base="正常",
                    drop1="去一只",
                    drop3="去三只",
                    double="成本翻倍",
                )[x["scenario"]],
            )
            for x in read(xr / "stress.csv")
        ]
        tab(
            wb,
            xn,
            xn + " · 独立现金账户",
            "剔除顺序按正常成本下的全期股票净贡献，含期末市值及红利。仅用于事后依赖度判断。",
            stress,
            BASIC
            + "scenario_name/情景/t "
            + PERF
            + TRADE
            + "excluded/剔除股票/t/42 "
            + SPEC,
            "C5",
        )
    tab(
        wb,
        "首轮完整结果",
        "242项原始排名 · 含回撤超限记录",
        "FS是信号日风险1%的旧单开。分账户为期初等额，此后不转移资金。滚动达标为完整756日窗口夏普大于1。",
        sorted(
            map(tagged, primary.values()),
            key=lambda x: (-int(x["eligible"]), -float(x["sharpe"])),
        ),
        BASIC
        + SPEC
        + "eligible/合格/i "
        + PERF
        + TRADE
        + "pre_sharpe/前段夏普/n winner/最大贡献股/t/16 max_profit/首位万元/w sum_top3/前三万元/w reject/现金拒单率/p",
        "B5",
    )

    tab(
        wb,
        "加仓配对",
        "首轮 · 保持首仓一致，仅调整加仓条件",
        "各数值为试验减对照，回撤差为正表示回撤变浅。收益、仓位、加仓占比和回撤差以百分点计。",
        get("tables/steps"),
        BASIC
        + "base/对照/t/18 sharpe/夏普差/n low60/区间下限/n high60/区间上限/n post_sharpe/后段夏普差/n annual/年化差/d drawdown/回撤差/d added/加仓占比差/d usage/仓位差/d",
        "C5",
    )
    walk = [
        dict(x, stage="按前五年" if x["period"] == "fixed" else x["period"])
        for x in get("tables/walk")
        if x["period"] != "joined"
    ]
    tab(
        wb,
        "分年选择",
        "初筛 · 回到上年末再选择",
        "仅依据此前数据在242条路径择优，保留既有仓位。后段排名按该行评估窗口，不筛选回撤。基准为B_FS。",
        walk,
        "stage/模拟选择/t train_end/截至/t start/开始/t end/结束/t eligible/训练合格/i chosen/当时入选/t/20 pre_sharpe/训练夏普/n pre_drawdown/训练回撤/p post_sharpe/评估夏普/n post_rank/评估排名/i post_total/区间收益/p post_drawdown/区间回撤/p base_sharpe/基准夏普/n",
        "C5",
    )
    tab(
        wb,
        "初筛差异",
        "初筛 · 相对原10%移动退出基准的夏普差",
        "日收益按60日循环区块配对5000次。95%同时区间只覆盖本轮241项相对基准的比较。",
        get("tables/bands"),
        "trial/策略/t/20 base/对照/t sharpe/夏普/n base_sharpe/对照夏普/n delta/夏普差/n low60/单项下限/n high60/单项上限/n sim_low/同时下限/n sim_high/同时上限/n",
    )
    days = json.loads((src / "inputs.json").read_bytes())["days"][120:]
    years = np.array([int(d[:4]) for d in days])
    dates = [
        i for i, d in enumerate(days) if i + 1 == len(days) or d[:7] != days[i + 1][:7]
    ]
    views = [dict(day=days[i]) for i in dates]
    curves = ["B_C30R100T12", "B_C22R100T12", "B_F20T12", "B_FS"]
    labels = ["30%单开", "22%单开", "18%＋2%", "旧10%"]
    annual = []
    tracks = {}
    summary = []
    probemap = {x["strategy"]: x for x in probe}
    for key, x in (primary | probemap).items():
        path = (root if key in probemap else src) / "daily" / (key + ".npz")
        with np.load(path) as data:
            nav = data["nav"] / INITIAL
        r = np.diff(np.r_[1.0, nav]) / np.r_[1.0, nav[:-1]]
        dd = nav / np.maximum.accumulate(np.r_[1.0, nav])[1:] - 1
        assert len(nav) == len(days)
        assert (
            abs(sharpe(r) - float(x["sharpe"])) < 1e-10
            and abs(dd.min() - float(x["drawdown"])) < 1e-10
        )
        if key in probemap:
            tracks[key] = r
        omit = []
        for y in range(2017, 2027):
            rg = r[years == y]
            rem = sharpe(r[years != y])
            annual.append(
                dict(
                    strategy=key,
                    year=str(y),
                    ret=np.prod(1 + rg) - 1,
                    sharpe=sharpe(rg),
                    omit=rem,
                )
            )
            omit.append(rem)
        if key in curves:
            j = curves.index(key)
            for row, i in zip(views, dates, strict=True):
                row["v" + str(j)] = nav[i]
                row["d" + str(j)] = dd[i]
        if key in curves + ["B_FST12", "B_NT12", "B_F10T12", "B_C25R100T12"]:
            b = int(dd.argmin())
            t = int(nav[: b + 1].argmax())
            rec = np.where(nav[b:] >= nav[t])[0]
            target = (
                next(z for z in selected if z["strategy"] == key)
                if key == "B_FS"
                else None
            )
            stats = {
                z["scenario"]: z
                for z in read(root / "stress.csv")
                if z["strategy"] == key
            }
            summary.append(
                dict(
                    x,
                    db=days[t],
                    trough=days[b],
                    recover=days[b + rec[0]] if len(rec) else "未收复",
                    minimum=min(omit),
                    costly_post=target["double_post_sharpe"]
                    if target
                    else stats["double"]["post_sharpe"],
                    **{
                        scenario: target[scenario + "_sharpe"]
                        if target
                        else stats[scenario]["sharpe"]
                        for scenario in ("double", "drop3")
                    },
                )
            )
    ws = tab(
        wb,
        "主要候选",
        "沪深300  /  回撤30%内的高夏普候选",
        "按全期夏普排序，027与029有交集。首仓上限只约束建仓。单股峰值为持仓市值占净资产的历史最高比例。2026年统计至12月16日。",
        sorted(summary, key=lambda x: -float(x["sharpe"])),
        BASIC
        + PERF
        + "double/双倍夏普/n costly_post/后段双倍夏普/n/17 drop3/去三夏普/n peak/单股峰值/p effective/有效持股/n minimum/删一年最低夏普/n/18 db/回撤起点/t trough/谷底/t recover/收复日期/t "
        + TRADE.split("peak/单股峰值/p ")[1],
        "B5",
    )
    wb.move_sheet(ws, offset=-wb.index(ws))
    for j, t in enumerate(
        [
            "全期最高 B_C30R100T12，首仓资金上限30%，风险1%，2N止损，移动退出12%。",
            "兼顾分散的备选 B_C22R100T12。单股买入预算更低，后段和成本翻倍时夏普更高。",
            "保留加仓 B_F20T12。首仓18%，升2N后加2%，风险分别0.75%和0.10%，两层各2N止损。",
            "三者采用cap80周名单。追加诊断已看过同一段历史，需要用新增交易日跟踪。",
        ],
        14,
    ):
        banner(ws, j, 10, t, TEAL if j == 14 else GRAY, 11, 25)
    tab(
        wb,
        "分年表现",
        "全部302项不同配置 · 逐年收益和敏感性",
        "每个自然年沿用原仓位，2026年至12月16日。删一年仅从全期收益序列删除指定年份，未重跑。",
        sorted(annual, key=lambda x: (x["strategy"], x["year"])),
        BASIC
        + "year/年份/t ret/当年收益/p/19 sharpe/当年夏普/n/19 omit/删该年后夏普/n/22",
    )
    ws = tab(
        wb,
        "月末曲线",
        "月末净值与回撤  /  净值起点为1",
        "回撤相对截至当日的日末历史高点。图中只展示月末，日频最大回撤见主要候选。",
        views,
        "day/日期/t "
        + " ".join(f"v{i}/{t}/n/17" for i, t in enumerate(labels))
        + " "
        + " ".join(f"d{i}/{t}回撤/p/19" for i, t in enumerate(labels)),
        "B5",
    )
    chart(ws, 2, 5, len(views) + 4, "K4", "月末净值")
    chart(ws, 6, 9, len(views) + 4, "K28", "月末距历史高点")
    comparison = diagnose(tracks, read(root / "intervals.csv"))
    tab(
        wb,
        "追加差异",
        "追加 · 同步抽取交易日比较夏普",
        "按20、60、120日区块配对5000次。同时带覆盖24组加仓对照，或120组对照。另列4组比较，只作探索。",
        comparison,
        BASIC
        + "reference/对照/t/21 block/区块天数/i delta/夏普差/n low/单项下限/n high/单项上限/n family/同时比较数/i sim_low/同时下限/n sim_high/同时上限/n",
    )
    for ws in wb:
        ws.sheet_view.tabSelected = ws == wb.worksheets[0]
    wb.active = 0


def diagnose(tracks, intervals):
    """Recheck the saved bootstrap and report sensitivity to selection and block length."""
    base = [(row["strategy"], row["reference"]) for row in intervals]
    additions = [
        (a, b) for a, b in base if a[2:4] in {"F0", "F1", "F2"} and b[2] == "N"
    ]
    extra = [
        ("B_C30R100T12", key) for key in ["B_C22R100T12", "B_C25R100T12", "B_F20T12"]
    ] + [("B_C22R100T12", "B_F20T12")]
    assert len(additions) == 24 and len(base) == 120
    out = []
    for length in (60, 20, 120):
        with exclusive():
            boots = dict(
                zip(
                    tracks,
                    resample(np.column_stack(list(tracks.values())), length),
                    strict=True,
                )
            )
        for pairs in (additions, base, extra):
            diffs = np.array([sharpe(tracks[a]) - sharpe(tracks[b]) for a, b in pairs])
            dist = np.array([boots[a] - boots[b] for a, b in pairs])
            bounds = np.quantile(dist, [0.025, 0.975], axis=1).T
            band = np.quantile(np.max(np.abs(dist - diffs[:, None]), axis=0), 0.95)
            if length == 60 and pairs is base:
                np.testing.assert_allclose(
                    bounds,
                    [[float(w["low"]), float(w["high"])] for w in intervals],
                    atol=1e-10,
                )
            for (a, b), diff, (lo, hi) in zip(pairs, diffs, bounds, strict=True):
                out.append(
                    dict(
                        strategy=a,
                        reference=b,
                        block=length,
                        delta=diff,
                        low=lo,
                        high=hi,
                        family=len(pairs),
                        sim_low=diff - band,
                        sim_high=diff + band,
                    )
                )
    return out


if __name__ == "__main__":
    publish(Path(sys.argv[1]), "pursuit", build, 2)
