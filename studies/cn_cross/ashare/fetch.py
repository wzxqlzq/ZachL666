"""Acquire a private, fixed BaoStock 5m panel for the three historical order ledgers."""

from pathlib import Path
from importlib.metadata import version
import csv
import gzip
import io
import json
import socket
import sys
import shutil
from zipfile import ZipFile
import baostock as bs
from studies.cn_cross.experiments.drawdown import write
from studies.cn_cross.experiments.replay import ROOT
from studies.manage import digest, verify

PIN = "b0fd476196f13de285838480b4b010992db6da3bff6f81b71019c423a66aa46b"
FIELDS = "date,time,code,open,high,low,close,volume,amount"


def order_dates(archive):
    assert digest(archive) == PIN
    with ZipFile(archive) as z:
        rows = list(
            csv.DictReader(io.StringIO(z.read("041/audit.csv").decode("utf-8-sig")))
        )
    assert len(rows) == 2168
    return rows


def groups(pairs):
    from datetime import date

    batches = []
    for s, d in sorted(pairs):
        if (
            not batches
            or batches[-1][0] != s
            or (date.fromisoformat(d) - date.fromisoformat(batches[-1][1][-1])).days
            > 47
        ):
            batches.append((s, []))
        batches[-1][1].append(d)
    return batches


def fetch(root, archive):
    assert root.resolve().parent == ROOT.resolve() and __debug__
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    main = order_dates(archive)
    pairs = sorted(set((x["symbol"], x["day"]) for x in main))
    chunks = groups(pairs)
    print(len(pairs), len(chunks), "stock dates and requests")
    write(root / "wanted.csv", [dict(symbol=s, day=d) for s, d in pairs])
    shutil.copyfile(__file__, root / "fetch.py")
    with (root / "request.json").open("x") as f:
        json.dump(
            dict(
                args=sys.argv,
                src=digest(Path(__file__)),
                pin=PIN,
                version=version("baostock"),
                frequency="5",
                adjustflag="3",
                fields=FIELDS,
            ),
            f,
            indent=2,
        )
    socket.setdefaulttimeout(20)
    log = []
    status = bs.login()
    if status.error_code != "0":
        raise RuntimeError(status.error_msg)
    try:
        with gzip.open(
            root / "minute.csv.gz", "xt", encoding="utf-8", newline=""
        ) as out:
            writer = csv.writer(out)
            writer.writerow(FIELDS.split(","))
            for j, (symbol, ds) in enumerate(chunks, 1):
                code = ("sh." if symbol.endswith(".SSE") else "sz.") + symbol[:6]
                r = bs.query_history_k_data_plus(
                    code,
                    FIELDS,
                    start_date=ds[0],
                    end_date=ds[-1],
                    frequency="5",
                    adjustflag="3",
                )
                rows = []
                if r.error_code == "0":
                    while r.next():
                        row = r.get_row_data()
                        if row[0] in ds:
                            assert row[2] == code and ds[0] <= row[0] <= ds[-1]
                            rows.append(row)
                writer.writerows(rows)
                log.append(
                    dict(
                        symbol=symbol,
                        start=ds[0],
                        end=ds[-1],
                        days=len(ds),
                        rows=len(rows),
                        error=r.error_code,
                        message=r.error_msg,
                    )
                )
                if j % 25 == 0 or j == len(chunks) or len(ds) * 48 != len(rows):
                    print(
                        j,
                        symbol,
                        ds[0],
                        ds[-1],
                        len(ds),
                        len(rows),
                        r.error_code,
                        flush=True,
                    )
                if r.error_code != "0":
                    print(r.error_msg)
                    break
    finally:
        bs.logout()
        if log:
            write(root / "queries.csv", log)
    print(digest(root / "minute.csv.gz"), sum(x["rows"] for x in log))


if __name__ == "__main__":
    fetch(*map(Path, sys.argv[1:]))
