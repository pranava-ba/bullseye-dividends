"""Data layer: NSE corporate actions + yfinance prices/fundamentals.

All public functions are plain (no Streamlit) so they can be tested from a shell.
Streamlit caching is applied in the page modules.
"""
from __future__ import annotations

import io
import re
from datetime import date

import numpy as np
import pandas as pd
import requests
import yfinance as yf

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

_session: requests.Session | None = None


def _nse() -> requests.Session:
    global _session
    if _session is None:
        s = requests.Session()
        s.headers.update({"User-Agent": _UA, "Accept": "application/json",
                          "Referer": "https://www.nseindia.com/"})
        try:  # primes cookies; NSE answers 403 on some pages but still sets them
            s.get("https://www.nseindia.com/companies-listing/corporate-filings-actions", timeout=15)
        except requests.RequestException:
            pass
        _session = s
    return _session


# ----------------------------------------------------------------- helpers
def fiscal_year(d: pd.Timestamp) -> int:
    """Indian FY starts 1 April: ex-date Apr-2025..Mar-2026 -> 2025."""
    return d.year if d.month >= 4 else d.year - 1


def fy_label(start: int) -> str:
    return f"FY{start}-{str(start + 1)[2:]}"


def current_fy() -> int:
    return fiscal_year(pd.Timestamp.today())


# ------------------------------------------------------ NSE corporate actions
_AMT = re.compile(r"\b(?:rs|re|inr)\.?\s*([\d]+(?:\.\d+)?)", re.I)
_PCT = re.compile(r"([\d]+(?:\.\d+)?)\s*%")
_BONUS = re.compile(r"bonus\s*(?:issue)?\s*(?:of)?\s*(\d+)\s*:\s*(\d+)", re.I)
_IS_DIV = re.compile(r"\bdiv(?!ision)", re.I)
_SPLIT = re.compile(r"from\s*(?:rs|re)\.?\s*([\d.]+).*?to\s*(?:rs|re)\.?\s*([\d.]+)", re.I)


def _div_kind(s: str) -> str:
    low = s.lower()
    special = "special" in low or "spl" in low
    interim = "interim" in low or "int div" in low
    final = "final" in low or "fin div" in low or "agm" in low or "annual general" in low
    if special and (final or interim):
        return "Final + Special" if final else "Interim + Special"
    if special:
        return "Special"
    if interim:
        return "Interim"
    if final:
        return "Final"
    return "Regular"


def _div_amount(subject: str, face_val: float) -> float:
    """Rupees per share declared in an NSE subject line (NaN if unparseable)."""
    s = re.sub(r"(?:\band\s+)?bonus\s*(?:issue)?\s*\d+\s*:\s*\d+", " ", subject, flags=re.I)
    s = re.split(r"\band\s+rights\b", s, flags=re.I)[0]
    s = re.split(r"\(?\s*including\b", s, flags=re.I)[0]
    s = re.sub(r"purpose revised", "", s, flags=re.I)
    s = s.replace("Rs#", "Rs ").replace("Rs.", "Rs ")
    amts = [float(x) for x in _AMT.findall(s)]
    if not amts:  # "Interim Dividend 3 Per Share"
        amts = [float(x) for x in re.findall(r"([\d]+(?:\.\d+)?)\s*(?:/-)?\s*p(?:er|r)\s*sh", s, flags=re.I)]
    if amts:
        return float(sum(amts))
    pcts = [float(x) for x in _PCT.findall(s)]
    if pcts and face_val:  # "Dividend - 250%" == 250% of face value
        return float(sum(pcts)) * face_val / 100.0
    return float("nan")


def corporate_actions(symbol: str) -> pd.DataFrame:
    """All NSE corporate actions for a symbol, classified.

    Columns: ex_date, kind (Dividend/Bonus/Split/Other), sub_kind, amount,
             ratio_txt, ratio_new, ratio_old, face_val, subject
    """
    url = "https://www.nseindia.com/api/corporates-corporateActions"
    params = {"index": "equities", "symbol": symbol, "from_date": "01-01-1990",
              "to_date": date.today().strftime("%d-%m-%Y")}  # params: symbols like M&M need URL-encoding
    last = None
    for _ in range(2):
        try:
            r = _nse().get(url, params=params, timeout=30)
            r.raise_for_status()
            raw = r.json()
            break
        except Exception as e:  # noqa: BLE001
            last = e
            globals()["_session"] = None  # rebuild cookies once
    else:
        raise RuntimeError(f"NSE corporate-actions request failed: {last}")

    rows = []
    for x in raw:
        ex = pd.to_datetime(x.get("exDate"), format="%d-%b-%Y", errors="coerce")
        if pd.isna(ex):
            continue
        subj = " ".join(str(x.get("subject", "")).split())
        fv = pd.to_numeric(x.get("faceVal"), errors="coerce")
        fv = float(fv) if pd.notna(fv) else float("nan")
        low = subj.lower()
        base = dict(ex_date=ex, face_val=fv, subject=subj, amount=np.nan, sub_kind="",
                    ratio_txt="", ratio_new=np.nan, ratio_old=np.nan)
        if _IS_DIV.search(subj):
            amt = _div_amount(subj, fv)
            rows.append({**base, "kind": "Dividend", "sub_kind": _div_kind(subj), "amount": amt})
        m = _BONUS.search(subj)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            rows.append({**base, "kind": "Bonus", "sub_kind": "Bonus", "amount": np.nan,
                         "ratio_new": a, "ratio_old": b, "ratio_txt": f"{a}:{b}"})
        m = _SPLIT.search(subj)
        if m and ("split" in low or "sub-division" in low or "sub division" in low):
            old, new = float(m.group(1)), float(m.group(2))
            if new > 0:
                n = old / new
                rows.append({**base, "kind": "Split", "sub_kind": "Split",
                             "ratio_new": n, "ratio_old": 1, "ratio_txt": f"1:{n:g}  (FV Rs {old:g} -> Rs {new:g})"})
        if not (_IS_DIV.search(subj) or _BONUS.search(subj) or "split" in low or "sub-division" in low):
            rows.append({**base, "kind": "Other", "sub_kind": subj.split("-")[0].strip()[:30]})
    df = pd.DataFrame(rows)
    if df.empty:
        return pd.DataFrame(columns=["ex_date", "kind", "sub_kind", "amount", "ratio_txt",
                                     "ratio_new", "ratio_old", "face_val", "subject"])
    return df.sort_values("ex_date").reset_index(drop=True)


# ------------------------------------------------------------ yfinance pieces
def yf_ticker(symbol: str) -> yf.Ticker:
    return yf.Ticker(f"{symbol}.NS")


def yf_dividends(symbol: str) -> pd.Series:
    s = yf_ticker(symbol).dividends
    if s.empty:
        return s
    s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
    return s


def yf_splits(symbol: str) -> pd.Series:
    s = yf_ticker(symbol).splits
    if s.empty:
        return s
    s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
    return s


_yq_fail, _yq_until = 0, 0.0


def _note_yahoo_error(msg: str) -> None:
    """Yahoo's quote endpoint 401s ("Invalid Crumb") from cloud IPs.  After a few, stop asking for 10 minutes."""
    global _yq_fail, _yq_until
    low = msg.lower()
    if "401" in low or "crumb" in low or "unauthorized" in low or _rate_limited(msg):
        _yq_fail += 1
        if _yq_fail >= 5:
            import time
            _yq_until, _yq_fail = time.time() + 600, 0


def _yahoo_quote_blocked() -> bool:
    import time
    return time.time() < _yq_until


def reconcile_price_src(symbol: str, yahoo_price) -> tuple[float | None, str]:
    """(price, source).  When sources disagree, Upstox wins: Upstox's live price first, then (Yahoo vs NSE's official
    close) -- Yahoo's quote can be stale on illiquid names/REITs (BIRET carried a 2024 price), so Yahoo is kept only
    when within 4% of NSE's close."""
    import upstox
    up = upstox.last_price(symbol)
    if up:
        return up, "Upstox"
    ref = bhavcopy().get(symbol)
    try:
        yp = float(yahoo_price) if yahoo_price is not None else None
    except (TypeError, ValueError):
        yp = None
    if yp is not None and yp != yp:
        yp = None
    if ref is None:
        return yp, ("Yahoo" if yp else "unavailable")
    if yp is None or abs(yp / ref["close"] - 1) > 0.04:
        return ref["close"], f"NSE close {ref['date']:%d %b}"
    return yp, "Yahoo"


def reconcile_price(symbol: str, yahoo_price) -> float | None:
    return reconcile_price_src(symbol, yahoo_price)[0]


def quote(symbol: str) -> dict:
    """Current price (LTP / last close), book value and a few identity fields."""
    t = yf_ticker(symbol)
    try:
        info = t.info or {}
    except Exception:  # noqa: BLE001
        info = {}
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    if not price:
        try:
            price = float(t.fast_info["last_price"])
        except Exception:  # noqa: BLE001
            price = None
    price = reconcile_price(symbol, price)
    return dict(
        name=info.get("longName") or info.get("shortName") or symbol,
        sector=info.get("sector"), industry=info.get("industry"),
        price=price, prev_close=info.get("previousClose"),
        book_value=info.get("bookValue"), pb=info.get("priceToBook"),
        pe=info.get("trailingPE"), mcap=info.get("marketCap"),
        w52_hi=info.get("fiftyTwoWeekHigh"), w52_lo=info.get("fiftyTwoWeekLow"),
        currency=info.get("currency", "INR"),
    )


# ----------------------------------------------------- dividend analytics
def adjustment_factors(ca: pd.DataFrame, dates: pd.Series) -> pd.Series:
    """Cumulative split/bonus factor still to come after each date.

    A dividend declared before a 1:1 bonus (factor 2) is worth half per
    *today's* share.  Same convention Yahoo/Google use for back-adjusting.
    """
    ev = ca[ca.kind.isin(["Split", "Bonus"])]
    f = []
    for d in dates:
        later = ev[ev.ex_date >= d]
        k = 1.0
        for r in later.itertuples():
            k *= r.ratio_new if r.kind == "Split" else (r.ratio_new + r.ratio_old) / r.ratio_old
        f.append(k)
    return pd.Series(f, index=dates.index)


def dividend_table(ca: pd.DataFrame, yf_div: pd.Series) -> pd.DataFrame:
    """NSE dividends, with yfinance amounts filling unparseable rows."""
    d = ca[ca.kind == "Dividend"].copy()
    if d.empty:
        return d
    d["source"] = "NSE"
    # NSE's faceVal is today's face value; undo later face-value splits to get the one in force then
    sp = ca[ca.kind == "Split"]
    d["fv_then"] = [fv * float(np.prod(sp[sp.ex_date >= dt].ratio_new)) if fv == fv else np.nan
                    for dt, fv in zip(d.ex_date, d.face_val)]
    pct = d.subject.map(lambda x: sum(float(v) for v in _PCT.findall(x)))
    pct_based = d.amount.isna() | (~d.subject.map(lambda x: bool(_AMT.search(x))) & (pct > 0))
    d.loc[pct_based & (pct > 0), "amount"] = pct * d.fv_then / 100
    fac = adjustment_factors(ca, d.ex_date)
    d["adj_amount"] = d.amount / fac
    if yf_div is None or yf_div.empty:
        yf_div = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    for i, r in d[d.amount.isna() | (d.amount <= 0)].iterrows():
        near = yf_div[(yf_div.index >= r.ex_date - pd.Timedelta(days=5)) &
                      (yf_div.index <= r.ex_date + pd.Timedelta(days=5))]
        if len(near):  # yfinance is already adjusted: derive the declared amount from it
            d.at[i, "adj_amount"] = float(near.sum())
            d.at[i, "amount"] = float(near.sum()) * fac[i]
            d.at[i, "source"] = "yfinance"
    d = d.dropna(subset=["amount"])
    if len(yf_div):  # NSE's text occasionally has the wrong amount (NTPC Feb-2024: 2.25 vs the declared 3.25): Yahoo arbitrates
        for i, r in d[d.source == "NSE"].iterrows():
            near = yf_div[(yf_div.index >= r.ex_date - pd.Timedelta(days=5)) & (yf_div.index <= r.ex_date + pd.Timedelta(days=5))]
            others = d[(d.index != i) & ((d.ex_date - r.ex_date).abs() <= pd.Timedelta(days=5))]
            if len(near) and others.empty and fac.get(i, 1.0) == 1.0 and abs(float(near.sum()) - r.adj_amount) > max(0.05 * float(near.sum()), 0.02):
                f_ = r.amount / r.adj_amount if r.adj_amount else 1.0
                d.at[i, "adj_amount"] = float(near.sum())
                d.at[i, "amount"] = float(near.sum()) * f_
                d.at[i, "source"] = "yfinance (NSE text differed)"
    if len(yf_div):  # payouts Yahoo has that NSE's records lack (e.g. NTPC's extra FY23 interim)
        have = list(d.ex_date)
        extra = []
        for dt_, v_ in yf_div.items():
            if v_ > 0 and not any(abs((dt_ - h).days) <= 5 for h in have):
                f_ = float(adjustment_factors(ca, pd.Series([dt_])).iloc[0])
                prior = d[d.ex_date <= dt_]
                fvt = prior.fv_then.iloc[-1] if len(prior) else np.nan
                extra.append({"ex_date": dt_, "kind": "Dividend", "sub_kind": "Regular", "amount": float(v_) * f_,
                              "adj_amount": float(v_), "face_val": np.nan, "fv_then": fvt, "source": "yfinance",
                              "subject": "Not in NSE records; amount from Yahoo Finance"})
        if extra:
            d = pd.concat([d, pd.DataFrame(extra)], ignore_index=True).sort_values("ex_date")
    d["fy"] = d.ex_date.map(fiscal_year)
    d["fy_label"] = d.fy.map(fy_label)
    d["pct_of_fv"] = d.amount / d.fv_then * 100
    return d.reset_index(drop=True)


def fy_summary(div: pd.DataFrame) -> pd.DataFrame:
    """One row per fiscal year, including years with no dividend (gaps)."""
    if div.empty:
        return pd.DataFrame()
    first, last = int(div.fy.min()), current_fy()
    g = div.groupby("fy").agg(payouts=("amount", "size"), dps=("amount", "sum"),
                              dps_adj=("adj_amount", "sum"),
                              face_val=("fv_then", "last"),
                              types=("sub_kind", lambda s: ", ".join(dict.fromkeys(s))))
    g = g.reindex(range(first, last + 1))
    g["payouts"] = g.payouts.fillna(0).astype(int)
    g["dps"] = g.dps.fillna(0.0)
    g["dps_adj"] = g.dps_adj.fillna(0.0)
    g["types"] = g.types.fillna("-")
    g["face_val"] = g.face_val.ffill().bfill()
    g["pct_of_fv"] = g.dps / g.face_val * 100
    g["paid"] = g.payouts > 0
    g["yoy_pct"] = g.dps_adj.pct_change().replace([np.inf, -np.inf], np.nan) * 100
    g.loc[g.dps_adj.shift(1).fillna(0) == 0, "yoy_pct"] = np.nan
    g["status"] = np.where(g.index == last, "in progress", "complete")
    g.insert(0, "fy_label", [fy_label(i) for i in g.index])
    return g


def frequency_label(fs: pd.DataFrame) -> str:
    done = fs[(fs.status == "complete") & fs.paid]
    if done.empty:
        return "n/a"
    n = int(done.payouts.tail(3).median())
    return {1: "Annual", 2: "Semi-annual / Interim + Final", 3: "Three payouts a year",
            4: "Quarterly"}.get(n, f"{n} payouts a year")


def consistency(fs: pd.DataFrame) -> dict:
    done = fs[fs.status == "complete"]
    if done.empty:
        return dict(years=0, paid=0, streak=0, gaps=[], pct=np.nan, growth_years=0, cagr=np.nan)
    streak = 0
    for p in reversed(done.paid.tolist()):
        if not p:
            break
        streak += 1
    gaps = [r.fy_label for r in done.itertuples() if not r.paid and r.Index > done[done.paid].index.min()]
    growth = int((done.yoy_pct > 0).sum())
    paid_years = done[done.paid]
    cagr = np.nan
    if len(paid_years) >= 2 and paid_years.dps_adj.iloc[0] > 0:
        n = paid_years.index.max() - paid_years.index.min()
        cagr = ((paid_years.dps_adj.iloc[-1] / paid_years.dps_adj.iloc[0]) ** (1 / n) - 1) * 100 if n else np.nan
    return dict(years=len(done), paid=int(done.paid.sum()), streak=streak, gaps=gaps,
                pct=done.paid.mean() * 100, growth_years=growth, cagr=cagr)


def ttm_dividend(div: pd.DataFrame) -> float:
    """Trailing-12-month dividend per *current* share (split/bonus-adjusted)."""
    if div.empty:
        return 0.0
    cut = pd.Timestamp.today().normalize() - pd.Timedelta(days=365)
    return float(div[div.ex_date > cut].adj_amount.sum())


def yield_band(y: float) -> str:
    """Handwritten note: >8% high, 6-8% medium, <6% low."""
    if y is None or np.isnan(y):
        return "n/a"
    return "High" if y > 8 else "Medium" if y >= 6 else "Low"


BAND_LABEL = {"High": "🟢 High", "Medium": "🟡 Medium", "Low": "⚪ Low", "n/a": "n/a"}
FREQ_NAME = {1: "Annual", 2: "Semi-annual", 3: "3x a year", 4: "Quarterly"}


def period_start(label: str) -> pd.Timestamp | None:
    today = pd.Timestamp.today().normalize()
    return {"YTD": pd.Timestamp(today.year, 1, 1), "1Y": today - pd.DateOffset(years=1),
            "3Y": today - pd.DateOffset(years=3), "5Y": today - pd.DateOffset(years=5),
            "10Y": today - pd.DateOffset(years=10), "All": None}[label]


def splits_and_bonus(ca: pd.DataFrame, yf_spl: pd.Series) -> tuple[pd.DataFrame, pd.DataFrame, bool, list]:
    """(splits, bonuses, used_fallback, dates yfinance knows but NSE lacks).

    NSE is the primary source. yfinance reports splits and bonuses together as a
    'split ratio' with no label, so it is only used when NSE shows neither.
    """
    sp = ca[ca.kind == "Split"][["ex_date", "ratio_txt", "ratio_new", "ratio_old", "subject"]].reset_index(drop=True)
    bo = ca[ca.kind == "Bonus"][["ex_date", "ratio_txt", "ratio_new", "ratio_old", "subject"]].reset_index(drop=True)
    fallback = False
    if sp.empty and bo.empty and len(yf_spl):
        fallback = True
        sp = pd.DataFrame({"ex_date": yf_spl.index,
                           "ratio_txt": [f"{v:g}-for-1 (split or bonus, unclassified)" for v in yf_spl.values],
                           "ratio_new": yf_spl.values, "ratio_old": 1, "subject": "yfinance"})
    known = pd.concat([sp.ex_date, bo.ex_date]) if not fallback else pd.Series(dtype="datetime64[ns]")
    nse_from = ca.ex_date.min() if len(ca) else pd.Timestamp.max
    missing = [] if fallback else [d for d in yf_spl.index if d >= nse_from
                                   and not ((known - d).abs() <= pd.Timedelta(days=4)).any()]
    return sp, bo, fallback, missing


# --------------------------------------------------------------- screener
def index_universe(name: str) -> pd.DataFrame:
    fn = {"Nifty 50": "nifty50", "Nifty Next 50": "niftynext50", "Nifty 100": "nifty100",
          "Nifty 200": "nifty200", "Nifty 500": "nifty500"}[name]
    r = requests.get(f"https://nsearchives.nseindia.com/content/indices/ind_{fn}list.csv",
                     headers={"User-Agent": _UA}, timeout=20)
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text))
    return df.rename(columns={"Company Name": "company", "Industry": "industry", "Symbol": "symbol"})[
        ["symbol", "company", "industry"]]


def screen_symbol(symbol: str) -> dict:
    """Light-weight row for the screener (yfinance only, split-adjusted so the
    trailing-12-month yield matches today's price)."""
    d = yf_dividends(symbol)
    try:
        price = float(yf_ticker(symbol).fast_info["last_price"])
    except Exception:  # noqa: BLE001
        price = np.nan
    today = pd.Timestamp.today().normalize()
    ttm = float(d[d.index > today - pd.Timedelta(days=365)].sum()) if len(d) else 0.0
    per_fy = d.groupby(d.index.map(fiscal_year)).sum() if len(d) else pd.Series(dtype=float)
    cur = current_fy()
    last5 = [cur - i for i in range(1, 6)]
    paid5 = sum(1 for y in last5 if per_fy.get(y, 0) > 0)
    last_fy, prev_fy = per_fy.get(cur - 1, 0.0), per_fy.get(cur - 2, 0.0)
    yoy = (last_fy / prev_fy - 1) * 100 if prev_fy > 0 and last_fy > 0 else np.nan
    return dict(symbol=symbol, price=price, ttm_dps=ttm,
                yield_pct=(ttm / price * 100) if price and price == price else np.nan,
                last_fy_dps=last_fy, yoy_pct=yoy, paid_last5=paid5,
                last_ex=d.index.max() if len(d) else pd.NaT)


# ------------------------------------------------------- symbol list + overview
def all_symbols() -> pd.DataFrame:
    """Every NSE-listed equity (EQ series) with face value. Falls back to Nifty 500."""
    try:
        r = requests.get("https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv",
                         headers={"User-Agent": _UA}, timeout=30)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text))
        df.columns = [c.strip() for c in df.columns]
        df = df[df["SERIES"].str.strip() == "EQ"]
        out = df.rename(columns={"SYMBOL": "symbol", "NAME OF COMPANY": "company", "FACE VALUE": "face_value"})
        return out[["symbol", "company", "face_value"]].sort_values("symbol").reset_index(drop=True)
    except Exception:  # noqa: BLE001
        u = index_universe("Nifty 500")
        u["face_value"] = np.nan
        return u[["symbol", "company", "face_value"]].sort_values("symbol").reset_index(drop=True)


def _tags(r: dict) -> str:
    t = []
    if r["yield_pct"] == r["yield_pct"] and r["yield_pct"] > 8:
        t.append("🟢 High yield")
    if r["paid_last5"] == 5:
        t.append("🔁 Pays every year")
    if r["yoy_pct"] == r["yoy_pct"] and r["yoy_pct"] > 10 and r["cagr5"] == r["cagr5"] and r["cagr5"] > 0:
        t.append("📈 Growing")
    if r["yoy_pct"] == r["yoy_pct"] and r["yoy_pct"] < -20:
        t.append("⚠️ Cut")
    if r["paid_last5"] <= 2 and r["ttm_dps"] > 0:
        t.append("🆕 Irregular")
    return "  ".join(t)


def _rate_limited(msg: str) -> bool:
    low = msg.lower()
    return "too many requests" in low or "429" in low or "rate limit" in low or "rate-limit" in low


_bhav: dict | None = None


def bhavcopy() -> dict:
    """symbol -> {close, series, date} from NSE's latest full end-of-day file (one request, ~2,900 rows)."""
    global _bhav
    if _bhav is not None:
        return _bhav
    out: dict = {}
    for back in range(0, 10):
        x = date.today() - pd.Timedelta(days=back)
        if x.weekday() > 4:
            continue
        try:
            r = requests.get("https://nsearchives.nseindia.com/products/content/"
                             f"sec_bhavdata_full_{x:%d%m%Y}.csv", headers={"User-Agent": _UA}, timeout=30)
            if r.status_code != 200:
                continue
            df = pd.read_csv(io.StringIO(r.text))
            df.columns = [c.strip() for c in df.columns]
            df["CLOSE_PRICE"] = pd.to_numeric(df["CLOSE_PRICE"], errors="coerce")
            for sym, ser, close in zip(df["SYMBOL"].str.strip(), df["SERIES"].str.strip(), df["CLOSE_PRICE"]):
                if close == close and sym not in out:
                    out[sym] = {"close": float(close), "series": ser, "date": x}
            break
        except Exception:  # noqa: BLE001
            continue
    if out:  # don't cache an empty result: try again next time
        _bhav = out
    return out


_sector_map: dict | None = None


def sector_map() -> dict:
    """symbol -> NSE industry, from the Nifty 500 constituents file."""
    global _sector_map
    if _sector_map is None:
        try:
            r = requests.get("https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv",
                             headers={"User-Agent": _UA}, timeout=30)
            r.raise_for_status()
            df = pd.read_csv(io.StringIO(r.text))
            _sector_map = dict(zip(df["Symbol"].str.strip(), df["Industry"].str.strip()))
        except Exception:  # noqa: BLE001
            return {}
    return _sector_map


def nse_fundamentals(symbol: str) -> dict:
    """Book value/share and EPS from the latest annual result NSE holds (XBRL), adjusted for later splits/bonus.

    Returns {} when NSE has nothing usable. Figures are as of the filing (`fy`), so they lag Yahoo.
    """
    try:
        r = _nse().get("https://www.nseindia.com/api/corporates-financial-results",
                       params={"index": "equities", "symbol": symbol, "period": "Annual"}, timeout=20)
        rows = [x for x in r.json() if x.get("xbrl")]
        rows.sort(key=lambda x: (pd.to_datetime(x["toDate"], format="%d-%b-%Y", errors="coerce"),
                                 x.get("consolidated") == "Consolidated"), reverse=True)
        for x in rows[:2]:
            t = requests.get(x["xbrl"], headers={"User-Agent": _UA}, timeout=30).text

            def tag(name: str, *ctxs: str):
                for ctx in ctxs:
                    m = re.search(rf'<[\w-]+:{name}\s+contextRef="{ctx}"[^>]*>\s*(-?[\d.]+)\s*<', t)
                    if m:
                        return float(m.group(1))
                return None
            eq = tag("EquityAttributableToOwnersOfParent", "OneI") or tag("Equity", "OneI")
            if not eq:  # banks: capital + reserves and surplus
                cap_, res_ = tag("Capital", "OneI"), tag("ReservesAndSurplus", "OneI")
                eq = cap_ + res_ if cap_ and res_ else None
            cap = tag("PaidUpValueOfEquityShareCapital", "OneD", "FourD") or tag("EquityShareCapital", "OneI")
            fv = tag("FaceValueOfEquityShareCapital", "OneD", "FourD")
            eps = next((v_ for n_ in ("BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
                                      "BasicEarningsLossPerShareFromContinuingOperations",
                                      "BasicEarningsPerShareAfterExtraordinaryItems",
                                      "BasicEarningsPerShareBeforeExtraordinaryItems")
                        if (v_ := tag(n_, "FourD")) is not None), None)
            if not (eq and cap and fv):
                continue
            end = pd.to_datetime(x["toDate"], format="%d-%b-%Y")
            try:  # shares have changed since the filing: put per-share figures on today's basis
                ca = corporate_actions(symbol)
                f = float(adjustment_factors(ca, pd.Series([end + pd.Timedelta(days=1)])).iloc[0])
            except Exception:  # noqa: BLE001
                f = 1.0
            return {"bv": eq / (cap / fv) / f, "eps": eps / f if eps else None,
                    "fy": f"FY{str(end.year)[2:]}"}
    except Exception:  # noqa: BLE001
        pass
    return {}


def summary_symbol(symbol: str, face_value: float = np.nan, deep: bool = False) -> dict | None:
    """One overview row. yfinance only (dividends are split/bonus-adjusted, so they match today's price)."""
    t = yf_ticker(symbol)
    errs: list[str] = []
    try:
        d = yf_dividends(symbol)
    except Exception as e:  # noqa: BLE001  (yfinance raises odd internal errors for delisted tickers)
        d = pd.Series(dtype=float)
        errs.append(str(e))
    info = {}
    if not _yahoo_quote_blocked():
        try:
            info = t.info or {}
        except Exception as e:  # noqa: BLE001
            _note_yahoo_error(str(e))
            errs.append(str(e))
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    if not price and not _yahoo_quote_blocked():
        try:
            price = float(t.fast_info["last_price"])
        except Exception as e:  # noqa: BLE001
            _note_yahoo_error(str(e))
            price = None
            errs.append(str(e))
    if not price or price != price:  # Yahoo chart endpoint (less throttled than the quote page)
        try:
            h = t.history(period="5d")["Close"].dropna()
            price = float(h.iloc[-1]) if len(h) else None
        except Exception as e:  # noqa: BLE001
            price = None
            errs.append(str(e))
    price, price_src = reconcile_price_src(symbol, price)  # Upstox first; replaces a stale Yahoo quote
    if not price or price != price:
        if any(_rate_limited(m) for m in errs):
            raise RuntimeError("429 Yahoo Finance rate-limited the request")
        raise LookupError(
            "Not in NSE's latest end-of-day file and no Yahoo price: delisted, suspended, "
            "or no trades in the last session")
    today, cur = pd.Timestamp.today().normalize(), current_fy()
    per_fy = d.groupby(d.index.map(fiscal_year)).agg(["sum", "count"]) if len(d) else pd.DataFrame(columns=["sum", "count"])
    g = lambda y, c="sum": float(per_fy[c].get(y, 0.0))  # noqa: E731
    ttm = float(d[d.index > today - pd.Timedelta(days=365)].sum()) if len(d) else 0.0
    last, prev = g(cur - 1), g(cur - 2)
    yoy = (last / prev - 1) * 100 if last > 0 and prev > 0 else np.nan
    base = g(cur - 6)
    cagr5 = ((last / base) ** (1 / 5) - 1) * 100 if last > 0 and base > 0 else np.nan
    streak = 0
    while g(cur - 1 - streak) > 0:
        streak += 1
    try:
        spl = yf_splits(symbol)
    except Exception:  # noqa: BLE001
        spl = pd.Series(dtype=float)
    fv = face_value if face_value == face_value else np.nan
    sector, sector_src = info.get("sector") or "", "Yahoo"
    if not sector:
        sector, sector_src = sector_map().get(symbol, ""), "NSE index file"
        if not sector:
            sector_src = "unavailable"
    bv, pb, pe = info.get("bookValue"), info.get("priceToBook"), info.get("trailingPE")
    bv_src = pe_src = "Yahoo"
    if not bv or not pe:  # Yahoo has none (or throttled): use NSE's latest annual filing
        nf = nse_fundamentals(symbol)
        if not bv:
            bv = nf.get("bv")
            pb = float(price) / bv if bv and bv > 0 else None
            bv_src = f"NSE {nf['fy']} filing" if bv else "unavailable"
        if not pe:
            eps = nf.get("eps")
            pe = float(price) / eps if eps and eps > 0 else None
            pe_src = f"NSE {nf['fy']} filing" if pe else "unavailable"
    row = dict(
        symbol=symbol, sector=sector, price=float(price), price_src=price_src, face_value=fv,
        book_value=bv, pb=pb, pe=pe, sector_src=sector_src, bv_src=bv_src, pe_src=pe_src,
        ttm_dps=ttm, yield_pct=ttm / price * 100, last_fy_dps=last,
        pct_fv=(last / fv * 100) if fv == fv and fv else np.nan, yoy_pct=yoy, cagr5=cagr5,
        paid_last5=sum(1 for y in range(cur - 5, cur) if g(y) > 0), streak=streak,
        pattern=FREQ_NAME.get(int(g(cur - 1, "count")), "-") if last > 0 else "-",
        corp_events=len(spl), last_ex=d.index.max() if len(d) else pd.NaT,
    )
    row["band"] = yield_band(row["yield_pct"]) if ttm > 0 else "n/a"
    row["highlights"] = _tags(row)
    if deep:
        import analysis as A
        try:
            f = A.fundamentals(symbol, float(price))
            sdf = A.score_steps(f["latest"], "Financial" in f["sector"])
            lab, p, n = A.fundamental_call(sdf)
            row["fund_score"], row["fund_call"] = f"{p}/{n}", lab
        except Exception:  # noqa: BLE001
            row["fund_score"], row["fund_call"] = "", "n/a"
        try:
            row["tech_call"] = A.technicals(symbol)["rating"]["Overall"][0]
        except Exception:  # noqa: BLE001
            row["tech_call"] = "n/a"
    return row


def explain_failure(e: Exception) -> str:
    """Plain-English reason for a failed load."""
    if isinstance(e, LookupError):
        return str(e.args[0])
    msg = f"{type(e).__name__}: {e}"
    low = msg.lower()
    if _rate_limited(msg):
        return "Yahoo Finance rate-limited the request (temporary: use Retry)"
    if "timed out" in low or "timeout" in low or "connection" in low:
        return "Network timeout reaching Yahoo Finance (temporary: use Retry)"
    return msg[:160]
