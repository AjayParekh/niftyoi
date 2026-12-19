from dataclasses import dataclass
from typing import Optional
import requests


@dataclass
class QuoteSnapshot:
    symbol: str
    label: str
    price: Optional[float]
    change: Optional[float]
    change_pct: Optional[float]
    source: str


def _fetch_yahoo_quote(ticker: str, label: str) -> QuoteSnapshot:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
    headers = {"User-Agent": "Mozilla/5.0"}
    try:
        resp = requests.get(url, params={"interval": "1d", "range": "5d"}, headers=headers, timeout=6)
        resp.raise_for_status()
        payload = resp.json()
        result = ((payload.get("chart") or {}).get("result") or [None])[0]
        if not result:
            return QuoteSnapshot(ticker, label, None, None, None, "unavailable")

        meta = result.get("meta") or {}
        price = meta.get("regularMarketPrice")
        prev_close = meta.get("chartPreviousClose") or meta.get("previousClose")

        if price is None:
            closes = ((result.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
            valid = [c for c in closes if c is not None]
            price = valid[-1] if valid else None
            if len(valid) >= 2 and prev_close is None:
                prev_close = valid[-2]

        if price is None:
            return QuoteSnapshot(ticker, label, None, None, None, "unavailable")

        price_f = float(price)
        if prev_close is not None and float(prev_close) != 0:
            prev_f = float(prev_close)
            chg = price_f - prev_f
            chg_pct = (chg / prev_f) * 100.0
        else:
            chg = None
            chg_pct = None

        return QuoteSnapshot(ticker, label, price_f, chg, chg_pct, "yahoo")
    except Exception:
        return QuoteSnapshot(ticker, label, None, None, None, "fallback")


def fetch_macro_snapshot(nifty_spot: float, prev_nifty_close: Optional[float] = None) -> dict:
    if prev_nifty_close is not None and prev_nifty_close != 0:
        n_chg = nifty_spot - prev_nifty_close
        n_pct = (n_chg / prev_nifty_close) * 100.0
        nifty_snap = QuoteSnapshot("NIFTY", "NIFTY 50", nifty_spot, n_chg, n_pct, "chain+prev")
    else:
        y_nifty = _fetch_yahoo_quote("^NSEI", "NIFTY 50")
        if y_nifty.change is not None and y_nifty.change_pct is not None:
            nifty_snap = QuoteSnapshot("^NSEI", "NIFTY 50", nifty_spot, y_nifty.change, y_nifty.change_pct, "yahoo")
        else:
            nifty_snap = QuoteSnapshot("NIFTY", "NIFTY 50", nifty_spot, None, None, "spot_only")

    usdinr = _fetch_yahoo_quote("USDINR=X", "USD/INR")
    crude = _fetch_yahoo_quote("BZ=F", "Crude (Brent Proxy)")

    return {
        "nifty": nifty_snap,
        "usdinr": usdinr,
        "crude": crude,
    }
