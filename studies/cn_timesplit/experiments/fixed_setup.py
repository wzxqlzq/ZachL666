"""One predeclared grid, independent of any new stage scores."""

from itertools import product

from .base import check, load, REF, ROOT, dump

KEY = "turtle_fixed_a"
DATA = "research_data/pit_cn_us_20261216"


def configure():
    from pathlib import Path
    from studies.mining import validate

    frozen = load(REF / "fixedcalendar/fixed_sources.json")
    old = load(check(ROOT / "027", frozen["027"]) / "grid.json")
    controls = {k: dict(old[k], w=55, n=20) for k in "ABC"}
    grid = {}
    for w, stop, trail, risk in product(
        (45, 55, 65), (20, 25, 30), (9, 10, 11), (40, 50, 60)
    ):
        k = f"W{w}_S{stop}_T{trail}_R{risk}"
        policy = dict(
            old["C"]["policy"], risks=[risk / 10000], caps=[0.15], trail=trail / 100
        )
        grid[k] = dict(pool="CSI_ref", policy=policy, w=w, n=20, stop=stop / 10)
    p = load(Path("studies/mining.example.json"))
    p.update(
        hypothesis="周选十只、单股本金上限15%下，适中的ATR风险和跟踪退出有望跨期保持正的风险调整收益。比较突破、止损、退出和风险的邻近区域。单笔不加仓，不动态调参。",
        failure="主候选任意正式区间或机制回撤超过30%、无交易、核账失败均停止。历史测试取双机制较低净夏普至少0.80，不主张显著战胜旧策略。不得递补。",
        universe="当时沪深300按既有100日特征与相关性约束周选前十。旧A是正式对照，B、C为额外历史对照，均只读不入围。",
        costs="每笔万五最低5元，模拟滑点万五，印花税及过户费沿用已冻结的双成交引擎，早年权益及费率有近似。",
        stability="训练两轨各至少40笔成交、净夏普为正。四轴上下各一格为邻点，不含自身，至少2/3邻点双回撤达标，邻点的双轨较低夏普中位数为正，且不低于本点的75%。三次扩窗只诊断。相同净值和成交数去重。",
        stress="训练期所有候选翻倍佣金、最低佣金与滑点，要求双回撤不超30%、较低夏普为正。测试期对最终方案与对照做相同压力，并自2010-07-05起跑，均作附加诊断，不反向改选。区间用同步60日区块5000次、三对照双机制同时校正。",
        calendar=str(REF / "fixedcalendar/fixed_dates.json"),
        inputs=[
            DATA + "/" + f
            for f in (
                "manifest.json",
                "CN_sessions.csv",
                "CN_membership.csv",
                "CN_securities.csv",
            )
        ]
        + [str(REF / "fixedcalendar/fixed_sources.json")],
        code=[
            "experiments/" + k + ".py"
            for k in (
                "base",
                "market",
                "run",
                "evaluate",
                "diagnose",
                "lock",
                "fixed_setup",
                "fixed_replay",
                "fixed_checks",
            )
        ],
        baseline=controls,
        candidates=grid,
        trial_budget=81,
        objective={"min_sharpe": 0.8},
        paper=dict(
            min_trades=30,
            review="至少观察12个月并逐月核对，每套至少30笔实际模拟成交。到期两轨均未越过30%且扣费夏普为正才进入下一轮评审，证据不足则继续观察。",
            stop="模拟收盘回撤超过30%暂停新增风险，行情缺失、版本不一致或对账异常立即停记并复核。禁止真实下单。",
        ),
    )
    validate(p)
    path = Path("studies/cn_timesplit/mining")
    path.mkdir(exist_ok=True)
    dump(path / (KEY + ".json"), p)


if __name__ == "__main__":
    configure()
