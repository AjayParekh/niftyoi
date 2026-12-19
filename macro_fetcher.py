from dataclasses import dataclass
from typing import Optional
import requests

from crudeoilm_quote import fetch_crudeoilm_quote


@dataclass
class QuoteSnapshot:
    symbol: str
    label: str
    price: Optional[float]
    change: Optional[float]
    change_pct: Optional[float]


def _fetch_yahoo_quote(ticker: str, label: str) -> QuoteSnapshot:
    try:
        resp = requests.get(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}",
            params={"interval": "1d", "range": "5d"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=6,
        )
        resp.raise_for_status()
        result = ((resp.json().get("chart") or {}).get("result") or [None])[0]
        if not result:
            return QuoteSnapshot(ticker, label, None, None, None)

        meta = result.get("meta") or {}
        price = meta.get("regularMarketPrice")
        prev = meta.get("chartPreviousClose") or meta.get("previousClose")
        if price is None:
            return QuoteSnapshot(ticker, label, None, None, None)

        price_f = float(price)
        if prev is not None and float(prev) != 0:
            prev_f = float(prev)
            chg = price_f - prev_f
            pct = (chg / prev_f) * 100.0
        else:
            chg, pct = None, None
        return QuoteSnapshot(ticker, label, price_f, chg, pct)
    except Exception:
        return QuoteSnapshot(ticker, label, None, None, None)


def fetch_macro_snapshot(
    nifty_spot: float,
    upstox_token: str,
    crude_fut_key: Optional[str] = None,
) -> dict:
    y_nifty = _fetch_yahoo_quote("^NSEI", "NIFTY 50")
    nifty = QuoteSnapshot(
        symbol="NIFTY",
        label="NIFTY 50",
        price=nifty_spot,
        change=y_nifty.change,
        change_pct=y_nifty.change_pct,
    )

    usdinr = _fetch_yahoo_quote("USDINR=X", "USD/INR")

    crude_q = fetch_crudeoilm_quote(upstox_token, crude_fut_key)
    if crude_q:
        label = f"{crude_q['symbol']} ({crude_q['expiry']})" if crude_q["expiry"] else crude_q["symbol"]
        crude = QuoteSnapshot(
            symbol=crude_q["symbol"],
            label=label,
            price=crude_q["price"],
            change=crude_q["change"],
            change_pct=crude_q["change_pct"],
        )
    else:
        crude = QuoteSnapshot("CRUDEOILM", "CRUDEOILM", None, None, None)

    return {"nifty": nifty, "usdinr": usdinr, "crude": crude}
