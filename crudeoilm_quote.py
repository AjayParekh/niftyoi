import datetime as dt
import gzip
import json
from typing import Dict, Optional
import pytz
import requests

IST = pytz.timezone("Asia/Kolkata")
MCX_URL = "https://assets.upstox.com/market-quote/instruments/exchange/MCX.json.gz"


def _bearer(token: str) -> str:
    t = (token or "").strip()
    if not t:
        return ""
    return t if t.lower().startswith("bearer ") else f"Bearer {t}"


def get_nearest_crudeoilm_fut(timeout: int = 30) -> Optional[Dict]:
    today_iso = dt.datetime.now(IST).date().isoformat()
    resp = requests.get(MCX_URL, timeout=timeout)
    resp.raise_for_status()
    items = json.loads(gzip.decompress(resp.content))

    futs = []
    for row in items:
        sym = f"{row.get('trading_symbol', '')} {row.get('underlying_symbol', '')}"
        exp_ms = row.get("expiry")
        if row.get("instrument_type") == "FUT" and "CRUDEOILM" in sym and exp_ms:
            exp_iso = dt.datetime.fromtimestamp(exp_ms / 1000, IST).date().isoformat()
            if exp_iso >= today_iso:
                futs.append({
                    "key": row.get("instrument_key"),
                    "symbol": row.get("trading_symbol"),
                    "expiry": exp_iso,
                })

    futs.sort(key=lambda x: x["expiry"])
    return futs[0] if futs else None


def fetch_crudeoilm_quote(token: str, fut_key: Optional[str] = None) -> Optional[Dict]:
    auth = _bearer(token)
    if not auth:
        return None

    symbol = "CRUDEOILM"
    expiry = ""
    if not fut_key:
        fut = get_nearest_crudeoilm_fut()
        if not fut:
            return None
        fut_key = fut["key"]
        symbol = fut["symbol"]
        expiry = fut["expiry"]

    resp = requests.get(
        "https://api.upstox.com/v2/market-quote/quotes",
        params={"instrument_key": fut_key},
        headers={"Accept": "application/json", "Authorization": auth},
        timeout=10,
    )
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("status") != "success" or not payload.get("data"):
        return None

    q = next(iter(payload["data"].values()))
    ltp = float(q.get("last_price") or 0.0)
    chg = float(q.get("net_change") or 0.0)
    ohlc = q.get("ohlc") or {}
    prev = round(ltp - chg, 2) if ltp else float(ohlc.get("close") or 0.0)
    pct = (chg / prev * 100.0) if prev else 0.0

    return {
        "symbol": symbol,
        "expiry": expiry,
        "price": ltp,
        "change": chg,
        "change_pct": pct,
    }
