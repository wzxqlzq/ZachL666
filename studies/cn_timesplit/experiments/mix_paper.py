"""Isolated, one close at a time. No broker connection, no retrospective fills."""

import sys
import gzip
import json
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from io import BytesIO
from datetime import date, time, datetime
from types import SimpleNamespace
from zipfile import ZipFile
from hashlib import sha256

import numpy as np
from python_calamine import CalamineWorkbook
from vnpy_research.data.actions import load_actions
from studies import mining
from .base import ID, ROOT, REF, dump, read, load, write, digest, as_scalar, mount
from .mix_quotes import code, TZ, capture
from .fixed_mix import sleeve
from .market import possible_breakout
from .fixed_setup import DATA

PAPER = "053"
START = "2026-12-23"
DATASET = Path(DATA)
CASH = 10000000


def current(root, old, quotes, day, p):
    start = old["days"][-1]
    daylist = old["days"] + [day]
    allowed = set(daylist)

    def check(d):
        if d not in allowed:
            raise ValueError("date")

    p.rules._check_day = check
    p.rules._board = p.pool_board
    request = load(quotes / "request.json")
    assert request["day"] == day and request["start"] == start
    assert (
        day > start
        and day == datetime.now(TZ).date().isoformat()
        and datetime.now(TZ).hour >= 16
    )
    raw = ZipFile(quotes / "prices.zip")
    sources = read(quotes / "sources.csv")
    assert len(sources) == len(set(raw.namelist())) == 603
    assert {s["name"] for s in sources} == set(raw.namelist())
    assert all(
        not s["error"] and sha256(raw.read(s["name"])).hexdigest() == s["sha256"]
        for s in sources
    )
    members = (
        CalamineWorkbook.from_filelike(BytesIO(raw.read("members.xls")))
        .get_sheet_by_index(0)
        .to_python()[1:]
    )
    assert len(members) == 300 and {r[4] for r in members} == {
        s[:6] for s in old["names"]
    }
    assert {str(r[0]) for r in members} == {day.replace("-", "")}
    marks = {
        r["symbol"]: r["close"] or r["preclose"]
        for r in old["rows"]
        if r["day"] == start
    }
    rows = []
    actions = []
    for s in ["INDEX", *sorted(old["names"])]:
        c = "sh000300" if s == "INDEX" else code(s)
        a = json.loads(raw.read(c + ".sina"))
        b = json.loads(raw.read(c + ".tencent"))["data"][c]
        series = b["day"]
        assert [r["day"] for r in a if r["day"] >= start] == [start, day], s
        assert [r[0] for r in series if r[0] >= start] == [start, day], s
        if s == "INDEX":
            continue
        bar = a[-1]
        t = series[-1]
        q = b["qt"][c]
        assert (
            q[2] == s[:6]
            and q[30][:8] == day.replace("-", "")
            and q[30][8:12] >= "1500"
            and "ST" not in q[1].upper()
        ), s
        o, cl, h, lo = [float(bar[z]) for z in ("open", "close", "high", "low")]
        assert (
            [o, cl, h, lo] == list(map(float, t[1:5]))
            and float(q[3]) == cl
            and float(q[5]) == o
        ), s
        pc = float(q[4])
        lower, upper = p.rules.limit_prices(s, day, pc, 0)
        assert [lower, upper] == [float(q[48]), float(q[47])] and lower <= lo <= min(
            o, cl
        ) <= max(o, cl) <= h <= upper, s
        assert int(bar["volume"]) > 0 and float(series[-2][2]) == marks[s], s
        cash = 0.0
        if len(t) != 6:
            e = t[6]
            assert (
                len(t) == 7
                and e["djr"] == start
                and e["cqr"] == day
                and e["FHcontent"].startswith("10派")
                and e["FHcontent"].endswith("元")
            ), s
            cash = float(Decimal(e["fh_sh"]) / 10)
            assert cash > 0 and float(e["FHcontent"][2:-1]) / 10 == cash, s
            actions.append(
                dict(
                    symbol=s,
                    record=start,
                    ex=day,
                    multiplier=pc / marks[s],
                    cash=cash,
                    bonus=0,
                    transfer=0,
                    rights=0,
                    price=0,
                    payment=day,
                    listing="",
                    subscribe="",
                    source="tencent/" + day,
                )
            )
        assert pc == float(
            (Decimal(str(marks[s])) - Decimal(str(cash))).quantize(
                Decimal(".01"), rounding=ROUND_HALF_UP
            )
        ), s
        rows.append(
            dict(
                day=day,
                symbol=s,
                open=o,
                high=h,
                low=lo,
                close=cl,
                volume=int(bar["volume"]),
                preclose=pc,
                st=0,
                cash=cash,
            )
        )
    raw.close()
    assert len(rows) == 300
    write(root / "verified.csv", rows)
    return dict(
        days=daylist,
        rows=old["rows"] + rows,
        events=old["events"] + actions,
        names=old["names"],
    )


def weekly(members, px, refs, i):
    from cnfreeze.select import cap

    names = []
    scores = []
    rr = []
    for s in sorted(members):
        raw = px[s][:i]
        j = np.flatnonzero(raw[:, 4])
        if s == "689009.SSE" or len(j) < 100 or j[-1] != i - 1 or refs[s][i - 1, 1]:
            continue
        p = raw[j, 1:4]
        ref = refs[s][j, 0]
        scale = np.cumprod(np.r_[1, ref[1:] / p[:-1, 2]])
        adj = p[-100:] / scale[-100:, None]
        scores.append(cap.features(*(z[None, :] for z in adj.T))[0])
        valid = np.flatnonzero(np.diff(j) == 1) + 1
        ret = np.full(i, np.nan)
        ret[j[valid]] = p[valid, 2] / ref[valid] - 1
        rr.append(ret[-60:])
        names.append(s)
    chosen = cap.choose(np.array(scores), np.array(rr))[0]
    return [names[idx] for idx in chosen]


def build(root, p, feed):
    from cnfreeze.ashare.retest import ReplayBook
    from cnfreeze.ashare.pool_rights import RightsBook

    class Single(ReplayBook, p.PoolBook):
        def __init__(self, m, x, pol, pool):
            p.PoolBook.__init__(
                self,
                m.market,
                m.v,
                dict(pol, risks=[0.01]),
                pool,
                m.ind,
                m.terms,
                x,
                schedule=m.schedule,
            )
            self.p = pol

        def cash_claims(self, day):
            return RightsBook.cash_claims(self, day)

    ledger = REF / "ledger"
    meta = load(ledger / "inputs.json")
    assert digest(DATASET / "manifest.json") == meta["manifest"]
    history = meta["days"][-116:]
    days = history + feed["days"]
    assert days[119] == "2026-12-22" and days == sorted(set(days))
    assert len(days) == 120 or days[120] == START
    raw = np.load(ledger / "bars.npy", mmap_mode="r")
    old = np.load(ledger / "reference.npy", mmap_mode="r")
    extended = {(r["symbol"], r["day"]): r for r in feed["rows"]}
    px, refs = {}, {}
    for s in sorted(feed["names"]):
        j = meta["symbols"].index(s)
        rows = [extended[s, d] for d in feed["days"]]
        px[s] = np.vstack(
            [
                raw[j, -116:],
                [
                    [r[k] for k in ("open", "high", "low", "close", "volume")]
                    for r in rows
                ],
            ]
        )
        refs[s] = np.vstack([old[j, -116:], [[r["preclose"], r["st"]] for r in rows]])
    idx = {d: i for i, d in enumerate(days)}
    events = defaultdict(dict)
    for row in read(DATASET / "cn_actions.csv") + feed["events"]:
        if row["symbol"] in px and row["ex"] in idx:
            events[row["symbol"]][idx[row["ex"]]] = row
    v = SimpleNamespace(
        px=px,
        ix=idx,
        days=days,
        events=events,
        ready={s: possible_breakout(x, events[s], 55) for s, x in px.items()},
    )
    write(root / "actions.csv", feed["events"])
    actions = load_actions(
        root,
        set(px),
        date.fromisoformat(START),
        date.fromisoformat(days[-1]),
        "actions.csv",
    )
    sessions = []
    pools = {"CSI_ref": [], "CSI_n8": []}
    weeks = []
    active = []
    for i, d in enumerate(days):
        dt = date.fromisoformat(d)
        if (
            i >= 118
            and dt.isocalendar()[:2]
            != date.fromisoformat(days[i - 1]).isocalendar()[:2]
        ):
            active = weekly(feed["names"], px, refs, i)
            weeks.append(dict(day=d, asof=days[i - 1], names=active))
        pools["CSI_ref"].append(frozenset(active))
        pools["CSI_n8"].append(frozenset(active[:8]))
        if i >= 120:
            sessions.append(
                (i, d, dt, datetime.combine(dt, time(9, 30), TZ), p.Quotes(px, i))
            )
    frozen = read(REF / "live/weeks.csv")[-1]
    assert weeks[0]["day"] == frozen["effective"] and weeks[0]["names"][:8] == frozen[
        "chosen"
    ].split(",")
    assert len(active) == 10
    m = SimpleNamespace(
        market=SimpleNamespace(actions=actions, terminals={}),
        ready={55: v.ready},
        v=v,
        p=p,
        cal=sessions,
        Single=Single,
        pools=pools,
        ind=p.Signals(v),
        terms=p.CalendarTerms(v, refs),
        schedule={},
        days=days[120:],
    )
    m.level = lambda s, i, w, n: p.Inputs.levels(v, s, i)
    return m, weeks


def inputs(root, previous, day):
    p = mount()
    ticket = mining.opened(ID, PAPER)
    assert (
        ticket["stage"] == "paper"
        and ticket["observation"]["first"] == START
        and ticket["candidates"] == ["Mix40"]
    )
    assert ticket["previous"] == "050" and day <= ticket["observation"]["until"]
    reg = ticket["registration"]
    assert reg == mining.registration(ID, ticket["round"])
    assert mining.previous_entry(ID, ticket["round"], "paper", "050", reg) == ["Mix40"]
    legs = reg["plan"]["candidates"]["Mix40"]["legs"]
    revision = {f.name: digest(f) for f in Path(__file__).parent.glob("mix_*.py")}
    state = None
    if previous == PAPER:
        old = load(REF / "live/feed.json")
        quote = ROOT / "052"
        assert day == "2026-12-22"
    else:
        prior = mining.folder(ID, previous)
        sealed = load(prior / "paper.sha256.json")
        for file, h in sealed.items():
            assert digest(mining.plain(prior / file)) == h
        state = load(prior / "paper.json")
        assert (
            state["registration"] == PAPER
            and state["code"] == revision
            and not state["paused"]
        )
        assert state["day"] < day and day >= START
        with gzip.open(prior / "history.json.gz", "rt") as f:
            old = json.load(f)
        assert old["days"][-1] == state["day"]
        quote = root
        capture(root, state["day"], day)
    next_feed = current(root, old, quote, day, p)
    with gzip.open(
        root / "history.json.gz", "xt", encoding="utf-8", compresslevel=3
    ) as f:
        json.dump(next_feed, f, ensure_ascii=False)
    m, weeks = build(root, p, next_feed)
    return ticket, m, weeks, legs, state, revision


def close(root, previous, day):
    assert (
        __debug__
        and root.resolve().parent == ROOT.resolve()
        and root.resolve() == mining.folder(ID, root.name).resolve()
    )
    ticket, m, weeks, legs, prior, rev = inputs(root, previous, day)
    accounts = {}
    paused = False
    for mode, x in m.p.executions("CN").items():
        total = np.zeros(len(m.days) + 1)
        parts = {}
        for key, job in legs.items():
            nav, b, chk, values = sleeve(m, job, x)
            total += nav
            orders = [o for o in b.orders if o["day"] == day]
            fingerprint = sha256(
                json.dumps(
                    [b.daily, b.orders], sort_keys=True, default=as_scalar
                ).encode()
            ).hexdigest()
            if prior is not None:
                before = [b.daily[:-1], [o for o in b.orders if o["day"] != day]]
                assert (
                    sha256(
                        json.dumps(before, sort_keys=True, default=as_scalar).encode()
                    ).hexdigest()
                    == prior["accounts"][mode]["parts"][key]["fingerprint"]
                )
            parts[key] = dict(
                nav=nav[-1],
                cash=b.account.cash,
                positions=b.daily[-1]["holdings"] if b.daily else {},
                orders=orders,
                signals=dict(
                    buy=list(b.buys), sell=list(b.sells), reduce=list(b.pending)
                ),
                fills=int(chk["fills"]),
                fingerprint=fingerprint,
                error=chk["max_error"],
            )
        assert total[0] == CASH
        dd = float(max(1 - total / np.maximum.accumulate(total)))
        paused |= dd > 0.30
        accounts[mode] = dict(
            total=total[-1],
            drawdown=dd,
            fills=sum(r["fills"] for r in parts.values()),
            parts=parts,
        )
    active = weeks[-1]["names"]
    watch = []
    for i, s in enumerate(active):
        j = m.v.ix[day]
        hi, _, atr = m.level(s, j, 55, 20)
        watch.append(
            dict(
                symbol=s,
                pool="A,C" if i < 8 else "C",
                close=m.v.px[s][j, 3],
                high55=hi,
                atr20=atr,
            )
        )
    write(root / "watch.csv", watch)
    state = dict(
        day=day,
        registration=PAPER,
        previous=previous,
        code=rev,
        paused=paused,
        window=ticket["observation"],
        sessions=len(m.days),
        accounts=accounts,
        week=weeks[-1],
        mode="warmup" if day < START else "close",
    )
    dump(root / "paper.json", state)
    dump(
        root / "paper.sha256.json",
        {
            k: digest(root / k)
            for k in (
                "paper.json",
                "history.json.gz",
                "verified.csv",
                "watch.csv",
                "actions.csv",
                "run.json",
            )
        },
    )
    print(
        root,
        day,
        state["mode"],
        len(m.days),
        {k: (float(a["total"]), a["fills"]) for k, a in accounts.items()},
    )


if __name__ == "__main__":
    close(Path(sys.argv[1]), *sys.argv[2:])
