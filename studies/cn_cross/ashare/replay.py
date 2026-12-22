"""Opt-in daily execution study. Do not register these rules in other markets."""

from argparse import ArgumentParser
from dataclasses import asdict
from pathlib import Path
from io import BytesIO, StringIO
from zipfile import ZipFile
import csv
import gzip
import json
import lzma
import os
import sys
import shutil
import duckdb
import numpy as np
from studies.manage import verify, digest
from studies.cn_cross.experiments.replay import ROOT, CODE
from studies.cn_cross.experiments.adaptive import inputs, trial, grid, REFS, PROBE
from studies.cn_cross.experiments.drawdown import write, INITIAL
from studies.cn_cross.experiments.volume_audit import PIN
from studies.cn_cross.validation.metrics import performance
from studies.cn_cross.ashare.book import AShareBook, CASES, CalendarTerms
from studies.cn_cross.ashare.ledger import audit
from vnpy_research.reporting import write_json

KEYS = ("30A-26-VH", "22N-25-FR", "24A-25-FR")


def terms(root, dbfile, sources, data, v):
    inp = json.loads((data / "inputs.json").read_bytes())
    sha = digest(dbfile)
    assert sha == inp["offline"]["cn/ashare_pit.duckdb"]
    universe = sorted(set().union(*v.pools[REFS["B"]]))
    db = duckdb.connect(
        str(dbfile),
        read_only=True,
        config={
            "threads": "1",
            "memory_limit": "450MB",
            "temp_directory": os.environ["TMPDIR"],
        },
    )
    refs = {s: np.zeros((len(v.days), 2)) for s in universe}
    cursor = db.execute(
        """select m.symbol||'.'||m.exchange as vt,cast(b.trade_date as varchar),b.preclose,b.isST from bars b join security_master m using(security_id)
         where b.trade_date between '2017-01-01' and '2026-09-24'
         and m.symbol||'.'||m.exchange in (select unnest(?))""",
        [universe],
    )
    while rows := cursor.fetchmany(5000):
        for s, day, pre, st in rows:
            if day in v.ix:
                refs[s][v.ix[day]] = pre or 0, st
    db.close()
    tail = {}
    for s in universe:
        code = ("sh." if s.endswith(".SSE") else "sz.") + s[:6]
        name = "tail/" + code + ".csv"
        if name not in inp["sources"]:
            continue
        f = sources / name
        tail[name] = digest(f)
        assert tail[name] == inp["sources"][name]
        with f.open(encoding="utf-8-sig") as stream:
            for row in csv.DictReader(stream):
                day = row["date"]
                if day in v.ix and day > "2026-09-24":
                    assert row["code"] == code and row["adjustflag"] == "3"
                    refs[s][v.ix[day]] = float(row["preclose"] or 0), int(row["isST"])
    write_json(root / "prices.json", dict(db=sha, tail=tail, universe=universe))
    return CalendarTerms(v, refs)


def policy(key):
    meta = grid()[key]
    return dict(
        PROBE["C22R100T12"],
        caps=[meta["entry"] / 100],
        ceiling=meta["center"] / 100,
        budget=0.1 if meta["active"] else 0.0,
        active=bool(meta["active"]),
        mode=meta["rule"],
        gap=0.02 if meta["align"] == "H" else None,
        priority="code",
    )


def metrics(k, case, nav, days):
    level = np.r_[INITIAL, nav]
    r = np.diff(level) / level[:-1]
    out = dict(strategy=k, case=case, **performance(level, r))
    for start, label in [("2022", "later"), ("2025", "recent")]:
        i = next(i for i, d in enumerate(days) if d >= start)
        out[label] = performance(level[i:], r[i:])["sharpe"]
    return out


def stats(k, case, b):
    rows = b.orders
    filled = [r for r in rows if r["qty"]]
    buys = [r for r in filled if r["side"] == "BUY"]
    result = dict(
        strategy=k,
        case=case,
        attempts=len(rows),
        fills=len(filled),
        buys=len(buys),
        sells=len(filled) - len(buys),
        commission=sum(r["commission"] for r in rows),
        transfer=sum(r["transfer"] for r in rows),
        stamp=sum(r["stamp"] for r in rows),
        slippage=sum(r["slippage"] for r in rows),
        traded=sum(r["amount"] for r in rows),
        avg_weight=np.mean([r["mv"] / r["nav"] for r in b.daily]),
        same_day_large=sum(
            r["qty"] > 0.1 * b.v.px[r["symbol"]][b.v.ix[r["day"]], 4] for r in filled
        ),
    )
    for status in [
        "up_limit",
        "down_limit",
        "partial",
        "capacity",
        "above_bid",
        "no_size",
        "locked",
        "no_reference",
        "risk_warning",
        "no_quote",
    ]:
        result[status] = sum(x["status"] == status for x in rows)
    assert all(x["qty"] <= x["submitted"] for x in rows)
    assert all(
        x["price"] < x["upper"] if x["side"] == "BUY" else x["price"] > x["lower"]
        for x in filled
    )
    assert all(x["signal"] < x["day"] for x in rows)
    return result


def tape(path, rows):
    with gzip.open(path, "xt", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def run(root, data, db, sources, archive, market):
    if market != "CN":
        raise ValueError("Only CN is supported")
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    assert digest(archive) == PIN
    with ZipFile(archive) as z:
        with np.load(BytesIO(z.read("038/reset_nav.npz"))) as nv:
            old = {k: nv["2017_" + k] for k in KEYS}
        orders = list(
            csv.DictReader(
                StringIO(lzma.decompress(z.read("038/reset_orders.csv.xz")).decode())
            )
        )
    env = inputs(root, data, grid())
    h, v, calendar, signals, _ = env
    days = v.days[120:]
    raw = json.loads((root / "design.json").read_bytes())["config"]
    assert (
        list(raw["markets"]) == [market] and raw["markets"][market]["currency"] == "CNY"
    )
    snapshot = root / "source/ashare"
    snapshot.mkdir()
    for src in sorted((CODE / "ashare").iterdir()):
        if src.suffix in (".md", ".py"):
            shutil.copyfile(src, snapshot / src.name)
    write_json(
        root / "settings.json",
        dict(
            market=market,
            cases={k: asdict(x) for k, x in CASES.items()},
            policies={k: policy(k) for k in KEYS},
            pin=PIN,
            args=sys.argv,
            files={p.name: digest(p) for p in snapshot.iterdir()},
        ),
    )
    prices = terms(root, db, sources, data, v)
    navs = {}
    out = []
    trading = []
    checks = []
    for k in KEYS:
        buffer = StringIO()
        _, check, _, nav, _, _ = trial(
            env, k, grid()[k], "normal", (), csv.writer(buffer)
        )
        assert np.array_equal(old[k], nav)
        target = [
            list(r.values())[2:]
            for r in orders
            if r["scenario"] == "from2017" and r["strategy"] == k
        ]
        assert [x[2:] for x in csv.reader(StringIO(buffer.getvalue()))] == target
        print(k, "control", len(target), check["max_error"], flush=True)
        out.append(metrics(k, "original", nav, days))
        navs[k + "__original"] = nav
        for case, engine in CASES.items():
            b = AShareBook(
                h, v, policy(k), v.pools[REFS["B"]], signals, prices, engine
            ).run(calendar)
            checks.append(dict(strategy=k, case=case, **audit(v, b.daily, b.orders)))
            nav = np.array([r["nav"] for r in b.daily])
            navs[k + "__" + case] = nav
            out.append(metrics(k, case, nav, days))
            trading.append(stats(k, case, b))
            print(
                k,
                case,
                round(out[-1]["sharpe"], 4),
                round(out[-1]["drawdown"], 4),
                trading[-1]["buys"],
                flush=True,
            )
            for x in b.daily:
                x["holdings"] = json.dumps(x["holdings"], sort_keys=True)
            tape(root / (k + "__" + case + "_daily.csv.gz"), b.daily)
            tape(root / (k + "__" + case + "_orders.csv.gz"), b.orders)
    write(root / "accounts.csv", out)
    write(root / "execution.csv", trading)
    write(root / "checks.csv", checks)
    with (root / "curves.npz").open("xb") as f:
        np.savez_compressed(f, **navs)
    print(
        "verified",
        len(checks),
        sum(x["days"] for x in checks),
        max(x["max_error"] for x in checks),
    )


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("--market", choices=["CN"], required=True)
    for k in ("root", "data", "db", "sources", "archive"):
        cli.add_argument("--" + k, type=Path, required=True)
    run(**vars(cli.parse_args()))
