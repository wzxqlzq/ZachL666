"""vn.py Datafeed implementation for the A-share provider chain."""

from collections.abc import Callable

from vnpy.trader.constant import Interval
from vnpy.trader.datafeed import BaseDatafeed
from vnpy.trader.object import BarData, HistoryRequest, TickData

from .config import load_app_settings
from .provider import MarketDataProvider, build_market_provider


class AshareDatafeed(BaseDatafeed):
    """Daily-only datafeed backed by AKShare/Eastmoney/CSV adapters."""

    def __init__(self, provider: MarketDataProvider | None = None) -> None:
        self.provider = provider
        self.inited = provider is not None

    def init(self, output: Callable = print) -> bool:
        if self.inited:
            return True
        try:
            self.provider = build_market_provider(load_app_settings())
            self.inited = True
            return True
        except Exception as exc:
            output(f"A-share datafeed initialization failed: {exc}")
            return False

    def query_bar_history(
        self,
        req: HistoryRequest,
        output: Callable = print,
    ) -> list[BarData]:
        if req.interval not in {None, Interval.DAILY}:
            output(f"A-share datafeed only supports daily bars, got {req.interval}")
            return []
        if not self.init(output) or self.provider is None:
            return []
        try:
            end = (req.end or req.start).date()
            return self.provider.load_bars(
                req.symbol,
                req.exchange,
                req.start.date(),
                end,
            )
        except Exception as exc:
            output(f"A-share history query failed for {req.vt_symbol}: {exc}")
            return []

    def query_tick_history(
        self,
        req: HistoryRequest,
        output: Callable = print,
    ) -> list[TickData]:
        output("A-share datafeed does not provide historical ticks")
        return []


Datafeed = AshareDatafeed
