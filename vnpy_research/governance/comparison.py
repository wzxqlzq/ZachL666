"""Strict like-for-like comparisons. No implicit pairing by file order."""

import csv
from collections import Counter
from html import escape
import json
from pathlib import Path
from os.path import relpath
from urllib.parse import quote
from ..reporting import write_csv

METRICS = (
    "return_pct",
    "max_drawdown_pct",
    "annualized_pct",
    "sharpe",
    "fills",
    "dividends",
    "final_equity",
    "excess_index_pct",
    "excess_equal_weight_pct",
)


def read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def trades(path: Path) -> Counter:
    return Counter(
        (t["symbol"], t["time"], t["side"], int(t["filled"]), float(t["fill_price"]))
        for t in read(path / "orders.csv")
        if t["status"] == "FILLED"
    )


def pair_rows(
    before: Path, after: Path, differences: list[dict] | None = None
) -> list[dict]:
    cfg, other = [
        json.loads((p / "config.json").read_text("utf8")) for p in (before, after)
    ]
    if cfg != other:
        raise ValueError("Backtest settings differ")
    expected = {(m, f"{s}__{t}") for m in cfg["markets"] for s, t in cfg["pairs"]}

    def index(path: Path) -> dict:
        records = read(path / "comparison.csv")
        lookup = {(r["market"], r["combination"]): r for r in records}
        if len(lookup) != len(records) or lookup.keys() != expected:
            raise ValueError(f"Unexpected, missing or duplicate combinations: {path}")
        for (m, _), r in lookup.items():
            r["rank"] = 1 + sum(
                1
                for a in records
                if a["market"] == m and float(a["return_pct"]) > float(r["return_pct"])
            )
        return lookup

    old, new = index(before), index(after)
    result = []
    for market, key in old:
        a, b = old[market, key], new[market, key]
        left, right = trades(before / market / key), trades(after / market / key)
        if left.total() != int(a["fills"]) or right.total() != int(b["fills"]):
            raise ValueError(f"Fill reconciliation failed: {key}")
        if differences is not None:
            for change, orders in (("removed", left - right), ("added", right - left)):
                for symbol, stamp, side, size, price in orders.elements():
                    differences.append(
                        dict(
                            run=cfg["name"],
                            market=market,
                            combination=key,
                            change=change,
                            time=stamp,
                            symbol=symbol,
                            side=side,
                            filled=size,
                            fill_price=price,
                        )
                    )
        row = dict(
            run=cfg["name"],
            start=cfg["start"],
            end=cfg["end"],
            interval=cfg["interval"],
            market=market,
            combination=key,
            rank_before=a["rank"],
            rank_after=b["rank"],
            removed_fills=(left - right).total(),
            added_fills=(right - left).total(),
        )
        for metric in METRICS:
            x = float(a[metric]) if a.get(metric) else None
            y = float(b[metric]) if b.get(metric) else None
            row[metric + "_before"] = x
            row[metric + "_after"] = y
            row[metric + "_delta"] = y - x if x is not None and y is not None else None
        result.append(row)
    return result


def compare(
    pairs: list[tuple[Path, Path]], target: Path, controls: list[Path] | None = None
) -> None:
    if controls is not None and len(controls) != len(pairs):
        raise ValueError("Supply one control per before/after pair")
    control_header = "<th>对照 %</th>" if controls else ""
    explanation = (
        "<p>对照列：用原缓存重新回放，零成交日不进入指标。原收益 → 对照为规则变化；对照 → 新收益还包含行情修复和小时收盘估值的影响。两步按此顺序计算，不代表独立贡献。</p>"
        if controls
        else ""
    )
    all_rows = []
    differences: list[dict] = []
    blocks = []
    for i, (before, after) in enumerate(pairs):
        rows = pair_rows(before, after, differences)
        reports = [(before, "原报告"), (after, "新报告")]
        if controls:
            control = controls[i]
            if (control / "data_release.json").exists():
                raise ValueError("Control must use the original raw cache")
            middle = {
                (r["market"], r["combination"]): r for r in pair_rows(before, control)
            }
            for row in rows:
                mid = middle[row["market"], row["combination"]]["return_pct_after"]
                row["return_pct_control"] = mid
                row["rules_delta_pp"] = mid - row["return_pct_before"]
                row["repair_and_mark_delta_pp"] = row["return_pct_after"] - mid
            reports.insert(1, (control, "对照报告"))
        all_rows.extend(rows)
        first = rows[0]
        caption = escape(
            f"{first['run']} · {first['start']} — {first['end']} · {first['interval']}"
        )
        links = "　".join(
            f'<a href="{quote(relpath(p / "report.html", target))}">{label} ↗</a>'
            for p, label in reports
        )
        blocks.append(
            f"<section><h2>{caption}</h2><p>{links}</p><div><table><thead><tr><th>市场</th><th>选股 × 交易</th><th>原收益 %</th>{control_header}<th>新收益 %</th><th>变化 pp</th><th>最大回撤 %</th><th>排名</th><th>成交数</th><th>移除 / 新增</th></tr></thead><tbody>"
        )
        for r in rows:
            change = r["return_pct_delta"]
            control_cell = (
                f"<td>{r['return_pct_control']:+.3f}</td>" if controls else ""
            )
            color = "up" if change > 0.00005 else "down" if change < -0.00005 else ""
            blocks.append(f"""<tr><td>{escape(r["market"])}</td><td>{escape(r["combination"].replace("__", " × "))}</td>
            <td>{r["return_pct_before"]:+.3f}</td>{control_cell}<td>{r["return_pct_after"]:+.3f}</td><td class="{color}">{change:+.3f}</td>
            <td>{r["max_drawdown_pct_before"]:.2f} → {r["max_drawdown_pct_after"]:.2f}</td><td>{r["rank_before"]} → {r["rank_after"]}</td>
            <td>{r["fills_before"]:.0f} → {r["fills_after"]:.0f}</td><td>{r["removed_fills"]} / {r["added_fills"]}</td></tr>""")
        blocks.append("</tbody></table></div></section>")
    if not all_rows:
        raise ValueError("No runs")
    target.mkdir(parents=True)
    write_csv(target / "comparison.csv", all_rows)
    write_csv(
        target / "fills.csv",
        differences,
        "run market combination change time symbol side filled fill_price".split(),
    )
    changed = sum(abs(r["return_pct_delta"]) > 1e-6 for r in all_rows)
    ranks = sum(r["rank_before"] != r["rank_after"] for r in all_rows)
    dynamic = all(
        (after / "data_release.json").exists()
        and json.loads((after / "data_release.json").read_text("utf8")).get("schema")
        == 2
        for _, after in pairs
    )
    title = "A 股动态复权改造前后" if dynamic else "行情修复前后"
    basis = (
        "新口径：选股、通道、均线、ATR 和止损动态复权，原价成交及估值，税前分红、送转及配股独立记账。旧成交与新成交的股数和价格单位可能不同。"
        if dynamic
        else "变化包含行情修复、零成交日不再进入指标、小时回测以日线收盘估值。"
    )
    report = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>{title} · 策略对比</title>
    <style>body{{background:#f4f7fa;color:#153447;font:15px/1.6 system-ui;margin:4% auto;max-width:1220px;padding:0 16px}}
    section{{background:white;margin:26px 0;padding:16px 24px;border-radius:12px}}a,.up{{color:#007667}}.down{{color:#b64222}}
    div{{overflow:auto}}table{{font-variant-numeric:tabular-nums;border-collapse:collapse;white-space:nowrap;width:100%}}
    th,td{{padding:8px;text-align:right}}th{{color:#526778}}td:nth-child(2),th:nth-child(2){{text-align:left}}
    tr:nth-child(even){{background:#f4f7fa}}td.up,td.down{{font-weight:bold}}</style>
    <h1>{title} · {len(all_rows)} 次配对回测</h1><p>相同股票池、区间、策略与交易参数。累计收益之差按百分点（pp）计算，排名按同市场同区间总收益。<a href="comparison.csv">下载全部指标 CSV</a></p>
    <p>累计收益变化 {changed} 组，排名变化 {ranks} 组。<a href="fills.csv">逐笔成交差异 CSV</a></p>
    <p>{basis}成交按标的、时间、方向、股数和成交价匹配；修改一笔计移除一笔、新增一笔。固定样本回溯有幸存者偏差。</p>
    {explanation}{"".join(blocks)}</html>"""
    (target / "report.html").write_text(report, encoding="utf8")
