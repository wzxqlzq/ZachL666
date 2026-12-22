"""Public Binance USD-M BTCUSDT endpoints and checked archive access."""

import concurrent.futures
from datetime import UTC, datetime
import hashlib
import io
import json
from pathlib import Path
import threading
import time
import zipfile

import numpy as np
import polars as pl
import requests

from bars import MINUTE, NAMES, SCALES

SYMBOL = "BTCUSDT"
API = "https://fapi.binance.com/fapi/v1/"
ARCHIVE = "https://data.binance.vision/data/futures/um/"
DAY = MINUTE * 1440
FIELDS = [*NAMES[:6], "close_time", *NAMES[6:], "ignore"]


def sha(content):
    return hashlib.sha256(content).hexdigest()


def utc(ms):
    return datetime.fromtimestamp(int(ms) / 1000, UTC).isoformat(
        timespec="milliseconds"
    )


def ms(dt):
    return int(dt.timestamp() * 1000)


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def dump(path, obj):
    with path.open("x") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, default=int)
        f.write("\n")


class Source:
    def __init__(self, out: Path, workers=4):
        self.out = out
        self.log = (out / "sources.jsonl").open("x")
        self.lock = threading.Lock()
        self.local = threading.local()
        self.pool = concurrent.futures.ThreadPoolExecutor(workers)
        self.missing = []

    def record(self, **event):
        with self.lock:
            print(json.dumps(event, ensure_ascii=False), file=self.log, flush=True)

    def get(self, url, params=None, optional=False):
        if not hasattr(self.local, "session"):
            self.local.session = requests.Session()
        for attempt in range(5):
            wait = 2**attempt
            try:
                r = self.local.session.get(url, params=params, timeout=(10, 35))
                self.record(
                    url=r.url,
                    http=r.status_code,
                    retrieved=utc(time.time() * 1000),
                    size=len(r.content),
                    sha256=sha(r.content),
                )
                if optional and r.status_code == 404:
                    return None
                if r.status_code in (418, 429):
                    wait = max(wait, int(r.headers.get("Retry-After", "60")))
                elif 400 <= r.status_code < 500:
                    raise ValueError((r.url, r.status_code, r.text[:300]))
                r.raise_for_status()
                return r.content
            except requests.RequestException as exc:
                self.record(url=url, params=params, error=str(exc), attempt=attempt + 1)
                if attempt == 4:
                    raise
                time.sleep(wait)

    def api(self, name, **params):
        return json.loads(self.get(API + name, params))

    def archive(self, kind, interval, period):
        freq = "monthly" if len(period) == 7 else "daily"
        filename = f"{SYMBOL}-{interval}-{period}.zip"
        url = f"{ARCHIVE}{freq}/{kind}/{SYMBOL}/{interval}/{filename}"
        payload = self.get(url, optional=True)
        if payload is None:
            return None
        checksum = self.get(url + ".CHECKSUM").decode().split()
        require(
            checksum[0].lower() == sha(payload) and checksum[1].lstrip("*") == filename,
            f"Archive checksum mismatch: {url}",
        )
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            require(len(archive.namelist()) == 1, url)
            raw = archive.read(archive.namelist()[0])
        self.record(verified=url, sha256=checksum[0], csv_sha256=sha(raw))
        return pl.read_csv(
            raw,
            has_header=raw.startswith(b"open_time"),
            schema=dict.fromkeys(FIELDS, pl.String),
        )

    def rest(self, kind, interval, start, stop):
        rows = self.api(
            kind,
            symbol=SYMBOL,
            interval=interval,
            startTime=int(start),
            endTime=int(stop) - 1,
            limit=1500,
        )
        if not rows:
            return None
        require(
            isinstance(rows, list) and all(len(r) == 12 for r in rows), str(rows)[:200]
        )
        return pl.DataFrame(
            rows, schema=dict.fromkeys(FIELDS, pl.String), orient="row", strict=False
        )

    def piece(self, spec):
        kind, interval, period, start, stop = spec
        if period:
            frame = self.archive(kind, interval, period)
            if frame is not None:
                return frame
        return self.rest(kind, interval, start, stop)

    def fetch(self, kind, interval, step, start, stop, monthly):
        specs = []
        if monthly:
            specs.append((kind, interval, utc(start)[:7], start, stop))
        else:
            t = start
            while t < stop:
                end = min(t + 1500 * step, stop)
                period = None
                if (
                    start >= 1577836800000
                    and t % DAY == 0
                    and t + DAY <= stop
                    and step < DAY
                ):
                    end = t + DAY
                    period = utc(t)[:10]
                specs.append((kind, interval, period, t, end))
                t = end
        chunks = [x for x in self.pool.map(self.piece, specs) if x is not None]
        expected = np.arange(start, stop, step, dtype=np.int64)
        df = (
            pl.concat(chunks)
            if chunks
            else pl.DataFrame(schema=dict.fromkeys(FIELDS, pl.String))
        )
        times = df["open_time"].cast(pl.Int64).to_numpy()
        require(np.all(np.diff(times) > 0), f"order/duplicate {kind} {utc(start)}")
        require(np.isin(times, expected).all(), f"off-grid {kind} {utc(start)}")
        gaps = np.setdiff1d(expected, times, assume_unique=True)
        if gaps.size:
            for group in np.split(gaps, np.flatnonzero(np.diff(gaps) != step) + 1):
                for i in range(0, len(group), 1500):
                    part = group[i : i + 1500]
                    extra = self.rest(kind, interval, part[0], part[-1] + step)
                    if extra is not None:
                        df = pl.concat([df, extra])
                    self.record(
                        gap=kind,
                        start=utc(part[0]),
                        end=utc(part[-1]),
                        bars=len(part),
                        restored=0 if extra is None else len(extra),
                    )
            df = df.sort(pl.col("open_time").cast(pl.Int64))
        t = df["open_time"].cast(pl.Int64).to_numpy()
        require(np.all(np.diff(t) > 0) and np.isin(t, expected).all(), "invalid repair")
        missing = np.setdiff1d(expected, t, assume_unique=True)
        if missing.size:
            for group in np.split(
                missing, np.flatnonzero(np.diff(missing) != step) + 1
            ):
                self.missing.append(
                    dict(
                        kind=kind,
                        start=utc(group[0]),
                        end=utc(group[-1]),
                        count=len(group),
                    )
                )
        require(
            (df["close_time"].cast(pl.Int64).to_numpy() == t + step - 1).all(),
            f"close time {kind} {utc(start)}",
        )
        return df


def integers(df, mark=False, scales=SCALES):
    """Parse decimal strings without binary float conversion or silent truncation."""
    fields = NAMES[:5] if mark else NAMES
    scales = (0, 8, 8, 8, 8) if mark else scales
    cols = []
    for name, scale in zip(fields, scales, strict=True):
        s = df[name]
        require(s.null_count() == 0, name)
        if scale == 0:
            col = s.cast(pl.Int64)
        else:
            require(
                not s.str.contains(r"\.\d{" + str(scale) + r"}\d*[1-9]").any(),
                f"unexpected precision {name} {df['open_time'][0]}",
            )
            col = s.cast(pl.Decimal(25, scale)).to_physical().cast(pl.Int64)
        cols.append(col.to_numpy())
    a = np.array(cols, dtype="<i8")
    _, o, h, low, c = a[:5]
    require(
        ((low > 0) & (low <= np.minimum(o, c)) & (np.maximum(o, c) <= h)).all(), "OHLC"
    )
    if not mark:
        v, q, n, b, bq = a[5:]
        require((a[5:] >= 0).all() and (b <= v).all() and (bq <= q).all(), "volume")
        # Daily quote turnover may carry eight fractional digits. Avoid overflow
        # when comparing its upper bound in the exchange's finer units.
        factor = 10 ** (scales[6] - scales[1] - scales[5])
        require(
            (
                (low * v <= q // factor)
                & (-(-q // factor) <= h * v)
                & (low * b <= bq)
                & (bq <= h * b)
            ).all(),
            f"turnover outside range {df['open_time'][0]}",
        )
    return a
