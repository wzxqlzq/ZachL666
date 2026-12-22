"""Append one trading day from paired quotes or an explicitly verified daily CSV."""

from datetime import date, datetime
from decimal import Decimal
import re
from python_calamine import CalamineWorkbook
from .paper_feed import code, cent, require, series, CASH
from .paper_book import TZ

FIELDS = (
    "day symbol open high low close volume preclose lower upper st cash member".split()
)


def public(raw, prior, day):
    last = prior["days"][-1]
    sheet = (
        CalamineWorkbook.from_path(str(raw / "000300cons.xls"))
        .get_sheet_by_index(0)
        .to_python()[1:]
    )
    require(
        {x[4] for x in sheet} == {s[:6] for s in prior["names"]} and len(sheet) == 300,
        "index review required",
    )
    vint = {x[0] for x in sheet}
    require(
        len(vint) == 1 and last.replace("-", "") <= min(vint) <= day.replace("-", ""),
        "stale index list",
    )
    x, y, _ = series(raw, "sh000300")
    for ix in [x, y]:
        require(
            sorted(d for d in ix if last <= d <= day) == [last, day],
            "missing or skipped market session",
        )
    out = []
    for s in sorted(prior["names"]):
        c = code(s)
        a, b, q = series(raw, c)
        require(
            q[2] == s[:6]
            and q[30][:8] == day.replace("-", "")
            and q[30][8:12] >= "1500"
            and "ST" not in q[1].upper(),
            f"{s} stale or ST",
        )
        require(
            day in a and day in b, f"{s} suspension or missing quote, reconcile offline"
        )
        x, z = a[day], b[day]
        op, h, low, cl = [float(x[k]) for k in ("open", "high", "low", "close")]
        require(
            [op, cl, h, low] == list(map(float, z[1:5]))
            and float(q[3]) == cl
            and float(q[5]) == op,
            f"{s} providers disagree",
        )
        cash = 0.0
        if len(z) > 6:
            e = z[6]
            require(
                len(z) == 7
                and e["djr"] == last
                and e["cqr"] == day
                and re.fullmatch(r"10派[0-9.]+元", e["FHcontent"]) is not None,
                f"complex event {s}",
            )
            cash = float(Decimal(e["fh_sh"]) / 10)
            if (s, day) in CASH:
                cash = float(CASH[s, day][0])
        require(int(x["volume"]) > 0, "suspension requires explicit review")
        out.append(
            dict(
                day=day,
                symbol=s,
                open=op,
                high=h,
                low=low,
                close=cl,
                volume=int(x["volume"]),
                preclose=float(q[4]),
                lower=float(q[48]),
                upper=float(q[47]),
                st=0,
                cash=cash,
                member=1,
            )
        )
    return out, min(vint)


def append(p, prior, day, rows, vintage, source):
    last = prior["days"][-1]
    dt = date.fromisoformat(day)
    now = datetime.now(TZ)
    require(
        dt.isoformat() == day
        and last < day
        and dt.weekday() < 5
        and (dt < now.date() or dt == now.date() and now.hour >= 16),
        "invalid or unfinished date",
    )
    require(
        len(rows) == len(prior["names"]) == 300
        and {r["symbol"] for r in rows} == set(prior["names"]),
        "need all 300 unique members",
    )
    marks = {
        x["symbol"]: x["close"] or x["preclose"]
        for x in prior["rows"]
        if x["day"] == last
    }
    new = []
    actions = []
    for r in rows:
        s = r["symbol"]
        require(
            r["day"] == day and int(r["member"]) == 1 and int(r["st"]) in [0, 1],
            f"membership/date conflict {s}",
        )
        pc, cash = float(r["preclose"]), float(r["cash"])
        require(
            cash >= 0
            and pc > 0
            and pc == cent(Decimal(str(marks[s])) - Decimal(str(cash))),
            f"unresolved reference {s}",
        )
        st = int(r["st"])
        lo, hi = p.rules.limit_prices(s, day, pc, st)
        require(
            [lo, hi] == [float(r[k]) for k in ("lower", "upper")],
            f"{s} special daily limit",
        )
        op, h, low, cl = [float(r[k]) for k in ("open", "high", "low", "close")]
        qty = int(r["volume"])
        require(
            (qty == 0 and op == h == low == cl == 0)
            or (
                qty > 0
                and lo <= low <= min(op, cl) <= max(op, cl) <= h <= hi
                and all(cent(x) == x for x in (op, h, low, cl))
            ),
            f"invalid bar {s}",
        )
        new.append(
            dict(
                day=day,
                symbol=s,
                open=op,
                high=h,
                low=low,
                close=cl,
                volume=qty,
                preclose=pc,
                st=st,
                cash=cash,
            )
        )
        if cash:
            actions.append(
                dict(
                    symbol=s,
                    record=last,
                    ex=day,
                    multiplier=pc / marks[s],
                    cash=cash,
                    bonus=0,
                    transfer=0,
                    rights=0,
                    price=0,
                    payment=day,
                    listing="",
                    subscribe="",
                    source=source,
                )
            )
    return dict(
        days=[*prior["days"], day],
        rows=prior["rows"] + new,
        events=prior["events"] + actions,
        names=prior["names"],
        member_sheet=vintage,
        feed=source,
    )
