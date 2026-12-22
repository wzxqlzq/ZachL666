from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from .base import read, load
from .lock import MAIN, THREE


def human(s):
    if not s:
        return "无合格项"
    words = {
        "plain": "不加仓",
        "raw": "加仓沿用原线",
        "both": "加仓抬全仓止损",
        "layer": "仅新增层收紧",
        "lock": "只抬止损",
        "covered": "原线覆盖才加",
        "cost": "加仓抬到成本",
    }
    if s.startswith("atr_"):
        _, size, n, kind = s.split("_", 3)
        note = "足量 · " if kind.startswith("target_") else ""
        return (
            ("10万" if size == "small" else "1000万")
            + " "
            + n
            + "N "
            + note
            + words[kind.removeprefix("target_")]
        )
    if s.startswith("step_"):
        _, pool, code = s.split("_")
        return (
            {"ref": "cap80", "D": "R4", "F": "TW8", "n8": "周八只"}[pool] + " " + code
        )
    return (
        s.replace("CSI_", "沪深300 ")
        .replace("F300_", "自主300 ")
        .replace("old_", "旧 ")
        .replace("_n8", " 周八只")
        .replace("_n12", " 周十二只")
    )


def account(keys, record):
    return [dict(record[k]) for k in keys]


def build(output, evaluation, lock, appendix=None, quality=None):
    w = Workbook()
    w.remove(w.active)
    w.properties.creator = "cn_timesplit"
    w.properties.title = "海龟策略的跨期复测"
    colors = ["153652", "097369", "EEF6F8", "FFFFFF", "FCE7DE", "E4F4EA"]
    fills = [PatternFill("solid", fgColor=c) for c in colors]
    fonts = [
        Font(name="Microsoft YaHei", size=s, bold=b, color=c)
        for s, b, c in [
            (15, True, "FFFFFF"),
            (10, True, "FFFFFF"),
            (10, False, "243C50"),
            (10, True, "9A361C"),
            (10, True, "146759"),
        ]
    ]
    align = [
        Alignment(horizontal=k, vertical="center", wrap_text=True)
        for k in ("left", "center", "right")
    ]

    def sheet(name, title, note, schema, rows, freeze=2):
        ws = w.create_sheet(name)
        ws.sheet_view.showGridLines = False
        ws.sheet_view.zoomScale = 87
        ws.sheet_properties.tabColor = colors[1 if len(w.worksheets) < 6 else 0]
        cols = [c.split(":") for c in schema.split()]
        for i, line in enumerate([title, note], 1):
            ws.merge_cells(start_row=i, end_row=i, start_column=1, end_column=len(cols))
            a = ws.cell(i, 1, "  " + line)
            a.fill = fills[i - 1]
            a.font = fonts[i - 1]
            a.alignment = align[0]
            ws.row_dimensions[i].height = 32
        for j, (_k, label, width, _typ) in enumerate(cols, 1):
            c = ws.cell(3, j, label)
            c.font = fonts[1]
            c.fill = fills[0]
            c.alignment = align[1]
            ws.column_dimensions[get_column_letter(j)].width = float(width)
        ws.row_dimensions[3].height = 32
        for i, row in enumerate(rows, 4):
            ws.row_dimensions[i].height = 29
            for j, (k, _label, _width, typ) in enumerate(cols, 1):
                x = row.get(k)
                if x in (None, ""):
                    continue
                if typ in ("p", "s", "i", "d"):
                    x = float(x)
                if typ == "m":
                    x = {"auction": "竞价基础", "guard02": "上浮 2%", "ETF": "ETF"}[x]
                if typ == "k":
                    x = human(x)
                if typ == "b":
                    x = "是" if x in (True, "True", "1") else "否"
                c = ws.cell(i, j, x)
                bg = 2 + i % 2
                fg = 2
                if typ == "d" and x > 0.3:
                    bg, fg = 4, 3
                if typ == "b":
                    bg, fg = (5, 4) if x == "是" else (4, 3)
                c.fill = fills[bg]
                c.font = fonts[fg]
                c.alignment = align[0 if typ in ("t", "k") else 1]
                c.number_format = {
                    "p": "0.00%",
                    "d": "0.00%",
                    "s": "0.000",
                    "i": "0",
                }.get(typ, "General")
        ws.auto_filter.ref = f"A3:{get_column_letter(len(cols))}{ws.max_row}"
        ws.freeze_panes = f"{get_column_letter(freeze + 1)}4"
        ws.print_title_rows = "1:3"
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0

    family = load(evaluation / "families.json")
    rows = read(evaluation / "all.csv")
    direct = [f"{p}_{k}" for p in ("CSI", "F300") for k in [MAIN + "_n8", *THREE]]
    direct += [
        "atr_" + size + "_2_" + k
        for size in ("main", "small")
        for k in [
            "plain",
            "raw",
            "both",
            "lock",
            "layer",
            "covered",
            "cost",
            "target_raw",
        ]
    ]
    direct += [
        "step_ref_" + k
        for k in ("FST00", "FS", "NT12", "F20T12", "pyramid", "dual", "dual25")
    ]
    direct += ["step_n8_NT12", "step_n8_F20T12"]
    direct += [r["winner"] for r in family if r["winner"] and r["winner"] not in direct]
    order = {"auction": 0, "guard02": 1}
    short = sorted(
        [r for r in rows if r["strategy"] in direct],
        key=lambda r: (direct.index(r["strategy"]), order[r["mode"]]),
    )
    a = "strategy:原始编号:36:t strategy:策略:35:k mode:成交机制:13:m"
    ratio = "train_cagr:训练年化:13:p train_sharpe:训练夏普:13:s train_dd:训练回撤:13:d test_cagr:验证年化:13:p test_sharpe:验证夏普:13:s test_dd:验证回撤:13:d"
    score = (
        ratio
        + " delta_s:夏普变化:13:s train_ok:训练达标:12:b test_ok:验证达标:12:b train_total:训练累计:15:p test_total:验证累计:15:p train_vol:训练波动:14:p test_vol:验证波动:14:p"
    )
    overview = [
        "CSI_" + MAIN + "_n8",
        "step_ref_dual25",
        "step_ref_NT12",
        "step_ref_dual",
        "step_n8_dual25",
        "step_n8_NT12",
        "old_027_B_C18R60",
        "CSI_" + MAIN,
        "F300_" + MAIN,
        "atr_main_2_raw",
        "atr_main_2_both",
        "atr_small_2_raw",
    ]
    front = [r for k in overview for r in short if r["strategy"] == k]
    assert len(front) == 2 * len(overview)
    front.append(
        dict(
            strategy="510500",
            mode="ETF",
            **{"test_" + k: x for k, x in load(evaluation / "etf.json").items()},
        )
    )
    sheet(
        "跨期总览",
        "海龟策略    |    固定参数跨期对比",
        "前两项依次为现行周八只和训练合格后夏普最高的四层阶梯。回撤超过 30% 标橙。ETF 只列验证期。分组筛选与全量记录见后页。",
        a + " " + ratio,
        front,
    )
    sheet(
        "选参结果",
        "01   训练期选定的参数，能否在验证期延续优势？",
        "2010 年初起预热。共同训练 2010-11-08 至 2019-12-31，空仓验证 2020-01-02 至 2026-09-24。夏普取两轨较小值，回撤取较大值。",
        "group:系列:32:t winner:训练选定:36:k count:候选数:10:i passed:训练达标:12:i train_sharpe:训练夏普:12:s test_sharpe:验证夏普:13:s test_dd:验证回撤:13:d baseline:固定对照:33:k baseline_score:对照验证夏普:16:s baseline_dd:对照回撤:13:d both_better:两轨均改善且达标:20:b rank_in_test:验证夏普名次:17:i rank_corr:秩相关:12:s retained:两期均达标:14:i top_median:训练前20%验证中位:23:s all_median:训练达标组验证中位:23:s",
        family,
    )
    sheet(
        "原策略",
        "02   重点策略与原始对照",
        "每组两行，达标要求两套成交机制的最大收盘回撤都不超过 30%。变化为同一策略的验证夏普减训练夏普。",
        a + " " + score,
        short,
    )
    sheet(
        "选定与对照",
        "03   固定参数在验证段相对原策略的表现",
        "夏普差为同机制验证期内选定项减固定对照。区间同时校正本次比较，仅作条件性分析。训练没有合格项的系列见选参结果。",
        "group:系列:30:t winner:训练选定:34:k mode:成交机制:13:m "
        + ratio
        + " baseline:固定对照:36:k base_cagr:对照年化:14:p base_sharpe:对照夏普:13:s base_dd:对照回撤:13:d delta:夏普差:12:s low:同时下界:12:s high:同时上界:12:s",
        read(evaluation / "winners.csv"),
    )
    sheet(
        "全量复测",
        "04   全部策略与参数记录",
        "保留别名，可按原始编号筛选。各系列间有重合。原 305 项历史单仓见 old，阶梯和低点退出见 step。",
        a + " " + score,
        rows,
    )
    sheet(
        "配对区间",
        "05   同期夏普差及 95% 同时区间",
        "60 日循环分块，5,000 次重抽。保护版和竞价版都纳入最大标准化偏差校正。",
        "candidate:候选:39:k baseline:对照:37:k mode:成交方式:14:m delta:夏普差:13:s low:下界:13:s high:上界:13:s",
        read(evaluation / "contrasts.csv"),
    )
    perf = "cagr:年化:13:p sharpe:夏普:13:s dd:最大回撤:13:d total:累计:13:p vol:波动率:13:p"
    sheet(
        "逐年表现",
        "06   验证段日净值按年切分",
        "逐年分段延续持仓。2026 年只至 9 月 24 日。分年收益率请查看累计列。510500 含分红复投，不扣交易成本。",
        a + " year:年份:10:i start:起始:16:t end:截止:16:t " + perf,
        read(evaluation / "years.csv"),
    )
    sheet(
        "变更分界",
        "07   训练延至 2020 年底，验证从 2021 年重新开始",
        "每个系列重新选参，不改变主结果。对照差为同一验证期的夏普差。",
        "group:系列:32:t winner:重新选定:34:k baseline:原对照:33:k mode:机制:12:m delta:对照差:13:s "
        + "cagr:年化:13:p sharpe:夏普:13:s dd:最大回撤:13:d",
        read(evaluation / "boundary.csv"),
    )
    sheet(
        "起止日敏感性",
        "08   额外的起止日期检验",
        "early 从 2010 年首个可用周开始。late 从 2021 年空仓开始。last 仅延长周八只与 ATR 账户至 2026 年 12 月 21 日。",
        a + " stage:分段:11:t start:起始:16:t end:截止:16:t " + perf,
        read(evaluation / "sensitivity.csv"),
    )
    details = []
    for k, s in load(lock / "jobs.json").items():
        p = s.get("policy", s.get("steps", {}))
        if "kind" in s:
            p = dict(
                load(lock / "jobs.json")["CSI_" + MAIN + "_n8"]["policy"],
                risks=[0.005 * s["initial"]],
            )
        details.append(
            dict(
                strategy=k,
                pool=s["pool"],
                w=s.get("w", 55),
                n=s.get("n", 20),
                stop=s.get("initial", s.get("stop", 2)),
                risk="/".join(f"{v:.3%}" for v in p.get("risks", [])),
                cap="/".join(f"{v:.1%}" for v in p.get("caps", [])),
                trail=p.get("trail", 0.12),
                budget=p.get("budget"),
                ceiling=p.get("ceiling"),
                mode=p.get("mode"),
                kind=s.get("kind"),
                step=p.get("step") if len(p.get("caps", [])) > 1 else None,
                layered=p.get("layered"),
                gap=p.get("gap"),
                active=p.get("active"),
            )
        )
    sheet(
        "参数",
        "09   各策略的固定输入",
        "多层用斜杠分隔。ATR 系列保留现行单股及组合上限，首仓每 N 的风险目标为 0.5%。0 上限按历史无该限制处理。",
        "strategy:原始编号:36:t pool:名单:19:t w:突破窗:11:i n:ATR窗:11:i stop:首仓止损N:14:s risk:分层风险:33:t cap:分层资金:29:t trail:移动退出:14:p budget:风险预算:14:p ceiling:市值中枢:13:p mode:市值模式:12:t active:主动缩减:13:b gap:预留:12:p kind:加仓方式:22:t step:间距N:11:s layered:分层:12:b",
        details,
    )
    notes = [
        (
            "研究对象",
            "验证曾在沪深股票中使用的突破策略。早期账户移植到开盘前定量的双机制，完整参数请查核验包。",
        ),
        (
            "时间顺序",
            "两套机制内独立运行，两个时期各自从现金账户起步。验证可使用边界以前的行情作指标预热。",
        ),
        (
            "目标",
            "先限制两轨历史收盘回撤均不超过 30%，再按较低夏普选优。同分优先较低年化更高者，再按最大回撤、编号。",
        ),
        (
            "训练与验证",
            "交易日按 252 折年。夏普采用样本标准差，无风险率为零。每日收盘净值无法反映所有盘中波动。",
        ),
        (
            "名单",
            "CSI 为沪深 300，F300 为自主 300。ref 每周选十只，n8 为八只，n12 为十二只，D 与 F 分别为 R4_long 和 TW8。",
        ),
        (
            "成交",
            "竞价版以涨停价为买入上限，保护版上限再限制为盘前参考价上浮 2% 向下取分。实际取开盘价并单记费用与滑点。",
        ),
        (
            "市值模式",
            "F 固定，V 按 ATR%，T 按趋势效率，B 同时采用两项，W 在两项都满足条件时调高。",
        ),
        (
            "ATR",
            "plain 不加仓，raw 沿用止损，both 整仓抬高，layer 仅新增仓收紧，lock 只抬止损。covered 仅已有保护覆盖成本时加仓，cost 抬至成本。",
        ),
        (
            "阶梯",
            "FS 原始 1% 风险单仓，N 首仓 18% 资金与 0.75% 风险。T00 按 20 日低点退出，T12 为 12% 移动止损，未注明取 10%。",
        ),
        (
            "阶梯",
            "F、L、U 是不同的首仓及新增风险组合，数字 05、10、15、20 对应 0.5、1、1.5、2N。pyramid、dual 和 dual25 为四层。",
        ),
        (
            "证据边界",
            "这些候选最早形成时已看过后段行情。本次检验只度量事后跨期迁移，不能证明样本外盈利能力。",
        ),
        (
            "早期数据",
            "早期成分按周更新，部分除权根据前收参考价近似还原。实际开盘深度和排队在日线中不可见。",
        ),
    ]
    sheet(
        "口径",
        "10   口径和限制",
        "每一行按独立账户理解。策略标签、分组和参数组合存在交叉。",
        "a:类别:25:t b:含义:110:t",
        [dict(a=x, b=y) for x, y in notes],
        1,
    )
    add_chart(w, rows, family)
    sheet(
        "排序迁移",
        "11   训练期夏普较高的组合是否继续领先？",
        "秩相关按两机制较低夏普计算。前后五分之一均按训练夏普排列，不筛回撤。优于现行要求两期达标且验证两种机制的夏普都超过现行周八只。",
        "group:观察范围:28:t count:组合数:12:i passed:训练达标:14:i retained:两期达标:14:i improved:优于现行:15:i corr:秩相关:13:s corr_ok:训练达标组秩相关:20:s top_n:每端样本数:15:i top:前组验证中位:18:s all:全部验证中位:17:s last:后组验证中位:18:s",
        load(evaluation / "pooled.json"),
        1,
    )
    ranks = read(evaluation / "unique.csv")
    accepted = sorted(
        [r for r in ranks if float(r["train_dd"]) <= 0.30],
        key=lambda r: -float(r["train_s"]),
    )
    for i, x in enumerate(accepted):
        x["fit"] = i + 1
        x["rank"] = 1 + sum(
            float(y["test_s"]) > float(x["test_s"]) + 1e-12 for y in accepted
        )
    sheet(
        "达标组排名",
        "12   训练达标的 36 种净值路径",
        "只按训练结果选取这 36 组。回撤取两种成交中较深值。优于现行要求两期达标且验证期的两种夏普各自高于现行周八只。",
        "strategy:编号:35:t fit:训练排名:14:i rank:验证排名:14:i train_s:训练夏普:14:s test_s:验证夏普:14:s train_dd:训练回撤:15:d test_dd:验证回撤:15:d beat_current:优于现行:15:b",
        accepted,
    )
    sheet(
        "逐年剔除",
        "13   排除单个年份后重算验证期夏普之差",
        "从固定账户的验证收益中剔除指定年份，保留其余交易日的原有收益率。2026 年至 9 月 24 日。正值代表候选领先。",
        "candidate:候选:39:k baseline:对照:37:k mode:成交方式:14:m omit_year:剔除年份:15:i delta:夏普差:14:s",
        read(evaluation / "omit_year.csv"),
    )
    if appendix:
        sheet(
            "补测分组",
            "14   追加的历史组合，单独前段选参",
            "split 分别设置首仓和加仓的资金、风险与止损。00 为前 20 日低点，10 为最高价回落 10%。profit 为原文额外情景。",
            "group:系列:26:t winner:训练选定编号:32:t count:候选数:12:i passed:训练达标:13:i retained:两期达标:12:i train_s:训练夏普:13:s train_dd:训练回撤:13:d test_s:验证夏普:13:s test_dd:验证回撤:13:d baseline:固定对照:32:t base_test_s:对照夏普:13:s base_test_dd:对照回撤:13:d better:双轨胜对照且达标:19:b current:双轨胜现行且达标:19:b rho:秩相关:13:s",
            load(appendix / "groups.json"),
        )
        sheet(
            "补测明细",
            "15   追加 548 项及原始参数",
            "首仓非 2N 时先用设定距离定量，加仓仍使用原始 ATR。room 缩小首仓，wide 放宽加仓资格。补测独立于最先锁定的 791 项。",
            "strategy:编号:34:t group:组别:24:t mode:成交机制:14:m "
            + ratio
            + " chosen:训练选定:12:b train_ok:训练达标:12:b test_ok:验证达标:12:b risk:风险:22:t cap:资金:22:t stop:止损N:15:t step:间距N:12:s trail:移动退出:14:p layered:分层:12:b",
            read(appendix / "extra.csv"),
        )
        sheet(
            "加仓配对",
            "16   384 组加仓相对相同首仓的变化",
            "每行均为加仓减去同一选股、退出与相同首仓的单仓。夏普差为正表示改善，回撤差为正表示加深。",
            "strategy:加仓方案:32:t base:相同首仓单开:29:t mode:成交机制:14:m train_gain:训练夏普差:16:s test_gain:验证夏普差:16:s train_dd_delta:训练回撤差:16:p test_dd_delta:验证回撤差:16:p",
            read(appendix / "add_vs_same_entry.csv"),
        )
    if appendix:
        sheet(
            "合并去重",
            "17   1,000 万账户合并去重后与现行策略比较",
            "按两种成交的训练期净值去重，优先保留主表编号。两项夏普差均按验证期内候选减现行周选八只，是否胜出与是否达标分列。",
            "strategy:编号:37:t stage:批次:13:t train_score:训练夏普:14:s train_dd:训练回撤:14:d test_score:验证夏普:14:s test_dd:验证回撤:14:d both_ok:两期均达标:15:b auction_delta:竞价夏普差:15:s guard02_delta:上浮夏普差:15:s beat:两轨胜现行:15:b",
            read(appendix / "combined.csv"),
        )
    if quality:
        sheet(
            "训练逐年",
            "18   训练期逐年表现",
            "训练从 2010 年 11 月 8 日开始，2010 年非完整年度。每年的实际区间收益看累计列，回撤按年内净值计算。",
            a + " year:年份:10:i start:起始:16:t end:截止:16:t " + perf,
            read(quality / "training_years.csv"),
        )
        sheet(
            "训练截止年",
            "19   改变训练截止日会选出什么？",
            "仅对主表 1,000 万元账户按原始标签计数。各次训练均从同一天开始，区间有重叠。固定四层指 step_ref_dual25。",
            "train_end:训练截止:16:t winner:训练选定:33:k names:原始项数:13:i passed:达标项数:13:i leader_s:最高合格夏普:18:s leader_dd:入选者回撤:16:d current_s:现行夏普:14:s current_dd:现行回撤:14:d fixed_s:固定四层夏普:17:s fixed_dd:固定四层回撤:17:d",
            read(quality / "training_ends.csv"),
        )
        plot_nav(w, evaluation, lock)
    with output.open("xb") as f:
        w.save(f)
    check = load_workbook(output, read_only=True)
    assert (
        check["全量复测"].max_row == 1585
        and len(check.worksheets) == 15 + 4 * bool(appendix) + 3 * bool(quality)
        and check["选参结果"].max_row == 28
    )
    check.close()


def add_chart(w, rows, family):
    from openpyxl.chart import ScatterChart, Reference, Series

    ws = w.create_sheet("夏普散点图")
    ws.column_dimensions["D"].width = 56
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 80
    labels = {(s["strategy"], s["mode"]): s for s in rows}
    ws.merge_cells("A1:U1")
    ws["A1"] = (
        "横轴为训练期夏普，纵轴为验证期夏普，均取两套成交中较低者。每点对应一个参数组合。两组都没有通过训练回撤门槛的参数。重叠点可能遮挡。"
    )
    ws["A1"].font = Font(size=13, bold=True, color="153652")
    ws.row_dimensions[1].height = 36
    for i, (prefix, title) in enumerate([("CSI_", "沪深300"), ("F300_", "自主300")]):
        f = next(x for x in family if x["group"] == title + " · 全部177组")
        chart = ScatterChart()
        chart.title = title + " · 177 组配置"
        chart.x_axis.title = "训练夏普"
        chart.y_axis.title = "验证夏普"
        chart.height = 13
        chart.width = 20
        chart.legend = None
        k0 = 1 + 4 * i
        for j, h in enumerate(("配置", "训练夏普", "验证夏普")):
            ws.cell(32, j + k0, title + " " + h).font = Font(bold=True, color="097369")
            ws.column_dimensions[get_column_letter(j + k0)].width = 32 if j == 0 else 19
        keys = sorted({r["strategy"] for r in rows if r["strategy"].startswith(prefix)})
        assert len(keys) == 177
        for j, k in enumerate(keys, 33):
            ws.cell(j, k0, k)
            for offset, period in enumerate(("train", "test"), 1):
                n = min(
                    float(labels[k, mode][period + "_sharpe"])
                    for mode in ("auction", "guard02")
                )
                ws.cell(j, k0 + offset, n).number_format = "0.000"
        for k, color, size in [(None, "097369", 4), (f["winner"], "E76B25", 10)]:
            if k == "":
                continue
            first, last = (33, 209) if k is None else (33 + keys.index(k),) * 2
            x, y = [
                Reference(ws, min_col=k0 + c, min_row=first, max_row=last)
                for c in (1, 2)
            ]
            s = Series(y, x, title=title)
            s.graphicalProperties.line.noFill = True
            s.marker.symbol = "circle"
            s.marker.size = size
            s.marker.graphicalProperties.solidFill = color
            s.marker.graphicalProperties.line.solidFill = color
            chart.series.append(s)
        ws.add_chart(chart, "A3" if not i else "E3")


def plot_nav(w, ev, lock):
    from openpyxl.chart import LineChart, Reference
    from .base import ROOT, REF
    from .lock import CURRENT, CASES
    import numpy as np

    fit = [ROOT / k for k in load(lock / "pins.json")]
    test = [
        ROOT / k
        for k in load(ev / "pins.json")
        if (ROOT / k / "config.json").is_file()
        and "test" in load(ROOT / k / "config.json")["args"]
    ]
    assert len(test) == 1
    benchmark = {r["day"]: float(r["510500"]) for r in read(REF / "live/curves.csv")}
    ws = w.create_sheet("月末净值", 1)
    ws.sheet_view.zoomScale = 80
    ws.sheet_view.showGridLines = False
    ws.merge_cells("A1:M1")
    ws["A1"] = (
        "训练和验证分别从 1 起步。显示月末净值倍数，最后一个月截至 9 月 24 日。回撤和夏普使用每日净值计算。"
    )
    ws["A1"].font = Font(size=13, bold=True, color="153652")
    ws.row_dimensions[1].height = 28
    for j in range(1, 14):
        ws.column_dimensions[get_column_letter(j)].width = 17 if j != 7 else 5
    for ix, folders in enumerate([fit, test]):
        c = 1 + 7 * ix
        values = {}
        days = load(folders[0] / "days.json")
        for folder in folders:
            assert days == load(folder / "days.json")
            alias = load(folder / "alias.json")
            with np.load(folder / "curves.npz") as data:
                for k in (CURRENT, "step_ref_dual25"):
                    if k not in alias:
                        continue
                    for m in CASES:
                        v = data[alias[k] + "__" + m]
                        values[k, m] = v / v[0]
        assert len(values) == 4
        days = [d for d in days if ix or d < "2020"]
        indices = [
            i for i, d in enumerate(days, 1) if i == len(days) or d[:7] != days[i][:7]
        ]
        head = ["月份", "周八只·竞价", "周八只·上浮", "四层·竞价", "四层·上浮"] + (
            ["510500"] if ix else []
        )
        for i, h in enumerate(head):
            ws.cell(29, c + i, h).font = Font(bold=True, color="097369")
        for row, i in enumerate([0, *indices], 30):
            ws.cell(row, c, days[i - 1][:7] if i else "初始")
            for col, x in enumerate(
                [values[k, m] for k in (CURRENT, "step_ref_dual25") for m in CASES],
                c + 1,
            ):
                ws.cell(row, col, float(x[i])).number_format = "0.000"
            if ix:
                ws.cell(
                    row,
                    c + 5,
                    benchmark[days[i - 1]] / benchmark["2019-12-31"] if i else 1.0,
                ).number_format = "0.000"
        chart = LineChart()
        chart.title = "验证期净值" if ix else "训练期净值"
        chart.width = 19
        chart.height = 12.7
        chart.y_axis.scaling.min = 0
        chart.legend.position = "b"
        chart.x_axis.tickLblSkip = 12
        chart.add_data(
            Reference(
                ws, min_col=c + 1, max_col=c + len(head) - 1, min_row=29, max_row=row
            ),
            titles_from_data=True,
        )
        chart.set_categories(Reference(ws, min_col=c, min_row=30, max_row=row))
        for t, series in enumerate(chart.series):
            series.smooth = False
            line = series.graphicalProperties.line
            line.solidFill = ["0B7780", "0B7780", "C55E23", "C55E23", "718297"][t]
            line.width = 20320
            if t in (1, 3):
                line.prstDash = "dash"
        ws.add_chart(chart, "H3" if ix else "A3")
