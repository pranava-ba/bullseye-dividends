"""Streamlit-cached wrappers around data.py / analysis.py (one place for TTLs)."""
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import streamlit as st

import analysis as A
import data as D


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


@st.cache_data(ttl=3600, show_spinner=False)
def overview(symbols: tuple[str, ...], deep: bool) -> pd.DataFrame:
    fv = dict(zip(all_symbols().symbol, all_symbols().face_value))

    def one(sym):
        try:
            return D.summary_symbol(sym, fv.get(sym, float("nan")), deep)
        except Exception:  # noqa: BLE001
            return None

    with ThreadPoolExecutor(max_workers=8) as ex:
        rows = [r for r in ex.map(one, symbols) if r]
    return pd.DataFrame(rows)


def _safe_screen(sym: str):
    try:
        return D.screen_symbol(sym)
    except Exception:  # noqa: BLE001
        return None
