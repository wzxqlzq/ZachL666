"""Build the private pre-2017 supplement. Keep gaps visible, never fill old LIFE with its successor."""

import csv, json, gzip, sys, math, shutil
from datetime import date, datetime, timezone
from pathlib import Path
import yaml, duckdb
from vnpy_research.markets import MARKETS
from .market import rows, save
from .ndx_v9 import sha, ROOT

alias = dict(
    ERTS="EA",
    WFMI="WFM",
    HANS="MNST",
    KFT="MDLZ",
    JOYG="JOY",
    RIMM="BB",
    FB="META",
    PCLN="BKNG",
    CTRP="TCOM",
    SYMC="NLOK",
    LINTA="QRTEA",
    QVCA="QRTEA",
    FOXA="TFCFA",
    NWSA="TFCFA",
    FOX="TFCF",
    VIP="VEON",
)


def ident(t, d):
    if t == "GOOG" and d < "2014-04-03":
        return "GOOGL"
    if t == "LMCA" and d < "2013-01-15":
        return "STRZA"
    return alias.get(t, t)


def membership(base):
    last = set()
    snapshots = {}
    for yr in range(2010, 2017):
        c = yaml.load((base / f"{yr}.yaml").read_text(), Loader=yaml.BaseLoader)
        members = set(c["tickers_on_Jan_1"])
        if last:
            assert members == last
        for d, v in sorted({f"{yr}-01-01": {}, **c["changes"]}.items()):
            rem = set(v.get("difference", []))
            add = set(v.get("union", []))
            assert rem <= members and not add & members
            members = (members - rem) | add
            out = {ident(t, d): t for t in members}
            assert 100 <= len(out) == len(members) <= 110
            if not snapshots or out != snapshots[max(snapshots)]:
                snapshots[d] = out
        last = members
    return snapshots


def yahoo(f):
    data = json.load(gzip.open(f))["chart"]["result"][0]

    def day(x):
        return datetime.fromtimestamp(x, timezone.utc).date().isoformat()

    div = {
        day(x["date"]): x["amount"]
        for x in data.get("events", {}).get("dividends", {}).values()
    }
    q = data["indicators"]["quote"][0]
    return {
        day(t): tuple(q[k][i] for k in ["open", "high", "low", "close", "volume"])
        + (div.get(day(t), 0.0),)
        for i, t in enumerate(data["timestamp"])
    }


def readbars(f):
    z = {}
    with f.open() as g:
        for x in csv.DictReader(g):
            z[x["d"]] = tuple(float(x[k]) for k in ("o", "h", "l", "c", "v")) + (0.0,)
    return z


def clean(v):
    return (
        all(x is not None and math.isfinite(x) and x > 0 for x in v[:5])
        and v[1] + 1e-6 >= max(v[0], v[3])
        and v[2] - 1e-6 <= min(v[0], v[3])
    )


def times(v, k):
    return tuple(x * k for x in v[:4]) + (v[4] / k, v[5] * k)


def build(base, root):
    snapshots = membership(base)
    src = ROOT / "research_data/pit_sources_20261216"
    days = [
        str(d) for d in MARKETS["US"].sessions(date(2009, 1, 1), date(2016, 12, 31))
    ]
    valid = set(days)
    names = sorted(set().union(*snapshots.values()))
    first = {
        r["symbol"].split(".")[0]: r["ticker"]
        for r in csv.DictReader((root / "US_membership.csv").open(encoding="utf-8-sig"))
        if r["effective"] == "2017-01-01"
    }
    assert first == snapshots[max(snapshots)]
    active = {
        d: snapshots[max(k for k in snapshots if k <= d)] for d in days if d >= "2010"
    }
    with duckdb.connect(
        config={
            "threads": 1,
            "memory_limit": "125MB",
            "temp_directory": str(base / "tmp"),
        }
    ) as db:
        anchor = {
            s.split(".")[0]: c
            for s, c in db.execute(
                "select symbol,c from read_parquet(?) where d='2016-12-30'",
                [str(root / "US.parquet")],
            ).fetchall()
        }
    sources = {}
    cache = {}
    for s in names + ["^NDX"]:
        ticker = {"LMCA": "FWONA", "LMCK": "FWONK", "NLOK": "GEN"}.get(s, s)
        f = base / "yh" / (ticker + ".json.gz")
        if f.exists():
            cache[s] = yahoo(f)
            sources[s] = "Yahoo/" + ticker
    # Secondary panels use vendor total-return adjusted OHLC for defunct issues.
    mapping = {
        s: s
        for s in names
        if s not in cache
        and s
        not in [
            "LIFE",
            "MICC",
            "NIHD",
            "VMED",
            "WCRX",
            "BMC",
            "CEPH",
            "FWLT",
            "GENZ",
            "LSXMA",
            "LSXMK",
            "SHPG",
        ]
    }
    mapping.update(FOXA="TFCFA", FOX="TFCF", LINTA="QRTEA")
    for f in ["wiki", "sp"]:
        with gzip.open(base / (f + ".csv.gz"), "rt") as g:
            for r in csv.DictReader(g):
                t = r["ticker" if f == "wiki" else "symbol"]
                if f == "wiki" and t not in mapping:
                    continue
                if f == "sp" and t not in ["BMC", "CEPH", "FWLT", "GENZ"]:
                    continue
                s = mapping.get(t, t)
                d = r["date"]
                if (s == "DELL" and d > "2013-10-29") or (
                    s == "DTV" and d > "2015-07-24"
                ):
                    continue
                if s == "QRTEA" and d >= "2014-10-07":
                    continue
                try:
                    v = tuple(
                        float(r[k]) for k in ("open", "high", "low", "close", "volume")
                    ) + (0.0,)
                    if not clean(v):
                        continue
                    k = (
                        float(r["adj_close" if f == "wiki" else "adjusted_close"])
                        / v[3]
                    )
                    if k > 0:
                        cache.setdefault(s, {})[d] = times(v, k)
                        sources[s] = f + "/" + t
                except (ValueError, ZeroDivisionError):
                    continue
    for s in ["VMED", "WCRX", "MICC", "NIHD"]:
        z = {}
        for f in sorted((base / "qq").glob(s + ".OQ-*.gz")):
            for r in json.load(gzip.open(f))["data"]["us" + s + ".OQ"]["day"]:
                div = (
                    {"2010-09-09": 8.50, "2012-08-29": 4.0}.get(r[0], 0.0)
                    if s == "WCRX"
                    else 0.0
                )
                z[r[0]] = tuple(float(r[j]) for j in [1, 3, 4, 2, 5]) + (div,)
        cache[s] = z
        sources[s] = "Tencent/" + s
    for s in ["SHPG", "LSXMA", "LSXMK", "QVCA"]:
        z = readbars(src / "daily" / f"{s}.csv")
        key = "QRTEA" if s == "QVCA" else s
        cache.setdefault(key, {}).update({d: x for d, x in z.items() if d < "2017"})
        sources[key] = sources.get(key, "") + "Sina/" + s
    for s in ("WFM", "BBBY", "LLTC"):
        if s in anchor:
            continue
        z = readbars(src / "daily" / f"{s}.csv")
        if "2016-12-30" in cache[s] and "2016-12-30" in z:
            k = cache[s]["2016-12-30"][3] / z["2016-12-30"][3]
            cache[s].update(
                {
                    d: times(x, k)
                    for d, x in z.items()
                    if "2017" <= d < "2017-09" and clean(x)
                }
            )
            sources[s] += "+tail"
    report = []
    for s in names + ["^NDX"]:
        a = cache.get(s, {})
        z = {d: v for d, v in a.items() if (d in valid or d >= "2017") and clean(v)}
        act = [d for d, p in active.items() if s in p or s == "^NDX"]
        miss = [d for d in act if d not in z]
        scale = 1.0
        if s in anchor and "2016-12-30" in z:
            scale = anchor[s] / z["2016-12-30"][3]
        if s in first:
            assert s in anchor and "2016-12-30" in z, s
        cache[s] = {d: times(v, scale) for d, v in sorted(z.items())}
        jumps = sorted(
            (round(abs((y[3] + y[5]) / x[3] - 1), 3), b)
            for (a, x), (b, y) in zip(cache[s].items(), list(cache[s].items())[1:])
            if b in active and s in active[b]
        )
        report.append(
            dict(
                symbol=s,
                source=sources.get(s, "unavailable"),
                count=len(act),
                first=act[0],
                last=act[-1],
                missing=len(miss),
                missing_start=miss[:2],
                missing_end=miss[-2:],
                scale=scale,
                largest_jump=jumps[-1:] or "",
            )
        )
    return cache, snapshots, report


def main():
    out = Path(sys.argv[1])
    root = ROOT / "research_data/pit_cn_us_20261216"
    cache, snapshots, quality = build(out / "cache", root)
    core = [x for x in quality if x["symbol"] != "^NDX"]
    print(len(core), sum(x["missing"] for x in core), sum(x["count"] for x in core))
    for x in quality:
        if (
            x["missing"]
            or x["largest_jump"]
            and x["largest_jump"][0][0] > 0.35
            or not 0.75 < x["scale"] < 1.35
        ):
            print(
                x["symbol"],
                x["source"],
                x["missing"],
                x["count"],
                x["missing_start"],
                x["missing_end"],
                round(x["scale"], 4),
                x["largest_jump"],
            )
    if "--freeze" not in sys.argv:
        return
    assert next(x for x in quality if x["symbol"] == "^NDX")["missing"] == 0
    frozen = out / "frozen"
    frozen.mkdir()
    rows(frozen / "coverage.csv", quality)
    save(frozen / "pre_membership.json", snapshots)
    with gzip.open(frozen / "bars.csv.gz", "xt", compresslevel=3) as f:
        w = csv.writer(f)
        w.writerow(["symbol", "date", "o", "h", "l", "c", "v", "cash"])
        for s, z in cache.items():
            for d, v in z.items():
                w.writerow([s, d, *v])
    save(
        frozen / "input_sha256.json",
        {
            str(f.relative_to(out)): sha(f)
            for f in (out / "cache").rglob("*")
            if f.is_file()
        },
    )
    save(out / "frozen_sha256.json", {f.name: sha(f) for f in frozen.glob("*")})
    for name in ["early_history.py", "early_quotes.py", "early_supplement.py"]:
        shutil.copyfile(Path(__file__).with_name(name), out / name)


if __name__ == "__main__":
    main()
