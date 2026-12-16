import math
from typing import Dict, List, Optional, Tuple
import pandas as pd

LAKH_DIVISOR = 100_000.0


def calculate_atm_strike(spot_price: float, step: int = 50) -> int:
    """Return the nearest 50-point ATM strike for the current Nifty spot price."""
    if spot_price is None or spot_price <= 0:
        raise ValueError("Spot price must be greater than zero.")
    return int(round(float(spot_price) / step) * step)


def get_target_strikes(atm_strike: int, step: int = 50, count_each_side: int = 5) -> List[int]:
    """Return 11 strikes: 5 below ATM, 1 ATM, and 5 above ATM."""
    return [atm_strike + (i * step) for i in range(-count_each_side, count_each_side + 1)]


def classify_dominance_strength(ratio: Optional[float], dominant_side: str) -> str:
    """
    Step 1 classification rules:
    - Equal / Balanced -> 'Balanced'
    - Below 3.50x -> 'Neutral'
    - 3.50x to 4.49x -> 'Moderate PE' / 'Moderate CE'
    - 4.50x to 4.99x -> 'Strong PE' / 'Strong CE'
    - 5.00x and above -> 'Solid Wall PE' / 'Solid Wall CE'
    """
    if dominant_side == "Balanced" or ratio is None:
        return "Balanced"

    if dominant_side == "Invalid":
        return "Invalid"

    if math.isinf(ratio):
        return f"Solid Wall {dominant_side}"

    r = round(float(ratio), 6)

    if r < 3.50:
        return "Neutral"
    if r < 4.50:
        return f"Moderate {dominant_side}"
    if r < 5.00:
        return f"Strong {dominant_side}"
    return f"Solid Wall {dominant_side}"


def compute_strike_dominance(
    ce_oi_lakhs: Optional[float], pe_oi_lakhs: Optional[float]
) -> Dict[str, object]:
    """Safely compute higher-side OI dominance ratio and classification for one strike."""
    if ce_oi_lakhs is None or pe_oi_lakhs is None:
        return {
            "ratio_value": None,
            "dominant_side": "Invalid",
            "ratio_display": "N/A",
            "strength_display": "Invalid",
        }

    if (
        math.isnan(ce_oi_lakhs)
        or math.isnan(pe_oi_lakhs)
        or ce_oi_lakhs < 0
        or pe_oi_lakhs < 0
    ):
        return {
            "ratio_value": None,
            "dominant_side": "Invalid",
            "ratio_display": "N/A",
            "strength_display": "Invalid",
        }

    if (ce_oi_lakhs == 0 and pe_oi_lakhs == 0) or math.isclose(
        ce_oi_lakhs, pe_oi_lakhs, rel_tol=1e-9
    ):
        return {
            "ratio_value": 1.0,
            "dominant_side": "Balanced",
            "ratio_display": "1.00x",
            "strength_display": "Balanced",
        }

    if ce_oi_lakhs == 0 and pe_oi_lakhs > 0:
        return {
            "ratio_value": float("inf"),
            "dominant_side": "PE",
            "ratio_display": "Max PE",
            "strength_display": "Solid Wall PE",
        }

    if pe_oi_lakhs == 0 and ce_oi_lakhs > 0:
        return {
            "ratio_value": float("inf"),
            "dominant_side": "CE",
            "ratio_display": "Max CE",
            "strength_display": "Solid Wall CE",
        }

    if pe_oi_lakhs > ce_oi_lakhs:
        ratio = pe_oi_lakhs / ce_oi_lakhs
        side = "PE"
    else:
        ratio = ce_oi_lakhs / pe_oi_lakhs
        side = "CE"

    return {
        "ratio_value": ratio,
        "dominant_side": side,
        "ratio_display": f"{ratio:.2f}x {side}",
        "strength_display": classify_dominance_strength(ratio, side),
    }


def format_lakhs(val_lakhs: Optional[float]) -> str:
    if val_lakhs is None or math.isnan(val_lakhs):
        return "N/A"
    if math.isclose(val_lakhs, round(val_lakhs), abs_tol=1e-9):
        return f"{int(round(val_lakhs))}"
    return f"{val_lakhs:.2f}".rstrip("0").rstrip(".")


def build_dominance_table(
    spot_price: float,
    option_chain_records: List[Dict],
    step: int = 50,
) -> Tuple[int, pd.DataFrame, pd.DataFrame]:
    """Build the 11-strike table with exact 5 columns: Strike, CE OI, PE OI, Ratio, Dominance Strength."""
    atm_strike = calculate_atm_strike(spot_price, step=step)
    target_strikes = get_target_strikes(atm_strike, step=step, count_each_side=5)

    chain_by_strike = {
        int(round(float(item["strike_price"]))): item
        for item in option_chain_records
        if item.get("strike_price") is not None
    }

    display_rows = []
    meta_rows = []

    for strike in target_strikes:
        item = chain_by_strike.get(strike)
        if item is not None:
            raw_ce = item.get("ce_oi")
            raw_pe = item.get("pe_oi")
            ce_lakhs = float(raw_ce) / LAKH_DIVISOR if raw_ce is not None else None
            pe_lakhs = float(raw_pe) / LAKH_DIVISOR if raw_pe is not None else None
        else:
            ce_lakhs = None
            pe_lakhs = None

        calc = compute_strike_dominance(ce_lakhs, pe_lakhs)
        is_atm = strike == atm_strike
        strike_label = f"{strike:,} (ATM)" if is_atm else f"{strike:,}"

        display_rows.append(
            {
                "Strike": strike_label,
                "CE OI": format_lakhs(ce_lakhs),
                "PE OI": format_lakhs(pe_lakhs),
                "Ratio": calc["ratio_display"],
                "Dominance Strength": calc["strength_display"],
            }
        )

        meta_rows.append(
            {
                "strike": strike,
                "is_atm": is_atm,
                "dominant_side": calc["dominant_side"],
                "strength": calc["strength_display"],
            }
        )

    return atm_strike, pd.DataFrame(display_rows), pd.DataFrame(meta_rows)
