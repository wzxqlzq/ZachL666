from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from models import StockCandidate


@dataclass(frozen=True)
class BacktestConfig:
    initial_cash: float
    entry_window: int
    exit_window: int
    atr_window: int
    risk_per_trade: float
    lot_size: int = 100
    stop_atr_multiple: float = 2.0
    commission_rate: float = 0.0
    slippage_bps: float = 0.0


@dataclass
class BacktestPosition:
    symbol: str
    name: str
    shares: int
    entry_signal_date: date
    entry_date: date
    entry_price: float
    entry_value: float
    entry_commission: float
    entry_reason: str
    stop_loss: float | None = None
    atr: float | None = None
    risk_amount: float | None = None


@dataclass(frozen=True)
class PendingOrder:
    symbol: str
    name: str
    action: str
    signal_date: date
    signal_price: float
    reason: str
    risk_note: str
    equity_snapshot: float
    atr: float | None = None
    stop_loss: float | None = None
    risk_amount: float | None = None


@dataclass(frozen=True)
class ExecutedTrade:
    symbol: str
    name: str
    status: str
    entry_signal_date: date
    entry_date: date
    entry_price: float
    shares: int
    entry_reason: str
    exit_signal_date: date | None = None
    exit_date: date | None = None
    exit_price: float | None = None
    exit_reason: str | None = None
    gross_pnl: float | None = None
    net_pnl: float | None = None
    return_pct: float | None = None
    holding_days: int | None = None
    total_commission: float = 0.0
    latest_date: date | None = None
    latest_price: float | None = None


@dataclass(frozen=True)
class EquityPoint:
    trade_date: date
    cash: float
    market_value: float
    total_equity: float
    drawdown: float = 0.0


@dataclass(frozen=True)
class PeriodReturn:
    period: str
    start_equity: float
    end_equity: float
    return_pct: float


@dataclass
class BacktestResult:
    config: BacktestConfig
    symbols: list[StockCandidate]
    trades: list[ExecutedTrade]
    equity_curve: list[EquityPoint]
    monthly_returns: list[PeriodReturn]
    yearly_returns: list[PeriodReturn]
    summary: dict[str, int | float | None]
    missing_symbols: list[str] = field(default_factory=list)
    too_short_symbols: list[str] = field(default_factory=list)
    dropped_orders: list[str] = field(default_factory=list)
