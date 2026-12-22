import sys
import csv
import datetime as dt
from pathlib import Path
import baostock as b

d = Path(sys.argv[1])
(d / "hs300").mkdir()
print(b.login().error_code, flush=True)
day = dt.date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else dt.date(2013, 12, 29)
while day >= dt.date(2009, 12, 25):
    r = b.query_hs300_stocks(day.isoformat())
    assert r.error_code == "0", r.error_msg
    items = []
    while r.next():
        items.append(r.get_row_data())
    print(day, len(items), items[:1], flush=True)
    if not items:
        break
    assert len(items) == 300 and len({z[1] for z in items}) == 300
    with (d / "hs300" / (str(day) + ".csv")).open("x") as f:
        w = csv.writer(f)
        w.writerow(r.fields)
        w.writerows(items)
    prev = dt.date.fromisoformat(items[0][0])
    assert prev <= day
    day = prev - dt.timedelta(days=1)
b.logout()
