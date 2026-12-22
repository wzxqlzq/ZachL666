"""Guard private runs and read the verified split of historic market inputs."""

import csv
import json
import os
import shutil
import sys
from pathlib import Path
from hashlib import sha256
from zipfile import ZipFile
from studies.manage import digest, verify
import numpy as np

ID = "portable_selection"
CODE = Path("studies") / ID
ROOT = Path("results") / ID
DB_SHA = "95601e2f1f5b62595a80e735a52da3a64c7446ebe7f8c984e3394b96f90e4778"
PIT_SHA = "f3fea19942cbfaff7ee15df840b554951e0a86fc3e03ff800aeb6cafb26c9b47"
LIMIT = "2026-09-24"


def read(p):
    with p.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def write(p, rows):
    with p.open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def dump(p, meta):
    with p.open("x") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)


def load(p):
    return json.loads(p.read_bytes())


def seal(p):
    x = {
        str(f.relative_to(p)): digest(f)
        for f in sorted(p.rglob("*"))
        if f.is_file() and "tmp" not in f.relative_to(p).parts
    }
    return sha256(json.dumps(x, sort_keys=True).encode()).hexdigest()


def guard(root):
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    assert Path(os.environ["TMPDIR"]).resolve() == (root / "tmp").resolve()
    assert verify(ID) == load(root / "run.json")["references"]
    shutil.copytree(CODE, root / "source", ignore=shutil.ignore_patterns("__pycache__"))
    dump(
        root / "config.json",
        dict(
            argv=sys.argv,
            python=sys.version,
            numpy=np.__version__,
            code=seal(root / "source"),
            cutoff=LIMIT,
        ),
    )


def archive(ref):
    assert ref.resolve() == (ROOT / "reference").resolve()
    a = ref / "cap80_v1"
    with ZipFile(a / "CSI300_Correlation_replay.zip") as z:
        for txt in z.read("SHA256SUMS").decode().splitlines():
            sig, k = txt.split("  ", 1)
            assert sig == sha256(z.read(k)).hexdigest()
        assert (
            z.read("output/cases/cap80/selections.csv")
            == (a / "selections.csv").read_bytes()
        )
        top = list(
            csv.DictReader(z.read("output/top40.csv").decode("utf-8-sig").splitlines())
        )
    return read(a / "selections.csv"), top
