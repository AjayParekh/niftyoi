from datetime import datetime
from typing import Dict, List, Optional
import pytz

IST = pytz.timezone("Asia/Kolkata")
LAKH_DIVISOR = 100_000.0


def classify_wall_state(
    side: str,
    strike: int,
    spot_price: float,
    chg_oi_lakhs: Optional[float],
    pierce_pts: float = 10.0,
) -> str:
    chg = float(chg_oi_lakhs or 0.0)
    if side == "CE":
        pierced = spot_price > (strike + pierce_pts)
    else:
        pierced = spot_price < (strike - pierce_pts)

    if pierced and chg < 0:
        return "WALL BREAK (UNWIND FUEL)"
    if chg > 0:
        return "WALL HOLD (DEFENDING)"
    return "WALL WATCH (FLAT/MIXED)"


def evaluate_wall_alerts(
    spot_price: float,
    option_chain_records: List[Dict],
    atm_strike: int,
    step: int = 50,
    min_ratio: float = 5.00,
    min_wall_oi_lakhs: float = 25.0,
    proximity_pts: float = 35.0,
    require_oi_filter: bool = True,
    require_proximity: bool = True,
    primary_buy_zone: float = 32.0,
    primary_target_zone: float = 100.0,
    secondary_buy_zone: float = 11.0,
    secondary_target_zone: float = 50.0,
    use_premium_filter: bool = False,
    premium_tolerance: float = 3.0,
    macro_context: Optional[Dict] = None,
    enable_macro_alert: bool = True,
    usdinr_bull_pct: float = -0.33,
    crude_bull_pct: float = -1.00,
    context_snapshot: Optional[Dict] = None,
    enable_context_alert: bool = True,
) -> List[Dict[str, object]]:
    alerts: List[Dict[str, object]] = []
    now_str = datetime.now(IST).strftime("%H:%M:%S IST")

    parsed = []
    for item in option_chain_records or []:
        raw_strike = item.get("strike_price")
        if raw_strike is None:
            continue
        strike = int(round(float(raw_strike)))
        ce_l = float(item.get("ce_oi") or 0) / LAKH_DIVISOR
        pe_l = float(item.get("pe_oi") or 0) / LAKH_DIVISOR
        ce_chg_l = float(item.get("ce_change_oi") or 0) / LAKH_DIVISOR
        pe_chg_l = float(item.get("pe_change_oi") or 0) / LAKH_DIVISOR
        ce_ltp = item.get("ce_ltp")
        pe_ltp = item.get("pe_ltp")
        parsed.append(
            {
                "strike": strike,
                "ce_oi": ce_l,
                "pe_oi": pe_l,
                "ce_chg_oi": ce_chg_l,
                "pe_chg_oi": pe_chg_l,
                "ce_ltp": float(ce_ltp) if ce_ltp is not None else None,
                "pe_ltp": float(pe_ltp) if pe_ltp is not None else None,
            }
        )

    by_strike = {r["strike"]: r for r in parsed}

    # Rule A: Solid CE Wall Overhead
    for r in parsed:
        if (
            r["strike"] < atm_strike - step
            or (r["pe_oi"] <= 0 and r["ce_oi"] <= 0)
            or r["ce_oi"] <= r["pe_oi"]
        ):
            continue
        ratio = (r["ce_oi"] / r["pe_oi"]) if r["pe_oi"] > 0 else float("inf")
        if ratio < min_ratio:
            continue
        if require_oi_filter and r["ce_oi"] < min_wall_oi_lakhs:
            continue
        dist_to_wall = r["strike"] - spot_price
        if require_proximity and abs(dist_to_wall) > proximity_pts:
            continue

        below_strike = r["strike"] - step
        if use_premium_filter:
            wall_pe_ltp = r["pe_ltp"]
            below_pe_ltp = (by_strike.get(below_strike) or {}).get("pe_ltp")
            matched_primary = (
                wall_pe_ltp is not None
                and abs(wall_pe_ltp - primary_buy_zone) <= premium_tolerance
            )
            matched_secondary = (
                below_pe_ltp is not None
                and abs(below_pe_ltp - secondary_buy_zone) <= premium_tolerance
            )
            if not (matched_primary or matched_secondary):
                continue

        wall_state = classify_wall_state("CE", r["strike"], spot_price, r["ce_chg_oi"])
        alerts.append(
            {
                "id": f"CE_WALL_{r['strike']}_{int(round(ratio * 100))}_{wall_state[:6]}",
                "time": now_str,
                "direction": f"OPINION: PE WATCH · {wall_state}",
                "color": "#ef4444",
                "strike": r["strike"],
                "ratio_text": f"{ratio:.2f}x CE",
                "oi_text": f"{r['ce_oi']:.1f}L CE (Δ{r['ce_chg_oi']:+.1f}L)",
                "dist_text": f"{dist_to_wall:+.1f} pts",
                "plan_text": (
                    f"ITM/Zone ref ~{secondary_buy_zone:.0f} (tgt ~{secondary_target_zone:.0f}) | "
                    f"Next/OTM ref ~{primary_buy_zone:.0f} (tgt ~{primary_target_zone:.0f})"
                ),
            }
        )

    # Rule B: Solid PE Wall Below
    for r in parsed:
        if (
            r["strike"] > atm_strike + step
            or (r["pe_oi"] <= 0 and r["ce_oi"] <= 0)
            or r["pe_oi"] <= r["ce_oi"]
        ):
            continue
        ratio = (r["pe_oi"] / r["ce_oi"]) if r["ce_oi"] > 0 else float("inf")
        if ratio < min_ratio:
            continue
        if require_oi_filter and r["pe_oi"] < min_wall_oi_lakhs:
            continue
        dist_to_wall = spot_price - r["strike"]
        if require_proximity and abs(dist_to_wall) > proximity_pts:
            continue

        above_strike = r["strike"] + step
        if use_premium_filter:
            wall_ce_ltp = r["ce_ltp"]
            above_ce_ltp = (by_strike.get(above_strike) or {}).get("ce_ltp")
            matched_primary = (
                wall_ce_ltp is not None
                and abs(wall_ce_ltp - primary_buy_zone) <= premium_tolerance
            )
            matched_secondary = (
                above_ce_ltp is not None
                and abs(above_ce_ltp - secondary_buy_zone) <= premium_tolerance
            )
            if not (matched_primary or matched_secondary):
                continue

        wall_state = classify_wall_state("PE", r["strike"], spot_price, r["pe_chg_oi"])
        alerts.append(
            {
                "id": f"PE_WALL_{r['strike']}_{int(round(ratio * 100))}_{wall_state[:6]}",
                "time": now_str,
                "direction": f"OPINION: CE WATCH · {wall_state}",
                "color": "#22c55e",
                "strike": r["strike"],
                "ratio_text": f"{ratio:.2f}x PE",
                "oi_text": f"{r['pe_oi']:.1f}L PE (Δ{r['pe_chg_oi']:+.1f}L)",
                "dist_text": f"{dist_to_wall:+.1f} pts",
                "plan_text": (
                    f"ITM/Zone ref ~{secondary_buy_zone:.0f} (tgt ~{secondary_target_zone:.0f}) | "
                    f"Next/OTM ref ~{primary_buy_zone:.0f} (tgt ~{primary_target_zone:.0f})"
                ),
            }
        )

    # Rule C: Macro Confluence (Bias-only + Divergence/Squeeze guard)
    if enable_macro_alert and macro_context:
        fx = macro_context.get("usdinr")
        crude = macro_context.get("crude")
        fx_pct = getattr(fx, "change_pct", None)
        cr_pct = getattr(crude, "change_pct", None)
        basis = (context_snapshot or {}).get("fut_basis_pts")
        vix = (context_snapshot or {}).get("vix")
        dte = (context_snapshot or {}).get("dte")

        if fx_pct is not None and cr_pct is not None:
            bull_fx = -abs(usdinr_bull_pct)
            bull_cr = -abs(crude_bull_pct)
            bear_fx = abs(usdinr_bull_pct)
            bear_cr = abs(crude_bull_pct)

            if fx_pct <= bull_fx and cr_pct <= bull_cr:
                alerts.append(
                    {
                        "id": "MACRO_TAILWIND_BIAS",
                        "time": now_str,
                        "direction": "MACRO TAILWIND (BIAS ONLY — NOT ENTRY)",
                        "color": "#22c55e",
                        "strike": atm_strike,
                        "ratio_text": f"INR {fx_pct:+.2f}%",
                        "oi_text": f"CRUDEOILM {cr_pct:+.2f}%",
                        "dist_text": "Macro",
                        "plan_text": f"USD/INR <= {bull_fx:.2f}% & CRUDEOILM <= {bull_cr:.2f}%; confirm with spot/FUT.",
                    }
                )
            elif fx_pct >= bear_fx and cr_pct >= bear_cr:
                squeeze_flag = (
                    (basis is not None and float(basis) >= 50.0)
                    or (dte is not None and int(dte) == 0 and vix is not None and float(vix) < 15.0)
                )
                alerts.append(
                    {
                        "id": f"MACRO_HEADWIND_{'SQUEEZE' if squeeze_flag else 'BIAS'}",
                        "time": now_str,
                        "direction": (
                            "MACRO HEADWIND + SQUEEZE RISK"
                            if squeeze_flag
                            else "MACRO HEADWIND (BIAS ONLY — NOT ENTRY)"
                        ),
                        "color": "#f59e0b" if squeeze_flag else "#ef4444",
                        "strike": atm_strike,
                        "ratio_text": f"INR {fx_pct:+.2f}%",
                        "oi_text": f"CRUDEOILM {cr_pct:+.2f}%",
                        "dist_text": "Macro",
                        "plan_text": (
                            "INR & Crude bear Nifty, but FUT premium/low VIX warns of V-reversal & short covering."
                            if squeeze_flag
                            else f"USD/INR >= {bear_fx:+.2f}% & CRUDEOILM >= {bear_cr:.2f}%; avoid chasing."
                        ),
                    }
                )
            elif (fx_pct * cr_pct) < 0:
                alerts.append(
                    {
                        "id": "MACRO_MIXED_DIVERGENCE",
                        "time": now_str,
                        "direction": "MACRO DIVERGENCE (CHOP WARNING)",
                        "color": "#eab308",
                        "strike": atm_strike,
                        "ratio_text": f"INR {fx_pct:+.2f}%",
                        "oi_text": f"CRUDEOILM {cr_pct:+.2f}%",
                        "dist_text": "Macro",
                        "plan_text": "INR and Crude disagree; cut size or stay flat.",
                    }
                )

    # Rule D: Futures Basis & VIX Context
    if enable_context_alert and context_snapshot:
        basis = context_snapshot.get("fut_basis_pts")
        vix = context_snapshot.get("vix")
        regime = context_snapshot.get("expiry_regime")
        dte = context_snapshot.get("dte")

        if basis is not None and abs(float(basis)) >= 40.0:
            side_txt = "PREMIUM" if float(basis) > 0 else "DISCOUNT"
            alerts.append(
                {
                    "id": f"FUT_BASIS_{side_txt}",
                    "time": now_str,
                    "direction": f"NIFTY FUT {side_txt} REGIME",
                    "color": "#38bdf8" if float(basis) > 0 else "#f59e0b",
                    "strike": atm_strike,
                    "ratio_text": f"Basis {float(basis):+.1f} pts",
                    "oi_text": f"DTE {dte if dte is not None else '?'}",
                    "dist_text": regime or "FUT",
                    "plan_text": "Wide basis can fuel late-day covering; do not short blindly.",
                }
            )
        if vix is not None and float(vix) >= 18.0:
            alerts.append(
                {
                    "id": "VIX_SPIKE_GUARD",
                    "time": now_str,
                    "direction": "HIGH VOLATILITY (VIX GUARD)",
                    "color": "#f59e0b",
                    "strike": atm_strike,
                    "ratio_text": f"VIX {float(vix):.2f}",
                    "oi_text": f"DTE {dte if dte is not None else '?'}",
                    "dist_text": "Vol",
                    "plan_text": "Reduce size; walls break faster when VIX is elevated.",
                }
            )

    return alerts
