"""Primary comparison before sensitivity checks. Run under the study directory lock."""

import json
import platform
import resource
import shutil
import sys
from dataclasses import asdict, replace

from common import CODE, ROOT, args, dump, history, read, setup, sha

from studies.cn_size.strategies.entry_cap import EntryCap
from vnpy_research.analytics import summarize
from vnpy_research.engine import replay
from vnpy_research.reporting import export_market

SPECS = {
    "base": (100, None),
    "half": (50, None),
    "cap20": (100, 20),
    "cap15": (100, 15),
    "cap30": (100, 30),
}
PIN = "aae488a4b6aabf59d1af2bdf15be6aade3f2da59a6c141f436eadaba5c642b88"
FILES = [
    "equity_curve.csv",
    "orders.csv",
    "signals.csv",
    "trades.csv",
    "entitlements.csv",
    "summary.json",
]


def run():
    a = args()
    out = a.run
    prior = out.parent / "001"
    assert sha(prior / "SHA256SUMS") == PIN
    pins = {r[66:]: r[:64] for r in (prior / "SHA256SUMS").read_text().splitlines()}
    for k in ["100bp", "050bp"]:
        for f in FILES + ["selections.csv"]:
            path = f"accounts/{k}/{f}"
            assert sha(prior / path) == pins[path]
    for f in ["common.py", "exposure.py", "metrics.py"]:
        assert sha(CODE / "experiments" / f) == pins["code/experiments/" + f]
    assert sha(out / "plan.md") == sha(CODE / "experiments/cap_plan.md")
    assert "Verified all" in (out / "datasets.log").read_text()
    cfg, m, ts, plan = setup(a)
    assert set(m.lots.values()) == {100}
    h = history(a, cfg, m, plan)
    base = out / "accounts"
    base.mkdir()
    shutil.copyfile(a.ref / "selections.csv", out / "selections.csv")
    meta = dict(
        head=json.loads((out / "run.json").read_bytes())["git_head"],
        python=platform.python_version(),
        command=sys.argv,
        settings=asdict(ts),
        execution=asdict(m.execution),
        source="R4_long",
        plans=SPECS,
        baseline_manifest=PIN,
        inputs={
            str(f): sha(f)
            for f in [
                a.ref / "source.json",
                out / "plan.md",
                a.data / "manifest.json",
                a.data / "CN.parquet",
                a.data / "cn_actions.csv",
                a.benchmark / "manifest.json",
            ]
        },
        engine={
            str(p.relative_to(ROOT)): sha(p)
            for p in sorted((ROOT / "vnpy_research").rglob("*.py"))
        },
        thread_count=1,
        batch=4096,
    )
    dump(out / "inputs.json", meta)
    verified = {}
    for tag, (bp, cap) in SPECS.items():
        cfg0 = replace(ts, risk_per_trade=bp / 1e4)
        model = EntryCap(cfg0, cap) if cap else None
        result = replay(m, cfg0, h, strategy=model, schedule=plan)
        stats = summarize(result)
        export_market(base / tag, result, stats)
        if not cap:
            expected = prior / "accounts" / f"{bp:03d}bp"
            checks = {}
            for f in FILES + ["selections.csv"]:
                current = (out if f == "selections.csv" else base / tag) / f
                refhash = sha(expected / f)
                assert refhash == sha(current), (tag, f)
                if bp == 100:
                    assert sha(a.ref / f) == refhash
                checks[f] = dict(
                    sha256=refhash, rows=len(read(current)) if f.endswith(".csv") else 1
                )
            verified[tag] = checks
            print("Exact 001 match:", tag, len(checks), "files", flush=True)
            if tag == "half":
                dump(out / "parity.json", verified)
        else:
            assert len(verified) == 2
        print(
            tag,
            stats["closed"],
            *[
                round(stats[k], 5)
                for k in (
                    "annualized_pct",
                    "sharpe",
                    "max_drawdown_pct",
                    "average_usage_pct",
                )
            ],
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            flush=True,
        )


if __name__ == "__main__":
    run()
