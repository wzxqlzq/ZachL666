"""Reviewed consideration per old share. No liquidation before the replacement trades."""

from datetime import date
from pathlib import Path
import csv
import duckdb

from .pit_us import CASH, yahoo

# issuer, original shares per old share, fixed cash, notice, date of liquidity (CN only)
US = {
    "ALXN": ("AZN", 2.1243, 60, "ECA2021-136"),
    "XLNX": ("AMD", 1.7234, 0, "ECA2022-23"),
    "MXIM": ("ADI", 0.630, 0, "ECA2021-172"),
    "ANSS": ("SNPS", 0.3399, 199.91, "ECA2025-373"),
    "DISCA": ("WBD", 1.0, 0, "ECA2022-63"),
    "DISCK": ("WBD", 1.0, 0, "ECA2022-63"),
    "ESRX": ("CI", 0.2434, 48.75, "ECA2018-152"),
    "SHPG": ("TAK", 5.034, 90.99, "ECA2018-236"),
    "MYL": ("VTRS", 1.0, 0, "ECA2020-208"),
    "DISH": ("SATS", 0.350877, 0, "ECA2023-766"),
    "VIAB": ("VIAC", 0.59625, 0, "ECA2019-272"),
    "CELG": ("BMY", 1.0, 50, "ECA2019-65"),
    "TFCF": ("FOX", 1 / 3, 38, "ECA2019-26"),
    "TFCFA": ("FOXA", 1 / 3, 38, "ECA2019-26"),
}
CN = {
    "600005": ("600019", 0.56, "2017-02-27", "2017-02-22/1203098193"),
    "600068": ("601868", 4.4337, "2021-09-28", "2021-09-10/1210996266"),
    "600837": (
        "601211",
        0.62,
        "2025-03-17",
        "https://notice.10jqka.com.cn/api/pdf/aea5a20d4e6c6f9d.pdf",
    ),
    "601989": ("600150", 0.1339, "2025-09-16", "2025-09-12/1224653312"),
    "601198": ("601995", 0.4376, "2026-10-29", "2026-10-27/1225627350"),
    "601059": ("601995", 0.5210, "2026-10-29", "2026-10-27/1225627350"),
}
NASDAQ = "https://www.nasdaqtrader.com/TraderNews.aspx?id="
ALTABA = "https://altaba.com/investor-faqs/"
# Amounts paid after dissolution, not known to the investor upon delisting.
# The earlier $51.50 distribution is already in us_actions.csv.
DISTRIBUTIONS = {
    "2020-11-02": 8.33,
    "2021-08-05": 7.48,
    "2021-09-01": 0.54,
    "2021-12-30": 0.67,
    "2022-03-15": 0.24,
    "2022-06-07": 0.75,
    "2022-07-29": 1.43,
    "2023-01-13": 0.68,
    "2023-02-17": 0.96,
    "2024-08-13": 1.10,
    "2025-05-19": 0.20,
    "2026-11-13": 0.36,
}


def terms(
    db: duckdb.DuckDBPyConnection, root: Path, symbol: str, end: date | None
) -> dict:
    s = symbol.split(".")[0]
    fixed, notice = CASH.get(s, (0.0, ""))
    kind = "cash_merger" if notice else "unresolved" if end else "censored"
    target = ""
    ratio = opening = 0.0
    settle = end
    source = NASDAQ + notice if notice else ""
    if s in US:
        target, ratio, fixed, notice = US[s]
        source = NASDAQ + notice
        kind = "conversion_open_proxy"
        if s == "CELG":
            kind = "conversion_ex_cvr"
        if s in ("TFCF", "TFCFA"):
            kind = "fox_cash_election_proxy"
            source = "https://thewaltdisneycompany.com/press-releases/disney-21st-century-fox-acquisition-closing-date/"
    if s in CN:
        target, ratio, listing, notice = CN[s]
        settle = date.fromisoformat(listing)
        kind = "conversion_open_proxy"
        source = (
            notice
            if notice.startswith("https:")
            else f"https://static.cninfo.com.cn/finalpage/{notice}.PDF"
        )
    if s in ("WBA", "HOLX"):
        fixed, notice = (11.45, "ECA2025-463") if s == "WBA" else (76.0, "ECA2026-222")
        kind = "cash_ex_contingent"
        source = NASDAQ + notice
    if target:
        if not end or not settle or settle < end:
            raise ValueError(f"Invalid conversion date {s}")
        if target in ("SATS", "VIAC", "AZN"):
            # Original units (AZN was then a half-share ADR; SATS since reused).
            with (root / "daily" / f"{target}.csv").open() as f:
                values = [
                    float(r["o"]) for r in csv.DictReader(f) if r["d"] == str(settle)
                ]
            (opening,) = values
        elif target in ("CI", "TAK", "VTRS", "BMY"):
            bars, _ = yahoo(root / "yahoo" / f"{target}.json", target)
            opening = round(bars[settle][0], 2)
        else:
            vt = target + (".SSE" if s in CN else ".NASDAQ")
            value = db.execute(
                "select o from quotes where symbol=? and d=? and v>0 and quality!='quarantine'",
                [vt, settle],
            ).fetchone()
            if not value:
                raise ValueError(f"No conversion price for {s} on {settle}")
            opening = round(value[0], 2)
        if not opening > 0:
            raise ValueError(f"Invalid opening price {target}")
    amount = fixed + opening * ratio
    if s == "QRTEA":
        settle = date(2026, 8, 6)
        kind = "bankruptcy_cancellation"
        source = "https://www.sec.gov/Archives/edgar/data/1254699/000125469926000034/qvcg-20260930.htm"
    if s == "YHOO":
        kind = "liquidation_paid_only"
        source = ALTABA
    return dict(
        terminal_type=kind,
        settlement=settle,
        fixed_cash=fixed or None,
        successor=target,
        ratio=ratio or None,
        successor_open=opening or None,
        recovery=amount if end and kind != "unresolved" else None,
        reference=source,
    )
