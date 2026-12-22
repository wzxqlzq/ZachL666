"""Rehydrate the frozen CN book and collect only names selected in this study."""

from pathlib import Path
from zipfile import ZipFile
from hashlib import sha256
import os
import sys
import numpy as np
import duckdb
from studies.manage import digest
from .common import guard, read, load, dump, write, seal, DB_SHA, PIT_SHA, LIMIT, ROOT
from .panel import raw
from .compare import PIN

PACK = "728ccfa2c9bed8fe0dd4c4639269000ac43b3b3ba1146bdaecdf374add21271c"
GROUPS = ("CSI", "all", "outside", "liquid", "exliq")


def book_source(root, ref):
    pkg = ref / "cn_ledger_v1/CSI300_pools.zip"
    assert digest(pkg) == PACK
    with ZipFile(pkg) as z:
        hashes = {
            line.split("  ", 1)[1]: line.split("  ", 1)[0]
            for line in z.read("SHA256SUMS").decode().splitlines()
        }
        assert len(hashes) == 851
        for name, sig in hashes.items():
            data = z.read(name)
            assert sha256(data).hexdigest() == sig
            if name.startswith("072/source/") and name.endswith(".py"):
                leaf = Path(name).relative_to("072/source")
                dest = root / "cnfreeze"
                if len(leaf.parts) == 1:
                    dest = dest / "ashare"
                dst = dest / leaf
                dst.parent.mkdir(exist_ok=True, parents=True)
                code = data.decode("utf-8-sig").replace(
                    "studies.cn_cross.", "cnfreeze."
                )
                assert "from studies.cn_cross import" not in code
                with dst.open("x") as f:
                    f.write(code)
            if (
                name == "070/experiment.json"
                or name == "070/nav.npz"
                or name.startswith("070/orders/original_000__")
            ):
                with (root / Path(name).name).open("xb") as f:
                    f.write(data)
    sys.path.insert(0, str(root))
    from cnfreeze.ashare.pool_replay import PoolBook, Quotes, pool_board

    assert all(
        x.__module__.startswith("cnfreeze.") for x in (PoolBook, Quotes, pool_board)
    )
    sys.path.pop(0)
    print("isolated replay imported")


def prepare(root, panels, source, ref, data, db):
    guard(root)
    assert (
        digest(data / "manifest.json") == PIT_SHA
        and digest(db) == DB_SHA
        and seal(panels) == PIN
    )
    assert ref.resolve() == (ROOT / "reference").resolve()
    book_source(root, ref)
    meta, matrix = raw(source)
    locked = load(ref / "cn_ledger_v1/inputs.json")
    days = meta["days"]
    assert days == locked["days"][: len(days)] and days[-1] == LIMIT
    pit = set(locked["symbols"])
    rows = read(panels / "CSI_choices.csv") + read(panels / "WIDE_choices.csv")
    chosen = {
        g: {r["week"]: r["selected"].split(",") for r in rows if r["universe"] == g}
        for g in GROUPS
    }
    base = {r["effective"]: r["symbols"] for r in read(ref / "cap80_v1/selections.csv")}
    for d, picks in chosen["CSI"].items():
        assert sorted(picks) == base[d].split(",")
    assert all(len(x) == 498 for x in chosen.values())
    write(root / "choices.csv", [r for r in rows if r["universe"] in GROUPS])
    need = {s for q in chosen.values() for picks in q.values() for s in picks}
    extra = sorted(need - pit)
    print("needed and additional", len(need), len(extra))
    lookup = {s: i for i, s in enumerate(meta["names"])}
    ix = {d: i for i, d in enumerate(days)}
    loc = {s: i for i, s in enumerate(extra)}
    px = np.lib.format.open_memmap(
        root / "quotes.npy",
        mode="w+",
        dtype="float64",
        shape=(len(extra), len(days), 7),
    )
    with duckdb.connect(
        str(db),
        read_only=True,
        config={
            "threads": 1,
            "memory_limit": "110MB",
            "temp_directory": os.environ["TMPDIR"],
        },
    ) as con:
        q = con.execute(
            """select m.symbol||'.'||m.exchange,cast(b.trade_date as varchar),volume,tradestatus,preclose,isST
        from bars b join security_master m using(security_id)
        where m.symbol||'.'||m.exchange in (select unnest(?)) and b.trade_date between ?::date and ?::date and adjustflag='3'""",
            [extra, days[0], days[-1]],
        )
        while batch := q.fetchmany(4000):
            for s, d, vol, status, pre, st in batch:
                i, j = loc[s], ix[d]
                px[i, j, 4:] = (vol if status and vol else 0, pre or 0, st or 0)
    for s, i in loc.items():
        bars = matrix[:, lookup[s]]
        assert np.array_equal(px[i, :, 4] > 0, bars["c"] > 0), s
        for j, col in enumerate("ohlc"):
            px[i, :, j] = bars[col] / 100
        ok = bars["c"] > 0
        assert np.array_equal(
            np.rint(px[i, ok, 5] * 100), bars["p"][ok]
        ) and np.array_equal(px[i, ok, 6], bars["st"][ok])
    px.flush()
    ends = {s: meta["ended"][lookup[s]] for s in extra if meta["ended"][lookup[s]]}
    dump(
        root / "catalog.json",
        dict(
            pack=PACK,
            panels=PIN,
            bar_sha=digest(root / "quotes.npy"),
            days=days,
            extra=extra,
            ends=ends,
            need=sorted(need),
        ),
    )
    print("coverage", len(days), len(need), len(extra), len(ends))


if __name__ == "__main__":
    prepare(*map(Path, sys.argv[1:]))
