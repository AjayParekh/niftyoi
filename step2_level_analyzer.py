from typing import Dict, List, Optional

LAKH_DIVISOR = 100_000.0


def analyze_spot_level_and_walls(
    spot_price: float,
    option_chain_records: List[Dict],
    atm_strike: int,
    step: int = 50,
    solid_ratio_thr: float = 5.00,
    watch_ratio_thr: float = 3.50,
    min_wall_oi_lakhs: float = 25.0,
    window_strikes: int = 5,
) -> Dict[str, object]:
    """
    Step 2 Layer (read-only on top of Step 1 data):
    - Identifies solid/strong Support (PE) below spot & Resistance (CE) above spot
      filtering out thin-OI traps via `min_wall_oi_lakhs`.
    - Computes a distance-weighted Spot Dominance Score (-100 CE/Bearish to +100 PE/Bullish).
    """
    target_strikes = {
        atm_strike + (i * step) for i in range(-window_strikes, window_strikes + 1)
    }

    rows = []
    for item in option_chain_records:
        raw_strike = item.get("strike_price")
        if raw_strike is None:
            continue
        strike = int(round(float(raw_strike)))
        if strike not in target_strikes:
            continue

        ce_l = float(item.get("ce_oi") or 0) / LAKH_DIVISOR
        pe_l = float(item.get("pe_oi") or 0) / LAKH_DIVISOR

        if ce_l <= 0 and pe_l <= 0:
            continue

        if pe_l > ce_l:
            ratio = (pe_l / ce_l) if ce_l > 0 else float("inf")
            side = "PE"
            dom_oi = pe_l
        elif ce_l > pe_l:
            ratio = (ce_l / pe_l) if pe_l > 0 else float("inf")
            side = "CE"
            dom_oi = ce_l
        else:
            ratio = 1.0
            side = "Balanced"
            dom_oi = pe_l

        rows.append(
            {
                "strike": strike,
                "ce_oi": ce_l,
                "pe_oi": pe_l,
                "ratio": ratio,
                "side": side,
                "dom_oi": dom_oi,
                "dist_pts": round(strike - spot_price, 2),
            }
        )

    rows.sort(key=lambda r: r["strike"])

    # 1. Find nearest qualified Support Wall (PE dominant, at or below spot)
    support_wall: Optional[Dict] = None
    pe_candidates = [
        r
        for r in rows
        if r["strike"] <= atm_strike
        and r["side"] == "PE"
        and r["ratio"] >= watch_ratio_thr
        and r["dom_oi"] >= min_wall_oi_lakhs
    ]
    if pe_candidates:
        # Prefer solid walls (>= solid_ratio_thr) closest to spot, else strongest watch wall
        solid_pe = [r for r in pe_candidates if r["ratio"] >= solid_ratio_thr]
        pool = solid_pe if solid_pe else pe_candidates
        support_wall = max(pool, key=lambda r: r["strike"])

    # 2. Find nearest qualified Resistance Wall (CE dominant, at or above spot)
    resistance_wall: Optional[Dict] = None
    ce_candidates = [
        r
        for r in rows
        if r["strike"] >= atm_strike
        and r["side"] == "CE"
        and r["ratio"] >= watch_ratio_thr
        and r["dom_oi"] >= min_wall_oi_lakhs
    ]
    if ce_candidates:
        solid_ce = [r for r in ce_candidates if r["ratio"] >= solid_ratio_thr]
        pool = solid_ce if solid_ce else ce_candidates
        resistance_wall = min(pool, key=lambda r: r["strike"])

    # 3. Distance-weighted Dominance Bias Score around current Spot (-100 to +100)
    weighted_pe = 0.0
    weighted_ce = 0.0
    for r in rows:
        strike_steps = abs(r["strike"] - atm_strike) / step
        weight = 1.0 / (1.0 + strike_steps)
        weighted_pe += r["pe_oi"] * weight
        weighted_ce += r["ce_oi"] * weight

    total_weighted = weighted_pe + weighted_ce
    if total_weighted > 0:
        bias_score = round(((weighted_pe - weighted_ce) / total_weighted) * 100.0, 1)
    else:
        bias_score = 0.0

    # 4. Directional Read & Reversal Context
    if bias_score >= 20:
        bias_label = "BULLISH SUPPORT EDGE"
        bias_color = "#22c55e"
    elif bias_score <= -20:
        bias_label = "BEARISH RESISTANCE EDGE"
        bias_color = "#ef4444"
    else:
        bias_label = "BALANCED / RANGE-BOUND"
        bias_color = "#9ca3af"

    # Check proximity to walls (within 40 points)
    action_note = "Spot is mid-range between walls — wait for arrival at Support or Resistance."
    if resistance_wall and 0 <= (resistance_wall["strike"] - spot_price) <= 40:
        action_note = (
            f"Near CE Wall {resistance_wall['strike']:,} ({resistance_wall['ratio']:.2f}x CE, "
            f"{resistance_wall['dom_oi']:.1f}L) — watch for upside rejection if ratio holds."
        )
    elif support_wall and 0 <= (spot_price - support_wall["strike"]) <= 40:
        action_note = (
            f"Near PE Wall {support_wall['strike']:,} ({support_wall['ratio']:.2f}x PE, "
            f"{support_wall['dom_oi']:.1f}L) — watch for downside bounce if ratio holds."
        )

    return {
        "bias_score": bias_score,
        "bias_label": bias_label,
        "bias_color": bias_color,
        "support_wall": support_wall,
        "resistance_wall": resistance_wall,
        "action_note": action_note,
        "min_wall_oi_lakhs": min_wall_oi_lakhs,
    }
