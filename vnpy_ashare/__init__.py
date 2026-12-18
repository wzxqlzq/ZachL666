"""A-share weekly selection and turtle alert extension for vn.py 4.4.0."""

from .app import AshareTurtleApp
from .base import (
    AlertOrderRequest,
    AlertResultData,
    AlertStatus,
    CandidateData,
    FactorResult,
    PositionState,
    SelectionSnapshot,
    SignalData,
    UniverseData,
)
from .datafeed import AshareDatafeed, Datafeed
from .engine import AshareTurtleEngine
from .gateway import AshareMarketGateway, EmailAlertGateway
from .template import FactorTemplate, SelectorTemplate, SignalStrategyTemplate

__all__ = [
    "AlertOrderRequest",
    "AlertResultData",
    "AlertStatus",
    "AshareDatafeed",
    "AshareMarketGateway",
    "AshareTurtleApp",
    "AshareTurtleEngine",
    "CandidateData",
    "Datafeed",
    "EmailAlertGateway",
    "FactorResult",
    "FactorTemplate",
    "PositionState",
    "SelectionSnapshot",
    "SelectorTemplate",
    "SignalData",
    "SignalStrategyTemplate",
    "UniverseData",
]
