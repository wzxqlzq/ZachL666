"""Freeze 024 account outputs for the independent workbook publication stage."""

import json
import sys
import shutil
from pathlib import Path
from hashlib import sha256
from studies.manage import digest, verify
from studies.cn_cross.experiments.replay import ROOT, CODE

PIN = "d7e91fa1273bc67f1b08cd88061ca8eb408525e858733dfdf05fe17a1daf41f2"


def manifest(path):
    items = {
        str(p.relative_to(path)): digest(p)
        for p in sorted(path.rglob("*"))
        if p.is_file()
        and not p.is_symlink()
        and "tmp" not in p.relative_to(path).parts
        and p.name != "bars.npy"
    }
    sig = sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()
    return sig, items


def prepare(root):
    assert (
        __debug__ and root.resolve().parent == ROOT.resolve() and not root.is_symlink()
    )
    src = ROOT / "024"
    assert (
        verify("cn_cross")
        == json.loads((root / "run.json").read_bytes())["references"]
        == json.loads((src / "run.json").read_bytes())["references"]
    )
    sig, items = manifest(src)
    assert sig == PIN
    with (root / "input024.json").open("x") as f:
        json.dump(dict(sha256=sig, files=items), f, indent=2)
    for name, h in items.items():
        dest = root / name
        if name in (
            "README.md",
            "run.json",
            "atr-comparison.html",
            "source/experiments/split_report.py",
        ):
            dest = root / "original024" / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        with (src / name).open("rb") as x, dest.open("xb") as y:
            shutil.copyfileobj(x, y)
        assert digest(dest) == h
    for name in ("split_report.py", "split_seal.py"):
        shutil.copyfile(CODE / "experiments" / name, root / "source/experiments" / name)
    with (root / "README.md").open("x", encoding="utf-8") as f:
        f.write((src / "README.md").read_text(encoding="utf-8"))
        f.write("""
## 归档版本

024完成全部账户和统计，首次工作簿导出因分组栏与旧模板的分类字段同名中止。025仅修正工作簿栏名，按 experiments.split_seal 对024文件树固定摘要并逐文件核对，未重跑交易或改动成绩。input024.json记录来源摘要，original024保留原编号记录、报告、交互数据及修正前模板。用修正后源码从新编号复现完整实验时，可直接按上列命令发布。报告所列价差风险以名义入场止损距离衡量。
""")
    print(sig, len(items))


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
