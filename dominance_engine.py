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


def classify_dominance_strength(ratio: Optional[float], dominant_side: str, is_delta: bool = False) -> str:
    """
    Classification rules (same thresholds for OI and ΔOI):
    - Equal / Balanced -> 'Balanced'
    - Below 3.50x -> 'Neutral'
    - 3.50x to 4.49x -> 'Moderate PE' / 'Moderate CE' (or 'Moderate PE Build')
    - 4.50x to 4.99x -> 'Strong PE' / 'Strong CE' (or 'Strong PE Build')
    - 5.00x and above -> 'Solid Wall PE' / 'Solid Wall CE' (or 'Solid Build PE')
    """
    if dominant_side == "Balanced" or ratio is None:
        return "Balanced"

    if dominant_side == "Invalid":
        return "Invalid"

    if math.isinf(ratio):
        return f"Solid Build {dominant_side}" if is_delta else f"Solid Wall {dominant_side}"

    r = round(float(ratio), 6)

    if r < 3.50:
        return "Neutral"
    if r < 4.50:
        return f"Moderate {dominant_side} Build" if is_delta else f"Moderate {dominant_side}"
    if r < 5.00:
        return f"Strong {dominant_side} Build" if is_delta else f"Strong {dominant_side}"
    return f"Solid Build {dominant_side}" if is_delta else f"Solid Wall {dominant_side}"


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
        "strength_display": classify_dominance_strength(ratio, side, is_delta=False),
    }


def compute_change_oi_dominance(
    ce_chg_lakhs: Optional[float], pe_chg_lakhs: Optional[float]
) -> Dict[str, object]:
    """
    Compute dominance ratio & strength for Change in OI (ΔOI) using the same thresholds.
    Handles negative unwinding values safely without producing misleading ratios.
    """
    if ce_chg_lakhs is None or pe_chg_lakhs is None:
        return {
            "ratio_value": None,
            "dominant_side": "Invalid",
            "ratio_display": "N/A",
            "strength_display": "N/A",
        }

    if math.isnan(ce_chg_lakhs) or math.isnan(pe_chg_lakhs):
        return {
            "ratio_value": None,
            "dominant_side": "Invalid",
            "ratio_display": "N/A",
            "strength_display": "N/A",
        }

    # Both negative -> unwinding on both sides
    if ce_chg_lakhs < 0 and pe_chg_lakhs < 0:
        return {
            "ratio_value": None,
            "dominant_side": "Balanced",
            "ratio_display": "Unwind",
            "strength_display": "Both Unwinding",
        }

    # One side positive buildup, other side zero/negative unwinding
    if pe_chg_lakhs > 0 and ce_chg_lakhs <= 0:
        return {
            "ratio_value": float("inf"),
            "dominant_side": "PE",
            "ratio_display": "Max PE",
            "strength_display": "Solid Build PE",
        }

    if ce_chg_lakhs > 0 and pe_chg_lakhs <= 0:
        return {
            "ratio_value": float("inf"),
            "dominant_side": "CE",
            "ratio_display": "Max CE",
            "strength_display": "Solid Build CE",
        }

    if (ce_chg_lakhs == 0 and pe_chg_lakhs == 0) or math.isclose(
        ce_chg_lakhs, pe_chg_lakhs, rel_tol=1e-9
    ):
        return {
            "ratio_value": 1.0,
            "dominant_side": "Balanced",
            "ratio_display": "1.00x",
            "strength_display": "Balanced",
        }

    if pe_chg_lakhs > ce_chg_lakhs:
        ratio = pe_chg_lakhs / ce_chg_lakhs
        side = "PE"
    else:
        ratio = ce_chg_lakhs / pe_chg_lakhs
        side = "CE"

    return {
        "ratio_value": ratio,
        "dominant_side": side,
        "ratio_display": f"{ratio:.2f}x {side}",
        "strength_display": classify_dominance_strength(ratio, side, is_delta=True),
    }


def format_lakhs(val_lakhs: Optional[float]) -> str:
    if val_lakhs is None or math.isnan(val_lakhs):
        return "N/A"
    if math.isclose(val_lakhs, round(val_lakhs), abs_tol=1e-9):
        return f"{int(round(val_lakhs))}"
    return f"{val_lakhs:.2f}".rstrip("0").rstrip(".")


def format_signed_lakhs(val_lakhs: Optional[float]) -> str:
    if val_lakhs is None or math.isnan(val_lakhs):
        return "N/A"
    if math.isclose(val_lakhs, 0.0, abs_tol=1e-9):
        return "0.00"
    return f"{val_lakhs:+.2f}"


def build_dominance_table(
    spot_price: float,
    option_chain_records: List[Dict],
    step: int = 50,
) -> Tuple[int, pd.DataFrame, pd.DataFrame]:
    """
    Build the 11-strike table with columns:
    Strike | CE OI | CE ΔOI | PE OI | PE ΔOI | OI Ratio | OI Strength | ΔOI Ratio | ΔOI Strength
    """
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
            raw_ce_chg = item.get("ce_change_oi")
            raw_pe_chg = item.get("pe_change_oi")

            ce_lakhs = float(raw_ce) / LAKH_DIVISOR if raw_ce is not None else None
            pe_lakhs = float(raw_pe) / LAKH_DIVISOR if raw_pe is not None else None
            ce_chg_lakhs = float(raw_ce_chg) / LAKH_DIVISOR if raw_ce_chg is not None else None
            pe_chg_lakhs = float(raw_pe_chg) / LAKH_DIVISOR if raw_pe_chg is not None else None
        else:
            ce_lakhs = None
            pe_lakhs = None
            ce_chg_lakhs = None
            pe_chg_lakhs = None

        oi_calc = compute_strike_dominance(ce_lakhs, pe_lakhs)
        chg_calc = compute_change_oi_dominance(ce_chg_lakhs, pe_chg_lakhs)
        is_atm = strike == atm_strike
        strike_label = f"{strike:,} (ATM)" if is_atm else f"{strike:,}"

        display_rows.append(
            {
                "Strike": strike_label,
                "CE OI": format_lakhs(ce_lakhs),
                "CE ΔOI": format_signed_lakhs(ce_chg_lakhs),
                "PE OI": format_lakhs(pe_lakhs),
                "PE ΔOI": format_signed_lakhs(pe_chg_lakhs),
                "OI Ratio": oi_calc["ratio_display"],
                "OI Strength": oi_calc["strength_display"],
                "ΔOI Ratio": chg_calc["ratio_display"],
                "ΔOI Strength": chg_calc["strength_display"],
            }
        )

        meta_rows.append(
            {
                "strike": strike,
                "is_atm": is_atm,
                "dominant_side": oi_calc["dominant_side"],
                "strength": oi_calc["strength_display"],
                "chg_dominant_side": chg_calc["dominant_side"],
                "chg_strength": chg_calc["strength_display"],
            }
        )

    return atm_strike, pd.DataFrame(display_rows), pd.DataFrame(meta_rows)
