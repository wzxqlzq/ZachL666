"""Export the frozen analysis with daily NAV and source fingerprints."""

from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from shutil import copyfileobj
import sys
from .base import ROOT, ID, read, load, dump, guard, seal, digest
from .sheet import build


def verify_pair(f, g):
    a = read(f / "accounts.csv")
    b = read(g / "accounts.csv")
    assert len(a) == len(b) == 24
    for x, y in zip(a, b, strict=True):
        assert (x["strategy"], x["case"], x["sig"]) == (
            y["strategy"],
            y["case"],
            y["sig"],
        )


def run(root, ref, lock, supp, ev, original, fast, extended, quality):
    guard(root, ref)
    pins = load(ev / "pins.json")
    assert pins[lock.name] == seal(lock) and pins[supp.name] == seal(supp)
    verify_pair(original, fast)
    appendix = load(extended / "pins.json")
    assert appendix[ev.name] == seal(ev)
    pins.update(appendix)
    pins[extended.name] = seal(extended)
    for f in (original, fast, ev):
        pins[f.name] = seal(f)
    assert all(pins[k] == h for k, h in load(quality / "pins.json").items())
    pins[quality.name] = seal(quality)
    for k, v in pins.items():
        assert seal(ROOT / k) == v
    dump(root / "pins.json", pins)
    from .report import report

    note = root / "time_split.md"
    with note.open("x", encoding="utf-8") as out:
        out.write(report(ev, lock, supp, extended, quality))
    excel = root / "time_split.xlsx"
    build(excel, ev, lock, extended, quality)
    from openpyxl import load_workbook

    book = load_workbook(excel)
    assert len(book["夏普散点图"]._charts) == len(book["月末净值"]._charts) == 2
    assert book["月末净值"]["A140"].value == "2019-12"
    assert book["月末净值"]["H111"].value == "2026-09"
    assert (
        abs(book["月末净值"]["M111"].value - 1 - load(ev / "etf.json")["total"]) < 1e-10
    )
    for i, x in enumerate(read(ev / "all.csv"), 4):
        assert book["全量复测"].cell(i, 1).value == x["strategy"]
        assert abs(book["全量复测"].cell(i, 8).value - float(x["test_sharpe"])) < 1e-12
    for i, x in enumerate(read(extended / "extra.csv"), 4):
        assert book["补测明细"].cell(i, 1).value == x["strategy"]
        assert abs(book["补测明细"].cell(i, 8).value - float(x["test_sharpe"])) < 1e-12
    assert book["达标组排名"]["C4"].value == 36 and book["加仓配对"].max_row == 771
    book.close()
    zipfile = root / "audit.zip"
    with ZipFile(zipfile, "x", ZIP_DEFLATED, compresslevel=3) as z:
        for k in list(pins) + [root.name]:
            folder = ROOT / k
            for f in sorted(folder.rglob("*")):
                rel = f.relative_to(folder)
                if (
                    not f.is_file()
                    or "tmp" in rel.parts
                    or f == zipfile
                    or (k == root.name and f.name == "main.log")
                ):
                    continue
                if f.suffix in (
                    ".json",
                    ".npz",
                    ".csv",
                    ".log",
                    ".py",
                    ".sha256",
                    ".md",
                ):
                    z.write(f, f.relative_to(ROOT))
        for src in sorted(ref.glob("*/source.json")):
            z.write(src, src.relative_to(ROOT))
        for f in sorted(ref.rglob("*.py")):
            z.write(f, f.relative_to(ROOT))
    with ZipFile(zipfile) as z:
        assert z.testzip() is None
        assert len(z.namelist()) == len(set(z.namelist()))
    files = [note, excel, zipfile]
    meta = {f.name: dict(bytes=f.stat().st_size, sha256=digest(f)) for f in files}
    save = root / "checksums.json"
    dump(save, meta)
    dest = Path("/mnt/data") / ID / root.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.mkdir()
    for f in [*files, save]:
        with (dest / f.name).open("xb") as out, f.open("rb") as src:
            copyfileobj(src, out)
        assert digest(dest / f.name) == digest(f)
    print(dest, meta)


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
