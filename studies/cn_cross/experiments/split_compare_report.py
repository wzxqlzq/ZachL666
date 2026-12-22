"""Human-readable cross-check and controls for the three two-layer teams."""

from pathlib import Path
import sys
import json
from zipfile import ZipFile
from studies.cn_cross.experiments.fill_report import publish, tab
from studies.cn_cross.experiments.replay import ROOT
from studies.cn_cross.validation.front_compare import rows
from studies.manage import digest


def build(wb, root):
    def get(name):
        from studies.cn_cross.experiments.drawdown import read

        return read(root / "tables" / (name + ".csv"))

    result = json.loads((root / "validation.json").read_bytes())
    assert not result["mismatched"] and result["periods"] == result["passed"]
    group = (
        "team/团队/t/15 case/组合/t/27 scheme/编号/t/16 plan/资金%·风险%·止损N/t/32 "
    )
    wb.properties.title = "两层六参数 · 三组独立对账"
    tab(
        wb,
        "核对总表",
        "独立回放与主账逐项比对",
        "仓位与选股组的R4_long海龟路径有重合。重复行按各对照来源保留，去重结果见报告。",
        get("totals"),
        "team/团队/t/19 accounts/对照账户/i periods/分期行/i success/通过行/i master/主账加仓/i branch/分组加仓/i matched/一致笔数/i left/主账多出/i right/分组多出/i",
    )
    tab(
        wb,
        "业绩误差",
        "两段期初与期末权益、年化、夏普、回撤核对",
        "表内误差取绝对值，极小误差按显示精度四舍五入为零。金额容差0.0001元，比率容差1e−9。",
        get("scores"),
        group
        + "period/区间/t score/夏普/n dd/最大回撤/p ok/通过为1/i opening/期初差元/n end/期末差元/n annual/年化差/n sharpe/夏普差/n drawdown/回撤差/n",
        "D5",
    )
    tab(
        wb,
        "加仓核对",
        "加仓逐笔比较 · 日期、股票、层级和股数",
        "相同成交按出现次数计数。LB是上轮15/5分层，对应主账P22。",
        get("fills"),
        group
        + "master/主账加仓/i branch/分组加仓/i matched/一致笔数/i left/主账多出/i right/分组多出/i",
        "D5",
    )
    if (root / "tables/extensions.csv").exists():
        tab(
            wb,
            "分组扩展",
            "仅由分组回放的扩展 · 不计入独立对账数",
            "选股组在G111110的基础上改变行业约束及开仓顺序，详细方法与快照时点局限见选股报告。",
            get("extensions"),
            "team/团队/t/17 case/组合/t/26 scheme/扩展编号/t/20 period/区间/t annual/年化/p sharpe/夏普/n drawdown/最大回撤/p",
        )
    pack = ROOT / "025/CSI300_split.zip"
    assert digest(pack) == result["pin"]
    with ZipFile(pack) as z:
        axis = list(rows(z, "tables/axis.csv"))
        limits = list(rows(z, "tables/limits.csv"))
        gap = list(rows(z, "tables/frontier.csv"))
        coverage = list(rows(z, "tables/coverage.csv"))
    tab(
        wb,
        "主账覆盖",
        "主账 · 按净值和每日成交额去重",
        "相同参数可能因资金上限、整手取整和可用现金而产生相同成交。统计每套组合内部的64档。",
        coverage,
        "case/组合/t/26 configs/配置数/i distinct/不同路径/i eligible/回撤达标/i eligible_distinct/不同达标路径/i/17 better/超过同首仓单开/i/20 stress_pass/成本压力达标/i/17",
    )
    tab(
        wb,
        "主账六项",
        "主账 · 参数变化对收益、仓位与风险的影响",
        "每项32对，回撤差为正表示回撤变浅。两笔实投分别按各自有成交的样本计算。",
        axis,
        "case/组合/t/25 factor/变量/t change/调整/t/18 identical/相同路径对数/i/17 sharpe/夏普差/n annual/年化差百分点/d/17 drawdown/回撤差百分点/d/17 usage/仓位差百分点/d/17 effective/有效持股差/n reject/拒单差百分点/d/17 tail/尾部差百分点/d/17",
    )
    for x in limits:
        x["leg_name"] = "首仓" if x["leg"] == "first" else "加仓"
    tab(
        wb,
        "主账触发比例",
        "主账 · 哪一项上限实际生效",
        "切换点为风险限额除以资金上限与止损倍数的乘积。正成交记录按笔加权，相同一侧预算合并另外一侧的8项配置。",
        limits,
        "case/组合/t/25 leg_name/位置/t cap/资金上限/p risk_limit/风险上限/p stop/止损倍数/i boundary/ATR%切换点/p/17 fills/买入笔数/i bind/风险主导/p cut/现金缩量/p weight/平均实投/p risk/平均风险/p",
    )
    tab(
        wb,
        "主账追加检验",
        "主账 · 看到排名后对领先配置的追加配对检验",
        "相同代码表示不限累计金额和限制20%时选出了同一项。区间分别按20、60、120日分块。未校正重复选择。",
        gap,
        "case/组合/t/25 period/区间/t trial/试验/t base/对照/t delta/夏普差/n low60/下界60/n high60/上界60/n low20/下界20/n high20/上界20/n low120/下界120/n high120/上界120/n",
    )


if __name__ == "__main__":
    publish(Path(sys.argv[1]), "split_compare", build, 0)
