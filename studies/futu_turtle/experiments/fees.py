"""Futu HK US equities, one fill per order, with a separate slippage model."""

import math


def fees(date_, qty, notional, side, plan="fixed", prior=0):
    # Cents rounded up per fee component for a conservative approximation.
    up = lambda x: math.ceil(x * 100 - 1e-9) / 100
    cap = notional * 0.005
    com = max(0.99, min(cap, qty * 0.0049)) if plan != "waiver" else 0.0
    platform = qty * 0.005
    if plan == "tiered":
        start = prior
        TIERS = [
            (500, 0.01),
            (1000, 0.008),
            (5000, 0.007),
            (10000, 0.006),
            (50000, 0.0055),
            (200000, 0.005),
            (500000, 0.0045),
            (1000000, 0.004),
            (5000000, 0.0035),
            (math.inf, 0.003),
        ]
        platform = 0.0
        lower = 0
        # Apply marginal monthly tiers across orders and across level breaks.
        for hi, rate in TIERS:
            platform += max(0, min(start + qty, hi) - max(start, lower)) * rate
            lower = hi
    platform = max(1.0, min(cap, platform))
    sale = side == "SELL"
    d = date_.isoformat()
    sec_rate = 0.0000278 if d < "2025-05-14" else (0 if d < "2026-04-04" else 0.0000206)
    sec = max(0.01, notional * sec_rate) if sale and sec_rate else 0.0
    result = dict(
        commission=up(com),
        platform=up(platform),
        settlement=up(0.003 * qty),
        sec=up(sec),
        cat=up(0.000003 * qty),
        taf=0.0,
    )
    if plan == "taf" and sale:
        rate, maximum = (0.000166, 8.30) if d < "2026-01-01" else (0.000195, 9.79)
        result["taf"] = up(min(maximum, max(0.01, qty * rate)))
    if plan == "free":
        result = {k: 0.0 for k in result}
    return result
