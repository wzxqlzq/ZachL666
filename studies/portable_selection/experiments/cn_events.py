"""Reconcile non-PIT mainland price changes with archived and raw entitlements."""

from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date
from math import isclose
from pathlib import Path

from studies.manage import digest
from vnpy_research.data.actions import Action

from .common import dump, load, read


TOLERANCE = 0.011
NUMERIC = ("cash", "bonus", "transfer", "rights", "price")
DATES = ("payment", "listing", "subscribe")


def _pages(folder, kind, checksums):
    """Validate the frozen report page counts without retaining the whole report."""
    first = load(folder / f"{kind}_001.json")
    total = 0
    for i in range(1, first["pages"] + 1):
        path = folder / f"{kind}_{i:03}.json"
        page = first if i == 1 else load(path)
        checksums[path.name] = digest(path)
        if (page["pages"], page["count"]) != (first["pages"], first["count"]):
            raise ValueError(f"Changed report {path}")
        total += len(page["data"])
        yield from page["data"]
    if not total or total != first["count"]:
        raise ValueError(f"Incomplete {kind} report")


def _plan(kind, row):
    """Eastmoney distributions and placing ratios are per ten old shares."""

    def day(key):
        return (row.get(key) or "")[:10]

    record = day("EQUITY_RECORD_DATE")
    if kind == "rights":
        return dict(
            source="Eastmoney_raw_rights",
            record=record,
            rights=float(row["PLACING_RATIO"]) / 10,
            price=float(row["ISSUE_PRICE"]),
            subscribe=day("PAY_START_DATE"),
            listing=day("LISTING_DATE"),
        )
    if day("NOTICE_DATE") > record:
        raise ValueError("late_announcement")
    bonus = float(row.get("BONUS_RATIO") or 0)
    transfer = float(row.get("IT_RATIO") or 0)
    if row.get("BONUS_IT_RATIO") is not None and not isclose(
        bonus + transfer, float(row["BONUS_IT_RATIO"]), abs_tol=1e-6
    ):
        raise ValueError("inconsistent_stock_ratios")
    return dict(
        source="Eastmoney_raw",
        record=record,
        cash=float(row.get("PRETAX_BONUS_RMB") or 0) / 10,
        bonus=bonus / 10,
        transfer=transfer / 10,
    )


def _event(key, multiplier, row):
    symbol, ex = key
    amounts = {k: float(row.get(k) or 0) for k in NUMERIC}
    dates = {k: row.get(k) or "" for k in DATES}
    source = row["source"]
    for field, required in (
        ("payment", amounts["cash"]),
        ("listing", amounts["bonus"] + amounts["transfer"] + amounts["rights"]),
    ):
        # The legacy dividend file used ex day where actual dates were unavailable.
        if required and (
            not dates[field]
            or (source.split("+")[0] in {"Eastmoney", "Sina"} and dates[field] == ex)
        ):
            dates[field] = ex
            if f"+{field}_proxy" not in source:
                source += f"+{field}_proxy"
    action = Action(
        symbol,
        date.fromisoformat(row["record"]),
        date.fromisoformat(ex),
        float(multiplier),
        **amounts,
        **{k: date.fromisoformat(d) if d else None for k, d in dates.items()},
    )
    return action, {
        **{k: "" if v is None else str(v) for k, v in asdict(action).items()},
        "source": source,
    }


def _difference(action, change):
    implied = (float(change["prior"]) - action.cash + action.rights * action.price) / (
        1 + action.bonus + action.transfer + action.rights
    )
    return round(abs(implied - float(change["pc"])), 12)


def build(root: Path, ref: Path, data: Path, rights: Path, days, extra):
    """Return account events and price-only changes, both for extra symbols only."""
    symbols = set(extra) - {r["symbol"] for r in read(data / "CN_securities.csv")}
    if missing := symbols - {r["symbol"] for r in read(ref / "master.csv")}:
        raise ValueError(f"Unknown mainland securities {sorted(missing)}")
    calendar = set(days)

    def subset(filename):
        result = {}
        for r in read(ref / filename):
            key = r["symbol"], r["ex"]
            if key[0] not in symbols or key[1] not in calendar:
                continue
            if key in result:
                raise ValueError(f"Duplicate {filename} entry {key}")
            result[key] = r
        return result

    changes = subset("changes.csv")
    archived = subset("actions.csv")
    for key, c in changes.items():
        pc, prior = float(c["pc"]), float(c["prior"])
        if min(pc, prior) <= 0 or not isclose(
            float(c["multiplier"]), pc / prior, rel_tol=1e-10
        ):
            raise ValueError(f"Invalid reference multiplier {key}")

    checksums, plans = {}, defaultdict(list)
    no_change = []
    for kind in ("bonus", "rights"):
        for row in _pages(rights, kind, checksums):
            code, venue = row["SECUCODE"].split(".")
            if venue not in ("SH", "SZ"):
                continue
            symbol = code + (".SSE" if venue == "SH" else ".SZSE")
            ex = (row.get("EX_DIVIDEND_DATE") or "")[:10]
            key = symbol, ex
            if symbol not in symbols or ex not in calendar or key in archived:
                continue
            if key not in changes:
                no_change.append(dict(symbol=symbol, ex=ex, kind=kind))
            else:
                plans[key].append((kind, row))

    events, gaps, watch, unchecked = [], [], [], []
    for key in sorted(changes.keys() | archived.keys()):
        change = changes.get(key)
        if key in archived:
            a = archived[key]
            action, event = _event(key, a["multiplier"], a)
            if change is None:
                unchecked.append(dict(symbol=key[0], ex=key[1]))
            else:
                if not isclose(
                    action.multiplier, float(change["multiplier"]), rel_tol=1e-10
                ):
                    raise ValueError(f"Conflicting archived multiplier {key}")
                diff = _difference(action, change)
                if diff > TOLERANCE:
                    watch.append(
                        dict(**change, difference=diff, source=event["source"])
                    )
            events.append(event)
            continue
        choices = plans[key]
        if not choices:
            reason = "unexplained_change"
        elif len(choices) > 1:
            reason = "ambiguous_raw_plans"
        else:
            kind, row = choices[0]
            try:
                action, event = _event(key, change["multiplier"], _plan(kind, row))
            except (ValueError, TypeError, KeyError) as error:
                reason = f"invalid_raw_plan {error}"
            else:
                diff = _difference(action, change)
                if diff <= TOLERANCE:
                    events.append(event)
                    continue
                reason = "reference_basis_mismatch"
                watch.append(dict(**change, difference=diff, source=event["source"]))
        gaps.append(
            dict(
                symbol=key[0], ex=key[1], multiplier=change["multiplier"], reason=reason
            )
        )

    dump(
        root / "cn_event_audit.json",
        dict(
            symbols=len(symbols),
            changes=len(changes),
            archive=len(archived),
            raw_added=len(events) - len(archived),
            threshold_yuan=TOLERANCE,
            sources=dict(Counter(e["source"] for e in events)),
            price_only_counts=dict(Counter(g["reason"] for g in gaps)),
            basis_watch=watch,
            archive_without_change=unchecked,
            raw_without_change=no_change,
            raw_sha256=checksums,
        ),
    )
    return events, gaps
