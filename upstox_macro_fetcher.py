from dataclasses import dataclass
import datetime as dt
import gzip
import json
from typing import Dict, List, Optional
import pytz
import requests

from crudeoilm_quote import fetch_crudeoilm_quote

IST = pytz.timezone("Asia/Kolkata")
NSE_INSTRUMENTS_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
UPSTOX_QUOTES_URL = "https://api.upstox.com/v2/market-quote/quotes"

NIFTY_SPOT_KEY = "NSE_INDEX|Nifty 50"
INDIA_VIX_KEY = "NSE_INDEX|India VIX"


@dataclass
class UpstoxQuote:
    symbol: str
    label: str
    instrument_key: Optional[str]
    price: Optional[float]
    change: Optional[float]
    change_pct: Optional[float]
    oi: Optional[float] = None
    volume: Optional[float] = None
    prev_close: Optional[float] = None
    expiry: Optional[str] = None


def _bearer(token: str) -> str:
    t = (token or "").strip()
    if not t:
        return ""
    return t if t.lower().startswith("bearer ") else f"Bearer {t}"


def get_nearest_nifty_future(timeout: int = 30) -> Optional[Dict]:
    """Download NSE master gzip and select the nearest active NIFTY FUT contract."""
    today_iso = dt.datetime.now(IST).date().isoformat()
    resp = requests.get(NSE_INSTRUMENTS_URL, timeout=timeout)
    resp.raise_for_status()
    items = json.loads(gzip.decompress(resp.content))

    futs: List[Dict] = []
    for row in items:
        if row.get("segment") != "NSE_FO" or row.get("instrument_type") != "FUT":
            continue
        name = str(row.get("name") or "").upper()
        sym = str(row.get("trading_symbol") or "").upper()
        if name != "NIFTY" and not sym.startswith("NIFTY "):
            continue
        exp_ms = row.get("expiry")
        if not exp_ms:
            continue
        exp_iso = dt.datetime.fromtimestamp(exp_ms / 1000, IST).date().isoformat()
        if exp_iso >= today_iso:
            futs.append(
                {
                    "key": row.get("instrument_key"),
                    "symbol": row.get("trading_symbol"),
                    "expiry": exp_iso,
                    "lot_size": row.get("lot_size"),
                }
            )

    futs.sort(key=lambda x: x["expiry"])
    return futs[0] if futs else None


def _parse_quote_item(item: Dict) -> Dict[str, Optional[float]]:
    """Use Upstox net_change directly (matching Nifty Ecosystem reference)."""
    ltp = item.get("last_price")
    if ltp is None:
        return {
            "price": None,
            "change": None,
            "change_pct": None,
            "oi": None,
            "volume": None,
            "prev_close": None,
        }

    price_f = float(ltp)
    net_chg = item.get("net_change")
    ohlc = item.get("ohlc") or {}
    prev_raw = (
        ohlc.get("close")
        if ohlc.get("close") is not None
        else (item.get("prev_close") if item.get("prev_close") is not None else item.get("previous_close"))
    )

    if net_chg is not None:
        chg_f = float(net_chg)
        prev_f = price_f - chg_f
        pct_f = (chg_f / max(prev_f, 1.0)) * 100.0
    elif prev_raw is not None and float(prev_raw) != 0:
        prev_f = float(prev_raw)
        chg_f = price_f - prev_f
        pct_f = (chg_f / prev_f) * 100.0
    else:
        chg_f, pct_f, prev_f = None, None, None

    oi_f = float(item["oi"]) if item.get("oi") is not None else None
    vol_f = float(item["volume"]) if item.get("volume") is not None else None
    return {
        "price": price_f,
        "change": chg_f,
        "change_pct": pct_f,
        "oi": oi_f,
        "volume": vol_f,
        "prev_close": prev_f,
    }


def fetch_upstox_quotes_batch(token: str, keys: List[str]) -> Dict[str, Dict]:
    """Fetch /v2/market-quote/quotes for multiple Upstox instrument keys."""
    auth = _bearer(token)
    clean_keys = [k.strip() for k in keys if k and k.strip()]
    if not auth or not clean_keys:
        return {}

    resp = requests.get(
        UPSTOX_QUOTES_URL,
        params={"instrument_key": ",".join(clean_keys)},
        headers={"Accept": "application/json", "Authorization": auth},
        timeout=10,
    )
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("status") != "success":
        return {}

    raw_data = payload.get("data") or {}
    by_key: Dict[str, Dict] = {}
    for _, item in raw_data.items():
        if not isinstance(item, dict):
            continue
        token_key = item.get("instrument_token")
        if token_key:
            by_key[token_key] = item
    for k, item in raw_data.items():
        if isinstance(item, dict):
            by_key.setdefault(k, item)
    return by_key


def _fetch_yahoo_usdinr_fallback() -> UpstoxQuote:
    """Restore USDINR=X quote only when no Upstox USD/INR key returns data."""
    try:
        resp = requests.get(
            "https://query1.finance.yahoo.com/v8/finance/chart/USDINR=X",
            params={"interval": "1d", "range": "5d"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=6,
        )
        resp.raise_for_status()
        result = ((resp.json().get("chart") or {}).get("result") or [None])[0]
        if not result:
            return UpstoxQuote("USD/INR", "USD/INR", None, None, None, None)

        meta = result.get("meta") or {}
        price = meta.get("regularMarketPrice")
        prev = meta.get("chartPreviousClose") or meta.get("previousClose")
        if price is None:
            return UpstoxQuote("USD/INR", "USD/INR", None, None, None, None)

        price_f = float(price)
        if prev is not None and float(prev) != 0:
            prev_f = float(prev)
            chg = price_f - prev_f
            pct = (chg / prev_f) * 100.0
        else:
            chg, pct, prev_f = None, None, None
        return UpstoxQuote("USD/INR", "USD/INR", "USDINR=X", price_f, chg, pct, prev_close=prev_f)
    except Exception:
        return UpstoxQuote("USD/INR", "USD/INR", None, None, None, None)


def fetch_upstox_market_snapshot(
    token: str,
    nifty_spot_fallback: float,
    nifty_fut_contract: Optional[Dict] = None,
    crude_fut_key: Optional[str] = None,
    usdinr_instrument_key: Optional[str] = None,
    vix_instrument_key: Optional[str] = INDIA_VIX_KEY,
) -> Dict[str, object]:
    fut_meta = nifty_fut_contract or get_nearest_nifty_future()
    fut_key = fut_meta.get("key") if fut_meta else None

    batch_keys = [NIFTY_SPOT_KEY]
    if fut_key:
        batch_keys.append(fut_key)
    if usdinr_instrument_key:
        batch_keys.append(usdinr_instrument_key)
    if vix_instrument_key:
        batch_keys.append(vix_instrument_key)

    quotes_map = fetch_upstox_quotes_batch(token, batch_keys)

    spot_parsed = _parse_quote_item(quotes_map.get(NIFTY_SPOT_KEY) or {})
    nifty_spot = UpstoxQuote(
        symbol="NIFTY",
        label="NIFTY 50",
        instrument_key=NIFTY_SPOT_KEY,
        price=spot_parsed["price"] if spot_parsed["price"] is not None else nifty_spot_fallback,
        change=spot_parsed["change"],
        change_pct=spot_parsed["change_pct"],
        prev_close=spot_parsed["prev_close"],
    )

    if fut_key and quotes_map.get(fut_key):
        fp = _parse_quote_item(quotes_map[fut_key])
        nifty_fut = UpstoxQuote(
            symbol=fut_meta.get("symbol") or "NIFTY FUT",
            label=f"FUT ({fut_meta.get('expiry')})" if fut_meta and fut_meta.get("expiry") else "NIFTY FUT",
            instrument_key=fut_key,
            price=fp["price"],
            change=fp["change"],
            change_pct=fp["change_pct"],
            oi=fp["oi"],
            volume=fp["volume"],
            prev_close=fp["prev_close"],
            expiry=fut_meta.get("expiry") if fut_meta else None,
        )
    else:
        nifty_fut = UpstoxQuote(
            symbol="NIFTY FUT",
            label="NIFTY FUT",
            instrument_key=fut_key,
            price=None,
            change=None,
            change_pct=None,
            expiry=fut_meta.get("expiry") if fut_meta else None,
        )

    crude_q = fetch_crudeoilm_quote(token, crude_fut_key)
    if crude_q:
        c_label = f"{crude_q['symbol']} ({crude_q['expiry']})" if crude_q.get("expiry") else crude_q["symbol"]
        crude = UpstoxQuote(
            symbol=crude_q["symbol"],
            label=c_label,
            instrument_key=crude_fut_key,
            price=crude_q["price"],
            change=crude_q["change"],
            change_pct=crude_q["change_pct"],
            expiry=crude_q.get("expiry"),
        )
    else:
        crude = UpstoxQuote("CRUDEOILM", "CRUDEOILM", crude_fut_key, None, None, None)

    fxp = _parse_quote_item(quotes_map.get(usdinr_instrument_key) or {}) if usdinr_instrument_key else {"price": None}
    if fxp.get("price") is not None:
        usdinr = UpstoxQuote(
            symbol="USD/INR",
            label="USD/INR",
            instrument_key=usdinr_instrument_key,
            price=fxp["price"],
            change=fxp["change"],
            change_pct=fxp["change_pct"],
            prev_close=fxp["prev_close"],
        )
    else:
        usdinr = _fetch_yahoo_usdinr_fallback()

    if vix_instrument_key and quotes_map.get(vix_instrument_key):
        vp = _parse_quote_item(quotes_map[vix_instrument_key])
        vix = UpstoxQuote(
            symbol="INDIA VIX",
            label="INDIA VIX",
            instrument_key=vix_instrument_key,
            price=vp["price"],
            change=vp["change"],
            change_pct=vp["change_pct"],
            prev_close=vp["prev_close"],
        )
    else:
        vix = UpstoxQuote("INDIA VIX", "INDIA VIX", vix_instrument_key, None, None, None)

    fut_basis_pts = (
        (nifty_fut.price - nifty_spot.price)
        if (nifty_fut.price is not None and nifty_spot.price is not None)
        else None
    )

    return {
        "nifty": nifty_spot,
        "nifty_fut": nifty_fut,
        "fut_basis_pts": fut_basis_pts,
        "crude": crude,
        "usdinr": usdinr,
        "vix": vix,
        "fut_contract": fut_meta,
    }
