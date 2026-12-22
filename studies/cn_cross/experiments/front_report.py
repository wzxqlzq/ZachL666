"""Workbook for the fixed campaign budget and independent risk checks."""

from pathlib import Path
import sys
from studies.cn_cross.experiments.drawdown import read
from studies.cn_cross.experiments.fill_report import tab, chart, publish
from studies.cn_cross.strategies.front import PRIMARY, MODES
from studies.cn_cross.validation.front_stats import LEGACY

PARTS = dict(E="5/5/5/5", T="8/6/4/2", H="10/5/3/2", K="12/4/2/2", B="15/5", S="20")
LABEL = {
    "FS100": "旧1% · 单开",
    "FP100": "旧1% · 等股数加仓",
    "limit050": "旧0.5% · 单股限20%",
}
for m in MODES:
    kind = {"U": "统一", "L": "分层"}[m[-2]] if m != "US" else "单开"
    LABEL[m] = f"{m}  {PARTS[m[-1]]} · {kind}"

PORT = "case/组合/t/27 "
PLAN = PORT + "plan/方案/t/27 "
PERIOD = "period/区间/t/14 "
KEY = "plan/资金上限与止损/t/27 sharpe/夏普/n recent/后段夏普/n annual/年化/p drawdown/最大回撤/p recent_dd/后段回撤/p "
WEIGHT = "effective/有效持股/n usage/平均仓位/p names/平均只数/n weight/第一权重/p weight3/前三权重/p largest/单股峰值/p "
PAIR = PORT + PERIOD + "left/研究方案/t/26 right/对照方案/t/26 "
CHANGE = "sharpe/夏普差/n low60/下界60/n high60/上界60/n annual/年化差百分点/d/17 drawdown/回撤差百分点/d/17 effective/有效持股差/n usage/仓位差百分点/d/17 low20/下界20/n high20/上界20/n low120/下界120/n high120/上界120/n "


def build(wb, root):
    def get(table, folder="tables"):
        rows = read(root / folder / (table + ".csv"))
        for x in rows:
            if "mode" in x:
                x["plan"] = LABEL[x["mode"]]
            if "trial" in x:
                x.update(left=LABEL[x["trial"]], right=LABEL[x["base"]])
        return rows

    wb.properties.title = "沪深300 · ATR双限、首仓与分层止损"
    metrics = get("metrics")
    ix = {(x["case"], x["mode"], x["period"]): x for x in metrics}

    def comparison(k, m):
        post = ix[k, m, "post"]
        return dict(
            **ix[k, m, "all"],
            recent=post["sharpe"],
            recent_dd=post["drawdown"],
            recent_annual=post["annual"],
        )

    overview = [comparison("D", m) for m in PRIMARY + LEGACY]
    ws = tab(
        wb,
        "主组合",
        "R4_long × 10%移动退出  |  总资金上限20%，总名义风险上限1%",
        "按预设首仓档位排列，最后三行为旧基准。全期回撤幅度≤30%才入围，后段指2022年起。分层保留未触发的早期仓位。",
        overview,
        KEY + "eligible/入围为1/i " + WEIGHT + "rate/窗口过1/p",
        "B5",
    )
    chart(ws, "主组合 · 全期及2022年起夏普", 2, 3, 4 + len(overview), 1, "A21")
    ranking = get("ranking")
    for u, name, caption in [
        ("primary", "固定预算排名", "仅对固定资金和风险上限的11档进行排名。"),
        (
            "all",
            "全部入围",
            "每组合27种双限和3种旧基准共同排序。Q与F为逐层固定风险，整笔上限随层数而异。",
        ),
    ]:
        tab(
            wb,
            name,
            "按全期夏普排名  |  " + name,
            caption + "后段不参与筛选。相同夏普仅表示在显示精度下接近。",
            [x for x in ranking if x["universe"] == u],
            PORT
            + "rank/组内排名/i count/组内入围/i "
            + KEY
            + "recent_annual/后段年化/p "
            + WEIGHT,
            "E5",
        )
    tab(
        wb,
        "全部路径",
        "各期绩效及分散度  |  180条路径",
        "Q每层名义风险0.25%，F每层0.5%。第一及前三权重以持股市值为分母，单股峰值以净资产为分母。入围按全期判断。",
        metrics,
        PLAN
        + PERIOD
        + "eligible/入围为1/i annual/年化/p sharpe/夏普/n drawdown/回撤/p vol/年波动/p total/累计/p "
        + WEIGHT
        + "hits/窗口过1/i windows/完整窗口/i rate/窗口过1率/p",
        "D5",
    )
    trades = get("trades")
    for m in trades:
        assert (
            abs(
                float(m["first_pnl"])
                + float(m["add_pnl"])
                + 1.0e7
                - float(ix[m["case"], m["mode"], "all"]["end"])
            )
            < 1e-5
        )
    tab(
        wb,
        "实际成交",
        "实际首仓与累计投入  |  仅统计已建仓持仓",
        "首仓占比以执行预算为分母。累计投入与累计风险以首次信号权益为分母。申请缩量率基于可成交首仓，现金拒单率含未建仓首单。",
        trades,
        PLAN
        + "entries/首仓数/i firstvalue/平均首仓/p firstrisk/首仓2N风险/p first_rbind/首仓风险主导/p/17 first_reduced/申请缩量率/p reject_rate/现金拒单率/p fills/加仓笔数/i with_add/有加仓占比/p legs/平均层数/n amount/累计投入/p risk/累计2N风险/p reduced/曾减仓占比/p",
        "C5",
    )
    tab(
        wb,
        "分层盈亏",
        "盈亏归属与已平仓尾部损失",
        "首仓和加仓盈亏含权息、费用和期末市值。尾部按各持仓净损益占首仓信号权益的比例，取最差5%已平持仓的均值。",
        trades,
        PLAN
        + "first_pnl/首仓万元/w add_pnl/加仓万元/w fees/佣金万元/w worst/最差一笔/p tail/最差5%均值/p/17 partial/部分退出次数/i/17",
        "C5",
    )
    tab(
        wb,
        "配对差",
        "研究方案减去对照方案  |  配对抽样5000次",
        "分块长度单位为交易日，列出夏普差95%区间。回撤为负值，回撤差为正代表回撤变浅。",
        get("effects"),
        PAIR + CHANGE,
        "E5",
    )
    tab(
        wb,
        "交互差",
        "分层止损是否随首仓提高而更有效",
        "先对每个首仓档计算分层减统一，再减去均分档分层减统一。正数表示该指标上的分层增量优于均分档。",
        get("interaction"),
        PAIR + CHANGE,
        "E5",
    )
    selection = get("selection", "robust")
    for x in selection:
        x["plan"] = LABEL.get(x["selected"], "无入围")
        for f in [
            "pre_sharpe",
            "pre_drawdown",
            "post_sharpe",
            "post_drawdown",
            "post_rank",
            "delta_ue",
            "delta_us",
        ]:
            if not x[f]:
                x[f] = "—"
            else:
                x[f] = str(round(float(x[f]), 3))
    tab(
        wb,
        "分段验证",
        "前段选定参数，后段延用仓位与参数",
        "主组仅按2017至2021年回撤幅度≤30%筛选并按夏普选一档。后段名次在全部11档中计算。回撤为小数。",
        selection,
        PLAN
        + "eligible_pre/前段入围/i pre_sharpe/前段夏普/t pre_drawdown/前段回撤/t post_sharpe/后段夏普/t post_drawdown/后段回撤/t post_rank/后段排名/t ue_sharpe/均分统一/n us_sharpe/单开/n delta_ue/较均分统一/t delta_us/较单开/t",
    )
    tab(
        wb,
        "轮流剔除",
        "主组合  |  逐一剔除各年收益",
        "在完整账户日收益中剔除指定年份后计算，不改变交易记录。2026年截至12月16日。",
        get("omit", "robust"),
        "left/研究方案/t/25 right/对照方案/t/25 year/剔除年份/t remaining/保留天数/i trial_sharpe/研究夏普/n base_sharpe/对照夏普/n delta/剔除后差/n full_delta/全期差/n change/差值变化/n",
    )
    ys = get("years")
    yearmap = {(x["case"], x["mode"], x["year"]): x["ret"] for x in ys}
    years = list(map(str, range(2017, 2027)))
    tab(
        wb,
        "分年收益",
        "各路径逐年净值变化",
        "各年承接上年实际仓位和净值。2026年仅至12月16日。",
        [
            dict(**x, **{y: yearmap[x["case"], x["mode"], y] for y in years})
            for x in metrics
            if x["period"] == "all"
        ],
        PLAN + " ".join(f"{y}/{y}/p" for y in years),
    )


if __name__ == "__main__":
    publish(Path(sys.argv[1]), "front", build, 1)
