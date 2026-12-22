"""Publish the separate risk sensitivity study. Do not change the original report."""

import json
from pathlib import Path
import sys
import shutil
from zipfile import ZipFile, ZIP_DEFLATED
from hashlib import sha256
from openpyxl import Workbook, load_workbook

from studies.cn_cross.experiments.report import (
    sheet,
    INT,
    TEXT,
    PCT,
    FLOAT,
    LABELS,
    TERMS,
)
from studies.manage import digest, verify
from vnpy_research.random_control import read


def main(run, root):
    assert __debug__ and run.resolve().parent == Path("results/cn_cross").resolve()
    assert json.loads((run / "run.json").read_bytes())["references"] == verify(
        "cn_cross"
    )
    checks = json.loads((run / "checks.json").read_bytes())
    assert checks["identical_files"] == 24 and checks["cn_size_periods"] == 10
    source = run / "source/experiments/report_budgets.py"
    if not source.exists():
        shutil.copyfile(Path(__file__), source)
    assert digest(source) == digest(Path(__file__))
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.creator = "cn_cross"
    wb.properties.title = "仓位敏感性分析"
    rows = read(run / "metrics/budgets.csv")
    assert len(rows) == 40
    matrix = {(int(r["bp"]), r["period"], r["case"]): r for r in rows}
    diffs = read(run / "metrics/contrasts.csv")
    changes = []
    for p in ("post", "all"):
        for bp in (100, 75, 50, 30, 25):
            for x, y in [("D", "C"), ("B", "A"), ("D", "B")]:
                a, b = matrix[bp, p, x], matrix[bp, p, y]
                sh = next(
                    r
                    for r in diffs
                    if int(r["bp"]) == bp
                    and r["period"] == p
                    and r["comparison"] == x + "-" + y
                )
                changes.append(
                    [
                        TERMS[p],
                        bp / 10000,
                        x + "−" + y,
                        *[
                            float(a[k]) - float(b[k])
                            for k in ("annual", "sharpe", "drawdown")
                        ],
                        float(sh["low"]),
                        float(sh["high"]),
                    ]
                )
    for p in ("post", "all"):
        lines = []
        for r in rows:
            if r["period"] == p:
                lines.append(
                    [
                        int(r["bp"]) / 10000,
                        LABELS[r["case"]],
                        *[
                            float(r[k])
                            for k in (
                                "annual",
                                "sharpe",
                                "drawdown",
                                "vol",
                                "usage",
                                "buys",
                                "rejected",
                            )
                        ],
                        r["hits"] + "/" + r["windows"],
                        float(r["rate"]),
                        "是" if r["passes"] == "True" else "否",
                    ]
                )
        sheet(
            wb,
            TERMS[p],
            f"沪深300  /  两套选股 × 两种退出 × 五档单笔风险     {TERMS[p]}",
            "收盘突破前55日高点，按2倍ATR定仓和止损，原交易成本。绿色行是80日相对强度与固定10%退出。综合达标要求全期和2022年起夏普均超过1、各自756日滚动达标率至少80%、全期最大回撤幅度不超过25%。",
            [
                "单笔风险",
                "账户",
                "年化收益",
                "夏普",
                "最大回撤",
                "年化波动",
                "平均仓位",
                "买入笔数",
                "资金拒单",
                "滚动达标",
                "达标率",
                "综合达标",
            ],
            lines,
            [14, 35, 14, 13, 15, 13, 13, 12, 13, 13, 13, 14],
            [PCT, TEXT, PCT, FLOAT, "0.0000%", PCT, PCT, INT, INT, TEXT, PCT, TEXT],
            "C5",
        )
    sheet(
        wb,
        "同档比较",
        "同一风险预算下的改动效果",
        "D−C 与 B−A 分别在80日与 cap80 名单下换成固定10%退出，D−B 为固定10%退出时换到80日名单。回撤差为正代表回撤变浅。左右界为60日配对分块重抽5,000次的夏普差95%分位区间。",
        [
            "期间",
            "单笔风险",
            "比较",
            "年化差",
            "夏普差",
            "回撤差",
            "夏普差下界",
            "夏普差上界",
        ],
        changes,
        [19, 16, 13, 17, 14, 16, 18, 18],
        [TEXT, PCT, TEXT, PCT, FLOAT, PCT, FLOAT, FLOAT],
    )
    output = run / "CSI300_cross_risk.xlsx"
    assert not output.exists()
    wb.save(output)
    check = load_workbook(output)
    assert [ws.max_row for ws in check] == [24, 24, 34]
    for i, r in enumerate(changes, start=5):
        assert abs(check["同档比较"].cell(i, 5).value - r[4]) < 1e-10
    check.close()
    bundle = run / "CSI300_cross_risk.zip"
    files = {}
    for path in [run, run.parent / "reference"]:
        for f in sorted(path.rglob("*")):
            if (
                f.is_file()
                and f.name not in ("bars.npy", "publish.log")
                and f.suffix != ".zip"
                and "tmp" not in f.relative_to(path).parts
            ):
                files["results/cn_cross/" + str(f.relative_to(run.parent))] = f
    hashes = {k: digest(v) for k, v in files.items()}
    with ZipFile(bundle, "x", compression=ZIP_DEFLATED) as z:
        for k, v in files.items():
            z.write(v, k)
        z.writestr("SHA256SUMS", "".join(f"{h}  {k}\n" for k, h in hashes.items()))
    with ZipFile(bundle) as z:
        for k, h in hashes.items():
            assert sha256(z.read(k)).hexdigest() == h
    dest = root / "cn_cross" / run.name
    dest.mkdir(parents=True)
    for f in [output, run / "README.md", bundle]:
        with (dest / f.name).open("xb") as target, f.open("rb") as src:
            shutil.copyfileobj(src, target)
        assert digest(dest / f.name) == digest(f)
    print(dest, len(files), "checksums verified")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
