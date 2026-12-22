"""Resume only the file export from the sealed records of the three experiments."""

from hashlib import sha256
from pathlib import Path
import json
import shutil
import sys
from zipfile import ZipFile, ZIP_DEFLATED
from openpyxl import load_workbook
from studies.manage import verify, digest
from studies.cn_cross.experiments.dynamic_confirm import P, Q, PARENT, PIN31, seal
from studies.cn_cross.experiments.replay import CODE, ROOT
from studies.cn_cross.experiments.drawdown import read
from vnpy_research.reporting import write_json

PIN32 = "104128c02b4b20e1334c0b7d61d1d8f50a3eef60c2cacb3b6880c39e0530659a"


def validate(run):
    root = run.resolve()
    assert __debug__ and root.parent == ROOT.resolve() and not run.is_symlink()
    folders = [p.resolve() for p in [P, Q, ROOT / "032"]]
    pins = [PARENT, PIN31, PIN32]
    for f, h in zip(folders, pins, strict=True):
        assert seal(f)[0] == h
        assert json.loads((f / "run.json").read_bytes())["references"] == verify(
            "cn_cross"
        )
    assert json.loads((run / "run.json").read_bytes())["references"] == verify(
        "cn_cross"
    )
    last = folders[-1]
    book = last / "CSI300_dynamic.xlsx"
    wb = load_workbook(book)
    assert len(wb.sheetnames) == 16 and sum(len(ws._charts) for ws in wb) == 2
    assert not any(c.data_type == "e" for ws in wb for row in ws for c in row)
    for file, sheet in [
        (folders[0] / "normal.csv", "主试验"),
        (last / "repeat.csv", "追加复验"),
    ]:
        records = read(file)
        ws = wb[sheet]
        assert ws.max_row == len(records) + 4
        for row, item in zip(
            ws.iter_rows(min_row=5, values_only=True),
            sorted(records, key=lambda x: (-float(x["sharpe"]), x["strategy"]))
            if sheet == "主试验"
            else records,
            strict=True,
        ):
            assert row[0] == item["strategy"]
            begin = 5 if sheet == "主试验" else 2
            for j, field in enumerate(
                ["sharpe", "annual", "drawdown", "post_sharpe", "post_drawdown"], begin
            ):
                assert abs(row[j] - float(item[field])) < 1e-11
    assert wb["核账"].max_row == 268
    wb.close()
    return folders, book


def publish(run):
    folders, book = validate(run)
    root = run.resolve()
    dest = root / "source/experiments"
    dest.mkdir(parents=True)
    for name in ["dynamic_seal.py", "dynamic_report.py"]:
        shutil.copyfile(CODE / "experiments" / name, dest / name)
    write_json(
        root / "parent.json",
        dict(
            runs=dict(
                zip([p.name for p in folders], [PARENT, PIN31, PIN32], strict=True)
            ),
            book=digest(book),
            argv=sys.argv,
        ),
    )
    packed = {
        str(f.relative_to(root.parent)): f
        for d in [*folders, root]
        for f in sorted(d.rglob("*"))
        if f.is_file() and "tmp" not in f.relative_to(d).parts
    }
    assert all(not f.is_symlink() for f in packed.values())
    manifest = root / "SHA256SUMS"
    with manifest.open("x") as fp:
        for name, f in packed.items():
            print(digest(f), name, sep="  ", file=fp)
    export = Path("/mnt/data/cn_cross") / root.name
    export.mkdir(parents=True)
    pack = export / "CSI300_dynamic.zip"
    with ZipFile(pack, "x", ZIP_DEFLATED) as z:
        z.write(manifest, "SHA256SUMS")
        for name, f in packed.items():
            z.write(f, name)
    with ZipFile(pack) as z:
        assert len(z.namelist()) == len(packed) + 1 and z.testzip() is None
        for item in z.read("SHA256SUMS").decode().splitlines():
            h, name = item.split("  ", 1)
            assert sha256(z.read(name)).hexdigest() == h
    for f in (root / "README.md", book):
        with (export / f.name).open("xb") as out:
            out.write(f.read_bytes())
        assert digest(f) == digest(export / f.name)
    print(export, len(packed), digest(pack))


if __name__ == "__main__":
    publish(Path(sys.argv[1]))
