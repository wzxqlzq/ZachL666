"""Join agency snapshots to the sealed funding ledgers and four dedicated control books."""

from collections import defaultdict, Counter
import csv
from hashlib import sha256
from io import StringIO
from pathlib import Path
import json
import sys
from zipfile import ZipFile

from studies.manage import verify, digest
from studies.cn_cross.experiments.replay import ROOT, REF
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.pyramid_report import PORTFOLIO
from studies.cn_cross.experiments.funding_report import LABEL

POLICIES = {**LABEL, "Ulate": "借款 · 延迟抬止损", "Ufreepool": "借款 · 离池可加"}
EXITS = {"Half": "FS050", "C": "FP050", "Quarter": "FS025", "D": "FP025", "C3": "late"}
SELECT = {
    "A": "FS100",
    "C0": "FS050",
    "C": "FP050",
    "D0": "FS025",
    "D": "FP025",
    "CX": "freepool",
}
SIZES = {
    "1000": "100",
    "0750": "075",
    "0500": "050",
    "0350": "035",
    "0250": "025",
    "0125": "0125",
}


def funding(m, credit):
    if not credit:
        return m
    return "U" + (m[1:] if m.startswith("F") else m)


def local(root):
    spec = json.loads((root / "design.json").read_bytes())
    bundle = ROOT / spec["parent"] / "CSI300_funding.zip"
    assert digest(bundle) == spec["pin"]
    ledger = defaultdict(Counter)
    with ZipFile(bundle) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            sha, path = line.split("  ", 1)
            assert sha256(z.read(path)).hexdigest() == sha

        def rows(p):
            return csv.DictReader(StringIO(z.read(p).decode("utf-8-sig")))

        data = list(rows("tables/metrics.csv")) + read(root / "extra.csv")
        by = {(x["case"], x["mode"], x["period"]): x for x in data}
        effects = list(rows("tables/effects.csv"))
        assert len(by) == len(data) == 368
        for r in rows("audit/legs.csv"):
            if int(r["layer"]) > 1:
                ledger[r["case"], r["mode"]][
                    r["day"], r["symbol"], int(r["layer"]), int(r["qty"])
                ] += 1
        for k, v in spec["credit"].items():
            for r in read(root / "accounts" / k / "audit_legs.csv"):
                if int(r["layer"]) > 1:
                    ledger[k, "U" + v][
                        r["day"], r["symbol"], int(r["layer"]), int(r["qty"])
                    ] += 1
    return by, ledger, effects


def identify(team, x):
    if team == "size":
        a = x["scheme"]
        suffix = {"L": "P", "0": "S"}[a[-1]]
        return "C", a[0] + suffix + SIZES[a[1:-1]], a
    if team == "trade":
        a = x["case"]
        k, s = a.split("_", 1)
        return (
            {"S0": "A", "F10": "B"}[k],
            funding(EXITS[s.removesuffix("_U")], s.endswith("_U")),
            a,
        )
    assert x["fund"] in ["finite", "unlimited"]
    return (
        {"R4_long": "C", "TW8": "E"}[x["key"]],
        funding(SELECT[x["arm"]], x["fund"] == "unlimited"),
        x["scheme"],
    )


def run(root):
    assert __debug__ and root.resolve().parent == ROOT.resolve()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    by, ledger, effects = local(root)
    records = []
    fills = []
    discrepancies = []
    summary = []
    unique = set()
    for study, expected in [("size", 16), ("trade", 20), ("select", 24)]:
        ext = REF / ("funding_" + study + "_v1")
        other = defaultdict(Counter)
        for x in read(ext / ("fills.csv" if study == "size" else "add_fills.csv")):
            k, m, a = identify(study, x)
            item = (
                x["day"] if study == "select" else x["date"],
                x["symbol"],
                int(x["layer"]),
                int(x["shares"]),
            )
            other[k, m][item] += 1
        visited = set()
        for x in read(ext / "summary.csv"):
            k, m, a = identify(study, x)
            if study == "size":
                opening, end, dd = (
                    x["start_equity"],
                    x["final_equity"],
                    float(x["max_drawdown_pct"]) / 100,
                )
            elif study == "select":
                opening, end, dd = x["initial"], x["final"], float(x["dd"]) / 100
            else:
                opening, end, dd = x["opening"], x["closing"], float(x["drawdown"])
            p = {"2022+": "post", "full": "all", "all": "all", "post": "post"}[
                x["period"]
            ]
            assert (k, m, p) not in visited
            visited.add((k, m, p))
            unique.add((k, m))
            r = by[k, m, p]
            row = dict(study=study, portfolio=PORTFOLIO[k], plan=POLICIES[m], alias=a)
            errs = dict(
                start=abs(float(opening) - float(r["opening"])),
                end=abs(float(end) - float(r["end"])),
                sharpe=abs(float(x["sharpe"]) - float(r["sharpe"])),
                dd=abs(dd - float(r["drawdown"])),
            )
            good = int(
                max(errs["start"], errs["end"]) < 1e-4
                and max(errs["sharpe"], errs["dd"]) < 1e-9
            )
            records.append(dict(**row, period=p, **errs, ok=good))
            if p == "post":
                continue
            left, right = ledger[k, m], other[k, m]
            fills.append(
                dict(
                    **row,
                    local=left.total(),
                    other=right.total(),
                    common=(left & right).total(),
                    only_local=(left - right).total(),
                    only_other=(right - left).total(),
                )
            )
            for src, diff in [("cross", left - right), (study, right - left)]:
                for (day, sym, layer, qty), count in diff.items():
                    discrepancies.append(
                        dict(
                            **row,
                            source=src,
                            day=day,
                            symbol=sym,
                            layer=layer,
                            shares=qty,
                            count=count,
                        )
                    )
        assert len(visited) == 2 * expected and all(
            (k, m, "all") in visited for k, m in other
        )
        summary.append(
            dict(
                study=study,
                books=expected,
                records=len(visited),
                passed=sum(t["ok"] for t in records if t["study"] == study),
                **{
                    f: sum(t[f] for t in fills if t["study"] == study)
                    for f in ["local", "other", "common"]
                },
            )
        )
    dist = []
    for p in ("all", "post"):
        for m, n in [
            ("FP050", "FP100"),
            ("FP025", "FP050"),
            ("FP025", "FS100"),
            ("UP025", "US100"),
        ] + [
            (prefix + "P" + r, prefix + "S" + r)
            for prefix in "FU"
            for r in SIZES.values()
        ]:
            group = [
                v for v in effects if (v["period"], v["trial"], v["base"]) == (p, m, n)
            ]
            assert len(group) == 6
            dist.append(
                dict(
                    period=p,
                    trial=POLICIES[m],
                    base=POLICIES[n],
                    **{
                        f: sum(float(t[f]) > 1e-10 for t in group)
                        for f in [
                            "annual",
                            "sharpe",
                            "drawdown",
                            "effective",
                            "equal",
                            "low60",
                        ]
                    },
                    eqD=next(x["equal"] for x in group if x["case"] == "D"),
                )
            )
    tables = root / "tables"
    tables.mkdir()
    caprows = []
    capped = read(root / "capped.csv")
    assert len(capped) == 24
    by.update({(x["case"], x["mode"], x["period"]): x for x in capped})
    label = {
        **POLICIES,
        "limit050": "0.5% · 买入限20%",
        "limit025": "0.25% · 买入限20%",
    }
    for k in "DCABEF":
        for m in ["FS100", "FP100", "cap20", "FP050", "limit050", "FP025", "limit025"]:
            f, h = by[k, m, "all"], by[k, m, "post"]
            passed = int(
                min(float(x["sharpe"]) for x in [f, h]) > 1
                and min(float(x["rate"]) for x in [f, h]) >= 0.8
                and float(f["drawdown"]) >= -0.25
            )
            caprows.append(
                dict(
                    case=k,
                    mode=m,
                    portfolio=PORTFOLIO[k],
                    plan=label[m],
                    passed=passed,
                    **{
                        p + field: r[field]
                        for p, r in [("all", f), ("post", h)]
                        for field in "annual sharpe drawdown rate usage effective names weight weight3 largest fills".split()
                    },
                )
            )
    write(tables / "caps.csv", caprows)
    for name, content in [
        ("overview", summary),
        ("accounts", records),
        ("fills", fills),
        ("diff", discrepancies),
        ("directions", dist),
    ]:
        if content:
            write(tables / (name + ".csv"), content)
    print(summary)
    print("distinct", len(unique), "differences", len(discrepancies))
    print({f: max(x[f] for x in records) for f in ("start", "end", "dd", "sharpe")})


if __name__ == "__main__":
    run(Path(sys.argv[1]))
