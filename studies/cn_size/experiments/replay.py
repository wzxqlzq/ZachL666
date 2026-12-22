"""Gate all non-baseline accounts on exact original ledger equality."""

import json
import platform
import resource
import shutil
import sys
from dataclasses import asdict, replace

from common import BP, ROOT, account, args, dump, history, read, save, setup, sha

from vnpy_research.analytics import summarize
from vnpy_research.engine import replay
from vnpy_research.reporting import export_market


def run():
    a = args()
    (a.run / "accounts").mkdir()
    cfg, m, ts, plan = setup(a)
    h = history(a, cfg, m, plan)
    save(a.run / "data_quality.csv", h.quality)
    print("Loaded", len(h.daily), "securities", len(h.sessions), "sessions", flush=True)
    meta = dict(
        config=cfg.raw,
        risks_bp=BP,
        command=sys.argv,
        source="R4_long",
        engine={
            str(p.relative_to(ROOT)): sha(p)
            for p in sorted((ROOT / "vnpy_research").rglob("*.py"))
        },
        python=platform.python_version(),
        files={f.name: sha(f) for f in a.ref.iterdir()},
        data={
            str(f): sha(f)
            for f in [
                a.data / "manifest.json",
                a.benchmark / "manifest.json",
                a.data / "CN.parquet",
                a.data / "cn_actions.csv",
            ]
        },
        read_batch=4096,
        threads=1,
    )
    dump(a.run / "inputs.json", meta)
    for bp in BP:
        rule = replace(ts, risk_per_trade=bp / 10000)
        assert replace(rule, risk_per_trade=0.01) == ts
        result = replay(m, rule, h, schedule=plan)
        folder = account(a, bp)
        stats = summarize(result)
        export_market(folder, result, stats)
        shutil.copyfile(a.ref / "selections.csv", folder / "selections.csv")
        dump(folder / "rules.json", asdict(rule))
        if bp == 100:
            checks = {}
            for name in [
                "equity_curve.csv",
                "orders.csv",
                "trades.csv",
                "signals.csv",
                "entitlements.csv",
                "summary.json",
                "selections.csv",
            ]:
                p, q = folder / name, a.ref / name
                x, y = (
                    (read(p), read(q))
                    if name.endswith(".csv")
                    else (json.loads(p.read_text()), json.loads(q.read_text()))
                )
                checks[name] = dict(
                    rows=len(x),
                    same=x == y,
                    exact_bytes=sha(p) == sha(q),
                    expected=sha(q),
                    actual=sha(p),
                )
            dump(a.run / "baseline_audit.json", checks)
            assert all(z["same"] for z in checks.values()), checks
            print(
                "Passed baseline before alternatives",
                [(f, t["rows"], t["exact_bytes"]) for f, t in checks.items()],
                flush=True,
            )
        print(
            bp,
            stats["closed"],
            stats["return_pct"],
            stats["sharpe"],
            stats["max_drawdown_pct"],
            "RSS KiB",
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            flush=True,
        )


if __name__ == "__main__":
    run()
