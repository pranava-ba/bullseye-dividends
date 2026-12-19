"""Streamlit-cached wrappers around data.py / analysis.py (one place for TTLs)."""
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import streamlit as st

import analysis as A
import data as D


UNIVERSES = ["Nifty 50", "Nifty Next 50", "Nifty 100", "Nifty 200", "Nifty 500"]


def clean_symbol(raw: str) -> str:
    s = (raw or "").strip().upper().replace(".NS", "").replace("NSE:", "")
    return s


@st.cache_data(ttl=3600, show_spinner=False)
def corp_actions(symbol: str) -> pd.DataFrame:
    return D.corporate_actions(symbol)


@st.cache_data(ttl=3600, show_spinner=False)
def yf_dividends(symbol: str) -> pd.Series:
    return D.yf_dividends(symbol)


@st.cache_data(ttl=3600, show_spinner=False)
def yf_splits(symbol: str) -> pd.Series:
    return D.yf_splits(symbol)


@st.cache_data(ttl=300, show_spinner=False)
def quote(symbol: str) -> dict:
    return D.quote(symbol)


@st.cache_data(ttl=3600, show_spinner=False)
def fundamentals(symbol: str, price: float | None) -> dict:
    return A.fundamentals(symbol, price)


@st.cache_data(ttl=900, show_spinner=False)
def technicals(symbol: str) -> dict:
    return A.technicals(symbol)


@st.cache_data(ttl=86400, show_spinner=False)
def universe(name: str) -> pd.DataFrame:
    if name == "All universes":  # union of every index list (Nifty 500 already contains the rest)
        parts = [D.index_universe(n) for n in UNIVERSES]
        return pd.concat(parts).drop_duplicates("symbol").reset_index(drop=True)
    return D.index_universe(name)


@st.cache_data(ttl=3600, show_spinner=False)
def screen(symbols: tuple[str, ...]) -> pd.DataFrame:
    rows = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for r in ex.map(_safe_screen, symbols):
            if r:
                rows.append(r)
    return pd.DataFrame(rows)


@st.cache_data(ttl=86400, show_spinner=False)
def all_symbols() -> pd.DataFrame:
    return D.all_symbols()


SCHEMA = 4  # bump when overview rows gain/lose columns: pass it as an argument: it is part of the cache key, so stale tables are never reused


@st.cache_data(ttl=3600, show_spinner=False)
def overview(symbols: tuple[str, ...], deep: bool, schema: int = SCHEMA) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(rows that loaded, failures with a reason for each)."""
    import time
    import upstox
    upstox.prefetch(symbols)  # one bulk request fills every price; also the tie-breaker when sources disagree
    fv = dict(zip(all_symbols().symbol, all_symbols().face_value))

    def one(sym):
        err = None
        for attempt in range(3):  # retries with growing back-off ride out Yahoo throttling
            try:
                return D.summary_symbol(sym, fv.get(sym, float("nan")), deep), None
            except LookupError as e:  # genuinely no price: retrying won't help
                err = e
                break
            except Exception as e:  # noqa: BLE001
                err = e
                time.sleep(2.0 * (attempt + 1))
        return None, D.explain_failure(err)

    rows, fails = [], []
    with ThreadPoolExecutor(max_workers=5) as ex:
        for sym, (row, why) in zip(symbols, ex.map(one, symbols)):
            if row:
                rows.append(row)
            else:
                fails.append({"symbol": sym, "reason": why})
    return pd.DataFrame(rows), pd.DataFrame(fails, columns=["symbol", "reason"])


def _safe_screen(sym: str):
    try:
        return D.screen_symbol(sym)
    except Exception:  # noqa: BLE001
        return None
