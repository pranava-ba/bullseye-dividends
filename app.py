"""Entry point:  streamlit run app.py"""
import os

import streamlit as st

# Upstox token: Streamlit Cloud -> app Settings > Secrets  (UPSTOX_ACCESS_TOKEN = "..."); never stored in the repo
try:
    if "UPSTOX_ACCESS_TOKEN" in st.secrets:
        os.environ["UPSTOX_ACCESS_TOKEN"] = st.secrets["UPSTOX_ACCESS_TOKEN"]
except Exception:  # noqa: BLE001  (no secrets file locally: fine)
    pass

import svc  # noqa: E402
import upstox  # noqa: E402

st.set_page_config(page_title="Bullseye - Dividends & 7-Step Analysis", page_icon="🎯", layout="wide")

st.markdown("""
<style>
  .block-container {padding-top: 2.2rem; max-width: 1250px;}
  h1 {margin-bottom: .2rem;}
  h3, h4 {margin-top: .4rem;}
  [data-testid="stMetricValue"] {font-size: 1.55rem;}
  [data-testid="stMetricLabel"] p {font-size: .82rem; opacity: .75;}
</style>
""", unsafe_allow_html=True)

# ---- symbol dropdown (every NSE equity), shared by all pages -----------------
syms = svc.all_symbols()
names = dict(zip(syms.symbol, syms.company))
options = list(syms.symbol)

# pages ask to jump to a stock by setting _goto; applied before the widget is created
if "_goto" in st.session_state:
    st.session_state["symbol"] = st.session_state.pop("_goto")
if st.session_state.get("symbol") not in names:
    st.session_state["symbol"] = "IOC" if "IOC" in names else options[0]

st.sidebar.title("🎯 Bullseye")
st.sidebar.selectbox("Stock", options, key="symbol",
                     format_func=lambda s: f"{s}  —  {names.get(s, '')}",
                     help=f"All {len(options):,} NSE-listed equities. Click and type to search by ticker or name.")
st.sidebar.caption("Used by the **Dividends** and **7-Step Analysis** pages.")
st.sidebar.divider()
import data as _D  # noqa: E402

_lvl, _txt = upstox.status()
(st.sidebar.success if _lvl == "ok" else st.sidebar.warning)(_txt, icon="🟢" if _lvl == "ok" else "🟠")
if _D._yahoo_quote_blocked():
    st.sidebar.warning("Yahoo's quote service is blocking this server: sector, book value and P/E use NSE where possible.",
                       icon="🟠")
st.sidebar.caption("Data: NSE corporate actions (dividends, splits, bonus, face value), Upstox (prices, candles) and Yahoo Finance "
                   "(prices, book value, statements). Prices can lag ~15 min.")

pg = st.navigation([
    st.Page("views/overview.py", title="Overview", icon="🏠", default=True),
    st.Page("views/dividends.py", title="Dividends", icon="💰"),
    st.Page("views/seven_step.py", title="7-Step Analysis", icon="📊"),
])
pg.run()
