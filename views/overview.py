import numpy as np
import pandas as pd
import streamlit as st

import data as D
import svc

st.title("🏠 Overview")
st.caption("Every dividend fact in one table. Pick a universe, sort by any column, then open a stock for the full story.")

GREEN, RED, AMBER, GREY = "46,160,67", "218,54,51", "210,153,34", "128,128,128"
BLUE = "56,132,255"
NA = "⚠ n/a"
CALL_COLOR = {"Strong Buy": GREEN, "Buy": GREEN, "Strong": GREEN, "Good": GREEN, "Neutral": GREY, "Mixed": AMBER,
              "Sell": RED, "Strong Sell": RED, "Weak": RED}
BAND_COLOR = {"High": GREEN, "Medium": AMBER, "Low": GREY}


def bg(rgb, a):
    return f"background-color: rgba({rgb},{a:.2f})"


# ------------------------------------------------------------------ controls
UNIS = svc.UNIVERSES + ["All universes", "My picks"]
ss = st.session_state


def _quick(medium_plus: bool):
    """Button callbacks: runs before the widgets are built, so it can set their values."""
    ss["ov_uni"] = "All universes"
    ss["ov_medplus"] = medium_plus
    ss["ov_key"] = ("All universes", ss.get("ov_deep", False), ())


with st.container(border=True):
    q1, q2, _ = st.columns([1, 1.6, 2])
    q1.button("🌐 All universes", on_click=_quick, args=(False,),
              help="Loads every index list together (Nifty 50, Next 50, 100, 200 and 500, de-duplicated).")
    q2.button("⭐ Medium & above yields, all universes", on_click=_quick, args=(True,),
              help="Loads all universes and keeps only stocks yielding 6% or more.")
    c1, c2 = st.columns([1, 2])
    uni = c1.selectbox("Universe", UNIS, key="ov_uni")
    picks = ()
    if uni == "My picks":
        allsyms = svc.all_symbols()
        picks = tuple(c2.multiselect("Stocks", list(allsyms.symbol), default=["IOC", "ITC", "COALINDIA", "ONGC"],
                                     max_selections=150))
    deep = st.checkbox("Also add 7-step and technical calls (several times slower)", value=False, key="ov_deep",
                       help="Adds fundamental score, fundamental call and technical rating columns.")
    key = (uni, deep, picks)
    go = st.button("Load / refresh table", type="primary")
    if go or "ov_key" not in ss:
        ss["ov_key"] = key
    if ss["ov_key"] != key:
        st.info("Settings changed. Press **Load / refresh table** to apply.")

uni, deep, picks = ss["ov_key"]
try:
    syms = tuple(picks) if uni == "My picks" else tuple(svc.universe(uni).symbol)
    if not syms:
        st.warning("Choose at least one stock.")
        st.stop()
    if len(syms) > 100:
        st.caption(f"Loading {len(syms)} companies: the first run takes a couple of minutes, then it's cached for an hour.")
    with st.spinner(f"Loading {len(syms)} companies…"):
        df, fail = svc.overview(syms, deep, svc.SCHEMA)
    for _c in ("price_src", "sector_src", "bv_src", "pe_src"):  # belt and braces for older cached frames
        if len(df) and _c not in df.columns:
            df[_c] = "n/a"
    retry = ss.get("ov_retry")
    if retry and retry["key"] == ss["ov_key"]:  # earlier retry of failed stocks: merge in what it recovered
        df = pd.concat([df, retry["df"]], ignore_index=True)
        fail = retry["fail"]
    meta = svc.universe(uni) if uni != "My picks" else svc.all_symbols()
    cols_m = [c for c in ("symbol", "company", "industry") if c in meta.columns]
    if len(df):
        df = df.merge(meta[cols_m], on="symbol", how="left")
    names = dict(zip(svc.all_symbols().symbol, svc.all_symbols().company))
    names.update(dict(zip(meta.symbol, meta.company)))  # the index file knows names NSE's equity list lacks
    fail["company"] = fail.symbol.map(names).fillna("(name not available)")
except Exception as e:  # noqa: BLE001
    st.error(f"Could not load the table: {e}")
    st.stop()

# ------------------------------------------------------------------ stocks we couldn't get
if len(fail):
    with st.expander(f"⚠️ {len(fail)} of {len(syms)} stocks could not be loaded", expanded=True):
        by = fail.reason.value_counts().rename_axis("Reason").reset_index(name="Stocks")
        st.dataframe(by, hide_index=True, use_container_width=True)
        st.dataframe(fail[["symbol", "company", "reason"]].rename(columns={"symbol": "Symbol", "company": "Company", "reason": "Why"}),
                     hide_index=True, use_container_width=True, height=min(60 + 36 * len(fail), 340))
        if st.button("Retry these stocks"):
            with st.spinner(f"Retrying {len(fail)} stocks…"):
                rdf, rfail = svc.overview(tuple(fail.symbol), deep, svc.SCHEMA)
            old = ss.get("ov_retry")
            prev = old["df"] if old and old["key"] == ss["ov_key"] else pd.DataFrame()
            ss["ov_retry"] = {"key": ss["ov_key"], "df": pd.concat([prev, rdf], ignore_index=True), "fail": rfail}
            st.rerun()
        st.caption("Temporary reasons (rate limit, timeout) usually clear on retry. 'No price' stocks are normally delisted, "
                   "suspended or renamed, so retrying won't help.")
else:
    st.caption(f"✅ All {len(syms)} stocks loaded.")

if df.empty:
    st.warning("No data came back. Try again in a moment.")
    st.stop()

payers = df[df.ttm_dps > 0]

# ------------------------------------------------------------------ headline numbers
k = st.columns(5)
k[0].metric("Companies", len(df), f"{len(payers)} paid in last 12 months", delta_color="off")
k[1].metric("Median yield (payers)", f"{payers.yield_pct.median():.2f}%" if len(payers) else "n/a")
top = payers.sort_values("yield_pct", ascending=False).head(1)
k[2].metric("Highest yield", f"{top.yield_pct.iloc[0]:.2f}%" if len(top) else "n/a", top.symbol.iloc[0] if len(top) else None,
            delta_color="off")
k[3].metric("🟢 High-yield (> 8%)", int((df.band == "High").sum()))
k[4].metric("🔁 Paid all last 5 FYs", int((df.paid_last5 == 5).sum()))

# ------------------------------------------------------------------ filters
with st.container(border=True):
    f1, f2, f3, f4, f5 = st.columns([2, 2, 1.4, 1.4, 1.4])
    search = f1.text_input("Search", placeholder="symbol or company")
    sectors = sorted(s for s in df.sector.dropna().unique() if s)
    sec = f2.multiselect("Sector", sectors)
    bands = f3.multiselect("Yield band", ["High", "Medium", "Low"])
    min_y = f4.number_input("Min yield %", 0.0, 50.0, 0.0, 0.5)
    min_paid = f5.slider("FYs paid (of 5) ≥", 0, 5, 0)
    o1, o2 = st.columns(2)
    only_pay = o1.checkbox("Only companies that paid a dividend in the last 12 months", value=True)
    med_plus = o2.checkbox("Medium & above yields only (6% or more)", key="ov_medplus")

v = df.copy()
if med_plus:
    v = v[v.band.isin(["High", "Medium"])]
if only_pay:
    v = v[v.ttm_dps > 0]
if search:
    q = search.lower()
    v = v[v.symbol.str.lower().str.contains(q) | v.company.fillna("").str.lower().str.contains(q)]
if sec:
    v = v[v.sector.isin(sec)]
if bands:
    v = v[v.band.isin(bands)]
v = v[(v.yield_pct.fillna(0) >= min_y) & (v.paid_last5 >= min_paid)].sort_values("yield_pct", ascending=False).reset_index(drop=True)

st.markdown(f"**{len(v)}** of {len(df)} companies shown")

# ------------------------------------------------------------------ the table
cols = ["symbol", "company", "price", "price_src", "yield_pct", "band", "ttm_dps", "last_fy_dps", "pct_fv", "yoy_pct", "cagr5",
        "paid_last5", "streak", "pattern", "highlights", "face_value", "book_value", "pb", "pe", "corp_events", "last_ex", "sector"]
if deep:
    cols += ["fund_score", "fund_call", "tech_call"]
t = v[cols].copy()
t["band"] = t.band.map(D.BAND_LABEL)
t["sector"] = t.sector.replace("", NA).fillna(NA)
# where each fundamentals cell came from: Yahoo (plain), NSE (blue tint), neither (red tint + "n/a")
SRC = {"sector": "sector_src", "book_value": "bv_src", "pb": "bv_src", "pe": "pe_src"}


def style(sub: pd.DataFrame) -> pd.DataFrame:
    s = pd.DataFrame("", index=sub.index, columns=sub.columns)
    for i, r in v.iterrows():
        y = r.yield_pct
        if y == y and r.ttm_dps > 0:
            s.at[i, "yield_pct"] = bg(GREEN if y > 8 else AMBER if y >= 6 else GREY, 0.2 + min(y / 10, 1) * 0.5)
        s.at[i, "band"] = bg(BAND_COLOR.get(r.band, GREY), 0.35) if r.band in BAND_COLOR else ""
        for c in ("yoy_pct", "cagr5"):
            x = r[c]
            if x == x:
                s.at[i, c] = bg(GREEN if x > 0 else RED, 0.15 + min(abs(x) / 40, 1) * 0.4)
        s.at[i, "paid_last5"] = bg(GREEN if r.paid_last5 == 5 else AMBER if r.paid_last5 >= 3 else RED, 0.15 + r.paid_last5 / 5 * 0.35)
        if r.pb == r.pb and r.pb and r.pb < 1:
            s.at[i, "pb"] = bg(GREEN, 0.3)
        if r.pe == r.pe and r.pe and 0 < r.pe < 15:
            s.at[i, "pe"] = bg(GREEN, 0.3)
        ps = str(r.get("price_src", "Upstox"))
        if ps != "Upstox":  # price did not come from Upstox: amber (NSE close / Yahoo), red (none)
            s.at[i, "price"] = bg(RED if ps == "unavailable" else AMBER, 0.25)
            s.at[i, "price_src"] = bg(RED if ps == "unavailable" else AMBER, 0.25)
        for c, sc in SRC.items():
            src = str(r.get(sc, "Yahoo"))
            if src == "unavailable":
                s.at[i, c] = bg(RED, 0.18) + "; font-style: italic"
            elif src.startswith("NSE"):
                s.at[i, c] = bg(BLUE, 0.25)
        if deep:
            for c in ("fund_call", "tech_call"):
                if r.get(c) in CALL_COLOR:
                    s.at[i, c] = bg(CALL_COLOR[r[c]], 0.4)
    return s


fmt = {"price": "₹{:,.2f}", "face_value": "₹{:,.0f}", "book_value": "₹{:,.2f}", "pb": "{:.2f}x", "pe": "{:.1f}",
       "ttm_dps": "₹{:,.2f}", "yield_pct": "{:.2f}%", "last_fy_dps": "₹{:,.2f}", "pct_fv": "{:,.0f}%",
       "yoy_pct": "{:+.1f}%", "cagr5": "{:+.1f}%", "streak": "{:.0f} FYs", "paid_last5": "{:.0f} / 5",
       "last_ex": "{:%d %b %Y}"}
sty = t.style.apply(style, axis=None).format(fmt, na_rep="–").format(fmt, na_rep=NA, subset=["book_value", "pb", "pe"])
labels = {"symbol": "Symbol", "company": "Company", "sector": "Sector", "price": "Price (LTP)", "price_src": "Price source", "face_value": "Face value",
          "book_value": "Book value", "pb": "P/B", "pe": "P/E", "ttm_dps": "Dividend 12m", "yield_pct": "Yield",
          "band": "Band", "last_fy_dps": "Last FY dividend", "pct_fv": "% of face value", "yoy_pct": "YoY",
          "cagr5": "5-yr growth", "paid_last5": "FYs paid", "streak": "Streak", "pattern": "Pattern",
          "corp_events": "Splits + bonus", "last_ex": "Last ex-date", "highlights": "Highlights",
          "fund_score": "7-step", "fund_call": "Fundamental", "tech_call": "Technical"}
helps = {"yield_pct": "Last-12-month dividend ÷ market price", "band": "High > 8%, Medium 6-8%, Low < 6%",
         "pct_fv": "Last full fiscal year's dividend as % of face value", "yoy": "Last full FY vs the one before (split/bonus adjusted)",
         "corp_events": "Splits and bonus issues on record (Yahoo, combined)"}
cc = {c: st.column_config.Column(labels[c], help=helps.get(c)) for c in cols}

event = st.dataframe(sty, hide_index=True, use_container_width=True, height=min(80 + 36 * len(t), 620),
                     column_config=cc, on_select="rerun", selection_mode="single-row", key="ov_table")
st.caption("🟢 yield > 8% · 🟡 6-8% · ⚪ below 6% | green/red cells = rising/cut dividend | P/B < 1 and P/E < 15 shaded green | "
           "Click a row's left edge to select it.")
st.caption("Price source: Upstox (live) is the default; 🟧 amber = NSE's last close or Yahoo was used because Upstox "
           "had no price (or is unavailable).")
st.caption("Fundamentals source: plain = Yahoo Finance · 🟦 blue = filled from NSE (index file, or the last annual filing, "
           "so it can lag) · 🟥 red **⚠ n/a** = not available from Yahoo or NSE (typical for REITs/InvITs and some banks).")

sel = event.selection.rows if event and event.selection else []
if sel:
    pick = v.iloc[sel[0]]
    st.markdown(f"**Selected:** {pick.symbol} · {pick.get('company', '')}")
    b1, b2, _ = st.columns([1, 1, 4])
    if b1.button("Open dividends 💰"):
        st.session_state["_goto"] = pick.symbol
        st.switch_page("views/dividends.py")
    if b2.button("Open 7-step 📊"):
        st.session_state["_goto"] = pick.symbol
        st.switch_page("views/seven_step.py")

st.download_button("Download table (CSV)", v.to_csv(index=False).encode(), file_name="dividend_overview.csv", mime="text/csv")
