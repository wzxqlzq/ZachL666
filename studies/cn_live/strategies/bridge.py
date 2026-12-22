"""Consume explicitly published, linked closes. Never use the last directory by mtime."""

from datetime import date, datetime
from fractions import Fraction
import fcntl
import json
import re
from threading import Lock

import numpy as np
import requests

from studies import manage
from .sizing import atr_text, prepare
from ..experiments.ledger import TZ, amount, now, require, shares

STUDY = "cn_live"
CODE = manage.ROOT / "studies" / STUDY
STORE = manage.ROOT / "results" / STUDY
BASE = STORE / "reference" / "launch_v1"
FILES = ("paper.json", "feed.json", "rules.json", "account.sha256.json")
STRATEGY = "30A-26-VH_n8"
REASONS = {
    "entry": "收盘突破",
    "stop": "初始止损",
    "trail": "移动止损",
    "reduce_cap": "仓位减持",
    "reduce_budget": "风险减持",
    "reduce_both": "组合减持",
    "budget": "风险预算",
    "cash": "资金限制",
}


def load(path):
    return json.loads(path.read_bytes())


def tickets(paper):
    primary = paper["guard02"]
    old = {x["symbol"]: x["shares"] for x in primary.get("held", [])}
    # Match the preview and its opening update by the original signal, including
    # holiday shifts. Neither the virtual fill nor the limit is an actual fill.
    for t in [x for x in primary["orders"] if x["day"] == paper["asof"]] + primary[
        "conditional"
    ]:
        side, symbol, day = t["side"], t["symbol"], t["day"]
        if t["submitted"] != 0:
            shares(t["submitted"])
        atr = atr_text(t.get("atr")) if side == "BUY" else None
        if t["submitted"] == 0 and not (
            side == "BUY"
            and t["reason"] in ("cash", "budget", "entry")
            and atr
            and t["limit"]
        ):
            continue
        fraction = None
        if side == "SELL" and t["reason"].startswith("reduce_"):
            prior = old.get(symbol, 0)
            if day == paper["asof"]:
                prior += t.get("qty", 0)
            fraction = (
                str(min(1, Fraction(shares(t["submitted"]), prior))) if prior else "0"
            )
        require(
            side in ("BUY", "SELL") and date.fromisoformat(day).isoformat() == day,
            "无效的交易方向或日期",
        )
        require(
            date.fromisoformat(t["signal"]) < date.fromisoformat(day), "信号日期不合法"
        )
        yield dict(
            signal=f"{t['signal']}:{symbol}:{side}",
            symbol=symbol,
            side=side,
            day=day,
            planned_price=amount(t["limit"]),
            planned_qty=0,
            atr=atr,
            cap=None,
            sell_fraction=fraction,
            reason="收盘突破"
            if side == "BUY"
            else REASONS.get(t["reason"], "策略委托"),
            source=paper["number"],
        )


def read_close(path, previous=None):
    hashes = load(path / FILES[-1])
    for name in FILES[:-1]:
        require(manage.digest(path / name) == hashes[name], f"{name} 校验失败")
    require(
        manage.digest(path / "rules.json") == manage.digest(BASE / "rules.json"),
        "策略参数已变化",
    )
    p, feed = load(path / "paper.json"), load(path / "feed.json")
    day = p["asof"]
    require(
        re.fullmatch("[0-9]{3,9}", p["number"])
        and p["stage"] == "close"
        and p["strategy"] == STRATEGY
        and p["primary"] == "guard02"
        and feed["days"][-1] == day
        and date.fromisoformat(day) <= now().date(),
        "收盘版本不符",
    )
    if previous:
        old = previous["paper"]
        require(
            p["previous"] == old["number"]
            and p["previous_lock"] == previous["digest"]
            and p["code"] == old["code"]
            and day > old["asof"]
            and feed["days"][:-1] == previous["feed"]["days"]
            and feed["rows"][:-300] == previous["feed"]["rows"]
            and all(x["day"] == day for x in feed["rows"][-300:])
            and feed["names"] == previous["feed"]["names"],
            "须接续上个收盘编号并保持策略版本",
        )
    else:
        require(p["number"] == "075" and day == "2026-12-21", "启动版本不符")
    names = feed["names"]
    daily = [x for x in feed["rows"] if x["day"] == day]
    require(
        len(daily) == len(names) == 300 and {x["symbol"] for x in daily} == set(names),
        "缺少日线",
    )
    market = {
        x["symbol"]: dict(
            name=names[x["symbol"]],
            price=amount(x["close"] or x["preclose"]),
            prev=amount(x["preclose"]),
            at=day,
            halted=not x["close"],
        )
        for x in daily
    }
    require(
        len({x["symbol"] for x in p["watch"]}) == len(p["watch"]) <= 8
        and all(
            x["symbol"] in names and x["day"] == day and x["rank"] == i
            for i, x in enumerate(p["watch"], 1)
        ),
        "周名单有误",
    )
    signals = list(tickets(p))
    require(all(x["symbol"] in names for x in signals), "交易标的超出行情范围")
    return dict(
        paper=p,
        feed=feed,
        market=market,
        signals=signals,
        digest=manage.digest(path / FILES[-1]),
    )


def curves(close):
    """20 true non-adjusted closing prices, in chronological order."""
    info = load(BASE / "inputs.json")
    bars = np.load(BASE / "bars.npy", mmap_mode="r")
    out = []
    for stock in close["paper"]["watch"]:
        symbol = stock["symbol"]
        prices = bars[info["symbols"].index(symbol), :, 3]
        seq = [float(v) for v in prices[prices > 0][-20:]]
        seq.extend(
            x["close"]
            for x in close["feed"]["rows"]
            if x["symbol"] == symbol and x["close"]
        )
        out.append(
            dict(
                symbol=symbol,
                rank=stock["rank"],
                high=stock["prior55_high"],
                breakout=stock["breakout"],
                curve=seq[-20:],
            )
        )
    return out


def publish(number, previous):
    """Snapshot only the explicitly selected completed run. No runtime source link."""
    require(
        isinstance(number, str) and re.fullmatch("[0-9]{3,9}", number),
        "请输入正确收盘编号",
    )
    src = manage.local("results", "portable_selection", number)
    require(
        all((src / f).is_file() and not (src / f).is_symlink() for f in FILES),
        "没有找到已封存的收盘文件",
    )
    version = "after_" + previous["paper"]["number"]
    with (CODE / "README.md").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        manage.verify(STUDY)
        close = read_close(src, previous)
        require(close["paper"]["number"] == number, "收盘编号与文件不符")
        pin = CODE / "references" / (version + ".sha256")
        if pin.exists():
            existing = read_close(STORE / "reference" / version, previous)
            require(existing["digest"] == close["digest"], "本期已锁定其他版本")
        else:
            manage.snapshot(STUDY, version, [src / f for f in FILES])
        manage.verify(STUDY)


def parse_quotes(body, requested, moment):
    result = {}
    for line in body.split(";"):
        parts = line.strip().split('"')
        if len(parts) < 3:
            continue
        fields = parts[1].split("~")
        if len(fields) <= 30 or fields[2] not in requested:
            continue
        code = requested[fields[2]]
        if parts[0] != f"v_{code}=":
            continue
        try:
            dt = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(tzinfo=TZ)
            if dt.date() != moment.date() or dt > moment or dt.hour < 9:
                continue
            result[code] = dict(
                price=amount(fields[3]),
                prev=amount(fields[4]),
                at=dt.strftime("%Y-%m-%d %H:%M:%S"),
                halted=False,
            )
        except ValueError:
            continue
    return result


def quotes(symbols):
    query = {s[:6]: ("sh" if s.endswith(".SSE") else "sz") + s[:6] for s in symbols}
    out = {}
    codes = list(query.values())
    for start in range(0, len(codes), 50):
        url = "https://qt.gtimg.cn/q=" + ",".join(codes[start : start + 50])
        response = requests.get(url, timeout=(3, 6))
        response.raise_for_status()
        out.update(
            parse_quotes(
                response.content.decode("gb18030", errors="replace"), query, now()
            )
        )
    return {s: out[query[s[:6]]] for s in symbols if query[s[:6]] in out}


class Bridge:
    def __init__(self, ledger, base=BASE):
        self.ledger = ledger
        self.lock = Lock()
        self.live = {}
        self.issue = ""
        self.current = None
        self.apply(read_close(base))
        self.follow()
        with ledger.transaction(write=False) as db:
            last = db.execute("SELECT MAX(day) FROM closes").fetchone()[0]
            require(
                self.current["paper"]["asof"] == last,
                "缺少已记账的参考版本，请恢复后重试",
            )

    def apply(self, close):
        watch = curves(close)
        p = close["paper"]
        context = prepare(
            close, BASE, load(BASE / "inputs.json"), load(BASE / "rules.json")
        )
        with self.lock:
            self.ledger.ingest(
                p["number"], close["digest"], p["asof"], close["signals"], context
            )
            self.current, self.watch = close, watch
            self.live = {}
            self.issue = ""

    def follow(self):
        verified = {}
        while True:
            version = "after_" + self.current["paper"]["number"]
            if not (CODE / "references" / (version + ".sha256")).exists():
                return
            if version not in verified:
                verified = manage.verify(STUDY)
            require(version in verified, "收盘快照未登记")
            self.apply(read_close(STORE / "reference" / version, self.current))

    def refresh_quotes(self):
        with self.lock:
            current = self.current
            symbols = {s["symbol"] for s in self.watch}
            symbols.update(
                row["symbol"]
                for row in self.ledger.state(current["market"])["positions"]
            )
        try:
            data = quotes(sorted(symbols))
            issue = (
                "" if len(data) == len(symbols) else "部分报价未更新，已保留可用价格"
            )
        except requests.RequestException:
            data, issue = {}, "行情源暂不可用，已保留可用价格"
        with self.lock:
            if current is self.current:
                for s, q in data.items():
                    if q["at"] > self.live.get(s, current["market"][s])["at"]:
                        self.live[s] = q
                self.issue = issue

    def state(self):
        with self.lock:
            p = self.current["paper"]
            market = {
                s: {**row, **self.live.get(s, {})}
                for s, row in self.current["market"].items()
            }
            return dict(
                day=p["asof"],
                number=p["number"],
                strategy=STRATEGY,
                watch=self.watch,
                market=market,
                issue=self.issue,
                today=now().date().isoformat(),
                **self.ledger.state(market),
            )
