"""Public constants and data objects for the A-share turtle application."""

from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum

from vnpy.trader.constant import Direction, Exchange, Offset
from vnpy.trader.object import BarData, OrderRequest


APP_NAME = "AshareTurtle"
MARKET_GATEWAY_NAME = "ASHARE_MD"
EMAIL_GATEWAY_NAME = "EMAIL_ALERT"

EVENT_ASHARE_LOG = "eAshareLog"
EVENT_ASHARE_SELECTION = "eAshareSelection"
EVENT_ASHARE_SIGNAL = "eAshareSignal"
EVENT_ASHARE_ALERT = "eAshareAlert"


class AlertStatus(Enum):
    """Result of sending an alert-only order."""

    NEW = "NEW"
    DUPLICATE = "DUPLICATE"
    DRY_RUN = "DRY_RUN"
    FAILED = "FAILED"


@dataclass(frozen=True)
class UniverseData:
    """A-share security metadata used by selection factors."""

    symbol: str
    exchange: Exchange
    name: str = ""
    market_cap: float = 0
    status: str = ""
    updated_at: date | None = None

    @property
    def vt_symbol(self) -> str:
        return f"{self.symbol}.{self.exchange.value}"


@dataclass(frozen=True)
class CandidateData:
    """A selected security."""

    symbol: str
    exchange: Exchange
    name: str = ""
    reason: str = ""

    @property
    def vt_symbol(self) -> str:
        return f"{self.symbol}.{self.exchange.value}"


@dataclass(frozen=True)
class FactorResult:
    """One factor evaluation result."""

    factor_name: str
    passed: bool
    value: float | str | None = None
    reason: str = ""


@dataclass(frozen=True)
class SelectionSnapshot:
    """Atomic result of a selector run."""

    selector_name: str
    as_of: date
    before_trend_filter: tuple[CandidateData, ...]
    selected: tuple[CandidateData, ...]
    excluded_by_active_trend: tuple[CandidateData, ...]
    created_at: datetime


@dataclass(frozen=True)
class PositionState:
    """Strategy-side state; it is not a broker position or fill."""

    strategy_name: str
    symbol: str
    exchange: Exchange
    selector_name: str = ""
    status: str = "FLAT"
    shares: int = 0
    avg_cost: float = 0
    entry_date: date | None = None
    entry_price: float | None = None
    stop_loss: float | None = None
    updated_at: datetime | None = None

    @property
    def vt_symbol(self) -> str:
        return f"{self.symbol}.{self.exchange.value}"

    @property
    def is_long(self) -> bool:
        return self.shares > 0 or self.status.upper() == "LONG"


@dataclass(frozen=True)
class SignalData:
    """Strategy signal represented with vn.py direction and offset semantics."""

    strategy_name: str
    symbol: str
    exchange: Exchange
    datetime: datetime
    direction: Direction
    offset: Offset
    price: float
    reason: str
    selector_name: str = ""
    risk_note: str = ""
    suggested_volume: int | None = None
    suggested_notional: float | None = None
    atr: float | None = None
    stop_loss: float | None = None
    risk_amount: float | None = None

    @property
    def vt_symbol(self) -> str:
        return f"{self.symbol}.{self.exchange.value}"

    @property
    def action(self) -> str:
        if self.direction == Direction.LONG and self.offset == Offset.OPEN:
            return "BUY"
        if self.direction == Direction.SHORT and self.offset == Offset.CLOSE:
            return "SELL"
        return f"{self.direction.value}/{self.offset.value}"

    @property
    def key(self) -> str:
        return ":".join(
            [
                self.strategy_name,
                self.datetime.date().isoformat(),
                self.vt_symbol,
                self.action,
            ]
        )


@dataclass
class AlertOrderRequest(OrderRequest):
    """Order request carrying the metadata required by the email adapter."""

    signal_key: str = ""
    selector_name: str = ""
    strategy_name: str = ""
    signal_datetime: datetime | None = None
    reason: str = ""
    risk_note: str = ""
    suggested_notional: float | None = None
    atr: float | None = None
    stop_loss: float | None = None
    risk_amount: float | None = None


@dataclass(frozen=True)
class AlertResultData:
    """Completion event emitted by :class:`EmailAlertGateway`."""

    orderid: str
    signal_key: str
    strategy_name: str
    symbol: str
    exchange: Exchange
    status: AlertStatus
    datetime: datetime
    action: str
    price: float
    volume: float
    selector_name: str = ""
    reason: str = ""
    risk_note: str = ""
    stop_loss: float | None = None
    error: str = ""

    @property
    def vt_symbol(self) -> str:
        return f"{self.symbol}.{self.exchange.value}"


@dataclass(frozen=True)
class SelectionContext:
    """Inputs made available to selector extensions."""

    universe: tuple[UniverseData, ...]
    bars_by_symbol: dict[str, list[BarData]]
