"""Reprice frozen A-share orders at delayed morning prints, without reoptimizing."""

import csv
import gzip
import json
from collections import defaultdict
from math import fsum, isfinite
from pathlib import Path

from studies.cn_cross.ashare.fetch import FIELDS, PIN, order_dates
from studies.cn_cross.ashare.intraday import from_rows, match
from studies.cn_cross.ashare.rules import buy_lots
from studies.cn_cross.experiments.drawdown import write
from studies.manage import digest

TIMES = ((5, 1), (15, 1), (30, 1), (5, 3))
RATES = (0.05, 0.10)
OHLC = ("open", "high", "low", "close")


def _clock(minutes):
    h, m = divmod(minutes, 60)
    return f"{h:02}:{m:02}"


def reconcile(daybar, bars, sha):
    """Keep all missing or invalid stock-days in the denominator."""
    symbol, day = daybar["symbol"], daybar["day"]
    vol = int(float(daybar["volume"]))
    lo, hi = float(daybar["lower"]), float(daybar["upper"])
    status = dict(
        symbol=symbol,
        day=day,
        bars=len(bars),
        daily_volume=vol,
        volume_tolerance=max(100, vol * 0.005),
        zero_bars=None,
        minute_volume=None,
        volume_delta=None,
        ohlc_ok=None,
        volume_ok=None,
        status="missing" if not bars else "count",
    )
    for k in OHLC:
        status["minute_" + k] = None
        status["daily_" + k] = float(daybar[k])
    if len(bars) != 48:
        return status, None
    prices, morning = [], []
    total = 0
    for i, row in enumerate(bars):
        start = (570 if i < 24 else 780) + 5 * (i % 24)
        stamp = day.replace("-", "") + _clock(start + 5).replace(":", "") + "00000"
        if row["time"] != stamp:
            return status | {"status": "clock"}, None
        try:
            amount = int(row["volume"])
            if amount < 0:
                raise ValueError
            total += amount
            op = None
            if amount:
                op, high, low, close = [float(row[k]) for k in OHLC]
                if not lo <= low <= min(op, close) <= max(op, close) <= high <= hi:
                    raise ValueError
                if not all(
                    isfinite(x) and round(x, 2) == x for x in (op, high, low, close)
                ):
                    raise ValueError
                prices.append((op, high, low, close))
        except (ValueError, TypeError):
            return status | {"status": "invalid_bar"}, None
        if i < 24:
            morning.append(dict(start=_clock(start), open=op, volume=amount))
    status.update(
        zero_bars=48 - len(prices),
        minute_volume=total,
        volume_delta=total - vol,
        volume_ok=int(abs(total - vol) <= status["volume_tolerance"]),
    )
    if not prices:
        return status | {"status": "no_volume"}, None
    daily = (
        prices[0][0],
        max(p[1] for p in prices),
        min(p[2] for p in prices),
        prices[-1][3],
    )
    for k, value in zip(OHLC, daily, strict=True):
        status["minute_" + k] = value
    status["ohlc_ok"] = int(
        all(status["daily_" + k] == status["minute_" + k] for k in OHLC)
    )
    if not status["ohlc_ok"] or not status["volume_ok"]:
        return status | {"status": "ohlc" if not status["ohlc_ok"] else "volume"}, None
    session = from_rows(
        morning,
        sha256=sha,
        symbol=symbol,
        day=day,
        minutes=5,
        lower=lo,
        upper=hi,
        first_includes_auction=True,
    )
    return status | {"status": "ok"}, session


def reprice(order, session, status, delay, slices, rate):
    """Reference and constrained executions share dates, sides and target quantities."""
    q = int(order["qty"])
    op = float(order["open"])
    buy = order["side"] == "BUY"
    sign = 1 if buy else -1
    row = dict(
        strategy=order["strategy"],
        symbol=order["symbol"],
        day=order["day"],
        side=order["side"],
        source_ids=order["source_ids"],
        delay=delay,
        slices=slices,
        participation=rate,
        qty=q,
        opening=op,
        target_value=op * q,
        status=status,
        submitted=None,
        filled=None,
        remaining=None,
        filled_value=None,
        signed_cost=None,
        delay_bps=None,
        pure_bps=None,
        pure_cost=None,
        path=None,
        child_quantities=None,
        fills=None,
        prices=None,
    )
    if session is None:
        return row
    if buy and buy_lots(order["symbol"], q) != q:
        return row | {"status": "illegal_lot"}
    outcome = match(
        session,
        side=order["side"],
        qty=q,
        delay=delay,
        participation=rate,
        slices=slices,
        held=0 if buy else q,
    )
    a = outcome.attempts
    submitted = sum(sum(x.submitted) for x in a)
    filled = q - outcome.remaining
    assert 0 <= filled <= submitted <= q and sum(x.filled for x in a) == filled
    value = filled * op
    cost = (
        fsum(sign * (x.price - op) * x.filled for x in outcome.fills)
        if filled
        else None
    )
    # No participation, queue or limit filter on this theoretical timing benchmark.
    refs = [
        (x.planned, session.bars[delay // 5 + i].open)
        for i, x in enumerate(a)
        if x.planned
    ]
    pure = None
    if all(p is not None for _, p in refs):
        pure = fsum(sign * (p - op) * planned for planned, p in refs)
    row.update(
        submitted=submitted,
        filled=filled,
        remaining=outcome.remaining,
        filled_value=value,
        signed_cost=cost,
        delay_bps=cost * 10000 / value if filled else None,
        pure_bps=pure * 10000 / (op * q) if pure is not None else None,
        pure_cost=pure,
        path="|".join(x.status for x in a),
        child_quantities=json.dumps([x.submitted for x in a]),
        fills=json.dumps([x.filled for x in a]),
        prices=json.dumps([x.price for x in a]),
    )
    return row


def _divide(a, b):
    return a / b if b else None


def summary(records):
    grouped = defaultdict(list)
    for r in records:
        for side in (r["side"], "ALL"):
            grouped[
                r["strategy"], side, r["delay"], r["slices"], r["participation"]
            ].append(r)
    stats = []
    for (key, side, delay, slices, rate), rows in sorted(grouped.items()):
        valid = [r for r in rows if r["status"] == "ok"]
        full = sum(r["filled"] == r["qty"] for r in valid)
        none = sum(r["filled"] == 0 for r in valid)
        priceable = [r for r in valid if r["pure_cost"] is not None]
        target = fsum(r["target_value"] for r in rows)
        paired = fsum(r["target_value"] for r in valid)
        value = fsum(r["filled_value"] for r in valid)
        pure = fsum(r["target_value"] for r in priceable)
        cost = fsum(r["signed_cost"] for r in valid if r["filled"])
        ref = fsum(r["pure_cost"] for r in priceable)
        stats.append(
            dict(
                strategy=key,
                side=side,
                delay=delay,
                slices=slices,
                participation=rate,
                orders=len(rows),
                paired=len(valid),
                order_coverage=len(valid) / len(rows),
                full=full,
                partial=len(valid) - full - none,
                unfilled=none,
                full_rate=_divide(full, len(valid)),
                any_rate=_divide(len(valid) - none, len(valid)),
                all_value=target,
                paired_value=paired,
                filled_value=value,
                value_coverage=paired / target,
                fill_rate=_divide(value, paired),
                delay_bps=_divide(cost * 10000, value),
                pure_count=len(priceable),
                pure_value=pure,
                pure_bps=_divide(ref * 10000, pure),
            )
        )
    return stats


def run(root: Path, source: Path, expected_sha: str, archive: Path):
    if digest(source) != expected_sha:
        raise ValueError("Minute archive SHA-256 mismatch")
    orders = order_dates(archive)
    pairs = {}
    combined = {}
    for i, x in enumerate(orders, 1):
        sd = x["symbol"], x["day"]
        if sd in pairs:
            assert all(
                pairs[sd][k] == x[k] for k in (*OHLC, "lower", "upper", "volume")
            )
        pairs[sd] = x
        key = x["strategy"], *sd
        if key in combined:
            old = combined[key]
            assert old["side"] == x["side"]
            old["qty"] = int(old["qty"]) + int(x["qty"])
            old["source_ids"] += "|" + str(i)
        else:
            combined[key] = x | {"source_ids": str(i)}
    codes = {("sh." if s.endswith(".SSE") else "sz.") + s[:6]: s for s, d in pairs}
    panel = defaultdict(list)
    with gzip.open(source, "rt", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != FIELDS.split(","):
            raise ValueError("Unexpected frozen BaoStock schema")
        for r in reader:
            key = codes[r["code"]], r["date"]
            if key not in pairs:
                raise ValueError(f"Unexpected stock-day {key}")
            panel[key].append(r)
    if digest(source) != expected_sha:
        raise ValueError("Minute archive changed during load")
    coverage = []
    sessions = {}
    for key, x in sorted(pairs.items()):
        audit, s = reconcile(x, panel[key], expected_sha)
        sessions[key] = (s, audit["status"])
        coverage.append(audit)
    records = []
    for x in combined.values():
        s, status = sessions[x["symbol"], x["day"]]
        for delay, slices in TIMES:
            for rate in RATES:
                records.append(reprice(x, s, status, delay, slices, rate))
    stats = summary(records)
    assert len(records) == len(combined) * 8 and len(stats) == 72
    write(root / "minute_coverage.csv", coverage)
    write(root / "minute_detail.csv", records)
    write(root / "minute_summary.csv", stats)
    meta = dict(
        source=str(source),
        sha256=expected_sha,
        archive=str(archive),
        archive_sha256=PIN,
        orders=len(orders),
        aggregated=len(combined),
        days=len(pairs),
        valid_days=sum(x["status"] == "ok" for x in coverage),
        source_code={
            name: digest(Path(__file__).with_name(name))
            for name in ("panel.py", "intraday.py", "rules.py", "fetch.py")
        },
    )
    with (root / "minute_input.json").open("x") as f:
        json.dump(meta, f, indent=2)
    with (root / "minute_notes.md").open("x", encoding="utf-8") as f:
        f.write(NOTES)
    return stats


NOTES = """# 沪深 A 股固定交易清单的五分钟重报价

取 041 的原始买卖数量和未加滑点的日线开盘价。同一策略、股票、日期、方向的单据共用参与额度，以原记录序号 source_ids 追溯。各策略单独计量。只衡量执行敏感性，不重新分配持仓和资金，不估算组合净值、完整成本或夏普。

minute_coverage 按股票日核对 48 个五分钟结束时刻、有效时段高低开收和全日股数。零量时段不填价。日线四价须完全一致，允许分钟量合计与日线相差至多 100 股或日量的 0.5%，取较大者。这是容纳零股和不同数据源小额差异的研究假设。保留实际偏差与缺失原因，不补缺。全日核对仅作事后数据质量筛选，覆盖子样本可能有偏。

minute_detail 的 delay 表示 09:30 后第几分钟，slices 表示连续几个五分钟区间。首段可能包含集合竞价，前段成交量只给出下单容量的估计上限。申报量先按计划量及上段股数乘参与率取小值并按手数取整。该段股数乘参与率仅在事后限制模拟成交，不决定申报。取该段首价作成交代理，开盘涨停不买、跌停不卖。原卖单数量视为这次可卖上限，未成交部分不滚入后续分单。子单数量、成交数、价格和各段状态均可追溯。成交深度和排队无法从五分钟数据确认。

minute_summary 中 order_coverage 为可配对订单占比，value_coverage 为可配对订单占全部订单的金额比例。full_rate 和 any_rate 在配对样本中按单数计算。fill_rate 用模拟成交股数乘原开盘价之和除以配对目标量乘原开盘价之和。delay_bps 以买入为正、卖出为负计算延迟价格减开盘价的有向差，按已成交股数计算金额，除以已成交部分原开盘名义本金再乘一万，正值为不利。无成交时留空。pure_bps 是忽略容量和限价排队的计划股数加权价差，仅用于比较时间效应，任一有计划量的区间缺价则该笔不参与，分母见 pure_count、pure_value。未覆盖订单和未成交数量均不折作零成本。
"""
