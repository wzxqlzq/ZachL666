"""Exercise the study CLI in disposable workspaces, without production data."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from shutil import copyfile, rmtree
import subprocess
import sys

import pytest


@pytest.fixture
def cli(tmp_path):
    script = tmp_path / "studies/manage.py"
    script.parent.mkdir()
    copyfile(Path(__file__).parents[1] / "studies/manage.py", script)

    def call(*args, fail=False):
        result = subprocess.run(
            [sys.executable, str(script), *args],
            cwd=tmp_path,
            text=True,
            capture_output=True,
        )
        if fail:
            assert result.returncode == 2, result
            return result.stderr
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    return call


def test_studies_never_share_output_or_replace_existing_paths(cli, tmp_path):
    code = Path(cli("init", "cn_a"))
    assert all((code / d).is_dir() for d in ("strategies", "experiments", "validation"))
    (code / "README.md").write_text("preserve me")
    cli("init", "cn_a", fail=True)
    assert (code / "README.md").read_text() == "preserve me"
    (tmp_path / "results/legacy").mkdir()
    cli("init", "legacy", fail=True)
    assert not (tmp_path / "studies/legacy").exists()
    cli("new-run", "legacy", fail=True)
    cli("init", "cn_b")
    for study in ("cn_a", "cn_b"):
        run = Path(cli("new-run", study))
        assert run == tmp_path / "results" / study / "001"
        assert json.loads((run / "run.json").read_bytes())["study"] == study


@pytest.mark.parametrize("bad", ["../outside", "a/b", r"a\b", ".", "CN", "/tmp", ""])
def test_reject_unsafe_names(cli, tmp_path, bad):
    cli("init", bad, fail=True)
    assert not (tmp_path / "results").exists()


def test_concurrent_numbers_and_existing_history(cli, tmp_path):
    cli("init", "cn_a")
    old = tmp_path / "results/cn_a/009"
    old.mkdir()
    with ThreadPoolExecutor(max_workers=4) as pool:
        runs = list(pool.map(lambda _: Path(cli("new-run", "cn_a")), range(6)))
    assert {p.name for p in runs} == {f"{i:03d}" for i in range(10, 16)}
    assert all(json.loads((p / "run.json").read_bytes())["run"] == p.name for p in runs)
    assert not list(old.iterdir())


def test_reference_survives_source_change_and_requires_original_copy(cli, tmp_path):
    cli("init", "cn_a")
    source = tmp_path / "universe.csv"
    source.write_text("original")
    ref = Path(cli("snapshot", "cn_a", "pool_v1", source))
    original = ref / source.name
    assert not original.samefile(source)
    source.write_text("new")
    cli("snapshot", "cn_a", "pool_v1", source, fail=True)
    cli("verify", "cn_a")
    assert original.read_text() == "original"
    run = Path(cli("new-run", "cn_a"))
    pin = tmp_path / "studies/cn_a/references/pool_v1.sha256"
    assert json.loads((run / "run.json").read_bytes())["references"] == {
        "pool_v1": pin.read_text().strip()
    }
    original.chmod(0o600)
    original.write_text("changed")
    cli("new-run", "cn_a", fail=True)
    original.write_text("original")
    manifest = ref / "source.json"
    manifest.chmod(0o600)
    manifest.write_text("{}")
    cli("verify", "cn_a", fail=True)
    rmtree(ref)
    cli("new-run", "cn_a", fail=True)
    assert not (run.parent / "002").exists()


def test_links_and_ambiguous_inputs_are_rejected(cli, tmp_path):
    cli("init", "cn_a")
    file = tmp_path / "data.csv"
    file.write_text("a")
    cli("snapshot", "cn_a", "../bad", file, fail=True)
    cli("snapshot", "cn_a", "v1", file, file, fail=True)
    assert not (tmp_path / "results/cn_a/reference/v1").exists()
    outside = tmp_path / "other"
    outside.mkdir()
    try:
        (tmp_path / "results/cn_b").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks not available")
    cli("init", "cn_b", fail=True)
    ref = tmp_path / "results/cn_a/reference"
    ref.rmdir()
    ref.symlink_to(outside, target_is_directory=True)
    cli("snapshot", "cn_a", "v1", file, fail=True)
    cli("new-run", "cn_a", fail=True)
    assert not list(outside.iterdir())


def test_two_snapshots_with_same_version_cannot_mix_files(cli, tmp_path):
    cli("init", "cn_test")
    first, second = tmp_path / "a.csv", tmp_path / "b.csv"
    first.write_text("a")
    second.write_text("b")

    def freeze(paths):
        return subprocess.run(
            [sys.executable, "studies/manage.py", "snapshot", "cn_test", "v1", *paths],
            cwd=tmp_path,
            capture_output=True,
        ).returncode

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(freeze, [[first, second], [second]]))
    assert sorted(statuses) == [0, 2]
    cli("verify", "cn_test")
    ref = tmp_path / "results/cn_test/reference/v1"
    assert (ref / "a.csv").exists() == (statuses[0] == 0)
    assert (ref / "b.csv").read_text() == "b"
    (tmp_path / "studies/cn_test/references/v1.sha256").unlink()
    cli("new-run", "cn_test", fail=True)
