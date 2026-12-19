import math
from typing import Dict, List, Optional

LAKH_DIVISOR = 100_000.0


def _to_lakhs(val: Optional[float]) -> float:
    if val is None:
        return 0.0
    try:
        f = float(val)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if math.isnan(f) or math.isinf(f) else f / LAKH_DIVISOR


def _extract_side_oi(row: Dict, side: str) -> Optional[float]:
    """Extract raw OI for CE or PE from common Upstox option chain record shapes."""
    direct_keys = ("ce_oi", "call_oi") if side == "CE" else ("pe_oi", "put_oi")
    for k in direct_keys:
        if row.get(k) is not None:
            return float(row[k])

    leg_key = "call_options" if side == "CE" else "put_options"
    market = ((row.get(leg_key) or {}).get("market_data")) or {}
    if market.get("oi") is not None:
        return float(market["oi"])
    return None


def _extract_side_change_oi(row: Dict, side: str) -> Optional[float]:
    """Extract raw Change in OI (ΔOI) for CE or PE, matching the Step 1 table source."""
    direct_keys = ("ce_change_oi", "call_change_oi") if side == "CE" else ("pe_change_oi", "put_change_oi")
    for k in direct_keys:
        if row.get(k) is not None:
            return float(row[k])

    leg_key = "call_options" if side == "CE" else "put_options"
    market = ((row.get(leg_key) or {}).get("market_data")) or {}
    if market.get("oi") is not None and market.get("prev_oi") is not None:
        return float(market["oi"]) - float(market["prev_oi"])
    return None


def analyze_spot_level_and_walls(
    spot_price: float,
    option_chain_records: List[Dict],
    atm_strike: int,
    step: int = 50,
    solid_ratio_thr: float = 5.0,
    watch_ratio_thr: float = 3.50,
    min_wall_oi_lakhs: float = 25.0,
) -> Dict[str, object]:
    """
    Identify nearest valid Support Wall (PE-dominant) and Resistance Wall (CE-dominant)
    around ATM, plus spot-level bias score, label, color, and action note.
    """
    by_strike = {
        int(round(float(r["strike_price"]))): r
        for r in option_chain_records
        if r.get("strike_price") is not None
    }

    strikes = [atm_strike + (i * step) for i in range(-6, 7)]
    support_candidates = []
    resistance_candidates = []
    bias_score = 0.0

    for s in strikes:
        row = by_strike.get(s)
        if not row:
            continue

        raw_ce = _extract_side_oi(row, "CE")
        raw_pe = _extract_side_oi(row, "PE")
        if raw_ce is None or raw_pe is None:
            continue

        ce_oi = _to_lakhs(raw_ce)
        pe_oi = _to_lakhs(raw_pe)

        if ce_oi > 0 and pe_oi > 0:
            pe_ratio = pe_oi / ce_oi
            ce_ratio = ce_oi / pe_oi
        elif pe_oi > 0:
            pe_ratio = float("inf")
            ce_ratio = 0.0
        elif ce_oi > 0:
            ce_ratio = float("inf")
            pe_ratio = 0.0
        else:
            pe_ratio = 0.0
            ce_ratio = 0.0

        dist_weight = 1.0 / (1.0 + abs(s - spot_price) / 150.0)
        if pe_ratio >= watch_ratio_thr and pe_oi >= min_wall_oi_lakhs:
            weight = min(pe_ratio, 10.0) * dist_weight
            bias_score += weight
            if s <= spot_price + (step * 0.5):
                support_candidates.append(
                    {
                        "strike": s,
                        "ratio": pe_ratio,
                        "pe_oi": pe_oi,
                        "ce_oi": ce_oi,
                    }
                )
        elif ce_ratio >= watch_ratio_thr and ce_oi >= min_wall_oi_lakhs:
            weight = min(ce_ratio, 10.0) * dist_weight
            bias_score -= weight
            if s >= spot_price - (step * 0.5):
                resistance_candidates.append(
                    {
                        "strike": s,
                        "ratio": ce_ratio,
                        "pe_oi": pe_oi,
                        "ce_oi": ce_oi,
                    }
                )

    support_wall = max(
        support_candidates,
        key=lambda w: (w["ratio"] >= solid_ratio_thr, w["pe_oi"], -abs(w["strike"] - spot_price)),
        default=None,
    )
    resistance_wall = max(
        resistance_candidates,
        key=lambda w: (w["ratio"] >= solid_ratio_thr, w["ce_oi"], -abs(w["strike"] - spot_price)),
        default=None,
    )

    if bias_score >= 4.0:
        bias_label = "BULLISH SUPPORT EDGE"
        bias_color = "#22c55e"
        action_note = "PE walls dominate below spot; favor buying dips over shorting."
    elif bias_score <= -4.0:
        bias_label = "BEARISH RESISTANCE EDGE"
        bias_color = "#ef4444"
        action_note = "CE walls dominate above spot; favor fading rips over bottom-fishing."
    else:
        bias_label = "BALANCED / RANGE-BOUND"
        bias_color = "#eab308"
        action_note = "Spot is mid-range between walls — wait for arrival at Support or Resistance."

    return {
        "bias_label": bias_label,
        "bias_color": bias_color,
        "bias_score": bias_score,
        "support_wall": support_wall,
        "resistance_wall": resistance_wall,
        "action_note": action_note,
    }


def analyze_zone_pressure(
    option_chain_records: List[Dict],
    atm_strike: int,
    step: int = 50,
    flow_share_threshold: float = 60.0,
    battle_ratio_threshold: float = 1.50,
    support_wall: Optional[Dict] = None,
    resistance_wall: Optional[Dict] = None,
) -> Dict[str, object]:
    """
    Compute Ladder Flow (ATM ± 5), Battle Zone Pressure (ATM ± 1),
    flow share %, unwinding context, and intraday wall-defense checks.
    """
    by_strike = {
        int(round(float(r["strike_price"]))): r
        for r in option_chain_records
        if r.get("strike_price") is not None
    }

    ladder_strikes = [atm_strike + (i * step) for i in range(-5, 6)]
    battle_strikes = [atm_strike - step, atm_strike, atm_strike + step]

    def sum_delta(strikes: List[int]):
        pe_sum = 0.0
        ce_sum = 0.0
        for s in strikes:
            row = by_strike.get(s)
            if not row:
                continue
            raw_pe = _extract_side_change_oi(row, "PE")
            raw_ce = _extract_side_change_oi(row, "CE")
            if raw_pe is not None:
                pe_sum += _to_lakhs(raw_pe)
            if raw_ce is not None:
                ce_sum += _to_lakhs(raw_ce)
        return pe_sum, ce_sum

    ladder_pe, ladder_ce = sum_delta(ladder_strikes)
    battle_pe, battle_ce = sum_delta(battle_strikes)

    pos_pe = max(ladder_pe, 0.0)
    pos_ce = max(ladder_ce, 0.0)
    pos_total = pos_pe + pos_ce

    if pos_total > 0:
        pe_share = (pos_pe / pos_total) * 100.0
        ce_share = (pos_ce / pos_total) * 100.0
    else:
        pe_share = 50.0
        ce_share = 50.0

    # Unwinding context when one or both legs are negative
    unwind_parts = []
    if ladder_pe < 0:
        unwind_parts.append(f"PE unwind {ladder_pe:.1f}L")
    if ladder_ce < 0:
        unwind_parts.append(f"CE unwind {ladder_ce:.1f}L")
    unwind_note = " · ".join(unwind_parts) if unwind_parts else "Fresh buildup both sides"

    if ladder_pe > ladder_ce and ladder_ce > 0:
        ladder_ratio_text = f"{ladder_pe / ladder_ce:.2f}x PE"
    elif ladder_ce > ladder_pe and ladder_pe > 0:
        ladder_ratio_text = f"{ladder_ce / ladder_pe:.2f}x CE"
    elif ladder_pe > 0 and ladder_ce <= 0:
        ladder_ratio_text = "Max PE (CE Unwind)" if ladder_ce < 0 else "Max PE"
    elif ladder_ce > 0 and ladder_pe <= 0:
        ladder_ratio_text = "Max CE (PE Unwind)" if ladder_pe < 0 else "Max CE"
    elif ladder_pe < 0 and ladder_ce < 0:
        ladder_ratio_text = "Both Unwinding"
    else:
        ladder_ratio_text = "Balanced"

    if battle_pe > battle_ce and battle_ce > 0:
        battle_ratio = battle_pe / battle_ce
        battle_side = "PE"
        battle_ratio_text = f"{battle_ratio:.2f}x PE"
    elif battle_ce > battle_pe and battle_pe > 0:
        battle_ratio = battle_ce / battle_pe
        battle_side = "CE"
        battle_ratio_text = f"{battle_ratio:.2f}x CE"
    elif battle_pe > 0 and battle_ce <= 0:
        battle_ratio = float("inf")
        battle_side = "PE"
        battle_ratio_text = "Max PE (CE Unwind)" if battle_ce < 0 else "Max PE"
    elif battle_ce > 0 and battle_pe <= 0:
        battle_ratio = float("inf")
        battle_side = "CE"
        battle_ratio_text = "Max CE (PE Unwind)" if battle_pe < 0 else "Max CE"
    else:
        battle_ratio = 1.0
        battle_side = "Balanced"
        battle_ratio_text = "1.00x"

    bullish_ladder = pe_share >= flow_share_threshold
    bearish_ladder = ce_share >= flow_share_threshold
    bullish_battle = battle_side == "PE" and battle_ratio >= battle_ratio_threshold
    bearish_battle = battle_side == "CE" and battle_ratio >= battle_ratio_threshold

    if bullish_ladder and bullish_battle:
        regime = "BULLISH ACCUMULATION"
        verdict = "BULLISH BUY-ON-DIP BIAS"
        note = "Strong underlying PE flow; avoid waiting for a deep bottom."
        color = "#22c55e"
        bar_pct = pe_share
    elif bearish_ladder and bearish_battle:
        regime = "BEARISH DISTRIBUTION"
        verdict = "BEARISH SELL-ON-RISE BIAS"
        note = "Heavy CE flow; watch for rejections rather than bottom-fishing CE."
        color = "#ef4444"
        bar_pct = ce_share
    else:
        regime = "MIXED / CHOP FLOW"
        verdict = "CHOP / NO EDGE"
        note = "Ladder and Battle Zone are not aligned; protect morning profits."
        color = "#eab308"
        bar_pct = max(pe_share, ce_share)

    def wall_delta_note(wall: Optional[Dict], side: str) -> str:
        if not wall:
            return ""
        row = by_strike.get(int(wall["strike"]))
        if not row:
            return ""
        raw_chg = _extract_side_change_oi(row, side)
        if raw_chg is None:
            return ""
        d_val = _to_lakhs(raw_chg)
        if d_val > 0.05:
            status = "Defending (+ΔOI)"
        elif d_val < -0.05:
            status = "Unwinding (-ΔOI)"
        else:
            status = "Flat"
        return f" · Intraday ΔOI {d_val:+.1f}L ({status})"

    return {
        "regime": regime,
        "verdict": verdict,
        "note": note,
        "color": color,
        "pe_share": pe_share,
        "ce_share": ce_share,
        "bar_pct": round(bar_pct, 1),
        "unwind_note": unwind_note,
        "ladder_pe": ladder_pe,
        "ladder_ce": ladder_ce,
        "ladder_ratio_text": ladder_ratio_text,
        "battle_pe": battle_pe,
        "battle_ce": battle_ce,
        "battle_ratio_text": battle_ratio_text,
        "support_delta_note": wall_delta_note(support_wall, "PE"),
        "resistance_delta_note": wall_delta_note(resistance_wall, "CE"),
    }
