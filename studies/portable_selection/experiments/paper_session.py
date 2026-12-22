"""One immutable close for each paper session. Never contacts a broker."""

from pathlib import Path
from argparse import ArgumentParser
from datetime import datetime
import csv
from unittest.mock import patch
from .paper_book import (
    setup,
    make_market,
    build_pool,
    observe,
    book,
    stats,
    inputs,
    FEED,
    MODES,
    TZ,
)
from .paper_tickets import rehearsal, permit, preview
from .paper_append import append, public, FIELDS
from .paper_feed import LAUNCH, PINS, require
from .common import guard, read, load, dump, seal, write, CODE
from .paper_stress import KEY
from studies.manage import digest

REHEARSAL = "bbeeea8295569cb961c0c29ab94399f50676f469fada36771e238101b7372627"
ORDERS = "day symbol side signal reason ref lower upper median20 limit submitted children reserved risk atr target".split()


def table(path, fields, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        w = csv.DictWriter(stream, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def revision():
    return {
        str(x.relative_to(CODE)): digest(x)
        for folder in ["experiments", "strategies"]
        for x in sorted((CODE / folder).glob("*.py"))
        if x.stem in ("panel", "common", "cap", "transfer_replay")
        or x.stem.startswith("paper_")
        and x.stem not in ("paper_report", "paper_sheet", "paper_risk", "paper_quotes")
    }


def previous(storage, number):
    require(number.isdecimal() and len(number) >= 3, "expected a run number")
    path = storage / number
    require(
        not path.is_symlink() and path.resolve().parent == storage.resolve(),
        "wrong path",
    )
    lock = load(path / "account.sha256.json")
    require(
        all(digest(path / k) == v for k, v in lock.items()),
        "account or source modified",
    )
    st = load(path / "paper.json")
    require(
        st["strategy"] == KEY
        and st["code"] == revision()
        and st["stage"] == "close"
        and st["number"] == number,
        "incorrect or modified paper book",
    )
    return st, load(path / "feed.json"), digest(path / "account.sha256.json")


def compare_previous(old, new):
    require(old["asof"] < new["asof"], "repeated session")
    for mode in MODES:
        a = old[mode]
        b = new[mode]
        require(
            b["daily"][:-1] == a["daily"]
            and [x for x in b["orders"] if x["day"] < new["asof"]] == a["orders"],
            "previous account changed",
        )


def log_account(root, m, pool, mode, picks):
    first = m.v.days[m.v.ix[LAUNCH] + 1] if m.v.days[-1] > LAUNCH else "9999-12-31"
    b, check = book(m, pool, mode, first, True)
    daily = [x for x in b.daily if x["day"] >= LAUNCH]
    orders = b.orders
    status = stats(b, first)
    held = [
        dict(
            symbol=s,
            shares=b.account.positions[s].shares,
            entry=t.entry,
            mark=b.account.marks[s],
            stop=t.layers[0].stop,
            trail=t.trail,
            exit=b.sells.get(s, ("", "", ""))[-1],
            reduce=s in b.pending,
        )
        for s, t in sorted(b.trades.items())
    ]
    signals = sorted(b.buys)
    prefix = root / mode
    prefix.mkdir()
    write(prefix / "daily.csv", daily)
    table(
        prefix / "orders.csv",
        ORDERS
        + "qty price status amount open commission stamp transfer slippage".split(),
        orders,
    )
    table(
        prefix / "holdings.csv",
        "symbol shares entry mark stop trail exit reduce".split(),
        held,
    )
    day, conditional = preview(m, b, picks)
    table(prefix / "conditional.csv", ORDERS, conditional)
    print(
        mode,
        "NAV",
        round(float(status["nav"]), 2),
        "positions",
        len(held),
        "conditional",
        len(conditional),
        "halt",
        b.halt,
    )
    return dict(
        daily=daily,
        orders=orders,
        status=status,
        signals=signals,
        held=held,
        provisional=day,
        conditional=conditional,
        max_error=check["max_error"],
    )


def note(root, state):
    d = state["asof"]
    lines = [
        f"# 沪深 300 周选八只 · {d} 虚拟盘收盘",
        "",
        "本地日线模拟，不向券商发送订单。首次建账日只观察，次日起接收新收盘信号。",
        "",
    ]
    for mode, title in [
        ("guard02", "主账户 · 参考价上浮 2% 封顶"),
        ("auction", "对照 · 集合竞价基础版"),
    ]:
        x = state[mode]
        status = x["status"]
        last = x["daily"][-1]
        actual = [t for t in x["orders"] if t["day"] == d]
        lines.extend(
            [
                f"## {title}",
                "",
                f"净值 {last['nav']:,.2f} 元，现金 {last['cash']:,.2f} 元，持仓 {status['held']} 只。前瞻累计收益 {status['total']:.2%}，最大收盘回撤 {status['mdd']:.2%}，完整退出 {status['closed']} 笔。",
                "",
            ]
        )
        if status["paused"]:
            lines.append(f"**已于 {status['paused']} 暂停开仓，继续管理在手持仓。**")
        lines.append(
            f"今日虚拟委托 {len(actual)} 笔，下一交易日拟报 {sum(t['submitted'] > 0 for t in x['conditional'])} 笔。"
        )
        for t in actual:
            lines.append(
                f"- {t['symbol']} {t['side']} 申报 {t['submitted']} 股，成交 {t['qty']} 股，成交价 {t['price']:.2f} 元，状态 {t['status']}。"
            )
        for t in x["conditional"]:
            lines.append(
                f"- 暂估 {t['symbol']} {t['side']} {t['submitted']} 股，限价 {t['limit']:.2f} 元，依据 {t['reason']}。"
            )
        lines.append("")
    lines += [
        "## 本周新开仓资格",
        "",
        "|股票|收盘价|此前 55 日最高价|严格突破|",
        "|---|---:|---:|---|",
    ]
    for x in state["watch"]:
        flag = "是" if x["breakout"] else "否"
        close = f"{x['close']:.2f}" if x["close"] > 0 else "停牌"
        lines.append(
            f"|{x['symbol']} {x['name']}|{close}|{x['prior55_high']:.4f}|{flag}|"
        )
    lines.extend(
        [
            "",
            "预单按下一工作日、当期成分、今日收盘参考价及无新增权益事项暂估。实际模拟按下一交易日条件重算，停牌、调样、除权、休市和价格限制可能改变结果。",
            "",
            f"下一交易日北京时间 16 点后，在本项目执行 `bash studies/portable_selection/paper.sh {root.name}`。只沿用成功生成的账户编号。",
        ]
    )
    with (root / "收盘.md").open("x", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")


def process(root, storage, data, args):
    guard(root)
    p = setup(storage, data)
    parent = None
    link = None
    source = "paired"
    if args.previous:
        parent, old, link = previous(storage, args.previous)
        day = args.day or datetime.now(TZ).date().isoformat()
        require(day > parent["asof"] == old["days"][-1], "date must advance")
        if args.verified_csv:
            source = "manual verified " + digest(args.verified_csv)
            rows = read(args.verified_csv)
            vintage = day.replace("-", "")
        else:
            from .paper_public import capture

            capture(root, storage, data, day, parent["asof"])
            raw = root / "public"
            rows, vintage = public(raw, old, day)
            source = "paired " + seal(raw)
        with patch.object(p.rules, "_board", p.pool_board), permit(p, day):
            feed = append(p, old, day, rows, vintage, source)
        write(root / "increment.csv", rows)
    else:
        require(
            args.check and not args.verified_csv and not args.day,
            "provide --previous or use --check",
        )
        require(
            seal(storage / "069") == FEED
            and seal(storage / "067") == PINS["067"]
            and seal(storage / "070") == REHEARSAL,
            "changed release",
        )
        feed = load(storage / "069/feed.json")
    dump(root / "feed.json", feed)
    m = make_market(root, data, p, feed, "2026-01-05")
    pool, picks = build_pool(m, root)
    watch = observe(m, picks, feed["names"])
    write(root / "watch.csv", watch)
    table(
        root / "input_template.csv",
        FIELDS,
        [dict(symbol=s) for s in sorted(feed["names"])],
    )
    state = dict(
        strategy=KEY,
        number=root.name,
        stage="close",
        asof=m.v.days[-1],
        source=source,
        previous=args.previous,
        previous_lock=link,
        code=revision(),
        watch=watch,
        primary="guard02",
        launch=LAUNCH,
    )
    with patch.object(p.rules, "_board", p.pool_board), inputs(root, m, feed):
        if args.check:
            rehearsal(root, m, pool, storage, feed)
            assert not any(x["breakout"] for x in watch)
        for mode in MODES:
            state[mode] = log_account(root, m, pool, mode, picks)
    if parent:
        compare_previous(parent, state)
    note(root, state)
    dump(root / "rules.json", load(storage / "063/spec.json")[KEY])
    dump(root / "paper.json", state)
    lock = {
        str(x.relative_to(root)): digest(x)
        for x in sorted(root.rglob("*"))
        if x.is_file()
        and x.relative_to(root).parts[0]
        in ("feed.json", "paper.json", "watch.csv", "rules.json", "weeks.csv", *MODES)
    }
    dump(root / "account.sha256.json", lock)
    print("dated close", root.name, state["asof"], "next previous", root.name)


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("root", type=Path)
    cli.add_argument("storage", type=Path)
    cli.add_argument("data", type=Path)
    choice = cli.add_mutually_exclusive_group(required=True)
    choice.add_argument("--check", action="store_true")
    choice.add_argument("--previous")
    cli.add_argument("--day")
    cli.add_argument("--verified-csv", type=Path)
    a = cli.parse_args()
    process(a.root, a.storage, a.data, a)
