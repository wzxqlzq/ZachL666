"""Extension templates and runtime class discovery."""

from abc import ABC, abstractmethod
from datetime import date
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from typing import TypeVar

from vnpy.trader.object import BarData, TickData

from .base import (
    FactorResult,
    PositionState,
    SelectionContext,
    SelectionSnapshot,
    SignalData,
    UniverseData,
)


class ConfigurableTemplate:
    """Apply JSON settings to declared class attributes."""

    parameters: tuple[str, ...] = ()

    def __init__(self, setting: dict | None = None) -> None:
        for name, value in (setting or {}).items():
            if name in self.parameters:
                setattr(self, name, value)


class FactorTemplate(ConfigurableTemplate, ABC):
    """Base class for reusable selection factors."""

    factor_name = "Factor"

    @abstractmethod
    def evaluate(
        self,
        record: UniverseData,
        bars: list[BarData],
        as_of: date,
    ) -> FactorResult:
        """Evaluate one security."""


class SelectorTemplate(ConfigurableTemplate, ABC):
    """Base class for weekly cross-sectional selectors."""

    selector_name = "Selector"

    @abstractmethod
    def select(self, as_of: date, context: SelectionContext) -> SelectionSnapshot:
        """Return a complete, atomic selection snapshot."""


class SignalStrategyTemplate(ConfigurableTemplate, ABC):
    """Base class for event-driven signal strategies."""

    strategy_name = "Strategy"

    @abstractmethod
    def on_tick(
        self,
        tick: TickData,
        completed_bars: list[BarData],
        state: PositionState,
    ) -> list[SignalData]:
        """Generate zero or more signals for a tick."""


TemplateType = TypeVar("TemplateType", bound=ConfigurableTemplate)


def discover_classes(
    folder: Path, base_class: type[TemplateType]
) -> dict[str, type[TemplateType]]:
    """Load user extension classes from an app-specific runtime folder."""

    classes: dict[str, type[TemplateType]] = {}
    if not folder.exists():
        return classes

    for path in sorted(folder.glob("*.py")):
        if path.name.startswith("_"):
            continue
        module_name = f"vnpy_ashare_user_{folder.name}_{path.stem}"
        spec = spec_from_file_location(module_name, path)
        if spec is None or spec.loader is None:
            continue
        module = module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        for value in vars(module).values():
            if (
                isinstance(value, type)
                and issubclass(value, base_class)
                and value is not base_class
                and value.__module__ == module_name
            ):
                classes[value.__name__] = value
    return classes
