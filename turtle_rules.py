from __future__ import annotations

from dataclasses import dataclass

from models import Bar, Position
from position_sizing import AtrPositionSizer, PositionSize


@dataclass(frozen=True)
class TurtleSignalDecision:
    action: str
    reason: str
    risk_note: str
    size: PositionSize | None = None


def required_turtle_history(entry_window: int, exit_window: int, atr_window: int) -> int:
    return max(entry_window, exit_window, atr_window + 1)


def has_strategy_position(position: Position) -> bool:
    return position.shares > 0 or position.strategy_status.upper() == "LONG"


def calculate_atr(bars: list[Bar], atr_window: int) -> float:
    true_ranges: list[float] = []
    for previous, current in zip(bars, bars[1:]):
        true_ranges.append(
            max(
                current.high - current.low,
                abs(current.high - previous.close),
                abs(current.low - previous.close),
            )
        )
    return sum(true_ranges[-atr_window:]) / atr_window


def evaluate_turtle_signal(
    *,
    completed_bars: list[Bar],
    quote_price: float,
    position: Position,
    entry_window: int,
    exit_window: int,
    atr_window: int,
    position_sizer: AtrPositionSizer,
) -> TurtleSignalDecision | None:
    if len(completed_bars) < required_turtle_history(entry_window, exit_window, atr_window):
        return None

    entry_high = max(bar.high for bar in completed_bars[-entry_window:])
    exit_low = min(bar.low for bar in completed_bars[-exit_window:])
    atr = calculate_atr(completed_bars[-(atr_window + 1) :], atr_window)

    if not has_strategy_position(position):
        if quote_price <= entry_high:
            return None
        size = position_sizer.size(quote_price, atr)
        return TurtleSignalDecision(
            action="BUY",
            reason=f"Breakout above {entry_window}-day high {entry_high:.2f}",
            risk_note=(
                f"Review manually. Suggested shares: {size.shares}. "
                f"ATR{atr_window}: {size.atr:.2f}. Stop loss: {size.stop_loss:.2f}. "
                f"Risk amount target: {size.risk_amount:.2f}."
            ),
            size=size,
        )

    stop_loss = position.strategy_stop_loss
    exit_low_triggered = quote_price < exit_low
    stop_loss_triggered = stop_loss is not None and quote_price <= stop_loss
    if not exit_low_triggered and not stop_loss_triggered:
        return None

    reasons = []
    if exit_low_triggered:
        reasons.append(f"Breakdown below {exit_window}-day low {exit_low:.2f}")
    if stop_loss_triggered:
        reasons.append(f"Hit fixed stop loss {stop_loss:.2f}")
    return TurtleSignalDecision(
        action="SELL",
        reason="; ".join(reasons),
        risk_note=f"Current position: {position.shares} shares. Confirm T+1 availability manually.",
    )
