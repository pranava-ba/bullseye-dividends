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
    st.info("Enter an NSE symbol in the sidebar.")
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

m = st.columns(4)
m[0].metric("Market price", f"₹{q['price']:,.2f}" if q.get("price") else "n/a")
m[1].metric("Steps passed", f"{passed} of {n}")
m[2].metric("Fundamental call", label)
m[3].metric("Statements used", f"{f['years']} fiscal years")

# ------------------------------------------------------------- the 7-step table
st.markdown("### The seven steps")


def fmt(r):
    v = r.Value
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "n/a"
    return f"{v:.2f}x" if r.Unit == "x" else f"{v:.1f}%"


tbl = df.copy()
tbl["Result"] = tbl.apply(fmt, axis=1)
tbl["Verdict"] = tbl.Verdict.map({"Pass": "✅ Pass", "Fail": "❌ Fail"}).fillna(tbl.Verdict)
st.dataframe(tbl[["Ratio", "Formula", "Great if", "Result", "Verdict"]], hide_index=True, use_container_width=True)
for k, v in f["notes"].items():
    st.caption(f"{k}: {v}")
st.caption("Latest fiscal year from Yahoo Finance annual statements (P/E uses trailing-12-month EPS and today's price). "
           "ROIC = EBIT × (1 − tax rate) ÷ invested capital. EPS as reported; not always restated for bonus issues, "
           "so EPS growth can look odd around one.")

# ------------------------------------------------------------- history
st.markdown("### How each ratio has moved")
hist = f["hist"].sort_index()
cfg = {"ROIC": (15, ">"), "D/E Ratio": (1, "<"), "ROE": (15, ">"), "EBIT Margin": (10, ">"), "Gross Margin": (40, ">")}
cols = st.columns(3)
for i, (name, (thr, _)) in enumerate(cfg.items()):
    if financial and name in A.FINANCIAL_NA:
        continue
    s = hist[name].dropna()
    if s.empty:
        continue
    fig = go.Figure(go.Bar(x=s.index.astype(str), y=s.values, marker_color="#2a6fdb"))
    fig.add_hline(y=thr, line_dash="dash", line_color="#e08a00", annotation_text=f"threshold {thr}")
    fig.update_layout(title=name, height=240, margin=dict(l=0, r=0, t=40, b=0))
    cols[i % 3].plotly_chart(fig, use_container_width=True)
s = hist["EPS"].dropna()
if len(s):
    fig = go.Figure(go.Bar(x=s.index.astype(str), y=s.values, marker_color="#2a6fdb"))
    fig.update_layout(title="EPS (₹)", height=240, margin=dict(l=0, r=0, t=40, b=0))
    cols[(len(cfg)) % 3].plotly_chart(fig, use_container_width=True)
with st.expander("Raw yearly numbers"):
    st.dataframe(f["hist"].sort_index(ascending=False).round(2), use_container_width=True)

# ------------------------------------------------------------- technical rating
st.markdown("### Technical rating")
try:
    t = svc.technicals(symbol)
except Exception as e:  # noqa: BLE001
    st.info(f"Technical rating unavailable: {e}")
    st.stop()

SCALE = ["Strong Sell", "Sell", "Neutral", "Buy", "Strong Buy"]
COLORS = ["#c0392b", "#e67e73", "#8a8f98", "#5aae7a", "#1e8449"]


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
    col.plotly_chart(gauge(title, lab, sc), use_container_width=True)
    cnt = t["counts"][key]
    col.caption(f"{cnt.get('Sell', 0)} sell · {cnt.get('Neutral', 0)} neutral · {cnt.get('Buy', 0)} buy")

px = t["close"].iloc[-250:]
fig = go.Figure()
fig.add_scatter(x=px.index, y=px.values, name="Close", line=dict(color="#9aa0a6"))
fig.add_scatter(x=px.index, y=t["sma50"].iloc[-250:], name="SMA 50", line=dict(color="#2a6fdb", dash="dot"))
fig.add_scatter(x=px.index, y=t["sma200"].iloc[-250:], name="SMA 200", line=dict(color="#e08a00", dash="dot"))
fig.update_layout(height=320, margin=dict(l=0, r=0, t=10, b=0), legend=dict(orientation="h", y=1.1))
st.plotly_chart(fig, use_container_width=True)

with st.expander("Every indicator and its signal"):
    st.dataframe(t["table"].assign(Value=t["table"].Value.round(2)), hide_index=True, use_container_width=True)
st.caption("Technical rating follows the common TradingView-style method: each indicator votes buy / neutral / sell, "
           "and the net vote sets the label (above +0.5 strong buy, +0.1 buy, below −0.1 sell, below −0.5 strong sell). "
           "Both calls are rule-based screens on public data, for information only. Not investment advice.")
