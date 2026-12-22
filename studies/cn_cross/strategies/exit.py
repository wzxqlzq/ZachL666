"""Cash, fixed stop, ATR sizing and entry remain in the public Turtle engine."""

from vnpy_research.strategies import Turtle


class TenPercent(Turtle):
    def __init__(self, config, events):
        super().__init__(config)
        self.events = events
        self.state = {}

    def on_bar(self, context):
        symbol = context.bar.vt_symbol
        if not context.shares:
            self.state.pop(symbol, None)
        signal = super().on_bar(context)
        if signal and signal.side == "SELL":
            self.state.pop(symbol, None)
        return signal

    def trigger(self, daily, context):
        if not context.shares:
            return super().trigger(daily, context)
        bar = context.bar
        day, symbol = context.closed_at.date(), bar.vt_symbol
        previous, peak, floor = self.state.get(symbol, (day, 0.0, 0.0))
        for action in self.events.get(symbol, ()):
            if previous < action.ex <= day:
                peak = round(peak * action.multiplier, 10)
                floor = round(floor * action.multiplier, 10)
        peak = max(peak, bar.high_price)
        floor = max(floor, 0.90 * peak)
        self.state[symbol] = day, peak, floor
        if bar.close_price <= floor:
            return "percent_trail", floor
        return None
