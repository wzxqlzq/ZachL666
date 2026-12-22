"""Read one fixed sample from BaoStock to check whether a historical 5m study is feasible."""

import csv
import sys
from pathlib import Path
import socket
from importlib.metadata import version
import baostock as bs


def probe(directory):
    socket.setdefaulttimeout(8)
    print("baostock", version("baostock"))
    conn = bs.login()
    if conn.error_code != "0":
        print("unavailable", conn.error_code, conn.error_msg)
        return
    try:
        key = "sh.601868"
        d = "2025-07-22"
        data = bs.query_history_k_data_plus(
            key,
            "date,time,code,open,high,low,close,volume,amount",
            start_date=d,
            end_date=d,
            frequency="5",
            adjustflag="3",
        )
        if data.error_code != "0":
            print("unavailable", data.error_code, data.error_msg)
            return
        with (directory / "sample.csv").open("x", newline="") as file:
            w = csv.writer(file)
            w.writerow(data.fields)
            count = 0
            while data.next():
                w.writerow(data.get_row_data())
                count += 1
            print("observed", count)
    finally:
        bs.logout()


if __name__ == "__main__":
    probe(Path(sys.argv[1]))
