"""Rebuild a governed CN cache in native units. Never mix v1 and v2 prices."""

from dataclasses import asdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

import duckdb
import polars as pl

from ..data import HistoryStore, Quote, Request
from ..data.actions import Action
from ..markets import MARKETS
from ..reporting import write_csv, write_json
from .build import hashes
from .entitlements import ANNOUNCEMENTS, REPORTS, distributions, pages, sina_ratios


def cents(value: float) -> float:
    return float(
        Decimal(str(round(value, 8))).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    )


def checksum(path: Path) -> str:
    h = sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def market_archive(
    out: Path, reports: dict[str, list[dict]], db: duckdb.DuckDBPyConnection
) -> dict:
    """Unreviewed broad coverage is an audit input only, never a fallback for trading."""
    fields = ["SECUCODE", "EX_DIVIDEND_DATE", "EQUITY_RECORD_DATE"]
    cols = {
        "bonus": [
            "PRETAX_BONUS_RMB",
            "BONUS_RATIO",
            "IT_RATIO",
            "NOTICE_DATE",
            "IMPL_PLAN_PROFILE",
            "ASSIGN_PROGRESS",
        ],
        "rights": [
            "PLACING_RATIO",
            "ISSUE_PRICE",
            "PAY_START_DATE",
            "PAY_END_DATE",
            "LISTING_DATE",
            "FIRST_NOTICE_DATE",
        ],
    }
    counts = {}
    for key, rows in reports.items():
        frame = pl.DataFrame(
            [{k: r[k] for k in fields + cols[key]} for r in rows],
            infer_schema_length=None,
        )
        counts[key] = frame.height
        frame.write_parquet(out / f"{key}.parquet")
    archive = [str(out / f"{kind}.parquet") for kind in REPORTS]
    diffs = db.execute(
        """
        with em as (
            select case right(SECUCODE,2) when 'SH' then 'CN:SSE:' else 'CN:SZSE:' end
                ||left(SECUCODE,6) as security_id, EX_DIVIDEND_DATE::date as ex_date,
                count(*) as records
            from read_parquet(?,union_by_name=true)
            where right(SECUCODE,2) in ('SH','SZ') and EX_DIVIDEND_DATE::date <=
                (select max(trade_date) from bars)
            group by 1,2
        ), pit as (
            select security_id, ex_date, back_factor from (
                select *, lag(back_factor) over(partition by security_id order by ex_date) as prev
                from adj_factors
            ) where back_factor != coalesce(prev, 1)
        )
        select security_id, ex_date, records, back_factor
        from em full join pit using (security_id,ex_date)
        where records is null or back_factor is null or records>1 order by 1,2
    """,
        [archive],
    ).fetchall()
    names = ["security_id", "ex_date", "em_rows", "back_factor"]
    write_csv(
        out / "market_review.csv",
        [dict(zip(names, r, strict=True)) for r in diffs],
        names,
    )
    return {**counts, "review_keys": len(diffs)}


def raw_history(
    db: duckdb.DuckDBPyConnection,
    symbol: str,
    old: list[Quote],
    refs: Path,
    cutoff: date,
) -> tuple[list[Quote], dict[date, float], dict[date, float]]:
    code, venue = symbol.split(".")
    sid = f"CN:{venue}:{code}"
    pit = {
        day: row
        for day, *row in db.execute(
            """
        select trade_date,open,high,low,close,volume,preclose,tradestatus
        from bars where security_id=? and adjustflag='3' and trade_date between ? and ?
    """,
            [sid, old[0].stamp.date(), old[-1].stamp.date()],
        ).fetchall()
    }
    ratios = {
        d: prev / f
        for d, f, prev in db.execute(
            """
        select ex_date,back_factor,lag(back_factor) over(order by ex_date)
        from adj_factors where security_id=? order by ex_date
    """,
            [sid],
        ).fetchall()
        if prev
        and prev != f
        and old[0].stamp.date() <= d <= min(cutoff, old[-1].stamp.date())
    }
    tail = [
        json.loads((refs / f"{symbol}.{kind}.json").read_text("utf8"))["days"]
        for kind in ("1d", "check")
    ]
    raw = []
    preclose = {}
    for q in old:
        d = q.stamp.date()
        if d <= cutoff:
            if d not in pit:
                raise ValueError(f"Missing PIT row: {symbol} {d}")
            op, hi, lo, cl, v, prev, status = pit[d]
            preclose[d] = prev
            if (
                status not in (0, 1)
                or bool(status) != bool(q.volume)
                or bool(status) != bool(v)
            ):
                raise ValueError(f"Trading status mismatch: {symbol} {d}")
            if status == 0:
                v = 0
            source = "PIT:raw"
        else:
            op, hi, lo, cl, v = tail[0][str(d)]
            if [op, hi, lo, cl] != tail[1][str(d)][:4] or v <= 0 or not q.volume:
                raise ValueError(f"Unconfirmed tail: {symbol} {d}")
            source = "Sina+Tencent:raw"
        native = Quote(
            q.stamp,
            op,
            hi,
            lo,
            cl,
            v,
            source=source,
            quality="confirmed_raw" if v else "no_trade",
        )
        if not native.valid() or (
            v
            and any(
                abs(a / q.factor - b) > 0.0051
                for a, b in zip(
                    (q.open, q.high, q.low, q.close), (op, hi, lo, cl), strict=True
                )
            )
        ):
            raise ValueError(f"Native price mismatch: {symbol} {d}")
        raw.append(native)
    return raw, ratios, preclose


def reconcile(
    symbol: str,
    root: Path,
    reports: dict[str, list[dict]],
    raw: list[Quote],
    old: list[Quote],
    ratios: dict[date, float],
    preclose: dict[date, float],
) -> list[dict]:
    window = (symbol, raw[0].stamp.date(), raw[-1].stamp.date())
    events = distributions(root, *window, reports)
    sina = sina_ratios(root, *window)
    by_day = {q.stamp.date(): q for q in old}
    if (
        events.keys() != sina.keys()
        or (events.keys() & preclose.keys()) != ratios.keys()
    ):
        raise ValueError(f"Unmatched factor/action dates: {symbol}")
    days = {q.stamp.date(): i for i, q in enumerate(raw)}
    if not events.keys() <= days.keys():
        raise ValueError(f"Missing ex-date: {symbol}")
    result = []
    for day, values in sorted(events.items()):
        i = days[day]
        rec = days.get(values["record"])
        if rec is None or i <= rec or any(q.volume for q in raw[rec + 1 : i]):
            raise ValueError(
                f"Missing record day or intervening trades: {symbol} {day}"
            )
        previous = raw[i - 1].close
        reference = cents(previous * sina[day])
        if day in ratios:
            reference = preclose[day]
            if (
                abs(previous * ratios[day] - reference) > 0.0051
                or abs(previous * sina[day] - reference) > 0.02
            ):
                raise ValueError(f"Factor / reference mismatch: {symbol} {day}")
        event = Action(symbol, ex=day, multiplier=reference / previous, **values)
        v1 = by_day[day]
        cash = v1.dividend / v1.factor * (v1.split or 1)
        result.append(
            dict(
                **asdict(event),
                previous=previous,
                reference=reference,
                factor_source="PIT:preclose" if day in ratios else "Sina:hfq_rounded",
                pit_ratio=ratios.get(day),
                sina_ratio=sina[day],
                legacy_cash=cash,
                proof=ANNOUNCEMENTS.get((symbol, str(day)), (0, ""))[1],
            )
        )
    return result


def build_cn(base: Path, pit: Path, refs: Path, root: Path, output: Path) -> None:
    if output.exists():
        raise FileExistsError(f"Choose a new release directory: {output}")
    manifest = json.loads((base / "manifest.json").read_text("utf8"))
    if manifest["schema"] != 1 or manifest["partitions"] != hashes(
        base, "*/*/*/*.parquet"
    ):
        raise ValueError("Expected an intact governed v1 release")
    proof = hashes(root, "*.json")
    reports = {k: pages(root, k) for k in REPORTS}
    through = date.fromisoformat(
        json.loads((root / "sources.json").read_text("utf8"))["end"]
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with (
        TemporaryDirectory(dir=output.parent) as tmp,
        duckdb.connect(str(pit), read_only=True, config={"threads": 3}) as db,
    ):
        out = Path(tmp) / "release"
        out.mkdir()
        stats = market_archive(out, reports, db)
        cutoff = db.execute("select max(trade_date) from bars").fetchone()
        if not cutoff or not cutoff[0]:
            raise ValueError("Empty PIT database")
        actions = []
        verified = {}
        for directory in sorted((base / "CN").iterdir()):
            s = directory.name
            dest = out / "CN" / s
            if s == "CSI300":
                copytree(directory, dest)
                continue
            req = Request(
                s, MARKETS["CN"], "1d", date(2010, 1, 1), date(2099, 12, 31), {}
            )
            old = list(HistoryStore(base).read(req).values())
            if not old or old[-1].stamp.date() > through:
                raise ValueError(f"Missing corporate action coverage: {s}")
            raw, ratios, preclose = raw_history(db, s, old, refs, cutoff[0])
            actions.extend(reconcile(s, root, reports, raw, old, ratios, preclose))
            HistoryStore(out).merge(req, raw)
            if (directory / "1h").exists():
                copytree(directory / "1h", dest / "1h")
            verified[s] = dict(
                first=str(raw[0].stamp.date()),
                last=str(raw[-1].stamp.date()),
                pit=len(preclose),
                tail=len(raw) - len(preclose),
            )
        if not actions or proof != hashes(root, "*.json"):
            raise ValueError("Missing actions or source changed")
        write_csv(out / "cn_actions.csv", actions)
        write_json(
            out / "manifest.json",
            dict(
                schema=2,
                basis="CN raw OHLC + as-of adjustment",
                v1=checksum(base / "manifest.json"),
                pit=checksum(pit),
                cutoff=str(cutoff[0]),
                evidence=proof,
                verified=verified,
                market_archive=stats,
                price_references={
                    p.name: checksum(p)
                    for s in verified
                    for p in (refs / f"{s}.1d.json", refs / f"{s}.check.json")
                },
                partitions=hashes(out, "*/*/*/*.parquet"),
                events=hashes(out, "cn_actions.csv"),
            ),
        )
        out.rename(output)
