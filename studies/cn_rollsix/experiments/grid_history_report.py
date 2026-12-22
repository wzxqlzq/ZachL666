"""Reconcile the 2010-20 replay to cash flows and the earlier overlap. Export offline."""

from argparse import ArgumentParser
from datetime import date
from itertools import product
import json
from math import prod
from pathlib import Path
from shutil import copyfileobj
from statistics import median
from subprocess import run
from zipfile import ZipFile, ZIP_DEFLATED
from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import DataBarRule
from studies.manage import digest
from .atr_report import sheet, CNY, INT, PCT, DEC
from .grid_summary import S, H, CHECKS, verify, read, write

W = {
    "all": "上市次日–2020",
    "new": "上市次日–2016",
    "overlap": "2017–2020",
    "decade": "2011–2020",
}
YEARS = [str(y) for y in range(2010, 2021)]
BOOKS = {"through": ["through"], "touch": ["touch"], "half": ["half_x", "half_t"]}


def folders(a):
    pins = json.loads((a.root / "source" / "grid_history_pins.json").read_text())
    for name, h in pins.items():
        root = a.base / name
        manifest = root / "SHA256SUMS"
        verify(digest(manifest) == h, name)
        for line in manifest.read_text().splitlines():
            key, file = line.split("  ", 1)
            verify(digest(root / file) == key, file)
    return a.base / next(name for name in pins if name != "072"), a.base / "072"


def index(path):
    out = {}
    for r in read(path):
        key = tuple(r[k] for k in ("window", "scenario", "method", "design"))
        verify(key not in out, str(key))
        out[key] = {
            k: (
                v
                if k in ("scenario", "window", "method", "design", "base", "within")
                else float(v)
                if v
                else None
            )
            for k, v in r.items()
        }
    return out


def reconcile(a, src, prior, methods, acc):
    checks = read(src / "checks.csv")
    verify(
        len(checks) == 2106 and max(float(c["error"]) for c in checks) < 1e-4,
        "balances",
    )
    verify(
        all(
            c["released"] and abs(float(c["released"]) - float(c["dividend"])) < 1e-4
            for c in checks
        ),
        "settlement",
    )
    old = index(prior / "comparison.csv")
    matches = []
    for year, h, k in product(YEARS[-4:], H, methods):
        key = (year, "through", h, k)
        t = acc[key]
        b = old[key]
        diff = round(t["end"] - b["end"], 2)
        same = all(
            abs(t[f] - b[f]) < 1e-7
            for f in (
                "end",
                "days",
                "shares",
                "cash",
                "fills",
                "equiv",
                "fees",
                "drawdown",
                "sharpe",
                "dividend",
            )
        )
        verify(same or k not in CHECKS, "previous control")
        matches.append(dict(year=year, method=h, design=k, match=same, diff=diff))
    print(
        "Prior 2017-20", sum(r["match"] for r in matches), "/", len(matches), flush=True
    )
    write(a.root / "check_previous.csv", matches)
    verify(len(acc) == 1989 and len(methods) == 39, "size")
    for key, r in acc.items():
        w, s, h, k = key
        verify(
            abs(
                r["end"]
                - 1e6
                - r["holding"]
                - r["execution"]
                - r["dividend"]
                + r["fees"]
            )
            < 1e-4,
            key,
        )
        verify(round(r["end"] - acc[w, s, h, "drip"]["end"], 2) == r["vs_drip"], key)
        r.update(net_drip=r["vs_drip"], net_base=r["vs_base"])
    return old


def history(src, root, methods, acc):
    continuous = {
        (r["period"], r["method"], r["design"]): r for r in read(src / "continuous.csv")
    }
    rolling = {}
    for (w, s, h, k), r in acc.items():
        if w not in W:
            continue
        books = [read(src / w / k / b / h / "daily.csv.gz") for b in BOOKS[s]]
        daily = {}
        for parts in zip(*books, strict=True):
            day = parts[0]["day"]
            verify(
                all(t["day"] == day and float(t["settled"]) >= -0.001 for t in parts),
                "days",
            )
            daily[day] = round(sum(float(t["nav"]) for t in parts), 2)
        verify(
            len(daily) == r["days"] and abs(list(daily.values())[-1] - r["end"]) < 1e-6,
            (w, s, h, k, "end"),
        )
        years = {d[:4]: v for d, v in daily.items()}
        annual = {}
        before = 1e6
        for y, v in years.items():
            annual[y] = v / before - 1
            if s == "through" and w == "all":
                verify(abs(annual[y] - float(continuous[y, h, k]["total"])) < 1e-9, y)
            before = v
        verify(abs(prod(1 + v for v in annual.values()) - 1 - r["total"]) < 1e-9, k)
        r["annual"] = annual
        if w == "all" and s == "through" and h == "intraday":
            months = {d[:7]: v for d, v in daily.items()}
            m = list(months)
            rolling[k] = {
                m[i]: months[m[i]] / months[m[i - 36]] - 1 for i in range(36, len(m))
            }
    verify(len(rolling["drip"]) == 90, "rolling")
    windows = [
        dict(
            design=k,
            month=m,
            total=v,
            drip=rolling["drip"][m],
            excess=v - rolling["drip"][m],
        )
        for k, data in rolling.items()
        for m, v in data.items()
    ]
    write(root / "rolling.csv", windows)
    stats = {}
    for k in methods:
        rows = [acc[y, "through", "intraday", k]["net_drip"] for y in YEARS[1:]]
        delta = [r["excess"] for r in windows if r["design"] == k]
        stats[k] = dict(
            design=k,
            year_wins=sum(x > 0 for x in rows),
            ties=rows.count(0),
            wins36=sum(x > 1e-10 for x in delta),
            med36=median(delta),
        )
    write(root / "stability.csv", list(stats.values()))
    return stats


def events(src, root):
    actions = read(src / "actions.csv")
    table = []
    for k in ("drip", "divtime", "divgrid", "delay"):
        folder = src / "all" / k / "through" / "intraday"
        books = {r["day"]: r for r in read(folder / "daily.csv.gz")}
        fills = read(folder / "fills.csv.gz")
        days = list(books)
        for e in actions:
            record, ex, pay = (e[f] for f in ("record", "ex", "pay"))
            i = days.index(pay)
            last = days[i + 4]
            pos = int(float(books[record]["shares"]))
            paid = float(books[pay]["paid"])
            verify(
                abs(paid - pos * float(e["amount"])) < 1e-4
                and paid == float(books[ex]["dividend"]),
                "dividend",
            )
            buys = [f for f in fills if pay <= f["day"] <= last]
            n = sum(int(float(f["shares"])) for f in buys)
            verify(n > 0 and n == float(books[last]["shares"]) - pos, "buys")
            cost = (
                float(books[days[i - 1]]["settled"])
                + paid
                - float(books[last]["settled"])
            )
            table.append(
                dict(
                    design=k,
                    **e,
                    record_qty=pos,
                    paid=paid,
                    first=buys[0]["day"],
                    last=buys[-1]["day"],
                    shares=n,
                    cost=cost / n,
                    fills=len(buys),
                )
            )
    write(root / "payouts.csv", table)
    return table


def html(source, path, methods, acc, stats):
    fields = "window scenario method design total exposure shares cash equiv net_drip net_base eq_drip dividend drawdown sharpe fills fees annual".split()
    rows = [{k: r[k] for k in fields} for r in acc.values() if r["window"] in W]
    verify(len(rows) == 702, "display")
    template = (source / "experiments/grid.html").read_text()
    changes = {
        "农业银行 · 阶梯交易比较": "农业银行 2010–2020 · 阶梯交易比较",
        "2017.01.03 — 2026.12.16": "2010.07.16 — 2020.12.31",
        '<option value="pre">2017 – 2022</option><option value="post">2023 年起</option>': '<option value="new">上市次日 – 2016</option><option value="overlap">2017 – 2020</option><option value="decade">2011 – 2020</option>',
        "前后两段分别": "各个区间均",
        "2026 年只到 12 月 16 日。": "胜出统计使用 2011–2020 十个完整年度。分段只回放穿价。",
        "13 次派息": "10 次派息",
        "2,417": "2,541",
        "年初重启胜复投 ": "2011–20 年初重启胜复投 ",
        "function render(){": """function render(){
 el('s').disabled=el('w').value!='all'
 if(el('s').disabled)el('s').value='through'""",
        "<section><h2>怎么看": '<section id="annual"></section><section><h2>怎么看',
        " const peak=": (source / "experiments/grid_history_view.js").read_text()
        + " const peak=",
        "相同条件下，": "本次只比较 2020 年底以前的行情。上市首日留作初始化，四个区间独立建仓，分段只用穿价。2011–13 年的股息在除息日记为应收，实际发放日才可买股。相同条件下，",
        "方法筛选使用": "早期佣金也按所给交割单估算。507 个交易日分时末价和日收盘相差 1–3 分，分时撮合，日线估值。方法筛选使用",
        "__GRID_DATA__": json.dumps(
            dict(methods=methods, rows=rows, annual=stats),
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ),
    }
    for key, value in changes.items():
        verify(key in template, key)
        template = template.replace(key, value)
    with path.open("x") as f:
        f.write(template)
    run(
        ["node", str(source / "validation/grid_history_view.js"), str(path)], check=True
    )


def workbook(path, src, acc, old, methods, stats, events):
    book = Workbook()
    book.remove(book.active)

    def row(k, w="all", s="through", h="intraday"):
        return acc[w, s, h, k]

    def name(k):
        return methods[k]["name"]

    ordered = [
        *CHECKS,
        *sorted(
            (k for k in methods if k not in CHECKS), key=lambda k: -row(k)["total"]
        ),
    ]

    def table(title, hint, columns, data, freeze="B5"):
        return sheet(
            book, title, "农业银行   /   " + title, hint, columns, data, freeze
        )

    note = [
        (
            "时间",
            "2010-07-16 至 2020-12-31，上市首日只初始化，四个停牌日剔除。100 万元起算，2,541 个可交易日。前期指标历史不足时等到凑满才开波段。",
        ),
        (
            "持有和分红",
            "首仓与分红买单按 10 点价格上浮 2% 预留资金，整手下单，余款随红利投入。不复投对照保留现金，现金无利息。期末不清仓，按日线收盘估值。",
        ),
        (
            "重启与持有",
            "区间结果均从现金重启，分段不能相乘。逐年持有表才是保留上年末仓位和资金的实际路径。2010 年只覆盖上市后的部分时间。",
        ),
        (
            "成交",
            "30 分钟决策，5 分钟撮合，T+1。穿价要求比委托价多走一分，按限价或更优开盘成交。各半为两个独立的 50 万账户，分别扣费取整。",
        ),
        (
            "竞价",
            "用盘中净指令次日执行。基础买单按涨停价预留，上浮版按参考价上浮 2% 且不越涨停价预留。实际按开盘价成交。竞价与盘中结果分开。",
        ),
        (
            "费用",
            "佣金采用交割单估算的万 0.84，每单至少 5 元，回用于早年。历史过户费和千一卖出印花税按研究方案计，零额外滑点。未计个人股息税、冲击与排队。",
        ),
        (
            "现金到账",
            "10 次税前现金股息。除息确认权益，实际发放才可买股。2011–13 年有延迟。具体现金和股数见分红流水。",
        ),
        (
            "数据",
            "2010–16 年用分钟原价合成，2017–20 年用上轮原价。507 天分时末价和日收盘差 1–3 分，前者用于撮合，后者估值。",
        ),
        (
            "可比性",
            "视为同一批规则的历史回放。与上轮重叠 2017–20 年。2010–16 年是新增历史，早期与近期的区间长度不同。",
        ),
        (
            "如何看差额",
            "相对全额直接复投比较期末净值。另比较同预算方案，需要留 10% 现金的规则和留钱不交易比较。折算股数将现金按期末价扣买费后折为整手。",
        ),
        (
            "风险",
            "按每日净值计算最大回撤。净夏普用零无风险利率、日收益标准差和每年 252 日。回撤不超过 30% 的主动方法才列夏普排名，空白即对照或超限。",
        ),
        (
            "稳健性",
            "年度重启胜出只取 2011–20 十个完整年。滚动取 2010 年 7 月末起的 90 个 36 个月窗口，沿用全期仓位，窗口相互重叠。",
        ),
    ]
    table(
        "阅读说明",
        "35 种主动方法和 4 个对照  /  固定规则回测  /  金额以元计，收益均含税前股息并扣交易费用。",
        [("项目", 20, None), ("计算口径", 107, None)],
        note,
    )
    T = ("方法", 21, None)
    P = ("累计收益", 15, PCT)
    M = ("最大回撤", 15, PCT)
    J = ("较直接复投", 18, CNY)
    F = ("净夏普", 13, DEC)
    Y = ("期末资产", 18, CNY)
    N = ("折算股数", 15, INT)
    D = ("期间", 20, None)
    A = ("执行", 15, None)
    C = ("盘中条件", 13, None)
    fields = [
        T,
        P,
        Y,
        J,
        ("对同预算", 17, CNY),
        M,
        F,
        ("夏普排名", 13, INT),
        ("平均仓位", 14, PCT),
        ("实持股数", 15, INT),
        N,
        ("折算增股", 14, INT),
        ("费税", 14, CNY),
        ("交易笔数", 13, INT),
        ("单年胜出 / 10", 16, INT),
        ("滚动胜出 / 90", 17, INT),
        ("滚动超额中位", 17, PCT),
    ]

    def primary(k):
        r = row(k)
        return [
            name(k),
            *(
                r[f]
                for f in "total end vs_drip vs_base drawdown sharpe rank exposure shares equiv eq_drip fees fills".split()
            ),
            *(stats[k][f] for f in ("year_wins", "wins36", "med36")),
        ]

    ws = table(
        "全期对比",
        "穿一分盘中成交。前四行是对照，主动方法按累计收益排列。滚动及年度胜出相对直接复投。",
        fields,
        [primary(k) for k in ordered],
    )
    ws.conditional_formatting.add(
        "D5:D43", DataBarRule(start_type="min", end_type="max", color="56B6AD")
    )
    table(
        "区间重启",
        "各区间均为穿一分盘中成交。分段第一天重新建仓，复投对照也重启。",
        [T]
        + [(v, 20, PCT) for v in W.values()]
        + [(v + " 差额", 23, CNY) for v in W.values()]
        + [("四段都领先复投", 19, None)],
        [
            [
                name(k),
                *(row(k, w)[f] for f in ("total", "vs_drip") for w in W),
                "是" if all(row(k, w)["vs_drip"] > 0 for w in W) else "否",
            ]
            for k in ordered
        ],
    )
    table(
        "逐年持有",
        "全期盘中穿价账户一路持有，各年收益按前一年末资产计算。第一年始于 7 月 16 日。",
        [T] + [(y, 13, PCT) for y in YEARS] + [P],
        [[name(k), *row(k)["annual"].values(), row(k)["total"]] for k in ordered],
    )
    paths = {
        (r["design"], r["period"]): r
        for r in read(src / "continuous.csv")
        if r["method"] == "intraday"
    }
    contribution = []
    for k in ordered:
        inc = [
            round(float(paths[k, y]["end"]) - float(paths[k, y]["start_value"]), 2)
            for y in YEARS
        ]
        verify(abs(sum(inc) - row(k)["end"] + 1e6) < 1e-4, "yearly P&L")
        contribution.append([name(k), *inc, sum(inc)])
    table(
        "年度盈亏",
        "每列为连续账户当年赚亏的金额。逐年金额相加等于全期净利润，未假设年初卖出重买。",
        [T] + [(y, 16, CNY) for y in YEARS] + [("合计", 18, CNY)],
        contribution,
    )
    table(
        "逐年重启",
        "各年独立从 100 万元起算，右侧胜负次数不含 2010 年。只统计盘中穿一分成交。",
        [T] + [(y, 13, PCT) for y in YEARS] + [("胜复投", 13, INT), ("持平", 12, INT)],
        [
            [
                name(k),
                *(row(k, y)["total"] for y in YEARS),
                stats[k]["year_wins"],
                stats[k]["ties"],
            ]
            for k in ordered
        ],
    )
    table(
        "成交敏感性",
        "三种盘中方式独立回放，金额差均相对于同执行条件的直接复投。",
        [T]
        + [(v, 16, PCT) for v in S.values()]
        + [(v + " 差额", 17, CNY) for v in S.values()]
        + [(v + " 交易费", 16, CNY) for v in S.values()],
        [
            [
                name(k),
                *(row(k, s=s)[f] for f in ("total", "vs_drip", "fees") for s in S),
            ]
            for k in ordered
        ],
    )
    table(
        "双竞价",
        "穿价信号下，次日开盘执行。两版均以本版直接复投为对照。差额以元计。",
        [
            D,
            T,
            ("基础收益", 15, PCT),
            ("上浮收益", 15, PCT),
            ("基础差额", 17, CNY),
            ("上浮差额", 17, CNY),
            ("基础回撤", 15, PCT),
            ("上浮回撤", 15, PCT),
            ("基础夏普", 15, DEC),
            ("上浮夏普", 15, DEC),
            ("基础排名", 14, INT),
            ("上浮排名", 14, INT),
        ],
        [
            [
                label,
                name(k),
                *(
                    row(k, w, h=h)[f]
                    for f in ("total", "vs_drip", "drawdown", "sharpe", "rank")
                    for h in ("auction", "guard02")
                ),
            ]
            for w, label in W.items()
            for k in ordered
        ],
        "C5",
    )
    table(
        "收益来源",
        "隔夜持仓价差加当日成交至收盘的盈亏，加税前股息，再扣费税，即累计净利润。",
        [
            D,
            T,
            ("隔夜价差", 16, CNY),
            ("日内盈亏", 16, CNY),
            ("累计股息", 16, CNY),
            ("交易费税", 15, CNY),
            ("净利润", 18, CNY),
            ("建仓股数", 14, INT),
            ("红利及余款买股", 18, INT),
            ("波段净买股", 17, INT),
            ("实持股数", 14, INT),
            ("现金", 15, CNY),
        ],
        [
            [
                label,
                name(k),
                r["holding"],
                r["execution"],
                r["dividend"],
                r["fees"],
                r["end"] - 1e6,
                r["core"],
                r["reinvested"],
                r["net_shares"],
                r["shares"],
                r["cash"],
            ]
            for w, label in W.items()
            for k in ordered
            for r in [row(k, w)]
        ],
        "C5",
    )
    table(
        "分红流水",
        "盘中穿价连续账户。买股金额含建仓余款和先前余款。买入均价包含费用。",
        [
            T,
            ("股权登记", 16, None),
            ("除息", 16, None),
            ("到账", 16, None),
            ("每股派息", 14, "0.0000"),
            ("登记持股", 15, INT),
            ("到账金额", 17, CNY),
            ("首次买入", 16, None),
            ("末次买入", 16, None),
            ("合计股数", 14, INT),
            ("买入均价", 14, "0.0000"),
            ("笔数", 11, INT),
        ],
        [
            [
                name(t["design"]),
                *(
                    t[f]
                    for f in "record ex pay amount record_qty paid first last shares cost fills".split()
                ),
            ]
            for t in events
        ],
    )
    table(
        "与上轮比较",
        "穿价盘中成交。展示较短早期区间和上轮区间，不同区间长度不同。年化按自然日，首末日均计入。",
        [D, T, P, ("年化复合", 15, PCT), M, F, J, N],
        [
            [
                label,
                name(k),
                r["total"],
                (1 + r["total"])
                ** (
                    365.25
                    / ((date.fromisoformat(end) - date.fromisoformat(start)).days + 1)
                )
                - 1,
                r["drawdown"],
                r["sharpe"],
                r.get("vs_drip", r["net_drip"]),
                r["equiv"],
            ]
            for data, w, label, start, end in [
                (acc, "all", "上市次日–2020", "2010-07-16", "2020-12-31"),
                (acc, "new", "上市次日–2016", "2010-07-16", "2016-12-30"),
                (old, "all", "2017–2026.12.16", "2017-01-03", "2026-12-16"),
                (old, "pre", "2017–2022", "2017-01-03", "2022-12-30"),
                (old, "post", "2023–2026.12.16", "2023-01-03", "2026-12-16"),
            ]
            for k in ordered
            for r in [data[w, "through", "intraday", k]]
        ],
        "C5",
    )
    table(
        "规则",
        "每一行对应一种预先登记的规则，未搜索参数。",
        [
            T,
            ("类型", 18, None),
            ("规则", 78, None),
            ("同预算对照", 21, None),
            ("标识", 18, None),
        ],
        [
            [
                name(k),
                methods[k]["group"],
                methods[k]["detail"],
                name(methods[k]["base"]),
                k,
            ]
            for k in ordered
        ],
    )
    fields = [
        D,
        C,
        A,
        T,
        P,
        Y,
        M,
        F,
        J,
        ("较同预算", 18, CNY),
        ("实持股数", 15, INT),
        N,
        ("净现金", 16, CNY),
        ("股息", 16, CNY),
        ("费税", 15, CNY),
        ("委托", 12, INT),
        ("成交", 12, INT),
        ("未成", 12, INT),
        ("部分", 12, INT),
        ("缩量", 12, INT),
        ("拦截", 12, INT),
        ("超限价", 12, INT),
        ("排名", 12, INT),
    ]
    table(
        "全部组合",
        "全期、分段、逐年重启，以及各自的独立竞价结果。各半合并两个 50 万账户。",
        fields,
        [
            [
                W.get(w, w),
                S[s],
                H[h],
                name(k),
                *(
                    r[f]
                    for f in "total end drawdown sharpe vs_drip vs_base shares equiv cash dividend fees orders fills unfilled partial reduced blocked rejected rank".split()
                ),
            ]
            for (w, s, h, k), r in acc.items()
        ],
        "E5",
    )
    book.save(path)
    copy = load_workbook(path, read_only=True)
    verify(
        copy.sheetnames == book.sheetnames
        and copy["全部组合"].max_row == 1993
        and copy["全期对比"].cell(6, 3).value == row("drip")["end"],
        "xlsx",
    )
    copy.close()


def deliver(a):
    verify(
        a.root.parent.resolve() == a.base.resolve()
        and a.out == Path("/mnt/data/cn_rollsix") / a.root.name,
        "locations",
    )
    src, prior = folders(a)
    source = a.root / "source"
    methods = {
        r["design"]: dict(r, control=r["base"]) for r in read(src / "methods.csv")
    }
    acc = index(src / "accounts.csv")
    old = reconcile(a, src, prior, methods, acc)
    stats = history(src, a.root, methods, acc)
    paid = events(src, a.root)
    x, h, z = [a.root / ("ABC_2010_2020" + f) for f in (".xlsx", ".html", "_audit.zip")]
    html(source, h, methods, acc, stats)
    workbook(x, src, acc, old, methods, stats, paid)
    print("Verified ledgers 2106, accounts 1989, workbooks and dashboard", flush=True)
    with ZipFile(z, "x", compression=ZIP_DEFLATED, compresslevel=3) as ar:
        for f in sorted(src.rglob("*")):
            rel = f.relative_to(src)
            if f.is_file() and rel.parts[0] not in {
                "tmp",
                "lab",
                "early_30m.csv",
                "early_5m.csv",
            }:
                ar.write(f, Path(src.name) / rel)
        for f in sorted(a.root.glob("*.csv")):
            ar.write(f, "summary/" + f.name)
        for f in ("comparison.csv", "SHA256SUMS"):
            ar.write(prior / f, "072/" + f)
        for name in (
            "grid_history_pins.json",
            "publish_grid_history.sh",
            "experiments/grid_history_report.py",
            "experiments/grid_history_view.js",
            "validation/grid_history_view.js",
        ):
            ar.write(source / name, "publish/" + name)
        ar.writestr(
            "README.txt",
            "农业银行上市初期至 2020 年回放。078 保存逐笔委托、成交、逐日资产及运行代码。早期的 5 和 30 分钟行情不随包分发，校验值见 source/grid_history_inputs.json。072 只列上轮汇总和校验清单，供重叠区间对账。summary 为本次核对和统计。",
        )
    with ZipFile(z) as ar:
        verify(
            ar.testzip() is None
            and sum(f.endswith("/daily.csv.gz") for f in ar.namelist()) == 2106,
            "archive",
        )
        print("Archive entries", len(ar.namelist()), flush=True)
    a.out.mkdir(parents=True, exist_ok=False)
    for f in (x, h, z):
        dest = a.out / f.name
        with dest.open("xb") as out, f.open("rb") as inp:
            copyfileobj(inp, out)
        verify(digest(f) == digest(dest), "copy")
        print(f.name, digest(dest), flush=True)
    with (a.root / "SHA256SUMS").open("x") as out:
        for f in sorted(a.root.rglob("*")):
            if f.is_file() and f.relative_to(a.root).parts[0] not in {
                "export.log",
                "tmp",
                "SHA256SUMS",
            }:
                print(digest(f), str(f.relative_to(a.root)), sep="  ", file=out)


if __name__ == "__main__":
    parser = ArgumentParser()
    for key in ("root", "base", "out"):
        parser.add_argument("--" + key, required=True, type=Path)
    deliver(parser.parse_args())
