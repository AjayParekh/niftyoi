from datetime import datetime
from typing import Optional
import pytz
import streamlit as st
from streamlit_autorefresh import st_autorefresh

from context_signals import build_context_snapshot
from data_fetcher import RAW_ACCESS_TOKEN, UpstoxFetchError, UpstoxNiftyFetcher
from dominance_engine import build_dominance_table
from step2_level_analyzer import analyze_spot_level_and_walls, analyze_zone_pressure
from step3_alert_engine import evaluate_wall_alerts
from step4_simple_signal import build_step4_decision
from upstox_macro_fetcher import INDIA_VIX_KEY, fetch_upstox_market_snapshot, get_nearest_nifty_future

IST = pytz.timezone("Asia/Kolkata")

st.set_page_config(
    page_title="NIFTY OI DOMINANCE",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
    <style>
        .block-container { max-width: 1440px; padding-top: 0.85rem; padding-bottom: 1.2rem; }
        .header-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 0.25rem; }
        .title-text { font-size: 1.2rem; font-weight: 800; letter-spacing: 0.03em; margin: 0; }
        .live-badge { background-color: rgba(22, 163, 74, 0.18); color: #15803d; border: 1px solid rgba(21, 128, 61, 0.35); font-size: 0.78rem; font-weight: 700; padding: 0.22rem 0.65rem; border-radius: 999px; white-space: nowrap; }
        .spot-price { font-size: 2.15rem; font-weight: 800; color: #16a34a; line-height: 1.1; margin: 0.15rem 0 0.15rem 0; }
        .spot-delta { font-size: 0.92rem; font-weight: 700; margin-bottom: 0.35rem; }
        .meta-line { font-size: 0.8rem; opacity: 0.8; margin-bottom: 0.6rem; }
        .macro-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 0.55rem; }
        .macro-card { background-color: rgba(128, 128, 128, 0.07); border: 1px solid rgba(128, 128, 128, 0.22); border-radius: 10px; padding: 8px 10px; }
        .macro-label { font-size: 0.72rem; opacity: 0.75; font-weight: 700; }
        .macro-val { font-size: 0.98rem; font-weight: 800; margin-top: 2px; }
        .step2-card { background-color: rgba(128, 128, 128, 0.07); border: 1px solid rgba(128, 128, 128, 0.22); border-radius: 12px; padding: 12px 14px; margin-top: 0.4rem; }
        .step2-title { font-size: 0.76rem; font-weight: 700; letter-spacing: 0.04em; opacity: 0.8; text-transform: uppercase; margin-bottom: 4px; }
        .alert-card { background-color: rgba(128, 128, 128, 0.07); border: 1px solid rgba(128, 128, 128, 0.22); border-left-width: 4px; border-radius: 10px; padding: 10px 12px; margin-top: 0.5rem; font-size: 0.84rem; }
        .nowrap-tag { white-space: nowrap; }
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


@st.cache_data(ttl=21600, show_spinner=False)
def get_cached_nifty_fut_contract():
    try:
        return get_nearest_nifty_future()
    except Exception:
        return None


@st.cache_data(ttl=15, show_spinner=False)
def get_cached_upstox_snapshot(
    nifty_spot_rounded: float,
    token: str,
    fut_key: Optional[str],
    usdinr_key: Optional[str],
    vix_key: Optional[str],
):
    fut_meta = {"key": fut_key} if fut_key else None
    return fetch_upstox_market_snapshot(
        token=token,
        nifty_spot_fallback=nifty_spot_rounded,
        nifty_fut_contract=fut_meta,
        usdinr_instrument_key=usdinr_key,
        vix_instrument_key=vix_key,
    )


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
    token_override = st.text_input("Token Override (Optional)", value="", type="password")
    refresh_sec = st.number_input("Refresh Interval (sec)", min_value=2, max_value=120, value=5, step=1)
    auto_refresh = st.toggle("Auto-Refresh", value=True)

    st.markdown("---")
    st.subheader("Upstox Optional Keys")
    usdinr_key_input = st.text_input("USD/INR Instrument Key (Optional)", value="", placeholder="e.g. CDS_FO|...")
    vix_key_input = st.text_input("India VIX Instrument Key", value=INDIA_VIX_KEY)

    st.markdown("---")
    st.subheader("Step 2: Wall & Level Filter")
    solid_ratio_thr = st.number_input("Solid Wall Ratio (x)", min_value=3.0, max_value=15.0, value=5.0, step=0.25)
    min_wall_oi = st.number_input("Min Dominant OI for Valid Wall (Lakhs)", min_value=5.0, max_value=500.0, value=25.0, step=5.0)
    flow_share_thr = st.number_input("Flow Share Trigger (%)", min_value=55.0, max_value=80.0, value=60.0, step=2.5)

    st.markdown("---")
    st.subheader("Step 3: Opinion & Rule Checks")
    step3_enabled = st.toggle("Enable Step 3 Opinion Checks", value=True)
    alert_min_ratio = st.number_input("Alert Min Ratio (x)", min_value=3.0, max_value=20.0, value=5.0, step=0.25)
    alert_proximity_pts = st.number_input("Spot Proximity to Wall (pts)", min_value=5.0, max_value=200.0, value=35.0, step=5.0)
    req_oi_filter = st.checkbox("Require Min Wall OI (from Step 2)", value=True)
    req_proximity = st.checkbox("Require Spot Proximity Check", value=True)

    st.markdown("**Macro Confluence Triggers (Step 3)**")
    enable_macro_alert = st.checkbox("Enable USD/INR + CRUDEOILM Alert", value=True)
    usdinr_bull_pct = st.number_input("USD/INR Bull Trigger (%)", min_value=-3.0, max_value=0.0, value=-0.33, step=0.01)
    crude_bull_pct = st.number_input("CRUDEOILM Bull Trigger (%)", min_value=-10.0, max_value=0.0, value=-1.00, step=0.25)
    enable_context_alert = st.checkbox("Enable Futures Basis & VIX Alerts", value=True)

    st.markdown("**Opinion Premium Zones (Reference)**")
    c_p1, c_p2 = st.columns(2)
    primary_buy = c_p1.number_input("Next/OTM Zone ~", min_value=1.0, max_value=500.0, value=32.0, step=1.0)
    primary_tgt = c_p2.number_input("Next/OTM Target ~", min_value=1.0, max_value=1000.0, value=100.0, step=5.0)
    c_s1, c_s2 = st.columns(2)
    sec_buy = c_s1.number_input("ITM/Near Zone ~", min_value=1.0, max_value=500.0, value=11.0, step=1.0)
    sec_tgt = c_s2.number_input("ITM/Near Target ~", min_value=1.0, max_value=1000.0, value=50.0, step=5.0)
    use_prem_filter = st.checkbox("Filter by Option LTP matching Zone", value=False)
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
        '<div class="header-row"><div class="title-text">NIFTY OI DOMINANCE</div><div class="live-badge">Upstox Live</div></div>',
        unsafe_allow_html=True,
    )
    selected_expiry = st.selectbox("Expiry", options=expiries, index=0)

try:
    spot_price, records = get_fetcher(active_token).fetch_option_chain_snapshot(selected_expiry)
    atm_strike, display_df, meta_df = build_dominance_table(spot_price, records, step=50)
    now_ist = datetime.now(IST).strftime("%H:%M:%S IST")
except Exception as err:
    st.error(f"Option Chain Error: {err}")
    st.stop()

fut_contract = get_cached_nifty_fut_contract()
fut_key = fut_contract.get("key") if fut_contract else None
macro_ctx = get_cached_upstox_snapshot(
    nifty_spot_rounded=round(spot_price, 1),
    token=active_token,
    fut_key=fut_key,
    usdinr_key=usdinr_key_input.strip() or None,
    vix_key=vix_key_input.strip() or None,
)

nifty_macro = macro_ctx["nifty"]
nifty_fut_macro = macro_ctx["nifty_fut"]
fx_macro = macro_ctx["usdinr"]
crude_macro = macro_ctx["crude"]
vix_macro = macro_ctx["vix"]
fut_basis_pts = macro_ctx["fut_basis_pts"]

context_snap = build_context_snapshot(
    expiry_str=selected_expiry,
    spot_price=spot_price,
    atm_strike=atm_strike,
    records=records,
    fut_ltp=nifty_fut_macro.price,
    fut_oi=nifty_fut_macro.oi,
    vix_value=vix_macro.price,
)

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
        macro_context=macro_ctx,
        enable_macro_alert=enable_macro_alert,
        usdinr_bull_pct=usdinr_bull_pct,
        crude_bull_pct=crude_bull_pct,
        context_snapshot=context_snap,
        enable_context_alert=enable_context_alert,
    )
    for al in active_alerts:
        if al["id"] not in st.session_state.step3_last_seen_ids:
            st.session_state.step3_last_seen_ids.add(al["id"])
            st.session_state.step3_alert_history.append(al)

step4_card = build_step4_decision(
    spot_price=spot_price,
    atm_strike=atm_strike,
    step2=step2,
    zone_pressure=zone_pressure,
    active_alerts=active_alerts,
    macro_ctx=macro_ctx,
    context_snap=context_snap,
    wall_ratio_trigger=alert_min_ratio,
    max_distance_pts=max(alert_proximity_pts * 3.0, 120.0),
    step=50,
    primary_buy_zone=primary_buy,
    secondary_buy_zone=sec_buy,
    usdinr_bull_pct=usdinr_bull_pct,
    crude_bull_pct=crude_bull_pct,
)

with col_right:
    n_color = "#16a34a" if (nifty_macro.change or 0) >= 0 else "#ef4444"
    if nifty_macro.change is not None and nifty_macro.change_pct is not None:
        delta_html = f'<div class="spot-delta" style="color:{n_color};">{nifty_macro.change:+.2f} ({nifty_macro.change_pct:+.2f}%)</div>'
    else:
        delta_html = '<div class="spot-delta" style="opacity:0.7;">Change: N/A</div>'

    def _fmt_card(snap, invert_color=False):
        if snap.price is None:
            return "N/A", "#9ca3af", ""
        c_pct = snap.change_pct
        if c_pct is None:
            color = "#e5e7eb"
        elif invert_color:
            color = "#22c55e" if c_pct < 0 else ("#ef4444" if c_pct > 0 else "#e5e7eb")
        else:
            color = "#22c55e" if c_pct > 0 else ("#ef4444" if c_pct < 0 else "#e5e7eb")
        sub = f"{snap.change:+.2f} ({c_pct:+.2f}%)" if (snap.change is not None and c_pct is not None) else ""
        return f"{snap.price:,.2f}", color, sub

    fut_val, fut_col, fut_sub = _fmt_card(nifty_fut_macro)
    fx_val, fx_col, fx_sub = _fmt_card(fx_macro, invert_color=True)
    cr_val, cr_col, cr_sub = _fmt_card(crude_macro, invert_color=True)
    vix_val, vix_col, vix_sub = _fmt_card(vix_macro, invert_color=True)

    basis_txt = f"{fut_basis_pts:+.1f} pts" if fut_basis_pts is not None else "N/A"
    fut_oi_txt = f"{nifty_fut_macro.oi / 100_000:.2f}L" if nifty_fut_macro.oi is not None else "N/A"
    dte_txt = f"{context_snap['dte']}D" if context_snap["dte"] is not None else "N/A"

    st.markdown(f'<div class="spot-price" style="color:{n_color};">{spot_price:,.2f}</div>', unsafe_allow_html=True)
    st.markdown(delta_html, unsafe_allow_html=True)
    st.markdown(
        f'<div class="meta-line">Expiry: <b>{selected_expiry}</b> ({dte_txt}) · ATM: <b>{atm_strike:,}</b> · FUT Basis: <b>{basis_txt}</b> · {now_ist}</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        f"""
        <div class="macro-grid">
            <div class="macro-card">
                <div class="macro-label">{nifty_fut_macro.label}</div>
                <div class="macro-val" style="color:{fut_col};">{fut_val}</div>
                <div style="font-size:0.75rem; opacity:0.8;">{fut_sub} · OI {fut_oi_txt}</div>
            </div>
            <div class="macro-card">
                <div class="macro-label">{crude_macro.label}</div>
                <div class="macro-val" style="color:{cr_col};">{cr_val}</div>
                <div style="font-size:0.75rem; opacity:0.8;">{cr_sub}</div>
            </div>
            <div class="macro-card">
                <div class="macro-label">{fx_macro.label}</div>
                <div class="macro-val" style="color:{fx_col};">{fx_val}</div>
                <div style="font-size:0.75rem; opacity:0.8;">{fx_sub or 'Fallback'}</div>
            </div>
            <div class="macro-card">
                <div class="macro-label">{vix_macro.label}</div>
                <div class="macro-val" style="color:{vix_col};">{vix_val}</div>
                <div style="font-size:0.75rem; opacity:0.8;">{vix_sub or 'Upstox VIX'}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(
        f"""
        <div class="step2-card">
            <div class="step2-title">Net Zone Pressure &amp; Flow Accumulation</div>
            <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
                <span style="font-size:0.98rem; font-weight:800; color:{zone_pressure['color']};">{zone_pressure['regime']} ({zone_pressure['bar_pct']:.1f}%)</span>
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
    sup_text = f"{sup['strike']:,} ({sup['ratio']:.2f}x PE · {sup['pe_oi']:.1f}L{zone_pressure['support_delta_note']})" if sup else f"None ≥ {min_wall_oi:.0f}L"
    res_text = f"{res['strike']:,} ({res['ratio']:.2f}x CE · {res['ce_oi']:.1f}L{zone_pressure['resistance_delta_note']})" if res else f"None ≥ {min_wall_oi:.0f}L"

    st.markdown(
        f"""
        <div class="step2-card">
            <div class="step2-title">Step 2 · Spot-Level Bias &amp; Reversal Walls</div>
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:6px;">
                <span style="font-size:1.05rem; font-weight:800; color:{step2['bias_color']};">{step2['bias_label']} ({step2['bias_score']:+.1f})</span>
                <span class="nowrap-tag" style="font-size:0.78rem; opacity:0.75;">Min OI: {min_wall_oi:.0f}L</span>
            </div>
            <div style="margin-top:8px; font-size:0.86rem; line-height:1.55;">
                <div>🟢 <b>Support Wall:</b> {sup_text}</div>
                <div>🔴 <b>Resistance Wall:</b> {res_text}</div>
            </div>
            <div style="margin-top:7px; font-size:0.8rem; opacity:0.85;">📌 {step2['action_note']}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if step3_enabled:
        st.markdown('<div class="step2-title" style="margin-top:12px;">Step 3 · Opinion &amp; Rule Alerts</div>', unsafe_allow_html=True)
        if active_alerts:
            for al in active_alerts:
                st.markdown(
                    f"""
                    <div class="alert-card" style="border-left-color:{al['color']};">
                        <div style="font-weight:800; color:{al['color']};">{al['direction']} @ {al['strike']:,} ({al['ratio_text']} · {al['oi_text']})</div>
                        <div style="margin-top:3px; opacity:0.85;">Distance: <b>{al['dist_text']}</b> · {al['time']}</div>
                        <div style="margin-top:4px; font-size:0.8rem; opacity:0.9;">{al['plan_text']}</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
        else:
            st.caption(f"No Step 3 opinion triggers matching ≥ {alert_min_ratio:.2f}x within {alert_proximity_pts:.0f} pts.")

    st.markdown(
        f"""
        <div class="step2-card" style="border-left: 5px solid {step4_card['color']}; margin-top: 12px;">
            <div class="step2-title">Step 4 · Easy Decision</div>
            <div style="font-size:1.25rem; font-weight:800; color:{step4_card['color']};">
                {step4_card['action']} — {step4_card['confidence_pct']}% Match
            </div>
            <div style="font-size:0.83rem; margin-top:4px;"><b>Focus:</b> {step4_card['strike_hint']}</div>
            <div style="font-size:0.79rem; opacity:0.88; margin-top:3px;"><b>Why:</b> {step4_card['reason']}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

with col_left:
    st.dataframe(style_dominance_table(display_df, meta_df), use_container_width=True, hide_index=True, height=430)
    if step3_enabled and st.session_state.step3_alert_history:
        with st.expander(f"Session Alert Log ({len(st.session_state.step3_alert_history)})", expanded=False):
            for item in reversed(st.session_state.step3_alert_history[-25:]):
                st.markdown(
                    f"**{item['time']}** — `{item['direction']}` @ **{item['strike']:,}** "
                    f"({item['ratio_text']}, {item['oi_text']}) · {item['plan_text']}"
                )
