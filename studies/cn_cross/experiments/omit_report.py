"""Trace the cash and downstream trades and prepare a filterable workbook."""

import sys
import json
import shutil
from studies.manage import digest, verify
from pathlib import Path
from math import fsum
from collections import Counter
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.replay import ROOT, CODE
from studies.cn_cross.experiments.omit import check9
from studies.cn_cross.experiments.fill_report import tab, publish, chart
from studies.cn_cross.validation.refill import check


def trades(book):
    raw = read(book / "trades.csv")
    result = {
        (t["symbol"], t["entry_time"][:10]): (
            float(t["net_pnl"]),
            int(t["entry_shares"]),
        )
        for t in raw
    }
    assert len(result) == len(raw)
    return result


def stage(old, run):
    assert __debug__ and run.resolve().parent == ROOT.resolve() and not run.is_symlink()
    assert old == ROOT / "011" and old != run
    meta = json.loads((run / "run.json").read_bytes())
    assert (
        verify("cn_cross")
        == meta["references"]
        == json.loads((old / "run.json").read_bytes())["references"]
    )
    pin = "6ea9cd6aadf40be707b2c8b12a92833a4de7a7327c93400cd0d088c77dfed69e"
    assert digest(old / "SHA256SUMS") == pin
    frozen = run / "frozen_011"
    frozen.mkdir()
    for line in (old / "SHA256SUMS").read_text().splitlines():
        sha, path = line.split("  ", 1)
        src, dst = old / path, frozen / path
        assert digest(src) == sha and src.is_file() and not src.is_symlink()
        dst.parent.mkdir(exist_ok=True, parents=True)
        assert not dst.exists()
        shutil.copyfile(src, dst)
        assert digest(dst) == sha
    shutil.copyfile(old / "SHA256SUMS", frozen / "SHA256SUMS")
    shutil.copytree(frozen / "tables", run / "tables")
    for sub in ("experiments", "references", "strategies", "validation"):
        shutil.copytree(
            CODE / sub,
            run / "source" / sub,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    return frozen


def legs(book):
    inputs = {
        (t["symbol"], t["time"][:10]): (int(t["filled"]), float(t["fill_price"]))
        for t in read(book / "orders.csv")
        if t["side"] == "BUY" and int(t["filled"]) > 0
    }
    extras = {
        (t["symbol"], t["entry"]): (
            t["day"],
            int(t["qty"]),
            float(t["fill"]),
            float(t["fee"]),
        )
        for t in read(book / "refills.csv")
        if int(t["qty"]) > 0
    }
    return inputs, extras


def trace(run):
    frozen = stage(ROOT / "011", run)
    src = ROOT / "009"
    check9(src)
    accounts = src / "accounts/refill"
    full = {k: trades(accounts / k) for k in "ABCDEF"}
    originals = {k: legs(accounts / k) for k in "ABCDEF"}
    out = run / "tables"
    detail = [t for t in read(out / "detail.csv") if t["period"] == "all"]
    assert len(detail) == 145
    traces = []
    top = []
    stats = []
    timing = []
    for t in detail:
        k = t["case"]
        folder = frozen / "accounts" / t["id"]
        a, b = full[k], trades(folder)
        key = t["symbol"], t["entry"]
        ledger = []
        for s, d in sorted(a.keys() | b.keys()):
            x, n = a.get((s, d), (0.0, 0))
            y, m = b.get((s, d), (0.0, 0))
            ledger.append(
                dict(
                    case=k,
                    id=t["id"],
                    symbol=t["symbol"],
                    add_day=t["add_day"],
                    other=s,
                    date=d,
                    qty_with=n,
                    qty_without=m,
                    profit_with=x,
                    profit_without=y,
                    change=x - y,
                )
            )
        check(fsum(r["change"] for r in ledger), t["impact"])
        check(a[key][0] - b[key][0], t["direct"])
        others = [r for r in ledger if (r["other"], r["date"]) != key]
        check(fsum(r["change"] for r in others), t["indirect"])
        buys, adds = originals[k]
        alt_buys, alt_adds = legs(folder)
        for r in others:
            if r["date"] >= t["entry"] or r["qty_with"] != r["qty_without"]:
                continue
            pos = r["other"], r["date"]
            assert buys[pos] == alt_buys[pos]
            d1, n1, p1, c1 = adds.get(pos, ("", 0, 0.0, 0.0))
            d2, n2, p2, c2 = alt_adds.get(pos, ("", 0, 0.0, 0.0))
            assert n1 == n2
            check(c1, p1 * n1 * 0.0005)
            check(c2, p2 * n2 * 0.0005)
            check(r["change"], (p2 - p1) * n1 + c2 - c1)
            if d1 != d2:
                timing.append(
                    dict(
                        **r,
                        day_with=d1,
                        day_without=d2,
                        qty=n1,
                        price_with=p1,
                        price_without=p2,
                        fee_with=c1,
                        fee_without=c2,
                    )
                )
            else:
                assert p1 == p2
        changed = [r for r in others if abs(r["change"]) > 1e-6]
        top.extend(sorted(changed, key=lambda r: -abs(r["change"]))[:5])
        stats.append(
            dict(
                case=k,
                id=t["id"],
                symbol=t["symbol"],
                add_day=t["add_day"],
                total=t["impact"],
                direct=t["direct"],
                indirect=t["indirect"],
                changed=len(changed),
            )
        )
        if t["symbol"] == "000895.SZSE" and t["add_day"] == "2023-08-28" and k in "BDF":
            event = next(
                r
                for r in others
                if r["other"] == "600025.SSE" and r["date"] == "2023-09-15"
            )

            def before(path):
                curve = read(path / "equity_curve.csv")
                cash = next(
                    float(r["cash"]) for r in curve if r["time"][:10] == "2023-09-14"
                )
                order = next(
                    r
                    for r in read(path / "orders.csv")
                    if r["time"][:10] == "2023-09-15" and r["symbol"] == "600025.SSE"
                )
                return cash, int(order["filled"]), int(order["requested"])

            cash1, q1, n1 = before(accounts / k)
            cash2, q2, n2 = before(folder)
            assert q1 == event["qty_with"] < n1 and q2 == event["qty_without"] == n2
            traces.append(
                dict(
                    case=k,
                    id=t["id"],
                    added=t["added"],
                    cost=t["cost"],
                    direct=t["direct"],
                    cash1=cash1,
                    cash2=cash2,
                    q1=q1,
                    q2=q2,
                    delta=q2 - q1,
                    water=event["change"],
                    other=float(t["indirect"]) - event["change"],
                    account=t["impact"],
                )
            )
    assert len(traces) == 3
    assert len(timing) == 2
    write(out / "timing.csv", timing)
    matrix = []
    for a, b in [(True, True), (True, False), (False, True), (False, False)]:
        group = [
            t
            for t in detail
            if (float(t["direct"]) > 0) == a and (float(t["impact"]) > 0) == b
        ]
        counts = Counter(t["case"] for t in group)
        matrix.append(
            dict(
                direct="盈利" if a else "亏损",
                effect="提高" if b else "降低",
                n=len(group),
                closed=sum(t["status"] == "CLOSED" for t in group),
                **{k: counts[k] for k in "ABCDEF"},
            )
        )
    for name, rows in (
        ("path", traces),
        ("downstream", top),
        ("reconciled", stats),
        ("matrix", matrix),
    ):
        write(out / (name + ".csv"), rows)
    print("matched", len(stats), "exclusions and", len(traces), "cash paths")


CASE = "case/组合/t/27 "
ID = CASE + "id/编号/t/9 "
EVENT = ID + "symbol/补仓股票/t/16 add_day/补仓日/t/16 "


def build(wb, run):
    def rows(name):
        return read(run / "tables" / (name + ".csv"))

    stats = rows("summary")
    table = tab(
        wb,
        "稳健性",
        "逐笔取消补仓　|　六个账户的全期敏感性",
        "每次只禁止一笔持仓补仓。反转指与从不补仓相比，累计收益或夏普差改变正负号。各行单独解读。",
        [t for t in stats if t["period"] == "all"],
        CASE
        + "n/原补仓数/i positive/终值提高/i higher/夏普提高/i flips/收益反转/i flips_sh/夏普反转/i base_gap_sh/原夏普差/n min_sh/剔除后最小差/n/18 max_sh/剔除后最大差/n/18 median/影响中位万元/w/18",
    )
    chart(table, "保留该笔使全账户表现提高的次数", 3, 4, 10, 1, "A13")
    tab(
        wb,
        "方向核对",
        "补仓股份和整户损益有时方向相反",
        "第一列只看补入股份。第二列比较保留该笔和仅取消该笔的全期终值。7笔未平仓按末日估值。",
        rows("matrix"),
        "direct/补入盈亏/t effect/终值变化/t n/笔数/i closed/已平仓/i A/A笔数/i B/B笔数/i C/C笔数/i D/D笔数/i E/E笔数/i F/F笔数/i",
    )
    tab(
        wb,
        "双汇与华能",
        "2023年8月28日补仓000895后，9月15日买入600025的变化",
        "金额均为万元，正数代表保留双汇补仓增加利润。现金取9月14日收盘，持股量取次日开盘成交。",
        rows("path"),
        ID
        + "added/双汇补股/i cost/双汇成本/w direct/补股净利/w cash1/保留现金/w cash2/取消后现金/w q1/保留时华能股数/i/19 q2/取消后华能股数/i/19 delta/华能少买股数/i/18 water/华能利润差/w other/其他交易差/w account/整户终值差/w",
    )
    tab(
        wb,
        "分组",
        "首单满足率和等待时长",
        "两种维度分别汇总同一批145笔。等待按市场交易日差。中位数单位为元。分组仅供事后描述。",
        rows("groups"),
        "dimension/维度/t bucket/区间/t/24 n/笔数/i closed/已平仓/i profit/补入盈利/i positive/账户受益/i higher/夏普提高/i med_direct/补入净利中位数/a/20 median/整户差额中位数/a/20",
    )
    detail = rows("detail")
    for p, name in (("all", "全期逐笔"), ("post", "后段逐笔")):
        tab(
            wb,
            name,
            "保留一笔补仓相对取消该笔的影响",
            "金额为万元。2022年起取两账户各自期间损益差，含早期补仓延续的持仓影响。收益差与夏普差比较剔除后和从不补仓。",
            [
                dict(**r, closed="已平仓" if r["status"] == "CLOSED" else "持有")
                for r in detail
                if r["period"] == p
            ],
            EVENT
            + "entry/首仓日/t/16 closed/状态/t wait/间隔日/i initial/首笔股数/i added/补入股数/i fraction0/首笔满足率/p fraction1/补后满足率/p cost/补入成本/w direct/补入净利/w indirect/其他变化/w impact/账户增益/w impact_sh/夏普增益/n gap/收益差百分点/d/18 gap_sh/夏普差/n flip/收益反转/i flip_sh/夏普反转/i annual/剔除后年化/p drawdown/剔除后回撤/p rate/滚动达标率/p",
            "E5",
        )
    tab(
        wb,
        "后续差异",
        "每条路径的其他交易中，净利差绝对值最大的五笔",
        "按股票和首次买入日配对。某一边没有交易则为零，份额为初始和补入合计。差额单位为万元。最多五笔，未列出的小额变化仍计入总额。",
        rows("downstream"),
        EVENT
        + "other/变化股票/t/16 date/首笔买入日/t/17 qty_with/保留时股数/i qty_without/取消时股数/i profit_with/保留时净利/w profit_without/取消时净利/w change/净利差/w",
        "E5",
    )
    tab(
        wb,
        "账户核验",
        "独立重建每个反事实账户",
        "现金、持仓、权益、第一处分歧、费用、补仓触发及原始风险限额逐笔核验。",
        rows("checks"),
        ID
        + "days/交易日/i orders/普通订单/i attempts/补单次数/i fills/补入笔数/i trades/持仓笔数/i max_stock/单股峰值/p worst5/最差5日/p worst20/最差20日/p",
    )


if __name__ == "__main__":
    run = Path(sys.argv[1])
    if sys.argv[2] == "trace":
        trace(run)
    else:
        publish(run, "refill_omit", build, 1)
