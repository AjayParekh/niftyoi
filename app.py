from datetime import datetime
import pytz
import streamlit as st
from streamlit_autorefresh import st_autorefresh

from data_fetcher import RAW_ACCESS_TOKEN, UpstoxFetchError, UpstoxNiftyFetcher
from dominance_engine import build_dominance_table
from step2_level_analyzer import analyze_spot_level_and_walls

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
            max-width: 1180px;
            padding-top: 0.9rem;
            padding-bottom: 1rem;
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
            color: #22c55e;
            border: 1px solid rgba(34, 197, 94, 0.35);
            font-size: 0.78rem;
            font-weight: 700;
            padding: 0.22rem 0.65rem;
            border-radius: 999px;
            white-space: nowrap;
        }
        .spot-price {
            font-size: 2.15rem;
            font-weight: 800;
            color: #22c55e;
            line-height: 1.1;
            margin: 0.15rem 0 0.25rem 0;
        }
        .meta-line {
            font-size: 0.8rem;
            opacity: 0.78;
            margin-bottom: 0.6rem;
        }
        .step2-card {
            background-color: rgba(255, 255, 255, 0.04);
            border: 1px solid rgba(255, 255, 255, 0.12);
            border-radius: 12px;
            padding: 12px 14px;
            margin-top: 0.4rem;
        }
        .step2-title {
            font-size: 0.76rem;
            font-weight: 700;
            letter-spacing: 0.04em;
            opacity: 0.75;
            text-transform: uppercase;
            margin-bottom: 4px;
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


def style_dominance_table(df, meta_df):
    def style_row(row):
        meta = meta_df.iloc[row.name]
        is_atm = bool(meta["is_atm"])
        side = meta["dominant_side"]
        strength = meta["strength"]

        row_bg = (
            "background-color: rgba(250, 204, 21, 0.14); font-weight: 700;"
            if is_atm
            else "background-color: transparent;"
        )
        styles = [row_bg] * len(row)

        if is_atm:
            styles[0] = f"{row_bg} color: #facc15;"
            styles[1] = f"{row_bg} color: #f9fafb;"
            styles[2] = f"{row_bg} color: #f9fafb;"

        if side == "Balanced" or strength == "Neutral" or side == "Invalid":
            dom_css = "color: #9ca3af; font-weight: 600;"
        elif side == "PE":
            dom_css = "color: #22c55e; font-weight: 700;"
        elif side == "CE":
            dom_css = "color: #ef4444; font-weight: 700;"
        else:
            dom_css = "font-weight: 600;"

        styles[3] = f"{row_bg} {dom_css}"
        styles[4] = f"{row_bg} {dom_css}"
        return styles

    return df.style.apply(style_row, axis=1)


# --- Sidebar Settings ---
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
        help="Filters out thin-OI strikes so weak levels don't pose as solid walls.",
    )

if auto_refresh:
    st_autorefresh(interval=int(refresh_sec * 1000), key="nifty_oi_step2_refresh")

active_token = token_override.strip() if token_override.strip() else RAW_ACCESS_TOKEN

try:
    expiries = get_cached_expiries(active_token)
except UpstoxFetchError as err:
    st.error(f"Expiry Fetch Error: {err}")
    st.stop()

col_left, col_right = st.columns([1.35, 1.0], gap="large")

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

with col_right:
    st.markdown(f'<div class="spot-price">{spot_price:,.2f}</div>', unsafe_allow_html=True)
    st.markdown(
        f'<div class="meta-line">Expiry: <b>{selected_expiry}</b> · ATM: <b>{atm_strike:,}</b> · OI in Lakhs · {now_ist}</div>',
        unsafe_allow_html=True,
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

    sup = step2["support_wall"]
    res = step2["resistance_wall"]

    sup_text = (
        f"{sup['strike']:,} ({sup['ratio']:.2f}x PE · {sup['pe_oi']:.1f}L)"
        if sup
        else f"None ≥ {min_wall_oi:.0f}L"
    )
    res_text = (
        f"{res['strike']:,} ({res['ratio']:.2f}x CE · {res['ce_oi']:.1f}L)"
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
                <span style="font-size:0.78rem; opacity:0.75;">Min OI: {min_wall_oi:.0f}L</span>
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

with col_left:
    st.dataframe(
        style_dominance_table(display_df, meta_df),
        use_container_width=True,
        hide_index=True,
        height=430,
    )
