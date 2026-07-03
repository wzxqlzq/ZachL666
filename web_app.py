import csv
import json
import mimetypes
import re
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from models import Bar
from offline_data import OfflineDataStore
from portfolio import PortfolioRepository


SYMBOL_PATTERN = re.compile(r"^[0-9A-Z.]+$")
TEXT_LIKE_CONTENT_TYPES = {
    "application/javascript",
    "application/json",
    "image/svg+xml",
}
STATIC_ASSET_FILENAMES = {
    "favicon.ico",
    "manifest.webmanifest",
    "robots.txt",
}


class TrackedSymbolsService:
    def __init__(
        self,
        candidate_pool_path: str,
        portfolio_path: str,
        offline_root: str,
        entry_window: int = 55,
        exit_window: int = 20,
    ):
        self.candidate_pool_path = Path(candidate_pool_path)
        self.portfolio_repository = PortfolioRepository(portfolio_path)
        self.offline_store = OfflineDataStore(offline_root)
        self.entry_window = entry_window
        self.exit_window = exit_window

    def list_tracked_symbols(self) -> list[dict[str, Any]]:
        rows: dict[str, dict[str, Any]] = {}

        for candidate in self._load_candidates():
            symbol = candidate["symbol"]
            row = rows.setdefault(symbol, self._new_row(symbol))
            row["name"] = row["name"] or candidate["name"]
            row["reason"] = candidate["reason"]
            row["status"] = candidate["status"]
            row["tracked_sources"].append("candidate_pool")

        for symbol, position in self.portfolio_repository.load_positions().items():
            row = rows.setdefault(symbol, self._new_row(symbol))
            row["tracked_sources"].append("portfolio")
            row["position_shares"] = position.shares
            row["avg_cost"] = position.avg_cost
            row["strategy_status"] = position.strategy_status
            row["buy_date"] = position.buy_date.isoformat() if position.buy_date else None
            if position.symbol and position.symbol != symbol:
                row["symbol"] = position.symbol

        for row in rows.values():
            latest_bar = self._latest_bar(row["symbol"])
            row["tracked_sources"] = sorted(set(row["tracked_sources"]))
            row["has_daily_bars"] = latest_bar is not None
            row["latest_trade_date"] = latest_bar["date"] if latest_bar else None
            row["latest_close"] = latest_bar["close"] if latest_bar else None

        return sorted(
            rows.values(),
            key=lambda item: (
                0 if item["position_shares"] > 0 else 1,
                0 if item["has_daily_bars"] else 1,
                item["symbol"],
            ),
        )

    def load_daily_bars(self, symbol: str, limit: int = 180) -> dict[str, Any]:
        self._validate_symbol(symbol)
        bars = self.offline_store.load_bars(symbol)
        overlay = self._build_strategy_overlay(bars)
        if limit > 0:
            bars = bars[-limit:]
            overlay_points = overlay["points"][-limit:]
        else:
            overlay_points = overlay["points"]
        return {
            "symbol": symbol,
            "bars": [
                {
                    "date": bar.trade_date.isoformat(),
                    "open": bar.open,
                    "high": bar.high,
                    "low": bar.low,
                    "close": bar.close,
                    "volume": bar.volume,
                    "amount": bar.amount,
                }
                for bar in bars
            ],
            "strategy_overlay": {
                "entry_window": self.entry_window,
                "exit_window": self.exit_window,
                "trigger_basis": "daily_high_low_proxy",
                "current_state": self._current_overlay_state(overlay_points),
                "current_label": self._overlay_label(self._current_overlay_state(overlay_points)),
                "current_line_type": overlay_points[-1]["active_line_type"] if overlay_points else None,
                "points": overlay_points,
            },
        }

    def _load_candidates(self) -> list[dict[str, str]]:
        if not self.candidate_pool_path.exists():
            return []
        with self.candidate_pool_path.open("r", encoding="utf-8-sig", newline="") as f:
            return [
                {
                    "symbol": (row.get("symbol") or "").strip(),
                    "name": (row.get("name") or "").strip(),
                    "reason": (row.get("reason") or "").strip(),
                    "status": (row.get("status") or "").strip(),
                }
                for row in csv.DictReader(f)
                if (row.get("symbol") or "").strip()
            ]

    def _latest_bar(self, symbol: str) -> dict[str, Any] | None:
        bars = self.offline_store.load_bars(symbol)
        if not bars:
            return None
        latest = bars[-1]
        return {"date": latest.trade_date.isoformat(), "close": latest.close}

    def _build_strategy_overlay(self, bars: list[Bar]) -> dict[str, list[dict[str, Any]]]:
        points: list[dict[str, Any]] = []
        active_trend = False

        for index, current in enumerate(bars):
            has_entry_history = index >= self.entry_window
            has_exit_history = index >= self.exit_window
            entry_line = max(bar.high for bar in bars[index - self.entry_window : index]) if has_entry_history else None
            exit_line = min(bar.low for bar in bars[index - self.exit_window : index]) if has_exit_history else None

            started_or_extended_today = False
            if entry_line is not None and current.high > entry_line:
                active_trend = True
                started_or_extended_today = True

            if active_trend and not started_or_extended_today and exit_line is not None and current.low < exit_line:
                active_trend = False

            if not has_entry_history:
                strategy_state = "insufficient_history"
                active_line_type = None
            elif active_trend:
                strategy_state = "active_trend"
                active_line_type = "exit"
            else:
                strategy_state = "waiting_entry"
                active_line_type = "entry"

            points.append(
                {
                    "date": current.trade_date.isoformat(),
                    "entry_line": entry_line,
                    "exit_line": exit_line,
                    "active_line_type": active_line_type,
                    "strategy_state": strategy_state,
                }
            )

        return {"points": points}

    def _current_overlay_state(self, points: list[dict[str, Any]]) -> str:
        if not points:
            return "insufficient_history"
        return str(points[-1]["strategy_state"])

    def _overlay_label(self, state: str) -> str:
        if state == "active_trend":
            return f"已突破，跟踪{self.exit_window}日低点出场线"
        if state == "waiting_entry":
            return f"等待向上突破，跟踪{self.entry_window}日高点入场线"
        return "历史数据不足"

    @staticmethod
    def _new_row(symbol: str) -> dict[str, Any]:
        return {
            "symbol": symbol,
            "name": "",
            "reason": "",
            "status": "",
            "tracked_sources": [],
            "position_shares": 0,
            "avg_cost": 0.0,
            "strategy_status": "FLAT",
            "buy_date": None,
            "has_daily_bars": False,
            "latest_trade_date": None,
            "latest_close": None,
        }

    @staticmethod
    def _validate_symbol(symbol: str) -> None:
        if not symbol or not SYMBOL_PATTERN.match(symbol):
            raise ValueError("invalid symbol")


def resolve_static_root(static_dir: str | None = None) -> Path | None:
    candidate = (
        Path(static_dir)
        if static_dir is not None
        else Path(__file__).resolve().parent / "frontend" / "dist"
    )
    if not candidate.exists() or not candidate.is_dir():
        if static_dir is not None:
            raise ValueError(f"static dir not found: {candidate}")
        return None
    if not (candidate / "index.html").exists():
        if static_dir is not None:
            raise ValueError(f"static dir missing index.html: {candidate}")
        return None
    return candidate.resolve()


def resolve_static_file(static_root: Path, raw_path: str) -> Path | None:
    normalized_path = raw_path or "/"
    if normalized_path == "/":
        index_path = static_root / "index.html"
        return index_path if index_path.exists() else None

    relative_path = normalized_path.lstrip("/")
    candidate = (static_root / relative_path).resolve()
    if candidate != static_root and static_root not in candidate.parents:
        return None
    if candidate.is_file():
        return candidate

    # SPA routes may contain dot-like stock suffixes such as .SH/.SZ.
    # Only known static-asset paths should avoid the SPA fallback.
    if relative_path.startswith("assets/") or relative_path in STATIC_ASSET_FILENAMES:
        return None
    fallback = static_root / "index.html"
    return fallback if fallback.exists() else None


class WebAppRequestHandler(BaseHTTPRequestHandler):
    server_version = "TrackedSymbolsAPI/0.2"

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            return self._send_json({"ok": True, "today": date.today().isoformat()})
        if parsed.path == "/api/tracked":
            return self._handle_tracked()
        if parsed.path.startswith("/api/bars/"):
            return self._handle_bars(parsed.path, parsed.query)
        if self.static_root is not None:
            return self._handle_static(parsed.path)
        self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)

    def log_message(self, format: str, *args: Any) -> None:
        return

    @property
    def tracked_service(self) -> TrackedSymbolsService:
        return self.server.tracked_service  # type: ignore[attr-defined]

    @property
    def static_root(self) -> Path | None:
        return getattr(self.server, "static_root", None)

    def _handle_tracked(self) -> None:
        items = self.tracked_service.list_tracked_symbols()
        self._send_json({"items": items})

    def _handle_bars(self, path: str, query: str) -> None:
        symbol = path.rsplit("/", 1)[-1].strip().upper()
        limit_raw = "180"
        if query:
            for item in query.split("&"):
                key, _, value = item.partition("=")
                if key == "limit":
                    limit_raw = value
                    break
        try:
            limit = max(1, min(int(limit_raw), 1000))
            payload = self.tracked_service.load_daily_bars(symbol, limit=limit)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return
        if not payload["bars"]:
            self._send_json({"error": f"no daily bars found for {symbol}"}, status=HTTPStatus.NOT_FOUND)
            return
        self._send_json(payload)

    def _handle_static(self, path: str) -> None:
        static_root = self.static_root
        if static_root is None:
            self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)
            return

        target = resolve_static_file(static_root, path)
        if target is None or not target.exists():
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        content = target.read_bytes()
        content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in TEXT_LIKE_CONTENT_TYPES:
            content_type = f"{content_type}; charset=utf-8"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _send_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")


def run_web_server(
    config: dict,
    host: str = "127.0.0.1",
    port: int = 8000,
    static_dir: str | None = None,
) -> None:
    service_config = config.get("service", {})
    intraday_config = service_config.get("intraday", {})
    strategy_config = config.get("strategy", {})
    tracked_service = TrackedSymbolsService(
        candidate_pool_path=service_config.get("candidate_pool_path") or config["selector"]["csv_path"],
        portfolio_path=config["paths"]["portfolio"],
        offline_root=intraday_config.get("offline_root", "data/offline"),
        entry_window=int(strategy_config.get("entry_window", 55)),
        exit_window=int(strategy_config.get("exit_window", 20)),
    )
    static_root = resolve_static_root(static_dir)

    server = ThreadingHTTPServer((host, port), WebAppRequestHandler)
    server.tracked_service = tracked_service  # type: ignore[attr-defined]
    server.static_root = static_root  # type: ignore[attr-defined]
    if static_root is not None:
        print(f"Web app running at http://{host}:{port} serving {static_root}")
    else:
        print(f"Web API running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
