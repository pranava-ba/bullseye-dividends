"""7-step ratio analysis (from yfinance statements) and a TradingView-style technical rating."""
from __future__ import annotations

import numpy as np
import pandas as pd
import yfinance as yf

# name, formula text, rule text, test, unit
STEPS = [
    ("P/E Ratio", "Price per share / EPS", "< 20", lambda v: v < 20, "x"),
    ("ROIC", "NOPAT / Invested capital", "> 15%", lambda v: v > 15, "%"),
    ("D/E Ratio", "Total debt / Equity", "< 1", lambda v: v < 1, "x"),
    ("EPS growth", "Net income / Shares (CAGR)", "> 10% CAGR", lambda v: v > 10, "%"),
    ("ROE", "Net income / Equity", "> 15%", lambda v: v > 15, "%"),
    ("EBIT Margin", "EBIT / Sales", "> 10%", lambda v: v > 10, "%"),
    ("Gross Margin", "(Sales - COGS) / Sales", "> 40%", lambda v: v > 40, "%"),
]
# Ratios that don't mean the same thing for banks / NBFCs / insurers.
FINANCIAL_NA = {"ROIC", "D/E Ratio", "EBIT Margin", "Gross Margin"}


def _row(df: pd.DataFrame, *names: str) -> pd.Series:
    for n in names:
        if n in df.index:
            return pd.to_numeric(df.loc[n], errors="coerce")
    return pd.Series(np.nan, index=df.columns)


def _cagr(series: pd.Series) -> float:
    """CAGR across a newest-first annual series; NaN if the endpoints aren't positive."""
    s = series.dropna()
    if len(s) < 2:
        return np.nan
    new, old, n = s.iloc[0], s.iloc[-1], len(s) - 1
    if old <= 0 or new <= 0:
        return np.nan
    return ((new / old) ** (1 / n) - 1) * 100


def fundamentals(symbol: str, price: float | None) -> dict:
    """Yearly ratio table (newest first) + the headline value for each step."""
    t = yf.Ticker(f"{symbol}.NS")
    inc, bs = t.financials, t.balance_sheet
    if inc is None or inc.empty or bs is None or bs.empty:
        raise ValueError("No annual statements available for this symbol on Yahoo Finance.")
    yrs = inc.columns.intersection(bs.columns)
    inc, bs = inc[yrs], bs[yrs]

    rev = _row(inc, "Total Revenue", "Operating Revenue")
    cogs = _row(inc, "Cost Of Revenue", "Reconciled Cost Of Revenue")
    gp = _row(inc, "Gross Profit")
    gp = gp.where(gp.notna(), rev - cogs)
    ebit = _row(inc, "EBIT", "Operating Income")
    ni = _row(inc, "Net Income Common Stockholders", "Net Income")
    pretax, taxp = _row(inc, "Pretax Income"), _row(inc, "Tax Provision")
    tax = (taxp / pretax).clip(0, 0.4).fillna(_row(inc, "Tax Rate For Calcs")).fillna(0.25)
    eps = _row(inc, "Diluted EPS", "Basic EPS")
    if eps.isna().all():
        eps = ni / _row(bs, "Ordinary Shares Number", "Share Issued")
    equity = _row(bs, "Stockholders Equity", "Common Stock Equity")
    debt = _row(bs, "Total Debt")
    invested = _row(bs, "Invested Capital")
    invested = invested.where(invested.notna(), debt + equity)

    hist = pd.DataFrame({
        "Revenue": rev, "EBIT": ebit, "Net income": ni, "EPS": eps,
        "ROIC": ebit * (1 - tax) / invested * 100, "D/E Ratio": debt / equity,
        "ROE": ni / equity * 100, "EBIT Margin": ebit / rev * 100, "Gross Margin": gp / rev * 100,
    })
    hist.index = pd.to_datetime(hist.index).year
    hist.index.name = "FY end (calendar yr)"

    try:
        info = t.info or {}
    except Exception:  # noqa: BLE001
        info = {}
    ttm_eps = info.get("trailingEps")
    last_eps = eps.dropna().iloc[0] if eps.notna().any() else np.nan
    pe_eps = ttm_eps if ttm_eps and ttm_eps > 0 else last_eps
    pe = price / pe_eps if price and pe_eps and pe_eps > 0 else np.nan

    latest = {
        "P/E Ratio": pe,
        "ROIC": hist["ROIC"].iloc[0], "D/E Ratio": hist["D/E Ratio"].iloc[0],
        "EPS growth": _cagr(eps), "ROE": hist["ROE"].iloc[0],
        "EBIT Margin": hist["EBIT Margin"].iloc[0], "Gross Margin": hist["Gross Margin"].iloc[0],
    }
    notes = {"P/E Ratio": f"EPS used: {pe_eps:.2f} ({'trailing 12m' if pe_eps == ttm_eps else 'last FY'})"
                          if pe_eps == pe_eps else "EPS missing or negative",
             "EPS growth": f"{len(eps.dropna()) - 1}-yr CAGR from annual diluted EPS"}
    return dict(hist=hist, latest=latest, notes=notes, sector=info.get("sector") or "",
                years=int(len(yrs)))


def score_steps(latest: dict, financial: bool) -> pd.DataFrame:
    rows = []
    for name, formula, rule, test, unit in STEPS:
        v = latest.get(name, np.nan)
        if financial and name in FINANCIAL_NA:
            verdict = "n/a (financial)"
        elif v is None or (isinstance(v, float) and np.isnan(v)):
            verdict = "no data"
        else:
            verdict = "Pass" if test(v) else "Fail"
        rows.append(dict(Ratio=name, Formula=formula, **{"Great if": rule}, Value=v, Unit=unit, Verdict=verdict))
    return pd.DataFrame(rows)


def fundamental_call(df: pd.DataFrame) -> tuple[str, int, int]:
    usable = df[df.Verdict.isin(["Pass", "Fail"])]
    passed, n = int((usable.Verdict == "Pass").sum()), len(usable)
    if n < 3:
        return "Not enough data", passed, n
    r = passed / n
    label = ("Strong" if r >= 0.8 else "Good" if r >= 0.6 else "Mixed" if r >= 0.4 else "Weak")
    return label, passed, n


# ------------------------------------------------------------ technical rating
def _rsi(c: pd.Series, n=14) -> pd.Series:
    d = c.diff()
    up, dn = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean(), (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def technicals(symbol: str) -> dict:
    import upstox
    h = upstox.candles(symbol, 730)  # Upstox first (split/bonus-adjusted, official feed); Yahoo is the fallback
    if h is None or len(h) < 60:
        h = yf.Ticker(f"{symbol}.NS").history(period="2y", auto_adjust=True).dropna(subset=["Close"])
    if len(h) < 60:
        raise ValueError("Not enough price history for technical indicators.")
    c, hi, lo = h.Close, h.High, h.Low
    last = c.iloc[-1]
    votes: list[tuple[str, str, float, str]] = []  # group, indicator, value, vote

    def add(group, name, val, vote):
        votes.append((group, name, float(val) if val == val else np.nan, vote))

    rsi = _rsi(c)
    add("Oscillator", "RSI (14)", rsi.iloc[-1],
        "Buy" if rsi.iloc[-1] < 30 else "Sell" if rsi.iloc[-1] > 70 else "Neutral")
    ll, hh = lo.rolling(14).min(), hi.rolling(14).max()
    k = (100 * (c - ll) / (hh - ll)).rolling(3).mean()
    dd = k.rolling(3).mean()
    add("Oscillator", "Stochastic %K (14,3,3)", k.iloc[-1],
        "Buy" if k.iloc[-1] < 20 and k.iloc[-1] > dd.iloc[-1] else
        "Sell" if k.iloc[-1] > 80 and k.iloc[-1] < dd.iloc[-1] else "Neutral")
    tp = (hi + lo + c) / 3
    cci = (tp - tp.rolling(20).mean()) / (0.015 * tp.rolling(20).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True))
    add("Oscillator", "CCI (20)", cci.iloc[-1],
        "Buy" if cci.iloc[-1] < -100 and cci.iloc[-1] > cci.iloc[-2] else
        "Sell" if cci.iloc[-1] > 100 and cci.iloc[-1] < cci.iloc[-2] else "Neutral")
    up, dn = hi.diff(), -lo.diff()
    pdm, mdm = ((up > dn) & (up > 0)) * up, ((dn > up) & (dn > 0)) * dn
    tr = pd.concat([hi - lo, (hi - c.shift()).abs(), (lo - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / 14, adjust=False).mean()
    pdi, mdi = 100 * pdm.ewm(alpha=1 / 14, adjust=False).mean() / atr, 100 * mdm.ewm(alpha=1 / 14, adjust=False).mean() / atr
    adx = (100 * (pdi - mdi).abs() / (pdi + mdi)).ewm(alpha=1 / 14, adjust=False).mean()
    add("Oscillator", "ADX (14)", adx.iloc[-1],
        "Buy" if adx.iloc[-1] > 20 and pdi.iloc[-1] > mdi.iloc[-1] else
        "Sell" if adx.iloc[-1] > 20 and pdi.iloc[-1] < mdi.iloc[-1] else "Neutral")
    ao = ((hi + lo) / 2).rolling(5).mean() - ((hi + lo) / 2).rolling(34).mean()
    add("Oscillator", "Awesome Oscillator", ao.iloc[-1],
        "Buy" if ao.iloc[-1] > 0 and ao.iloc[-1] > ao.iloc[-2] else
        "Sell" if ao.iloc[-1] < 0 and ao.iloc[-1] < ao.iloc[-2] else "Neutral")
    mom = c - c.shift(10)
    add("Oscillator", "Momentum (10)", mom.iloc[-1], "Buy" if mom.iloc[-1] > 0 else "Sell")
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    sig = macd.ewm(span=9, adjust=False).mean()
    add("Oscillator", "MACD (12,26,9)", macd.iloc[-1], "Buy" if macd.iloc[-1] > sig.iloc[-1] else "Sell")
    wr = -100 * (hh - c) / (hh - ll)
    add("Oscillator", "Williams %R (14)", wr.iloc[-1],
        "Buy" if wr.iloc[-1] < -80 else "Sell" if wr.iloc[-1] > -20 else "Neutral")
    for n in (10, 20, 30, 50, 100, 200):
        for kind, ma in (("EMA", c.ewm(span=n, adjust=False).mean()), ("SMA", c.rolling(n).mean())):
            if ma.notna().iloc[-1]:
                add("Moving average", f"{kind} {n}", ma.iloc[-1], "Buy" if last > ma.iloc[-1] else "Sell")

    tbl = pd.DataFrame(votes, columns=["Group", "Indicator", "Value", "Signal"])

    def rate(sub: pd.DataFrame) -> tuple[str, float]:
        s = (sub.Signal == "Buy").sum() - (sub.Signal == "Sell").sum()
        sc = s / max(len(sub), 1)
        lab = ("Strong Buy" if sc > 0.5 else "Buy" if sc > 0.1 else "Neutral" if sc >= -0.1
               else "Sell" if sc >= -0.5 else "Strong Sell")
        return lab, sc

    out = {g: rate(tbl[tbl.Group == g]) for g in ("Oscillator", "Moving average")}
    out["Overall"] = rate(tbl)
    counts = {g: tbl[tbl.Group == g].Signal.value_counts().to_dict() for g in ("Oscillator", "Moving average")}
    counts["Overall"] = tbl.Signal.value_counts().to_dict()
    return dict(table=tbl, rating=out, counts=counts, close=h.Close, sma50=c.rolling(50).mean(),
                sma200=c.rolling(200).mean(), last=float(last))
