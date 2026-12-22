"""Show matched primary books separately from single-team extensions."""

from pathlib import Path
import sys
from studies.cn_cross.experiments.drawdown import read
from studies.cn_cross.experiments.fill_report import tab, publish


def build(wb, root):
    def get(t):
        return read(root / "tables" / (t + ".csv"))

    tab(
        wb,
        "复核总览",
        "每层风险与资金双限   /   三项独立核验",
        "各团队重叠的账户可重复用于核验。业绩按全期及2022年起分别比较。成交仅按全期核对日期、股票、股数与层级。",
        get("overview"),
        "team/研究组/t/18 books/核对账户/i records/分期记录/i passed/一致记录/i master/主账加仓/i branch/研究组加仓/i/16 matched/匹配加仓/i",
        "B5",
    )
    lead = "team/研究组/t/18 portfolio/组合/t/25 plan/方案/t/30 alias/原代号/t/20 "
    tab(
        wb,
        "扩展试验",
        "独立研究的扩展   /   行业、相关性过滤与分层止损",
        "各扩展与同组每层风险0.5%、资金5%的双限基线作差。无差值的基线也列出。差值中正的回撤差表示变浅。三个组仅对重合基线作独立交叉核验。",
        [x for x in get("extended") if x["team"] != "仓位管理"],
        lead
        + "period/期间/t annual/年化/p sharpe/夏普/n drawdown/回撤/p diffannual/年化差百分点/d/17 diffsharpe/夏普差/n diffdrawdown/回撤差百分点/d/17",
        "D5",
    )
    ws = tab(
        wb,
        "分期业绩",
        "独立回放   /   各字段绝对误差",
        "权益以元计，收益率及最大回撤采用小数。期初和期末权益误差均低于0.0001元，年化、夏普和回撤误差各低于10的负9次方记为1。",
        get("performance"),
        lead
        + "period/期间/t opening/期初权益/n/17 end/期末权益/n/17 annual/年化/n/17 sharpe/夏普/n/17 drawdown/回撤/n/17 ok/通过/i",
        "D5",
    )
    for row in ws.iter_rows(min_row=5, min_col=6, max_col=10):
        for cell in row:
            cell.number_format = "0.000E+00"
    tab(
        wb,
        "逐笔成交",
        "加仓流水   /   同股同日同层同股数",
        "每条记录保留原成交次数，统计两侧一致与不一致的买入。不同退出或选股分支不在重合核对内。",
        get("fills"),
        lead
        + "master/主账笔数/i branch/研究组笔数/i matched/一致笔数/i left/仅主账/i right/仅研究组/i",
        "D5",
    )


if __name__ == "__main__":
    publish(Path(sys.argv[1]), "dual_compare", build, 0)
