"""Human-readable names for the 72 accounts and their paired comparisons."""

from pathlib import Path
import sys
from studies.cn_cross.experiments.drawdown import read
from studies.cn_cross.experiments.fill_report import tab, chart, publish

PORTFOLIO = {
    k: name + " · " + ("海龟" if k in "ACE" else "移动10%")
    for k, name in zip(
        "ABCDEF", ["cap80"] * 2 + ["R4_long"] * 2 + ["TW8"] * 2, strict=True
    )
}
POLICY = dict(
    A="A  1%不加",
    H="H  0.5%不加",
    Q="Q  0.25%不加",
    B="B  1% · 0.5N",
    C="C  0.5% · 0.5N",
    D="D  0.25% · 0.5N",
    E="E  0.5% · 1N",
    L="L  C保留初始止损",
    R="R  C整仓风险≤1%",
    S="S  B整仓风险≤1%",
    P="P  C按实得股数",
    O="O  C取消开盘过滤",
)
PORT = "portfolio/组合/t/25 "
BOOK = PORT + "policy/方案/t/24 "
PERIOD = "period/区间/t/14 "
SCORES = "annual/年化/p sharpe/夏普/n drawdown/最大回撤/p hits/达标窗口/i windows/全部窗口/i rate/达标率/p usage/平均仓位/p "


def named(rows):
    for r in rows:
        yield dict(
            **r, portfolio=PORTFOLIO[r["case"]], policy=POLICY.get(r.get("mode"), "")
        )


def build(wb, run):
    def get(name):
        return list(named(read(run / "tables" / (name + ".csv"))))

    metrics = get("metrics")
    stats = {(r["mode"], r["case"], r["period"]): r for r in metrics}
    top = []
    for k, portfolio in PORTFOLIO.items():
        row = dict(portfolio=portfolio)
        for m in "AHCL":
            for p in ("all", "post"):
                x = stats[m, k, p]
                row[m + p] = x["sharpe"]
                row[m + p + "dd"] = x["drawdown"]
        top.append(row)
    ws = tab(
        wb,
        "主要对照",
        "加仓和统一止损　|　夏普与回撤",
        "A为原1%单仓，H为0.5%单仓，C为0.5%首仓、每涨0.5N加仓并上移止损，L仅取消止损上移。每只股票最多四层。",
        top,
        PORT
        + "Hall/H全期/n Call/C全期/n Lall/L全期/n Aall/A全期/n Hpost/H后段/n Cpost/C后段/n Lpost/L后段/n Apost/A后段/n Hall_dd/H全期回撤/p Call_dd/C全期回撤/p Lall_dd/L全期回撤/p Aall_dd/A全期回撤/p".replace(
            "all_dd", "alldd"
        ),
    )
    chart(ws, "相同首仓风险下的全期夏普", 2, 4, 10, 1, "A13")
    for p, sheet in (("all", "全期账户"), ("post", "2022年起")):
        tab(
            wb,
            sheet,
            "72个组合的账户表现",
            "每个方案从2017年独立交易。2022年起承接2021年末权益和持仓。费用按万元，滑点计入买卖价格。",
            sorted(
                [r for r in metrics if r["period"] == p],
                key=lambda r: (r["case"], "ABCDEHQLRSPO".index(r["mode"])),
            ),
            BOOK
            + SCORES
            + "end/期末万元/w buys/开仓笔数/i partial/首笔缩量/i rejected/现金拒单/i added/加仓成交/i fixed/固定止损/i closed/平仓数/i fees/佣金万元/w worst5/最差5日/p worst20/最差20日/p passes/全部通过/i",
        )
    effects = sorted(get("effects"), key=lambda r: (r["pair"], r["period"], r["case"]))
    tab(
        wb,
        "配对比较",
        "将首仓风险和加仓效果分开",
        "组合内前一方案减后一方案。回撤差为正代表回撤收窄。夏普差区间用60日配对循环分块重抽5000次。",
        effects,
        PORT
        + PERIOD
        + "pair/比较/t sharpe/夏普差/n low/95%下界/n high/95%上界/n annual/年化差百分点/d/18 drawdown/回撤差百分点/d/18 usage/仓位差百分点/d/18 total/累计差百分点/d/18 direct/加仓层差百分点/d/19 other/第一层差百分点/d/19 rejected/拒单数差/i",
    )
    tab(
        wb,
        "风险和执行",
        "交易限制与风险　|　全期",
        "加仓后净风险取原始成交成本减统一止损价值，分母为首次信号权益。单笔实际亏损包含费用和跳空。",
        get("risk"),
        BOOK
        + "max_stock/单股峰值/p max_risk/加仓峰值风险/p/18 over/超1%次数/i max_loss/最重平仓亏损/p/19 loss1/亏超1%笔数/i episode/指定区间/p attempts/加仓尝试/i cash/现金不足/i fills/加仓成交/i part/加仓缩量/i down/低价加仓/i",
    )
    tab(
        wb,
        "分层贡献",
        "各层的真实净损益",
        "股数、权息和成本按持有前若干层的净额之差核算。按各账户区间期初权益计算贡献，后段计入上年持仓的损益变化。",
        get("layers"),
        BOOK
        + PERIOD
        + "layer/层数/i buys/区间买入/i amount/成交额万元/w/19 profit/净利万元/w/18 contribution/贡献百分点/d/18",
    )
    tab(
        wb,
        "固定赢家",
        "独立40个事件的同股同日匹配",
        "固定W4事件仅作事后标记。达50%时统计仍持有的账户及此前买入金额。净利按全部匹配持仓实际退出或期末计。",
        get("risk"),
        BOOK
        + "winners/同日进入/i held/达到时仍持有/i/18 winner_add/达到时已加仓/i/18 winner_amount/达到前买入万元/w/20 winner_profit/匹配净利万元/w/20",
    )
    tab(
        wb,
        "区间敏感性",
        "配对夏普差的95%区间",
        "主块60交易日。20和120日仅用于敏感性分析。重叠样本，未经多重比较校正。",
        get("paired"),
        PORT + PERIOD + "pair/比较/t block/块长/i delta/夏普差/n lo/下界/n hi/上界/n",
    )
    tab(
        wb,
        "按年",
        "持仓连续的日历年收益",
        "2026年截至12月16日。",
        get("years"),
        BOOK + "year/年度/i ret/收益/p",
    )
    official = list(named(read(run / "audit/legs.csv")))
    tab(
        wb,
        "C方案交易",
        "C方案的独立分层核对",
        "首次开仓日和本层实际买入日均列出。退出日空白代表期末未平。金额为万元。",
        [r for r in official if r["mode"] == "C"],
        PORT
        + "symbol/代码/t/16 entry/首次开仓/t/16 layer/层数/i day/本层买入/t/16 qty/股数/i fill/买价/n stop/该日止损/n exit/退出日/t/16 amount/成交额/w profit/净利/w post/后段净利/w",
        "D5",
    )
    tab(
        wb,
        "账目校验",
        "逐日现金、股数与权益的独立复算",
        "普通订单包括开仓和卖出，加仓单独统计。",
        get("risk"),
        BOOK
        + "days/交易日/i orders/普通订单/i trades/持仓笔数/i attempts/加仓委托/i fills/加仓成交/i",
    )


if __name__ == "__main__":
    publish(Path(sys.argv[1]), "pyramid", build, 1)
