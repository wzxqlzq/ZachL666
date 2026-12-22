from pathlib import Path
import json
import csv
import sys
import os
from types import ModuleType
from studies.manage import digest, verify
import numpy as np

ID = "cn_timesplit"
ROOT = Path("results") / ID
REF = ROOT / "reference"
DBHASH = "95601e2f1f5b62595a80e735a52da3a64c7446ebe7f8c984e3394b96f90e4778"


def read(x):
    with Path(x).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def write(x, rows):
    with Path(x).open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def load(x):
    return json.loads(Path(x).read_bytes())


def dump(x, y):
    with Path(x).open("x") as f:
        json.dump(
            y, f, ensure_ascii=False, allow_nan=False, indent=1, default=as_scalar
        )


def seal(x):
    from hashlib import sha256

    return sha256(
        json.dumps(
            {
                str(f.relative_to(x)): digest(f)
                for f in sorted(x.rglob("*"))
                if f.is_file() and "tmp" not in f.relative_to(x).parts
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()


def guard(root, ref):
    assert (
        __debug__
        and ref.resolve() == REF.resolve()
        and root.resolve().parent == ROOT.resolve()
    )
    assert verify(ID) == load(root / "run.json")["references"]
    assert Path(os.environ["TMPDIR"]) == root / "tmp"
    dump(
        root / "config.json",
        dict(
            args=sys.argv,
            python=sys.version,
            numpy=np.__version__,
            code=seal(root / "source"),
        ),
    )


def mount():
    frozen = ModuleType("cnfreeze")
    frozen.__path__ = [str(REF.resolve())]
    sys.modules["cnfreeze"] = frozen
    from cnfreeze.ashare import pool_replay as p

    return p


def check(folder, h):
    assert seal(folder) == h, folder
    return folder


def as_scalar(v):
    if isinstance(v, np.generic):
        return v.item()
    raise TypeError(str(type(v)))
