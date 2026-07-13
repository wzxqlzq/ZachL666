def parse_market_cap_value(raw: object) -> float:
    text = str(raw or "").strip().replace(",", "")
    if not text or text.lower() in {"-", "--", "none", "null", "nan", "n/a"}:
        return 0.0
    try:
        value = float(text)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if value != value else value


def market_cap_value(row: dict[str, str]) -> float:
    raw = row.get("market_cap") or row.get("total_market_cap") or "0"
    return parse_market_cap_value(raw)
