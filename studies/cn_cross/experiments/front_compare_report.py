"""Export the verified matches, accounting conventions and branch-only extensions."""

import sys
import json
from pathlib import Path
from zipfile import ZipFile
from studies.manage import digest
from studies.cn_cross.experiments.fill_report import publish, tab
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.front_report import LABEL
from studies.cn_cross.experiments.replay import ROOT, REF
from studies.cn_cross.validation.front_compare import PIN, rows
from studies.cn_cross.strategies.front import PRIMARY


def reconcile(root):
    archive = ROOT / "020/CSI300_front.zip"
    assert digest(archive) == PIN
    details = []
    with ZipFile(archive) as z:
        exposures = read(REF / "front_size_v1/exposure.csv")
        for m in PRIMARY:
            (r,) = [x for x in exposures if x["period"] == "all" and x["scheme"] == m]
            daily = list(rows(z, f"accounts/{m}/C/daily.csv.gz"))
            n = sum(int(x["offered"]) for x in daily)
            count = sum(int(x["rejected"]) for x in daily)
            signals = int(r["first_orders"])
            assert count == int(r["first_reject"]) and n - count == int(
                r["first_fills"]
            )
            assert abs(float(r["reject_rate"]) - count / signals) < 1.0e-12
            assert (
                abs(
                    sum(float(x["gross"]) for x in daily) / len(daily)
                    - float(r["usage"])
                )
                < 1e-10
            )
            details.append(
                dict(
                    plan=LABEL[m],
                    signals=signals,
                    auction=n,
                    missing=signals - n,
                    rejected=count,
                    filled=n - count,
                    by_signal=count / signals,
                    by_auction=count / n,
                    first=r["first_weight"],
                    risk=r["first_risk"],
                    usage=r["usage"],
                    effective=r["effective"],
                )
            )
    write(root / "tables/denominator.csv", details)
    assert (
        max(
            max(float(x["firstvalue"]), float(x["firstrisk"]))
            for x in read(root / "tables/exposure.csv")
        )
        < 1e-12
    )


def build(wb, root):
    def get(name):
        return read(root / "tables" / (name + ".csv"))

    report = json.loads((root / "validation.json").read_bytes())
    assert (
        report["matched"] == 110
        and report["shared_adds"] == 17377
        and report["exceptions"] == 0
    )
    group = "team/研究/t/15 case/组合/t/27 plan/方案/t/28 "
    wb.properties.title = "首仓与分层止损 · 三组交叉验证"
    tab(
        wb,
        "交叉核验",
        "跨组核对  |  44条不同路径，55次账户对照",
        "仓位组与选股组有11条重复路径。去重后涉及13874笔加仓。期初、期末、年化、夏普和回撤均在容差内。",
        get("totals"),
        "team/研究/t/20 accounts/账户数/i periods/分期行数/i success/通过行数/i master/主账加仓/i branch/分组加仓/i matched/逐笔匹配/i left/主账多出/i right/分组多出/i",
    )
    tab(
        wb,
        "业绩核对",
        "分期绝对误差",
        "按全精度验证。金额误差小于0.0001元，比率误差小于1e−9。极小差异可能显示为零，详见CSV。",
        get("scores"),
        group
        + "period/区间/t opening/期初误差元/n end/期末误差元/n annual/年化误差/n sharpe/夏普误差/n drawdown/回撤误差/n ok/通过为1/i",
        "D5",
    )
    tab(
        wb,
        "成交核对",
        "比较日期、股票、层级、股数和出现次数",
        "两套方案拥有相同的开仓记录时，后续退出也可能影响其他标的的现金可用量。",
        get("fills"),
        group
        + "master/主账加仓/i branch/分组加仓/i matched/逐笔一致/i left/主账多出/i right/分组多出/i",
        "D5",
    )
    tab(
        wb,
        "首仓口径",
        "仓位管理  |  R4_long 海龟",
        "拒单分子均为现金不足而完全没有成交的首仓。按信号计入全部申请，按开盘计入进入买入计算的申请。其他差额含未进入开盘计算的信号。",
        get("denominator"),
        "plan/方案/t/28 signals/信号笔数/i auction/开盘笔数/i missing/其他差额/i rejected/现金全拒/i filled/正成交/i by_signal/按信号全拒率/p/17 by_auction/按开盘全拒率/p/17 first/实际首仓/p risk/实际风险/p usage/平均仓位/p effective/有效持股/n",
    )
    branch = get("attribution")
    for x in branch:
        x["case"] = "A" if x["exit"] == "S0" else "B"
        x["plan"] = LABEL[x["scheme"]]
    tab(
        wb,
        "退出归因",
        "退出机制  |  延后退出与其他交易变化",
        "固定统一止损的买入后替换卖点，和两套账户的完整损益差比较。固定买入会产生重叠持仓，只用于归因。金额为万元。",
        [x for x in branch if x["period"] == "all"],
        "case/组合/t/26 plan/分层对同档统一/t/28 paired/固定配对/i early/统一早退/i improved/改善笔数/i first_gain/首仓差/w add_gain/加仓差/w fixed_gain/固定买入差/w other_path/其他变化/w pnl_delta/完整损益差/w",
    )
    tab(
        wb,
        "过滤扩展",
        "选股机制  |  12/4/2/2分层，海龟退出",
        "以各名单原始LK为对照。扩展由选股组独立运行，未列入跨组逐笔对账。行业快照无法排除事后修订。",
        get("extensions"),
        "case/组合/t/27 plan/过滤/t/24 period/期间/t/16 annual/年化/p sharpe/夏普/n drawdown/回撤/p delta/夏普差/n",
    )


if __name__ == "__main__":
    run = Path(sys.argv[1])
    reconcile(run)
    publish(run, "front_compare", build, 0)
