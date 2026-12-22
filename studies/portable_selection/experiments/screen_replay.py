"""Independent schedule adapter for the archived A-share book."""

import sys
from pathlib import Path
import numpy as np
from studies.manage import digest
from .common import guard, read, load, seal, ROOT, PIT_SHA
from .cn_actions import PIN8
from .cn_ledger import replay_accounts
from .screen_data import PICK_PIN, SIZE_PIN
from .panel import raw
from .cn_analysis import PINS

MATCH = {
    "f9ccea33e89d40f5d1ffd6709ef9effcee09dcf41b443c9bbd9090c759d404a5": "3e2f78c4268c1139cf869a04ed6f8c1c65247421241f24e698ff5d1d86d6b71d",
    "51eff4397b56b66a0c94be398fe95b9a8603dcd7edea3d6977ea3eb3b53f85ab": "9f1b3bf6a60e23aa0caec773c27cd6a303a7ef1cf648269514761b4254610490",
    "883d44abd3e6ad6a14b1cee92bf83bec732650d88a520e9457503e5f19da563e": "eb08aa81145fb8f7452ae44d1f44a7d3147a446d3fc10a51f428c4e761f0e3c7",
    SIZE_PIN: "10f9b9b3984560423c22d6f3bcd4bd1ea7fab2f6405ba26b39a5ee7549a930b1",
    PICK_PIN: "b5e61d9981e7d0a52b493e87fec497f79b294cb742c7eb6ed5f3a1d24921f740",
}


def form(days, live, rows, arms):
    schedule = {
        (r["universe"], r["week"]): frozenset(s for s in r["selected"].split(",") if s)
        for r in rows
    }
    assert len(schedule) == len(rows) == len(arms) * 498
    pools = {k: [] for k in arms}
    for key, (scope, _) in arms.items():
        active = frozenset()
        for d, u in zip(days, live, strict=True):
            active = schedule.get((key, d), active)
            if scope in ("CSI", "bridge"):
                active &= u
            if scope == "outside":
                active -= u
            assert len(active) <= 10
            pools[key].append(active)
    return pools


def run(root, src, ref, data, act, rank, rawroot, previous, *, plan=form, delay=True):
    guard(root)
    key = seal(rank)
    assert (
        seal(src) == PIN8 and seal(act) == MATCH[key] and seal(previous) == PINS["012"]
    )
    assert (
        ref.resolve() == (ROOT / "reference").resolve()
        and digest(data / "manifest.json") == PIT_SHA
    )
    meta = load(act / "catalog.json")
    df, tape = raw(rawroot)
    assert meta["days"] == df["days"] and meta["panels"] == key
    idx = {s: i for i, s in enumerate(df["names"])}
    rows = read(rank / "choices.csv")
    arms = load(rank / "arms.json")
    with np.load(act / "aux.npz") as bundle:
        aux = bundle["aux"]
    px = np.empty((*aux.shape[:2], 7), dtype=float)
    px[:, :, 4:] = aux
    del aux
    for j, s in enumerate(meta["extra"]):
        w = tape[:, idx[s]]
        for k, f in enumerate("ohlc"):
            px[j, :, k] = w[f] / 100
    del w, tape
    print("inputs", len(meta["need"]), px.shape)
    replay_accounts(
        root,
        src,
        ref,
        data,
        act,
        meta,
        quote_array=px,
        check_original=key == PICK_PIN,
        delay=delay,
        make_pools=lambda d, u: plan(d, u, rows, arms),
    )
    if key == PICK_PIN:
        with (
            np.load(previous / "nav.npz") as baseline,
            np.load(root / "nav.npz") as calc,
        ):
            for tag in baseline.files:
                if tag.split("__")[1] in ("CSI", "all", "outside"):
                    assert np.array_equal(calc[tag], baseline[tag]), tag
        print("all prior reference paths and stresses matched")


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
