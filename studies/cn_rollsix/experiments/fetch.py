"""Download raw BaoStock intervals to one newly allocated private directory."""

import argparse
import csv
import json
import socket
import sys
from importlib.metadata import version
from pathlib import Path

import baostock as bs
from studies.manage import digest

FIELDS = "date,time,code,open,high,low,close,volume,amount"


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--root", type=Path, required=True)
    cli.add_argument("--code", required=True)
    cli.add_argument("--start", required=True)
    cli.add_argument("--end", required=True)
    cli.add_argument("--minutes", nargs="+", choices=["5", "30"], required=True)
    cli.add_argument(
        "--allow-empty-years",
        action="store_true",
        help="Explore older coverage. Record unavailable years without filling gaps.",
    )
    a = cli.parse_args()
    target = a.root / "raw"
    target.mkdir()
    with (target / "request.json").open("x") as f:
        json.dump(
            dict(
                argv=sys.argv,
                version=version("baostock"),
                adjustflag="3",
                fields=FIELDS,
                source=digest(Path(__file__)),
            ),
            f,
            indent=2,
        )
    socket.setdefaulttimeout(25)
    status = bs.login()
    if status.error_code != "0":
        raise RuntimeError(status.error_msg)
    try:
        for minutes in a.minutes:
            path = target / f"{a.code}_{minutes}m.csv"
            with path.open("x", newline="") as out:
                writer = csv.writer(out)
                writer.writerow(FIELDS.split(","))
                for year in range(int(a.start[:4]), int(a.end[:4]) + 1):
                    start = max(a.start, f"{year}-01-01")
                    end = min(a.end, f"{year}-12-31")
                    query = bs.query_history_k_data_plus(
                        a.code,
                        FIELDS,
                        start_date=start,
                        end_date=end,
                        frequency=minutes,
                        adjustflag="3",
                    )
                    count = 0
                    while query.error_code == "0" and query.next():
                        row = query.get_row_data()
                        if row[2] != a.code or not start <= row[0] <= end:
                            raise ValueError(row)
                        writer.writerow(row)
                        count += 1
                    print(minutes, start, end, count, query.error_msg, flush=True)
                    if query.error_code != "0" or (
                        not count and not a.allow_empty_years
                    ):
                        raise RuntimeError(query.error_msg)
            print(path, digest(path))
    finally:
        bs.logout()


if __name__ == "__main__":
    main()
