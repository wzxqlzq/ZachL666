"""Account replay with compact per-day NAV, total turnover and matched fills."""

from pathlib import Path
from zipfile import ZipFile
import csv
import gzip
import json
import sys
import shutil
from collections import defaultdict
from io import StringIO
from math import fsum, ceil
import numpy as np
from studies.manage import digest, verify
from studies.cn_cross.experiments.shape import PIN
from studies.cn_cross.experiments.replay import ROOT, CODE, REF, PIT_SHA, history
from studies.cn_cross.experiments.funding import exclusive
from studies.cn_cross.experiments.drawdown import write, INITIAL
from studies.cn_cross.strategies.split import SplitBook, MODES, CONTROL, DIAG
from studies.cn_cross.validation.split_audit import audit
from studies.cn_cross.validation.refill import Inputs
from vnpy_research.config import parse_config
from vnpy_research.data.pit import verify as verify_pit
from vnpy_research.reporting import write_json

PIN21 = "bc1ef71095918a07e8ef1198a82ecfb5e177c1fff0e205aed12a937a825a1ee5"


def controls(z, m, k, book):
    mode = CONTROL[m][1]
    for name, rows in [
        ("daily", book.daily),
        ("fills", book.fills),
        ("trades", book.done),
    ]:
        data = gzip.decompress(z.read(f"accounts/{mode}/{k}/{name}.csv.gz"))
        other = csv.DictReader(StringIO(data.decode("utf-8-sig")))
        for x, y in zip(rows, other, strict=True):
            assert x.keys() == y.keys()
            for key, v in x.items():
                if isinstance(v, float):
                    assert abs(v - float(y[key])) < 1.0e-6, (m, k, key, x, y)
                else:
                    assert str(v) == y[key], (m, k, key, x, y)
        yield dict(
            case=k,
            mode=m,
            base=mode,
            archive=CONTROL[m][0],
            table=name,
            matched=len(rows),
        )


def save(tickets, folder, m, k, book):
    rows = book.daily
    fills = book.fills
    trades = book.done
    nav = np.array([r["nav"] for r in rows])
    gross = defaultdict(float)
    for x in fills:
        gross[x["day"]] += x["qty"] * x["price"]
        tickets.writerow(
            [
                m,
                k,
                x["day"],
                x["symbol"],
                x["side"],
                x["layer"],
                x["qty"],
                x["signal"],
                x["reason"],
            ]
        )
    amounts = np.array([gross[r["day"]] for r in rows])
    np.savez_compressed(folder / (k + "_" + m + ".npz"), nav=nav, turnover=amounts)

    def avg(values):
        values = list(values)
        return fsum(values) / len(values) if values else 0.0

    def share(a, b):
        return sum(r[a] for r in rows) / max(1, sum(r[b] for r in rows))

    t = sorted(r["ret"] for r in trades if r["exit"])
    val = dict(
        case=k,
        mode=m,
        usage=avg(x["gross"] for x in rows),
        effective=avg(x["effective"] for x in rows if x["names"]),
        names=avg(x["names"] for x in rows),
        peak=max(x["largest"] for x in rows),
        reject=share("rejected", "offered"),
        add_reject=share("add_reject", "add_orders"),
        annual_turnover=fsum(amounts / np.r_[INITIAL, nav[:-1]]) * 252 / len(rows),
        first_pnl=fsum(x["first"] for x in trades),
        add_pnl=fsum(x["adds"] for x in trades),
        fees=fsum(x["fee"] for x in fills),
        with_add=avg(x["layers"] == 2 for x in trades),
        reduced=avg(x["reduced"] for x in trades),
        tail=avg(t[: ceil(len(t) * 0.05)]),
        worst=t[0],
        total_risk=avg(x["nominal"] for x in trades),
        total_amount=avg(x["amount"] for x in trades),
    )
    assert abs(val["first_pnl"] + val["add_pnl"] - nav[-1] + INITIAL) < 1.0e-5
    for j, word in enumerate(("first", "add")):
        buys = [x for x in fills if x["side"] == "BUY" and x["layer"] == j + 1]
        coef = book.p["stops"][j] if buys else 0.0
        for field, metric in dict(
            count=len(buys),
            weight=avg(x["price"] * x["qty"] / x["capital"] for x in buys),
            risk=avg(coef * x["atr"] * x["qty"] / x["capital"] for x in buys),
            bind=avg(x["reason"] == "risk" for x in buys),
            cut=avg(x["qty"] < x["requested"] for x in buys),
        ).items():
            val[word + "_" + field] = metric
    assert val["first_count"] == len(trades) and val["add_count"] == sum(
        x["layers"] == 2 for x in trades
    )
    return val


def run(root, data):
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    pack = ROOT / "020/CSI300_front.zip"
    later = ROOT / "021/CSI300_shape.zip"
    assert digest(pack) == PIN and digest(later) == PIN21
    with ZipFile(pack) as z:
        inputs = json.loads(z.read("inputs.json"))
        parent = json.loads(z.read("design.json"))
        for f in ["strategies/front.py", "validation/front_audit.py"]:
            assert (CODE / f).read_bytes() == z.read("source/" + f)
    raw = parent["config"]
    pools = parent["pools"]
    assert digest(data / "manifest.json") == PIT_SHA
    for name in ("experiments", "strategies", "validation", "references"):
        shutil.copytree(
            CODE / name,
            root / "source" / name,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    write_json(
        root / "design.json",
        dict(
            pins=[PIN, PIN21],
            pools=pools,
            policies=MODES,
            config=raw,
            argv=sys.argv,
            python=sys.version,
            numpy=np.__version__,
            plan=digest(root / "plan.md"),
        ),
    )
    with exclusive():
        verify_pit(data, json.loads((data / "manifest.json").read_bytes()))
        h, _ = history(
            data,
            root,
            parse_config(raw),
            extra_schedules={"tw_v1": REF / "tw_v1/TW8.csv"},
        )
        assert digest(root / "bars.npy") == inputs["bar_sha"]
        assert (
            json.loads((root / "inputs.json").read_bytes())["schedules"]
            == inputs["schedules"]
        )
        v = Inputs(root, data)
        v.ready = {s: (np.cumsum(a[:, 4] > 0) > 55) for s, a in v.px.items()}
        # Restrict the open/high/close quote cache to pool members and possible holdovers.
        calendar = []
        seen = set()
        for i, d in enumerate(sorted(h.sessions), 120):
            for pool in v.pools.values():
                seen.update(pool[i])
            day = v.days[i]
            assert str(d) == day
            q = {
                s: tuple(map(float, (v.px[s][i, 0], v.px[s][i, 1], v.px[s][i, 3])))
                for s in seen
                if v.px[s][i, 4]
            }
            calendar.append((i, day, d, h.sessions[d][0].start, q))

    checks = []
    comp = []
    trades = []
    dest = root / "daily"
    dest.mkdir()
    with (
        ZipFile(pack) as z,
        ZipFile(later) as zz,
        gzip.open(
            root / "tickets.csv.gz", "xt", encoding="utf-8", newline="", compresslevel=3
        ) as stream,
    ):
        tickets = csv.writer(stream)
        tickets.writerow(
            "mode case date symbol side layer shares signal reason".split()
        )
        for m in list(CONTROL) + [q for q in MODES if q not in CONTROL]:
            with exclusive():
                for k, ref in pools.items():
                    pool = v.pools[ref]
                    book = SplitBook(h, v, k, m, pool).run(calendar)
                    summary = audit(v, k, MODES[m], pool, book.daily, book.fills)
                    assert not summary["actual_over"] or m in DIAG
                    checks.append(dict(case=k, mode=m, **summary))
                    if m in CONTROL:
                        comp.extend(
                            controls(z if CONTROL[m][0] == "020" else zz, m, k, book)
                        )
                    trades.append(save(tickets, dest, m, k, book))
                    del book
            print(
                m,
                len(checks),
                len(comp),
                max(x["peak_error"] for x in checks),
                flush=True,
            )
    assert len(checks) == 600 and len(comp) == 108
    write(root / "controls.csv", comp)
    write(root / "trades.csv", trades)
    write(root / "checks.csv", checks)


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
