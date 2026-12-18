"""Application configuration and one-time legacy conversion."""

from copy import deepcopy
import json
import os
from pathlib import Path
from typing import Any

from vnpy.trader.utility import TEMP_DIR


APP_SETTING_FILENAME = "ashare_turtle_setting.json"

DEFAULT_APP_SETTINGS: dict[str, Any] = {
    "timezone": "Asia/Shanghai",
    "market_data": {
        "history_provider": "akshare",
        "quote_provider": "akshare",
        "fallback_provider": "eastmoney",
        "daily_csv_path": "",
        "offline_root": "",
        "lookback_days": 500,
        "adjust": "qfq",
        "timeout": 30,
        "history_source": "auto",
    },
    "universe": {
        "provider": "akshare",
        "market_cap_provider": "eastmoney",
        "fallback_provider": "tencent",
        "page_size": 100,
        "csv_path": "",
        "offline_root": "",
    },
    "selection": {
        "class_name": "RuleBasedTurtleSelector",
        "selector_name": "rule_based",
        "weekday": 6,
        "time": "00:30",
        "notify": False,
        "output_dir": "selection_outputs",
        "csv_path": "",
        "min_avg_amount_20": 500_000_000,
        "min_atr_ratio": 0.03,
        "max_atr_ratio": 0.07,
        "min_market_cap": 20_000_000_000,
    },
    "strategy": {
        "class_name": "TurtleSignalStrategy",
        "strategy_name": "turtle",
        "entry_window": 55,
        "exit_window": 20,
        "atr_window": 20,
        "account_equity": 1_000_000,
        "risk_per_trade": 0.01,
        "confirm_minutes": 0,
        "lot_size": 100,
        "stop_atr_multiple": 2.0,
    },
    "service": {
        "quote_interval_seconds": 60,
        "sessions": ["09:30-11:30", "13:00-15:00"],
        "database_ready_min_symbols": 1,
        "bootstrap_workers": 6,
    },
    "email_gateway": {
        "dry_run": False,
        "orders_dir": "orders",
    },
}


def deep_merge(base: dict, override: dict) -> dict:
    result = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_app_settings(path: Path | None = None) -> dict[str, Any]:
    target = path or TEMP_DIR.joinpath(APP_SETTING_FILENAME)
    if not target.exists():
        return deepcopy(DEFAULT_APP_SETTINGS)
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"App setting must be a JSON object: {target}")
    return deep_merge(DEFAULT_APP_SETTINGS, data)


def save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def _load_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, raw_value = line.split("=", 1)
        value = raw_value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key.strip()] = value
    return values


def migrate_legacy_config(
    legacy_root: Path, output_dir: Path | None = None
) -> tuple[Path, Path]:
    """Convert configuration only; legacy data and state are intentionally ignored."""

    target_dir = output_dir or TEMP_DIR
    defaults = _load_json(legacy_root.joinpath("config.example.json"))
    local = _load_json(legacy_root.joinpath("config.json"))
    legacy = deep_merge(defaults, local)
    dotenv = _load_dotenv(legacy_root.joinpath(".env"))

    market = legacy.get("market_data", {})
    service = legacy.get("service", {})
    weekly = service.get("weekly_selection", {})
    intraday = service.get("intraday", {})
    selector = legacy.get("selector", {})
    active_profile = selector.get("active_profile", "rule_based")
    profile = (selector.get("profiles", {}) or {}).get(active_profile, {})
    profile_config = profile.get("config", {}) if isinstance(profile, dict) else {}
    # The project has used both profile-based and older flat selector settings.
    # Values explicitly present in config.json must win over example-file profiles.
    local_selector = local.get("selector", {})
    direct_provider = local_selector.get("provider")
    selector_type = direct_provider or (
        profile.get("type") if isinstance(profile, dict) else None
    )
    selector_name = direct_provider or active_profile

    def selector_value(name: str, default: object) -> object:
        if name in local_selector:
            return local_selector[name]
        return profile_config.get(name, selector.get(name, default))

    app_override = {
        "timezone": (legacy.get("run", {}) or {}).get(
            "timezone", DEFAULT_APP_SETTINGS["timezone"]
        ),
        "market_data": {
            "history_provider": weekly.get(
                "provider", market.get("provider", "akshare")
            ),
            "quote_provider": intraday.get(
                "quote_provider", market.get("provider", "akshare")
            ),
            "fallback_provider": weekly.get("fallback", "eastmoney"),
            "daily_csv_path": market.get("daily_csv_path", ""),
            "offline_root": intraday.get("offline_root", ""),
            "lookback_days": max(int(market.get("lookback_days", 220)), 500),
            "adjust": market.get("adjust", "qfq"),
            "timeout": weekly.get("akshare_timeout", market.get("timeout", 30)),
            "history_source": weekly.get(
                "akshare_history_source", market.get("history_source", "auto")
            ),
        },
        "universe": {
            "provider": weekly.get("universe_provider", "akshare"),
            "market_cap_provider": weekly.get("market_cap_provider", "eastmoney"),
            "fallback_provider": weekly.get("market_cap_fallback", "tencent"),
            "page_size": weekly.get("market_cap_page_size", 100),
            "csv_path": selector_value("universe_csv_path", ""),
        },
        "selection": {
            "class_name": {
                "csv": "CsvSelector",
                "rule_based_ma_guard": "MovingAverageGuardTurtleSelector",
            }.get(str(selector_type), "RuleBasedTurtleSelector"),
            "selector_name": selector_name,
            "weekday": weekly.get("weekday", 6),
            "time": weekly.get("time", "00:30"),
            "notify": weekly.get("notify_selection", False),
            "output_dir": weekly.get("output_dir", "selection_outputs"),
            "min_avg_amount_20": selector_value("min_avg_amount_20", 500_000_000),
            "min_atr_ratio": selector_value("min_atr_ratio", 0.03),
            "max_atr_ratio": selector_value("max_atr_ratio", 0.07),
            "min_market_cap": selector_value("min_market_cap", 20_000_000_000),
            "csv_path": selector_value("csv_path", ""),
        },
        "strategy": legacy.get("strategy", {}),
        "service": {
            "quote_interval_seconds": intraday.get("interval_seconds", 60),
            "sessions": intraday.get("sessions", ["09:30-11:30", "13:00-15:00"]),
            "bootstrap_workers": weekly.get("bar_workers", weekly.get("workers", 6)),
        },
        "email_gateway": {
            "orders_dir": (legacy.get("paths", {}) or {}).get("orders_dir", "orders"),
        },
    }
    app_settings = deep_merge(DEFAULT_APP_SETTINGS, app_override)

    email = legacy.get("email", {})
    smtp_host = dotenv.get(
        "SMTP_HOST", os.environ.get("SMTP_HOST", email.get("smtp_host", ""))
    )
    smtp_port = dotenv.get(
        "SMTP_PORT", os.environ.get("SMTP_PORT", email.get("smtp_port", 465))
    )
    username = dotenv.get(
        "SMTP_USERNAME", os.environ.get("SMTP_USERNAME", email.get("username", ""))
    )
    password = dotenv.get(
        "SMTP_PASSWORD", os.environ.get("SMTP_PASSWORD", email.get("password", ""))
    )
    sender = dotenv.get(
        "SMTP_SENDER", os.environ.get("SMTP_SENDER", email.get("sender", ""))
    )
    recipients_value: str | list = dotenv.get(
        "SMTP_RECIPIENTS",
        os.environ.get("SMTP_RECIPIENTS", email.get("recipients", [])),
    )
    if isinstance(recipients_value, list):
        receiver = ", ".join(str(item) for item in recipients_value)
    else:
        receiver = str(recipients_value)

    vt_path = target_dir.joinpath("vt_setting.json")
    vt_settings = _load_json(vt_path)
    vt_settings.update(
        {
            "database.name": "sqlite",
            "database.database": "database.db",
            "database.timezone": "Asia/Shanghai",
            "datafeed.name": "ashare",
            "email.server": smtp_host,
            "email.port": int(smtp_port),
            "email.username": username,
            "email.password": password,
            "email.sender": sender,
            "email.receiver": receiver,
        }
    )
    app_path = target_dir.joinpath(APP_SETTING_FILENAME)
    save_json(vt_path, vt_settings)
    save_json(app_path, app_settings)
    return vt_path, app_path
