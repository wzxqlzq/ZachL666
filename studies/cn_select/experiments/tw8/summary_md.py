"""Build the numeric sections of the study note from checked ledgers."""

import csv
import os
from pathlib import Path

root = Path(os.environ["CN_RUN"])
out = root / "output"


def records(file):
    with (out / (file + ".csv")).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


rows = records("summary")
codes = {
    "R4_long": "80日原版",
    "T8": "T8",
    "TW4": "TW4",
    "TW8": "TW8",
    "random": "随机中位数",
    "common": "同股同日",
    "new": "TW8新增",
    "lost": "TW8失去",
}


def table(cols, items):
    heads = cols.split()
    fields = [e.split("/") for e in heads]
    parts = [
        "| " + " | ".join(q[1] for q in fields) + " |",
        "| --- |" + " ---: |" * (len(fields) - 1),
    ]
    for item in items:
        cells = []
        for k, _, mode in fields:
            v = item[k]
            if v == "":
                s = "—"
            elif mode == "t":
                s = codes.get(v, v)
            elif mode == "n":
                s = f"{float(v):g}"
            elif mode == "p":
                s = f"{float(v):.2f}%"
            elif mode == "w":
                s = f"{float(v) / 1e4:,.2f}"
            elif mode == "s":
                s = f"{float(v):.3f}"
            cells.append(s)
        line = "| " + " | ".join(cells) + " |"
        parts.append(line)
    return "\n".join(parts)


def portion(f, p):
    return [q for q in rows if q["period"] == p and q["fund"] == f]


def main():
    sections = {}
    for p, name in [("2022+", "post"), ("full", "full")]:
        for f in ["finite", "unlimited"]:
            raw = portion(f, p)
            spec = "key/策略/t closed/平仓/n peak30_pct/曾涨30%/p peak50_pct/曾涨50%/p peak100_pct/曾翻倍/p mean_net_pct/单笔均值/p loss_pct/亏损率/p low_pct/未达10%/p "
            spec += (
                "ret/累计净收益/p sharpe/夏普/s dd/最大回撤/p"
                if f == "finite"
                else "low_loss_pct/未达且亏损/p avg_usage/平均敞口/p"
            )
            sections[name + "_" + f] = table(spec, raw)
        sections[name + "_cash"] = table(
            "key/策略/t low/未达10%/n low_loss/未达且亏损/n fast/未达且快止损/n loss/亏损笔数/n mean_loss_pct/亏损单均值/p losses/总亏损（万元）/w low_loss_share/未达组占亏损额/p pnl/平仓净损益（万元）/w",
            portion("finite", p),
        )
    for f in ("finite", "unlimited"):
        selected = [
            q
            for q in records("pairs")
            if q["period"] == "2022+" and q["fund"] == f and q["ref"] == "R4_long"
        ]
        spec = "group/分组/t closed/平仓/n peak30/曾涨30%/n peak50/曾涨50%/n peak100/曾翻倍/n low/未达10%/n low_loss/未达且亏损/n loss/亏损笔数/n mean_net_pct/单笔均值/p"
        if f == "finite":
            spec += " pnl/净损益（万元）/w"
        sections["pair_" + f] = table(spec, selected)
    focus = []
    for p in ("full", "2022+"):
        for f in ("finite", "unlimited"):
            focus.extend(
                dict(
                    r,
                    caption=("全期" if p == "full" else "2022年以来")
                    + ("·原资金" if f == "finite" else "·无限资金"),
                )
                for r in portion(f, p)
                if r["key"] in ("R4_long", "TW8")
            )
    sections["realized"] = table(
        "caption/区间与资金/t key/策略/t net30/净赚30%笔数/n net50/净赚50%笔数/n net100/净翻倍笔数/n net30_pct/净赚30%/p net50_pct/净赚50%/p net100_pct/净翻倍/p",
        focus,
    )
    sections["stable"] = table(
        "key/策略/t full/全期夏普/s full_rate/全期达标率/p full_min/全期最低/s post/后段夏普/s post_rate/后段达标率/p post_min/后段最低/s",
        records("gates"),
    )
    text = (root / "note.md.in").read_text()
    for k, v in sections.items():
        text = text.replace("[[" + k + "]]", v)
    assert "[[" not in text
    (root / "README.md").write_text(text)


if __name__ == "__main__":
    main()
