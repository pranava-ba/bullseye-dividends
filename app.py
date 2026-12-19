"""Entry point:  streamlit run app.py"""
import streamlit as st

import svc

st.set_page_config(page_title="Bullseye - Dividends & 7-Step Analysis", page_icon="🎯", layout="wide")

# ---- global markets strip (NASDAQ, Dow Jones, S&P 500, BTC) -----------------
try:
    mk = svc.market_strip()
    cols = st.columns(len(mk))
    for c, r in zip(cols, mk.itertuples()):
        c.metric(r.name, f"{r.last:,.0f}" if r.last == r.last else "n/a",
                 f"{r.chg:+.2f}%" if r.chg == r.chg else None)
except Exception:  # noqa: BLE001
    st.caption("Global market strip unavailable right now.")

# ---- shared symbol box (same value on both pages) ---------------------------
st.session_state.setdefault("symbol", "IOC")
st.sidebar.title("🎯 Bullseye")
st.sidebar.text_input("NSE symbol", key="symbol", help="e.g. IOC, RELIANCE, TCS, ITC, COALINDIA. "
                      "Use the NSE ticker, not the company name.")
st.sidebar.caption("Data: NSE corporate actions (dividends, splits, bonus, face value) and "
                   "Yahoo Finance (prices, book value, financial statements). Prices can lag ~15 min.")

pg = st.navigation([
    st.Page("views/dividends.py", title="Dividends", icon="💰", default=True),
    st.Page("views/seven_step.py", title="7-Step Analysis", icon="📊"),
])
pg.run()
