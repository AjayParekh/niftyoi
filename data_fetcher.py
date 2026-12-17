from datetime import datetime
import datetime as dt_mod
from typing import Dict, List, Optional, Tuple
import pytz
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

IST = pytz.timezone("Asia/Kolkata")
UPSTOX_BASE_URL = "https://api.upstox.com/v2"
NIFTY_INSTRUMENT_KEY = "NSE_INDEX|Nifty 50"

# Direct token from your reference (ensures 'Bearer ' prefix is present)
RAW_ACCESS_TOKEN = (
    "Bearer eyJ0eXAiOiJKV1QiLCJrZXlfaWQiOiJza192MS4wIiwiYWxnIjoiSFMyNTYifQ."
    "eyJzdWIiOiIxMDM2NjciLCJqdGkiOiI2OWQyMzJlMWNjZDUyZDRjZDQzMzc5NjYiLCJpc011bHRpQ2xpZW50IjpmYWxzZSwi"
    "aXNQbHVzUGxhbiI6ZmFsc2UsImlzRXh0ZW5kZWQiOnRydWUsImlhdCI6MTc3NTM4MzI2NSwiaXNzIjoidWRhcGktZ2F0ZXdheS1zZXJ2aWNlIiwi"
    "ZXhwIjoxODA2OTYyNDAwfQ.VFRZ5NP87NM1Vyn4-bCB2FAvanu4wsueNHo_POQtPv8"
)


class UpstoxFetchError(Exception):
    """Raised when Upstox API request or response parsing fails."""


def normalize_auth_header(token_value: Optional[str]) -> str:
    if not token_value:
        return ""
    cleaned = token_value.strip()
    if not cleaned:
        return ""
    if cleaned.lower().startswith("bearer "):
        return cleaned
    return f"Bearer {cleaned}"


def _calc_change_oi(market_data: Dict) -> Optional[float]:
    """Compute Change in OI from Upstox option chain market_data."""
    oi = market_data.get("oi")
    prev_oi = market_data.get("prev_oi")
    if oi is None or prev_oi is None:
        return None
    return float(oi) - float(prev_oi)


class UpstoxNiftyFetcher:
    def __init__(self, access_token: Optional[str] = None, timeout: int = 8):
        auth_header = normalize_auth_header(access_token or RAW_ACCESS_TOKEN)
        if not auth_header:
            raise UpstoxFetchError("Upstox access token is missing.")

        self.session = requests.Session()
        retries = Retry(
            total=2,
            backoff_factor=0.3,
            status_forcelist=[429, 500, 502, 503, 504],
        )
        adapter = HTTPAdapter(max_retries=retries, pool_connections=10, pool_maxsize=10)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        self.session.headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": auth_header,
            }
        )
        self.timeout = timeout

    def _get_json(self, endpoint: str, params: Optional[Dict] = None) -> Dict:
        url = f"{UPSTOX_BASE_URL}{endpoint}"
        try:
            resp = self.session.get(url, params=params, timeout=self.timeout)
        except requests.Timeout as exc:
            raise UpstoxFetchError("Upstox API request timed out.") from exc
        except requests.RequestException as exc:
            raise UpstoxFetchError(f"Network error calling Upstox API: {exc}") from exc

        if resp.status_code == 401:
            raise UpstoxFetchError("Unauthorized (401): Upstox token is expired or invalid.")
        if resp.status_code == 429:
            raise UpstoxFetchError("Rate limit (429): Increase refresh interval slightly.")
        if resp.status_code != 200:
            raise UpstoxFetchError(f"Upstox HTTP {resp.status_code}: {resp.text[:200]}")

        try:
            payload = resp.json()
        except ValueError as exc:
            raise UpstoxFetchError("Invalid JSON received from Upstox API.") from exc

        if payload.get("status") != "success":
            raise UpstoxFetchError(f"Upstox API returned status={payload.get('status')}.")
        return payload

    def fetch_expiries(self) -> List[str]:
        """Fetch sorted upcoming Nifty 50 option expiries (YYYY-MM-DD)."""
        today_str = datetime.now(IST).strftime("%Y-%m-%d")
        try:
            payload = self._get_json(
                "/option/contract",
                params={"instrument_key": NIFTY_INSTRUMENT_KEY},
            )
            contracts = payload.get("data") or []
            expiries = sorted({c["expiry"] for c in contracts if c.get("expiry")})
            upcoming = [e for e in expiries if e >= today_str]
            if upcoming:
                return upcoming
            if expiries:
                return expiries
        except UpstoxFetchError:
            pass

        now_ist = datetime.now(IST)
        days_until_tuesday = (1 - now_ist.weekday()) % 7
        fallback = (now_ist + dt_mod.timedelta(days=days_until_tuesday)).strftime("%Y-%m-%d")
        return [fallback]

    def fetch_spot_quote(self) -> Optional[float]:
        """Fallback live spot quote from /v2/market-quote/quotes."""
        try:
            payload = self._get_json(
                "/market-quote/quotes",
                params={"instrument_key": NIFTY_INSTRUMENT_KEY},
            )
            data = payload.get("data") or {}
            for _, item in data.items():
                lp = (item or {}).get("last_price")
                if lp is not None and float(lp) > 0:
                    return float(lp)
        except Exception:
            return None
        return None

    def fetch_option_chain_snapshot(self, expiry_date: str) -> Tuple[float, List[Dict]]:
        """
        Fetch Nifty 50 option chain for a single expiry and return (spot_price, records).
        Includes both Total OI (ce_oi, pe_oi) and Change in OI (ce_change_oi, pe_change_oi).
        """
        payload = self._get_json(
            "/option/chain",
            params={
                "instrument_key": NIFTY_INSTRUMENT_KEY,
                "expiry_date": expiry_date,
            },
        )
        rows = payload.get("data") or []
        if not rows:
            raise UpstoxFetchError(f"Empty option chain returned for expiry {expiry_date}.")

        spot_price: Optional[float] = None
        records: List[Dict] = []

        for row in rows:
            if row.get("expiry") != expiry_date:
                continue

            if spot_price is None and row.get("underlying_spot_price") is not None:
                val = float(row["underlying_spot_price"])
                if val > 0:
                    spot_price = val

            call_market = ((row.get("call_options") or {}).get("market_data")) or {}
            put_market = ((row.get("put_options") or {}).get("market_data")) or {}

            records.append(
                {
                    "strike_price": row.get("strike_price"),
                    "expiry": expiry_date,
                    "ce_oi": call_market.get("oi"),
                    "pe_oi": put_market.get("oi"),
                    "ce_change_oi": _calc_change_oi(call_market),
                    "pe_change_oi": _calc_change_oi(put_market),
                }
            )

        if spot_price is None or spot_price <= 0:
            spot_price = self.fetch_spot_quote()

        if spot_price is None or spot_price <= 0:
            raise UpstoxFetchError("Could not obtain valid Nifty 50 spot price.")

        return spot_price, records
