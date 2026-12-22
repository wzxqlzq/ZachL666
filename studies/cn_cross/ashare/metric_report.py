"""Deliver tabular diagnostics, with cell round-trip and file hash verification."""

from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from io import BytesIO
from hashlib import sha256
import sys
import shutil
import json
from math import isclose
from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill
from studies.manage import verify, digest
from studies.cn_cross.experiments.replay import ROOT, CODE
from studies.cn_cross.experiments.pursuit_check import seal
from studies.cn_cross.experiments.drawdown import read, write
from studies.cn_cross.experiments.report import banner, TEAL, GRAY
from studies.cn_cross.experiments.fill_report import tab
from .paired import KEYS, MECHANISMS
from .multi_compare import HIGH, LOW
from .metric_challenge import SRC, SCENES

PARENTS = {
    "059": "d94557d12984715c6121fc087d00e376fa35514050b08534aab663585d8a6803",
    "060": "b86f0bf006e1cf27225c2d403414af2daec5e207e47a763a2aeea037fba165ae",
    "061": "317c70f41cca3592f89dbc1984bc76467dd8d070eb94ea816e6e0d45781cc9cf",
    "062": "c48973bdd7116a0c5b6fbe52d9beeb999f290690c7d271e73e2a7444e8635119",
    "063": "9ff6807368ff36c9a75440a3c966630d4848fdd01900c8b01e0ace80467b7bdd",
    "064": "dae0e53232626441710897ec39ed251a513aef3f62d009f8d6ea5d6e7636a38f",
    "065": "4102dd97efae74da8998b3fc5d8e0f31e254de4aecd0c97fcb1454960c699eab",
    "066": "a4e4e5a9f49d76be6f3dbb1d31092f7767a54fa4422db5a56ec2bd4b1ff51763",
}
LAST = "065"
NAMES = {"auction": "竞价基础", "guard02": "限价 +2%"}
COND = {
    "normal": "全期",
    "tight": "容量 1% 与双滑点",
    "cash22": "2022 空仓",
    "cash25": "2025 空仓",
}
LABELS = dict(
    sharpe="夏普",
    annual="复合年化",
    sortino="Sortino",
    mar="全期 MAR",
    calmar36="近36月 Calmar",
    omega="Omega",
    ir="信息比率",
    alpha="Jensen α",
    treynor="Treynor",
    up_capture="上涨捕获率",
    roll_p10="滚动夏普 P10",
    roll_median="滚动夏普中位",
    roll_min="最低滚动夏普",
    roll_positive="正收益窗口占比",
    win_rate="胜率",
    payoff="盈亏比",
    pf="利润因子",
    expectancy="单笔期望金额",
    mean_r="平均 R",
    mean_r_ex_top3="扣除前三股平均 R",
    pf_ex_top3="扣除前三股 PF",
    exit_gap_mean="平均净跳空",
    exit_tail_mean="最差5%净跳空均值",
    mean_effective="平均有效持股",
    mdd="最大回撤幅度",
    ulcer="Ulcer 指数",
    downside="下行偏差",
    vol="年化波动",
    cvar95="日 CVaR 95%",
    var95="日 VaR 95%",
    worst_loss="最差单日损失",
    underwater_max="最长水下天数",
    underwater_share="水下日占比",
    trough_to_back="谷底至修复天数",
    peak_to_back="前高至修复天数",
    roll_worst_dd="最差滚动回撤",
    down_capture="下跌捕获率",
    turnover="单边年换手",
    max_top1="单股占净值峰值",
    max_loss_streak="最大连亏笔数",
    top3_share="前三股正贡献占比",
    all_sharpe="全部旧方案夏普",
    frozen="原候选",
)
LABELS.update({"2022_sharpe": "2022起夏普", "2025_sharpe": "2025起夏普"})
BASE = "strategy/候选策略/t/18 mechanism/委托方式/t/15 "
CORE = "annual/复合年化/p sharpe/夏普/n sortino/Sortino/n mdd/最大回撤/p mar/全期MAR/n ulcer/Ulcer/p cvar95/尾部损失/p ir/信息比率/n "
PAIR = "strategy/策略编号/t/23 "
GREEN = "D8F2E9"


def data(n, tag):
    out = read(ROOT / n / (tag + ".csv"))
    for x in out:
        if "case" in x:
            x["mechanism"] = NAMES[x["case"]]
        if "metric" in x:
            x["label"] = LABELS[x["metric"]]
    return out


def put(ws, i, j, color=GREEN):
    ws.cell(i, j).fill = PatternFill("solid", fgColor=color)


def rank_table(root):
    records = data("064", "rank")
    lookup = {(x["case"], x["strategy"], x["metric"]): int(x["rank"]) for x in records}

    def order(col, m):
        return " > ".join(
            " = ".join(k[:3] for k in KEYS if lookup[m, k, col] == place)
            for place in sorted({lookup[m, k, col] for k in KEYS})
        )

    matrix = []
    for c in HIGH + LOW:
        a, g = [order(c, m) for m in MECHANISMS]
        matrix.append(
            dict(
                label=LABELS[c],
                col=c,
                better="高" if c in HIGH else "低",
                a=a,
                g=g,
                swap="一致" if a == g else "换位",
                champ=" / ".join(x.split(" > ")[0] for x in (a, g)),
            )
        )
    write(root / "ranks.csv", matrix)
    return matrix


def details(wb, x):
    tab(
        wb,
        "风险与尾部",
        "波动、损失和回撤",
        "仅列日末净值。下行偏差以 0 为目标且分母含全部日数。最差 121 个交易日的平均损失为日 CVaR，尾部边界列 VaR。",
        x,
        BASE
        + "vol/年化波动/p downside/下行偏差/p omega/Omega/n var95/日VaR95/p cvar95/日CVaR95/p worst_loss/单日最差/p mdd/最深回撤/p ulcer/Ulcer/p underwater_share/水下日占比/p/16",
    )
    tab(
        wb,
        "修复",
        "最大回撤和最长水下期",
        "前高到收复及谷底到收复均按交易日间隔。最长水下统计连续低于过往高点的交易日数，未修复段也计入。",
        x,
        BASE
        + "peak_day/前高日/t/16 trough_day/谷底日/t/16 recovered_day/收复日/t/16 peak_to_back/前高到收复/i/16 trough_to_back/谷底到收复/i/16 underwater_max/最长水下/i/16",
    )
    tab(
        wb,
        "跨期",
        "完整 36 个月窗口与近期夏普",
        "84 个窗口高度重叠，局部回撤含期初净值。最后一个完整窗口为 2023-12 至 2026-11。2022 与 2025 两列保留原持仓。",
        x,
        BASE
        + "annual36/近36月年化/p/16 mdd36/近36月回撤/p/16 calmar36/近36月Calmar/n/18 roll_p10/夏普P10/n roll_median/夏普中位/n roll_min/最小夏普/n roll_positive/正收益占比/p/16 roll_worst_dd/最深窗口回撤/p/17 2022_sharpe/2022起夏普/n/17 2025_sharpe/2025起夏普/n/17",
    )
    tab(
        wb,
        "对标沪深300",
        "相对中证沪深 300 全收益指数 H00300",
        "主动收益用日均差年化。Alpha 为日回归截距乘 252。捕获率按基准涨跌月份分别计算几何月均之比，负的下跌捕获率表示下跌月策略几何均值为正。",
        x,
        BASE
        + "benchmark_cagr/基准年化/p active_return/主动收益/p tracking_error/跟踪误差/p ir/信息比率/n alpha/Jensenα/p beta/Beta/n correlation/相关系数/n treynor/Treynor/p up_capture/上涨捕获/p down_capture/下跌捕获/p up_months/上涨月/i down_months/下跌月/i",
    )
    tab(
        wb,
        "基准敏感性",
        "以全收益与价格指数分别计算",
        "总收益基准 H00300 计入股息。价格基准 000300 仅作敏感性对照，数据均来自中证。",
        x,
        BASE
        + "benchmark_cagr/全收益年化/p/16 price_benchmark_cagr/价格年化/p ir/全收益IR/n price_ir/价格IR/n alpha/全收益α/p price_alpha/价格α/p tracking_error/全收益跟踪误差/p/18 price_tracking_error/价格跟踪误差/p/18",
    )
    tab(
        wb,
        "交易质量",
        "按完整持仓周期计算",
        "从开仓到全部退出算一笔，跨多次减仓按总净损益计。期末持仓单列，不计胜率。盈亏比用平均盈利除以平均亏损绝对值，PF 用总盈利除以总亏损绝对值。",
        x,
        BASE
        + "closed_trades/已平仓/i open_trades/未平仓/i win_rate/胜率/p payoff/盈亏比/n pf/利润因子/n expectancy/期望万元/w avg_win/平均盈利万元/w/17 avg_loss/平均亏损万元/w/17 max_loss_streak/最长连亏/i avg_hold/平均交易日/n/16",
    )
    tab(
        wb,
        "风险倍数",
        "R 分布和持仓期间最大有利及不利变动",
        "1R 为开仓实际成交股数乘以 2N。MFE、MAE 按价格变动，含开仓日高低与公司行动调整，全平日只取开盘。跳空、费用等会使亏损超过 1R。",
        x,
        BASE
        + "mean_r/平均R/n median_r/中位R/n p05_r/R第5分位/n p95_r/R第95分位/n best_r/最高R/n worst_r/最低R/n mean_mfe/平均MFE/p mean_mae/平均MAE/p",
    )
    tab(
        wb,
        "集中度",
        "按已平仓股票净贡献做账面敏感性检查",
        "正贡献占比仅在股票累计盈利为正的子集中计算。扣除前三名为账面扣减，不模拟重新分配资金。",
        x,
        BASE
        + "top1_share/首股正贡献/p/16 top3_share/前三正贡献/p/16 net_ex_top1/扣首股净利万元/w/19 net_ex_top3/扣前三净利万元/w/19 pf_ex_top3/扣前三PF/n mean_r_ex_top3/扣前三平均R/n/17",
    )
    tab(
        wb,
        "持仓",
        "日末市值约束与成交强度",
        "有效持股数按非空仓日的持仓内部权重平方和倒数取均值。单边换手为买卖额相对前收权益之比的年化总和除以 2。",
        x,
        BASE
        + "mean_exposure/平均仓位/p max_exposure/最高仓位/p mean_count/日均持股/n mean_effective/有效持股/n mean_top1/平均首股/p mean_top3/平均前三/p max_top1/单股峰值/p turnover/单边换手倍数/n/17 turnover_both/双边换手倍数/n/17",
    )
    tab(
        wb,
        "退出",
        "初始止损和移动退出的执行质量",
        "按同股、同信号合并分批退出，排除主动减仓。净跳空相对信号收盘，计费用与应收股息。权益冲击相对信号日账户净值。",
        x,
        BASE
        + "exit_signals/信号数/i exit_filled/完成/i exit_pending/期末待退出/i/16 exit_delayed/延期/i exit_gap_mean/平均净跳空/p/16 exit_gap_p05/净跳空P05/p/16 exit_gap_min/最差净跳空/p/16 exit_tail_mean/最差5%平均/p/17 exit_nav_min/最差权益冲击/p/18",
    )


def diagnostics(wb):
    tab(
        wb,
        "大赢家",
        "10R 以上交易的贡献",
        "盈利达到初始名义风险十倍的完整交易，分母为已平仓净利润。与所有正盈利之和口径不同。",
        data("064", "right_tail"),
        BASE
        + "count/已平仓数/i large/至少10R笔数/i/18 fraction/交易占比/p/16 net_share/净利贡献比例/p/18",
    )
    common = data("064", "common")
    for x in common:
        x["slice"] = {
            "shared": "三者共有",
            "multi": "30A 分次卖出",
            "single": "30A 一次卖出",
        }[x["group"]]
    tab(
        wb,
        "同股对照",
        "同日同股开仓且三者均已平仓",
        "按 30A 在持仓期是否分次卖出做事后分组。两组的风险、数量与信号路径不同，不能将差异全部归因于减仓。",
        common,
        BASE + "slice/共有交易分组/t/22 count/笔数/i mean_r/平均R/n net/净利万元/w/16",
    )
    tab(
        wb,
        "配对区间",
        "5,000 次同步循环分块抽样的单项 95% 区间",
        "左侧减右侧。块长 60 个交易日，多个策略及指数共用相同抽样路径。百分率用小数表示。历史筛选影响仍然存在。",
        data("064", "paired"),
        "mechanism/委托方式/t/15 left/左侧候选/t/18 right/右侧候选/t/18 label/比较项/t/23 diff/观测差/n low/下界/n high/上界/n",
    )
    history = data("061", "history")
    for x in history:
        x["type"] = {
            "legacy": "无资金上限单仓",
            "single": "固定风险单仓",
            "layers": "含加仓",
            "low_exit": "低点退出",
            "mixed": "混合账户",
        }[x["route"]]
    tab(
        wb,
        "最初记录",
        "历史 639 个配置 · 旧成交假设",
        "本页沿用旧成交口径。仅用于追溯和预筛，不与新成交业绩混排。是否较低以最初三候选中夏普最低的 1.409096 为界。",
        history,
        "run/来源/t/10 strategy/历史编号/t/27 type/结构/t/19 representative/旧同路径代表/t/26 unique/唯一/i/10 eligible/回撤达标/i lower/夏普较低/i sharpe/旧夏普/n annual/旧年化/p drawdown/旧回撤/p sortino/旧Sortino/n mar/旧MAR/n ulcer/旧Ulcer/p cvar95/旧CVaR/p ir/旧IR/n",
    )
    records = data(LAST, "all_policies")
    tab(
        wb,
        "历史复测",
        "329 个单仓配置 · 两套新委托的较差表现",
        "同参数映射到一笔回放，净值重复再合并。以两版较低收益或较高风险计。同路径代表由逐日净值摘要决定。旧低夏普与新双达标用 1 表示是。",
        records,
        "strategy/历史编号/t/24 account/实际配置/t/23 representative/同路径代表/t/24 old_lower/旧低夏普/i old_sharpe/旧夏普/n ok/双达标/i auction/竞价夏普/n guard/限价夏普/n auction_dd/竞价回撤/p guard_dd/限价回撤/p "
        + CORE
        + "roll_p10/滚动P10/n pf/较低PF/n mean_r/较低R/n",
    )
    tab(
        wb,
        "复测明细",
        "候选之外的完整复测账户 · 含原三候选对照",
        "按同一申报参数去重后单独列两种机制。优先比较同时满足日末回撤幅度不超过 30% 的配置，超限记录同样保留。",
        data(SRC, "retested"),
        PAIR
        + "mechanism/机制/t/15 eligible/达标/i "
        + CORE
        + "calmar36/近36月Calmar/n/17 roll_p10/滚动P10/n roll_min/滚动最低/n pf/利润因子/n mean_r/平均R/n pf_ex_top3/扣前三PF/n mean_r_ex_top3/扣前三平均R/n/16 mean_effective/有效持股/n turnover/换手/n",
    )
    picked = data(LAST, "selected")
    for t in picked:
        t["basis"] = "、".join(LABELS[n] for n in t["reason"].split("|"))
    ws = tab(
        wb,
        "复查名单",
        "按两种机制的较差值筛选 · 未重写原名单",
        "各指标在旧夏普低于三候选且旧、新回撤均达标的不同路径中各选第一，另列全部合格旧方案的最高保底夏普。各列分别取较差值，不组成可交易的净值曲线。",
        picked,
        PAIR
        + "basis/入选复查原因/t/49 old_sharpe/旧夏普/n "
        + CORE
        + "roll_p10/滚动P10/n pf/利润因子/n mean_r/平均R/n",
    )
    for i in range(5, 8):
        for j in range(1, ws.max_column + 1):
            put(ws, i, j)
    challenge = data(LAST, "challenge")
    for t in challenge:
        t["scene"] = COND[t["variant"]]
    tab(
        wb,
        "压力明细",
        "正常、容量与现金重启 · 两种机制分别列示",
        "容量按此前 20 个有效日成交股数中位数 1% 取整，滑点提高至每侧 10 基点。空仓起点为各自年份首日，仅保留预热数据，均以 1,000 万元开始。",
        challenge,
        PAIR
        + "scene/条件/t/23 mechanism/委托/t/15 eligible/达标/i "
        + CORE
        + "partial/部分成交/i pf/利润因子/n mean_r/平均R/n",
    )
    compact = []
    for s in picked:
        k = s["strategy"]
        rows = [x for x in challenge if x["strategy"] == k]
        worst = dict(strategy=k)
        for scene in SCENES:
            part = [x for x in rows if x["variant"] == scene]
            assert len(part) == 2
            worst[scene] = min(float(x["sharpe"]) for x in part)
            worst[scene + "_dd"] = max(float(x["mdd"]) for x in part)
        worst["low"] = min(float(x["sharpe"]) for x in rows)
        worst["high"] = max(float(x["mdd"]) for x in rows)
        compact.append(worst)
    tab(
        wb,
        "压力汇总",
        "复核方案在两种机制中的较低夏普和较深回撤",
        "每个情景先分别评价两条独立路径，再取较弱的一侧。空仓起点同时改变账户规模与持仓状况。",
        compact,
        PAIR
        + "normal/全期夏普/n tight/压力夏普/n cash22/2022空仓/n cash25/2025空仓/n normal_dd/全期回撤/p tight_dd/压力回撤/p cash22_dd/2022回撤/p cash25_dd/2025回撤/p high/最深回撤/p",
    )
    adj = data("066", "adjusted")
    tab(
        wb,
        "筛选校正",
        "所有配置相对原 30A 的净夏普差",
        "同日分块 5,000 次，60 日块。联合区间用两版共 608 个中心化差的最大绝对值，包含未过回撤筛选的配置。联合区间仅针对本轮候选与夏普。",
        adj,
        PAIR
        + "mechanism/机制/t/16 delta/夏普差/n low/单项下限/n high/单项上限/n sim_low/联合下限/n sim_high/联合上限/n adjusted_p/调整后p/n",
    )
    walk = data("066", "walk")
    tab(
        wb,
        "逐年复查",
        "仅按往年信息挑选，观察次年表现",
        "训练从 2017 年开始，每年增加一年。在两版训练回撤均达标时按较弱侧指标选择。次年分段保留各自原持仓，不是可实际切换的账户。2026 截至 12 月 16 日。",
        walk,
        "year/评价年/i label/训练指标/t/18 "
        + PAIR
        + "mechanism/机制/t/16 score/训练得分/n sharpe/次年夏普/n reference/同期30A夏普/n/18 total/当期收益/p drawdown/当期回撤/p",
    )
    return compact


def build(root):
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = "沪深 300｜双机制指标与历史复查"
    original = sorted(
        data("062", "summary"),
        key=lambda x: (MECHANISMS.index(x["case"]), KEYS.index(x["strategy"])),
    )
    ws = tab(
        wb,
        "总览",
        "沪深 300   /   三个冻结候选的指标比较",
        "2017-01-03 至 2026-12-16    ·    初始 1,000 万元    ·    绿色为各自机制内该列最优。回撤、Ulcer 与尾部损失按正数列示，越低越好。",
        original,
        BASE + CORE + "calmar36/近36月Calmar/n/18 pf/利润因子/n mean_r/平均R/n",
    )
    for base in (5, 8):
        for j in range(3, ws.max_column + 1):
            best = (min if j in (6, 8, 9) else max)(
                range(base, base + 3), key=lambda i: ws.cell(i, j).value
            )
            put(ws, best, j)
    for i, line in enumerate(
        [
            "01    六户日末回撤均在 30% 以内。30A 两版夏普最高，Ulcer 最低。22N 在复合年化、近期 Calmar、利润因子和每笔平均 R 上领先。",
            "02    竞价基础版在涨停价预留买款，+2% 版在参考价上浮 2% 与涨停价之间取低。均在开盘前定量，按原始开盘价计账并扣费，开盘涨停拒买、跌停拒卖。",
            "03    「排名」查看排序变化。「配对区间」核对差距。九项指标共 54 个区间均包含零。重叠窗口和同一历史上的多次筛选不能当成独立验证。",
            "04    「复查名单」与「压力汇总」只用于挑选值得继续研究的历史方案。含加仓、混合或低点退出方案保留原表，未经这轮新机制单仓回放。",
            "05    含分红账户以中证沪深 300 全收益指数 H00300 为主基准。金额均为人民币。原始公式、局限和验证日志见同目录报告及归档。",
        ],
        12,
    ):
        banner(ws, i, ws.max_column, line, TEAL if i % 2 == 0 else GRAY, 11, 33)
    matrix = rank_table(root)
    ws = tab(
        wb,
        "排名",
        "同一指标的两种排名",
        "左侧优先。高低方向仅用于该列诊断。胜率、换手和分散度等辅助排序不直接决定是否采用。等号表示并列。",
        matrix,
        "label/评价指标/t/27 better/偏好/t/10 a/竞价基础/t/32 g/限价+2%/t/32 swap/完整排序/t/15 champ/第一名（竞价与限价）/t/30",
    )
    for i, x in enumerate(matrix, 5):
        if x["swap"] == "换位":
            put(ws, i, 5, "FFEACD")
    details(wb, original)
    compact = diagnostics(wb)
    write(root / "worst.csv", compact)
    stream = BytesIO()
    wb.save(stream)
    back = load_workbook(BytesIO(stream.getvalue()))
    assert wb.sheetnames == back.sheetnames
    for sheet in wb:
        other = back[sheet.title]
        assert other.max_row == sheet.max_row
        for r in sheet:
            for cell in r:
                val = other[cell.coordinate].value
                if isinstance(cell.value, (float, int)):
                    assert isclose(val, cell.value, abs_tol=1e-10, rel_tol=1e-12)
                else:
                    assert (val or "") == (cell.value or "")
    print("verified", len(wb.sheetnames), sum(s.max_row for s in wb))
    return stream.getvalue()


def publish(root):
    root = root.resolve()
    assert __debug__ and root.parent == ROOT.resolve() and root.name.isdigit()
    assert (
        verify("cn_cross") == json.loads((root / "run.json").read_bytes())["references"]
    )
    assert (root / "README.md").is_file()
    for key, sig in PARENTS.items():
        assert seal(ROOT / key)[0] == sig
    content = build(root)
    export = Path("/mnt/data/cn_cross") / root.name
    assert not export.exists()
    where = CODE / "ashare"
    shutil.copytree(
        where, root / "source", ignore=shutil.ignore_patterns("__pycache__")
    )
    shutil.copyfile(Path("AGENTS.md"), root / "project_rules.md")
    book = root / "CSI300_metrics.xlsx"
    with book.open("xb") as f:
        f.write(content)
    items = {
        str(f.relative_to(root.parent)): f
        for d in [*(root.parent / name for name in PARENTS), root]
        for f in sorted(d.rglob("*"))
        if f.is_file()
        and "tmp" not in f.relative_to(d).parts
        and f.name not in ("publish.log", "sample.csv", "minute.csv.gz")
    }
    manifest = root / "SHA256SUMS"
    with manifest.open("x") as f:
        for n, x in items.items():
            print(digest(x), n, sep="  ", file=f)
    export.mkdir(parents=True)
    out = export / "CSI300_metrics.zip"
    with ZipFile(out, "x", ZIP_DEFLATED) as z:
        z.write(manifest, manifest.name)
        for n, x in items.items():
            z.write(x, n)
    with ZipFile(out) as z:
        assert z.testzip() is None and len(z.namelist()) == len(items) + 1
        for r in z.read(manifest.name).decode().splitlines():
            h, n = r.split("  ", 1)
            assert sha256(z.read(n)).hexdigest() == h
    for src in (book, root / "README.md", root / "ranks.csv"):
        with (export / src.name).open("xb") as f:
            f.write(src.read_bytes())
        assert digest(export / src.name) == digest(src)
    print(export, len(items), digest(out))


if __name__ == "__main__":
    publish(Path(sys.argv[1]))
