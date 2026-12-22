"""Cross-check closed A-share sessions, preserve private inputs and freeze previous rows."""

from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from python_calamine import CalamineWorkbook
import numpy as np
from .common import read, load, dump, write, seal, ROOT, guard, PIT_SHA
from studies.manage import digest
from .panel import presence

ANCHOR = "2026-12-16"
LAUNCH = "2026-12-21"
PINS = {
    "067": "8b3a8c0f46bad955a1b9f62a33630221442e1fef8dde0994069eadff9c592ae4",
    "063": "905ec9b182aee320d74a41cd3548759d0ea96705c317d9d050933152691dd41e",
    "050": "6867c15d27cd99ff6cf30185016c0cb837aad4c52075529ca6b67bbbdf3f9778",
    "057": "c321651f5a00d99699e2ecdfd7e517fdcebbf7395b343dabc7ab5147d7c8d27b",
    "008": "4b5dff513f8c613e004575a06d45069bad3f0851b7bcf2ed30639102f349978b",
}
# Cash dividends per old share, before investor-specific withholding.
CASH = {
    ("600372.SSE", "2026-12-17"): ("0.022", "2026-12-10/1225717027"),
    ("600519.SSE", "2026-12-18"): ("25.60", "2026-12-12/1225720858"),
    ("002028.SZSE", "2026-12-18"): ("0.1999568", "2026-12-12/1225720814"),
    ("000166.SZSE", "2026-12-21"): ("0.05", "2026-12-12/1225722481"),
}


def cent(amount):
    return float(Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def code(s):
    return ("sh" if s.endswith(".SSE") else "sz") + s[:6]


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def series(raw, c):
    a = load(raw / (c + ".sina"))
    b = load(raw / (c + ".tencent"))["data"][c]
    return {x["day"]: x for x in a}, {x[0]: x for x in b["day"]}, b["qt"][c]


def read_quotes(root, data, capture, prior=None):
    raw = capture / "public"
    rows = read(capture / "sources.csv")
    require(
        len(rows) == 603
        and all(x["sha256"] and digest(raw / x["file"]) == x["sha256"] for x in rows),
        "incomplete raw feeds",
    )
    until = load(capture / "request.json")["asof"]
    mem = presence(data, "CN", [ANCHOR])[0]
    sheet = (
        CalamineWorkbook.from_path(str(raw / "000300cons.xls"))
        .get_sheet_by_index(0)
        .to_python()[1:]
    )
    issue = {x[0] for x in sheet}
    require(
        len(sheet) == 300
        and {x[4] for x in sheet} == {s[:6] for s in mem}
        and len(issue) == 1,
        "CSI300 membership changed or incomplete",
    )
    a, b, _ = series(raw, "sh000300")
    cal = sorted(d for d in a if ANCHOR <= d <= until)
    require(
        cal == sorted(b)
        and cal[:4] == [ANCHOR, "2026-12-17", "2026-12-18", LAUNCH]
        and cal[-1] == until,
        "missing index trading dates",
    )
    vintage = next(iter(issue))
    require(
        cal[-2].replace("-", "") <= vintage <= until.replace("-", ""),
        "stale or future index sheet",
    )
    if prior:
        require(prior["days"] == cal[1:-1], "append exactly one completed session")
    lock = ROOT / "reference/cn_ledger_v1"
    info = load(lock / "inputs.json")
    old = np.load(lock / "bars.npy", mmap_mode="r")
    require(
        info["days"][-1] == ANCHOR and info["bar_sha"] == digest(lock / "bars.npy"),
        "wrong base",
    )
    prior_rows = {(t["symbol"], t["day"]): t for t in prior["rows"]} if prior else {}
    quotes = []
    events = []
    for s in sorted(mem):
        c = code(s)
        x, y, q = series(raw, c)
        require(
            q[30][:8] == until.replace("-", "")
            and q[2] == s[:6]
            and "ST" not in q[1].upper(),
            f"{s} stale or ST",
        )
        require(
            sorted(y) == [d for d in cal if d in x] == cal,
            f"{s} missing data or suspension needs review",
        )
        last = None
        for i, d in enumerate(cal):
            a = x[d]
            z = y[d]
            op, h, low, close = [float(a[k]) for k in ("open", "high", "low", "close")]
            vol = int(a["volume"])
            require(
                [op, close, h, low] == list(map(float, z[1:5]))
                and vol > 0
                and 0 < low <= min(op, close) <= max(op, close) <= h,
                f"{s} price mismatch {d}",
            )
            require(all(cent(p) == p for p in (op, h, low, close)), s)
            if not i:
                require(
                    list(old[info["symbols"].index(s), -1, :4]) == [op, h, low, close],
                    f"anchor {s}",
                )
                last = close
                continue
            ref = last
            cash = 0.0
            if len(z) > 6:
                require(
                    len(z) == 7 and z[6]["cqr"] == d and z[6]["djr"] == cal[i - 1],
                    f"event {s} {d}",
                )
                ev = z[6]
                if (s, d) in CASH:
                    amt, key = CASH[s, d]
                    source = "https://static.cninfo.com.cn/finalpage/" + key + ".PDF"
                    require(
                        abs(float(amt) - float(ev["fh_sh"]) / 10) < 1e-6,
                        "cash mismatch",
                    )
                else:
                    import re

                    require(
                        d > LAUNCH
                        and re.fullmatch(r"10派[0-9.]+元", ev["FHcontent"]) is not None
                        and float(ev["fh_sh"]) > 0,
                        f"{s} complex event {d}",
                    )
                    amt = str(Decimal(ev["fh_sh"]) / 10)
                    source = "Tencent cash event / reference check"
                cash = float(amt)
                ref = cent(Decimal(str(last)) - Decimal(amt))
                events.append(
                    dict(
                        symbol=s,
                        record=cal[i - 1],
                        ex=d,
                        multiplier=ref / last,
                        cash=cash,
                        bonus=0,
                        transfer=0,
                        rights=0,
                        price=0,
                        payment=d,
                        listing="",
                        subscribe="",
                        source=source,
                    )
                )
            require(
                i != len(cal) - 1
                or (float(q[4]) == ref and float(q[3]) == close and float(q[5]) == op),
                f"{s} latest reference conflict {d} {ref} {q[4]}",
            )
            row = dict(
                day=d,
                symbol=s,
                open=op,
                high=h,
                low=low,
                close=close,
                volume=vol,
                preclose=ref,
                st=0,
                cash=cash,
            )
            if prior and d < until:
                require(row == prior_rows[s, d], f"revision {s} {d}")
            quotes.append(row)
            last = close
    require(
        {(e["symbol"], e["ex"]) for e in events if e["ex"] <= LAUNCH} == set(CASH),
        "missing cash event",
    )
    names = {s: series(raw, code(s))[2][1] for s in sorted(mem)}
    packet = dict(
        days=cal[1:],
        rows=quotes,
        events=events,
        names=names,
        member_sheet=vintage,
        feed=seal(raw),
    )
    dump(root / "feed.json", packet)
    write(root / "actions.csv", events)
    print(
        "verified paired quotes", len(quotes), "actions", len(events), "sheet", vintage
    )
    return packet


def run(root, storage, data):
    guard(root)
    assert (
        storage.resolve() == ROOT.resolve()
        and digest(data / "manifest.json") == PIT_SHA
    )
    assert seal(storage / "067") == PINS["067"]
    read_quotes(root, data, storage / "067")


if __name__ == "__main__":
    import sys

    run(*map(Path, sys.argv[1:]))
