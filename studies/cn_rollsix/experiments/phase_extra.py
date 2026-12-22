"""Cross-check the cash and two-account sensitivity tables against daily ledgers."""

import json
from pathlib import Path

from studies.manage import digest, verify
from ..validation.audit import check
from .export import METHODS, read, sheet, PCT, CASH, NUM
from .phase_checks import SPLIT, cuts
from .phase_analysis import CUTS, PERIODS, DATA_HASH
from .report import metrics


def extras(src, signature, stats):
    mf = src / "SHA256SUMS"
    check(
        digest(mf) == signature
        and json.loads((src / "run.json").read_bytes())["references"]
        == verify("cn_rollsix"),
        "extra inputs",
    )
    for line in mf.read_text().splitlines():
        sig, p = line.split("  ", 1)
        check(digest(src / p) == sig, p)
    for name in ("experiments/phase_checks.py", "phase_checks.md"):
        check(
            digest(src / "source" / name) == digest(Path(__file__).parents[1] / name),
            name,
        )
    checks = read(src / "checks.csv")
    check(
        len(checks) == 63
        and all(
            float(x["min_cash"]) >= 0 and float(x["max_nav_error"]) < 1e-4
            for x in checks
        )
        and sum(bool(x["regression"]) for x in checks) == 18,
        "extra audits",
    )
    check(
        len(read(src / "paired.csv")) == 21
        and digest(src / "quality.csv") == DATA_HASH,
        "extras",
    )
    slices = {
        (r["design"], r["method"], r["period"]): r for r in read(src / "slices.csv")
    }
    summaries = {
        (r["window"], r["scenario"], r["method"], r["design"]): r
        for r in read(src / "summary.csv")
    }
    check(len(slices) == len(CUTS) * 3 * 7 and len(summaries) == 63, "complete")
    out = {}
    for h in METHODS:
        for w in PERIODS:
            style = "carry" if w == "all" else "reset"
            row = summaries[w, "reinvest", h, "hold"]
            daily = read(src / w / "hold" / "reinvest" / h / "daily.csv")
            m = metrics([1_000_000] + [float(t["nav"]) for t in daily])
            check(
                abs(m["total"] - float(row["total"])) < 1e-9 and row["sells"] == "0",
                "extra hold",
            )
            if w == "all":
                source = {p: slices["reinvest", h, p] for p in CUTS}
            else:
                source = {w: row | dict(profit=m["end"] - 1_000_000)}
            for p, t in source.items():
                base = stats[style, p, "through", h, "hold"]
                profit = float(t["profit"])
                out["reinvest", style, h, p] = [
                    base["total"],
                    float(t["total"]),
                    profit,
                    profit / (m["end"] - 1_000_000) if w == "all" else None,
                    float(t["drawdown"]),
                    float(t["sharpe"]),
                ]
        for k in SPLIT:
            rows = [
                read(src / "all" / k / s / h / "daily.csv")
                for s in ("half_t", "half_x")
            ]
            days = [
                dict(day=a["day"], nav=float(a["nav"]) + float(b["nav"]))
                for a, b in zip(*rows, strict=True)
            ]
            for r in cuts(days):
                p = r["period"]
                check(
                    all(
                        abs(float(slices[k, h, p][x]) - r[x]) < 1e-6
                        for x in ("total", "drawdown", "profit", "sharpe")
                    ),
                    "extra split",
                )
                out[k, "carry", h, p] = [
                    stats["carry", p, s, h, k]["total"] for s in ("through", "touch")
                ] + [r["total"], r["drawdown"], r["sharpe"]]
    return out, summaries


def additional_sheets(wb, data, summaries, panel, titles, styles):
    a = []
    b = []
    for (k, style, h, p), vals in data.items():
        if k == "reinvest":
            x, y, profit, weight, dd, sharpe = vals
            a.append(
                [
                    styles[style],
                    panel.get(p, p),
                    METHODS[h],
                    x,
                    y,
                    y - x,
                    profit,
                    weight,
                    dd,
                    sharpe,
                ]
            )
        else:
            x, y, total, dd, sharpe = vals
            b.append([titles[k], panel.get(p, p), METHODS[h], x, y, total, dd, sharpe])
    sheet(
        wb,
        "分红再买对照",
        [
            "口径",
            "区间",
            "执行",
            "分红留存",
            "分红再买",
            "增减",
            "再买净赚",
            "占全期利润",
            "再买回撤",
            "再买夏普",
        ],
        [16, 19, 18, 16, 16, 16, 18, 16, 16, 16],
        a,
        {4: PCT, 5: PCT, 6: PCT, 7: CASH, 8: PCT, 9: PCT, 10: NUM},
    )
    sheet(
        wb,
        "各半分账",
        [
            "连续账户",
            "区间",
            "执行",
            "全部穿价",
            "全部触价",
            "各半净收益",
            "各半回撤",
            "各半夏普",
        ],
        [26, 19, 18, 16, 16, 16, 16, 16],
        b,
        {4: PCT, 5: PCT, 6: PCT, 7: PCT, 8: NUM},
    )
    a = []
    for (w, s, h, k), r in summaries.items():
        a.append(
            [
                panel[w],
                {"reinvest": "分红再买", "half_t": "50 万触价", "half_x": "50 万穿价"}[
                    s
                ],
                titles[k],
                METHODS[h],
                int(r["capital"]),
                float(r["total"]),
                float(r["drawdown"]),
                float(r["sharpe"]),
                float(r["dividend"]),
                float(r["fees"]),
                int(r["buys"]),
                int(r["unfilled"]),
                int(r["partial"]),
                int(r["cash_reduced"]),
                int(r["rank"]) if r["rank"] else None,
            ]
        )
    sheet(
        wb,
        "补充执行核验",
        [
            "区间",
            "口径",
            "方案",
            "成交",
            "本金",
            "收益",
            "回撤",
            "净夏普",
            "分红",
            "费用",
            "买入",
            "未成交",
            "部分成交",
            "资金缩量",
            "排名",
        ],
        [19, 17, 26, 17] + [15] * 11,
        a,
        {5: CASH, 6: PCT, 7: PCT, 8: NUM, 9: CASH, 10: CASH},
    )
