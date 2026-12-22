"""Verify and fingerprint the existing study. No market access or strategy calls."""

from pathlib import Path
from shutil import copyfileobj
import sys

from .base import ID, ROOT, digest, dump, guard, load, seal


ARCHIVES = {
    "025": "ab0789f0115292a16713f9ad2c7d613f23b13c4b48fab6962d10b1b60c240dec",
    "038": "aa25bff28e7c2825d0505f0ab71154367b49e75d56ade832c09c755bbdb847e1",
}
COUNTS = {
    "012/jobs.json": 791,
    "021/jobs.json": 548,
    "027/grid.json": 27,
    "027/locked.json": 11,
}


def run(root, ref):
    guard(root, ref)
    record = load(root / "run.json")
    history = {}
    for n in range(1, 39):
        key = f"{n:03d}"
        run_dir = ROOT / key
        info = load(run_dir / "run.json")
        assert info["study"] == ID and info["run"] == key
        history[key] = seal(run_dir)
    publications = {}
    for key, expected in ARCHIVES.items():
        folder = ROOT / key
        assert load(folder / "run.json")["references"] == record["references"]
        assert seal(folder / "source") == load(folder / "config.json")["code"]
        pins = load(folder / "pins.json")
        for item, value in pins.items():
            assert history[item] == value, item
        files = load(folder / "checksums.json")
        assert files["audit.zip"]["sha256"] == expected
        for filename, meta in files.items():
            assert digest(folder / filename) == meta["sha256"]
        publications[key] = dict(files=files, verified_inputs=sorted(pins))
    specs = {}
    for filename, count in COUNTS.items():
        path = ROOT / filename
        assert len(load(path)) == count
        specs[filename] = dict(count=count, sha256=digest(path))
    note = root / "source" / "protocol_draft.md"
    snapshot = root / "freeze.json"
    dump(
        snapshot,
        dict(
            state="parameter_research_paused",
            scope=ID,
            run=record,
            proposal=dict(status="discussion_only", sha256=digest(note)),
            historical_common_end="2026-09-24",
            historical_extended_end="2026-12-21",
            data_versions=[
                "research_data/pit_cn_us_20261216",
                "research_data/offline_20261217/cn/ashare_pit.duckdb",
                "results/cn_timesplit/004",
                "results/cn_timesplit/005",
            ],
            specs=specs,
            centers={k: load(ROOT / "027/grid.json")[k] for k in "ABC"},
            publications=publications,
            seal_algorithm="experiments.base.seal, SHA-256 on file map excluding tmp",
            historical_seals=history,
        ),
    )
    export_dir = Path("/mnt/data") / ID / root.name
    export_dir.parent.mkdir(parents=True, exist_ok=True)
    export_dir.mkdir()
    for src in (note, snapshot):
        with src.open("rb") as f, (export_dir / src.name).open("xb") as out:
            copyfileobj(f, out)
        assert digest(export_dir / src.name) == digest(src)
        print(src.name, digest(src))
    print("Historical runs", len(history), "references", len(record["references"]))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
