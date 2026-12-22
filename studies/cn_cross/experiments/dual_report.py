"""Report the ATR% limits and matched funding comparisons."""

from pathlib import Path
import sys
from studies.cn_cross.experiments.drawdown import read
from studies.cn_cross.experiments.fill_report import chart, tab, publish
from studies.cn_cross.experiments.pyramid_report import PORTFOLIO

LABEL = {
    "FS100": "旧1% · 一次开仓",
    "FS050": "旧0.5% · 一次开仓",
    "FP050": "旧0.5% · 等股数",
    "limit050": "旧0.5% · 单股限20%",
    "D": "0.5% · 每层5%",
    "R": "0.5% · 每层仅限风险",
    "DS": "0.5% · 5%仅首仓",
    "D20": "0.5% · 5%且单股限20%",
    "H25": "0.5% · 每层2.5%",
    "H75": "0.5% · 每层7.5%",
    "H10": "0.5% · 每层10%",
    "Q25": "0.25% · 每层2.5%",
    "Q50": "0.25% · 每层5%",
    "Q75": "0.25% · 每层7.5%",
    "Q10": "0.25% · 每层10%",
    "L": "0.125% · 每层5%",
    "G": "0.75% · 每层5%",
    "J": "1% · 每层5%",
    "single": "固定总预算 · 一次",
    "equal": "固定总预算 · 等额",
    "decay": "固定总预算 · 递减",
}
PLAN = "portfolio/组合/t/25 plan/方案/t/29 "
PERIOD = "period/期间/t/14 " + PLAN
PAIR = "period/期间/t/14 portfolio/组合/t/25 left/试验/t/29 right/对照/t/29 "
PERF = "annual/年化/p sharpe/夏普/n drawdown/最大回撤/p vol/年化波动/p "
WEIGHTS = "effective/有效持股/n names/平均持股/n weight/第一权重/p weight3/前三权重/p usage/平均仓位/p largest/单股峰值/p "
LIMITS = "n/买入笔数/i fundshare/资金主导/p atrp/平均ATR%/p ruse/平均风险占比/p/17 fuse/平均资金占比/p/17 peak_risk/单层最大风险/p/18 peak_fund/单层最大投入/p/18 "


def decorate(rows):
    for x in rows:
        x["portfolio"] = PORTFOLIO[x["case"]]
        if "mode" in x:
            x["plan"] = LABEL[x["mode"]]
        else:
            x["left"] = LABEL[x["trial"]]
            x["right"] = LABEL[x["base"]]
    return rows


def build(wb, root):
    def get(name):
        return decorate(read(root / "tables" / (name + ".csv")))

    wb.properties.title = "沪深300 · ATR%与逐层风险、资金限制"
    accounts = get("metrics")
    index = {(x["mode"], x["case"], x["period"]): x for x in accounts}
    layers = get("layers")
    effects = get("effects")
    order = [
        "FS100",
        "FP050",
        "limit050",
        "R",
        "H25",
        "D",
        "H75",
        "H10",
        "D20",
        "DS",
        "Q50",
        "L",
        "single",
        "equal",
        "decay",
    ]
    for k in "DC":
        primary = []
        for m in order:
            a = index[m, k, "all"]
            b = index[m, k, "post"]
            primary.append(dict(a, after=b["sharpe"], afterdd=b["drawdown"]))
        ws = tab(
            wb,
            "总览" if k == "D" else "海龟对照",
            "仓位分散与资金利用   /   " + PORTFOLIO[k],
            "全期2017年初至2026年12月16日，后段承接2021年末持仓。首个百分比为每层2N名义风险预算。单股限额作用于买入后的单股总额，每层限额仅作用于当次买入。",
            primary,
            "plan/方案/t/29 names/平均持股/n effective/有效持股/n usage/平均仓位/p weight/第一权重/p largest/单股峰值/p "
            + PERF
            + "after/后段夏普/n afterdd/后段回撤/p rate/窗口达标率/p fills/加仓次数/i",
            "B5",
        )
        chart(ws, "账面持股数与有效持股数", 2, 3, 14, 1, "A22")
        chart(ws, "平均股票仓位", 4, 4, 14, 1, "H22")
    tab(
        wb,
        "委托上限",
        "风险与资金谁先到上限   /   包含资金不足的有效委托",
        "有效委托指通过价格、名单和公司行动检查且到达执行环节的首仓与加仓。未取整时两者持平归风险。现金不足可能导致全拒或缩量。",
        decorate(read(root / "orders_limits.csv")),
        PERIOD
        + "orders/有效委托/i risk/风险更紧/i fund/资金更紧/i risk_share/风险占比/p cash_zero/资金全拒/i cash_partial/资金缩量/i fills/实际成交/i risk_fills/风险主导成交/i/17 fund_fills/资金主导成交/i/17",
        "D5",
    )
    tab(
        wb,
        "首次分歧",
        "调整每层风险后   /   两个账户何时出现差异",
        "按买入日、代码和层级对比股数。空白表示没有分歧。先出现的差异会影响后续净资产及股数。末两列为首次分歧时买入的股数。",
        decorate(read(root / "trace.csv")),
        "portfolio/组合/t/25 left/试验/t/28 right/对照/t/28 diff_days/净值差异天数/i/16 different/股数不同笔数/i/16 first/首次分歧/t/16 stock/股票/t/16 first_atrp/分歧时ATR%/p/17 qty1/试验股数/i qty2/对照股数/i",
        "D5",
    )
    tab(
        wb,
        "风险与资金",
        "哪个限制先起作用   /   按实际买入笔数",
        "风险按2N乘成交股数，资金按含滑点成交金额，两者均除以预算权益。主导按整手取整前两限比较，等值归风险。现金不足、首单申请量与单股限额另行生效。",
        [x for x in layers if x["layer"] == "全部"],
        PERIOD + LIMITS + "fund/资金主导笔数/i/17 risk/风险主导笔数/i/17",
        "D5",
    )
    tab(
        wb,
        "四层明细",
        "每档预算的实际使用   /   首仓为第1层",
        "正股数成交才算一层。统计期间按每层买入日划分。首仓风险已用原签发量约束，后续新增层独立计算可买量。",
        [x for x in layers if x["layer"] != "全部"],
        PERIOD + "layer/层级/t " + LIMITS,
        "D5",
    )
    tab(
        wb,
        "波动区间",
        "ATR%   /   首笔N除以每次含滑点成交价",
        "左端点含、右端点不含。首笔信号ATR20按待单期间公司行动调整后固定。仅列有成交的区间，买入笔数含首仓及新增层。",
        get("atr"),
        PERIOD
        + "band/ATR%区间/t/19 n/买入笔数/i share/成交笔数占比/p/17 fundshare/资金主导/p ruse/平均风险占比/p/17 fuse/平均资金占比/p/17",
        "D5",
    )
    tab(
        wb,
        "总预算",
        "相同名义上界   /   三种分配方法",
        "总风险1%、总资金20%。每次计算时用首仓信号权益和上日净权益较低者，等额每层25%，递减按40%、30%、20%、10%分配。未触发的预算留在现金。",
        [x for x in accounts if x["mode"] in ("single", "equal", "decay")],
        PERIOD + PERF + WEIGHTS + "fills/加仓笔数/i n4/四层笔数/i",
        "D5",
    )
    tab(
        wb,
        "账户表现",
        "三份名单与两种退出   /   全部方案与基准",
        "通过要求全期及后段夏普均大于1，两段月末及末日完整756日窗口夏普大于1的比例各至少80%，且全期最大回撤幅度不超过25%。",
        accounts,
        PERIOD
        + PERF
        + WEIGHTS
        + "tries/执行首单/i reject/资金拒单/i reject_rate/资金拒单率/p buys/首仓成交/i fills/加仓笔数/i cash/加仓缺钱/i hits/达标窗口/i windows/全部窗口/i rate/达标率/p passed/通过/i end/期末万元/w/17",
        "D5",
    )
    tab(
        wb,
        "配对差异",
        "两个账户同一交易日配对   /   试验减对照",
        "回撤差为正表示变浅。差额按百分点，夏普差为无量纲。95%区间按同日循环分块抽样5000次，未做多重校正。等波动年化按两者较低的历史波动事后缩放日收益。",
        effects,
        PAIR
        + "annual/年化差/d drawdown/回撤差/d sharpe/夏普差/n low60/60日下界/n high60/60日上界/n low20/20日下界/n high20/20日上界/n low120/120日下界/n high120/120日上界/n effective/有效数差/n usage/仓位差/d equal/等波动年化差/d/18 target/共同波动/p",
        "E5",
    )
    tab(
        wb,
        "共同持股日",
        "在相同日期比较股票内部分散度",
        "两边股票市值占净资产同时超过仓位门槛才计入。有效数为股票权重平方和的倒数，按日平均。没有共同日期的场景不列。",
        get("shared"),
        PAIR
        + "level/仓位门槛/p days/共同日数/i coverage/覆盖率/p trial_n/试验有效数/n base_n/对照有效数/n improved/有效数增加占比/p/18",
        "E5",
    )
    tab(
        wb,
        "分年",
        "逐年收益   /   2026年截至12月16日",
        "每年继承年初前持仓和净权益，分年仅作观察。",
        get("years"),
        PLAN + "year/年份/i ret/区间收益/p",
    )
    tab(
        wb,
        "逐日复核",
        "独立核验   /   102个新账户和12个复现对照",
        "额外的两档旧单仓从封存归档读取。每笔持仓最大亏损按首仓信号权益计算。止损收盘确认，隔夜跳空和成本会使实亏超出名义预算。",
        decorate(read(root / "audit/checks.csv")),
        PLAN
        + "days/交易日/i trades/持仓笔数/i orders/首单及退出委托/i/18 attempts/加仓尝试/i fills/加仓成交/i max_stock/单股峰值/p max_risk/加后净价差峰值/p/18 max_loss/最大实亏比例/p/17",
    )


if __name__ == "__main__":
    publish(Path(sys.argv[1]), "dual", build, 4)
