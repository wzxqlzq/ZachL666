"""Side by side layer counts at matched first capital and risk budgets."""

from pathlib import Path
import sys
from studies.cn_cross.experiments.fill_report import publish, tab
from studies.cn_cross.experiments.drawdown import read
from studies.cn_cross.experiments.front_report import PORT, PERIOD, WEIGHT, KEY, LABEL
from studies.cn_cross.validation.front_shape import MODES
from studies.cn_cross.experiments.shape import PIN
from studies.manage import digest


def label(m):
    if m not in MODES:
        return LABEL[m]
    cap = int(m[2:])
    rest = (20 - cap) / (int(m[1]) - 1)
    suffix = "×3" if m[1] == "4" else ""
    return f"{m}  {cap}+{rest:.3g}{suffix} · " + ("分层" if m[0] == "L" else "统一")


def build(wb, root):
    assert digest(root.parent / "020/CSI300_front.zip") == PIN
    assert len(read(root / "controls.csv")) == 72

    def get(file):
        rows = read(root / "tables" / (file + ".csv"))
        for x in rows:
            if "mode" in x:
                x["plan"] = label(x["mode"])
            if "trial" in x:
                x.update(left=label(x["trial"]), right=label(x["base"]))
        return rows

    wb.properties.title = "首仓与层数分别如何影响夏普"
    m = {(x["case"], x["mode"], x["period"]): x for x in get("metrics")}
    rows = []
    for mode in MODES:
        a = m["D", mode, "all"]
        p = m["D", mode, "post"]
        rows.append(dict(**a, recent=p["sharpe"], recent_dd=p["drawdown"]))
    tab(
        wb,
        "主组合",
        "同一首仓比例，分两层或四层买入  |  R4_long 配10%移动退出",
        "每股总资金20%，总名义风险1%。加仓分配等额，表内四层金额仅展示三位有效数字。后段自2022年起。",
        rows,
        KEY + WEIGHT + "rate/窗口过1/p",
        "B5",
    )
    points = []
    for cap in ["05", "10", "12", "15", "18"]:
        for p in ["all", "post"]:
            points.append(
                dict(
                    cap=int(cap) / 100,
                    period=p,
                    **{
                        g: m["D", g + cap, p]["sharpe"]
                        for g in ["U2", "L2", "U4", "L4"]
                    },
                )
            )
    points.sort(key=lambda x: x["period"])
    ws = tab(
        wb,
        "首仓曲线",
        "主组合的首仓与夏普",
        "全期和后段使用相同路径。图中首仓为资金上限。",
        points,
        "period/区间/t/16 cap/首仓上限/p/18 U2/两层统一/n/18 L2/两层分层/n/18 U4/四层统一/n/18 L4/四层分层/n/18",
    )
    from openpyxl.chart import LineChart, Reference

    for start, end, anchor, title in [
        (5, 9, "A17", "全期"),
        (10, 14, "A37", "2022年起"),
    ]:
        c = LineChart()
        c.width = 22
        c.height = 9
        c.title = title + " · 首仓上限与夏普"
        c.y_axis.title = "年化夏普"
        c.x_axis.title = "首仓资金上限"
        c.legend.position = "b"
        c.add_data(Reference(ws, min_col=3, max_col=6, min_row=start, max_row=end))
        c.set_categories(Reference(ws, min_col=2, min_row=start, max_row=end))
        from openpyxl.chart.series import SeriesLabel

        for j, s in enumerate(c.series):
            s.tx = SeriesLabel(v=ws.cell(4, 3 + j).value)
            s.graphicalProperties.line.solidFill = [
                "19527E",
                "009779",
                "B57E18",
                "923B76",
            ][j]
            s.graphicalProperties.line.width = 25500
            s.marker.symbol = ["circle", "square", "triangle", "diamond"][j]
            s.smooth = False
        c.y_axis.scaling.min = 0.70
        c.y_axis.scaling.max = 1.25
        ws.add_chart(c, anchor)
    tab(
        wb,
        "效果拆分",
        "分层止损  |  从四层均分到15/5",
        "首仓与层数贡献是两个改变顺序的平均，二者相加等于总差。区间为同一批60交易日分块样本的95%区间。",
        get("decomposition"),
        PORT
        + PERIOD
        + "total/总夏普差/n first/首仓贡献/n first_low/首仓下界/n first_high/首仓上界/n layers/层数贡献/n layers_low/层数下界/n layers_high/层数上界/n first2/两层首仓差/n first4/四层首仓差/n layers05/首仓5%层数差/n/17 layers15/首仓15%层数差/n/18 interaction/交互差/n interaction_low/交互下界/n interaction_high/交互上界/n",
    )
    tab(
        wb,
        "入围排名",
        "各组合的入围方案  |  全期回撤幅度≤30%",
        "按全期夏普降序。该表只含补充试验的20项配置。后段自2022年起。",
        [x for x in get("ranking") if x["universe"] == "all"],
        PORT + "rank/序号/i " + KEY + WEIGHT,
    )
    tab(
        wb,
        "完整绩效",
        "全部120户及两段表现",
        "入围按全期回撤。TW8海龟、两层18/2分层的全期回撤幅度略超30%。",
        list(m.values()),
        PORT
        + "plan/方案/t/29 "
        + PERIOD
        + "eligible/入围为1/i annual/年化/p sharpe/夏普/n drawdown/回撤/p vol/波动/p "
        + WEIGHT,
    )
    tab(
        wb,
        "成交与尾部",
        "成交与风险预算使用",
        "首仓按执行预算权益计算，累计与已平仓损益按首仓信号时净资产计算。",
        get("trades"),
        PORT
        + "plan/方案/t/29 firstvalue/平均首仓/p firstrisk/首仓风险/p entries/持仓数/i fills/加仓笔数/i with_add/曾加仓/p reduced/曾减仓/p amount/累计投入/p risk/累计风险/p tail/最差5%均值/p/17 worst/最差一笔/p",
    )
    for f, n in [("effects", "配对比较"), ("references", "与旧方案比较")]:
        tab(
            wb,
            n,
            "夏普差  |  " + n,
            "研究方案减对照方案。60日配对循环分块5000次。与旧方案比较为看到本轮结果后追加的检验。",
            get(f),
            PORT
            + PERIOD
            + "left/研究方案/t/28 right/对照方案/t/28 sharpe/夏普差/n low60/下界/n high60/上界/n",
            "E5",
        )
    split = get("split")
    for x in split:
        x["plan"] = label(x["chosen"])
    tab(
        wb,
        "分段检验",
        "2017至2021年选定参数  |  2022年起延续回放",
        "前段按回撤幅度≤30%筛选后取最高夏普，后段在20项配置中排名。右侧为两种单开方式的后段夏普。",
        split,
        PORT
        + "plan/前段选定/t/29 pre/前段夏普/n pre_dd/前段回撤/p post/后段夏普/n post_dd/后段回撤/p rank/后段排名/i best/后段首位/t single/20%单开/n legacy/旧1%单开/n",
    )


if __name__ == "__main__":
    publish(Path(sys.argv[1]), "shape", build, 2)
