"""Download immutable public US daily source files, separately from the PIT release."""

from __future__ import annotations

import argparse
import csv
import json
import re
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from os import link
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import local
from time import sleep

import requests
import duckdb

REPO = "younginpiniti/us-stocks-daily-all"
REV = "eba2f6386da3583e157f90ee821df7c71c5bdf63"
TREE = f"https://huggingface.co/api/datasets/{REPO}/tree/{REV}/data/chunks/all"
LISTING = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqtraded.txt"
YAHOO = "AmirTrader/YahooFinance"
YREV = "5ea2057ac7382186ad3828232598d69445094508"
clients = local()
SP_FILE = "all_sp500_prices_2000_2024_delisted_include.csv"
SP_URL = "https://huggingface.co/datasets/finsaber-team/FINSABER-reproduce/resolve/ba3a6907a29027b1f40da3381f3bc834e08e99a6/data/price/all_sp500_prices_2000_2024_delisted_include.csv"
SP_SHA = "f67e3972dceefbbdf6c17b84b30957a7b83518401955fff8ae0bc4ae206fa83f"
DELISTED = "https://raw.githubusercontent.com/quotelinks/us-delisted-companies/main/delisted_companies.csv"
STATE_SHA = "f65657423ecd5ffd81333ad2bf7fb97b91de6076428c73d632373538b321009c"
INDEX_SHA = "d0e92abf7847b5ec23229144f63c668d79430be0f3c69fea67d6dd1cd8f84655"
STATE_URL = f"https://huggingface.co/datasets/{YAHOO}/resolve/{YREV}/data/state/ingestion_state.parquet"


def session() -> requests.Session:
    if not hasattr(clients, "http"):
        clients.http = requests.Session()
    http: requests.Session = clients.http
    return http


def publish(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent) as temp:
        temp.write(payload)
        temp.flush()
        link(temp.name, path)


def download(url: str, path: Path, expected: str | None = None) -> None:
    """Never overwrite a saved input; verify before publishing a response."""
    for attempt in range(6):
        try:
            if path.exists():
                payload = path.read_bytes()
            else:
                response = session().get(url, timeout=(10, 35))
                if response.status_code == 429:
                    sleep(int(response.headers.get("Retry-After", "60")))
                response.raise_for_status()
                payload = response.content
            if expected and sha256(payload).hexdigest() != expected:
                raise ValueError(f"Checksum mismatch: {path}")
            if path.suffix == ".json":
                json.loads(payload)
            elif path.suffix == ".parquet":
                if payload[:4] != b"PAR1" or payload[-4:] != b"PAR1":
                    raise ValueError(f"Not parquet: {path}")
            elif path.suffix == ".txt":
                if (
                    not payload.startswith(b"Nasdaq Traded|Symbol|")
                    or b"File Creation Time:" not in payload
                ):
                    raise ValueError("Invalid Nasdaq directory")
            elif path.name == "delisted_companies.csv":
                if not payload.startswith(b"symbol,company,exchange,year,outcome,"):
                    raise ValueError("Invalid delisting event file")
            if not path.exists():
                publish(path, payload)
            return
        except (requests.RequestException, ValueError) as e:
            if path.exists() or attempt == 5:
                raise RuntimeError(
                    f"Failed to verify {path}: {type(e).__name__}"
                ) from None
            sleep(min(2**attempt, 12))


def history_files(root: Path) -> list[dict]:
    files: list[dict] = json.loads((root / "chunks.json").read_bytes())
    if len(files) != 114 or len({f["path"] for f in files}) != len(files):
        raise ValueError("Unexpected file count")

    train = json.loads((root / "train.json").read_bytes())
    files.append(
        next(x for x in train if x["path"] == "data/train-00000-of-00001.parquet")
    )
    return files


def fetch(root: Path) -> None:
    if (root / "manifest.json").exists():
        raise FileExistsError("Frozen snapshot: use verify or a fresh directory")
    root.mkdir(exist_ok=True, parents=True)
    download(TREE, root / "chunks.json")
    download(TREE.removesuffix("/chunks/all"), root / "train.json")
    fetch_pages(root)
    validate_index(root)
    files = history_files(root)

    def chunk(item: dict) -> None:
        name = item["path"]
        download(
            f"https://huggingface.co/datasets/{REPO}/resolve/{REV}/{name}",
            root / "history" / Path(name).name,
            item["lfs"]["oid"],
        )

    with ThreadPoolExecutor(max_workers=5) as pool:
        jobs = [pool.submit(chunk, item) for item in files]
        directory = pool.submit(download, LISTING, root / "nasdaqtraded.txt")
        for i, job in enumerate(jobs, 1):
            job.result()
            if i % 10 == 0 or i == len(files):
                print(f"verified {i}/{len(files)}", flush=True)
        directory.result()
    download(STATE_URL, root / "ingestion_state.parquet", STATE_SHA)
    download(SP_URL, root / SP_FILE, SP_SHA)
    download(DELISTED, root / "delisted_companies.csv")
    fetch_yahoo(root)


def yahoo_files(root: Path) -> list[dict]:
    files = [
        item
        for i in range(7)
        for item in json.loads((root / f"yahoo_tree_{i}.json").read_bytes())
    ]
    if len(files) != 6892 or len({item["path"] for item in files}) != len(files):
        raise ValueError("Incomplete Yahoo file index")
    if any(
        not re.fullmatch(r"data/daily/[A-Za-z0-9._-]+\.parquet", item["path"])
        for item in files
    ):
        raise ValueError("Unexpected ticker path")
    return files


def fetch_yahoo(root: Path) -> None:
    files = yahoo_files(root)

    def get(item: dict) -> str:
        name: str = item["path"]
        try:
            download(
                f"https://huggingface.co/datasets/{YAHOO}/resolve/{YREV}/{name}",
                root / "yahoo" / Path(name).name,
                item["lfs"]["oid"],
            )
        except RuntimeError:
            return name
        return ""

    failures = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for i, failed in enumerate(pool.map(get, files), 1):
            if failed:
                failures.append(failed)
            if i % 250 == 0 or i == len(files):
                print(f"Yahoo: {i}/{len(files)}, failed: {len(failures)}", flush=True)
    if failures:
        raise RuntimeError(f"Retry missing Yahoo files: {failures[:8]}")


def validate_index(root: Path) -> None:
    rows = [
        (f["path"], f["lfs"]["oid"]) for f in history_files(root) + yahoo_files(root)
    ]
    canonical = json.dumps(sorted(rows), separators=(",", ":")).encode()
    if sha256(canonical).hexdigest() != INDEX_SHA:
        raise ValueError("Source list or publisher digests changed")


def fetch_pages(root: Path) -> None:
    prefix = f"https://huggingface.co/api/datasets/{YAHOO}/tree/{YREV}/data/daily"
    url = prefix + "?limit=1000"
    if all((root / f"yahoo_tree_{i}.json").is_file() for i in range(7)):
        return
    for i in range(7):
        if not url.startswith(prefix + "?"):
            raise ValueError("Unexpected pagination URL")
        for attempt in range(6):
            try:
                r = session().get(url, timeout=(12, 20))
                r.raise_for_status()
                items = r.json()
                break
            except (requests.RequestException, ValueError):
                if attempt == 5:
                    raise
                sleep(2**attempt)
        path = root / f"yahoo_tree_{i}.json"
        if path.exists():
            if json.loads(path.read_bytes()) != items:
                raise ValueError("Inconsistent saved page")
        else:
            publish(path, r.content)
        url = r.links.get("next", {}).get("url", "")


def digest(path: Path) -> str:
    h = sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1024**2), b""):
            h.update(b)
    return h.hexdigest()


def checksums(root: Path) -> dict[str, str]:
    validate_index(root)
    expected = {SP_FILE: SP_SHA, "ingestion_state.parquet": STATE_SHA}
    for folder, items in [
        ("history", history_files(root)),
        ("yahoo", yahoo_files(root)),
    ]:
        expected.update(
            {f"{folder}/{Path(r['path']).name}": r["lfs"]["oid"] for r in items}
        )
    names = set(expected) | {
        "chunks.json",
        "train.json",
        "nasdaqtraded.txt",
        "delisted_companies.csv",
        *(f"yahoo_tree_{i}.json" for i in range(7)),
    }
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if actual - {"manifest.json"} != names:
        raise ValueError(
            f"Missing or extra files: {sorted((actual - {'manifest.json'}) ^ names)[:10]}"
        )
    hashes = {name: digest(root / name) for name in sorted(names)}
    for name, checksum in expected.items():
        if hashes[name] != checksum:
            raise ValueError(f"Bad checksum: {name}")
    return hashes


def listing(root: Path) -> dict[str, dict]:
    lines = (root / "nasdaqtraded.txt").read_text(encoding="utf-8-sig").splitlines()
    if not lines[-1].startswith("File Creation Time:"):
        raise ValueError("Invalid Nasdaq footer")
    return {
        row["Symbol"]: row
        for row in csv.DictReader(lines[:-1], delimiter="|")
        if row["Test Issue"] == "N"
    }


def feeds(root: Path) -> dict[str, str]:
    # Keep corporate action bases separate; never coalesce rows by ticker.
    history = str(root / "history/*.parquet").replace("'", "''")
    recent = str(root / "yahoo/*.parquet").replace("'", "''")
    sp = str(root / SP_FILE).replace("'", "''")
    return {
        "history": f"""select ticker, try_cast(date as date) d, open o, high h, low l, close c, volume v
                from read_parquet('{history}')""",
        "yahoo": f"""select parse_filename(filename,true) ticker, try_cast(date as date) d, open o, high h, low l, close c, adj_close a, volume v
                from read_parquet('{recent}',filename=true)""",
        "sp500": f"""select symbol ticker,try_cast(date as date) d, try_cast(open as double) o,
                try_cast(high as double) h, try_cast(low as double) l, try_cast(close as double) c,
                try_cast(volume as double) v from read_csv('{sp}',header=true,all_varchar=true)""",
    }


def profile(db: duckdb.DuckDBPyConnection, sql: str) -> list[dict]:
    # Per-ticker exact daily key check. One raw record may be flagged for multiple reasons.
    cur = db.execute(f"""
        with bars as ({sql})
        select ticker, min(d) as first_day, max(d) as last_day, count(*) as bars,
            count(d)-count(distinct d) as duplicates,
            countif(d is null or ticker is null or ticker='') as invalid_keys,
            countif(not coalesce(isfinite(o) and isfinite(h) and isfinite(l) and isfinite(c)
                and l>0 and l<=least(o,c) and h>=greatest(o,c), false)) as invalid_ohlc,
            countif(v is null or not isfinite(v) or v<0) as invalid_volume,
            countif(v=0) as zero_volume
        from bars group by ticker order by ticker""")
    names = [col[0].lower() for col in cur.description]
    return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]


def aggregate(rows: list[dict]) -> dict:
    return dict(
        symbols=len(rows),
        first_day=str(min(r["first_day"] for r in rows if r["first_day"])),
        last_day=str(max(r["last_day"] for r in rows if r["last_day"])),
        **{
            k: sum(r[k] for r in rows)
            for k in (
                "bars",
                "duplicates",
                "invalid_keys",
                "invalid_ohlc",
                "invalid_volume",
                "zero_volume",
            )
        },
    )


def compare_year(db: duckdb.DuckDBPyConnection, root: Path) -> dict:
    """Compare 2025 endpoint returns for shared labels, not absolute price levels."""
    queries = feeds(root)
    row = db.execute(f"""
        with history as ({queries["history"]}), recent as ({queries["yahoo"]}),
        pairs as (
            select h.ticker, h.d, h.c as old_c, y.c as new_c, y.a as new_adj
            from history h join recent y using(ticker,d)
            where h.d in (date '2025-01-02',date '2025-12-31')
              and h.v>0 and y.v>0 and h.c>0 and y.c>0 and y.a>0
        ), returns as (
            select ticker,
              arg_max(old_c,d)/arg_min(old_c,d) long_series,
              arg_max(new_c,d)/arg_min(new_c,d) close_series,
              arg_max(new_adj,d)/arg_min(new_adj,d) adj_series
            from pairs group by ticker having count(*)=2 and count(distinct d)=2
        )
        select count(*), countif(abs(long_series-close_series)<=0.005),
            countif(abs(long_series-adj_series)<=0.005)
        from returns
    """).fetchone()
    if not row:
        raise ValueError("No return comparison")
    return dict(
        tickers=row[0], close_within_0_5pp=row[1], adj_close_within_0_5pp=row[2]
    )


def audit(root: Path, target: Path) -> None:
    """Inspect originals without altering prices, merging symbols, or filling gaps."""
    if target.exists() or target.resolve().is_relative_to(root.resolve()):
        raise ValueError("Use a fresh report directory outside raw data")
    manifest = verify(root)
    directory = listing(root)
    stats: dict = {}
    all_rows: list[dict] = []
    symbols: dict[str, set[str]] = {}
    end_dates: dict[str, dict] = {}
    with duckdb.connect(
        config={
            "threads": 2,
            "memory_limit": "420MB",
            "preserve_insertion_order": False,
        }
    ) as db:
        db.execute("set enable_progress_bar=false")
        for name, sql in feeds(root).items():
            rows = profile(db, sql)
            stats[name] = aggregate(rows)
            end_dates[name] = {r["ticker"]: r["last_day"] for r in rows}
            symbols[name] = set(end_dates[name])
            all_rows.extend(dict(source=name, **row) for row in rows)
            print(name, stats[name], flush=True)
        stats["2025_endpoint_returns"] = compare_year(db, root)
    with (root / "delisted_companies.csv").open(encoding="utf-8-sig") as stream:
        events = list(csv.DictReader(stream))
    names = set.union(*symbols.values())
    coverage = []
    for ticker in sorted(names | directory.keys()):
        ref = directory.get(ticker, {})
        variant = ticker.replace(".", "-")
        coverage.append(
            dict(
                ticker=ticker,
                listing=ref.get("Listing Exchange", ""),
                etf=ref.get("ETF", ""),
                security=ref.get("Security Name", ""),
                possible_alias=variant
                if ref
                and ticker not in symbols["yahoo"]
                and variant in symbols["yahoo"]
                else "",
                **{name: end_dates[name].get(ticker) for name in symbols},
            )
        )
    listed = {s for s, r in directory.items() if r["ETF"] == "N"}
    exchanges = {}
    for venue in sorted({r["Listing Exchange"] for r in directory.values()}):
        group = {s for s in listed if directory[s]["Listing Exchange"] == venue}
        exchanges[venue] = dict(
            non_etf=len(group),
            yahoo_exact=len(group & symbols["yahoo"]),
            historical_exact=len(group & names),
        )
    stats["reference"] = dict(
        delisting_events=len(events),
        directory_non_test=len(directory),
        non_etf=len(listed),
        exchanges=exchanges,
        distinct_labels=len(names),
        yahoo_history_intersection=len(symbols["yahoo"] & symbols["history"]),
        only_sp500=len(symbols["sp500"] - (symbols["history"] | symbols["yahoo"])),
        latest_yahoo=sum(
            str(d) >= "2026-12-16" for d in end_dates["yahoo"].values() if d
        ),
    )
    target.mkdir(parents=True)
    for filename, data in [("quality.csv", all_rows), ("coverage.csv", coverage)]:
        with (target / filename).open("x", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(data[0]))
            writer.writeheader()
            writer.writerows(data)
    with (target / "summary.json").open("x", encoding="utf-8") as stream:
        json.dump(
            dict(
                manifest_sha256=digest(root / "manifest.json"),
                sources=manifest["sources"],
                stats=stats,
            ),
            stream,
            indent=2,
            ensure_ascii=False,
        )
    print(stats["reference"])


def freeze(root: Path) -> None:
    files = checksums(root)
    meta = dict(
        schema=1,
        purpose="US raw snapshots only; not an executable PIT universe",
        sources=dict(
            history=f"https://huggingface.co/datasets/{REPO}/tree/{REV}",
            yahoo=f"https://huggingface.co/datasets/{YAHOO}/tree/{YREV}",
            sp500=SP_URL,
            directory=LISTING,
            delisted=DELISTED,
        ),
        directory_footer=(root / "nasdaqtraded.txt").read_text().splitlines()[-1],
        files=files,
    )
    publish(
        root / "manifest.json", json.dumps(meta, indent=2, ensure_ascii=False).encode()
    )


def verify(root: Path) -> dict:
    manifest: dict = json.loads((root / "manifest.json").read_bytes())
    if manifest.get("schema") != 1 or checksums(root) != manifest["files"]:
        raise ValueError("Raw snapshot does not match its manifest")
    print(f"Verified {len(manifest['files'])} inputs", flush=True)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["fetch", "verify", "audit"])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.action == "fetch":
        fetch(args.root)
        freeze(args.root)
    elif args.action == "verify":
        verify(args.root)
    else:
        if not args.output:
            parser.error("audit needs --output")
        audit(args.root, args.output)


if __name__ == "__main__":
    main()
