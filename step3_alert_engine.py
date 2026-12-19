from datetime import datetime
from typing import Dict, List, Optional
import pytz

IST = pytz.timezone("Asia/Kolkata")
LAKH_DIVISOR = 100_000.0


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
    usdinr_bull_pct: float = -0.30,
    crude_bull_pct: float = -1.00,
) -> List[Dict[str, object]]:
    alerts: List[Dict[str, object]] = []
    now_str = datetime.now(IST).strftime("%H:%M:%S IST")

    parsed = []
    for item in option_chain_records:
        raw_strike = item.get("strike_price")
        if raw_strike is None:
            continue
        strike = int(round(float(raw_strike)))
        ce_l = float(item.get("ce_oi") or 0) / LAKH_DIVISOR
        pe_l = float(item.get("pe_oi") or 0) / LAKH_DIVISOR
        ce_ltp = item.get("ce_ltp")
        pe_ltp = item.get("pe_ltp")
        parsed.append({
            "strike": strike,
            "ce_oi": ce_l,
            "pe_oi": pe_l,
            "ce_ltp": float(ce_ltp) if ce_ltp is not None else None,
            "pe_ltp": float(pe_ltp) if pe_ltp is not None else None,
        })

    by_strike = {r["strike"]: r for r in parsed}

    # Rule A: Solid CE Wall Overhead
    for r in parsed:
        if r["strike"] < atm_strike - step or (r["pe_oi"] <= 0 and r["ce_oi"] <= 0) or r["ce_oi"] <= r["pe_oi"]:
            continue
        ratio = (r["ce_oi"] / r["pe_oi"]) if r["pe_oi"] > 0 else float("inf")
        if ratio < min_ratio:
            continue
        if require_oi_filter and r["ce_oi"] < min_wall_oi_lakhs:
            continue
        dist_to_wall = r["strike"] - spot_price
        if require_proximity and abs(dist_to_wall) > proximity_pts:
            continue

        if use_premium_filter:
            wall_pe_ltp = r["pe_ltp"]
            below_strike = r["strike"] - step
            below_pe_ltp = (by_strike.get(below_strike) or {}).get("pe_ltp")
            matched_primary = wall_pe_ltp is not None and abs(wall_pe_ltp - primary_buy_zone) <= premium_tolerance
            matched_secondary = below_pe_ltp is not None and abs(below_pe_ltp - secondary_buy_zone) <= premium_tolerance
            if not (matched_primary or matched_secondary):
                continue

        below_strike = r["strike"] - step
        alerts.append({
            "id": f"CE_WALL_{r['strike']}_{int(round(ratio * 100))}",
            "time": now_str,
            "direction": "BEARISH REJECTION (PE WATCH)",
            "color": "#ef4444",
            "strike": r["strike"],
            "ratio_text": f"{ratio:.2f}x CE",
            "oi_text": f"{r['ce_oi']:.1f}L CE",
            "dist_text": f"{dist_to_wall:+.1f} pts",
            "plan_text": (
                f"Wall {r['strike']:,} PE zone ~{primary_buy_zone:.0f} -> ~{primary_target_zone:.0f} | "
                f"{below_strike:,} PE zone ~{secondary_buy_zone:.0f} -> ~{secondary_target_zone:.0f}"
            ),
        })

    # Rule B: Solid PE Wall Below
    for r in parsed:
        if r["strike"] > atm_strike + step or (r["pe_oi"] <= 0 and r["ce_oi"] <= 0) or r["pe_oi"] <= r["ce_oi"]:
            continue
        ratio = (r["pe_oi"] / r["ce_oi"]) if r["ce_oi"] > 0 else float("inf")
        if ratio < min_ratio:
            continue
        if require_oi_filter and r["pe_oi"] < min_wall_oi_lakhs:
            continue
        dist_to_wall = spot_price - r["strike"]
        if require_proximity and abs(dist_to_wall) > proximity_pts:
            continue

        if use_premium_filter:
            wall_ce_ltp = r["ce_ltp"]
            above_strike = r["strike"] + step
            above_ce_ltp = (by_strike.get(above_strike) or {}).get("ce_ltp")
            matched_primary = wall_ce_ltp is not None and abs(wall_ce_ltp - primary_buy_zone) <= premium_tolerance
            matched_secondary = above_ce_ltp is not None and abs(above_ce_ltp - secondary_buy_zone) <= premium_tolerance
            if not (matched_primary or matched_secondary):
                continue

        above_strike = r["strike"] + step
        alerts.append({
            "id": f"PE_WALL_{r['strike']}_{int(round(ratio * 100))}",
            "time": now_str,
            "direction": "BULLISH BOUNCE (CE WATCH)",
            "color": "#22c55e",
            "strike": r["strike"],
            "ratio_text": f"{ratio:.2f}x PE",
            "oi_text": f"{r['pe_oi']:.1f}L PE",
            "dist_text": f"{dist_to_wall:+.1f} pts",
            "plan_text": (
                f"Wall {r['strike']:,} CE zone ~{primary_buy_zone:.0f} -> ~{primary_target_zone:.0f} | "
                f"{above_strike:,} CE zone ~{secondary_buy_zone:.0f} -> ~{secondary_target_zone:.0f}"
            ),
        })

    # Rule C: Macro Confluence (USD/INR + CRUDEOILM)
    if enable_macro_alert and macro_context:
        fx = macro_context.get("usdinr")
        crude = macro_context.get("crude")
        fx_pct = getattr(fx, "change_pct", None)
        cr_pct = getattr(crude, "change_pct", None)
        if fx_pct is not None and cr_pct is not None:
            bull_fx = -abs(usdinr_bull_pct)
            bull_cr = -abs(crude_bull_pct)
            bear_fx = abs(usdinr_bull_pct)
            bear_cr = abs(crude_bull_pct)

            if fx_pct <= bull_fx and cr_pct <= bull_cr:
                alerts.append({
                    "id": f"MACRO_TAILWIND_{fx_pct:.2f}_{cr_pct:.2f}",
                    "time": now_str,
                    "direction": "MACRO TAILWIND (NIFTY UP BIAS)",
                    "color": "#22c55e",
                    "strike": atm_strike,
                    "ratio_text": f"INR {fx_pct:+.2f}%",
                    "oi_text": f"CRUDEOILM {cr_pct:+.2f}%",
                    "dist_text": "Macro",
                    "plan_text": f"USD/INR <= {bull_fx:.2f}% and CRUDEOILM <= {bull_cr:.2f}%",
                })
            elif fx_pct >= bear_fx and cr_pct >= bear_cr:
                alerts.append({
                    "id": f"MACRO_HEADWIND_{fx_pct:.2f}_{cr_pct:.2f}",
                    "time": now_str,
                    "direction": "MACRO HEADWIND (NIFTY DOWN BIAS)",
                    "color": "#ef4444",
                    "strike": atm_strike,
                    "ratio_text": f"INR {fx_pct:+.2f}%",
                    "oi_text": f"CRUDEOILM {cr_pct:+.2f}%",
                    "dist_text": "Macro",
                    "plan_text": f"USD/INR >= {bear_fx:+.2f}% and CRUDEOILM >= {bear_cr:+.2f}%",
                })

    return alerts
