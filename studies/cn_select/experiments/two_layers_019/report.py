"""Assemble readable tables from the sealed CSV data and study-specific notes."""

from settings import OUT, ROOT, read, specs, plan
import json


def table(name):
    return read(OUT / (name + ".csv"))


data = {(r["key"], r["scheme"], r["period"]): r for r in table("summary")}
g = "G111110"
family = [g, *plan["extensions"]]
main = plan["schemes"]
ex = table("exclude")
checks = json.loads((OUT / "checks.json").read_text())
vs = table("competition")
notes = (ROOT / "code" / "notes.md").read_text().split("\n---\n")
pieces = []
say = pieces.append


def grid(header, rows):
    h = header.split()
    lines = [h, ["---"] + ["---:"] * (len(h) - 1)]
    for row in rows:
        assert len(row) == len(h), row
        lines.append(row)
    say("\n".join("|" + "|".join(map(str, r)) + "|" for r in lines))


def vals(r, cols):
    x = []
    for desc in cols.split():
        f, _, fmt = desc.partition("/")
        v = r[f]
        if fmt == "m":
            v = f"{float(v) / 1e4:,.1f}"
        if fmt == "s":
            v = f"{float(v):.3f}"
        if fmt == "p":
            v = f"{float(v):.2%}"
        x.append(v)
    return x


def stats(k, schemes):
    rows = []
    for s in schemes:
        a, b = [data[k, s, t] for t in ("all", "post")]
        rows.append(
            [
                s,
                a["main_rank"] or ("补充" if a["full_dd_eligible"] == "1" else "超限"),
                *vals(a, "closing/m annual/p sharpe/s drawdown/p"),
                *vals(b, "annual/p sharpe/s drawdown/p"),
                a["hits"] + "/" + b["hits"],
            ]
        )
    grid(
        "方案 主排名 期末万元 年化 夏普 最大回撤 后段年化 后段夏普 后段回撤 达标窗全/后",
        rows,
    )


say(notes[0].strip())
say("## 主组排名")
a = data[specs[0], g, "all"]
b = data[specs[0], g, "post"]
say(
    f"全期为2017-01-03至2026-12-16，初始1,000万元。后段从2022-01-04起承接原持仓及权益。只有全期最大回撤幅度≤30%的主组进入各自排名，按全期日收益年化夏普降序。达标窗为756交易日滚动夏普大于1的月末窗口数，全期共{a['windows']}窗，后段{b['windows']}窗。窗口重叠，作稳定性描述。"
)
for k in specs:
    say("### " + k)
    stats(
        k,
        sorted(
            main,
            key=lambda s: (
                -int(data[k, s, "all"]["full_dd_eligible"]),
                -float(data[k, s, "all"]["sharpe"]),
            ),
        ),
    )
say(
    "编码从左至右分别选首仓资金12/18%、加仓资金2/5%、首仓风险0.35/0.75%、加仓风险0.10/0.25%、首仓止损2/3N、加仓止损1/2N，0取前值，1取后值。LB沿用15/5%、0.75/0.25%、2/2N。所有账户为分层止损，最多两层，单笔各自限额不滚动，未设合计20%的上限。"
)
say(notes[1].strip())
say("## G111110 的行业和排序对照")
say(
    "固定18/5%、0.75/0.25%、3/1N。原组按代码顺序。I为已有两只同业则拒绝新开，Q按信号日生效的原周排名依次新开，同名次按代码、缺失排后，IQ同时应用。卖出先于新开，加仓最后按代码执行。补充组不参与主组排名。"
)
for k in specs:
    say("### " + k)
    stats(k, family)
say(notes[2].strip())
say("### 现金竞争")
say(
    "同开指同日有两只及以上新开申请。冲突指通过行业和整手限制的至少两单在卖后现金下不能全部足额成交。固定实际路径当天卖后的现金及持仓，互换新开排序，记录首仓实得股数改变的天数。换序变化包含同业名额竞争，冲突内变化只看前述现金冲突日。拒单只计零成交，重复申请逐笔统计。"
)
grid(
    "选股 组别 时段 同开日 冲突日 换序变化 冲突内变化 行业拒 首仓现金拒 首仓缩量 二层现金拒 二层缩量",
    [
        vals(
            r,
            "key scheme period multi conflict changed changed_at_conflict gate_rejects first_cash first_partial add_cash add_partial",
        )
        for r in vs
    ],
)
say("### 大赢家及集中度")
say(
    "固定011共同W4前30候选池的独立突破事件，参考持有期内去重，剔除35个未完结事件。最高复权收盘涨幅至少50%的已结束机会共40次，2022年以来16次。首仓同股同日匹配计捕获。二层与到50分别为有加仓、账户仍持股时达到50%的匹配数。投入与净利按整笔持仓计万元，后段按首仓日归组。第一及前三占比先按股票合并匹配持仓净利润，再用正贡献合计作分母。"
)
grid(
    "选股 组别 时段 捕获 二层 到50 现金漏 行业漏 投入 净利 首位股 第一占比 前三占比 投入前三占比",
    [
        vals(
            r,
            "key scheme period captured w2 held50 miss_cash miss_gate winner_cost/m winner_pnl/m w_top_symbol w_top1/p w_top3/p fund_top3/p",
        )
        for r in vs
    ],
)
say(notes[3].strip())
say("### 相对代码序原组的全期净利润变动")
say(
    "同股同日首仓匹配，计入随后的加仓、权息、费用及期末市值。净变动等于共同持仓净利差，加新增持仓净利，再减失去持仓原净利。金额均为万元。后段及交互对照见 attribution.csv。"
)
grid(
    "选股 方案 共同笔数 失去 新增 共同净利差 失去净利 新增净利 净变动",
    [
        vals(
            r,
            "key test common lost gained common_delta/m lost_pnl/m gained_pnl/m delta/m",
        )
        for r in table("attribution")
        if r["period"] == "all" and r["group"] == "all" and r["base"] == g
    ],
)
say("## 单股剔除重放")
say(
    "分别从头禁止新开000792和各账户全期净利润贡献最大股，同一代码合并。保留名单、不额外递补，释放的现金可再利用。选股依据为事后贡献，仅用于敏感性检验。"
)
grid(
    "选股 方案 排除 最大贡献 全期夏普 全期回撤 后段夏普 后段回撤",
    [
        [
            *vals(r, "key scheme exclude is_largest sharpe/s drawdown/p"),
            *vals(
                next(
                    v
                    for v in ex
                    if v["period"] == "post"
                    and all(v[f] == r[f] for f in ("key", "scheme", "exclude"))
                ),
                "sharpe/s drawdown/p",
            ),
        ]
        for r in ex
        if r["period"] == "all"
    ],
)
say(notes[4].strip())
say("## 核验及边界")
say(
    f"017 的两套 LB 逐日和逐笔复现，合计4,834个账户交易日、331次加仓。使用公共海龟方法逐条核过452,422条行情。独立账本核对28个账户的{checks['days']:,}个账户交易日、{checks['attempts']:,}次买入尝试、{checks['add_fills']:,}笔加仓及{checks['sells']:,}笔卖出。主账与核验账权益或现金最大绝对差 {checks['max_difference']:.3g} 元。另独立核对{len(ex) // 2}条剔除路径。复算56行绩效并逐条核对加仓清单。"
)
say(
    "行业取上一个市场日收盘至少31个自然日以前的历史快照，末次2026-09-24后沿用。缺少精确公布与修订记录，即使当期有代码也存在时点风险。相同历史已多轮研究，后段也参与过历史观察。原100条随机路径保持冻结，未用新仓位重做随机试验。未改前向设置。"
)
say(
    "开户及执行细则、数据来源、指标定义和复核命令见 REPRODUCE.md。018因日历断言误写在账户回放前终止，019仅修正该断言，已比对两份登记除编号外完全一致。"
)
with (ROOT / "README.md").open("x") as f:
    f.write("\n\n".join(pieces) + "\n")
