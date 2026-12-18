"""Offline Nasdaq-100 daily release. Raw inputs and research units never share a directory."""

from collections import Counter
from dataclasses import asdict
from datetime import date, datetime, time, timezone
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import duckdb
import requests

from ..data import HistoryStore, Quote, Request
from ..data.actions import Action
from ..markets import MARKETS
from ..reporting import write_csv, write_json
from .build import hashes

INDEX_URL = "https://query1.finance.yahoo.com/v8/finance/chart/%5ENDX?period1=1412121600&period2=1797465600&interval=1d&events=div,splits&includePrePost=false"
FIRST = date(2016, 12, 16)
AS_OF = date(2026, 12, 16)
US = MARKETS["US"]
INPUTS = (
    "ndx/nasdaq100.json",
    "ndx_yahoo.parquet",
    "ndx_official.parquet",
    "ndx_yahoo_actions.parquet",
    "ndx_index.parquet",
)


def fetch_index(dest: Path) -> None:
    """Only the explicit download step may use the network."""
    if dest.exists():
        raise FileExistsError(dest)
    r = requests.get(INDEX_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    result = r.json()["chart"]["result"][0]
    if result["meta"]["symbol"] != "^NDX" or not result["timestamp"]:
        raise ValueError("Unexpected Yahoo index")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("xb") as f:
        f.write(r.content)


# Do not join predecessor, when-issued, OTC, or spin-off price regimes.
# The boundary is the first session in the retained unit, not an index entry.
BOUNDARIES = {
    "HON": "2026-06-29",
    "WDC": "2025-02-24",
    "CMCSA": "2026-01-05",
    "EXC": "2022-02-02",
    "TRI": "2026-05-04",
    "FER": "2024-05-09",
    "CEG": "2022-02-02",
    "HONA": "2026-06-29",
    "SNDK": "2025-02-24",
    "GEHC": "2023-01-04",
    "RKLB": "2021-08-25",
    "NBIS": "2024-10-21",
    "BKR": "2017-07-05",
    "KDP": "2018-07-10",
    "LIN": "2023-03-02",
}


def stamp(day: date) -> datetime:
    return datetime.combine(day, time.min, US.tz)


def valid(bar: tuple, index: bool = False) -> bool:
    o, h, low, c, v = bar
    return (
        all(x is not None and isfinite(x) for x in (o, h, low, c))
        and 0 < low <= min(o, c) <= max(o, c) <= h
        and (index or (v is not None and isfinite(v) and v > 0))
    )


def classify(y: tuple, n: tuple) -> str:
    """Price suitability is separate from share-volume agreement."""
    if not valid(y):
        return "nasdaq_only" if valid(n) else "missing"
    if not valid(n):
        return "yahoo_only"
    close = abs(y[3] - n[3])
    worst = max(abs(a - b) for a, b in zip(y[:4], n[:4], strict=True))
    if close > max(0.0051, n[3] * 0.0025) or worst > max(0.0051, n[3] * 0.02):
        return "quarantined"
    if worst > 0.0051:
        return "price_watch"
    return "volume_watch" if abs(y[4] / n[4] - 1) > 0.01 else "matched"


def inputs(root: Path) -> dict[str, str]:
    manifest = json.loads((root / "manifest.json").read_text("utf8"))
    if manifest["as_of"] != str(AS_OF):
        raise ValueError(
            "Wrong snapshot date; review US corporate action boundaries first"
        )
    found = {}
    for file in INPUTS:
        found[file] = sha256((root / file).read_bytes()).hexdigest()
        if found[file] != manifest["files"][file]["sha256"]:
            raise ValueError(f"Input integrity failure: {file}")
    return found


def members(root: Path) -> dict[str, str]:
    doc = json.loads((root / INPUTS[0]).read_text("utf8"))["data"]
    listing = doc["data"]["rows"]
    stocks = {r["symbol"]: r["companyName"] for r in listing}
    if (
        len(stocks) != len(listing)
        or len(stocks) != 101
        or doc["date"] != "Dec 16, 2026"
        or not all(re.fullmatch("[A-Z]+", s) for s in stocks)
    ):
        raise ValueError("Expected the frozen 101-security Nasdaq-100 snapshot")
    return stocks


def load_tables(
    db: duckdb.DuckDBPyConnection,
    root: Path,
    stocks: dict[str, str],
    sessions: list[date],
) -> None:
    for table, file in zip(("y", "n", "events", "ndx"), INPUTS[1:], strict=True):
        db.execute(
            f"create temp table {table} as from read_parquet(?)", [str(root / file)]
        )
        key = "id,d,kind" if table == "events" else "id,d"
        if db.execute(
            f"select {key} from {table} group by all having count(*)>1 limit 1"
        ).fetchone():
            raise ValueError(f"Duplicate keys: {table}")
        ids = {s for (s,) in db.execute(f"select distinct id from {table}").fetchall()}
        if table == "events":
            if (
                not ids <= stocks.keys()
                or db.execute(
                    "select * from events where kind not in ('splits','dividends') or value is null or not isfinite(value) or value<=0 limit 1"
                ).fetchone()
            ):
                raise ValueError("Unexpected distribution data")
        elif ids != ({"NDX"} if table == "ndx" else set(stocks)):
            raise ValueError(f"Unexpected ticker set: {table}")
    db.execute("create temp table days as select unnest(?) as d", [sessions])
    for table in ("y", "n", "events"):
        if db.execute(
            f"select d from {table} anti join days using(d) where d>=? or d is null limit 1",
            [FIRST],
        ).fetchone():
            raise ValueError(f"Off-calendar day in {table}")
    if db.execute(
        "select * from events anti join y using(id,d) where d>=? limit 1", [FIRST]
    ).fetchone():
        raise ValueError("Corporate action without a daily observation")
    db.execute(
        """create temp table quotes as
      select y.id,y.d,y.o,y.h,y.l,y.c,y.v,n.o no_,n.h nh,n.l nl,n.c nc,n.v nv,
      y.adj,coalesce(div.value,0) cash,coalesce(split.value,0) ratio
      from y left join n using(id,d)
      left join (from events where kind='dividends') div using(id,d)
      left join (from events where kind='splits') split using(id,d)
      where y.d>=?""",
        [FIRST],
    )


# Third-source checks for the frozen snapshot: https://fred.stlouisfed.org/data/NASDAQ100
FRED_CLOSE = {"2021-05-14": 13393.12, "2024-10-22": 20383.65, "2026-10-06": 31224.69}


def index_quotes(
    db: duckdb.DuckDBPyConnection, path: Path, days: list[date], out: Path
) -> list[Quote]:
    chart = json.loads(path.read_text("utf8"))["chart"]["result"][0]
    if chart["meta"]["symbol"] != "^NDX":
        raise ValueError("Expected NDX price index")
    cols = chart["indicators"]["quote"][0]
    y = {}
    for i, t in enumerate(chart["timestamp"]):
        d = datetime.fromtimestamp(t, US.tz).date()
        if d in y:
            raise ValueError("Duplicate NDX session")
        y[d] = tuple(cols[k][i] for k in ("open", "high", "low", "close", "volume"))
    n = {
        d: tuple(row)
        for d, *row in db.execute("select d,o,h,l,c,v from ndx").fetchall()
    }
    result = []
    audit = []
    for d in days:
        if not valid(y[d], True):
            raise ValueError(f"Invalid NDX {d}")
        other = n[d]
        delta = abs(other[3] - y[d][3])
        status = "invalid_nasdaq" if not valid(other, True) else "matched_close"
        chosen, source = y[d], "Yahoo:^NDX"
        if delta > 0.03:
            ref = FRED_CLOSE.get(str(d))
            if ref is None:
                raise ValueError(f"Unverified NDX close on {d}")
            if abs(chosen[3] - ref) > 0.0051:
                if not valid(other, True) or abs(other[3] - ref) > 0.0051:
                    raise ValueError(f"No FRED match for {d}")
                chosen, source = other, "Nasdaq:NDX"
            status = "fred_close"
        audit.append(
            dict(
                day=d,
                yahoo_close=y[d][3],
                nasdaq_close=other[3],
                status=status,
                source=source,
            )
        )
        op, high, low, close, _ = chosen
        result.append(
            Quote(stamp(d), op, high, low, close, 0, source=source, quality=status)
        )
    write_csv(out / "index_check.csv", audit)
    return result


def check_cash(
    s: str, d: date, previous: float, cash: float, relative_adjustment: float
) -> float:
    """Yahoo Adj Close is a consistency check, never a fill or a second payment."""
    factor = 1 - cash / previous
    if (
        not isfinite(factor)
        or not 0 < factor <= 1
        or not isfinite(relative_adjustment)
        or abs(factor - relative_adjustment) > 0.00002
    ):
        raise ValueError(f"Unexplained dividend adjustment: {s} {d}")
    return factor


def publish_symbol(
    db: duckdb.DuckDBPyConnection,
    store: HistoryStore,
    s: str,
    days: list[date],
    actions: list[dict],
    audit: list[dict],
    pairs: list[tuple],
) -> dict:
    vt = s + ".NASDAQ"
    rows = {
        d: row
        for d, *row in db.execute(
            "select * exclude(id) from quotes where id=? order by d", [s]
        ).fetchall()
    }
    first = max(date.fromisoformat(BOUNDARIES.get(s, str(FIRST))), min(rows))
    active = [d for d in days if d >= first]
    if not active or active != [d for d in rows if d >= first]:
        raise ValueError(f"Unexplained calendar gap in {s}")
    bars: list[Quote] = []
    counts: Counter[str] = Counter()
    prev_adj = prev_y = prev_close = 0.0
    split_count = cash_count = volume_warn = 0
    for i, d in enumerate(active):
        row = rows[d]
        y, n = tuple(row[:5]), tuple(row[5:10])
        adj, cash, split = row[10:]
        status = classify(y, n)
        if split and not (split == 1.5 or split >= 2 and split.is_integer()):
            if not i and s in BOUNDARIES:
                split = 0
            else:
                raise ValueError(f"Nonstandard action: {s} {d}")
        if not i:
            # No security or entitlement carried over a regime boundary.
            cash = split = 0
        if not adj or not y[3] or not isfinite(adj) or adj <= 0:
            raise ValueError(f"Missing adjusted close: {s} {d}")
        if i:
            check_cash(s, d, prev_y, cash, (prev_adj / prev_y) / (adj / y[3]))
        prev_adj, prev_y = adj, y[3]

        if status == "missing" or (status == "quarantined" and (cash or split)):
            raise ValueError(f"Missing usable quote or event conflict: {s} {d}")
        counts[status] += 1
        both = valid(y) and valid(n)
        dv = abs(y[4] / n[4] - 1) if both else None
        volume_warn += int(dv is not None and dv > 0.01)
        if status != "matched":
            audit.append(
                dict(
                    symbol=vt,
                    day=d,
                    reason=status,
                    yahoo_close=y[3],
                    nasdaq_close=n[3],
                    volume_difference=dv,
                    max_price_difference=max(
                        abs(a - b) for a, b in zip(y[:4], n[:4], strict=True)
                    )
                    if both
                    else None,
                )
            )
        pairs.append((s, d, *y[:4], *n[:4], cash, both, status == "quarantined"))
        if status == "quarantined":
            continue
        values = n if status == "nasdaq_only" else y
        op, hi, lo, cl, vol = values
        if cash:
            if not bars or bars[-1].stamp.date() != active[i - 1]:
                raise ValueError(f"Missing cum-dividend price: {s} {d}")
            event = Action(
                vt, active[i - 1], d, 1 - cash / prev_close, cash=cash, payment=d
            )
            actions.append(asdict(event))
            cash_count += 1
        split_count += bool(split)
        source = "Nasdaq" if status == "nasdaq_only" else "Yahoo"
        bars.append(
            Quote(
                stamp(d),
                op,
                hi,
                lo,
                cl,
                vol,
                source=source,
                quality=status,
                split=split,
            )
        )
        prev_close = cl
    if not bars or len(bars) / len(active) < 0.99:
        raise ValueError(f"Insufficient daily coverage: {s}")
    store.merge(Request(vt, US, "1d", first, AS_OF, {}), bars)
    available = {b.stamp.date() for b in bars}
    streak = 0
    gap = 0
    first_ready = None
    for d in active:
        if d not in available:
            streak = 0
            gap += 1
            if gap > 3:
                raise ValueError(f"More than three consecutive missing days: {s}")
            continue
        gap = 0
        if streak >= 120 and first_ready is None:
            first_ready = d
        streak += 1
    return dict(
        symbol=vt,
        first=first,
        last=bars[-1].stamp.date(),
        expected=len(active),
        published=len(bars),
        coverage=len(bars) / len(active),
        earliest_start=first_ready,
        dividends=cash_count,
        splits=split_count,
        volume_differences=volume_warn,
        **{
            k: counts[k]
            for k in (
                "matched",
                "volume_watch",
                "price_watch",
                "nasdaq_only",
                "yahoo_only",
                "quarantined",
            )
        },
    )


def sensitivity(pairs: list[tuple], out: Path) -> dict:
    """Two simultaneous 55-session rolling windows. Never bridge a missing pair."""
    from collections import deque

    left: deque[tuple] = deque(maxlen=55)
    right: deque[tuple] = deque(maxlen=55)
    active = ""
    stats: dict[str, Counter[str]] = {}
    changes = []
    quarantined = 0
    for s, d, _, yh, yl, yc, _, nh, nl, nc, cash, both, dropped in pairs:
        if active != s or not both:
            left.clear()
            right.clear()
            quarantined = 0
            active = s
        if not both:
            continue
        if dropped:
            quarantined = 56
        scores = []
        for window, h, low, c in ((left, yh, yl, yc), (right, nh, nl, nc)):
            if cash and window:
                mult = 1 - cash / window[-1][2]
                updated = [tuple(round(x * mult, 10) for x in b) for b in window]
                window.clear()
                window.extend(updated)
            if len(window) == 55:
                recent = list(window)[-21:]
                atr = (
                    sum(
                        max(b[0] - b[1], abs(b[0] - a[2]), abs(b[1] - a[2]))
                        for a, b in zip(recent, recent[1:], strict=False)
                    )
                    / 20
                )
                upper = max(b[0] for b in window)
                lower = min(b[1] for b in recent[1:])
                scores.append((c > upper, c < lower, atr, upper, lower))
            window.append((h, low, c))
        if scores:
            a, b = scores
            diff = abs(a[2] / b[2] - 1) if b[2] else float(a[2] != 0)
            sample = "review" if quarantined else "published"
            st = stats.setdefault(sample, Counter())
            st["windows"] += 1
            for i, k in enumerate(("breakout", "breakdown")):
                st[k + "_either"] += int(a[i] or b[i])
                st[k + "_different"] += int(a[i] != b[i])
                for bp in (5, 10, 25):
                    # Move only the observed decision price towards and across the threshold.
                    lo, hi = yc * (1 - bp / 10000), yc * (1 + bp / 10000)
                    touched = lo <= a[3] < hi if i == 0 else lo < a[4] <= hi
                    st[f"{k}_sensitive_{bp}bp"] += int(touched)
            st["atr_gt_1pct"] += int(diff > 0.01)
            if diff > 0.01 or a[:2] != b[:2]:
                changes.append(
                    dict(
                        symbol=s,
                        day=d,
                        sample=sample,
                        y_breakout=a[0],
                        n_breakout=b[0],
                        y_breakdown=a[1],
                        n_breakdown=b[1],
                        atr_relative_diff=diff,
                    )
                )
        quarantined = max(0, quarantined - 1)
    write_csv(
        out / "sensitivity.csv",
        changes,
        "symbol day sample y_breakout n_breakout y_breakdown n_breakdown atr_relative_diff".split(),
    )
    return stats


def build_us(root: Path, index: Path, target: Path) -> None:
    if target.exists() or root.resolve() in target.resolve().parents:
        raise ValueError("Use a new directory outside the source snapshot")
    evidence = inputs(root)
    evidence["^NDX.json"] = sha256(index.read_bytes()).hexdigest()
    stocks = members(root)
    days = sorted(US.sessions(FIRST, AS_OF))
    target.parent.mkdir(exist_ok=True, parents=True)
    with (
        TemporaryDirectory(dir=target.parent) as tmp,
        duckdb.connect(":memory:", config={"threads": 2}) as db,
    ):
        out = Path(tmp) / "release"
        out.mkdir()
        load_tables(db, root, stocks, days)
        store = HistoryStore(out)
        store.merge(
            Request("NDX", US, "1d", FIRST, AS_OF, {}),
            index_quotes(db, index, days, out),
        )
        quality = []
        audit: list[dict] = []
        actions: list[dict] = []
        pairs: list[tuple] = []
        for s, name in sorted(stocks.items()):
            row = publish_symbol(db, store, s, days, actions, audit, pairs)
            quality.append(dict(**row, name=name))
        write_csv(out / "us_actions.csv", actions)
        write_csv(out / "quality.csv", quality)
        write_csv(out / "exceptions.csv", audit)
        stats = sensitivity(pairs, out)
        write_json(out / "sensitivity.json", stats)
        write_json(
            out / "manifest.json",
            dict(
                schema=3,
                market="US",
                index="NDX",
                as_of=str(AS_OF),
                membership="current snapshot only",
                basis="split units; cash ex-date, no withholding",
                evidence=evidence,
                index_url=INDEX_URL,
                cutoffs=BOUNDARIES,
                partitions=hashes(out, "*/*/*/*.parquet"),
                events=hashes(out, "us_actions.csv"),
                audit=hashes(out, "*.csv"),
                created=datetime.now(timezone.utc).isoformat(),
            ),
        )
        out.rename(target)
