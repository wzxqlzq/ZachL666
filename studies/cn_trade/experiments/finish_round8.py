"""Verify, then publish one compact bundle without the PIT cache."""

from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import sys
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round8 import verify
from studies.cn_trade.validation.round1 import rows, same, save
from studies.manage import digest


def main(run):
    verify(run)
    for num in ("005", "006", "012"):
        root = run.parent / num
        for line in (root / "SHA256SUMS").read_text().splitlines():
            expected, name = line.split("  ", 1)
            assert digest(root / name) == expected
    assert "passed" in (run / "tests.log").read_text()
    assert all("Traceback" not in p.read_text() for p in run.glob("*.log"))
    accounts = rows(run / "accounts.csv")
    daily = {r["day"]: r for r in rows(run / "daily.csv")}
    dates = rows(run / "same_dates.csv")
    matched = rows(run / "matched.csv")
    assert (
        len(accounts) == 16
        and len(matched) == 12
        and len(daily) == 2417
        and len(dates) == 8
    )
    assert len(rows(run / "attribution.csv")) == 9
    trades = rows(run / "fixed_trades.csv")
    assert len(trades) == 2034

    def indexed(anchor, key):
        return {
            (r["symbol"], r["entry"]): r
            for r in trades
            if r["anchor"] == anchor and r["case"] == key
        }

    h, c = indexed("H10", "H10"), indexed("H10", "C10")
    assert h.keys() == c.keys() and len(h) == 262
    changes = []
    for (sym, day), t in h.items():
        u = c[sym, day]
        if t["exit"] == u["exit"]:
            same(float(t["net"]), float(u["net"]))
            continue
        changes.append(
            dict(
                symbol=sym,
                entry=day,
                shares=t["shares"],
                H10_activation=t["activated"],
                C10_activation=u["activated"],
                H10_exit=t["exit"],
                C10_exit=u["exit"],
                H10_reason=t["reason"],
                C10_reason=u["reason"],
                H10_ret=t["ret"],
                C10_ret=u["ret"],
                delta=float(u["net"]) - float(t["net"]),
            )
        )
    item = next(
        r
        for r in matched
        if r["anchor"] == "H10" and r["case"] == "C10" and r["period"] == "all"
    )
    assert len(changes) == int(item["changed"])
    same(sum(r["delta"] for r in changes), float(item["delta"]))
    save(run / "changed_exits.csv", changes)
    print(
        "H10 paired",
        len(changes),
        "changed exits",
        sum(t["activated"] != c[key]["activated"] for key, t in h.items()),
        "activation differences",
    )
    assert len(rows(run / "intervals.csv")) == 12
    for r in dates:
        col = r["mode"] + "_" + r["case"]
        a, b = [float(daily[x][col]) for x in ("2019-04-08", "2020-03-27")]
        same(float(r["total"]), b / a - 1)
    for r in accounts:
        col = r["mode"] + "_" + r["case"]
        same(float(r["closing"]), float(daily["2026-12-16"][col]))
        if r["period"] == "post":
            same(float(r["opening"]), float(daily["2021-12-31"][col]))
    for tag in ("all", "post"):
        sub = [r for r in matched if r["period"] == tag and r["anchor"] == "S0"]
        assert len(sub) == 4 and len({(r["big"], r["n"]) for r in sub}) == 1
    for r in rows(run / "attribution.csv"):
        same(float(r["whole"]), float(r["exit_only"]) + float(r["later"]))
    snap(run, "README.md", "experiments/finish_round8.py")
    for p in (run / "source").rglob("*"):
        if p.is_file():
            assert digest(p) == digest(
                Path("studies/cn_trade") / p.relative_to(run / "source")
            )
    files = sorted(
        p
        for p in run.rglob("*")
        if p.is_file() and p.relative_to(run).parts[0] not in ("tmp", "cache")
    )
    assert sum("accounts" in p.parts for p in files) == 24
    manifest = run / "SHA256SUMS"
    with manifest.open("x") as f:
        for p in files:
            f.write(f"{digest(p)}  {p.relative_to(run)}\n")
    target = run / "cap80_close_confirmation.zip"
    with ZipFile(target, "x", ZIP_DEFLATED) as z:
        for p in [*files, manifest]:
            z.write(p, p.relative_to(run))
    with ZipFile(target) as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            expected, name = line.split("  ", 1)
            assert sha256(z.read(name)).hexdigest() == expected
    out = Path("/mnt/data/cn_trade") / run.name
    out.mkdir(exist_ok=False, parents=True, mode=0o700)
    with (out / target.name).open("xb") as f:
        f.write(target.read_bytes())
    assert digest(out / target.name) == digest(target)
    print(
        out / target.name,
        len(files),
        "files plus checksum manifest",
        target.stat().st_size,
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
