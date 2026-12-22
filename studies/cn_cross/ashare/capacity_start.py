"""Extra matched replay after viewing 055. No new parameter search."""

from dataclasses import replace, asdict
from functools import partial
from io import BytesIO
from zipfile import ZipFile
from pathlib import Path
import json

import numpy as np
from studies.manage import digest
from studies.cn_cross.experiments.pursuit_check import seal
from .paired import (
    config,
    prepare,
    executions,
    policy,
    Recorder,
    KEYS,
    REFS,
    ROOT,
    write,
    write_json,
    compare_old,
    validate_pairs,
)
from .paired_compare import calculate, STRESS, rank
from .neighbours import PairedBook, terminal_schedule, audit

PIN055 = "b3c531b582ab5746b1d83339a1e8bfc75a1bc22c0498ac2ed0f079df5f7a9010"
SHOCKS = ("main", "cap01", "cap01_double")


def run(args):
    assert seal(ROOT / "055")[0] == PIN055
    old = json.loads((ROOT / "055/inference.json").read_bytes())
    assert old["script"] == digest(args.root / "055_compare.py")
    calculate(args.root, args.archive)
    for path in (ROOT / "055").glob("*.csv"):
        assert digest(path) == digest(args.root / path.name)
    h, v, cal, signal, prices = prepare(args, multi=True)
    schedule = terminal_schedule(args, h)
    sink = Recorder(args.root)
    out = []
    cases = {}
    with ZipFile(args.archive) as z:
        old_nav = {}
        for parent in ("047", "049"):
            with np.load(BytesIO(z.read(parent + "/curves.npz"))) as nv:
                old_nav.update({k: nv[k] for k in nv.files})
    with np.load(ROOT / "051/curves.npz") as nv:
        expected = dict(nv.items())
    reps = 0
    for year in (2017, 2022, 2025):
        pool = [
            w if d >= str(year) else frozenset()
            for w, d in zip(v.pools[REFS["B"]], v.days, strict=True)
        ]
        for shock in SHOCKS:
            variant = f"{year}_{shock}"
            cases[variant] = {}
            for j, (m, base) in enumerate(executions(args.market).items()):
                engine = replace(
                    base,
                    share=0.01 if shock != "main" else 0.0,
                    slip=0.001 if shock == "cap01_double" else base.slip,
                )
                cases[variant][m] = asdict(engine)
                group = []
                for k in KEYS:
                    b = PairedBook(
                        h, v, policy(k), pool, signal, prices, engine, schedule=schedule
                    ).run(cal)
                    assert not b.frozen and not b.conversions
                    sink.add(b, k, m, variant, year, partial(audit, schedule=schedule))
                    path = sink.paths["__".join([k, m, variant])]
                    if shock == "main":
                        tag = "main" if year == 2017 else f"cash{year}"
                        assert np.array_equal(expected["__".join([k, m, tag])], path)
                        reps += 1
                    if year == 2017:
                        if shock == "main":
                            compare_old(args.archive, k, m, b)
                        assert np.array_equal(
                            old_nav[k + "__" + STRESS[shock][j]], path
                        )
                        reps += int(shock != "main")
                    fills = sink.trading[-1]
                    group.append(
                        dict(
                            **sink.scores[-1],
                            year=year,
                            shock=shock,
                            partial=fills["partial"],
                            capacity=fills["capacity"],
                            buys=fills["buys"],
                            sells=fills["sells"],
                        )
                    )
                out.extend(rank(group))
    assert reps == 30 and validate_pairs(out) == set(cases)
    sink.save(cases)
    write(args.root / "cash_stress.csv", out)
    write_json(
        args.root / "capacity.json",
        dict(
            engines=cases, reproduced=reps, review=PIN055, code=digest(Path(__file__))
        ),
    )
    print("confirmed 055 and", reps, "existing paths")


if __name__ == "__main__":
    run(config())
