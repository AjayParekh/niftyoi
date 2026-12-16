from datetime import datetime
import pytz
import streamlit as st
from streamlit_autorefresh import st_autorefresh

from data_fetcher import RAW_ACCESS_TOKEN, UpstoxFetchError, UpstoxNiftyFetcher
from dominance_engine import build_dominance_table

IST = pytz.timezone("Asia/Kolkata")

st.set_page_config(
    page_title="NIFTY OI DOMINANCE",
    layout="centered",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
    <style>
        .block-container {
            max-width: 580px;
            padding-top: 1.1rem;
            padding-bottom: 1.5rem;
        }
        .header-row {
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 10px;
            margin-bottom: 0.4rem;
        }
        .title-text {
            font-size: 1.3rem;
            font-weight: 800;
            letter-spacing: 0.03em;
            margin: 0;
        }
        .live-badge {
            background-color: rgba(22, 163, 74, 0.18);
            color: #22c55e;
            border: 1px solid rgba(34, 197, 94, 0.35);
            font-size: 0.82rem;
            font-weight: 700;
            padding: 0.3rem 0.75rem;
            border-radius: 999px;
            white-space: nowrap;
        }
        .spot-price {
            font-size: 2.35rem;
            font-weight: 800;
            color: #22c55e;
            line-height: 1.15;
            margin: 0.25rem 0 0.35rem 0;
        }
        .meta-line {
            font-size: 0.85rem;
            opacity: 0.78;
            margin-bottom: 0.85rem;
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

        # Subtle highlight on ATM row that works cleanly on both dark and light themes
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


with st.sidebar:
    st.subheader("Refresh Settings")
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

if auto_refresh:
    st_autorefresh(interval=int(refresh_sec * 1000), key="nifty_oi_step1_refresh")

active_token = token_override.strip() if token_override.strip() else RAW_ACCESS_TOKEN

st.markdown(
    """
    <div class="header-row">
        <div class="title-text">NIFTY OI DOMINANCE</div>
        <div class="live-badge">Live calculation</div>
    </div>
    """,
    unsafe_allow_html=True,
)

try:
    expiries = get_cached_expiries(active_token)
except UpstoxFetchError as err:
    st.error(f"Expiry Fetch Error: {err}")
    st.stop()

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

st.markdown(f'<div class="spot-price">{spot_price:,.2f}</div>', unsafe_allow_html=True)
st.markdown(
    f'<div class="meta-line">Expiry: <b>{selected_expiry}</b> · ATM: <b>{atm_strike:,}</b> · OI in Lakhs · {now_ist}</div>',
    unsafe_allow_html=True,
)

st.dataframe(
    style_dominance_table(display_df, meta_df),
    use_container_width=True,
    hide_index=True,
    height=430,
)
