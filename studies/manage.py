"""在当前工作树中建立独立研究、冻结参考文件并分配实验编号。"""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from shutil import copyfileobj
import subprocess
from tempfile import TemporaryDirectory


ROOT = Path(__file__).absolute().parents[1]


def identifier(value: str) -> str:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", value) or Path(value).is_reserved():
        raise ValueError(
            f"无效标识 {value!r}，请以小写字母开头，只用小写字母、数字和下划线"
        )
    return value


def local(*parts: str) -> Path:
    """Reject linked parents too, including a linked results/ or reference/."""
    path = ROOT
    for part in parts:
        if part in ("", ".", "..") or Path(part).name != part:
            raise ValueError(f"无效路径片段 {part!r}")
        path /= part
        if path.is_symlink():
            raise ValueError(f"研究路径不能使用符号链接 {path}")
    return path


def digest(path: Path) -> str:
    h = sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def init(study: str) -> Path:
    code = local("studies", study)
    output = local("results", study)
    if code.exists() or output.exists():
        raise FileExistsError(f"研究或结果目录已存在，请换一个标识 {study}")
    code.mkdir()
    output.mkdir(parents=True)
    (output / "reference").mkdir()
    for name in ("strategies", "experiments", "validation", "mining"):
        folder = code / name
        folder.mkdir()
        (folder / ".gitkeep").touch()
    with (code / "README.md").open("x", encoding="utf-8") as readme:
        readme.write(
            f"# {study}\n\n遵守[研究隔离规则](../README.md)。"
            "涉及挖掘时必须先按[固定参数研究流程](../MINING.md)登记、分段运行和封存。\n\n"
            "## 研究问题与范围\n\n## 固定条件与可变因素\n\n"
            "## 数据版本与参考快照\n\n## 验证方法与评价标准\n\n"
            f"## 实验记录\n\n本地结果在 `results/{study}/<编号>/`。\n",
        )
    return code


def snapshot(study: str, version: str, files: list[Path]) -> Path:
    pin = local("studies", study, "references", f"{version}.sha256")
    folder = local("results", study, "reference", version)
    names = {p.name.casefold() for p in files}
    if not files or "source.json" in names or len(names) != len(files):
        raise ValueError("请提供文件名互不重复的参考文件，source.json 为保留名")
    if pin.exists() or folder.exists():
        raise FileExistsError(f"参考版本已存在 {version}，请另起版本")
    for p in files:
        if p.is_symlink() or not p.is_file():
            raise ValueError(f"只接受普通文件 {p}")
    hashes = {p.name: digest(p) for p in files}
    folder.parent.mkdir(parents=True, exist_ok=True)
    pin.parent.mkdir(exist_ok=True)
    # A failed copy should not leave an incomplete version in reference/.
    with TemporaryDirectory(dir=folder.parent.parent) as tmp:
        stage = Path(tmp)
        for p in files:
            dest = stage / p.name
            with p.open("rb") as src, dest.open("xb") as dst:
                copyfileobj(src, dst)
            if digest(dest) != hashes[p.name] or digest(p) != hashes[p.name]:
                raise ValueError(f"复制期间源文件发生变化 {p}")
            dest.chmod(0o400)
        manifest = stage / "source.json"
        with manifest.open("x", encoding="utf-8") as f:
            json.dump(
                {"source": [str(p.resolve()) for p in files], "sha256": hashes},
                f,
                indent=2,
            )
        manifest.chmod(0o400)
        signature = digest(manifest)
        folder.mkdir()
        for entry in list(stage.iterdir()):
            entry.rename(folder / entry.name)
    with pin.open("x", encoding="ascii") as f:
        f.write(signature + "\n")
    return folder


def verify(study: str) -> dict[str, str]:
    """Use local copies only. The source paths in a manifest are provenance."""
    pins = local("studies", study, "references")
    refs = local("results", study, "reference")
    versions = {}
    for pin in sorted(pins.glob("*.sha256")):
        version = identifier(pin.stem)
        parts = ("results", study, "reference", version)
        manifest = local(*parts, "source.json")
        if pin.is_symlink() or not pin.is_file():
            raise ValueError(f"无效的校验文件 {pin}")
        expected_manifest = pin.read_text(encoding="ascii").strip()
        if (
            not manifest.is_file()
            or manifest.stat().st_nlink != 1
            or digest(manifest) != expected_manifest
        ):
            raise ValueError(f"缺少参考清单或清单校验失败，请恢复原版本 {manifest}")
        data = json.loads(manifest.read_bytes())
        files = data["sha256"]
        if not files or {p.name for p in manifest.parent.iterdir()} != set(files) | {
            "source.json"
        }:
            raise ValueError(f"参考文件列表不一致 {manifest.parent}")
        for name, expected in files.items():
            file = local(*parts, name)
            if (
                not file.is_file()
                or file.stat().st_nlink != 1
                or digest(file) != expected
            ):
                raise ValueError(f"参考文件校验失败 {file}")
        for name, expected in data.get("local_input_sha256", {}).items():
            if (
                not name.startswith("research_data/")
                or digest(local(*name.split("/"))) != expected
            ):
                raise ValueError(f"本地数据清单校验失败 {name}")
        versions[version] = expected_manifest
    if refs.exists():
        for folder in refs.iterdir():
            if folder.name not in versions:
                raise ValueError(f"存在未登记或未完成的参考副本 {folder}")
    return versions


def new_run(study: str, *, purpose: str = "general") -> Path:
    versions = verify(study)
    output = local("results", study)
    commit = None
    if (ROOT / ".git").exists():
        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()
    output.mkdir(parents=True, exist_ok=True)
    last = max((int(p.name) for p in output.iterdir() if p.name.isdecimal()), default=0)
    while True:
        last += 1
        run = output / f"{last:03d}"
        try:
            run.mkdir()
            break
        except FileExistsError:
            # Another process reserved the number after we listed the directory.
            continue
    with (run / "run.json").open("x", encoding="utf-8") as f:
        json.dump(
            dict(
                study=study,
                run=run.name,
                purpose=purpose,
                created=datetime.now(timezone.utc).isoformat(),
                git_head=commit,
                references=versions,
            ),
            f,
            indent=2,
        )
    return run


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action, help_text in (
        ("init", "创建新研究"),
        ("snapshot", "复制并锁定一组参考文件"),
        ("verify", "核对本地参考副本"),
        ("new-run", "分配实验目录，参数挖掘须指定 --mining 和 --stage"),
        ("seal", "核验挖掘证据并封存阶段结论"),
    ):
        cmd = commands.add_parser(action, help=help_text)
        cmd.add_argument("study", type=identifier)
        if action == "snapshot":
            cmd.add_argument("version", type=identifier)
            cmd.add_argument("files", nargs="+", type=Path)
        if action == "new-run":
            cmd.add_argument(
                "--mining", type=identifier, help="挖掘轮次，对应 mining/<轮次>.json"
            )
            cmd.add_argument(
                "--stage", choices=["train", "validation", "test", "paper"]
            )
            cmd.add_argument("--previous", help="同轮上一阶段已封存的编号")
            cmd.add_argument("--retry", help="同阶段技术失败的编号")
            cmd.add_argument("--reason", help="技术失败原因，不能用于更换参数")
            cmd.add_argument("--first", help="模拟观察首日 YYYY-MM-DD")
            cmd.add_argument("--until", help="模拟观察末日 YYYY-MM-DD")
        if action == "seal":
            cmd.add_argument("run")
    args = parser.parse_args()
    try:
        if args.action == "init":
            print(init(args.study))
            return
        if not local("studies", args.study, "README.md").is_file():
            raise ValueError(f"未找到研究 {args.study}，新研究请先执行 init")
        if args.action == "snapshot":
            print(snapshot(args.study, args.version, args.files))
        elif args.action == "verify":
            print(f"{args.study} 校验通过，已登记参考版本 {len(verify(args.study))} 个")
        elif args.action == "seal" or args.mining:
            if __package__:
                from . import mining
            else:
                import mining
            print(
                mining.seal(args.study, args.run)
                if args.action == "seal"
                else mining.begin(args)
            )
        else:
            if any(
                value is not None
                for key, value in vars(args).items()
                if key not in ("action", "study")
            ):
                raise ValueError("阶段、重试和前向登记须指定 --mining")
            print(new_run(args.study))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
