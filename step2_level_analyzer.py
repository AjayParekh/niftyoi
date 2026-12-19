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

    strikes = [atm_strike + (i * step) for i in range(-5, 6)]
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
```[cite: 35]

### 3. `app.py` (Full Code)
```python
from datetime import datetime
import pytz
import streamlit as st
from streamlit_autorefresh import st_autorefresh

from data_fetcher import RAW_ACCESS_TOKEN, UpstoxFetchError, UpstoxNiftyFetcher
from dominance_engine import build_dominance_table
from step2_level_analyzer import analyze_spot_level_and_walls, analyze_zone_pressure
from step3_alert_engine import evaluate_wall_alerts

IST = pytz.timezone("Asia/Kolkata")

st.set_page_config(
    page_title="NIFTY OI DOMINANCE",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
    <style>
        .block-container {
            max-width: 1440px;
            padding-top: 0.85rem;
            padding-bottom: 1.2rem;
        }
        .header-row {
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 8px;
            margin-bottom: 0.25rem;
        }
        .title-text {
            font-size: 1.2rem;
            font-weight: 800;
            letter-spacing: 0.03em;
            margin: 0;
        }
        .live-badge {
            background-color: rgba(22, 163, 74, 0.18);
            color: #15803d;
            border: 1px solid rgba(21, 128, 61, 0.35);
            font-size: 0.78rem;
            font-weight: 700;
            padding: 0.22rem 0.65rem;
            border-radius: 999px;
            white-space: nowrap;
        }
        .spot-price {
            font-size: 2.15rem;
            font-weight: 800;
            color: #16a34a;
            line-height: 1.1;
            margin: 0.15rem 0 0.25rem 0;
        }
        .meta-line {
            font-size: 0.8rem;
            opacity: 0.8;
            margin-bottom: 0.6rem;
        }
        .step2-card {
            background-color: rgba(128, 128, 128, 0.07);
            border: 1px solid rgba(128, 128, 128, 0.22);
            border-radius: 12px;
            padding: 12px 14px;
            margin-top: 0.4rem;
        }
        .step2-title {
            font-size: 0.76rem;
            font-weight: 700;
            letter-spacing: 0.04em;
            opacity: 0.8;
            text-transform: uppercase;
            margin-bottom: 4px;
        }
        .alert-card {
            background-color: rgba(128, 128, 128, 0.07);
            border: 1px solid rgba(128, 128, 128, 0.22);
            border-left-width: 4px;
            border-radius: 10px;
            padding: 10px 12px;
            margin-top: 0.5rem;
            font-size: 0.84rem;
        }
        .nowrap-tag {
            white-space: nowrap;
        }
        @media (max-width: 640px) {
            .block-container {
                padding-left: 0.65rem !important;
                padding-right: 0.65rem !important;
                padding-top: 0.6rem !important;
            }
            .spot-price {
                font-size: 1.85rem;
            }
        }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_resource
def get_fetcher(token: str) -> UpstoxNiftyFetcher:
    return UpstoxNiftyFetcher(access_token=token)


@st.cache_data(ttl=120, show_spinner=False)
def get_cached_expiries(token: str):
    return get_fetcher(token).fetch_expiries()


def _dom_color_css(side: str, strength: str) -> str:
    if side == "Balanced" or strength in ("Neutral", "N/A", "Both Unwinding") or side == "Invalid":
        return "color: #9ca3af; font-weight: 600;"
    if side == "PE":
        return "color: #22c55e; font-weight: 700;"
    if side == "CE":
        return "color: #ef4444; font-weight: 700;"
    return "font-weight: 600;"


def style_dominance_table(df, meta_df):
    def style_row(row):
        meta = meta_df.iloc[row.name]
        is_atm = bool(meta["is_atm"])

        atm_bg = "background-color: rgba(250, 204, 21, 0.18); font-weight: 700;"
        base_style = atm_bg if is_atm else ""
        styles = [base_style] * len(row)

        oi_css = _dom_color_css(meta["dominant_side"], meta["strength"])
        chg_css = _dom_color_css(meta["chg_dominant_side"], meta["chg_strength"])

        styles[5] = f"{base_style} {oi_css}".strip()
        styles[6] = f"{base_style} {oi_css}".strip()
        styles[7] = f"{base_style} {chg_css}".strip()
        styles[8] = f"{base_style} {chg_css}".strip()
        return styles

    return df.style.apply(style_row, axis=1)


if "step3_alert_history" not in st.session_state:
    st.session_state.step3_alert_history = []
if "step3_last_seen_ids" not in st.session_state:
    st.session_state.step3_last_seen_ids = set()

with st.sidebar:
    st.subheader("Step 1: Refresh & Token")
    token_override = st.text_input(
        "Token Override (Optional)",
        value="",
        type="password",
        help="Defaults to RAW_ACCESS_TOKEN in data_fetcher.py.",
    )
    refresh_sec = st.number_input(
        "Refresh Interval (sec)",
        min_value=2,
        max_value=120,
        value=5,
        step=1,
    )
    auto_refresh = st.toggle("Auto-Refresh", value=True)

    st.markdown("---")
    st.subheader("Step 2: Wall & Level Filter")
    solid_ratio_thr = st.number_input(
        "Solid Wall Ratio (x)",
        min_value=3.0,
        max_value=15.0,
        value=5.0,
        step=0.25,
    )
    min_wall_oi = st.number_input(
        "Min Dominant OI for Valid Wall (Lakhs)",
        min_value=5.0,
        max_value=500.0,
        value=25.0,
        step=5.0,
    )
    flow_share_thr = st.number_input(
        "Flow Share Trigger (%)",
        min_value=55.0,
        max_value=80.0,
        value=60.0,
        step=2.5,
    )

    st.markdown("---")
    st.subheader("Step 3: Configurable Alert Rules")
    step3_enabled = st.toggle("Enable Step 3 Alerts", value=True)
    alert_min_ratio = st.number_input(
        "Alert Min Ratio (x)",
        min_value=3.0,
        max_value=20.0,
        value=5.0,
        step=0.25,
    )
    alert_proximity_pts = st.number_input(
        "Spot Proximity to Wall (pts)",
        min_value=5.0,
        max_value=200.0,
        value=35.0,
        step=5.0,
    )
    req_oi_filter = st.checkbox("Require Min Wall OI (from Step 2)", value=True)
    req_proximity = st.checkbox("Require Spot Proximity Check", value=True)

    st.markdown("**Configurable Premium Zones (Reference)**")
    c_p1, c_p2 = st.columns(2)
    primary_buy = c_p1.number_input("Primary Buy ~", min_value=1.0, max_value=500.0, value=32.0, step=1.0)
    primary_tgt = c_p2.number_input("Primary Target ~", min_value=1.0, max_value=1000.0, value=100.0, step=5.0)
    c_s1, c_s2 = st.columns(2)
    sec_buy = c_s1.number_input("Secondary Buy ~", min_value=1.0, max_value=500.0, value=11.0, step=1.0)
    sec_tgt = c_s2.number_input("Secondary Target ~", min_value=1.0, max_value=1000.0, value=50.0, step=5.0)

    use_prem_filter = st.checkbox(
        "Filter by Option LTP matching Buy Zone",
        value=False,
        help="Optional filter when option LTP is present in chain data.",
    )
    prem_tol = st.number_input("LTP Zone Tolerance (±)", min_value=0.5, max_value=50.0, value=3.0, step=0.5)

    if st.button("Clear Alert Log"):
        st.session_state.step3_alert_history = []
        st.session_state.step3_last_seen_ids = set()

if auto_refresh:
    st_autorefresh(interval=int(refresh_sec * 1000), key="nifty_oi_step3_refresh")

active_token = token_override.strip() if token_override.strip() else RAW_ACCESS_TOKEN

try:
    expiries = get_cached_expiries(active_token)
except UpstoxFetchError as err:
    st.error(f"Expiry Fetch Error: {err}")
    st.stop()

col_left, col_right = st.columns([1.95, 1.0], gap="large")

with col_right:
    st.markdown(
        """
        <div class="header-row">
            <div class="title-text">NIFTY OI DOMINANCE</div>
            <div class="live-badge">Live calculation</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    selected_expiry = st.selectbox("Expiry", options=expiries, index=0)

try:
    spot_price, records = get_fetcher(active_token).fetch_option_chain_snapshot(selected_expiry)
    atm_strike, display_df, meta_df = build_dominance_table(spot_price, records, step=50)
    now_ist = datetime.now(IST).strftime("%H:%M:%S IST")
except UpstoxFetchError as err:
    st.error(f"Option Chain Error: {err}")
    st.stop()
except Exception as err:
    st.error(f"Unexpected Error: {err}")
    st.stop()

step2 = analyze_spot_level_and_walls(
    spot_price=spot_price,
    option_chain_records=records,
    atm_strike=atm_strike,
    step=50,
    solid_ratio_thr=solid_ratio_thr,
    watch_ratio_thr=3.50,
    min_wall_oi_lakhs=min_wall_oi,
)

zone_pressure = analyze_zone_pressure(
    option_chain_records=records,
    atm_strike=atm_strike,
    step=50,
    flow_share_threshold=flow_share_thr,
    battle_ratio_threshold=1.50,
    support_wall=step2["support_wall"],
    resistance_wall=step2["resistance_wall"],
)

active_alerts = []
if step3_enabled:
    active_alerts = evaluate_wall_alerts(
        spot_price=spot_price,
        option_chain_records=records,
        atm_strike=atm_strike,
        step=50,
        min_ratio=alert_min_ratio,
        min_wall_oi_lakhs=min_wall_oi,
        proximity_pts=alert_proximity_pts,
        require_oi_filter=req_oi_filter,
        require_proximity=req_proximity,
        primary_buy_zone=primary_buy,
        primary_target_zone=primary_tgt,
        secondary_buy_zone=sec_buy,
        secondary_target_zone=sec_tgt,
        use_premium_filter=use_prem_filter,
        premium_tolerance=prem_tol,
    )
    for al in active_alerts:
        if al["id"] not in st.session_state.step3_last_seen_ids:
            st.session_state.step3_last_seen_ids.add(al["id"])
            st.session_state.step3_alert_history.append(al)

with col_right:
    st.markdown(f'<div class="spot-price">{spot_price:,.2f}</div>', unsafe_allow_html=True)
    st.markdown(
        f'<div class="meta-line">Expiry: <b>{selected_expiry}</b> · ATM: <b>{atm_strike:,}</b> · OI &amp; ΔOI in Lakhs · {now_ist}</div>',
        unsafe_allow_html=True,
    )

    st.markdown(
        f"""
        <div class="step2-card">
            <div class="step2-title">Net Zone Pressure &amp; Flow Accumulation</div>
            <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
                <span style="font-size:0.98rem; font-weight:800; color:{zone_pressure['color']};">
                    {zone_pressure['regime']} ({zone_pressure['bar_pct']:.1f}%)
                </span>
                <span class="nowrap-tag" style="font-size:0.75rem; opacity:0.75;">Trig ≥ {flow_share_thr:.0f}%</span>
            </div>
            <div style="background:rgba(128,128,128,0.22); border-radius:999px; height:7px; margin:7px 0 9px 0; overflow:hidden;">
                <div style="width:{min(max(zone_pressure['bar_pct'], 0.0), 100.0):.1f}%; height:100%; background:{zone_pressure['color']};"></div>
            </div>
            <div style="font-size:0.83rem; line-height:1.55;">
                <div>• <b>Ladder Flow (11 Strikes):</b> PE ΔOI {zone_pressure['ladder_pe']:+.1f}L vs CE ΔOI {zone_pressure['ladder_ce']:+.1f}L (<span class="nowrap-tag">{zone_pressure['ladder_ratio_text']}</span>)</div>
                <div>• <b>Battle Zone (ATM ± 1):</b> PE ΔOI {zone_pressure['battle_pe']:+.1f}L vs CE ΔOI {zone_pressure['battle_ce']:+.1f}L (<span class="nowrap-tag">{zone_pressure['battle_ratio_text']}</span>)</div>
                <div style="font-size:0.78rem; opacity:0.8;">• <b>Flow Note:</b> {zone_pressure['unwind_note']}</div>
                <div>• <b>Verdict:</b> <b>{zone_pressure['verdict']}</b> — {zone_pressure['note']}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    sup = step2["support_wall"]
    res = step2["resistance_wall"]
    sup_text = (
        f"{sup['strike']:,} ({sup['ratio']:.2f}x PE · {sup['pe_oi']:.1f}L{zone_pressure['support_delta_note']})"
        if sup
        else f"None ≥ {min_wall_oi:.0f}L"
    )
    res_text = (
        f"{res['strike']:,} ({res['ratio']:.2f}x CE · {res['ce_oi']:.1f}L{zone_pressure['resistance_delta_note']})"
        if res
        else f"None ≥ {min_wall_oi:.0f}L"
    )

    st.markdown(
        f"""
        <div class="step2-card">
            <div class="step2-title">Step 2 · Spot-Level Bias &amp; Reversal Walls</div>
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:6px;">
                <span style="font-size:1.05rem; font-weight:800; color:{step2['bias_color']};">
                    {step2['bias_label']} ({step2['bias_score']:+.1f})
                </span>
                <span class="nowrap-tag" style="font-size:0.78rem; opacity:0.75;">Min OI: {min_wall_oi:.0f}L</span>
            </div>
            <div style="margin-top:8px; font-size:0.86rem; line-height:1.55;">
                <div>🟢 <b>Support Wall:</b> {sup_text}</div>
                <div>🔴 <b>Resistance Wall:</b> {res_text}</div>
            </div>
            <div style="margin-top:7px; font-size:0.8rem; opacity:0.85;">
                📌 {step2['action_note']}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if step3_enabled:
        st.markdown('<div class="step2-title" style="margin-top:12px;">Step 3 · Active Wall Alerts</div>', unsafe_allow_html=True)
        if active_alerts:
            for al in active_alerts:
                st.markdown(
                    f"""
                    <div class="alert-card" style="border-left-color:{al['color']};">
                        <div style="font-weight:800; color:{al['color']};">
                            {al['direction']} @ {al['strike']:,} ({al['ratio_text']} · {al['oi_text']})
                        </div>
                        <div style="margin-top:3px; opacity:0.85;">
                            Distance: <b>{al['dist_text']}</b> · {al['time']}
                        </div>
                        <div style="margin-top:4px; font-size:0.8rem; opacity:0.9;">
                            {al['plan_text']}
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
        else:
            st.caption(
                f"No active alerts matching ≥ {alert_min_ratio:.2f}x within {alert_proximity_pts:.0f} pts."
            )

with col_left:
    st.dataframe(
        style_dominance_table(display_df, meta_df),
        use_container_width=True,
        hide_index=True,
        height=430,
    )
    if step3_enabled and st.session_state.step3_alert_history:
        with st.expander(f"Session Alert Log ({len(st.session_state.step3_alert_history)})", expanded=False):
            for item in reversed(st.session_state.step3_alert_history[-25:]):
                st.markdown(
                    f"**{item['time']}** — `{item['direction']}` @ **{item['strike']:,}** "
                    f"({item['ratio_text']}, {item['oi_text']}) · {item['plan_text']}"
                )
```[cite: 31]

### 4. Exact Strings to Find on GitHub (`Ctrl+F` Inside Each File)
Open each file on `[github.com/AjayParekh/niftyoi/blob/main/](https://github.com/AjayParekh/niftyoi/blob/main/)...` (not the folder list) and verify these exact strings exist:
* In **`step2_level_analyzer.py`**:
  * `def _extract_side_change_oi(`
  * `def analyze_zone_pressure(`
  * `range(-5, 6)`
  * `Unwinding (-ΔOI)`
  * `unwind_note`
* In **`app.py`**:
  * `analyze_zone_pressure`
  * `nowrap-tag`
  * `support_delta_note`
  * `resistance_delta_note`

If any of those is missing on `main`, commit the file above, then click **Manage app → Reboot app** in Streamlit Cloud and hard-refresh (`Ctrl+Shift+R`).
