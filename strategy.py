from datetime import datetime, timedelta

from models import Bar, Position, Quote, Signal, StockCandidate
from position_sizing import AtrPositionSizer, PositionSize
from turtle_rules import evaluate_turtle_signal, has_strategy_position


class TurtleStrategyEngine:
    def __init__(
        self,
        entry_window: int,
        exit_window: int,
        atr_window: int,
        risk_per_trade: float,
        confirm_minutes: int = 5,
        account_equity: float = 1_000_000,
        lot_size: int = 100,
        stop_atr_multiple: float = 2.0,
    ):
        self.entry_window = entry_window
        self.exit_window = exit_window
        self.atr_window = atr_window
        self.risk_per_trade = risk_per_trade
        self.confirm_delay = timedelta(minutes=confirm_minutes)
        self.position_sizer = AtrPositionSizer(
            account_equity=account_equity,
            risk_per_trade=risk_per_trade,
            lot_size=lot_size,
            stop_atr_multiple=stop_atr_multiple,
        )
        self._pending: dict[tuple[str, str], datetime] = {}
        self._emitted: set[str] = set()

    def on_quote(
        self,
        candidate: StockCandidate,
        daily_bars: list[Bar],
        quote: Quote,
        position: Position,
    ) -> list[Signal]:
        completed_bars = sorted(
            [bar for bar in daily_bars if bar.trade_date < quote.timestamp.date()],
            key=lambda bar: bar.trade_date,
        )
        has_position = has_strategy_position(position)
        decision = evaluate_turtle_signal(
            completed_bars=completed_bars,
            quote_price=quote.price,
            position=position,
            entry_window=self.entry_window,
            exit_window=self.exit_window,
            atr_window=self.atr_window,
            position_sizer=self.position_sizer,
        )
        if decision is None:
            if has_position:
                self._pending.pop((candidate.symbol, "SELL"), None)
            else:
                self._pending.pop((candidate.symbol, "BUY"), None)
            return []
        size = decision.size
        return self._confirm_or_wait(
            symbol=candidate.symbol,
            action=decision.action,
            quote=quote,
            reason=decision.reason,
            risk_note=decision.risk_note,
            size=size,
        )

    def _confirm_or_wait(
        self,
        symbol: str,
        action: str,
        quote: Quote,
        reason: str,
        risk_note: str,
        size: PositionSize | None = None,
    ) -> list[Signal]:
        pending_key = (symbol, action)
        emitted_key = f"{quote.timestamp.date().isoformat()}:{symbol}:{action}"
        if emitted_key in self._emitted:
            return []

        if self.confirm_delay <= timedelta(0):
            return self._emit_signal(symbol, action, quote, reason, risk_note, pending_key, size)

        first_seen = self._pending.get(pending_key)
        if first_seen is None:
            self._pending[pending_key] = quote.timestamp
            return []

        if quote.timestamp - first_seen < self.confirm_delay:
            return []

        return self._emit_signal(symbol, action, quote, reason, risk_note, pending_key, size)

    def _emit_signal(
        self,
        symbol: str,
        action: str,
        quote: Quote,
        reason: str,
        risk_note: str,
        pending_key: tuple[str, str],
        size: PositionSize | None,
    ) -> list[Signal]:
        signal = Signal(
            symbol=symbol,
            action=action,
            trade_date=quote.timestamp.date(),
            price=quote.price,
            reason=reason,
            risk_note=risk_note,
            confirmed_at=quote.timestamp,
            suggested_shares=size.shares if size else None,
            suggested_notional=size.notional if size else None,
            atr=size.atr if size else None,
            stop_loss=size.stop_loss if size else None,
            risk_amount=size.risk_amount if size else None,
        )
        self._emitted.add(signal.key)
        self._pending.pop(pending_key, None)
        return [signal]


TurtleStrategy = TurtleStrategyEngine
