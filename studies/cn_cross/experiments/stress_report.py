"""Match frozen books from two independent studies and publish the stress test."""

from pathlib import Path
import sys
from zipfile import ZipFile
from studies.manage import digest
from studies.cn_cross.experiments.replay import REF, ROOT
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.fill_report import COMMON, PERIOD, tab, publish
from studies.cn_cross.validation.refill import check

PIN9 = "eecb5decd8c61bc7530f6d9ef3028816c13656bf98de081efd452553c5c43a1d"


def crosscheck(run):
    files = []
    src = ROOT / "009/CSI300_refill.zip"
    assert digest(src) == PIN9
    with ZipFile(src) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            sha, name = line.split("  ", 1)
            if name.startswith(("accounts/base/", "accounts/refill/")):
                assert digest(run / name) == sha
                files.append(dict(source="009", file=name, sha=sha))
    assert len(files) == 78
    for k, ref in (("C", "order_r4_v1"), ("E", "order_tw_v1")):
        for orig in sorted((REF / ref).glob("*.csv")):
            copy = run / "accounts/rank" / k / orig.name
            assert digest(orig) == digest(copy)
            files.append(
                dict(source=ref, file=str(copy.relative_to(run)), sha=digest(orig))
            )
    assert len(files) == 88
    trades = read(run / "audit/trades.csv")
    fills = sorted(
        (t["add_day"], t["symbol"], t["added"])
        for t in trades
        if t["mode"] == "refill" and t["case"] == "C" and t["add_day"]
    )
    assert len(fills) == 26 and fills == sorted(
        (r["date"], r["symbol"], r["shares"])
        for r in read(REF / "ranking_v1/fills.csv")
    )
    metrics = {
        (r["case"], r["mode"], r["period"]): r for r in read(run / "tables/metrics.csv")
    }
    for r in read(REF / "ranking_v1/summary.csv"):
        k = {"TW8": "E", "R4_long": "C"}[r["key"]]
        m = metrics[
            k,
            "rank" if r["mode"] == "rank" else "base",
            "all" if r["period"] == "full" else "post",
        ]
        check(m["end"], r["final"])
        check(m["sharpe"], r["sharpe"])

    def curve(k, m):
        return {
            r["time"][:10]: r
            for r in read(run / "accounts" / m / k / "equity_curve.csv")
        }

    results = []
    for k in "ABCDEF":
        a, b = curve(k, "refill"), curve(k, "skip")
        different = [d for d in a if a[d] != b[d]]
        if k in "BDF":
            assert not different
            continue
        assert different[0] == "2023-11-02"
        old, new = [
            next(
                t
                for t in trades
                if (t["case"], t["mode"], t["symbol"], t["entry"])
                == (k, m, "600025.SSE", "2023-09-15")
            )
            for m in ("refill", "skip")
        ]
        assert (
            new["initial"] == old["initial"]
            and new["added"] == "0"
            and old["add_day"] == different[0]
        )
        delta = float(metrics[k, "refill", "all"]["end"]) - float(
            metrics[k, "skip", "all"]["end"]
        )
        results.append(
            dict(
                case=k,
                initial=old["initial"],
                added=old["added"],
                date=different[0],
                direct=old["extra"],
                delta=delta,
                path=delta - float(old["extra"]),
            )
        )
    events = []
    for mode in ("base", "refill", "rank", "both", "skip"):
        quote = curve("E", mode)["2025-07-02"]
        orders = [
            r
            for r in read(run / "accounts" / mode / "E/orders.csv")
            if r["time"][:10] == "2025-07-03"
        ]
        assert len(orders) == 1 and orders[0]["symbol"] == "000792.SZSE"
        r = orders[0]
        events.append(
            dict(
                case="E",
                mode=mode,
                cash=quote["cash"],
                target=r["requested"],
                qty=r["filled"],
                ratio=int(r["filled"]) / int(r["requested"]),
            )
        )
    pairs = read(run / "tables/paired.csv")
    for r in pairs:
        k, p = r["case"], r["period"]

        def s(mode):
            return float(metrics[k, mode, p]["sharpe"])

        d = {
            "refill": s("refill") - s("base"),
            "skip": s("skip") - s("base"),
            "skip_refill": s("skip") - s("refill"),
        }
        if k in "CDEF":
            d.update(
                rank=s("rank") - s("base"),
                both=s("both") - s("base"),
                add_rank=s("both") - s("rank"),
                rank_add=s("both") - s("refill"),
                interaction=(s("both") - s("rank")) - d["refill"],
            )
        check(d[r["mode"]], r["delta"])
    write(run / "tables/trace.csv", events)
    write(run / "tables/omit.csv", results)
    write(run / "comparisons.csv", files)
    print(
        "matched 88 files, 26 additions, 8 independent performance rows, 228 contrasts"
    )


def build(wb, run):
    def get(name):
        return read(run / "tables" / (name + ".csv"))

    tab(
        wb,
        "单笔影响",
        "取消一次补仓，账户终值如何变化",
        "仅禁止600025在2023年9月15日这一次持仓内补入。正数代表允许该笔补仓更有利，金额为万元。",
        get("omit"),
        "case/组合/t/27 initial/首笔股数/i added/补入股数/i date/首次分歧日/t/18 direct/补入净利/w delta/账户差额/w path/其他变化/w",
    )
    tab(
        wb,
        "账户",
        "五种执行方式的表现",
        "排名只用于新开仓。每种政策独立交易，2022年起承接各自年末仓位和权益。",
        sorted(get("metrics"), key=lambda r: (r["period"], r["case"])),
        PERIOD
        + "annual/年化收益/p sharpe/夏普/n drawdown/最大回撤/p total/累计收益/p end/期末万元/w hits/达标窗口/i windows/窗口数/i usage/平均仓位/p filled/补入笔数/i",
    )
    labels = {
        "refill": "代码序下补仓",
        "skip": "去单笔后补仓",
        "skip_refill": "取消相对保留",
        "rank": "不补时改排名",
        "both": "两项相对原始",
        "rank_add": "补仓时改排名",
        "add_rank": "排名下补仓",
        "interaction": "补仓增量之差",
    }
    tab(
        wb,
        "配对差异",
        "两方案的夏普之差及95%配对区间",
        "增量之差等于排名下补仓变化减代码序下补仓变化。主块60交易日，另列20和120日。",
        [dict(**r, compare=labels[r["mode"]]) for r in get("paired")],
        "case/组合/t/27 period/期间/t compare/对照/t/23 block/块长/i delta/夏普差/n low/下界/n high/上界/n draws/次数/i",
    )
    tab(
        wb,
        "机会成本",
        "TW8海龟在2025年7月3日申请买入000792",
        "五条账户路径当日均只有一张开盘原始委托。现金单位为元。",
        get("trace"),
        COMMON
        + "cash/前日收盘现金/a/20 target/申请股数/i qty/成交股数/i ratio/满足率/p",
    )
    checks = read(run / "audit/checks.csv")
    tab(
        wb,
        "组合风险",
        "仓位集中度和滚动亏损",
        "距离为各股收盘到调整后初始止损的正价差乘股数之和除以净值。静态指标未包含移动退出、跳空和成本。",
        checks,
        COMMON
        + "max_stock/单股峰值/p avg_distance/平均距离/p max_distance/距离峰值/p distance_day/峰值日期/t/18 worst5/最差5日/p worst20/最差20日/p",
    )
    tab(
        wb,
        "固定赢家",
        "历史固定事件的覆盖",
        "同股同日开仓为命中。首达50%当天仍持有为有效覆盖。金额为万元。",
        get("coverage"),
        PERIOD
        + "n/事件数/i hit/命中数/i alive/有效数/i improved/已增持/i avg/平均覆盖/p profit/净损益/w extra/补入净额/w",
    )
    tab(
        wb,
        "逐日核验",
        "成交与独立资金核算",
        "26个账户分别重建现金、持仓数量、市值和权益。",
        checks,
        COMMON
        + "days/交易日/i orders/普通订单/i trades/持仓笔数/i attempts/补单次数/i fills/补入笔数/i",
    )


if __name__ == "__main__":
    run = Path(sys.argv[1])
    if sys.argv[2] == "check":
        crosscheck(run)
    else:
        publish(run, "refill_stress", build, 0)
