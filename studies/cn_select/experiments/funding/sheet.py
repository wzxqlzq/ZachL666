import os
import csv
from pathlib import Path
from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill, Font, Alignment
from openpyxl.utils import get_column_letter

root = Path(os.environ["FUNDING_RUN"])


def read(k):
    with (root / "output" / (k + ".csv")).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


book = Workbook()
book.remove(book.active)
names = dict(R4_long="80日原版", TW4="多周确认", T4="转强主方案", T8="重权重转强")


def sheet(name, caption, headers, rows):
    w = book.create_sheet(name)
    w.sheet_view.showGridLines = False
    w.sheet_view.zoomScale = 85
    w.freeze_panes = "B5"
    cols = headers.split()
    for i, title in enumerate(
        ["沪深300  /  " + name + "    2022.01.04 – 2026.12.16", caption], 1
    ):
        w.merge_cells(start_row=i, end_row=i, start_column=1, end_column=len(cols))
        c = w.cell(i, 1, title)
        c.fill = PatternFill("solid", fgColor="15344D")
        c.font = Font(
            name="Microsoft YaHei", color="FFFFFF", bold=True, size=14 if i == 1 else 11
        )
        c.alignment = Alignment(wrap_text=True, vertical="center", indent=1)
        w.row_dimensions[i].height = 34
    for j, h in enumerate(cols, 1):
        w.column_dimensions[get_column_letter(j)].width = 19
        w.cell(4, j, h)
    for row in rows:
        w.append(row)
    for i, line in enumerate(w.iter_rows(min_row=4), 4):
        w.row_dimensions[i].height = 23
        for c in line:
            c.fill = PatternFill(
                "solid", fgColor="006F69" if i == 4 else "EBF4F6" if i % 2 else "FFFFFF"
            )
            c.font = Font(
                name="Microsoft YaHei",
                size=10,
                bold=i == 4,
                color="FFFFFF" if i == 4 else "15344D",
            )
            c.alignment = Alignment(horizontal="center", vertical="center")
            if isinstance(c.value, float):
                c.number_format = "0.00%;[Red]-0.00%;0.00%"
    w.auto_filter.ref = f"A4:{get_column_letter(len(cols))}{w.max_row}"
    return w


episodes = [q for q in read("episodes") if q["entry"] >= "2022"]
fund = read("funding")
rows = []
groups = []
for r in fund:
    k = r["key"]
    e = [q for q in episodes if q["key"] == k]
    assert len(e) == int(r["distinct"]) and int(r["buys"]) == sum(
        int(r[f]) for f in ["full", "partial", "rejected"]
    )
    rows.append(
        [
            names[k],
            float(r["target_med"]) / 100,
            float(r["usage"]) / 100,
            *[
                int(r[f])
                for f in [
                    "days_95",
                    "buys",
                    "full",
                    "partial",
                    "tiny",
                    "rejected",
                    "distinct",
                ]
            ],
            sum(float(q["prior_usage"]) >= 95 for q in e),
            int(r["single_day_no_fill"]),
            int(r["later"]),
            int(r["missed_closed"]),
        ]
    )
    for group, label in [
        ("actual", "实际成交"),
        ("hypothetical", "首次被拒假设买到"),
        ("late", "其中后续买入"),
        ("missed", "其中全程未买到"),
    ]:
        a = group + "_"
        n = int(r[a + "closed"])
        groups.append(
            [
                names[k],
                label,
                n,
                *[float(r[a + f]) / 100 for f in ["net", "median", "win"]],
                *[int(r[a + str(t)]) / n for t in [30, 50, 100]],
            ]
        )
sheet(
    "买单与现金",
    "连续回测从2017年起。目标按信号收盘价估算，买单仅统计成交或因资金不足被拒的订单。小额成交指买入金额低于前收权益1%。后五列按首次拒单假设持有期去重。",
    "方案 目标仓位中位数 平均收盘仓位 仓位≥95%天数 买单 足额 缩量 小额成交 现金拒单 去重后 前收仓位≥95% 当日无买入 后续买到 到退出仍未买",
    rows,
)
sheet(
    "已结束交易",
    "每次首拒独立假设足额买入，按原海龟退出。同股退出前重复拒单合并。分组用到了事后信息，模拟单笔净收益等权，未考虑占款冲突，不能作为组合增量收益。",
    "方案 样本 笔数 平均净收益 中位净收益 盈利比例 曾涨30% 曾涨50% 曾翻倍",
    groups,
)
sheet(
    "去重拒单明细",
    "假设首次被拒即可成交。同股实际买入只在模拟持有期内匹配。空退出日为尚未结束，净收益为期末估值。最高涨幅按持仓有效收盘价统计。",
    "方案 代码 被拒日 假设退出日 前收仓位 当天其他买入数 后续买入日 后续仓位 假设最高涨幅 假设单笔净收益",
    [
        [
            names[q["key"]],
            q["symbol"],
            q["entry"],
            q["exit"],
            float(q["prior_usage"]) / 100,
            int(q["other_buys"]),
            q["later"],
            float(q["later_weight"]) / 100 if q["later"] else None,
            float(q["peak"]) / 100,
            float(q["net"]) / 100,
        ]
        for q in episodes
    ],
)
out = root / "CSI300_Funding.xlsx"
book.save(out)
v = load_workbook(out)
assert (
    v.worksheets[0]["J5"].value == 136
    and v.worksheets[0]["K5"].value == 127
    and v.worksheets[2].max_row == len(episodes) + 4
)
print("checked", len(episodes), "cash rejection episodes")
