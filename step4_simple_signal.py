from typing import Dict, List, Optional


def build_step4_decision(
    spot_price: float,
    atm_strike: int,
    step2: Dict,
    zone_pressure: Dict,
    active_alerts: List[Dict],
    macro_ctx: Optional[Dict] = None,
    context_snap: Optional[Dict] = None,
    wall_ratio_trigger: float = 5.0,
    max_distance_pts: float = 120.0,
    step: int = 50,
    primary_buy_zone: float = 32.0,
    secondary_buy_zone: float = 11.0,
    usdinr_bull_pct: float = -0.33,
    crude_bull_pct: float = -1.00,
) -> Dict[str, object]:
    """
    Step 4 Easy Decision Engine:
    Outputs ONE simple call (BUY CE / BUY PE / HOLD / NO TRADE) + match % + reason.
    """
    sup = step2.get("support_wall")
    res = step2.get("resistance_wall")
    regime = str(zone_pressure.get("regime") or "").upper()

    pe_score = 0
    ce_score = 0
    reasons: List[str] = []

    if "BULLISH" in regime:
        ce_score += 20
        reasons.append("Zone ΔOI bullish (PE build / CE unwind)")
    elif "BEARISH" in regime:
        pe_score += 20
        reasons.append("Zone ΔOI bearish (CE build / PE unwind)")

    if res and float(res.get("ratio") or 0) >= wall_ratio_trigger:
        res_strike = int(res["strike"])
        dist_res = float(res_strike) - float(spot_price)
        if abs(dist_res) <= max_distance_pts:
            pe_score += 35
            reasons.append(f"{res_strike:,} CE wall {res['ratio']:.1f}x ({dist_res:+.0f} pts)")
        else:
            reasons.append(f"{res_strike:,} CE wall {res['ratio']:.1f}x (far: {dist_res:+.0f} pts)")

    if sup and float(sup.get("ratio") or 0) >= wall_ratio_trigger:
        sup_strike = int(sup["strike"])
        dist_sup = float(spot_price) - float(sup_strike)
        if abs(dist_sup) <= max_distance_pts:
            ce_score += 35
            reasons.append(f"{sup_strike:,} PE wall {sup['ratio']:.1f}x ({dist_sup:+.0f} pts)")
        else:
            reasons.append(f"{sup_strike:,} PE wall {sup['ratio']:.1f}x (far: {dist_sup:+.0f} pts)")

    for al in active_alerts or []:
        direction = str(al.get("direction") or "").upper()
        if "PE WATCH" in direction or "HEADWIND" in direction:
            pe_score += 15
        if "CE WATCH" in direction or "TAILWIND" in direction:
            ce_score += 15

    if macro_ctx:
        fx_pct = getattr(macro_ctx.get("usdinr"), "change_pct", None)
        cr_pct = getattr(macro_ctx.get("crude"), "change_pct", None)
        if fx_pct is not None and cr_pct is not None:
            bull_fx = -abs(usdinr_bull_pct)
            bull_cr = -abs(crude_bull_pct)
            bear_fx = abs(usdinr_bull_pct)
            bear_cr = abs(crude_bull_pct)

            if fx_pct <= bull_fx and cr_pct <= bull_cr:
                ce_score += 15
                reasons.append(f"Macro UP (INR {fx_pct:+.2f}%, Crude {cr_pct:+.2f}%)")
            elif fx_pct >= bear_fx and cr_pct >= bear_cr:
                pe_score += 15
                reasons.append(f"Macro DOWN (INR {fx_pct:+.2f}%, Crude {cr_pct:+.2f}%)")

    basis = (context_snap or {}).get("fut_basis_pts")
    if basis is not None and abs(float(basis)) >= 40:
        reasons.append(f"FUT basis {float(basis):+.1f} pts")

    if pe_score >= 55 and pe_score - ce_score >= 15:
        action = "BUY PE"
        pct = min(90, max(55, pe_score))
        color = "#ef4444"
        strike_hint = (
            f"Near {int(res['strike']):,} PE (ref ~{secondary_buy_zone:.0f} / ~{primary_buy_zone:.0f})"
            if res
            else f"ATM {atm_strike:,} PE"
        )
    elif ce_score >= 55 and ce_score - pe_score >= 15:
        action = "BUY CE"
        pct = min(90, max(55, ce_score))
        color = "#22c55e"
        strike_hint = (
            f"Near {int(sup['strike']):,} CE (ref ~{secondary_buy_zone:.0f} / ~{primary_buy_zone:.0f})"
            if sup
            else f"ATM {atm_strike:,} CE"
        )
    else:
        action = "HOLD / NO TRADE"
        pct = max(40, min(65, 100 - abs(ce_score - pe_score)))
        color = "#f59e0b"
        strike_hint = f"Wait near walls (ATM {atm_strike:,}, step {step})"

    return {
        "action": action,
        "confidence_pct": pct,
        "color": color,
        "strike_hint": strike_hint,
        "reason": " · ".join(reasons) if reasons else "Signals mixed; wait for confirmation.",
    }
