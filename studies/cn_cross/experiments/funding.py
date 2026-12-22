"""Replay equal-risk cash and unrestricted portfolios on the same history."""

from collections import defaultdict
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import fcntl
import gc
import json
import os
from pathlib import Path
import sys
import shutil
from zipfile import ZipFile
import numpy as np
import duckdb
from studies.manage import verify, digest
from studies.cn_cross.experiments.replay import ROOT, CODE, REF, PIT_SHA, history
from studies.cn_cross.strategies.funding import Budget, POLICY, OLD
from vnpy_research.config import parse_config
from vnpy_research.analytics import summarize
from vnpy_research.reporting import write_json, write_csv, export_market
from vnpy_research.data.pit import verify as verify_pit

PIN = "0c9ebe447d269e0ec0c386b67f4f5ae68ea886d1a8ca22687f59b390985e256c"


@contextmanager
def exclusive():
    fd = os.open(".", os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def replay(src, out, data):
    assert __debug__ and out.resolve().parent == ROOT.resolve() and not out.is_symlink()
    info = json.loads((out / "run.json").read_bytes())
    assert info["run"] == out.name and info["references"] == verify("cn_cross")
    bundle = src / "CSI300_pyramid.zip"
    assert src == ROOT / "013" and digest(bundle) == PIN
    with ZipFile(bundle) as z:
        pinned = {}
        for line in z.read("SHA256SUMS").decode().splitlines():
            sha, p = line.split("  ", 1)
            assert sha256(z.read(p)).hexdigest() == sha
            pinned[p] = sha
        spec = json.loads(z.read("design.json"))
        prior = json.loads(z.read("inputs.json"))
    raw = spec["config"]
    pools = spec["pools"]
    assert raw == json.loads((CODE / "experiments/config.json").read_bytes())
    for sub in ("references", "experiments", "strategies"):
        shutil.copytree(
            CODE / sub,
            out / "source" / sub,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    write_json(
        out / "design.json",
        dict(
            config=raw,
            pools=pools,
            policies=POLICY,
            argv=sys.argv,
            python=sys.version,
            data=str(data),
            parent=PIN,
            numpy=np.__version__,
            duckdb=duckdb.__version__,
            plan=digest(out / "plan.md"),
        ),
    )
    assert digest(data / "manifest.json") == PIT_SHA
    with exclusive():
        verify_pit(data, json.loads((data / "manifest.json").read_bytes()))
        h, schedules = history(
            data,
            out,
            parse_config(raw),
            extra_schedules={"tw_v1": REF / "tw_v1/TW8.csv"},
        )
    assert digest(out / "bars.npy") == prior["bar_sha"]
    assert (
        json.loads((out / "inputs.json").read_bytes())["schedules"]
        == prior["schedules"]
    )
    events = defaultdict(list)
    for d in sorted(h.actions):
        for event in h.actions[d]:
            events[event.symbol].append(event)
    dest = out / "accounts"
    dest.mkdir()
    verified = []
    disabled = []

    def batch(modes):
        accounts = {}
        for m in modes:
            cfg = deepcopy(raw)
            cfg["strategy"]["risk_per_trade"] = POLICY[m][0]
            cfg = parse_config(cfg)
            (dest / m).mkdir()
            for k, ref in pools.items():
                accounts[m, k] = Budget(cfg, h, schedules[ref], events, k, m)
        past = h.completed(55)
        failed = set()
        for d in sorted(h.sessions):
            h.rebase(past, d)
            bars = {s: daily[d] for s, daily in h.daily.items() if d in daily}
            for key, account in accounts.items():
                if key in failed:
                    continue
                account.step(d, bars, past)
                if account.a.equity <= 0:
                    assert account.credit
                    disabled.append(
                        dict(mode=key[0], case=key[1], day=str(d), nav=account.a.equity)
                    )
                    failed.add(key)
            for s, b in bars.items():
                past[s].append(b)
                del past[s][:-55]
        for (m, k), account in accounts.items():
            folder = dest / m / k
            if (m, k) in failed:
                folder.mkdir()
                write_csv(folder / "failed.csv", account.a.curve)
                continue
            result = account.finish()
            stats = summarize(result)
            fills = sum(r["qty"] > 0 for r in account.log)
            if POLICY[m][1]:
                stats.update(
                    add_fills=fills,
                    attempts=len(account.log),
                    all_commission=stats["commission"]
                    + sum(x["fee"] for x in account.log),
                )
            export_market(folder, result, stats)
            if account.log:
                write_csv(folder / "adds.csv", account.log)
            if m in OLD:
                for p in sorted(folder.iterdir()):
                    prior_path = f"accounts/{OLD[m]}/{k}/{p.name}"
                    assert digest(p) == pinned[prior_path], prior_path
                    verified.append(
                        dict(mode=m, case=k, path=prior_path, sha=digest(p))
                    )
            print(
                m,
                k,
                fills,
                round(stats["annualized_pct"], 3),
                round(stats["sharpe"], 4),
                round(stats["max_drawdown_pct"], 3),
                flush=True,
            )

    modes = list(POLICY)
    for i in range(0, len(modes), 4):
        with exclusive():
            batch(modes[i : i + 4])
            gc.collect()
    assert len(verified) == 234
    write_csv(out / "verified.csv", verified)
    write_json(out / "disabled.json", disabled)


if __name__ == "__main__":
    replay(*map(Path, sys.argv[1:]))
