"""Restore a miniature release without network or production input."""

import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from vnpy_research.datasets import digest, restore
from vnpy_research.reporting import write_json


def bundle(assets: Path, extra: str = "") -> None:
    archive = assets / "releases/sample.zip"
    archive.parent.mkdir()
    raw = assets / "sample.csv"
    write_json(raw, {"data": 1})
    manifest = assets / "contents.json"
    write_json(manifest, {"files": {"sample.csv": digest(raw)}})
    with ZipFile(archive, "x") as z:
        z.write(manifest, "sample/manifest.json")
        z.write(raw, "sample/sample.csv")
        if extra:
            z.writestr(extra, "invalid")
    write_json(
        assets / "manifest.json",
        dict(
            schema=1,
            packages=dict(sample=digest(manifest)),
            sha256={"releases/sample.zip": digest(archive)},
        ),
    )


def test_init_and_check_are_repeatable(tmp_path):
    bundle(tmp_path)
    root = tmp_path / "db"
    for install in (True, False, True):
        restore(tmp_path, root, install=install)
    data = root / "sample/sample.csv"
    assert json.loads(data.read_bytes()) == {"data": 1}
    write_json(data, {"changed": True})
    with pytest.raises(ValueError, match="Invalid release"):
        restore(tmp_path, root, install=True)
    assert json.loads(data.read_bytes()) == {"changed": True}


def test_tampered_zip(tmp_path):
    bundle(tmp_path)
    with ZipFile(tmp_path / "releases/sample.zip", "a") as z:
        z.writestr("surprise", "invalid")
    with pytest.raises(ValueError, match="asset"):
        restore(tmp_path, tmp_path / "db", install=True)
    assert not (tmp_path / "db").exists()


@pytest.mark.parametrize("extra", ["sample/../bad", "other/file", "sample/nested/file"])
def test_archive_never_extracts_unknown_paths(tmp_path, extra):
    bundle(tmp_path, extra)
    with pytest.raises(ValueError, match="ZIP"):
        restore(tmp_path, tmp_path / "db", install=True)
    assert not list((tmp_path / "db").iterdir())
