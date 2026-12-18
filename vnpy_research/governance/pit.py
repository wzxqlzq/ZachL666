"""Build one immutable, daily PIT release from frozen inputs, without network access."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import json

import duckdb

from ..markets import MARKETS
from ..reporting import write_csv, write_json
from . import pit_cn, pit_us
from .build import hashes
from .cn import checksum
from .terminals import ALTABA, DISTRIBUTIONS, terms
from .membership import START, PRELOAD, AS_OF, Snapshots, csi, ndx, publish_membership


def audit(
    db: duckdb.DuckDBPyConnection,
    out: Path,
    code: str,
    snapshots: Snapshots,
    days: list[date],
    ends: dict[str, date],
    root: Path,
) -> dict:
    periods = publish_membership(out, code, snapshots, days)
    symbols = set().union(*snapshots.values())
    index = "NDX" if code == "US" else "CSI300"
    db.execute("create temp table sessions as select unnest(?) d", [days])
    db.execute(
        "create temp table intervals as select symbol,entry,until from read_csv(?)",
        [str(out / f"{code}_intervals.csv")],
    )
    if db.execute(
        """select symbol,d from quotes group by all having count(*)!=1 limit 1"""
    ).fetchone():
        raise ValueError("Duplicate quote")
    if db.execute(
        """select 1 from quotes anti join sessions using(d) limit 1"""
    ).fetchone():
        raise ValueError("Off-calendar quote")
    if db.execute("""select symbol,d from quotes where
        not coalesce(isfinite(o+h+l+c+v) and l>0 and h>=greatest(o,c) and l<=least(o,c)
        and (v>0 or quality in ('index','suspended')),false) limit 1""").fetchone():
        raise ValueError(f"Invalid {code} quote")
    totals = db.execute("""select symbol,min(d),max(d),max(d) filter(where quality not in ('suspended','quarantine')),
        count(*),countif(quality='suspended') from quotes group by 1 order by 1""").fetchall()
    if {r[0] for r in totals} != symbols | {index}:
        raise ValueError(f"Missing security in {code}")
    securities = []
    for s, first, last, trade, n, halts in totals:
        if s == index:
            continue
        terminal = ends.get(s)
        if terminal and last >= terminal or not terminal and last != AS_OF:
            raise ValueError(f"Invalid listing boundary {s} {last}")
        securities.append(
            dict(
                symbol=s,
                first_bar=first,
                last_bar=last,
                last_trade=trade,
                end_exclusive=terminal,
                rows=n,
                suspended=halts,
                **terms(db, root, s, terminal),
            )
        )
    write_csv(out / f"{code}_securities.csv", securities)
    if code == "US":
        if any(
            date.fromisoformat(day) not in days
            or date.fromisoformat(day) <= ends["YHOO.NASDAQ"]
            for day in DISTRIBUTIONS
        ):
            raise ValueError("Invalid post-dissolution payment date")
        write_csv(
            out / "US_liquidations.csv",
            [
                dict(symbol="YHOO.NASDAQ", paid=day, per_share=amount, reference=ALTABA)
                for day, amount in DISTRIBUTIONS.items()
            ],
        )
    db.execute(
        "create temp table security as from read_csv(?)",
        [str(out / f"{code}_securities.csv")],
    )
    db.execute("""create temp table coverage as
        select i.symbol,d,case when d>=end_exclusive::date then 'terminal'
        when q.quality is null then 'missing' else q.quality end quality,
        d<first_bar as before_listing
        from intervals i join sessions on d>=entry and d<until
        join security s using(symbol) left join quotes q using(symbol,d)""")
    counts = dict(
        db.execute("select quality,count(*) from coverage group by 1").fetchall()
    )
    by_day = db.execute(
        """select d,count(*),count(distinct symbol),
        countif(quality='suspended'), countif(quality='terminal'),
        countif(quality in ('quarantine','missing')),countif(before_listing),
        countif(symbol not in (select symbol from intervals where until>?))
        from coverage group by d order by d""",
        [AS_OF],
    ).fetchall()
    if [r[0] for r in by_day] != [day for day in days if day >= START]:
        raise ValueError(f"Calendar gap in {code} membership")
    uncovered = counts.get("missing", 0) + counts.get("quarantine", 0)
    if uncovered > sum(counts.values()) * 0.001 or (
        code == "CN" and counts.get("terminal")
    ):
        raise ValueError(f"Insufficient {code} membership coverage")
    rows = []
    for d, total, unique, halt, terminal, gap, early, former in by_day:
        if (
            unique != total
            or early
            or (total != 300 if code == "CN" else not 100 <= total <= 105)
        ):
            raise ValueError(f"Invalid {code} membership {d} {total} {early}")
        rows.append(
            dict(
                day=d,
                members=total,
                suspended=halt,
                terminal=terminal,
                missing_or_quarantined=gap,
                absent_from_final=former,
            )
        )
    write_csv(out / f"{code}_sessions.csv", rows)
    if db.execute(
        "select d from sessions anti join (from quotes where symbol=?) using(d) where d>=? limit 1",
        [index, START],
    ).fetchone():
        raise ValueError(f"Missing {index} benchmark")
    db.execute(
        """copy (select * from coverage where quality in ('missing','quarantine','terminal')
         order by symbol,d) to ? (format csv,header true)""",
        [str(out / f"{code}_gaps.csv")],
    )
    db.execute(
        """copy (select symbol,d,o,h,l,c,v,st,source,quality from quotes
          order by symbol,d) to ? (format parquet,compression zstd,row_group_size 16384)""",
        [str(out / f"{code}.parquet")],
    )
    return dict(
        index=index,
        first=str(START),
        last=str(AS_OF),
        reviews=len(snapshots),
        securities=len(symbols),
        final_members=len(snapshots[max(snapshots)]),
        ended=len(ends),
        cash_mergers=sum(row["terminal_type"] == "cash_merger" for row in securities),
        modeled=sum(row["recovery"] is not None for row in securities),
        periods=len(periods),
        sessions=len(rows),
        member_days=sum(counts.values()),
        coverage=counts,
        outside_final_days=sum(row["absent_from_final"] for row in rows),
    )


def build_pit(
    offline: Path,
    root: Path,
    events: Path,
    supplement: Path,
    index_reference: Path,
    output: Path,
) -> None:
    if output.exists():
        raise FileExistsError(output)
    pit = offline / "cn/ashare_pit.duckdb"
    frozen = json.loads((offline / "manifest.json").read_text("utf8"))["files"]
    digests = {}
    for name in (
        "cn/ashare_pit.duckdb",
        "ndx/nasdaq100.json",
        "ndx_index.parquet",
        "ndx_official.parquet",
        "ndx_former_tickers_unverified.parquet",
    ):
        digest = checksum(offline / name)
        if digest != frozen[name]["sha256"]:
            raise ValueError(f"Invalid offline input {name}")
        digests[name] = digest
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        out = Path(tmp)
        markets = {}
        for code, snapshots in (("CN", csi(root)), ("US", ndx(root, offline))):
            days = list(MARKETS[code].sessions(PRELOAD, AS_OF))
            symbols = set().union(*snapshots.values())
            with duckdb.connect(
                str(pit) if code == "CN" else ":memory:",
                read_only=code == "CN",
                config={"threads": 2, "memory_limit": "360MB"},
            ) as db:
                db.execute("set enable_progress_bar=false")
                if code == "CN":
                    ends = pit_cn.prices(db, root, symbols)
                    pit_cn.distributions(db, root, events, supplement, out)
                else:
                    ends = pit_us.prices(
                        db, root, offline, out, symbols, days, index_reference
                    )
                markets[code] = audit(db, out, code, snapshots, days, ends, root)
                print(code, markets[code], flush=True)
        write_json(
            out / "inputs.json",
            dict(
                offline=digests,
                quotes=hashes(offline, "ndx/quotes/*.json"),
                sources={
                    k: v
                    for pattern in (
                        "*.yaml",
                        "*.xls",
                        "hs300/*.csv",
                        "tail/*.csv",
                        "daily/*.csv",
                        "factor/*.js",
                        "cninfo/*.json",
                        "tencent/*.json",
                        "yahoo/*.json",
                    )
                    for k, v in hashes(root, pattern).items()
                },
                rights=hashes(events, "rights_*.json"),
                supplement=checksum(supplement),
                index_reference=checksum(index_reference),
            ),
        )
        write_json(
            out / "manifest.json",
            dict(schema=4, markets=markets, files=hashes(out, "*.*")),
        )
        out.rename(output)
