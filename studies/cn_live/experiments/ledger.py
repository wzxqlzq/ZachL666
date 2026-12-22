"""Only confirmed executions contribute to cost and P&L. Amounts use 1/10000 yuan."""

from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import date, datetime
import re
import sqlite3
from zoneinfo import ZoneInfo

from ..strategies.sizing import allocate

TZ = ZoneInfo("Asia/Shanghai")
UNIT = 10_000


def now():
    return datetime.now(TZ)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def amount(value, *, fee=False):
    raw = str(value)
    pattern = r"\d{1,8}(?:\.\d{1,2})?" if fee else r"\d{1,6}(?:\.\d{1,4})?"
    require(re.fullmatch(pattern, raw, re.ASCII), "费用最多两位小数，价格最多四位小数")
    whole, _, frac = raw.partition(".")
    result = int(whole) * UNIT + int(frac.ljust(4, "0"))
    require(fee or result > 0, "价格必须大于零")
    return result


def shares(value):
    require(re.fullmatch(r"[1-9][0-9]{0,8}", str(value)), "股数须为正整数")
    return int(value)


def positions(trades):
    """Rebuild the book in fill order. Carry the residual cost on partial sales."""
    held = defaultdict(lambda: {"qty": 0, "cost": 0})
    realized = 0
    for t in trades:
        if t["status"] != "confirmed":
            continue
        p = held[t["symbol"]]
        qty = t["qty"]
        value = qty * t["price"]
        if t["side"] == "BUY":
            p["qty"] += qty
            p["cost"] += value + t["fee"]
        else:
            require(qty <= p["qty"], "卖出股数超过已确认持仓，请核对实际股数")
            cost = (p["cost"] * qty + p["qty"] // 2) // p["qty"]
            p["cost"] -= cost
            p["qty"] -= qty
            t["gain"] = value - t["fee"] - cost
            realized += t["gain"]
    return {s: p for s, p in held.items() if p["qty"]}, realized


def rows(db):
    return [
        dict(r)
        for r in db.execute("""
        SELECT t.*,a.atr,a.cap,a.sell_fraction,a.signal_assets,a.reserved,a.explanation,
               a.mail_state,a.mail_qty,a.mail_price,a.mailed_at
        FROM trades t LEFT JOIN advice a ON a.trade_id=t.id ORDER BY t.seq, t.id
    """)
    ]


def cash_rows(db):
    return [
        dict(r)
        for r in db.execute(
            "SELECT id,kind,amount,note,created,trade_seq FROM cash_events ORDER BY id"
        )
    ]


def cash_version(db):
    seq, event = db.execute(
        """SELECT COALESCE((SELECT MAX(seq) FROM trades),0),
                  COALESCE((SELECT MAX(id) FROM cash_events),0)"""
    ).fetchone()
    return seq, f"{seq}/{event}"


def check_version(data, version):
    require(data.get("version") == version, "现金或成交已更新，请刷新页面后重新核对")


def cashbook(trades, events):
    """Merge immutable fills and cash entries by commit order, never by wall clock."""
    flows = []
    for t in trades:
        if t["status"] != "confirmed":
            continue
        gross = t["price"] * t["qty"]
        flows.append(
            dict(
                trade_seq=t["seq"],
                kind=t["side"],
                trade_id=t["id"],
                created=t["resolved"],
                delta=(gross if t["side"] == "SELL" else -gross) - t["fee"],
            )
        )
    # A cash entry follows the fill whose sequence it captured under BEGIN IMMEDIATE.
    flows.extend(events)
    flows.sort(key=lambda x: (x["trade_seq"], x.get("id", 0)))
    cash = None
    deposits = withdrawals = 0
    for row in flows:
        kind = row["kind"]
        if kind == "calibrate":
            # The opening cash already reflects all earlier executions.
            row["delta"] = None if cash is None else row["amount"] - cash
            cash = row["amount"]
        else:
            if kind == "deposit":
                deposits += row["amount"]
                row["delta"] = row["amount"]
                if cash is None:
                    cash = 0
            elif kind == "withdraw":
                withdrawals += row["amount"]
                row["delta"] = -row["amount"]
            if cash is not None:
                cash += row["delta"]
                require(cash >= 0, "可用现金不足，请先核对成交、记录转入或校准现金")
                require(cash < 10**11 * UNIT, "现金余额须低于 1000 亿元")
        row["balance"] = cash
    return dict(
        cash=cash,
        deposits=deposits,
        withdrawals=withdrawals,
        net=deposits - withdrawals,
        history=flows[::-1],
    )


class Ledger:
    def __init__(self, path):
        self.path = path
        self.context = None
        with self.transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS trades (
                    id INTEGER PRIMARY KEY, signal TEXT NOT NULL UNIQUE,
                    symbol TEXT NOT NULL, side TEXT NOT NULL CHECK(side IN ('BUY','SELL')),
                    day TEXT NOT NULL, reason TEXT NOT NULL, planned_price INTEGER NOT NULL,
                    planned_qty INTEGER NOT NULL, source TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending'
                       CHECK(status IN ('pending','confirmed','skipped')),
                    price INTEGER, qty INTEGER, fee INTEGER, seq INTEGER UNIQUE, resolved TEXT,
                    CHECK(status!='confirmed' OR
                         (price>0 AND qty>0 AND fee>=0 AND seq IS NOT NULL))
                );
                CREATE TABLE IF NOT EXISTS closes (
                    number TEXT PRIMARY KEY, digest TEXT NOT NULL, day TEXT UNIQUE NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cash_events (
                    id INTEGER PRIMARY KEY, token TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL CHECK(kind IN ('deposit','withdraw','calibrate')),
                    amount INTEGER NOT NULL CHECK(amount>=0 AND (kind='calibrate' OR amount>0)),
                    note TEXT NOT NULL, created TEXT NOT NULL, trade_seq INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS advice (
                    trade_id INTEGER PRIMARY KEY REFERENCES trades(id),
                    atr TEXT, cap TEXT, sell_fraction TEXT, signal_assets INTEGER,
                    reserved INTEGER NOT NULL DEFAULT 0, explanation TEXT NOT NULL DEFAULT '',
                    mail_state TEXT NOT NULL DEFAULT 'queued',
                    mail_qty INTEGER, mail_price INTEGER, mailed_at TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0, retry_at INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS alert_settings (
                    id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL
                );
                INSERT OR IGNORE INTO advice(trade_id,mail_state,explanation)
                    SELECT id,'legacy','旧版模拟参考' FROM trades WHERE source!='manual';
            """)

    @contextmanager
    def transaction(self, *, write=True):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db

    def replan(self, db):
        trades = rows(db)
        held, _ = positions(trades)
        cash = cashbook(trades, cash_rows(db))["cash"]
        for trade_id, qty, frozen, why, nav in allocate(
            trades, held, cash, self.context
        ):
            db.execute("UPDATE trades SET planned_qty=? WHERE id=?", (qty, trade_id))
            db.execute(
                """
                UPDATE advice SET reserved=?,explanation=?,signal_assets=COALESCE(signal_assets,?)
                WHERE trade_id=?
            """,
                (frozen, why, nav, trade_id),
            )

    def ingest(self, number, digest, day, signals, context=None):
        with self.transaction() as db:
            old = db.execute(
                "SELECT digest FROM closes WHERE number=?", (number,)
            ).fetchone()
            if old:
                require(old[0] == digest, "收盘数据与已入账版本不一致")
                self.context = context
                # Restore sizing inputs for older pending rows without replaying old mail.
                for t in signals:
                    db.execute(
                        """UPDATE advice SET atr=?, cap=?, sell_fraction=?
                        WHERE mail_state='legacy' AND trade_id IN (
                            SELECT id FROM trades WHERE source=? AND signal=? AND status='pending')""",
                        (
                            t.get("atr"),
                            t.get("cap"),
                            t.get("sell_fraction"),
                            number,
                            t["signal"],
                        ),
                    )
                if db.execute(
                    """SELECT 1 FROM advice a JOIN trades t ON a.trade_id=t.id
                                 WHERE a.mail_state='legacy' AND t.status='pending' AND t.source=?""",
                    (number,),
                ).fetchone():
                    self.replan(db)
                return
            db.execute("INSERT INTO closes VALUES(?,?,?)", (number, digest, day))
            for t in signals:
                db.execute(
                    """
                    INSERT INTO trades(signal,symbol,side,day,reason,planned_price,planned_qty,source)
                    VALUES(:signal,:symbol,:side,:day,:reason,:planned_price,:planned_qty,:source)
                    ON CONFLICT(signal) DO UPDATE SET
                        planned_price=excluded.planned_price, planned_qty=excluded.planned_qty,
                        day=excluded.day, reason=excluded.reason, source=excluded.source
                    WHERE status='pending'
                """,
                    t,
                )
                saved = db.execute(
                    "SELECT id FROM trades WHERE signal=? AND status='pending'",
                    (t["signal"],),
                ).fetchone()
                if saved:
                    db.execute(
                        """
                       INSERT INTO advice(trade_id,atr,cap,sell_fraction)
                       VALUES(?,?,?,?)
                       ON CONFLICT(trade_id) DO UPDATE SET atr=excluded.atr,cap=excluded.cap,
                          sell_fraction=excluded.sell_fraction
                    """,
                        (saved[0], t.get("atr"), t.get("cap"), t.get("sell_fraction")),
                    )
            previous = self.context
            self.context = context
            try:
                self.replan(db)
            except Exception:
                self.context = previous
                raise

    def manual(self, data, names):
        symbol = data.get("symbol")
        side = data.get("side")
        token = data.get("key")
        require(isinstance(symbol, str) and symbol in names, "请选择名单内的证券")
        require(side in ("BUY", "SELL"), "请选择交易方向")
        require(
            isinstance(token, str) and re.fullmatch("[0-9a-f-]{32,36}", token),
            "无效请求编号",
        )
        price = amount(data.get("price"))
        qty = shares(data.get("qty"))
        with self.transaction() as db:
            if db.execute(
                "SELECT 1 FROM trades WHERE signal=?", ("manual:" + token,)
            ).fetchone():
                return
            if side == "SELL":
                held, _ = positions(rows(db))
                require(held.get(symbol, {}).get("qty", 0) >= qty, "可卖股数不足")
            db.execute(
                """
                INSERT INTO trades(signal,symbol,side,day,reason,planned_price,planned_qty,source)
                VALUES(?,?,?,?,?,?,?,?)
            """,
                (
                    "manual:" + token,
                    symbol,
                    side,
                    now().date().isoformat(),
                    "手动记录",
                    price,
                    qty,
                    "manual",
                ),
            )
            self.replan(db)

    def resolve(self, data):
        key = shares(data.get("id"))
        action = data.get("action")
        require(action in ("confirm", "skip"), "无效操作")
        with self.transaction() as db:
            trade = db.execute("SELECT * FROM trades WHERE id=?", (key,)).fetchone()
            require(
                trade and trade["status"] == "pending", "记录已处理或不存在，请刷新"
            )
            require(
                data.get("signal") == trade["signal"]
                and data.get("source") == trade["source"],
                "待确认记录有更新，请关闭弹窗后重新核对",
            )
            stamp = now()
            if action == "skip":
                db.execute(
                    "UPDATE trades SET status='skipped',resolved=? WHERE id=?",
                    (stamp.isoformat(), key),
                )
                self.replan(db)
                return
            require(
                date.fromisoformat(trade["day"]) <= stamp.date(),
                "未到预计交易日，不能提前记账",
            )
            price = amount(data.get("price"))
            qty = shares(data.get("qty"))
            fee = amount(data.get("fee", "0"), fee=True)
            require(fee < price * qty, "费用不能达到成交额")
            events = cash_rows(db)
            seq, version = cash_version(db)
            if events or "version" in data:
                check_version(data, version)
            db.execute(
                """
                UPDATE trades SET status='confirmed',price=?,qty=?,fee=?,resolved=?,
                seq=? WHERE id=?
            """,
                (price, qty, fee, stamp.isoformat(), seq + 1, key),
            )
            self.replan(db)  # Roll back oversells and overdrafts before commit.

    def funds(self, data):
        kind = data.get("kind")
        token = data.get("key")
        note = data.get("note", "")
        require(kind in ("deposit", "withdraw", "calibrate"), "请选择资金操作")
        require(
            isinstance(token, str) and re.fullmatch("[0-9a-f-]{32,36}", token),
            "无效请求编号",
        )
        require(
            isinstance(note, str)
            and len(note) <= 80
            and (not note or note.isprintable()),
            "备注限 80 个可打印字符",
        )
        note = note.strip()
        raw = str(data.get("amount"))
        require(
            re.fullmatch(r"[0-9]{1,11}(?:\.[0-9]{1,2})?", raw),
            "金额须为非负数，最多 11 位整数、2 位小数",
        )
        whole, _, frac = raw.partition(".")
        value = int(whole) * UNIT + int(frac.ljust(4, "0"))
        require(kind == "calibrate" or value > 0, "转入、转出金额必须大于零")
        with self.transaction() as db:
            previous = db.execute(
                "SELECT kind,amount,note FROM cash_events WHERE token=?", (token,)
            ).fetchone()
            if previous:
                require(
                    tuple(previous) == (kind, value, note), "请求编号已使用，请核对流水"
                )
                return
            seq, version = cash_version(db)
            check_version(data, version)
            if not db.execute("SELECT 1 FROM cash_events LIMIT 1").fetchone():
                require(
                    kind == "calibrate" or (kind == "deposit" and not seq),
                    "请先按券商当前可用现金完成首次校准",
                )
            db.execute(
                """INSERT INTO cash_events(token,kind,amount,note,created,trade_seq)
                   VALUES(?,?,?,?,?,?)""",
                (token, kind, value, note, now().isoformat(), seq),
            )
            self.replan(db)

    def state(self, market):
        with self.transaction(write=False) as db:
            trades = rows(db)
            events = cash_rows(db)
            _, version = cash_version(db)
        funds = cashbook(trades, events)
        funds["version"] = version
        held, realized = positions(trades)
        pending = defaultdict(list)
        for t in trades:
            if t["status"] == "pending":
                pending[t["symbol"]].append(t)
        result = []
        value = cost = 0
        for symbol in sorted(held.keys() | pending.keys()):
            p = held.get(symbol, {"qty": 0, "cost": 0})
            current = market[symbol]["price"]
            worth = current * p["qty"]
            value += worth
            cost += p["cost"]
            change = sum(
                t["planned_qty"] * (1 if t["side"] == "BUY" else -1)
                for t in pending[symbol]
            )
            result.append(
                dict(
                    symbol=symbol,
                    **p,
                    value=worth,
                    gain=worth - p["cost"],
                    projected=p["qty"] + change,
                    pending=len(pending[symbol]),
                )
            )
        trades.sort(key=lambda t: (t["status"] == "pending", t["id"]), reverse=True)
        funds["assets"] = None if funds["cash"] is None else funds["cash"] + value
        return dict(
            funds=funds,
            positions=result,
            trades=trades,
            value=value,
            unrealized=value - cost,
            realized=realized,
            total=value - cost + realized,
        )
