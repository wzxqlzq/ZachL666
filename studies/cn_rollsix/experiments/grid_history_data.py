"""Validated minute archive, official session marks and payment dates."""

import json
from statistics import fmean, pstdev
from collections import deque
import duckdb
from studies.manage import digest
from ..strategies.grid_family import Info, fen, WilderATR
from ..strategies.grid_inventory import rsi_map
from ..strategies.grid_history import HistoryRules
from ..validation.audit import check
from .data import Session, read_bars, aggregate
from .report import write
from .run import prepare


def inputs(a):
    rules, dbhash = prepare(a)
    check(
        (
            a.symbol,
            a.capital,
            a.market,
            a.zero_slip_commission,
            a.warmup,
            a.start,
            a.end,
        )
        == (
            "601288.SSE",
            1000000,
            "CN",
            0.000084,
            "2010-07-15",
            "2010-07-16",
            "2020-12-31",
        ),
        "history settings",
    )
    refs = a.root.parent / "reference"
    raw = refs / "abc_extension_v1" / "601288.parquet"
    source = a.data.parent / "pit_sources_20261216" / "cninfo" / "601288.SSE.json"
    known = json.loads((a.data / "inputs.json").read_bytes())
    check(
        digest(source) == known["sources"]["cninfo/601288.SSE.json"]
        and known["offline"]["cn/ashare_pit.duckdb"] == dbhash,
        "market archive",
    )
    check(
        a.bars.parent.resolve() == refs / "abc_decade_v1"
        and a.fine.parent == a.bars.parent,
        "bar inputs",
    )
    source_root = a.root / "source"
    pins = json.loads((source_root / "grid_pins.json").read_text())
    for name, sha in pins.items():
        sums = a.root.parent / name / "SHA256SUMS"
        check(digest(sums) == sha, "previous study")
        for f in ("grid_family.py", "grid_book.py", "grid_inventory.py"):
            if f == "grid_inventory.py" and name == "070":
                continue
            p = source_root / "strategies" / f
            check(
                digest(p) + "  source/strategies/" + f in sums.read_text().splitlines(),
                f,
            )
    with (a.root / "history_sources.json").open("x") as out:
        json.dump(
            {
                str(f): digest(f)
                for f in [raw, source, a.data / "inputs.json", a.bars, a.fine]
            },
            out,
            indent=2,
        )
    actions = {}
    for r in json.loads(source.read_text()):
        ex, record, pay = (str(r[k])[:10] for k in ("除权日", "股权登记日", "派息日"))
        if a.start <= ex <= a.end:
            check(
                not r["送股比例"]
                and not r["转增比例"]
                and ex not in actions
                and record < ex <= pay,
                "corporate",
            )
            actions[ex] = dict(
                record=record, ex=ex, pay=pay, amount=round(r["派息比例"] / 10, 4)
            )
    check(
        len(actions) == 10 and sum(x["ex"] != x["pay"] for x in actions.values()) == 3,
        "dividends",
    )
    write(a.root / "actions.csv", actions.values())
    return HistoryRules(rules), raw, actions


def load_history(a):
    rules, raw, actions = inputs(a)
    config = dict(threads=1, memory_limit="260MB", temp_directory=str(a.root / "tmp"))
    with duckdb.connect(str(a.db), read_only=True, config=config) as db:
        calendar = [
            r[0]
            for r in db.execute(
                """select calendar_date::varchar from trade_calendar
            where calendar_date between ? and ? and cast(is_trading_day as int)=1 order by calendar_date""",
                [a.warmup, a.end],
            ).fetchall()
        ]
        daily = db.execute(
            """select trade_date::varchar,open,high,low,close,volume,preclose,isST,tradestatus
            from bars where security_id='CN:SSE:601288' and adjustflag='3' and trade_date between ? and ? order by trade_date""",
            [a.warmup, a.end],
        ).fetchall()
    check(len(calendar) == 2546 and calendar == [r[0] for r in daily], "day coverage")
    halted = [r[0] for r in daily if not r[-1]]
    check(
        halted == ["2011-03-02", "2011-06-08", "2012-01-16", "2012-06-08"],
        "suspensions",
    )
    trading = [r for r in daily if r[-1]]
    old = [r[0] for r in trading if r[0] < "2017"]
    late = [r[0] for r in trading if r[0] >= "2017"]
    with duckdb.connect(config=config) as con:
        con.execute(
            """create temp table m as select timestamp::date as d,
            hour(timestamp)*60+minute(timestamp) as t, round(open,2) o,round(high,2) h,round(low,2) l,
            round(close,2) c,volume v,turnover a,symbol,exchange from read_parquet(?)
            where timestamp<'2017-01-01'""",
            [str(raw)],
        )
        check(
            not con.sql("""select d from m group by d having count(*)<>241 or count(distinct t)<>241 or
           bool_or(not (t between 570 and 690 or t between 781 and 900) or symbol<>'601288' or
           exchange<>'SH' or v<0 or l<=0 or l>least(o,c) or h<greatest(o,c))""").fetchall(),
            "minute quality",
        )
        dates = con.sql(
            "select d::varchar,sum(v) from m group by d order by d"
        ).fetchall()
        check(
            [d for d, v in dates if v] == old
            and [d for d, v in dates if not v] == halted,
            "minute sessions",
        )
        sets = []
        for minutes, file in ((5, a.fine), (30, a.bars)):
            target = a.root / f"early_{minutes}m.csv"
            con.execute(
                f"""copy (with raw as (select *,case when t<=690 then 570+ceil(greatest(t-570,1)/{minutes})*{minutes}
               else 780+ceil((t-780)/{minutes})*{minutes} end as mnt from m)
               select d as date,strftime(d,'%Y%m%d')||lpad((floor(mnt/60)::int)::varchar,2,'0')||
               lpad(((mnt%60)::int)::varchar,2,'0')||'00000' as time,'sh.601288' as code,
               first(o order by t) as open,max(h) as high,min(l) as low,last(c order by t) as close,
               sum(v)::bigint as volume,round(sum(a),4) as amount from raw group by d,mnt order by d,mnt)
               to ? (format csv,header)""",
                [str(target)],
            )
            # read_bars requires the full timestamp sequence before removing halts.
            initial = read_bars(target, a.symbol, minutes, [d for d, _ in dates])
            sets.append(
                [b for b in initial if str(b.datetime.date()) not in halted]
                + read_bars(file, a.symbol, minutes, late)
            )
    fine, bars = sets
    stats = []
    sub = {}
    sessions = {}
    prev = None
    for i, (d, o, h, lo, c, v, ref, st, status) in enumerate(trading):
        if d == a.warmup:
            lower, upper = 0.01, 999.0
        else:
            lower, upper = rules.limits(d, ref)
            check((prev != ref) == (d in actions), "reference " + d)
        if d in actions:
            z = actions[d]
            check(
                z["record"] == trading[i - 1][0]
                and z["pay"] in calendar
                and abs(prev - ref - z["amount"]) <= 0.00501,
                "record",
            )
        prev = c
        check(not st and status and v, "unsupported")
        s = Session(ref, lower, upper, c, actions.get(d, {}).get("amount", 0), h, lo)
        sessions[d] = s
        group = bars[i * 8 : i * 8 + 8]
        for j, b in enumerate(group):
            subs = fine[i * 48 + j * 6 : i * 48 + j * 6 + 6]
            check(aggregate(subs)[:4] == aggregate([b])[:4], "subbars " + d)
            check(lower <= b.low_price <= b.high_price <= upper, "limit " + d)
            sub[b.datetime] = subs
        agg = aggregate(group)
        diff = [round(x - y, 2) for x, y in zip(agg[:4], [o, h, lo, c], strict=True)]
        check(
            not diff[0]
            and max(map(abs, diff[1:3])) <= 0.02
            and abs(diff[3]) <= 0.03
            and abs(agg[-1] / v - 1) < 0.01,
            "price " + d,
        )
        stats.append(
            dict(
                day=d,
                open=o,
                high=h,
                low=lo,
                close=c,
                reference=ref,
                div=s.dividend,
                volume=v,
                o_diff=diff[0],
                h_diff=diff[1],
                l_diff=diff[2],
                c_diff=diff[3],
                vol_diff=agg[-1] / v - 1,
                zero5=sum(not t.volume for b in group for t in sub[b.datetime]),
            )
        )
    write(a.root / "quality.csv", stats)
    check(
        len(sessions) == 2542 and len(bars) == 8 * 2542 and len(fine) == 48 * 2542,
        "raw counts",
    )
    print(
        "Raw sessions",
        len(sessions),
        "halts",
        halted,
        "close discrepancies",
        sum(bool(t["c_diff"]) for t in stats),
        flush=True,
    )
    seed = list(sessions)[0]
    initial = bars[:8]
    prior = [
        (b, sessions[seed].close if i == 7 else None) for i, b in enumerate(initial)
    ]
    sessions.pop(seed)
    return rules, actions, sessions, prior, bars[8:], sub


def features(bars, prior, sessions):
    # Keep the old formulas. History-dependent orders are gated during warmup.
    w = WilderATR(84)
    hist = deque(maxlen=30)
    for b, c in prior:
        w.push(b)
        if c:
            hist.append(fen(c))
    info = {}
    for i, b in enumerate(bars):
        atr = w.push(b)
        if i % 8:
            continue
        day = str(b.datetime.date())
        z = sessions[day]
        if z.dividend:
            hist = deque((x - z.dividend * 100 for x in hist), maxlen=30)
        t = list(hist)[-20:]
        v = b.turnover / b.volume * 100
        check(fen(b.low_price) - 1 <= v <= fen(b.high_price) + 1, "vwap " + day)
        info[day] = Info(
            fen(b.close_price),
            (fen(b.high_price) + fen(b.low_price)) / 2,
            100 * (atr or 0),
            fmean(t),
            pstdev(t),
            max(t),
            min(t),
            fmean(t[-10:]),
            fmean(hist),
            min(t[-10:]),
            v,
        )
        hist.append(fen(z.close))
    return info, rsi_map(prior, sessions)
