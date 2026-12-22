"""Verify, then publish one compact bundle without the PIT cache."""

from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import sys
from studies.cn_trade.experiments.prepare_round2 import snap
from studies.cn_trade.experiments.round9 import verify
from studies.cn_trade.validation.round1 import rows, same, save
from studies.manage import digest


def main(run):
    verify(run)
    for num in ("006", "013"):
        root = run.parent / num
        for line in (root / "SHA256SUMS").read_text().splitlines():
            expected, name = line.split("  ", 1)
            assert digest(root / name) == expected
    assert "passed" in (run / "tests.log").read_text()
    assert all("Traceback" not in p.read_text() for p in run.glob("*.log"))
    accounts = rows(run / "accounts.csv")
    summary = {
        (r["period"], r["group"], r["fill"]): r for r in rows(run / "matched.csv")
    }
    indexed = {(r["period"], r["mode"], r["case"]): r for r in accounts}
    changed = rows(run / "fixed_changes.csv")
    daily = rows(run / "daily.csv")
    assert len(indexed) == 8 and len(summary) == 60 and len(daily) == 2417
    assert (
        len(rows(run / "actual_groups.csv")) == 36
        and len(rows(run / "intervals.csv")) == 4
    )
    assert len(changed) == int(summary["all", "all", "all"]["changed"])
    assert all(
        r["close30"] and r["close30"] <= r["new_exit"] < (r["base_exit"] or "9999")
        for r in changed
    )
    rows_fixed = [r for r in rows(run / "trades.csv") if r["mode"] == "fixed"]

    def index(k):
        return {(r["symbol"], r["entry"]): r for r in rows_fixed if r["case"] == k}

    f, p = index("F10"), index("P80")
    assert f.keys() == p.keys() and len(f) == 243
    transitions = []
    for tag in ("all", "post"):
        pool = [
            (x, p[key]) for key, x in f.items() if tag == "all" or x["entry"] >= "2022"
        ]
        for fill in ("all", "full", "partial"):
            q = [
                (x, y)
                for x, y in pool
                if x["exit"]
                and float(x["peak_ret"]) >= 0.3
                and (fill == "all" or x["fill"] == fill)
            ]
            item = summary[tag, "winner", fill]
            assert len(q) == int(item["F10_n"])
            saved = sum(x["sold_early"] == "1" and y["sold_early"] == "0" for x, y in q)
            extra = sum(x["sold_early"] == "0" and y["sold_early"] == "1" for x, y in q)
            assert extra - saved == int(item["paired_P80_hits"]) - int(
                item["paired_F10_hits"]
            )
            protected = [y for x, y in q if y["reason"] == "profit_floor"]
            transitions.append(
                dict(
                    period=tag,
                    fill=fill,
                    n=len(q),
                    same_day=sum(
                        bool(x["close30"]) and x["close30"] == x["intraday30"]
                        for x, y in q
                    ),
                    later=sum(x["close30"] > x["intraday30"] for x, y in q),
                    extra_early=extra,
                    avoided_early=saved,
                    newly_kept=sum(
                        float(x["ret"]) < 0.3 <= float(y["ret"]) for x, y in q
                    ),
                    no_longer_kept=sum(
                        float(x["ret"]) >= 0.3 > float(y["ret"]) for x, y in q
                    ),
                    protected=len(protected),
                    net_under_80=sum(
                        float(y["net"]) < 0.8 * float(y["peak"]) for y in protected
                    ),
                )
            )
        for g in ("all", "winner"):
            z = summary[tag, g, "all"]
            sub = [
                r
                for r in changed
                if (tag == "all" or r["entry"] >= "2022")
                and (g == "all" or r["winner"] == "True")
            ]
            assert len(sub) == int(z["changed"])
            same(
                sum(float(r["new_net"]) - float(r["base_net"]) for r in sub),
                float(z["delta"]),
            )
            for key in (
                "F10_n",
                "F10_net",
                "P80_net",
                "F10_kept",
                "P80_kept",
                "paired_obs",
                "paired_F10_hits",
                "paired_P80_hits",
                "delta",
            ):
                same(
                    sum(
                        float(summary[tag, g, fill][key])
                        for fill in ("partial", "full")
                    ),
                    float(z[key]),
                )
        for mode in ("actual", "fixed"):
            for k in ("F10", "P80"):
                r = indexed[tag, mode, k]
                col = mode + "_" + k
                same(float(r["closing"]), float(daily[-1][col]))
                if tag == "post":
                    same(float(r["opening"]), float(daily[1216][col]))
    for r in rows(run / "attribution.csv"):
        same(float(r["whole"]), float(r["exit_only"]) + float(r["later"]))
    save(run / "transitions.csv", transitions)
    snap(run, "README.md", "experiments/finish_round9.py")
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
    assert sum("accounts" in p.parts for p in files) == 12
    manifest = run / "SHA256SUMS"
    with manifest.open("x") as f:
        for p in files:
            f.write(f"{digest(p)}  {p.relative_to(run)}\n")
    target = run / "cap80_winner_protection.zip"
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
