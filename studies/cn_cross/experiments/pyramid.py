"""Cross the three lists, two exits, and five pyramiding schemes and seven controls."""

from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile
import json
import shutil
import sys
import numpy as np
import duckdb
from studies.manage import verify, digest
from studies.cn_cross.experiments.drawdown import PIN
from studies.cn_cross.experiments.replay import CODE, REF, ROOT, PIT_SHA, history
from studies.cn_cross.strategies.pyramid import POLICIES, Pyramid
from studies.cn_cross.experiments.omit import check9, PIN9
from copy import deepcopy
from hashlib import sha256
from vnpy_research.analytics import summarize
from vnpy_research.reporting import write_json, write_csv, export_market
from vnpy_research.data.pit import verify as verify_pit
from vnpy_research.config import parse_config


BRIDGE_PIN = "0294c6120edd8409c683ae8b3e24ebc84a3c0a2548425358b2f5ce49d4d8cd80"


def fixed_accounts(parent, out):
    assert parent == ROOT / "013"
    files = sorted(
        x for m in "HCLR" for x in (parent / "accounts" / m).glob("*/*") if x.is_file()
    )
    manifest = "".join(
        str(x.relative_to(parent)) + ":" + digest(x) + "\n" for x in files
    )
    assert len(files) == 162 and sha256(manifest.encode()).hexdigest() == BRIDGE_PIN
    verified = []
    for path in files:
        rel = path.relative_to(parent)
        dst = out / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        assert not dst.exists() and not path.is_symlink()
        shutil.copyfile(path, dst)
        assert digest(path) == digest(dst)
        verified.append(
            dict(
                case=path.parent.name,
                mode=path.parent.parent.name,
                file=path.name,
                sha=digest(dst),
            )
        )
    return verified


def run(old, src, out, data, parent=None):
    assert __debug__ and out.resolve().parent == ROOT.resolve() and not out.is_symlink()
    info = json.loads((out / "run.json").read_bytes())
    assert info["run"] == out.name and verify("cn_cross") == info["references"]
    assert old == ROOT / "004" and digest(old / "CSI300_cross_risk.zip") == PIN
    with ZipFile(old / "CSI300_cross_risk.zip") as z:
        for line in z.read("SHA256SUMS").decode().splitlines():
            sha, name = line.split("  ", 1)
            assert digest(Path(name)) == sha
    check9(src)
    assert digest(data / "manifest.json") == PIT_SHA
    verify_pit(data, json.loads((data / "manifest.json").read_bytes()))
    for sub in ("references", "experiments", "strategies"):
        shutil.copytree(
            CODE / sub,
            out / "source" / sub,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    spec = json.loads((src / "design.json").read_bytes())
    raw = spec["cfg"]
    assert raw == json.loads((CODE / "experiments/config.json").read_bytes())
    cfg = parse_config(raw)

    pools = spec["pools"]
    policies = (
        POLICIES
        if not parent
        else {m: POLICIES["C" if m in "GJ" else m] for m in "HCLRGJ"}
    )
    write_json(
        out / "design.json",
        dict(
            argv=sys.argv,
            python=sys.version,
            numpy=np.__version__,
            duckdb=duckdb.__version__,
            original=PIN,
            base=PIN9,
            plan=digest(out / "plan.md"),
            config=raw,
            pools=pools,
            policies=policies,
            parent=BRIDGE_PIN if parent else None,
        ),
    )
    h, schedules = history(
        data, out, cfg, extra_schedules={"tw_v1": REF / "tw_v1/TW8.csv"}
    )
    assert digest(out / "bars.npy") == digest(src / "bars.npy")
    events = defaultdict(list)
    for d in sorted(h.actions):
        for a in h.actions[d]:
            events[a.symbol].append(a)

    (out / "accounts").mkdir()
    verified = fixed_accounts(parent, out) if parent else []
    modes = list("GJ") if parent else list(policies)
    for start in range(0, len(modes), 4):
        accounts = {}
        for mode in modes[start : start + 4]:
            config = deepcopy(raw)
            config["strategy"]["risk_per_trade"] = policies[mode][0]
            cfg = parse_config(config)
            (out / "accounts" / mode).mkdir()
            for k, ref in pools.items():
                accounts[mode, k] = Pyramid(cfg, h, schedules[ref], events, k, mode)
        past = h.completed(55)
        for d in sorted(h.sessions):
            h.rebase(past, d)
            bars = {s: daily[d] for s, daily in h.daily.items() if d in daily}
            for obj in accounts.values():
                obj.step(d, bars, past)
            for s, bar in bars.items():
                past[s].append(bar)
                del past[s][:-55]

        for (mode, k), account in accounts.items():
            folder = out / "accounts" / mode / k
            res = account.finish()
            stats = summarize(res)
            fills = sum(t["qty"] > 0 for t in account.log)
            if policies[mode][1]:
                stats.update(
                    add_fills=fills,
                    attempts=len(account.log),
                    all_commission=stats["commission"]
                    + sum(t["fee"] for t in account.log),
                )
            export_market(folder, res, stats)
            if account.log:
                write_csv(folder / "adds.csv", account.log)
            if mode == "A" or (mode in ("H", "Q") and k in "ABCD"):
                parent = (
                    src / "accounts/base" / k
                    if mode == "A"
                    else old / "accounts" / ("r050" if mode == "H" else "r025") / k
                )
                for p in sorted(folder.iterdir()):
                    assert digest(p) == digest(parent / p.name), p
                    verified.append(dict(case=k, mode=mode, file=p.name, sha=digest(p)))
            print(
                mode,
                k,
                fills,
                round(stats["annualized_pct"], 3),
                round(stats["sharpe"], 4),
                round(stats["max_drawdown_pct"], 3),
                flush=True,
            )
        del accounts
    assert len(verified) == (162 if parent else 84)
    write_csv(out / "verified.csv", verified)


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
