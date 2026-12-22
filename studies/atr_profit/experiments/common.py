import csv
import json
import os
import sys
import shutil
from pathlib import Path
from hashlib import sha256
from types import ModuleType
from contextlib import contextmanager
from unittest.mock import patch
from studies.manage import verify, digest
import numpy as np
from .market import make_market

ID = "atr_profit"
CODE = Path("studies") / ID
ROOT = Path("results") / ID
MODES = ("auction", "guard02")


def read(p):
    with p.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def load(p):
    return json.loads(p.read_bytes())


def write(p, rows):
    with p.open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def dump(p, value):
    with p.open("x") as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)


def seal(p):
    return sha256(
        json.dumps(
            {
                str(f.relative_to(p)): digest(f)
                for f in sorted(p.rglob("*"))
                if f.is_file() and "tmp" not in f.relative_to(p).parts
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()


def guard(root, ref, data):
    if not __debug__:
        raise RuntimeError("assertions required")
    assert (
        root.resolve().parent == ROOT.resolve()
        and ref.resolve() == (ROOT / "reference").resolve()
    )
    assert (root / "tmp").resolve() == Path(os.environ["TMPDIR"]).resolve()
    assert verify(ID) == load(root / "run.json")["references"]
    shutil.copytree(CODE, root / "source", ignore=shutil.ignore_patterns("__pycache__"))
    dump(
        root / "config.json",
        dict(
            argv=sys.argv,
            python=sys.version,
            numpy=np.__version__,
            code=seal(root / "source"),
            data=digest(data / "manifest.json"),
        ),
    )


def module(ref):
    assert "cnfreeze" not in sys.modules
    frozen = ModuleType("cnfreeze")
    frozen.__path__ = [str(ref.resolve())]
    sys.modules["cnfreeze"] = frozen
    from cnfreeze.ashare import pool_replay as p

    for k, x in sys.modules.items():
        if k.startswith("cnfreeze.") and getattr(x, "__file__", None):
            assert Path(x.__file__).resolve().is_relative_to(ref.resolve())
    return p


@contextmanager
def market(root, ref, data):
    guard(root, ref, data)
    p = module(ref)
    m = make_market(ref, data, p)
    m.policy = load(ref / "v1/rules.json")["policy"]
    m.expected = read(ref / "v1/curves.csv")
    m.pin = load(ref / "v1/audit.json")
    assert [x["day"] for x in m.expected] == m.v.days[120:]
    check = p.rules._check_day

    def extend(day):
        if day not in m.v.days[-3:]:
            return check(day)

    with (
        patch.object(p.rules, "_check_day", extend),
        patch.object(p.rules, "_board", p.pool_board),
    ):
        yield m, p


def verify_book(p, m, b, initial, baseline=False):
    check = p.audit(m.v, b.daily, b.orders, {}, initial=initial)
    assert check["days"] == 2420 and check["max_error"] < 1e-5 and not b.frozen
    for i in range(-3, 0):
        assert set(b.daily[i - 1]["holdings"]) <= m.live[i]
    for x in b.orders:
        if x["day"] > m.v.days[-4]:
            assert x["symbol"] in m.live[m.v.ix[x["day"]]]
        if x["side"] == "BUY" and x["reason"] != "add":
            p._breakout(m.v, b.pool, x)
    if baseline:
        mode = baseline
        assert all(
            float(r[mode]) == q["nav"] for r, q in zip(m.expected, b.daily, strict=True)
        )
        old = [x for x in b.orders if x["day"] <= "2026-09-24"]
        sig = sha256(json.dumps(old, sort_keys=True, default=str).encode()).hexdigest()
        assert sig == m.pin[mode]["prefix"] and len(old) == m.pin[mode]["matched"]
        check["matched"] = len(old)
        check["prefix"] = sig
    return check


def run(root, ref, data):
    with market(root, ref, data) as (m, p):
        tests = {}
        for mode in MODES:
            b = p.PoolBook(
                m.market,
                m.v,
                m.policy,
                m.pool,
                m.ind,
                m.terms,
                p.executions("CN")[mode],
                schedule={},
            ).run(m.cal)
            tests[mode] = verify_book(p, m, b, 10_000_000, mode)
            print(mode, tests[mode], b.prev)
        dump(root / "verified.json", tests)


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
