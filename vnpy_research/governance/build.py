"""Build an isolated, reproducible cache from frozen evidence."""

from collections import Counter
from dataclasses import asdict, replace
from datetime import date, datetime, time, timezone, timedelta
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from ..data import HistoryStore, Quote, Request
from ..markets import MARKETS
from ..reporting import write_csv, write_json
from .reconcile import ACTIONS, daily, recover, factor


def hashes(root: Path, pattern: str) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.glob(pattern))
    }


def build(root: Path, references: Path, target: Path) -> None:
    if (root / "manifest.json").exists():
        raise ValueError("Build from raw data, not a governed release")
    if target.exists():
        raise FileExistsError(f"Choose a new release directory: {target}")
    if root.resolve() in target.resolve().parents:
        raise ValueError("Output must be separate from the input cache")
    source = hashes(root, "*/*/*/*.parquet")
    evidence = hashes(references, "*.json")
    if not source or not evidence:
        raise ValueError("Empty cache or missing reference files")
    for file in source:
        market, symbol, interval, _ = Path(file).parts
        if interval not in ("1d", "1h") or not (root / market / symbol / "1d").is_dir():
            raise ValueError(f"Unsupported partition or missing daily basis: {file}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        out = Path(tmp) / "release"
        out.mkdir()
        audit = Builder(root, references, out)
        for directory in sorted(root.glob("*/*/1d")):
            audit.process(directory.parent.parent.name, directory.parent.name)
        if source != hashes(root, "*/*/*/*.parquet") or evidence != hashes(
            references, "*.json"
        ):
            raise ValueError("Source changed during audit")
        audit.finish(source, evidence)
        out.rename(target)


class Builder:
    def __init__(self, root: Path, references: Path, out: Path) -> None:
        self.old = HistoryStore(root)
        self.new = HistoryStore(out)
        self.refs = references
        self.created = datetime.now(timezone.utc).isoformat()
        self.changes: list[dict] = []
        self.summary: list[dict] = []
        self.actions: list[dict] = []
        self.origins: dict[str, dict] = {}
        self.calendars: dict[tuple, dict] = {}

    def load(
        self, code: str, symbol: str, interval: str, optional: bool = False
    ) -> dict:
        path = self.refs / f"{symbol}.{interval}.json"
        if optional and not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf8"))
        if data["symbol"] != symbol or data["market"] != code:
            raise ValueError(f"Unexpected reference identifier {path}")
        points: dict = data.pop("days" if interval in ("1d", "check") else "points")
        if not points:
            raise ValueError(f"Empty reference {path}")
        self.origins[path.name] = data
        return points

    def note(
        self,
        stamp: datetime,
        why: str,
        old: Quote | None,
        new: Quote | None,
        raw: Any = None,
    ) -> None:
        self.changes.append(
            dict(
                market=self.code,
                symbol=self.symbol,
                interval=self.interval,
                stamp=stamp.isoformat(),
                reason=why,
                old=json.dumps(asdict(old), default=str) if old else "",
                reference=json.dumps(raw) if raw else "",
                new=json.dumps(asdict(new), default=str) if new else "",
            )
        )

    def read(self, interval: str) -> tuple[Request, dict[datetime, Quote], dict]:
        self.interval = interval
        rules = MARKETS[self.code]
        folder = self.old.root / self.code / self.symbol / interval
        years = sorted(int(f.stem) for f in folder.glob("*.parquet"))
        req = Request(
            self.symbol,
            rules,
            interval,
            date(years[0], 1, 1),
            date(years[-1], 12, 31),
            {},
        )
        rows = self.old.read(req)
        start, end = min(rows).date(), max(rows).date()
        if start == end:
            calendar = rules.sessions(start, end + timedelta(days=1))
            return req, rows, {d: slots for d, slots in calendar.items() if d == start}
        key = (self.code, start, end)
        if key not in self.calendars:
            self.calendars[key] = rules.sessions(start, end)
        return req, rows, self.calendars[key]

    def save(
        self,
        req: Request,
        bars: list[Quote],
        old: dict[datetime, Quote],
        expected: int,
        missing: int,
    ) -> None:
        if any(not q.valid() for q in bars):
            raise ValueError(f"Invalid generated quote: {req.symbol}")
        self.new.merge(req, bars)
        counts = Counter(q.quality for q in bars)
        self.summary.append(
            dict(
                market=self.code,
                symbol=self.symbol,
                interval=self.interval,
                before=len(old),
                after=len(bars),
                expected=expected,
                unavailable=missing,
                corrections=sum(
                    counts[k]
                    for k in (
                        "filled_daily",
                        "replaced_zero",
                        "filled_hour",
                        "filled_30m",
                        "relabeled_tail",
                        "confirmed_index",
                        "confirmed_close",
                        "confirmed_range",
                        "official_close",
                    )
                ),
                conflicts=sum(v for k, v in counts.items() if k.endswith("conflict")),
                statuses=json.dumps(counts, sort_keys=True),
            )
        )

    def process(self, code: str, symbol: str) -> None:
        self.code, self.symbol = code, symbol
        req, old, sessions = self.read("1d")
        reference = self.load(code, symbol, "1d")
        checks = (
            {} if symbol in ("CSI300", "SP500") else self.load(code, symbol, "check")
        )
        dates = {str(day) for day in sessions}
        if not dates.intersection(reference) or (
            checks and not dates.intersection(checks)
        ):
            raise ValueError(f"No overlapping reference dates: {symbol}")
        splits = {q.stamp.date(): q.split for q in old.values() if q.split}
        regimes: dict[float, list[bool]] = {}
        if checks and symbol != "HSI":
            # Validate each adjustment regime independently before splicing.
            for stamp, quote in old.items():
                raw = reference.get(str(stamp.date()))
                if quote.volume and raw and raw[3] > 0:
                    scale = factor(symbol, stamp.date(), splits)
                    regimes.setdefault(scale, []).append(
                        abs(quote.close / (raw[3] * scale) - 1) < 0.02
                    )
            if not regimes or any(
                sum(matches) * 2 <= len(matches) for matches in regimes.values()
            ):
                raise ValueError(f"Price basis mismatch: {symbol}")
        for d, r in splits.items():
            self.actions.append(
                dict(
                    symbol=symbol,
                    date=d,
                    event="split",
                    price_multiplier=1 / r,
                    source="cached daily split",
                )
            )
        for d, mult, event, source in ACTIONS.get(symbol, []):
            if req.first <= d <= req.last:
                self.actions.append(
                    dict(
                        symbol=symbol,
                        date=d,
                        event=event,
                        price_multiplier=mult,
                        source=source,
                    )
                )
        days: dict[date, Quote] = {}
        stamps = {datetime.combine(d, time.min, req.rules.tz) for d in sessions}
        for stamp in sorted(old.keys() - stamps):
            if old[stamp].volume or old[stamp].dividend or old[stamp].split:
                raise ValueError(f"Off-calendar activity: {symbol} {stamp}")
            self.note(stamp, "off_calendar", old[stamp], None)
        for stamp in sorted(stamps):
            d = stamp.date()
            prev = old.get(stamp)
            raw = reference.get(str(d))
            check = checks.get(str(d))
            evidence = {"primary": raw, "check": check}
            q = daily(symbol, stamp, prev, raw, splits, check)
            if (
                q
                and q.quality in ("filled_daily", "replaced_zero")
                and q.factor not in regimes
            ):
                raise ValueError(f"Unknown adjustment basis: {symbol} {stamp}")
            if q is None:
                self.note(stamp, "missing_daily", prev, None, evidence)
                continue
            if q.source == "legacy":
                q = replace(q, source="legacy:daily")
            q = replace(q, updated_at=self.created)
            if q.dividend:
                self.actions.append(
                    dict(
                        symbol=symbol,
                        date=d,
                        event="cash",
                        price_multiplier="",
                        cash_before=prev.dividend if prev else 0,
                        cash_after=q.dividend,
                        source="cached dividend",
                    )
                )
            if q.quality not in ("matched", "official", "unverified"):
                self.note(stamp, q.quality, prev, q, evidence)
            if prev and q.dividend != prev.dividend:
                self.note(stamp, "cash_basis", prev, q, raw)
            if symbol == "CSI300" and raw:
                self.note(stamp, "index_units", prev, q, raw)
            days[d] = q
        self.save(
            req,
            list(days.values()),
            old,
            len(stamps),
            len(stamps)
            - len(days)
            + sum(
                not q.volume
                for q in days.values()
                if symbol not in ("CSI300", "HSI", "SP500")
            ),
        )
        if (self.old.root / code / symbol / "1h").is_dir():
            self.hours(days)

    def hours(self, days: dict[date, Quote]) -> None:
        req, old, sessions = self.read("1h")
        points = self.load(self.code, self.symbol, "1h", optional=self.code == "CN")
        smaller = self.load(self.code, self.symbol, "30m", optional=True)
        bars = []
        missing = total = 0
        for d, slots in sessions.items():
            day = days.get(d)
            used = 0.0
            for slot in slots:
                prev = old.get(slot.start)
                if day and not day.volume:
                    if prev and prev.volume:
                        raise ValueError(
                            f"Positive volume on no-trade day: {self.symbol} {d}"
                        )
                    continue
                total += 1
                if prev and prev.valid() and prev.volume:
                    q = replace(
                        prev,
                        quality="original",
                        source="legacy:hourly"
                        if prev.source == "legacy"
                        else prev.source,
                    )
                else:
                    candidate = recover(
                        slot,
                        points,
                        smaller,
                        day,
                        self.code == "HK" and len(slots) == 3,
                        used,
                    )
                    if not candidate:
                        missing += 1
                        self.note(
                            slot.start,
                            "missing_tail" if slot == slots[-1] else "missing_hour",
                            prev,
                            None,
                        )
                        continue
                    q = candidate
                    self.note(slot.start, q.quality, prev, q)
                if day and (q.high > day.high + 0.0051 or q.low < day.low - 0.0051):
                    q = replace(q, quality="range_conflict")
                    self.note(slot.start, q.quality, prev, q)
                used += q.volume
                bars.append(replace(q, updated_at=self.created))
        self.save(req, bars, old, total, missing)

    def finish(self, source: dict, evidence: dict) -> None:
        folder = self.new.root
        write_csv(folder / "quality.csv", self.summary)
        write_csv(
            folder / "changes.csv",
            self.changes,
            "market symbol interval stamp reason old reference new".split(),
        )
        write_csv(
            folder / "actions.csv",
            self.actions,
            "symbol date event price_multiplier cash_before cash_after source".split(),
        )
        write_json(
            folder / "manifest.json",
            dict(
                schema=1,
                created=self.created,
                basis="split + documented rights/in-specie factors, cash separate",
                inputs=source,
                references=evidence,
                origins=self.origins,
                partitions=hashes(folder, "*/*/*/*.parquet"),
            ),
        )
