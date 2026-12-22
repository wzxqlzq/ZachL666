"""Bind three independently generated ledgers to immutable local comparison books."""

from collections import defaultdict, Counter
import csv
from hashlib import sha256
from io import StringIO
from pathlib import Path
import json
import sys
from zipfile import ZipFile
import numpy as np
from studies.manage import verify, digest
from studies.cn_cross.experiments.replay import ROOT, REF
from studies.cn_cross.experiments.drawdown import read, write, INITIAL
from studies.cn_cross.experiments.pyramid_report import PORTFOLIO, POLICY
from studies.cn_cross.validation.refill import check

PINS = {
    "013": (
        "CSI300_pyramid",
        "0c9ebe447d269e0ec0c386b67f4f5ae68ea886d1a8ca22687f59b390985e256c",
    ),
    "014": (
        "CSI300_pyramid_stops",
        "d751de2e38f8ea697b90f2ac7910196b92733a744521b82e3f509fc58176800f",
    ),
}
ALIAS = {"C0": "H", "Half": "H", "C_flat": "L", "D0": "Q", "C_dyn": "R"}
LABEL = {**POLICY, "G": "G  按预算抬止损", "J": "J  按预算减股数"}


def extract(n):
    name, pin = PINS[n]
    path = ROOT / n / (name + ".zip")
    assert digest(path) == pin
    with ZipFile(path) as z:

        def rows(p):
            return list(csv.DictReader(StringIO(z.read(p).decode("utf-8-sig"))))

        for line in z.read("SHA256SUMS").decode().splitlines():
            sha, p = line.split("  ", 1)
            assert sha256(z.read(p)).hexdigest() == sha
        metrics = {
            (x["mode"], x["case"], x["period"]): x for x in rows("tables/metrics.csv")
        }
        legs = defaultdict(Counter)
        for t in rows("audit/legs.csv"):
            if t["layer"] != "1":
                legs[t["mode"], t["case"]][
                    t["day"], t["symbol"], t["layer"], t["qty"]
                ] += 1
        dips = []
        for (m, k, period), r in metrics.items():
            if m not in ("ABCH" if n == "013" else "J") or period != "all":
                continue
            curve = rows(f"accounts/{m}/{k}/equity_curve.csv")
            nav = np.array([INITIAL] + [float(d["equity"]) for d in curve])
            dates = ["期初"] + [x["time"][:10] for x in curve]
            ratio = nav / np.maximum.accumulate(nav) - 1
            j = int(np.argmin(ratio))
            i = int(np.argmax(nav[: j + 1]))
            check(ratio[j], r["drawdown"])
            recovered = np.flatnonzero(nav[j + 1 :] >= nav[i])
            dips.append(
                dict(
                    portfolio=PORTFOLIO[k],
                    policy=LABEL[m],
                    peak=dates[i],
                    trough=dates[j],
                    duration=j - i,
                    drawdown=ratio[j],
                    peak_nav=nav[i],
                    bottom_nav=nav[j],
                    recovery=dates[j + 1 + recovered[0]]
                    if recovered.size
                    else "尚未恢复",
                )
            )
        return metrics, legs, dips


def run(out):
    assert __debug__ and out.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((out / "run.json").read_bytes())["references"]
    )
    data, ledger, dips = extract("013")
    more, legs2, dips2 = extract("014")
    assert all(ledger[k] == legs2[k] for k in ledger.keys() & legs2.keys())
    assert all(data[k] == more[k] for k in data.keys() & more.keys())
    data.update(more)
    ledger.update(legs2)
    assert len(data) == 168
    matched = []
    differences = []
    records = []
    for study in ["select", "size", "trade"]:
        ext = REF / ("ladder_" + study + "_v1")
        filled = defaultdict(Counter)
        for x in read(ext / ("fills.csv" if study == "size" else "add_fills.csv")):
            if study == "select":
                k = "C" if x["key"] == "R4_long" else "E"
                key = "C"
                item = x["day"], x["symbol"], x["level"], x["filled"]
            else:
                key = x["account"] if study == "size" else x["group"]
                k = "C" if study == "size" else "A" if x["exit"] == "S0" else "B"
                item = x["date"], x["symbol"], x["layer"], x["shares"]
            filled[ALIAS.get(key, key), k][item] += 1
        for x in read(ext / ("metrics.csv" if study == "size" else "summary.csv")):
            if study == "select":
                key = x["arm"]
                k = "C" if x["key"] == "R4_long" else "E"
                start, end, dd = x["initial"], x["final"], float(x["dd"]) / 100
            elif study == "size":
                key = x["account"]
                k = "C"
                start, end, dd = x["start"], x["end"], float(x["dd"]) / 100
            else:
                exit, key = x["case"].split("_", 1)
                k = "A" if exit == "S0" else "B"
                start, end, dd = x["opening"], x["closing"], float(x["drawdown"])
            m = ALIAS.get(key, key)
            p = {"2022+": "post", "full": "all"}.get(x["period"], x["period"])
            r = data[m, k, p]
            base = dict(study=study, portfolio=PORTFOLIO[k], policy=LABEL[m], alias=key)
            errors = dict(
                start=abs(float(start) - float(r["opening"])),
                end=abs(float(end) - float(r["end"])),
                sharpe=abs(float(x["sharpe"]) - float(r["sharpe"])),
                dd=abs(dd - float(r["drawdown"])),
            )
            records.append(
                dict(
                    **base,
                    period=p,
                    **errors,
                    ok=int(
                        max(errors["start"], errors["end"]) < 1e-4
                        and max(errors["sharpe"], errors["dd"]) < 1e-9
                    ),
                )
            )
            if p == "post":
                continue
            a, b = ledger[m, k], filled[m, k]
            matched.append(
                dict(
                    **base,
                    local=a.total(),
                    remote=b.total(),
                    common=(a & b).total(),
                    left=(a - b).total(),
                    right=(b - a).total(),
                )
            )
            for who, diff in (("cross", a - b), (study, b - a)):
                for (day, s, l, q), count in diff.items():
                    differences.append(
                        dict(
                            **base,
                            source=who,
                            day=day,
                            symbol=s,
                            layer=l,
                            shares=q,
                            count=count,
                        )
                    )
    tables = out / "tables"
    tables.mkdir()
    total = []
    for (m, k, p), r in data.items():
        total.append(dict(**r, portfolio=PORTFOLIO[k], policy=LABEL[m]))
    for name, rows in (
        ("metrics", total),
        ("accounts", records),
        ("trades", matched),
        ("drawdowns", dips + dips2),
        ("differences", differences),
    ):
        if rows:
            write(tables / (name + ".csv"), rows)
    print(len(matched), len(records), sum(t["ok"] for t in records), len(differences))
    for name in ("size", "trade", "select"):
        print(
            name,
            *(
                sum(t[k] for t in matched if t["study"] == name)
                for k in ("local", "common", "remote")
            ),
        )
    print(
        {key: max(x[key] for x in records) for key in ("start", "end", "sharpe", "dd")}
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
