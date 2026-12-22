"""Summarize every parameter and matched one-factor comparison without hiding exclusions."""

from pathlib import Path
import sys
import json
from collections import defaultdict
from studies.cn_cross.experiments.fill_report import tab, chart, publish
from studies.cn_cross.experiments.drawdown import read
from studies.cn_cross.experiments.replay import CODE
from studies.cn_cross.strategies.split import G, MODES, DIAG, SINGLE
from studies.cn_cross.validation.split_stats import first

PORT = "case/名单与退出/t/27 "
PERIOD = "period/区间/t/14 "
KEY = "id/编号/t/14 strategy/资金%·风险%·止损N/t/34 "
PERF = "sharpe/夏普/n annual/年化/p drawdown/回撤/p "
POST = "post/后段夏普/n post_dd/后段回撤/p "
DIF = "sharpe/夏普差/n low60/下界/n high60/上界/n "
NAMES_GROUP = dict(
    grid="64档分层",
    grid20="64档中资金≤20%",
    layered="含补充的分层",
    two="双层含统一",
    two20="双层合计≤20%",
    single="单开对照",
    all="合并历史对照",
)


def label(m):
    if m == "FS100":
        return "无资金限额 · 1 · 2 单开"
    p = MODES[m]

    def nums(field, scale=1):
        return "/".join(f"{x * scale:g}" for x in p[field])

    rule = "分层" if p["layered"] else "单开" if len(p["caps"]) == 1 else "统一"
    if m in DIAG:
        rule = "固定定量"
    if m == "FLB":
        rule = "原逐层"
    return f"{nums('caps', 100)} · {nums('risks', 100)} · {nums('stops')} {rule}"


def orient(x):
    r = dict(x)
    if r["factor"] == "加仓止损":
        r.update(
            change="2N→1N",
            sharpe=-float(r["sharpe"]),
            low60=-float(r["high60"]),
            high60=-float(r["low60"]),
        )
    return r


def build(wb, root):
    def get(table):
        return read(root / "tables" / (table + ".csv"))

    wb.properties.title = "首仓和加仓的独立上限与止损 · 沪深300"
    metrics = {(x["case"], x["mode"], x["period"]): x for x in get("metrics")}
    trades = {(x["case"], x["mode"]): x for x in read(root / "trades.csv")}
    cost = {(x["case"], x["mode"]): x for x in get("cost")}
    pairs = {(x["case"], x["trial"], x["base"], x["period"]): x for x in get("pairs")}

    def detailed(x):
        m = x["mode"]
        k = x["case"]
        return dict(
            x,
            id=m,
            strategy=label(m),
            post=metrics[k, m, "post"]["sharpe"],
            post_dd=metrics[k, m, "post"]["drawdown"],
        )

    def compare(x):
        return dict(
            x,
            left=x["trial"],
            right=x["base"],
            trialplan=label(x["trial"]),
            baseplan=label(x["base"]),
        )

    summary = [
        dict(detailed(x), comparison=NAMES_GROUP[x["group"]])
        for x in get("ranking")
        if x["rank"] == "1"
    ]
    main = [x for x in summary if x["case"] == "D"]
    assert len(main) > 0
    ws = tab(
        wb,
        "主组合",
        "R4_long 配 10% 移动退出 · 回撤幅度≤30%后的最高全期夏普",
        "每行仅在指定范围内比较。资金和风险为首仓及加仓上限，止损为初始ATR的倍数。后段从2022年起。",
        main,
        "comparison/比较范围/t/22 "
        + KEY
        + "sharpe/全期夏普/n post/后段夏普/n annual/年化/p drawdown/最大回撤/p post_dd/后段回撤/p count/入围数量/i rate/滚动过1/p",
        "D5",
    )
    chart(ws, "不同范围首位方案的夏普", 4, 5, len(main) + 4, 1, "A15")
    tab(
        wb,
        "六组合",
        "三套名单与两种退出 · 各范围首位",
        "原逐层采用上日权益，其他两层方案两项预算均锚定首仓信号权益。合并历史对照保留原1%单开。",
        summary,
        PORT
        + "comparison/比较范围/t/21 "
        + KEY
        + PERF
        + POST
        + "count/入围/i rate/三年过1率/p",
        "D5",
    )
    effects = []
    for x in get("factors"):
        if x["kind"] == "main":
            r = orient(x)
            axis = [
                "首仓资金",
                "加仓资金",
                "首仓风险",
                "加仓风险",
                "首仓止损",
                "加仓止损",
            ].index(x["factor"])
            vals = []
            for m in G:
                if m[axis + 1] == "0":
                    key = m[: axis + 1] + "1" + m[axis + 2 :]
                    vals.append(
                        (
                            float(metrics[x["case"], key, x["period"]]["sharpe"])
                            - float(metrics[x["case"], m, x["period"]]["sharpe"])
                        )
                        * (-1 if axis == 5 else 1)
                    )
            assert abs(sum(vals) / 32 - float(r["sharpe"])) < 1e-10
            r["wins"] = sum(y > 0 for y in vals)
            effects.append(r)
    tab(
        wb,
        "六项作用",
        "一次只动一个参数 · 每项32对其余参数完全相同的账户",
        "夏普差按表中箭头方向计算。收紧加仓止损按2N到1N显示，原始CSV按相反方向记录。全部参数格均参与，避免回撤筛选破坏配对。",
        effects,
        PORT
        + PERIOD
        + "factor/调整项/t change/变化/t/20 "
        + DIF
        + "wins/改善对数/i pairs/比较对数/i",
    )
    tab(
        wb,
        "两项交互",
        "两个参数同时提高有无额外效果 · 每组16套对照",
        "按原始CSV中的方向计算。交互差为两项都高减去两项单独提高，再加两项都低时的夏普。加仓止损的正方向为1N至2N。",
        [x for x in get("factors") if x["kind"] == "interaction"],
        PORT
        + PERIOD
        + "factor/两项参数/t/24 change/方向/t/34 "
        + DIF
        + "positive/正值对数/i pairs/对数/i",
    )
    for name, group in [("加仓增量", "increment"), ("分段评分", "factor_split")]:
        data = get(group)
        if group == "increment":
            for x in data:
                x["level"] = {
                    "全部": ["64对"] * 2,
                    "加仓资金": ["2%", "5%"],
                    "加仓风险": ["0.10%", "0.25%"],
                    "加仓止损": ["1N", "2N"],
                }[x["factor"]][int(x["bit"]) if x["bit"] != "-" else 0]
            tab(
                wb,
                name,
                "实际加仓路径减去同首仓不加仓路径",
                "首仓资金、风险和止损均相同。每个单开账户用作8个方案的对照。总效果包括后续现金竞争。",
                data,
                PORT
                + PERIOD
                + "factor/范围/t level/参数/t "
                + DIF
                + "positive/改善对数/i n/比较对数/i",
            )
        else:
            tab(
                wb,
                name,
                "每组在64档中先选参数，再看后段夏普",
                "前段指2017至2021年。逐年评分按每年开始前的全部数据筛选，拼接所选原路径当年收益。未模拟换仓成本与持仓衔接。",
                data,
                PORT
                + "chosen/前段选定/t pre_sharpe/前段夏普/n pre_drawdown/前段回撤/p post_rank/后段排名/i post_sharpe/后段夏普/n post_annual/后段年化/p post_drawdown/后段回撤/p exp_sharpe/逐年评分/n exp_annual/评分年化/p exp_drawdown/评分回撤/p "
                + " ".join(f"chosen_{y}/{y}选定/t" for y in range(2022, 2027)),
            )
    tab(
        wb,
        "配对明细",
        "主组与同首仓不加仓逐一比较",
        "各路径独立执行。全期和后段分别列出配对夏普差与95%区间。回撤差为正表示回撤变浅。",
        [compare(x) for x in pairs.values() if x["trial"] in G and x["base"] in SINGLE],
        PORT
        + PERIOD
        + "left/两层编号/t right/单开编号/t trialplan/两层参数/t/33 "
        + DIF
        + "annual/年化差百分点/d/17 drawdown/回撤差百分点/d/17",
        "E5",
    )
    stop = []
    for k in "ABCDEF":
        for base in ["P22", "H22"]:
            for dist in ["21", "31", "32"]:
                m = base[0] + dist
                for p in ["all", "post"]:
                    net = pairs[k, m, base, p]
                    sell = pairs[k, "X" + m, base, p]
                    size = pairs[k, m, "X" + m, p]
                    assert (
                        abs(
                            float(net["sharpe"])
                            - float(sell["sharpe"])
                            - float(size["sharpe"])
                        )
                        < 1e-10
                    )
                    stop.append(
                        dict(
                            compare(net),
                            exit=sell["sharpe"],
                            qty=size["sharpe"],
                            unified=pairs[k, "U" + m, "U" + base, p]["sharpe"],
                        )
                    )
    tab(
        wb,
        "止损拆分",
        "起点均为2N和2N · 先换止损，再按实际止损定量",
        "固定2N定量时只改变卖点规则，路径与现金仍会变化。该诊断可能超过原风险预算。两项差额相加等于分层总变化。",
        stop,
        PORT
        + PERIOD
        + "trialplan/资金%·风险%·止损N/t/34 exit/先换止损/n qty/再改定量/n "
        + DIF
        + "unified/统一总变化/n",
    )
    ranks = [detailed(x) for x in get("ranking") if x["group"] == "all"]
    tab(
        wb,
        "合格排名",
        "全期回撤幅度≤30% · 含单开与历史基准",
        "排除固定2N定量诊断。逐层预算百分比均为单股买入时上限。FLB按上日权益，M22锚定首仓信号权益。",
        ranks,
        PORT
        + "rank/名次/i "
        + KEY
        + PERF
        + POST
        + "rate/窗口过1/p budget/预算合计/p risk/风险合计/p",
        "D5",
    )
    ws = wb["合格排名"]
    for j, r in enumerate(ranks, 5):
        if r["mode"] == "FS100":
            ws.cell(j, 11).value = "无上限"
    full = [detailed(x) for x in metrics.values() if x["period"] == "all"]
    tab(
        wb,
        "全部路径",
        "每项参数的全期及后段表现 · 含未达标及诊断路径",
        "回撤标志为1只代表回撤通过。诊断标志为1的路径不参与排名。开盘价、跳空与费用都会影响实际损失。",
        full,
        PORT
        + KEY
        + "eligible/回撤通过/i diagnostic/诊断/i "
        + PERF
        + POST
        + "vol/年化波动/p total/累计收益/p rate/窗口过1率/p",
        "D5",
    )
    trading = [
        dict(
            detailed(x),
            cost_sharpe=cost[k, m]["sharpe"],
            cost_dd=cost[k, m]["drawdown"],
            cost_ann=cost[k, m]["annual"],
        )
        for (k, m), x in trades.items()
    ]
    tab(
        wb,
        "资金与风险",
        "资金使用、约束与分散度 · 全期",
        "首仓、加仓各自仅统计正成交，分母为对应执行预算。主导比例指名义风险上限比资金上限更紧或相等。拒单率按进入开盘买入计算的申请统计。",
        trading,
        PORT
        + KEY
        + "first_weight/首仓投入/p first_risk/首仓风险/p first_bind/首仓风险主导/p/17 add_weight/加仓投入/p add_risk/加仓风险/p add_bind/加仓风险主导/p/17 first_count/首仓数/i add_count/加仓数/i with_add/成功加仓占比/p/17 reduced/曾减仓/p reject/首仓拒单/p add_reject/加仓拒单/p usage/平均仓位/p effective/有效持股/n peak/单股峰值/p",
        "D5",
    )
    tab(
        wb,
        "尾部与成本",
        "已平仓尾部、归属盈亏与成本压力",
        "按实际成交额额外扣除单边10个基点，固定原成交，未重算仓位。最差5%为已平仓净损益相对首仓信号权益的均值。",
        trading,
        PORT
        + KEY
        + "tail/最差5%均值/p/17 worst/最差持仓/p first_pnl/首仓万元/w add_pnl/加仓万元/w fees/佣金万元/w annual_turnover/年成交倍数/n cost_sharpe/压力夏普/n cost_ann/压力年化/p cost_dd/压力回撤/p",
        "D5",
    )


def view(root):
    data = defaultdict(dict)
    t = {(x["case"], x["mode"]): x for x in read(root / "trades.csv")}
    ix = {
        (x["case"], x["mode"], x["period"]): x
        for x in read(root / "tables/metrics.csv")
    }
    for k in "ABCDEF":
        for m in list(G) + list(SINGLE):
            r = ix[k, m, "all"]
            a = t[k, m]
            fields = [
                r["sharpe"],
                r["drawdown"],
                a["usage"],
                ix[k, m, "post"]["sharpe"],
                r["annual"],
                a["first_weight"],
                a["effective"],
                r["eligible"],
            ]
            data[k][m] = [round(float(x), 9) for x in fields]
        assert all(first(m) in data[k] for m in G)
    html = (CODE / "experiments/split_view.html").read_text(encoding="utf-8")
    assert html.count("__SPLIT_DATA__") == 1
    with (root / "atr-comparison.html").open("x", encoding="utf-8") as file:
        file.write(
            html.replace("__SPLIT_DATA__", json.dumps(data, separators=(",", ":")))
        )


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    view(folder)
    publish(folder, "split", build, 1)
