from datetime import date

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import analysis as A
import data as D
import svc

st.title("💰 Dividends")


def rs(v, d=2):
    return "n/a" if v is None or (isinstance(v, float) and np.isnan(v)) else f"₹{v:,.{d}f}"


symbol = svc.clean_symbol(st.session_state.get("symbol", ""))
if not symbol:
    st.info("Pick a stock in the sidebar.")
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
    st.error(f"No data found for **{symbol}**.")
    st.stop()

div = D.dividend_table(ca, ydiv)
fs = D.fy_summary(div)
cons = D.consistency(fs) if len(fs) else {}
price = q.get("price")
fv_now = ca.face_val.dropna().iloc[-1] if len(ca) and ca.face_val.notna().any() else np.nan
ttm = D.ttm_dividend(div) if len(div) else 0.0
ttm_yield = ttm / price * 100 if price else np.nan
band = D.yield_band(ttm_yield) if ttm > 0 else "n/a"

st.subheader(f"{q['name']}  ·  {symbol}")
st.caption(" · ".join(x for x in [q.get("sector"), q.get("industry")] if x))

# ------------------------------------------------------------------ snapshot
with st.container(border=True):
    st.markdown("##### Snapshot")
    c = st.columns(4)
    c[0].metric("Market price (LTP)", rs(price))
    c[1].metric("Face value", rs(fv_now, 0) if fv_now == fv_now else "n/a",
                help="Nominal value printed on the share (from NSE). Not the market price.")
    c[2].metric("Book value / share", rs(q.get("book_value")), help="Net worth per share (Yahoo Finance, latest reported).")
    c[3].metric("Price / Book", f"{q['pb']:.2f}x" if q.get("pb") else "n/a")
    c = st.columns(4)
    c[0].metric("Dividend, last 12 months", rs(ttm), help="Dividends with ex-date in the last 365 days, per today's share.")
    c[1].metric("Yield on market price", f"{ttm_yield:.2f}%" if ttm_yield == ttm_yield else "n/a")
    c[2].metric("Yield band", D.BAND_LABEL[band], help="Above 8% = High, 6-8% = Medium, below 6% = Low.")
    last_done = fs[fs.status == "complete"].tail(1) if len(fs) else pd.DataFrame()
    if len(last_done):
        r = last_done.iloc[0]
        c[3].metric(f"{r.fy_label} dividend" + (f" ({r.pct_of_fv:,.0f}% of FV)" if r.pct_of_fv == r.pct_of_fv else ""), rs(r.dps),
                    help="Last full fiscal year (1 Apr - 31 Mar), as declared. Indian convention: ₹5 on a ₹2 share is 250%.")

if div.empty:
    st.warning("No dividends recorded for this stock on NSE/Yahoo.")

# ------------------------------------------------------------------ time range
with st.container(border=True):
    st.markdown("##### Time range")
    r1, r2 = st.columns([3, 2])
    period = r1.radio("Show events from", ["YTD", "1Y", "3Y", "5Y", "10Y", "All", "Custom"], index=5, horizontal=True,
                      label_visibility="collapsed",
                      help="Applies to the chart, dividend tables, splits and bonus issues.")
    start, end = (D.period_start(period) if period != "Custom" else None), None
    if period == "Custom":
        lo = (div.ex_date.min().date() if len(div) else date(2000, 1, 1))
        rng = r2.date_input("From – to", value=(max(lo, date(date.today().year - 5, 1, 1)), date.today()),
                            min_value=lo, max_value=date.today(), format="DD/MM/YYYY")
        if isinstance(rng, (tuple, list)) and len(rng) == 2:
            start, end = pd.Timestamp(rng[0]), pd.Timestamp(rng[1])
        elif isinstance(rng, (tuple, list)) and len(rng) == 1:
            start = pd.Timestamp(rng[0])
            r2.caption("Pick an end date.")
    else:
        r2.caption({"YTD": "1 Jan to today", "All": "Full history"}.get(period, f"Last {period}"))


def in_range(s: pd.Series) -> pd.Series:
    m = pd.Series(True, index=s.index)
    if start is not None:
        m &= s >= start
    if end is not None:
        m &= s <= end + pd.Timedelta(days=1)
    return m


d_in = div[in_range(div.ex_date)] if len(div) else div

# ------------------------------------------------------------------ chart
GROUPS = {"Fiscal year (Apr–Mar)": "Y-MAR", "Fiscal quarter": "Q-MAR", "Calendar year": "Y", "Calendar quarter": "Q",
          "Each payout": None}
MEASURES = {"Dividend per share (as declared)": "amount", "Dividend per share (split/bonus adjusted)": "adj_amount",
            "% of face value": "pct_of_fv", "Yield on today's price (%)": "yield", "Number of payouts": "count"}


def period_label(p: pd.Period, freq: str) -> str:
    if freq == "Y-MAR":
        return f"FY{p.qyear - 1}-{str(p.qyear)[2:]}"
    if freq == "Q-MAR":
        return f"FY{p.qyear - 1}-{str(p.qyear)[2:]} Q{p.quarter}"
    if freq == "Y":
        return str(p.year)
    return f"{p.year} Q{p.quarter}"


if len(div):
    with st.container(border=True):
        st.markdown("##### Dividends over time")
        o1, o2, o3 = st.columns(3)
        grp = o1.selectbox("Group by", list(GROUPS), index=0)
        meas = o2.selectbox("Measure", list(MEASURES), index=0)
        kind = o3.selectbox("Chart type", ["Bars", "Line", "Area", "Step"], index=0)
        with st.expander("More chart options"):
            m1, m2, m3, m4 = st.columns(4)
            stack = m1.checkbox("Split by dividend type", value=False,
                                help="Interim / final / special shown as separate colours (bars and area).")
            cum = m2.checkbox("Running total", value=False)
            labels = m3.checkbox("Value labels", value=True)
            grid = m4.checkbox("Gridlines", value=True)
            n1, n2, n3, n4 = st.columns(4)
            show_cnt = n1.checkbox("Overlay payout count", value=False)
            ma_n = n2.number_input("Moving average (periods, 0 = off)", 0, 10, 0)
            color = n3.color_picker("Colour", "#4c8bf5")
            height = n4.slider("Height", 240, 640, 380, 20)

        freq, mcol = GROUPS[grp], MEASURES[meas]
        d = d_in.copy()
        if d.empty:
            st.info("No dividends in this time range.")
        else:
            d["yield"] = d.adj_amount / price * 100 if price else np.nan
            d["count"] = 1
            if freq:
                d["per"] = d.ex_date.dt.to_period(freq)
                last_p = pd.Period(end if end is not None else pd.Timestamp.today(), freq=freq)
                full = pd.period_range(d.per.min(), max(d.per.max(), last_p), freq=freq)
                labs = {p: period_label(p, freq) for p in full}
                d["x"] = d.per.map(labs)
                xs = list(labs.values())
            else:
                d["x"] = d.ex_date.dt.strftime("%d %b %Y")
                xs = list(d.x)
            splitting = stack and kind in ("Bars", "Area")
            if splitting:
                pv = d.pivot_table(index="x", columns="sub_kind", values=mcol, aggfunc="sum").reindex(xs).fillna(0)
            else:
                pv = d.groupby("x")[mcol].sum().reindex(xs).fillna(0).to_frame(meas)
            if cum:
                pv = pv.cumsum()
            tot = pv.sum(axis=1)
            fig = go.Figure()
            fmt = ".0f" if mcol in ("pct_of_fv", "count") else ".2f"
            palette = ["#4c8bf5", "#f2a33a", "#3fb27f", "#d6567a", "#8e6fd8", "#5bc0de"]
            single = len(pv.columns) == 1
            for i, col in enumerate(pv.columns):
                clr = color if single else palette[i % len(palette)]
                if kind == "Bars":
                    fig.add_bar(x=xs, y=pv[col], name=str(col), marker_color=clr)
                elif kind == "Line":
                    fig.add_scatter(x=xs, y=pv[col], name=str(col), mode="lines+markers", line=dict(color=clr, width=2.5))
                elif kind == "Area":
                    fig.add_scatter(x=xs, y=pv[col], name=str(col), mode="lines", fill="tozeroy" if not splitting else "tonexty",
                                    stackgroup="a" if splitting else None, line=dict(color=clr, width=2))
                else:
                    fig.add_scatter(x=xs, y=pv[col], name=str(col), mode="lines", line=dict(color=clr, width=2.5, shape="hv"))
            if labels:  # one label per period showing the total
                fig.add_scatter(x=xs, y=tot, mode="text", text=[f"{v:{fmt}}" if v else "" for v in tot],
                                textposition="top center", showlegend=False, hoverinfo="skip")
            if ma_n:
                fig.add_scatter(x=xs, y=tot.rolling(int(ma_n), min_periods=1).mean(), name=f"{int(ma_n)}-period average",
                                mode="lines", line=dict(color="#e5534b", width=2, dash="dash"))
            if show_cnt and mcol != "count":
                cnt = d.groupby("x").size().reindex(xs).fillna(0)
                fig.add_scatter(x=xs, y=cnt, name="Payouts", yaxis="y2", mode="lines+markers",
                                line=dict(color="#aaaaaa", width=1.5, dash="dot"))
            fig.update_layout(height=height, margin=dict(l=0, r=0, t=20, b=0), barmode="stack", bargap=0.25,
                              legend=dict(orientation="h", y=1.1),
                              xaxis=dict(type="category", showgrid=False, tickangle=-45 if len(xs) > 12 else 0),
                              yaxis=dict(showgrid=grid, gridcolor="rgba(128,128,128,.25)", rangemode="tozero"),
                              yaxis2=dict(overlaying="y", side="right", showgrid=False, rangemode="tozero", title="payouts"))
            st.plotly_chart(fig, use_container_width=True)
            st.caption(f"{meas}{' · running total' if cum else ''}, grouped by {grp}. "
                       + ("'As declared' is the rupee amount announced at the time; use the adjusted measure to compare years "
                          "across splits and bonus issues." if mcol == "amount" else ""))

    # ------------------------------------------------------------------ FY table
    with st.container(border=True):
        st.markdown("##### Per fiscal year  (1 Apr – 31 Mar)")
        fsd = fs
        if start is not None:
            fsd = fsd[fsd.index >= D.fiscal_year(start)]
        if end is not None:
            fsd = fsd[fsd.index <= D.fiscal_year(end)]
        show = fsd.iloc[::-1][["fy_label", "payouts", "dps", "pct_of_fv", "yoy_pct", "types", "status"]].rename(columns={
            "fy_label": "Fiscal year", "payouts": "Payouts", "dps": "Dividend ₹/share", "pct_of_fv": "% of face value",
            "yoy_pct": "YoY change", "types": "Type(s)", "status": "Status"})

        def tint(col):
            return [("background-color: rgba(46,160,67,.3)" if x > 0 else "background-color: rgba(218,54,51,.3)" if x < 0 else "")
                    if x == x else "" for x in col]

        st.dataframe(show.style.apply(tint, subset=["YoY change"]).format(
            {"Dividend ₹/share": "{:.2f}", "% of face value": "{:.0f}%", "YoY change": "{:+.1f}%"}, na_rep="–"),
            hide_index=True, use_container_width=True, height=min(60 + 36 * len(show), 420))
        st.caption("YoY change is adjusted for splits and bonus issues.")
        with st.expander("Every payout (date, type, amount)"):
            st.dataframe(d_in.iloc[::-1][["ex_date", "fy_label", "sub_kind", "amount", "pct_of_fv", "source", "subject"]]
                         .rename(columns={"ex_date": "Ex-date", "fy_label": "FY", "sub_kind": "Type", "amount": "₹/share",
                                          "pct_of_fv": "% of face value", "source": "Source", "subject": "NSE announcement"}),
                         hide_index=True, use_container_width=True,
                         column_config={"Ex-date": st.column_config.DateColumn(format="DD MMM YYYY"),
                                        "₹/share": st.column_config.NumberColumn(format="%.2f"),
                                        "% of face value": st.column_config.NumberColumn(format="%.0f%%")})
            st.caption("Type 'Regular' = NSE announced plain 'Dividend' without saying interim or final.")

    # ------------------------------------------------------------------ consistency
    with st.container(border=True):
        st.markdown("##### Nature & consistency")
        a, b, c3, d4 = st.columns(4)
        a.metric("Pattern", D.frequency_label(fs), help="Typical payouts in each of the last 3 complete fiscal years.")
        b.metric("Years paid", f"{cons['paid']} of {cons['years']}", f"{cons['pct']:.0f}% of FYs since first payout", delta_color="off")
        c3.metric("Current streak", f"{cons['streak']} FYs", help="Consecutive complete fiscal years with a dividend.")
        d4.metric("Dividend growth (CAGR)", f"{cons['cagr']:.1f}%" if cons["cagr"] == cons["cagr"] else "n/a",
                  help="First to last paid FY, adjusted for splits & bonus.")
        done = fs[fs.status == "complete"]
        up, down = int((done.yoy_pct > 0).sum()), int((done.yoy_pct < 0).sum())
        st.write("**Pays every year?** " + ("✅ Yes, no gaps." if not cons["gaps"] else f"⚠️ Missed: {', '.join(cons['gaps'])}."))
        st.write(f"**Year-on-year:** raised in **{up}** FYs, cut in **{down}** FYs.")
        tmix = d_in.groupby("sub_kind").agg(Count=("amount", "size"), Total=("amount", "sum")).reset_index().rename(
            columns={"sub_kind": "Type", "Total": "₹ total (as declared)"})
        if len(tmix):
            st.dataframe(tmix, hide_index=True)

# ------------------------------------------------------------------ splits & bonus
with st.container(border=True):
    st.markdown("##### Splits & bonus issues")
    sp, bo, fb, missing = D.splits_and_bonus(ca, yspl)
    sp_p, bo_p = sp[in_range(sp.ex_date)], bo[in_range(bo.ex_date)]
    m1, m2, m3, m4 = st.columns(4)
    m1.metric(f"Splits ({period})", len(sp_p), f"{len(sp)} in NSE records", delta_color="off")
    m2.metric(f"Bonus issues ({period})", len(bo_p), f"{len(bo)} in NSE records", delta_color="off")
    if len(bo) >= 2:
        m3.metric("Avg gap between bonuses", f"{(bo.ex_date.diff().dt.days.dropna() / 365.25).mean():.1f} yrs")
    if len(bo):
        m4.metric("Last bonus", bo.ex_date.max().strftime("%d %b %Y"))
    t1, t2 = st.columns(2)
    with t1:
        st.markdown("**Splits**")
        if sp_p.empty:
            st.write("None in this range.")
        else:
            st.dataframe(sp_p.iloc[::-1][["ex_date", "ratio_txt"]].rename(columns={"ex_date": "Ex-date", "ratio_txt": "Ratio (old : new, face value)"}),
                         hide_index=True, use_container_width=True,
                         column_config={"Ex-date": st.column_config.DateColumn(format="DD MMM YYYY")})
    with t2:
        st.markdown("**Bonus issues**")
        if bo_p.empty:
            st.write("None in this range.")
        else:
            st.dataframe(bo_p.iloc[::-1][["ex_date", "ratio_txt"]].rename(columns={"ex_date": "Ex-date", "ratio_txt": "Ratio (new : held)"}),
                         hide_index=True, use_container_width=True,
                         column_config={"Ex-date": st.column_config.DateColumn(format="DD MMM YYYY")})
            st.caption("1:2 means 1 free share for every 2 held.")
    if len(ca):
        st.caption(f"NSE's records for this stock start in {ca.ex_date.min().year}; earlier events aren't counted.")
    if fb:
        st.caption("NSE lists no split/bonus here; showing Yahoo's combined factors (can't tell them apart).")
    if missing:
        st.warning("Data gap: Yahoo records a split/bonus on " + ", ".join(d.strftime("%d %b %Y") for d in missing)
                   + " that NSE doesn't list. Older dividend amounts may be off by that factor.")

# ------------------------------------------------------------------ calculator
with st.container(border=True):
    st.markdown("##### What would I earn?")
    st.caption("Buy shares at market price; if the company pays a given % of face value, what is the income and the return on what you paid?")
    k1, k2, k3, k4 = st.columns(4)
    shares = k1.number_input("Shares bought", min_value=1, value=100, step=10)
    buy = k2.number_input("Buy price ₹", min_value=0.01, value=float(price or 100.0), step=1.0)
    fv_in = k3.number_input("Face value ₹", min_value=0.01, value=float(fv_now if fv_now == fv_now else 10.0), step=1.0)
    lp = last_done.iloc[0].pct_of_fv if len(last_done) else np.nan
    pct_in = k4.number_input("Dividend (% of face value)", min_value=0.0, value=round(float(lp) if lp == lp else 100.0, 1), step=10.0)
    per_share = fv_in * pct_in / 100
    income, cost = per_share * shares, buy * shares
    r1, r2, r3, r4 = st.columns(4)
    r1.metric("Dividend per share", rs(per_share))
    r2.metric(f"Income on {shares} shares", rs(income))
    r3.metric("Invested", rs(cost, 0))
    r4.metric("Yield on what you paid", f"{income / cost * 100:.2f}%", D.BAND_LABEL[D.yield_band(income / cost * 100)], delta_color="off")

# ------------------------------------------------------------------ calls
with st.container(border=True):
    st.markdown("##### Technical & fundamental call")
    cc1, cc2 = st.columns(2)
    try:
        tech = svc.technicals(symbol)
        lab, sc = tech["rating"]["Overall"]
        cn = tech["counts"]["Overall"]
        cc1.metric("Technical rating (TradingView-style)", lab,
                   f"{cn.get('Buy', 0)} buy · {cn.get('Neutral', 0)} neutral · {cn.get('Sell', 0)} sell", delta_color="off")
    except Exception as e:  # noqa: BLE001
        cc1.info(f"Technical rating unavailable: {e}")
    try:
        f = svc.fundamentals(symbol, price)
        sdf = A.score_steps(f["latest"], "Financial" in f["sector"])
        lab, p, n = A.fundamental_call(sdf)
        cc2.metric("Fundamentals (7-step screen)", lab, f"{p} of {n} tests passed", delta_color="off")
    except Exception as e:  # noqa: BLE001
        cc2.info(f"Fundamental screen unavailable: {e}")
    st.caption("Full breakdown on the **7-Step Analysis** page. Rule-based screens for information only, not investment advice.")
