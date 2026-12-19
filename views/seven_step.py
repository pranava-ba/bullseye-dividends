import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import analysis as A
import svc

st.title("📊 7-Step Stock Analysis")
st.caption("A one-minute health check: seven ratios, each against a rule-of-thumb threshold.")

symbol = svc.clean_symbol(st.session_state.get("symbol", ""))
if not symbol:
    st.info("Pick a stock in the sidebar.")
    st.stop()

try:
    with st.spinner(f"Loading {symbol}…"):
        q = svc.quote(symbol)
        f = svc.fundamentals(symbol, q.get("price"))
except Exception as e:  # noqa: BLE001
    st.error(f"Could not load fundamentals for **{symbol}**: {e}")
    st.stop()

financial = "Financial" in f["sector"]
df = A.score_steps(f["latest"], financial)
label, passed, n = A.fundamental_call(df)

st.subheader(f"{q['name']}  ·  {symbol}")
st.caption(" · ".join(x for x in [q.get("sector"), q.get("industry")] if x))
if financial:
    st.warning("Banks, NBFCs and insurers: ROIC, debt/equity and margins aren't comparable with other sectors "
               "(debt is their raw material), so those steps are skipped. Judge on P/E, ROE and EPS growth.")

with st.container(border=True):
    m = st.columns(4)
    m[0].metric("Market price", f"₹{q['price']:,.2f}" if q.get("price") else "n/a")
    m[1].metric("Steps passed", f"{passed} of {n}")
    m[2].metric("Fundamental call", label)
    m[3].metric("Statements used", f"{f['years']} fiscal years")

tab_score, tab_hist, tab_tech = st.tabs(["✅ Scorecard", "📈 Ratio history", "🧭 Technical rating"])

# ================================================================ scorecard
with tab_score:
    def fmt(r):
        v = r.Value
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return "n/a"
        return f"{v:.2f}x" if r.Unit == "x" else f"{v:.1f}%"

    tbl = df.copy()
    tbl["Result"] = tbl.apply(fmt, axis=1)
    tbl["Verdict"] = tbl.Verdict.map({"Pass": "✅ Pass", "Fail": "❌ Fail"}).fillna(tbl.Verdict)
    tbl = tbl[["Ratio", "Formula", "Great if", "Result", "Verdict"]]

    def tint(col):
        return ["background-color: rgba(46,160,67,.28)" if "Pass" in x else
                "background-color: rgba(218,54,51,.28)" if "Fail" in x else
                "background-color: rgba(128,128,128,.2)" for x in col]

    st.dataframe(tbl.style.apply(tint, subset=["Verdict"]), hide_index=True, use_container_width=True, height=290)
    for k, v in f["notes"].items():
        st.caption(f"**{k}:** {v}")
    st.caption("Latest fiscal year from Yahoo Finance annual statements (P/E uses trailing-12-month EPS and today's price). "
               "ROIC = EBIT × (1 − tax rate) ÷ invested capital. EPS is as reported and not always restated for bonus "
               "issues, so EPS growth can look odd around one.")

# ================================================================ history
with tab_hist:
    hist = f["hist"].sort_index()
    # name, threshold, higher_is_better, unit suffix, rule text
    SPEC = [("ROIC", 15, True, "%", "great above 15%"), ("ROE", 15, True, "%", "great above 15%"),
            ("EBIT Margin", 10, True, "%", "great above 10%"), ("Gross Margin", 40, True, "%", "great above 40%"),
            ("D/E Ratio", 1, False, "x", "great below 1"), ("EPS", None, True, "", "growth > 10% a year is great")]
    st.caption("🟩 meets the rule · 🟥 misses it · dashed line = the threshold")
    cols = st.columns(2)
    shown = 0
    for name, thr, hib, unit, rule in SPEC:
        if financial and name in A.FINANCIAL_NA:
            continue
        s = hist[name].dropna()
        if s.empty:
            continue
        if thr is None:
            ok = [(s.iloc[i] > s.iloc[i - 1]) if i else True for i in range(len(s))]  # EPS: up on prior year
        else:
            ok = [(v > thr) if hib else (v < thr) for v in s.values]
        colors = ["#2ea043" if o else "#da3633" for o in ok]
        txt = [f"{v:.1f}{unit}" if unit != "x" else f"{v:.2f}x" for v in s.values]
        fig = go.Figure(go.Bar(x=s.index.astype(str), y=s.values, marker_color=colors, text=txt, textposition="outside",
                               cliponaxis=False, hovertemplate="%{x}: %{y:.2f}<extra></extra>"))
        if thr is not None:
            fig.add_hline(y=thr, line_dash="dash", line_color="#f2a33a", line_width=2)
        top = max(s.max(), thr or 0)
        fig.update_layout(height=290, margin=dict(l=10, r=10, t=10, b=10), bargap=0.35, showlegend=False,
                          xaxis=dict(type="category", showgrid=False),
                          yaxis=dict(showgrid=True, gridcolor="rgba(128,128,128,.25)", zeroline=True,
                                     zerolinecolor="rgba(128,128,128,.6)", range=[min(0, s.min() * 1.25), top * 1.25 if top > 0 else 1]))
        with cols[shown % 2].container(border=True):
            st.markdown(f"**{name}**  <span style='opacity:.65;font-size:.85em'>· {rule}</span>", unsafe_allow_html=True)
            st.plotly_chart(fig, use_container_width=True)
        shown += 1
    with st.expander("Raw yearly numbers"):
        st.dataframe(f["hist"].sort_index(ascending=False).round(2), use_container_width=True)

# ================================================================ technical
with tab_tech:
    try:
        t = svc.technicals(symbol)
    except Exception as e:  # noqa: BLE001
        st.info(f"Technical rating unavailable: {e}")
        st.stop()
    COLORS = ["#da3633", "#e67e73", "#8a8f98", "#5aae7a", "#2ea043"]

    def gauge(title, lab, score):
        fig = go.Figure(go.Indicator(
            mode="gauge", value=float(np.clip(score, -1, 1)),
            title={"text": f"{title}<br><span style='font-size:1.3em'><b>{lab}</b></span>"},
            gauge=dict(axis=dict(range=[-1, 1], tickvals=[-1, -0.5, 0, 0.5, 1], ticktext=["", "", "", "", ""]),
                       bar=dict(color="#f2f2f2", thickness=0.3),
                       steps=[dict(range=[-1, -0.5], color=COLORS[0]), dict(range=[-0.5, -0.1], color=COLORS[1]),
                              dict(range=[-0.1, 0.1], color=COLORS[2]), dict(range=[0.1, 0.5], color=COLORS[3]),
                              dict(range=[0.5, 1], color=COLORS[4])])))
        fig.update_layout(height=230, margin=dict(l=20, r=20, t=70, b=0))
        return fig

    g = st.columns(3)
    for col, key, title in zip(g, ["Oscillator", "Overall", "Moving average"], ["Oscillators", "Summary", "Moving averages"]):
        lab, sc = t["rating"][key]
        with col.container(border=True):
            st.plotly_chart(gauge(title, lab, sc), use_container_width=True)
            cnt = t["counts"][key]
            st.caption(f"{cnt.get('Sell', 0)} sell · {cnt.get('Neutral', 0)} neutral · {cnt.get('Buy', 0)} buy")

    with st.container(border=True):
        st.markdown("**Price with 50 and 200-day averages**")
        px = t["close"].iloc[-250:]
        fig = go.Figure()
        fig.add_scatter(x=px.index, y=px.values, name="Close", line=dict(color="#9aa0a6"))
        fig.add_scatter(x=px.index, y=t["sma50"].iloc[-250:], name="SMA 50", line=dict(color="#4c8bf5", dash="dot"))
        fig.add_scatter(x=px.index, y=t["sma200"].iloc[-250:], name="SMA 200", line=dict(color="#f2a33a", dash="dot"))
        fig.update_layout(height=320, margin=dict(l=0, r=0, t=10, b=0), legend=dict(orientation="h", y=1.1),
                          yaxis=dict(gridcolor="rgba(128,128,128,.25)"))
        st.plotly_chart(fig, use_container_width=True)

    with st.expander("Every indicator and its signal"):
        tb = t["table"].assign(Value=t["table"].Value.round(2))
        st.dataframe(tb.style.apply(lambda c: ["background-color: rgba(46,160,67,.28)" if x == "Buy" else
                                                 "background-color: rgba(218,54,51,.28)" if x == "Sell" else "" for x in c],
                                    subset=["Signal"]), hide_index=True, use_container_width=True)
    st.caption("Each indicator votes buy / neutral / sell; the net vote sets the label (above +0.5 strong buy, +0.1 buy, below −0.1 sell, "
               "below −0.5 strong sell). Rule-based screens on public data, for information only. Not investment advice.")
