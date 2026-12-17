"""Transactional application state stored separately from vn.py bar data."""

from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime
import json
from pathlib import Path
import sqlite3
from threading import RLock
from collections.abc import Iterator

from vnpy.trader.constant import Exchange

from .base import (
    AlertOrderRequest,
    AlertResultData,
    CandidateData,
    PositionState,
    SelectionSnapshot,
    UniverseData,
)


class AshareStateStore:
    """Small SQLite store for app metadata, scheduling and strategy state."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self._initialize()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        schema = """
        CREATE TABLE IF NOT EXISTS metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS universe (
            vt_symbol TEXT PRIMARY KEY,
            symbol TEXT NOT NULL,
            exchange TEXT NOT NULL,
            name TEXT NOT NULL,
            market_cap REAL NOT NULL,
            status TEXT NOT NULL,
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS selections (
            selector_name TEXT NOT NULL,
            as_of TEXT NOT NULL,
            created_at TEXT NOT NULL,
            before_json TEXT NOT NULL,
            selected_json TEXT NOT NULL,
            excluded_json TEXT NOT NULL,
            PRIMARY KEY(selector_name, as_of)
        );
        CREATE TABLE IF NOT EXISTS candidates (
            vt_symbol TEXT PRIMARY KEY,
            symbol TEXT NOT NULL,
            exchange TEXT NOT NULL,
            name TEXT NOT NULL,
            reason TEXT NOT NULL,
            selector_name TEXT NOT NULL,
            as_of TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS strategy_positions (
            strategy_name TEXT NOT NULL,
            selector_name TEXT NOT NULL DEFAULT '',
            vt_symbol TEXT NOT NULL,
            symbol TEXT NOT NULL,
            exchange TEXT NOT NULL,
            status TEXT NOT NULL,
            shares INTEGER NOT NULL,
            avg_cost REAL NOT NULL,
            entry_date TEXT,
            entry_price REAL,
            stop_loss REAL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(strategy_name, vt_symbol)
        );
        CREATE TABLE IF NOT EXISTS alerts (
            signal_key TEXT PRIMARY KEY,
            selector_name TEXT NOT NULL DEFAULT '',
            strategy_name TEXT NOT NULL,
            vt_symbol TEXT NOT NULL,
            status TEXT NOT NULL,
            orderid TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            error TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS jobs (
            job_name TEXT NOT NULL,
            schedule_key TEXT NOT NULL,
            status TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            error TEXT NOT NULL,
            PRIMARY KEY(job_name, schedule_key)
        );
        """
        with self._lock, self._connection() as connection:
            connection.executescript(schema)
            self._ensure_column(
                connection,
                "strategy_positions",
                "selector_name",
                "TEXT NOT NULL DEFAULT ''",
            )
            self._ensure_column(
                connection, "alerts", "selector_name", "TEXT NOT NULL DEFAULT ''"
            )

    @staticmethod
    def _ensure_column(
        connection: sqlite3.Connection,
        table: str,
        column: str,
        declaration: str,
    ) -> None:
        columns = {
            str(row["name"])
            for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in columns:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")

    def set_metadata(self, key: str, value: str) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                "INSERT INTO metadata(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def get_metadata(self, key: str) -> str | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT value FROM metadata WHERE key=?", (key,)
            ).fetchone()
        return str(row["value"]) if row else None

    def is_bootstrapped(self) -> bool:
        return self.get_metadata("bootstrap_complete") == "1"

    def save_universe(self, records: list[UniverseData]) -> None:
        rows = [
            (
                item.vt_symbol,
                item.symbol,
                item.exchange.value,
                item.name,
                item.market_cap,
                item.status,
                item.updated_at.isoformat() if item.updated_at else None,
            )
            for item in records
        ]
        with self._lock, self._connection() as connection:
            connection.execute("DELETE FROM universe")
            connection.executemany(
                "INSERT INTO universe(vt_symbol,symbol,exchange,name,market_cap,status,updated_at) "
                "VALUES (?,?,?,?,?,?,?)",
                rows,
            )

    def load_universe(self) -> list[UniverseData]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM universe ORDER BY vt_symbol"
            ).fetchall()
        return [
            UniverseData(
                symbol=row["symbol"],
                exchange=Exchange(row["exchange"]),
                name=row["name"],
                market_cap=float(row["market_cap"]),
                status=row["status"],
                updated_at=date.fromisoformat(row["updated_at"])
                if row["updated_at"]
                else None,
            )
            for row in rows
        ]

    @staticmethod
    def _candidate_json(items: tuple[CandidateData, ...]) -> str:
        return json.dumps(
            [
                {
                    "symbol": item.symbol,
                    "exchange": item.exchange.value,
                    "name": item.name,
                    "reason": item.reason,
                }
                for item in items
            ],
            ensure_ascii=False,
        )

    def save_selection(self, snapshot: SelectionSnapshot) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                "INSERT INTO selections(selector_name,as_of,created_at,before_json,selected_json,excluded_json) "
                "VALUES (?,?,?,?,?,?) ON CONFLICT(selector_name,as_of) DO UPDATE SET "
                "created_at=excluded.created_at,before_json=excluded.before_json,"
                "selected_json=excluded.selected_json,excluded_json=excluded.excluded_json",
                (
                    snapshot.selector_name,
                    snapshot.as_of.isoformat(),
                    snapshot.created_at.isoformat(),
                    self._candidate_json(snapshot.before_trend_filter),
                    self._candidate_json(snapshot.selected),
                    self._candidate_json(snapshot.excluded_by_active_trend),
                ),
            )
            connection.execute("DELETE FROM candidates")
            connection.executemany(
                "INSERT INTO candidates(vt_symbol,symbol,exchange,name,reason,selector_name,as_of) "
                "VALUES (?,?,?,?,?,?,?)",
                [
                    (
                        item.vt_symbol,
                        item.symbol,
                        item.exchange.value,
                        item.name,
                        item.reason,
                        snapshot.selector_name,
                        snapshot.as_of.isoformat(),
                    )
                    for item in snapshot.selected
                ],
            )

    def load_candidates(self) -> list[CandidateData]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM candidates ORDER BY vt_symbol"
            ).fetchall()
        return [
            CandidateData(
                symbol=row["symbol"],
                exchange=Exchange(row["exchange"]),
                name=row["name"],
                reason=row["reason"],
            )
            for row in rows
        ]

    def get_position(
        self, strategy_name: str, symbol: str, exchange: Exchange
    ) -> PositionState:
        vt_symbol = f"{symbol}.{exchange.value}"
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM strategy_positions WHERE strategy_name=? AND vt_symbol=?",
                (strategy_name, vt_symbol),
            ).fetchone()
        if not row:
            return PositionState(
                strategy_name=strategy_name, symbol=symbol, exchange=exchange
            )
        return PositionState(
            strategy_name=row["strategy_name"],
            symbol=row["symbol"],
            exchange=Exchange(row["exchange"]),
            selector_name=row["selector_name"],
            status=row["status"],
            shares=int(row["shares"]),
            avg_cost=float(row["avg_cost"]),
            entry_date=date.fromisoformat(row["entry_date"])
            if row["entry_date"]
            else None,
            entry_price=float(row["entry_price"])
            if row["entry_price"] is not None
            else None,
            stop_loss=float(row["stop_loss"]) if row["stop_loss"] is not None else None,
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    def load_long_positions(
        self, strategy_name: str | None = None
    ) -> list[PositionState]:
        sql = "SELECT * FROM strategy_positions WHERE (status='LONG' OR shares>0)"
        values: tuple[str, ...] = ()
        if strategy_name:
            sql += " AND strategy_name=?"
            values = (strategy_name,)
        with self._connection() as connection:
            rows = connection.execute(sql, values).fetchall()
        return [
            self.get_position(
                row["strategy_name"], row["symbol"], Exchange(row["exchange"])
            )
            for row in rows
        ]

    def apply_alert_result(self, result: AlertResultData) -> PositionState:
        current = self.get_position(
            result.strategy_name, result.symbol, result.exchange
        )
        now = result.datetime.isoformat()
        entry_date: str | None
        entry_price: float | None
        stop_loss: float | None
        if result.action == "BUY":
            status = "LONG"
            shares = int(result.volume)
            avg_cost = result.price
            entry_date = result.datetime.date().isoformat()
            entry_price = result.price
            stop_loss = result.stop_loss
        elif result.action == "SELL":
            status = "FLAT"
            shares = 0
            avg_cost = current.avg_cost
            entry_date = current.entry_date.isoformat() if current.entry_date else None
            entry_price = current.entry_price
            stop_loss = current.stop_loss
        else:
            raise ValueError(f"Unsupported alert action: {result.action}")
        with self._lock, self._connection() as connection:
            connection.execute(
                "INSERT INTO strategy_positions(strategy_name,selector_name,vt_symbol,symbol,exchange,status,shares,avg_cost,"
                "entry_date,entry_price,stop_loss,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(strategy_name,vt_symbol) DO UPDATE SET status=excluded.status,"
                "selector_name=excluded.selector_name,"
                "shares=excluded.shares,avg_cost=excluded.avg_cost,"
                "entry_date=excluded.entry_date,entry_price=excluded.entry_price,"
                "stop_loss=excluded.stop_loss,updated_at=excluded.updated_at",
                (
                    result.strategy_name,
                    result.selector_name,
                    result.vt_symbol,
                    result.symbol,
                    result.exchange.value,
                    status,
                    shares,
                    avg_cost,
                    entry_date,
                    entry_price,
                    stop_loss,
                    now,
                ),
            )
        return self.get_position(result.strategy_name, result.symbol, result.exchange)

    def reserve_alert(
        self, signal_key: str, request: AlertOrderRequest, orderid: str
    ) -> bool:
        now = datetime.now().isoformat()
        payload = json.dumps(asdict(request), ensure_ascii=False, default=str)
        strategy_name = str(getattr(request, "strategy_name", ""))
        vt_symbol = str(getattr(request, "vt_symbol", ""))
        with self._lock, self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status FROM alerts WHERE signal_key=?", (signal_key,)
            ).fetchone()
            if row and row["status"] in {"PENDING", "NEW", "DUPLICATE"}:
                return False
            connection.execute(
                "INSERT INTO alerts(signal_key,selector_name,strategy_name,vt_symbol,status,orderid,payload_json,error,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(signal_key) DO UPDATE SET "
                "selector_name=excluded.selector_name,status='PENDING',orderid=excluded.orderid,"
                "payload_json=excluded.payload_json,error='',updated_at=excluded.updated_at",
                (
                    signal_key,
                    request.selector_name,
                    strategy_name,
                    vt_symbol,
                    "PENDING",
                    orderid,
                    payload,
                    "",
                    now,
                ),
            )
        return True

    def finish_alert(self, signal_key: str, status: str, error: str = "") -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                "UPDATE alerts SET status=?,error=?,updated_at=? WHERE signal_key=?",
                (status, error, datetime.now().isoformat(), signal_key),
            )

    def start_job(self, job_name: str, schedule_key: str) -> bool:
        now = datetime.now().isoformat()
        with self._lock, self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status,started_at FROM jobs WHERE job_name=? AND schedule_key=?",
                (job_name, schedule_key),
            ).fetchone()
            if row:
                if row["status"] == "SUCCESS":
                    return False
                if row["status"] == "RUNNING":
                    started = datetime.fromisoformat(row["started_at"])
                    if (datetime.now() - started).total_seconds() < 6 * 3600:
                        return False
            connection.execute(
                "INSERT INTO jobs(job_name,schedule_key,status,started_at,finished_at,error) "
                "VALUES (?,?,?,?,?,?) ON CONFLICT(job_name,schedule_key) DO UPDATE SET "
                "status='RUNNING',started_at=excluded.started_at,finished_at=NULL,error=''",
                (job_name, schedule_key, "RUNNING", now, None, ""),
            )
        return True

    def finish_job(
        self, job_name: str, schedule_key: str, success: bool, error: str = ""
    ) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                "UPDATE jobs SET status=?,finished_at=?,error=? WHERE job_name=? AND schedule_key=?",
                (
                    "SUCCESS" if success else "FAILED",
                    datetime.now().isoformat(),
                    error,
                    job_name,
                    schedule_key,
                ),
            )

    def job_succeeded(self, job_name: str, schedule_key: str) -> bool:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT status FROM jobs WHERE job_name=? AND schedule_key=?",
                (job_name, schedule_key),
            ).fetchone()
        return bool(row and row["status"] == "SUCCESS")
