"""Independent funding accounts and fills."""

from pathlib import Path
import sys
from studies.cn_cross.experiments.drawdown import read
from studies.cn_cross.experiments.fill_report import tab, publish


def build(wb, root):
    def rows(t):
        data = read(root / "tables" / f"{t}.csv")
        for r in data:
            if "study" in r:
                r["team"] = {
                    "select": "选股机制 015",
                    "size": "仓位管理 007",
                    "trade": "退出机制 018",
                }[r["study"]]
        return data

    tab(
        wb,
        "三方复核",
        "独立回放与主账核对",
        "不同团队会复核相同模拟账户。按各自策略分别核对，两段成绩分开计数，实际加仓只核对全期。",
        rows("overview"),
        "team/课题/t/22 books/账户数/i records/分期记录/i passed/分期一致/i local/主账加仓/i other/对方加仓/i common/匹配加仓/i",
        "B5",
    )
    tab(
        wb,
        "结果方向",
        "三份名单 × 两种退出   /   相对改善的组合数量",
        "各列为六种组合中符合表头条件的组数。末列为R4_long配移动10%退出，同一历史波动下的试验年化减对照年化，单位为百分点。",
        rows("directions"),
        "period/期间/t trial/试验/t/25 base/对照/t/25 annual/年化升/i sharpe/夏普升/i drawdown/回撤变浅/i effective/有效数升/i equal/等波动年化升/i/18 low60/夏普区间全正/i/18 eqD/主组合等波动差/d/20",
        "D5",
    )
    lead = "team/课题/t/19 portfolio/组合/t/25 alias/对方代号/t/29 plan/主账方案/t/25 "
    tab(
        wb,
        "业绩复算",
        "分段业绩   /   绝对误差",
        "权益按元，回撤按小数，误差按科学计数法显示。权益小于0.0001元、夏普和回撤误差均小于10的负9次方时记1。",
        rows("accounts"),
        lead
        + "period/期间/t start/期初权益差/n/18 end/期末权益差/n/18 sharpe/夏普差/n/18 dd/回撤差/n/18 ok/通过/i",
        "D5",
    )
    for row in wb["业绩复算"].iter_rows(min_row=5, min_col=6, max_col=9):
        for cell in row:
            cell.number_format = "0.000E+00"
    tab(
        wb,
        "成交核对",
        "实际加仓   /   逐笔检查",
        "按日期、股票、层级、股数匹配，重复记录保留次数。单仓账户两侧均应为0。",
        rows("fills"),
        lead
        + "local/主账笔数/i other/对方笔数/i common/一致笔数/i only_local/仅主账/i only_other/仅对方/i",
        "D5",
    )


if __name__ == "__main__":
    publish(Path(sys.argv[1]), "funding_compare", build, 0)
