from datetime import date, datetime
from typing import Dict, List, Optional
import pytz

IST = pytz.timezone("Asia/Kolkata")


def compute_dte(expiry_str: Optional[str]) -> Optional[int]:
    if not expiry_str:
        return None
    try:
        exp_date = date.fromisoformat(str(expiry_str)[:10])
        today_ist = datetime.now(IST).date()
        return max((exp_date - today_ist).days, 0)
    except ValueError:
        return None


def summarize_chain_gamma_and_iv(records: List[Dict], atm_strike: int) -> Dict[str, Optional[float]]:
    atm_row = None
    for r in records:
        sp = r.get("strike_price")
        if sp is not None and int(round(float(sp))) == atm_strike:
            atm_row = r
            break

    if not atm_row:
        return {"atm_iv": None, "atm_gamma_sum": None}

    ce_g = ((atm_row.get("call_options") or {}).get("option_greeks")) or {}
    pe_g = ((atm_row.get("put_options") or {}).get("option_greeks")) or {}

    ivs = [float(x) for x in (ce_g.get("iv"), pe_g.get("iv")) if x is not None]
    gammas = [float(x) for x in (ce_g.get("gamma"), pe_g.get("gamma")) if x is not None]

    return {
        "atm_iv": (sum(ivs) / len(ivs)) if ivs else None,
        "atm_gamma_sum": sum(gammas) if gammas else None,
    }


def build_context_snapshot(
    expiry_str: Optional[str],
    spot_price: float,
    atm_strike: int,
    records: List[Dict],
    fut_ltp: Optional[float] = None,
    fut_oi: Optional[float] = None,
    vix_value: Optional[float] = None,
) -> Dict[str, object]:
    dte = compute_dte(expiry_str)
    greeks = summarize_chain_gamma_and_iv(records, atm_strike)
    basis_pts = (float(fut_ltp) - float(spot_price)) if fut_ltp is not None else None

    if dte is not None and dte <= 1:
        expiry_regime = "EXPIRY_GAMMA"
    elif dte is not None and dte <= 3:
        expiry_regime = "NEAR_EXPIRY"
    else:
        expiry_regime = "NORMAL"

    return {
        "dte": dte,
        "expiry_regime": expiry_regime,
        "vix": vix_value,
        "fut_ltp": fut_ltp,
        "fut_oi": fut_oi,
        "fut_basis_pts": basis_pts,
        "is_round_100": (atm_strike % 100 == 0),
        "atm_iv": greeks["atm_iv"],
        "atm_gamma_sum": greeks["atm_gamma_sum"],
    }
