"""Cache pre-PIT Yahoo quotes under the US-only experiment."""

import gzip, time, json, sys, urllib.request as u, urllib.parse, concurrent.futures
from pathlib import Path


def collect(k):
    dst = base / (k + ".json.gz")
    if dst.exists():
        return
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        + urllib.parse.quote(k, safe="")
        + "?period1=1230768000&period2=1483228800&interval=1d&events=div%2Csplits"
    )
    try:
        req = u.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        b = u.urlopen(req, timeout=16).read()
        ts = json.loads(b)["chart"]["result"][0]["timestamp"]
        with gzip.open(dst, "xb") as f:
            f.write(b)
        if len(ts) < 1500:
            print(k, len(ts), flush=True)
    except Exception as e:
        print(k, str(e), flush=True)
    time.sleep(0.45)


base = Path(sys.argv[1])
base.mkdir(exist_ok=True)
symbols = "^NDX AAL AAPL ADBE ADI ADP ADSK AKAM ALGN AMAT AMGN AMZN ASML AVGO BATRA BATRK BIDU BIIB BMRN CDNS CHKP CHRW CHTR CMCSA COST CSCO CSX CTAS TCOM CTSH DLTR EA EBAY EQIX EXPD EXPE FAST META FFIV FISV FLEX FOSL FSLR GILD GOOG GOOGL GRMN HAS HSIC IDXX ILMN INCY INFY INTC INTU ISRG JBHT JD KHC KLAC LBTYA LBTYK LILA LILAK LOGI LRCX MAR MAT MCHP MDLZ MELI MNST MRVL MSFT MU NCLH NFLX NTAP NTES NVDA NXPI ORCL ORLY PAYX PCAR BKNG PRGO PYPL QCOM QGEN REGN BB ROST SBAC SBUX SIRI SNPS STX SWKS GEN TEVA TMUS TRIP TSCO TSLA TTWO TXN ULTA URBN VEON VOD VRSK VRSN VRTX WDAY WDC WYNN XRAY FWONA FWONK".split()
with concurrent.futures.ThreadPoolExecutor(3) as p:
    list(p.map(collect, symbols))
print("complete", len(list(base.glob("*.gz"))))
