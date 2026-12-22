"""Reconcile terminal conversions separately from voluntary exits and verify exports."""

from collections import Counter
from copy import copy
from math import isclose
from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_DEFLATED
from hashlib import sha256

from openpyxl import load_workbook
from studies.cn_trade.experiments.prepare_round2 import check, snap
from studies.cn_trade.experiments.report_round1 import PERIODS
from studies.cn_trade.experiments.report_round3 import CORE, vals
from studies.cn_trade.strategies.round3 import CASES
from studies.cn_trade.validation.round1 import rows, save


def main(run):
    check(run)
    data = {(r["case"], r["period"]): r for r in rows(run / "metrics/accounts.csv")}
    assert len(data) == 123
    events = []
    counts = {}
    for k in CASES:
        trades = rows(run / f"single/{k}_actual.csv")
        for p in ("all", "pre", "post"):
            r = data[k, p]
            closed = [
                t
                for t in trades
                if t["exit"] and (p == "all" or (t["exit"] >= "2022") == (p == "post"))
            ]
            why = Counter(t["reason"] for t in closed)
            conversions = why["conversion_open_proxy"]
            assert int(r["stopped"]) == why["fixed_stop"]
            assert int(r["channel"]) == why["breakdown"]
            assert int(r["trailed"]) == why["percent_trail"] + why["tiered_trail"]
            assert (
                int(r["closed"])
                == len(closed)
                == sum(int(r[f]) for f in ("stopped", "channel", "trailed"))
                + conversions
            )
            assert isclose(
                float(r["ratio"]), 1 - float(r["gross_wins"]) / float(r["peak_pnl"])
            )
            counts[k, PERIODS[p]] = conversions
            events.append(
                dict(
                    case=k,
                    period=p,
                    closed=len(closed),
                    stopped=r["stopped"],
                    channel=r["channel"],
                    trailed=r["trailed"],
                    conversion=conversions,
                )
            )
    assert sum(x["conversion"] for x in events if x["period"] == "all") == 4
    base = run / "CSI300_cap80_round3.xlsx"
    w = load_workbook(base)
    tab = w["持仓与退出"]
    tab.column_dimensions["P"].width = 16
    for i in range(4, tab.max_row + 1):
        c = tab.cell(i, 16)
        c._style = copy(tab.cell(i, 15)._style)
        c.value = (
            "换股结算" if i == 4 else counts[tab.cell(i, 1).value, tab.cell(i, 2).value]
        )
    tab.auto_filter.ref = "A4:P86"
    tab["A2"] = (
        "持有期按自然日。启动数只统计平仓交易，初始止损优先。现金不足拒单含重复信号。换股结算为 600068 于 2021-09-28 按引擎换股开盘价代理结算。"
    )
    report = run / "CSI300_cap80_round3_final.xlsx"
    with report.open("xb") as f:
        w.save(f)
    wb = load_workbook(report, data_only=True)
    assert len(wb.sheetnames) == 13 and len(wb["净值与回撤"]._charts) == 4
    assert all(len(ch.series) == 5 for ch in wb["净值与回撤"]._charts)
    for i, k in enumerate(CASES, 5):
        line = wb["全部41组"][i]
        assert line[0].value == k
        for j, x in enumerate(
            vals(data[k, "all"], CORE) + vals(data[k, "post"], CORE), 2
        ):
            assert isclose(line[j].value, x, abs_tol=1e-12)
    for line in list(wb["持仓与退出"].values)[4:]:
        assert line[3] == sum(line[i] for i in [11, 12, 13, 15])
    assert all(c.data_type != "e" for ws in wb for row in ws for c in row)
    for k in ["A10_10", "A20_10", "A30_10", "G3C"]:
        ci = [
            r
            for r in rows(run / "metrics/bootstrap.csv")
            if r["case"] == k and r["control"] == "F10" and r["block"] == "60"
        ]
        assert len(ci) == 2 and all(float(r["lo"]) < 0 < float(r["hi"]) for r in ci)
    print("Checked 328 values, 4 charts, 82 exit totals and 8 confidence intervals")
    save(run / "metrics/exits.csv", events)
    snap(run, "experiments/finish_round3.py", "README.md")
    for file in (run / "source").rglob("*.py"):
        assert (
            file.read_bytes()
            == (
                Path("studies/cn_trade") / file.relative_to(run / "source")
            ).read_bytes()
        )
    files = sorted(
        p
        for p in run.rglob("*")
        if p.is_file()
        and p.relative_to(run).parts[0] not in ("cache", "tmp")
        and p.name not in ("tests.log", base.name)
    )
    assert sum("accounts" in p.parts for p in files) == 246
    assert sum("single" in p.parts for p in files) == 82
    manifest = run / "SHA256SUMS"
    with manifest.open("x") as f:
        for p in files:
            f.write(
                sha256(p.read_bytes()).hexdigest()
                + "  "
                + str(p.relative_to(run))
                + "\n"
            )
    archive = run / "CSI300_cap80_round3_details.zip"
    with ZipFile(archive, "x", ZIP_DEFLATED, compresslevel=5) as z:
        for p in files + [manifest]:
            z.write(p, p.relative_to(run))
    with ZipFile(archive) as z:
        for s in z.read("SHA256SUMS").decode().splitlines():
            h, n = s.split("  ", 1)
            assert h == sha256(z.read(n)).hexdigest()
        print("Verified", len(z.namelist()), "files")
    dst = Path("/mnt/data/cn_trade") / run.name
    dst.mkdir(mode=0o700, parents=True, exist_ok=False)
    for p in [report, archive]:
        with (dst / p.name).open("xb") as file:
            file.write(p.read_bytes())
        assert (dst / p.name).read_bytes() == p.read_bytes()
        print(dst / p.name, p.stat().st_size)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
