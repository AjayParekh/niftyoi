from typing import Dict, List, Optional

LAKH_DIVISOR = 100_000.0


def _find_strongest_wall(
    rows: List[Dict],
    side: str,  # "PE" for support below spot, "CE" for resistance above spot
    spot_price: float,
    solid_ratio_thr: float,
    min_wall_oi_lakhs: float,
    pierce_pts: float = 10.0,
) -> Optional[Dict]:
    candidates: List[Dict] = []

    for r in rows:
        strike = r["strike"]
        ce_oi = r["ce_oi"]
        pe_oi = r["pe_oi"]
        ce_chg = r["ce_chg_oi"]
        pe_chg = r["pe_chg_oi"]

        if side == "PE":
            if strike > spot_price + 25 or pe_oi <= 0:
                continue
            ratio = (pe_oi / ce_oi) if ce_oi > 0 else float("inf")
            if ratio < solid_ratio_thr or pe_oi < min_wall_oi_lakhs:
                continue
            state = (
                "BREAK / UNWIND"
                if (spot_price < strike - pierce_pts and pe_chg < 0)
                else ("DEFENDING" if pe_chg >= 0 else "UNWINDING")
            )
            candidates.append(
                {
                    "strike": strike,
                    "side": "PE",
                    "ratio": ratio,
                    "pe_oi": pe_oi,
                    "ce_oi": ce_oi,
                    "chg_oi": pe_chg,
                    "state": state,
                    "dist": abs(spot_price - strike),
                }
            )
        else:
            if strike < spot_price - 25 or ce_oi <= 0:
                continue
            ratio = (ce_oi / pe_oi) if pe_oi > 0 else float("inf")
            if ratio < solid_ratio_thr or ce_oi < min_wall_oi_lakhs:
                continue
            state = (
                "BREAK / UNWIND"
                if (spot_price > strike + pierce_pts and ce_chg < 0)
                else ("DEFENDING" if ce_chg >= 0 else "UNWINDING")
            )
            candidates.append(
                {
                    "strike": strike,
                    "side": "CE",
                    "ratio": ratio,
                    "ce_oi": ce_oi,
                    "pe_oi": pe_oi,
                    "chg_oi": ce_chg,
                    "state": state,
                    "dist": abs(strike - spot_price),
                }
            )

    if not candidates:
        return None
    candidates.sort(key=lambda x: (x["dist"], -x["ratio"]))
    return candidates[0]


def analyze_walls_only(
    spot_price: float,
    option_chain_records: List[Dict],
    atm_strike: int,
    step: int = 50,
    solid_ratio_thr: float = 5.0,
    min_wall_oi_lakhs: float = 25.0,
) -> Dict[str, object]:
    rows: List[Dict] = []
    for item in option_chain_records or []:
        raw_strike = item.get("strike_price")
        if raw_strike is None:
            continue
        rows.append(
            {
                "strike": int(round(float(raw_strike))),
                "ce_oi": float(item.get("ce_oi") or 0) / LAKH_DIVISOR,
                "pe_oi": float(item.get("pe_oi") or 0) / LAKH_DIVISOR,
                "ce_chg_oi": float(item.get("ce_change_oi") or 0) / LAKH_DIVISOR,
                "pe_chg_oi": float(item.get("pe_change_oi") or 0) / LAKH_DIVISOR,
            }
        )

    support_wall = _find_strongest_wall(rows, "PE", spot_price, solid_ratio_thr, min_wall_oi_lakhs)
    resistance_wall = _find_strongest_wall(rows, "CE", spot_price, solid_ratio_thr, min_wall_oi_lakhs)

    if support_wall and resistance_wall:
        if support_wall["state"] == "BREAK / UNWIND" and resistance_wall["state"] != "BREAK / UNWIND":
            bias_label, bias_color = "SUPPORT BREAKING (DOWN RISK)", "#ef4444"
        elif resistance_wall["state"] == "BREAK / UNWIND" and support_wall["state"] != "BREAK / UNWIND":
            bias_label, bias_color = "RESISTANCE BREAKING (UP RISK)", "#22c55e"
        else:
            bias_label, bias_color = "WALLS ACTIVE (RANGE / CHECK ΔOI)", "#eab308"
    elif support_wall:
        bias_label, bias_color = "PE FLOOR ONLY", "#22c55e"
    elif resistance_wall:
        bias_label, bias_color = "CE CEILING ONLY", "#ef4444"
    else:
        bias_label, bias_color = "NO SOLID WALL", "#9ca3af"

    return {
        "atm_strike": atm_strike,
        "step": step,
        "support_wall": support_wall,
        "resistance_wall": resistance_wall,
        "bias_label": bias_label,
        "bias_color": bias_color,
    }
