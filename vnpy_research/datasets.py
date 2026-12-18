"""Offline installation of the frozen daily universe and random control paths."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def digest(path: Path) -> str:
    h = sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_folder(folder: Path, signature: str) -> None:
    manifest = folder / "manifest.json"
    if folder.is_symlink() or not manifest.is_file() or digest(manifest) != signature:
        raise ValueError(f"Missing or changed release: {folder}")
    files = json.loads(manifest.read_bytes())["files"]
    if {p.name for p in folder.iterdir()} != set(files) | {"manifest.json"}:
        raise ValueError(f"Unexpected or missing files: {folder}")
    for p in folder.iterdir():
        if (
            p.is_symlink()
            or not p.is_file()
            or digest(p) != files.get(p.name, signature)
        ):
            raise ValueError(f"Invalid release file: {p}")


def extract(archive: Path, folder: Path) -> None:
    folder.mkdir()
    with ZipFile(archive) as z:
        for item in z.infolist():
            if item.filename == folder.name + "/":
                continue
            prefix, sep, name = item.filename.partition("/")
            if (
                not sep
                or prefix != folder.name
                or not name
                or name in (".", "..")
                or any(c in name for c in ("/", "\\", ":"))
            ):
                raise ValueError(f"Unexpected ZIP entry: {item.filename}")
            with z.open(item) as src, (folder / name).open("xb") as dest:
                copyfileobj(src, dest)


def restore(assets: Path, root: Path, *, install: bool) -> None:
    index = json.loads((assets / "manifest.json").read_bytes())
    if index["schema"] != 1 or not index["packages"]:
        raise ValueError("Unknown dataset format")
    for name, signature in index["sha256"].items():
        path = assets / name
        if (
            not path.resolve().is_relative_to(assets.resolve())
            or digest(path) != signature
        ):
            raise ValueError(f"Invalid dataset asset: {name}")
    pending = {}
    for name, signature in index["packages"].items():
        if not name.isidentifier() or f"releases/{name}.zip" not in index["sha256"]:
            raise ValueError(f"Invalid package: {name}")
        path = root / name
        if not install or path.exists() or path.is_symlink():
            verify_folder(path, signature)
        else:
            pending[name] = signature
    if pending:
        root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=root) as tmp:
            for name, signature in pending.items():
                stage = Path(tmp) / name
                extract(assets / "releases" / f"{name}.zip", stage)
                verify_folder(stage, signature)
            for name in pending:
                (Path(tmp) / name).rename(root / name)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "verify"])
    parser.add_argument("--assets", type=Path, default=Path("datasets"))
    parser.add_argument("--root", type=Path, default=Path("research_data"))
    args = parser.parse_args()
    restore(args.assets, args.root, install=args.action == "init")
    print(f"Verified all research packages in {args.root}")


if __name__ == "__main__":
    main()
