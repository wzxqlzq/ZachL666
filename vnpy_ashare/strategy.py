"""Event-driven turtle signal strategy preserving the legacy trigger semantics."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from math import floor

from vnpy.trader.constant import Direction, Offset
from vnpy.trader.object import BarData, TickData

from .base import PositionState, SignalData
from .factors import calculate_atr
from .template import SignalStrategyTemplate


@dataclass(frozen=True)
class PositionSize:
    atr: float
    risk_amount: float
    shares: int
    notional: float
    stop_loss: float


@dataclass(frozen=True)
class TurtleDecision:
    direction: Direction
    offset: Offset
    reason: str
    risk_note: str
    size: PositionSize | None = None


class TurtleSignalStrategy(SignalStrategyTemplate):
    strategy_name = "turtle"
    entry_window: int = 55
    exit_window: int = 20
    atr_window: int = 20
    account_equity: float = 1_000_000
    risk_per_trade: float = 0.01
    confirm_minutes: int = 0
    lot_size: int = 100
    stop_atr_multiple: float = 2.0
    parameters = (
        "strategy_name",
        "entry_window",
        "exit_window",
        "atr_window",
        "account_equity",
        "risk_per_trade",
        "confirm_minutes",
        "lot_size",
        "stop_atr_multiple",
    )

    def __init__(self, setting: dict | None = None) -> None:
        super().__init__(setting)
        self._pending: dict[tuple[str, str], datetime] = {}
        self._emitted: set[str] = set()

    def release_signal(self, signal_key: str) -> None:
        """Allow a failed or dry-run alert to be evaluated again."""

        self._emitted.discard(signal_key)

    def on_tick(
        self,
        tick: TickData,
        completed_bars: list[BarData],
        state: PositionState,
    ) -> list[SignalData]:
        completed = sorted(
            [
                bar
                for bar in completed_bars
                if bar.datetime.date() < tick.datetime.date()
            ],
            key=lambda item: item.datetime,
        )
        decision = self.evaluate(completed, tick.last_price, state)
        active_action = "SELL" if state.is_long else "BUY"
        if decision is None:
            self._pending.pop((tick.vt_symbol, active_action), None)
            return []

        action = "BUY" if decision.offset == Offset.OPEN else "SELL"
        pending_key = (tick.vt_symbol, action)
        emitted_key = f"{self.strategy_name}:{tick.datetime.date().isoformat()}:{tick.vt_symbol}:{action}"
        if emitted_key in self._emitted:
            return []

        delay = timedelta(minutes=float(self.confirm_minutes))
        if delay > timedelta(0):
            first_seen = self._pending.get(pending_key)
            if first_seen is None:
                self._pending[pending_key] = tick.datetime
                return []
            if tick.datetime - first_seen < delay:
                return []

        signal = SignalData(
            strategy_name=self.strategy_name,
            symbol=tick.symbol,
            exchange=tick.exchange,
            datetime=tick.datetime,
            direction=decision.direction,
            offset=decision.offset,
            price=tick.last_price,
            reason=decision.reason,
            risk_note=decision.risk_note,
            suggested_volume=decision.size.shares if decision.size else None,
            suggested_notional=decision.size.notional if decision.size else None,
            atr=decision.size.atr if decision.size else None,
            stop_loss=decision.size.stop_loss if decision.size else None,
            risk_amount=decision.size.risk_amount if decision.size else None,
        )
        self._emitted.add(signal.key)
        self._pending.pop(pending_key, None)
        return [signal]

    def evaluate(
        self,
        completed_bars: list[BarData],
        quote_price: float,
        position: PositionState,
    ) -> TurtleDecision | None:
        required = max(
            int(self.entry_window), int(self.exit_window), int(self.atr_window) + 1
        )
        if len(completed_bars) < required or quote_price <= 0:
            return None

        entry_high = max(
            bar.high_price for bar in completed_bars[-int(self.entry_window) :]
        )
        exit_low = min(
            bar.low_price for bar in completed_bars[-int(self.exit_window) :]
        )
        atr = calculate_atr(
            completed_bars[-(int(self.atr_window) + 1) :], int(self.atr_window)
        )

        if not position.is_long:
            if quote_price <= entry_high:
                return None
            size = self._size(quote_price, atr)
            return TurtleDecision(
                direction=Direction.LONG,
                offset=Offset.OPEN,
                reason=f"Breakout above {self.entry_window}-day high {entry_high:.2f}",
                risk_note=(
                    f"Review manually. Suggested shares: {size.shares}. "
                    f"ATR{self.atr_window}: {size.atr:.2f}. Stop loss: {size.stop_loss:.2f}. "
                    f"Risk amount target: {size.risk_amount:.2f}."
                ),
                size=size,
            )

        exit_triggered = quote_price < exit_low
        stop_triggered = (
            position.stop_loss is not None and quote_price <= position.stop_loss
        )
        if not exit_triggered and not stop_triggered:
            return None
        reasons: list[str] = []
        if exit_triggered:
            reasons.append(f"Breakdown below {self.exit_window}-day low {exit_low:.2f}")
        if stop_triggered:
            reasons.append(f"Hit fixed stop loss {position.stop_loss:.2f}")
        return TurtleDecision(
            direction=Direction.SHORT,
            offset=Offset.CLOSE,
            reason="; ".join(reasons),
            risk_note=f"Current position: {position.shares} shares. Confirm T+1 availability manually.",
        )

    def _size(self, price: float, atr: float) -> PositionSize:
        if price <= 0 or atr <= 0:
            raise ValueError("price and ATR must be greater than zero")
        if self.account_equity <= 0 or self.risk_per_trade <= 0 or self.lot_size <= 0:
            raise ValueError(
                "account equity, risk and lot size must be greater than zero"
            )
        risk_amount = float(self.account_equity) * float(self.risk_per_trade)
        risk_per_share = atr * float(self.stop_atr_multiple)
        raw_shares = risk_amount / risk_per_share
        shares = floor(raw_shares / int(self.lot_size)) * int(self.lot_size)
        return PositionSize(
            atr=atr,
            risk_amount=risk_amount,
            shares=shares,
            notional=shares * price,
            stop_loss=max(0.0, price - float(self.stop_atr_multiple) * atr),
        )


BUILTIN_STRATEGIES: dict[str, type[SignalStrategyTemplate]] = {
    TurtleSignalStrategy.__name__: TurtleSignalStrategy,
}
