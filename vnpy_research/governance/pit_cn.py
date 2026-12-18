"""CSI-300 member securities, including closed listings and their trading suspensions."""

from datetime import date
from pathlib import Path
import csv
import json
from dataclasses import asdict
import duckdb

from ..data.actions import Action
from ..reporting import write_csv
from .membership import AS_OF, PRELOAD, mainland


def prices(
    db: duckdb.DuckDBPyConnection, root: Path, symbols: set[str]
) -> dict[str, date]:
    db.execute(
        """create temp table stocks as select security_id,baostock_code code,
        symbol||'.'||exchange vt, list_date,delist_date from security_master
        where symbol||'.'||exchange in (select unnest(?))""",
        [sorted(symbols)],
    )
    for code in ("sh.601059", "sh.601198"):
        db.execute("update stocks set delist_date='2026-10-19' where code=?", [code])
    db.execute(
        """create temp table tail as select code, date::date d,
        open::double o,high::double h,low::double l,close::double c,preclose::double prev,
        volume::bigint v,tradestatus::int status,isST::int st,adjustflag
        from read_csv(?,all_varchar=true,header=true)""",
        [str(root / "tail/*.csv")],
    )
    db.execute(
        """create temp table raw as
        select vt symbol,trade_date d,open o,high h,low l,close c,preclose prev,
        volume v,tradestatus status,isST st,adjustflag from bars join stocks using(security_id)
        where trade_date>=? and (delist_date is null or trade_date<delist_date)
        union all select 'CSI300',trade_date,open,high,low,close,preclose,volume,1,0,'3'
        from index_daily where baostock_code='sh.000300' and trade_date>=?""",
        [PRELOAD, PRELOAD],
    )
    overlap = db.execute("""select t.code from tail t left join stocks using(code)
        left join raw r on r.symbol=coalesce(vt,'CSI300') and r.d=t.d
        where t.d='2026-09-24' and (r.symbol is null or
        (r.o,r.h,r.l,r.c,r.v) is distinct from (t.o,t.h,t.l,t.c,t.v))""").fetchall()
    if overlap:
        raise ValueError(f"CN splice conflict {overlap[:5]}")
    db.execute("""insert into raw select coalesce(vt,'CSI300'),t.* exclude(code)
        from tail t left join stocks using(code) where d>'2026-09-24'
        and (vt is not null or code='sh.000300')""")
    db.execute("""create temp table quotes as select symbol,d,o,h,l,c,coalesce(v,0) v,st,
        case when status=0 and v>0 then 'quarantine'
          when status=0 then 'suspended' when v>0 then 'traded' else 'no_volume' end quality,
        'BaoStock' as source,prev,lag(c) over(partition by symbol order by d) prior_close
        from raw""")
    if db.execute("""select * from raw where (symbol!='CSI300' and adjustflag is distinct from '3')
        or status not in (0,1) or status is null limit 1""").fetchone():
        raise ValueError("Invalid CN adjustment or suspension flag")
    return dict(
        db.execute(
            "select vt,delist_date from stocks where delist_date is not null"
        ).fetchall()
    )


def plans(root: Path, events: Path, supplement: Path) -> dict[tuple[str, date], dict]:
    from .entitlements import pages, parse

    result: dict[tuple[str, date], dict] = {}
    for path in sorted((root / "cninfo").glob("*.json")):
        for r in json.loads(path.read_text("utf8")):
            if not r["除权日"] or not PRELOAD <= (day := parse(r["除权日"])) <= AS_OF:
                continue
            record = parse(r["股权登记日"])
            entry = result.setdefault(
                (path.stem, day),
                dict(record=record, cash=0.0, bonus=0.0, transfer=0.0, source="CNINFO"),
            )
            if entry["record"] != record or parse(r["实施方案公告日期"]) > record:
                raise ValueError(f"Inconsistent CN announcement {path} {day}")
            for key, field in (
                ("cash", "派息比例"),
                ("bonus", "送股比例"),
                ("transfer", "转增比例"),
            ):
                entry[key] += (r[field] or 0) / 10
            for key, field in (("payment", "派息日"), ("listing", "股份到账日")):
                if r[field]:
                    entry[key] = parse(r[field])
    for row in pages(events, "rights"):
        if not row["SECUCODE"].endswith((".SH", ".SZ")):
            continue
        symbol = mainland(row["SECUCODE"][-2:].lower() + "." + row["SECUCODE"][:6])
        day = parse(row["EX_DIVIDEND_DATE"])
        if day < PRELOAD:
            continue
        if (symbol, day) in result:
            raise ValueError(f"Compound rights event {symbol} {day}")
        result[symbol, day] = dict(
            record=parse(row["EQUITY_RECORD_DATE"]),
            rights=row["PLACING_RATIO"] / 10,
            price=row["ISSUE_PRICE"],
            subscribe=parse(row["PAY_START_DATE"]),
            listing=parse(row["LISTING_DATE"]),
            source="Eastmoney",
        )
    with supplement.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["review"] != "additional_plan" or not r["cash10"]:
                continue
            _, venue, code = r["security_id"].split(":")
            event_key = (code + "." + venue, parse(r["ex_date"]))
            result.setdefault(
                event_key,
                dict(
                    record=parse(r["record"]),
                    cash=float(r["cash10"]) / 10,
                    bonus=float(r["bonus10"]) / 10,
                    transfer=float(r["transfer10"]) / 10,
                    source="Sina",
                ),
            )
    return result


def distributions(
    db: duckdb.DuckDBPyConnection, root: Path, events: Path, supplement: Path, out: Path
) -> None:
    entries = plans(root, events, supplement)
    actions = []
    review = []
    db.execute(
        "create temp table exdays as select unnest(?) as symbol,unnest(?) as d",
        [[s for s, d in entries], [d for s, d in entries]],
    )
    for symbol, day, prev, close in db.execute("""
        select symbol,d,prev,prior_close from quotes where symbol!='CSI300' and prior_close>0
        and (prev!=prior_close or (symbol,d) in (select * from exdays))
        order by symbol,d""").fetchall():
        row = entries.get((symbol, day))
        if not row:
            if close == prev:
                continue
            # 601258 notice 2019-096: dilution to creditors, no shareholder award.
            if (symbol, str(day), prev, close) == (
                "601258.SSE",
                "2019-12-30",
                1.42,
                1.46,
            ):
                review.append(
                    dict(symbol=symbol, day=day, reason="restructuring_no_entitlement")
                )
                continue
            raise ValueError(f"Unexplained reference price {symbol} {day}")
        source = row.pop("source")
        if not any(row.get(k) for k in ("cash", "bonus", "transfer", "rights")):
            raise ValueError(f"No entitlement {symbol} {day}")
        if row.get("cash") and not row.get("payment"):
            row["payment"] = day
            source += "+payment_proxy"
        if (row.get("transfer") or row.get("bonus")) and not row.get("listing"):
            row["listing"] = day
            source += "+listing_proxy"
        event = Action(symbol, ex=day, multiplier=prev / close, **row)
        implied = (close - event.cash + event.rights * event.price) / (
            1 + event.bonus + event.transfer + event.rights
        )
        if abs(implied - prev) > 0.011:
            review.append(dict(symbol=symbol, day=day, reason="reference_basis_watch"))
        actions.append(dict(**asdict(event), source=source))
    write_csv(out / "cn_actions.csv", actions)
    write_csv(out / "CN_review.csv", review)
