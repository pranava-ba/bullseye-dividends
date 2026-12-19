import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import analysis as A
import data as D
import svc

st.title("💰 Dividends")
tab_stock, tab_screen = st.tabs(["Stock detail", "Find dividend payers"])

BAND_ICON = {"High": "🟢 High (> 8%)", "Medium": "🟡 Medium (6-8%)", "Low": "🔴 Low (< 6%)", "n/a": "n/a"}


def rs(v, d=2):
    return "n/a" if v is None or (isinstance(v, float) and np.isnan(v)) else f"₹{v:,.{d}f}"


# =========================================================== SCREENER
with tab_screen:
    st.markdown("Find companies that pay dividends, ranked by **yield on current market price**.")
    s1, s2, s3 = st.columns(3)
    uni = s1.selectbox("Universe", ["Nifty 50", "Nifty Next 50", "Nifty 100", "Nifty 200", "Nifty 500"])
    min_y = s2.number_input("Minimum yield %", min_value=0.0, value=0.0, step=0.5)
    min_paid = s3.slider("Paid in at least N of last 5 FYs", 0, 5, 0)
    st.caption("Fetches each company from Yahoo Finance (≈ 1 s per 8 stocks; Nifty 500 takes a couple of minutes, then is cached for an hour). "
               "Yield bands: 🟢 > 8% · 🟡 6-8% · 🔴 < 6%.")
    if st.button("Run screener", type="primary"):
        st.session_state["scr_uni"] = uni
    if st.session_state.get("scr_uni") == uni:
        try:
            u = svc.universe(uni)
            with st.spinner(f"Screening {len(u)} companies…"):
                res = svc.screen(tuple(u.symbol))
            res = res.merge(u, on="symbol", how="left")
            res["band"] = res.yield_pct.map(D.yield_band).map(BAND_ICON)
            res = res[(res.yield_pct.fillna(0) >= min_y) & (res.paid_last5 >= min_paid) & (res.ttm_dps > 0)]
            res = res.sort_values("yield_pct", ascending=False)
            st.write(f"**{len(res)}** dividend payers match.")
            st.dataframe(res[["symbol", "company", "industry", "price", "ttm_dps", "yield_pct", "band", "last_fy_dps", "yoy_pct",
                              "paid_last5", "last_ex"]].rename(columns={
                "symbol": "Symbol", "company": "Company", "industry": "Industry", "price": "Price ₹",
                "ttm_dps": "Dividend, 12m ₹", "yield_pct": "Yield %", "band": "Band", "last_fy_dps": "Last FY ₹",
                "yoy_pct": "YoY %", "paid_last5": "FYs paid (of 5)", "last_ex": "Last ex-date"}),
                hide_index=True, use_container_width=True,
                column_config={"Price ₹": st.column_config.NumberColumn(format="%.2f"),
                               "Dividend, 12m ₹": st.column_config.NumberColumn(format="%.2f"),
                               "Yield %": st.column_config.NumberColumn(format="%.2f"),
                               "Last FY ₹": st.column_config.NumberColumn(format="%.2f"),
                               "YoY %": st.column_config.NumberColumn(format="%+.1f"),
                               "Last ex-date": st.column_config.DateColumn(format="DD MMM YYYY")})
        except Exception as e:  # noqa: BLE001
            st.error(f"Screener failed: {e}")


# =========================================================== STOCK DETAIL
with tab_stock:
    symbol = svc.clean_symbol(st.session_state.get("symbol", ""))
    if not symbol:
        st.info("Enter an NSE symbol in the sidebar.")
        st.stop()

    try:
        with st.spinner(f"Loading {symbol}…"):
            ca = svc.corp_actions(symbol)
            ydiv, yspl = svc.yf_dividends(symbol), svc.yf_splits(symbol)
            q = svc.quote(symbol)
    except Exception as e:  # noqa: BLE001
        st.error(f"Could not load data for **{symbol}**: {e}")
        st.stop()

    if ca.empty and ydiv.empty and not q.get("price"):
        st.error(f"No data found for **{symbol}**. Check the NSE ticker (e.g. IOC, not 'Indian Oil').")
        st.stop()

    div = D.dividend_table(ca, ydiv)
    fs = D.fy_summary(div)
    cons = D.consistency(fs) if len(fs) else {}
    price = q.get("price")
    fv_now = ca.face_val.dropna().iloc[-1] if len(ca) and ca.face_val.notna().any() else np.nan
    ttm = D.ttm_dividend(div) if len(div) else 0.0
    ttm_yield = ttm / price * 100 if price else np.nan
    band = D.yield_band(ttm_yield)

    st.subheader(f"{q['name']}  ·  {symbol}")
    st.caption(" · ".join(x for x in [q.get("sector"), q.get("industry")] if x))

    c = st.columns(4)
    c[0].metric("Market price (LTP)", rs(price))
    c[1].metric("Face value", rs(fv_now, 0) if fv_now == fv_now else "n/a",
                help="Nominal value printed on the share (from NSE). Not the market price.")
    c[2].metric("Book value / share", rs(q.get("book_value")),
                help="Net worth per share (Yahoo Finance, latest reported).")
    c[3].metric("Price / Book", f"{q['pb']:.2f}x" if q.get("pb") else "n/a")
    c = st.columns(4)
    c[0].metric("Dividend, last 12 months", rs(ttm), help="Sum of dividends with ex-date in the last 365 days, per today's share.")
    c[1].metric("Yield on market price", f"{ttm_yield:.2f}%" if ttm_yield == ttm_yield else "n/a",
                help="Last-12-month dividend ÷ current market price.")
    c[2].metric("Yield band", BAND_ICON[band].split(" (")[0],
                help="Above 8% = High, 6-8% = Medium, below 6% = Low.")

    last_done = fs[fs.status == "complete"].tail(1) if len(fs) else pd.DataFrame()
    c = st.columns(3)
    if len(last_done):
        r = last_done.iloc[0]
        c[0].metric(f"{r.fy_label} dividend (last full FY)", rs(r.dps), help="Apr 1 - Mar 31 fiscal year, as declared.")
        c[1].metric("…as % of face value", f"{r.pct_of_fv:,.0f}%" if r.pct_of_fv == r.pct_of_fv else "n/a",
                    help="Indian convention: ₹5 on a ₹2 share is a 250% dividend.")
        c[2].metric("…as yield on market price", f"{r.dps_adj / price * 100:.2f}%" if price else "n/a")

    if div.empty:
        st.warning("No dividends recorded for this stock on NSE/Yahoo.")

    # ---------------------------------------------- period filter
    st.divider()
    period = st.radio("Show events from", ["YTD", "1Y", "3Y", "5Y", "10Y", "All"], index=5, horizontal=True,
                      help="Applies to the dividend list, splits and bonus issues. Fiscal-year tables always show full history.")
    start = D.period_start(period)
    in_p = (lambda s: s if start is None else s[s >= start])

    # ---------------------------------------------- dividends
    if len(div):
        st.markdown("### Dividends per fiscal year  (1 Apr – 31 Mar)")
        fsd = fs[fs.index >= D.fiscal_year(start)] if start is not None else fs
        fig = go.Figure()
        fig.add_bar(x=fsd.fy_label, y=fsd.dps, name="Dividend / share (as declared)", marker_color="#2a6fdb")
        fig.add_scatter(x=fsd.fy_label, y=fsd.payouts, name="No. of payouts", yaxis="y2", mode="lines+markers",
                        line=dict(color="#e08a00"))
        fig.update_layout(height=320, margin=dict(l=0, r=0, t=10, b=0), legend=dict(orientation="h", y=1.12),
                          yaxis=dict(title="₹ per share"), yaxis2=dict(title="payouts", overlaying="y", side="right",
                                                                         showgrid=False, rangemode="tozero"))
        st.plotly_chart(fig, use_container_width=True)

        show = fsd.iloc[::-1][["fy_label", "payouts", "dps", "pct_of_fv", "yoy_pct", "types", "status"]].rename(columns={
            "fy_label": "Fiscal year", "payouts": "Payouts", "dps": "Dividend ₹/share", "pct_of_fv": "% of face value",
            "yoy_pct": "YoY change %", "types": "Type(s)", "status": "Status"})
        st.dataframe(show, hide_index=True, use_container_width=True, column_config={
            "Dividend ₹/share": st.column_config.NumberColumn(format="%.2f"),
            "% of face value": st.column_config.NumberColumn(format="%.0f%%"),
            "YoY change %": st.column_config.NumberColumn(format="%+.1f%%",
                                                          help="Change in dividend per share vs previous FY, adjusted for splits & bonus.")})

        with st.expander("Every payout (date, type, amount)"):
            lst = div[div.ex_date >= start] if start is not None else div
            st.dataframe(lst.iloc[::-1][["ex_date", "fy_label", "sub_kind", "amount", "pct_of_fv", "face_val", "source", "subject"]]
                         .rename(columns={"ex_date": "Ex-date", "fy_label": "FY", "sub_kind": "Type", "amount": "₹/share",
                                          "pct_of_fv": "% of face value", "face_val": "Face value now", "source": "Source",
                                          "subject": "NSE announcement"}),
                         hide_index=True, use_container_width=True,
                         column_config={"Ex-date": st.column_config.DateColumn(format="DD MMM YYYY"),
                                        "₹/share": st.column_config.NumberColumn(format="%.2f"),
                                        "% of face value": st.column_config.NumberColumn(format="%.0f%%")})
            st.caption("Type 'Regular' = NSE announced it as plain 'Dividend' without saying interim or final.")

        # ------------------------------------------- nature & consistency
        st.markdown("### Nature & consistency")
        a, b, c3, d4 = st.columns(4)
        a.metric("Pattern", D.frequency_label(fs), help="Typical number of payouts in each of the last 3 complete fiscal years.")
        b.metric("Years paid", f"{cons['paid']} of {cons['years']}", f"{cons['pct']:.0f}% of FYs since first payout")
        c3.metric("Current streak", f"{cons['streak']} FYs", help="Consecutive complete fiscal years with at least one dividend.")
        d4.metric("Dividend growth (CAGR)", f"{cons['cagr']:.1f}%" if cons["cagr"] == cons["cagr"] else "n/a",
                  help="Compound annual growth of dividend per share, first to last paid FY, adjusted for splits & bonus.")
        done = fs[fs.status == "complete"]
        up, down = int((done.yoy_pct > 0).sum()), int((done.yoy_pct < 0).sum())
        st.write(f"**Does it pay every year?** " + ("✅ Yes, no gaps." if not cons["gaps"] else
                                                  f"⚠️ Missed: {', '.join(cons['gaps'])}."))
        st.write(f"**Year-on-year:** raised in **{up}** FYs, cut in **{down}** FYs, flat/other in {len(done) - up - down - 1}.")
        tmix = div.groupby("sub_kind").agg(Count=("amount", "size"), Total=("amount", "sum")).reset_index().rename(
            columns={"sub_kind": "Type", "Total": "₹ total (as declared)"})
        st.dataframe(tmix, hide_index=True, use_container_width=False)

    # ---------------------------------------------- splits & bonus
    st.markdown("### Stock splits")
    sp, bo, fb, missing = D.splits_and_bonus(ca, yspl)
    sp_p = sp[sp.ex_date >= start] if start is not None else sp
    bo_p = bo[bo.ex_date >= start] if start is not None else bo
    m1, m2, m3, m4 = st.columns(4)
    m1.metric(f"Splits ({period})", len(sp_p), f"{len(sp)} in NSE records")
    m2.metric(f"Bonus issues ({period})", len(bo_p), f"{len(bo)} in NSE records")
    if len(bo) >= 2:
        gaps = bo.ex_date.diff().dt.days.dropna() / 365.25
        m3.metric("Avg gap between bonuses", f"{gaps.mean():.1f} yrs")
        m4.metric("Last bonus", bo.ex_date.max().strftime("%d %b %Y"))
    elif len(bo) == 1:
        m4.metric("Last bonus", bo.ex_date.max().strftime("%d %b %Y"))
    if len(ca):
        st.caption(f"NSE's corporate-action records for this stock start in {ca.ex_date.min().year}; anything earlier is not counted.")
    if fb:
        st.caption("NSE lists no split/bonus for this symbol; showing Yahoo's combined split/bonus factors (can't tell them apart).")
    if sp_p.empty:
        st.write(f"No stock splits in this period ({len(sp)} in NSE records).")
    else:
        st.dataframe(sp_p.iloc[::-1][["ex_date", "ratio_txt", "subject"]].rename(
            columns={"ex_date": "Ex-date", "ratio_txt": "Ratio (old : new shares, face-value change)", "subject": "NSE announcement"}),
            hide_index=True, use_container_width=True,
            column_config={"Ex-date": st.column_config.DateColumn(format="DD MMM YYYY")})
    st.markdown("### Bonus issues")
    if bo_p.empty:
        st.write(f"No bonus issues in this period ({len(bo)} in NSE records).")
    else:
        t = bo_p.iloc[::-1][["ex_date", "ratio_txt", "subject"]].rename(
            columns={"ex_date": "Ex-date", "ratio_txt": "Ratio (new : held)", "subject": "NSE announcement"})
        st.dataframe(t, hide_index=True, use_container_width=True,
                     column_config={"Ex-date": st.column_config.DateColumn(format="DD MMM YYYY")})
        st.caption("A 1:2 bonus means 1 free share for every 2 held.")
    if missing:
        st.warning("Data gap: Yahoo records a split/bonus on " + ", ".join(d.strftime("%d %b %Y") for d in missing)
                   + " that NSE's feed doesn't list. Counts above may be short by that many; "
                     "older dividend amounts for this stock may be off by that factor.")

    # ---------------------------------------------- what-if calculator
    st.divider()
    st.markdown("### What would I earn?")
    st.caption("Same idea as your example: buy 100 shares at market price; if the company pays a given % of face value, "
               "what does that come to, and what is it as a % of what you paid?")
    k1, k2, k3, k4 = st.columns(4)
    shares = k1.number_input("Shares bought", min_value=1, value=100, step=10)
    buy = k2.number_input("Buy price ₹ (default: market price)", min_value=0.01, value=float(price or 100.0), step=1.0)
    fv_in = k3.number_input("Face value ₹", min_value=0.01, value=float(fv_now if fv_now == fv_now else 10.0), step=1.0)
    default_pct = float(last_done.iloc[0].pct_of_fv) if len(last_done) and last_done.iloc[0].pct_of_fv == last_done.iloc[0].pct_of_fv else 100.0
    pct_in = k4.number_input("Dividend (% of face value)", min_value=0.0, value=round(default_pct, 1), step=10.0)
    per_share = fv_in * pct_in / 100
    income, cost = per_share * shares, buy * shares
    r1, r2, r3, r4 = st.columns(4)
    r1.metric("Dividend per share", rs(per_share))
    r2.metric(f"Income on {shares} shares", rs(income))
    r3.metric("Invested", rs(cost, 0))
    r4.metric("Yield on what you paid", f"{income / cost * 100:.2f}%", BAND_ICON[D.yield_band(income / cost * 100)])

    # ---------------------------------------------- calls
    st.divider()
    st.markdown("### Technical & fundamental call")
    cc1, cc2 = st.columns(2)
    try:
        tech = svc.technicals(symbol)
        lab, sc = tech["rating"]["Overall"]
        cc1.metric("Technical rating (TradingView-style)", lab,
                   f"{tech['counts']['Overall'].get('Buy', 0)} buy · {tech['counts']['Overall'].get('Neutral', 0)} neutral · "
                   f"{tech['counts']['Overall'].get('Sell', 0)} sell", delta_color="off")
    except Exception as e:  # noqa: BLE001
        cc1.info(f"Technical rating unavailable: {e}")
    try:
        f = svc.fundamentals(symbol, price)
        sdf = A.score_steps(f["latest"], "Financial" in f["sector"])
        lab, p, n = A.fundamental_call(sdf)
        cc2.metric("Fundamentals (7-step screen)", f"{lab}", f"{p} of {n} tests passed", delta_color="off")
    except Exception as e:  # noqa: BLE001
        cc2.info(f"Fundamental screen unavailable: {e}")
    st.caption("Full breakdown on the **7-Step Analysis** page. Rule-based screens for information only, not investment advice.")
