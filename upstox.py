"""Upstox read-only market data: last price and daily candles.

Token lookup (never committed to the repo):
  1. env var / Streamlit secret  UPSTOX_ACCESS_TOKEN
  2. ../data/token.json  (local development only)
Every function degrades to "no data" on any failure so callers can fall back to Yahoo / NSE.
"""
from __future__ import annotations

import gzip
import json
import os
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import requests

API = "https://api.upstox.com"
_INSTRUMENTS = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"

_keys: dict | None = None
_ltp: dict[str, tuple[float, float]] = {}     # symbol -> (price, fetched_at)
_dead = False                                   # set after a 401: stop hammering with a bad token
_state = {"ok": 0.0, "err": ""}                 # last successful call / last error, for the status badge
LTP_TTL = 300


def token() -> str | None:
    t = os.environ.get("UPSTOX_ACCESS_TOKEN")
    if t:
        return t.strip()
    f = Path(__file__).resolve().parent.parent / "data" / "token.json"
    try:
        return json.loads(f.read_text(encoding="utf-8")).get("access_token")
    except Exception:  # noqa: BLE001
        return None


def available() -> bool:
    return not _dead and token() is not None


def _get(path: str, **params):
    global _dead
    r = requests.get(API + path, params=params or None, timeout=25,
                     headers={"Authorization": f"Bearer {token()}", "Accept": "application/json"})
    if r.status_code == 401:
        _dead = True
        raise PermissionError("Upstox token rejected (expired?)")
    r.raise_for_status()
    return r.json()


def keymap() -> dict:
    """NSE trading symbol -> Upstox instrument key (public instrument master, no auth needed)."""
    global _keys
    if _keys is None:
        try:
            r = requests.get(_INSTRUMENTS, timeout=60)
            r.raise_for_status()
            ins = json.loads(gzip.decompress(r.content))
            _keys = {i["trading_symbol"]: i["instrument_key"] for i in ins if i.get("segment") == "NSE_EQ"}
        except Exception:  # noqa: BLE001
            return {}
    return _keys


def prefetch(symbols) -> None:
    """One request per 400 symbols fills the price cache for a whole universe."""
    if not available():
        return
    km, now = keymap(), time.time()
    todo = [s for s in dict.fromkeys(symbols) if s in km and now - _ltp.get(s, (0, 0))[1] > LTP_TTL]
    for i in range(0, len(todo), 400):
        chunk = todo[i:i + 400]
        try:
            data = _get("/v2/market-quote/ltp", instrument_key=",".join(km[s] for s in chunk)).get("data", {})
            _state["ok"], _state["err"] = time.time(), ""
        except Exception as e:  # noqa: BLE001
            _state["err"] = str(e)[:120]
            return
        by_key = {v.get("instrument_token"): v.get("last_price") for v in data.values()}
        for s in chunk:
            p = by_key.get(km[s])
            if p:
                _ltp[s] = (float(p), now)


def last_price(symbol: str) -> float | None:
    if not available():
        return None
    if time.time() - _ltp.get(symbol, (0, 0))[1] > LTP_TTL:
        prefetch([symbol])
    hit = _ltp.get(symbol)
    return hit[0] if hit and hit[0] > 0 else None


def candles(symbol: str, days: int = 730) -> pd.DataFrame | None:
    """Daily OHLCV, split/bonus-adjusted by Upstox (not dividend-adjusted, like TradingView's default)."""
    km = keymap()
    if not available() or symbol not in km:
        return None
    try:
        end = date.today()
        j = _get(f"/v2/historical-candle/{km[symbol]}/day/{end:%Y-%m-%d}/{end - timedelta(days=days):%Y-%m-%d}")
        rows = j.get("data", {}).get("candles", [])
        if not rows:
            return None
        df = pd.DataFrame(rows, columns=["Date", "Open", "High", "Low", "Close", "Volume", "OI"])
        df["Date"] = pd.to_datetime(df["Date"].str[:10])
        return df.set_index("Date").sort_index()[["Open", "High", "Low", "Close", "Volume"]]
    except Exception:  # noqa: BLE001
        return None


def status() -> tuple[str, str]:
    """(level, text) for the sidebar badge: level is 'ok' | 'warn'."""
    if token() is None:
        return "warn", "Upstox: no token set. Prices come from NSE/Yahoo."
    if _dead:
        return "warn", "Upstox: token rejected (expired?). Prices come from NSE/Yahoo."
    if _state["ok"]:
        return "ok", "Upstox: live prices and candles."
    if _state["err"]:
        return "warn", f"Upstox: unreachable ({_state['err']}). Prices come from NSE/Yahoo."
    try:  # nothing fetched yet this session: probe once with a liquid stock
        prefetch(["TCS"])
    except Exception:  # noqa: BLE001
        pass
    return ("ok", "Upstox: live prices and candles.") if _state["ok"] else (
        "warn", f"Upstox: unreachable ({_state['err'] or 'no response'}). Prices come from NSE/Yahoo.")
