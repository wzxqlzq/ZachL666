from __future__ import annotations

from interfaces import MarketDataProvider, StockSelector
from stock_selector import CsvStockSelector, MovingAverageGuardRuleBasedStockSelector, RuleBasedStockSelector


class SelectorConfigError(ValueError):
    pass


def build_inline_selector_settings(
    selector_type: str,
    selector_config: dict[str, object],
    *,
    profile_name: str = "default",
) -> dict[str, object]:
    return {
        "active_profile": profile_name,
        "profiles": {
            profile_name: {
                "type": selector_type,
                "config": selector_config,
            }
        },
    }


def resolve_selector_profile(
    selector_settings: dict[str, object],
    profile_name: str | None = None,
) -> tuple[str, dict[str, object]]:
    active_profile = profile_name or str(selector_settings.get("active_profile") or "").strip()
    if not active_profile:
        raise SelectorConfigError("selector.active_profile is required")

    profiles = selector_settings.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        raise SelectorConfigError("selector.profiles must be a non-empty object")

    profile = profiles.get(active_profile)
    if not isinstance(profile, dict):
        raise SelectorConfigError(f"selector profile not found: {active_profile}")
    return active_profile, profile


def build_selector_from_config(
    config: dict,
    *,
    market_data: MarketDataProvider | None = None,
    profile_name: str | None = None,
    eligible_symbols: set[str] | None = None,
    universe_csv_path: str | None = None,
    csv_path: str | None = None,
    market_cap_provider=None,
) -> StockSelector:
    return build_selector_from_settings(
        config.get("selector", {}),
        market_data=market_data,
        profile_name=profile_name,
        eligible_symbols=eligible_symbols,
        universe_csv_path=universe_csv_path,
        csv_path=csv_path,
        market_cap_provider=market_cap_provider,
    )


def build_selector_from_settings(
    selector_settings: dict[str, object],
    *,
    market_data: MarketDataProvider | None = None,
    profile_name: str | None = None,
    eligible_symbols: set[str] | None = None,
    universe_csv_path: str | None = None,
    csv_path: str | None = None,
    market_cap_provider=None,
) -> StockSelector:
    active_profile, profile = resolve_selector_profile(selector_settings, profile_name=profile_name)
    return build_selector_from_definition(
        profile,
        market_data=market_data,
        eligible_symbols=eligible_symbols,
        universe_csv_path=universe_csv_path,
        csv_path=csv_path,
        market_cap_provider=market_cap_provider,
        profile_name=active_profile,
    )


def build_selector_from_definition(
    definition: dict[str, object],
    *,
    market_data: MarketDataProvider | None = None,
    eligible_symbols: set[str] | None = None,
    universe_csv_path: str | None = None,
    csv_path: str | None = None,
    market_cap_provider=None,
    profile_name: str = "<inline>",
) -> StockSelector:
    selector_type = str(definition.get("type") or "").strip()
    if not selector_type:
        raise SelectorConfigError(f"selector profile {profile_name!r} is missing type")

    raw_config = definition.get("config", {})
    if not isinstance(raw_config, dict):
        raise SelectorConfigError(f"selector profile {profile_name!r} config must be an object")
    selector_config = dict(raw_config)

    builder = _SELECTOR_BUILDERS.get(selector_type)
    if builder is None:
        raise SelectorConfigError(f"unsupported selector type: {selector_type}")
    return builder(
        selector_config,
        market_data=market_data,
        eligible_symbols=eligible_symbols,
        universe_csv_path=universe_csv_path,
        csv_path=csv_path,
        market_cap_provider=market_cap_provider,
        profile_name=profile_name,
    )


def _build_csv_selector(
    selector_config: dict[str, object],
    *,
    market_data: MarketDataProvider | None,
    eligible_symbols: set[str] | None,
    universe_csv_path: str | None,
    csv_path: str | None,
    market_cap_provider,
    profile_name: str,
) -> StockSelector:
    del market_data, eligible_symbols, universe_csv_path, market_cap_provider, profile_name
    resolved_csv_path = csv_path or _optional_str(selector_config, "csv_path")
    if not resolved_csv_path:
        raise SelectorConfigError("csv selector requires csv_path")
    return CsvStockSelector(resolved_csv_path)


def _build_rule_based_selector(
    selector_config: dict[str, object],
    *,
    market_data: MarketDataProvider | None,
    eligible_symbols: set[str] | None,
    universe_csv_path: str | None,
    csv_path: str | None,
    market_cap_provider,
    profile_name: str,
) -> StockSelector:
    del csv_path
    if market_data is None:
        raise SelectorConfigError(f"selector profile {profile_name!r} type 'rule_based' requires market_data")
    resolved_universe_path = universe_csv_path or _optional_str(selector_config, "universe_csv_path")
    if not resolved_universe_path:
        raise SelectorConfigError("rule_based selector requires universe_csv_path")
    return _build_rule_based_selector_class(
        RuleBasedStockSelector,
        selector_config,
        resolved_universe_path=resolved_universe_path,
        market_data=market_data,
        eligible_symbols=eligible_symbols,
        market_cap_provider=market_cap_provider,
    )


def _build_rule_based_ma_guard_selector(
    selector_config: dict[str, object],
    *,
    market_data: MarketDataProvider | None,
    eligible_symbols: set[str] | None,
    universe_csv_path: str | None,
    csv_path: str | None,
    market_cap_provider,
    profile_name: str,
) -> StockSelector:
    del csv_path
    if market_data is None:
        raise SelectorConfigError(f"selector profile {profile_name!r} type 'rule_based_ma_guard' requires market_data")
    resolved_universe_path = universe_csv_path or _optional_str(selector_config, "universe_csv_path")
    if not resolved_universe_path:
        raise SelectorConfigError("rule_based_ma_guard selector requires universe_csv_path")
    return _build_rule_based_selector_class(
        MovingAverageGuardRuleBasedStockSelector,
        selector_config,
        resolved_universe_path=resolved_universe_path,
        market_data=market_data,
        eligible_symbols=eligible_symbols,
        market_cap_provider=market_cap_provider,
    )


def _build_rule_based_selector_class(
    selector_class,
    selector_config: dict[str, object],
    *,
    resolved_universe_path: str,
    market_data: MarketDataProvider,
    eligible_symbols: set[str] | None,
    market_cap_provider,
) -> StockSelector:
    return selector_class(
        universe_csv_path=resolved_universe_path,
        market_data=market_data,
        min_avg_amount_20=float(selector_config.get("min_avg_amount_20", 500_000_000)),
        min_atr_ratio=float(selector_config.get("min_atr_ratio", 0.03)),
        max_atr_ratio=float(selector_config.get("max_atr_ratio", 0.07)),
        min_market_cap=float(selector_config.get("min_market_cap", 20_000_000_000)),
        eligible_symbols=eligible_symbols,
        market_cap_provider=market_cap_provider,
    )


def _optional_str(config: dict[str, object], key: str) -> str | None:
    value = str(config.get(key) or "").strip()
    return value or None


_SELECTOR_BUILDERS = {
    "csv": _build_csv_selector,
    "rule_based": _build_rule_based_selector,
    "rule_based_ma_guard": _build_rule_based_ma_guard_selector,
}
