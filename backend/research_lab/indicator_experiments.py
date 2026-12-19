"""
Quant Hydra — backend/research_lab/indicator_experiments.py
============================================================
Confirmed, non-repainting Indicator Signal Engine, Vectorized Parameter Calibrator,
Real-Time SQLite Paper-Trade Observer, and Ranked Indicator Leaderboard.

Supported Indicators:
  1. LuxAlgo Trendlines with Breaks (ATR, Stdev, Linreg; backpaint=False)
  2. SuperTrend (ATR period + multiplier)
  3. EMA 9/21 Trend Crossover
  4. RSI Divergence & Overbought/Oversold Reversal
  5. MACD Signal Crossover + Histogram Flip
  6. VWAP Reclaim / Rejection
  7. Bollinger Band Squeeze Breakout
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from backend.indicators import (
    _clean_float,
    _normalize_ohlcv_df,
    _true_range,
    _wilder_rma,
    calc_bollinger_bands,
    calc_ema,
    calc_keltner_channels,
    calc_lux_trendlines,
    calc_macd,
    calc_rsi,
    calc_supertrend,
    calc_vwap,
)
from core.storage import _SQLITE_DB, _ensure_quant_tables_sync

DEFAULT_SL_ATR_MULT = 1.5
DEFAULT_TP_ATR_MULT = 2.0
DEFAULT_TIMEOUT_BARS = 24

_VALID_PAPER_TABLES: Dict[str, Tuple[str, str]] = {
    "indicator_paper_trades": ("indicator_id", "indicator_name"),
    "strategy_paper_trades": ("strategy_id", "strategy_name"),
}

_CALIBRATION_CACHE_LOCK = threading.Lock()
_CALIBRATION_CACHE: Dict[Tuple[str, str, int], Dict[str, Any]] = {}

INDICATOR_EXPERIMENT_CATALOG: List[Dict[str, str]] = [
    {"id": "lux_trendlines", "name": "LuxAlgo Trendlines with Breaks", "category": "Structure"},
    {"id": "supertrend", "name": "SuperTrend", "category": "Trend"},
    {"id": "ema_cross", "name": "EMA 9/21 Trend Crossover", "category": "Trend"},
    {"id": "rsi_reversal", "name": "RSI Divergence & OB/OS Reversal", "category": "Momentum"},
    {"id": "macd_flip", "name": "MACD Signal Cross + Hist Flip", "category": "Momentum"},
    {"id": "vwap_reclaim", "name": "VWAP Reclaim / Rejection", "category": "Volume"},
    {"id": "bb_squeeze", "name": "Bollinger Band Squeeze Breakout", "category": "Volatility"},
]


def _finite_float(val: Any, default: float = 0.0) -> float:
    f = _clean_float(val)
    return float(f) if f is not None else float(default)


def compute_trust_badge(
    *,
    live_trades: int,
    live_win_rate: float,
    avg_r: float,
    historical_trades: int,
    historical_win_rate: float,
) -> str:
    """Assign High Trust / Testing / Low Trust from live & baseline outcomes."""
    if live_trades >= 5:
        if live_win_rate >= 55.0 and avg_r > 0.0:
            return "High Trust"
        if live_win_rate < 42.0 or avg_r < -0.15:
            return "Low Trust"
        return "Testing"
    if live_trades >= 2 and (live_win_rate < 30.0 or avg_r < -0.35):
        return "Low Trust"
    if live_trades >= 3 and live_win_rate >= 66.0 and avg_r > 0.25:
        return "High Trust"
    if historical_trades >= 8 and historical_win_rate < 38.0:
        return "Low Trust"
    return "Testing"


def compute_vote_weight(
    *,
    live_trades: int,
    live_win_rate: float,
    historical_win_rate: float,
    historical_pf: float = 1.0,
) -> float:
    """Compute bounded win-rate-driven weight in [0.40, 2.25] for consensus voting."""
    if live_trades >= 3:
        eff_wr = 0.70 * live_win_rate + 0.30 * historical_win_rate
    elif live_trades > 0:
        blend = min(0.5, live_trades * 0.15)
        eff_wr = blend * live_win_rate + (1.0 - blend) * historical_win_rate
    else:
        eff_wr = historical_win_rate
    pf_bonus = min(0.35, max(0.0, (historical_pf - 1.0) * 0.15))
    raw_w = max(0.40, min(2.25, (eff_wr / 50.0) + pf_bonus))
    return round(raw_w, 3)


def simulate_signals_forward(
    *,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atrs: np.ndarray,
    signals: np.ndarray,
    sl_mult: float = DEFAULT_SL_ATR_MULT,
    tp_mult: float = DEFAULT_TP_ATR_MULT,
    timeout_bars: int = DEFAULT_TIMEOUT_BARS,
    custom_sl: Optional[np.ndarray] = None,
    custom_tp: Optional[np.ndarray] = None,
) -> Dict[str, Any]:
    """
    Fast NumPy forward-simulation over closed historical bars (no look-ahead).
    Evaluates up to `n - 2` entry bars so every trade settles against realized subsequent bars.
    """
    n = len(closes)
    if n < 10 or len(signals) != n:
        return {
            "historical_win_rate": 0.0,
            "historical_profit_factor": 0.0,
            "avg_r": 0.0,
            "historical_trades": 0,
            "historical_wins": 0,
            "historical_losses": 0,
        }

    wins = 0
    losses = 0
    r_values: List[float] = []
    pos_r = 0.0
    neg_r = 0.0
    next_allowed_bar = 0

    for i in range(n - 1):
        if i < next_allowed_bar:
            continue
        sig = int(signals[i])
        if sig == 0:
            continue
        entry = float(closes[i])
        atr_v = float(atrs[i]) if math.isfinite(atrs[i]) and atrs[i] > 0.0 else max(entry * 0.005, 1e-6)
        if entry <= 0.0:
            continue

        if custom_sl is not None and math.isfinite(custom_sl[i]) and custom_sl[i] > 0.0:
            sl_px = float(custom_sl[i])
        else:
            sl_px = entry - sl_mult * atr_v if sig > 0 else entry + sl_mult * atr_v

        if custom_tp is not None and math.isfinite(custom_tp[i]) and custom_tp[i] > 0.0:
            tp_px = float(custom_tp[i])
        else:
            tp_px = entry + tp_mult * atr_v if sig > 0 else entry - tp_mult * atr_v

        risk = abs(entry - sl_px)
        if risk <= 1e-9:
            risk = sl_mult * atr_v
            sl_px = entry - risk if sig > 0 else entry + risk

        end_j = min(n - 1, i + timeout_bars)
        exit_r: Optional[float] = None
        exit_bar = end_j

        for j in range(i + 1, end_j + 1):
            hi = float(highs[j])
            lo = float(lows[j])
            if sig > 0:
                if lo <= sl_px:
                    exit_r = -1.0
                    exit_bar = j
                    break
                if hi >= tp_px:
                    exit_r = abs(tp_px - entry) / risk
                    exit_bar = j
                    break
            else:
                if hi >= sl_px:
                    exit_r = -1.0
                    exit_bar = j
                    break
                if lo <= tp_px:
                    exit_r = abs(entry - tp_px) / risk
                    exit_bar = j
                    break

        if exit_r is None:
            # Timeout settled only once full window elapsed
            if (i + timeout_bars) >= n:
                break
            close_end = float(closes[end_j])
            exit_r = ((close_end - entry) / risk) if sig > 0 else ((entry - close_end) / risk)
            exit_bar = end_j

        r_values.append(float(exit_r))
        if exit_r > 0.0:
            wins += 1
            pos_r += float(exit_r)
        elif exit_r < 0.0:
            losses += 1
            neg_r += abs(float(exit_r))
        next_allowed_bar = exit_bar + 1

    total = len(r_values)
    if total == 0:
        return {
            "historical_win_rate": 0.0,
            "historical_profit_factor": 0.0,
            "avg_r": 0.0,
            "historical_trades": 0,
            "historical_wins": 0,
            "historical_losses": 0,
        }

    wr = round((wins / total) * 100.0, 2)
    pf = round(pos_r / neg_r, 2) if neg_r > 1e-9 else round(min(9.99, pos_r if pos_r > 0 else 1.0), 2)
    avg_r = round(float(np.mean(r_values)), 3)
    return {
        "historical_win_rate": wr,
        "historical_profit_factor": pf,
        "avg_r": avg_r,
        "historical_trades": int(total),
        "historical_wins": int(wins),
        "historical_losses": int(losses),
    }


# ---------------------------------------------------------------------------
# Confirmed Non-Repainting Bar-Close Signal Detectors
# ---------------------------------------------------------------------------

def _arr_from_list(vals: Sequence[Optional[float]], n: int, fill: float = float("nan")) -> np.ndarray:
    out = np.full(n, fill, dtype=float)
    lim = min(n, len(vals))
    for i in range(lim):
        v = _clean_float(vals[i])
        if v is not None:
            out[i] = v
    return out


def _detect_lux_trendlines(
    work: pd.DataFrame, params: Dict[str, Any]
) -> Tuple[np.ndarray, int, str]:
    n = len(work)
    length = int(params.get("length", 14))
    slope_mult = float(params.get("slope_mult", 1.0))
    calc_method = str(params.get("calc_method", "ATR"))
    res = calc_lux_trendlines(work, length=length, slope_mult=slope_mult, calc_method=calc_method, backpaint=False)
    ts_arr = work["timestamp"].to_numpy(dtype=np.int64)
    ts_to_idx = {int(ts_arr[i]): i for i in range(n)}
    sigs = np.zeros(n, dtype=int)
    for brk in res.get("breaks") or []:
        idx = ts_to_idx.get(int(brk.get("time") or 0))
        if idx is not None:
            sigs[idx] = 1 if str(brk.get("side", "")).upper() == "BULL_BREAK" else -1

    lat = res.get("latest") or {}
    close_now = float(work["close"].iloc[-1]) if n > 0 else 0.0
    upper = _clean_float(lat.get("upper"))
    lower = _clean_float(lat.get("lower"))
    last_side = str(lat.get("last_break_side") or "")
    conviction = 0
    if sigs[-1] != 0:
        conviction = 90 if sigs[-1] > 0 else -90
    elif last_side == "BULL_BREAK" or (upper is not None and close_now > upper):
        conviction = 52
    elif last_side == "BEAR_BREAK" or (lower is not None and close_now < lower):
        conviction = -52
    detail = f"{calc_method} L={length} m={slope_mult} · {last_side or 'Inside TL'}"
    return sigs, conviction, detail


def _detect_supertrend(
    work: pd.DataFrame, params: Dict[str, Any]
) -> Tuple[np.ndarray, int, str]:
    n = len(work)
    atr_len = int(params.get("atr_length", 10))
    mult = float(params.get("multiplier", 3.0))
    res = calc_supertrend(work, atr_length=atr_len, multiplier=mult)
    dirs = np.array(res.get("direction") or [0] * n, dtype=int)
    sigs = np.zeros(n, dtype=int)
    for i in range(1, n):
        if dirs[i] == 1 and dirs[i - 1] == -1:
            sigs[i] = 1
        elif dirs[i] == -1 and dirs[i - 1] == 1:
            sigs[i] = -1
    cur_dir = int(dirs[-1]) if n > 0 else 0
    conviction = (92 if sigs[-1] > 0 else 58) if cur_dir > 0 else ((-92 if sigs[-1] < 0 else -58) if cur_dir < 0 else 0)
    st_val = _clean_float((res.get("line") or [None])[-1]) if n > 0 else None
    detail = f"ATR({atr_len}) x{mult} · {'Bull' if cur_dir > 0 else 'Bear' if cur_dir < 0 else 'Flat'}" + (f" @ {st_val:.2f}" if st_val else "")
    return sigs, conviction, detail


def _detect_ema_cross(
    work: pd.DataFrame, params: Dict[str, Any]
) -> Tuple[np.ndarray, int, str]:
    n = len(work)
    fast_len = int(params.get("fast", 9))
    slow_len = int(params.get("slow", 21))
    fast_arr = _arr_from_list(calc_ema(work, fast_len)["values"], n)
    slow_arr = _arr_from_list(calc_ema(work, slow_len)["values"], n)
    sigs = np.zeros(n, dtype=int)
    for i in range(1, n):
        if not (math.isfinite(fast_arr[i]) and math.isfinite(slow_arr[i]) and math.isfinite(fast_arr[i - 1]) and math.isfinite(slow_arr[i - 1])):
            continue
        if fast_arr[i - 1] <= slow_arr[i - 1] and fast_arr[i] > slow_arr[i]:
            sigs[i] = 1
        elif fast_arr[i - 1] >= slow_arr[i - 1] and fast_arr[i] < slow_arr[i]:
            sigs[i] = -1

    close_now = float(work["close"].iloc[-1]) if n > 0 else 0.0
    spread_pct = ((fast_arr[-1] - slow_arr[-1]) / close_now * 100.0) if (n > 0 and close_now > 0 and math.isfinite(fast_arr[-1]) and math.isfinite(slow_arr[-1])) else 0.0
    if n > 0 and sigs[-1] != 0:
        conviction = 88 if sigs[-1] > 0 else -88
    else:
        conviction = int(max(-65, min(65, round(spread_pct * 85.0))))
    detail = f"EMA {fast_len}/{slow_len} spread {spread_pct:+.2f}%"
    return sigs, conviction, detail


def _detect_rsi_reversal(
    work: pd.DataFrame, params: Dict[str, Any]
) -> Tuple[np.ndarray, int, str]:
    n = len(work)
    length = int(params.get("length", 14))
    os_lvl = float(params.get("oversold", 30.0))
    ob_lvl = float(params.get("overbought", 70.0))
    rsi_arr = _arr_from_list(calc_rsi(work, length=length, ma_length=length)["rsi"], n, fill=50.0)
    lows = work["low"].to_numpy(dtype=float)
    highs = work["high"].to_numpy(dtype=float)
    closes = work["close"].to_numpy(dtype=float)
    opens = work["open"].to_numpy(dtype=float)
    sigs = np.zeros(n, dtype=int)

    last_pl_idx = -1
    last_pl_px = float("inf")
    last_pl_rsi = 50.0
    last_ph_idx = -1
    last_ph_px = float("-inf")
    last_ph_rsi = 50.0
    swing = 3

    for i in range(1, n):
        # Causal confirmed pivot check at pivot p = i - swing
        if i >= 2 * swing:
            p = i - swing
            win_lo = lows[p - swing : i + 1]
            if lows[p] <= float(np.min(win_lo)):
                if last_pl_idx >= 0 and (p - last_pl_idx) <= 45:
                    if lows[p] < last_pl_px and rsi_arr[p] > last_pl_rsi + 2.0 and rsi_arr[i] < 48.0 and closes[i] > opens[i]:
                        sigs[i] = 1
                last_pl_idx, last_pl_px, last_pl_rsi = p, float(lows[p]), float(rsi_arr[p])

            win_hi = highs[p - swing : i + 1]
            if highs[p] >= float(np.max(win_hi)):
                if last_ph_idx >= 0 and (p - last_ph_idx) <= 45:
                    if highs[p] > last_ph_px and rsi_arr[p] < last_ph_rsi - 2.0 and rsi_arr[i] > 52.0 and closes[i] < opens[i]:
                        sigs[i] = -1
                last_ph_idx, last_ph_px, last_ph_rsi = p, float(highs[p]), float(rsi_arr[p])

        if sigs[i] == 0:
            if rsi_arr[i - 1] <= os_lvl and rsi_arr[i] > os_lvl:
                sigs[i] = 1
            elif rsi_arr[i - 1] >= ob_lvl and rsi_arr[i] < ob_lvl:
                sigs[i] = -1

    cur_rsi = float(rsi_arr[-1]) if n > 0 else 50.0
    if n > 0 and sigs[-1] != 0:
        conviction = 86 if sigs[-1] > 0 else -86
    elif cur_rsi <= os_lvl:
        conviction = 45
    elif cur_rsi >= ob_lvl:
        conviction = -45
    else:
        conviction = int(max(-40, min(40, round((cur_rsi - 50.0) * 1.4))))
    detail = f"RSI({length})={cur_rsi:.1f} [{os_lvl:.0f}/{ob_lvl:.0f}]"
    return sigs, conviction, detail


def _detect_macd_flip(
    work: pd.DataFrame, params: Dict[str, Any]
) -> Tuple[np.ndarray, int, str]:
    n = len(work)
    fast = int(params.get("fast", 12))
    slow = int(params.get("slow", 26))
    sig_len = int(params.get("signal", 9))
    res = calc_macd(work, fast=fast, slow=slow, signal=sig_len)
    hist = _arr_from_list(res["hist"], n, fill=0.0)
    sigs = np.zeros(n, dtype=int)
    for i in range(1, n):
        if hist[i - 1] <= 0.0 and hist[i] > 0.0:
            sigs[i] = 1
        elif hist[i - 1] >= 0.0 and hist[i] < 0.0:
            sigs[i] = -1

    cur_hist = float(hist[-1]) if n > 0 else 0.0
    prev_hist = float(hist[-2]) if n > 1 else 0.0
    if n > 0 and sigs[-1] != 0:
        conviction = 84 if sigs[-1] > 0 else -84
    elif cur_hist > 0.0:
        conviction = 52 if cur_hist >= prev_hist else 30
    elif cur_hist < 0.0:
        conviction = -52 if cur_hist <= prev_hist else -30
    else:
        conviction = 0
    detail = f"MACD({fast},{slow},{sig_len}) hist {cur_hist:+.4f}"
    return sigs, conviction, detail


def _detect_vwap_reclaim(
    work: pd.DataFrame, params: Dict[str, Any]
) -> Tuple[np.ndarray, int, str]:
    n = len(work)
    body_atr_min = float(params.get("body_atr_min", 0.0))
    vwap_res = calc_vwap(work, show_bands=False)
    vwap = _arr_from_list(vwap_res["vwap"], n)
    opens = work["open"].to_numpy(dtype=float)
    highs = work["high"].to_numpy(dtype=float)
    lows = work["low"].to_numpy(dtype=float)
    closes = work["close"].to_numpy(dtype=float)
    tr = _true_range(work["high"], work["low"], work["close"])
    atr = _wilder_rma(tr, 14).fillna(0.0).to_numpy(dtype=float)
    sigs = np.zeros(n, dtype=int)

    for i in range(1, n):
        if not (math.isfinite(vwap[i]) and math.isfinite(vwap[i - 1])):
            continue
        min_body = body_atr_min * atr[i]
        body = abs(closes[i] - opens[i])
        if closes[i - 1] <= vwap[i - 1] and closes[i] > vwap[i] and closes[i] > opens[i] and body >= min_body:
            sigs[i] = 1
        elif closes[i - 1] >= vwap[i - 1] and closes[i] < vwap[i] and closes[i] < opens[i] and body >= min_body:
            sigs[i] = -1

    close_now = float(closes[-1]) if n > 0 else 0.0
    vwap_now = float(vwap[-1]) if n > 0 and math.isfinite(vwap[-1]) else close_now
    diff_pct = ((close_now - vwap_now) / vwap_now * 100.0) if vwap_now > 0 else 0.0
    if n > 0 and sigs[-1] != 0:
        conviction = 86 if sigs[-1] > 0 else -86
    else:
        conviction = int(max(-60, min(60, round(diff_pct * 55.0))))
    detail = f"Session VWAP {diff_pct:+.2f}% (body>={body_atr_min:.2f} ATR)"
    return sigs, conviction, detail


def _detect_bb_squeeze(
    work: pd.DataFrame, params: Dict[str, Any]
) -> Tuple[np.ndarray, int, str]:
    n = len(work)
    length = int(params.get("length", 20))
    std_dev = float(params.get("std_dev", 2.0))
    kc_mult = float(params.get("kc_mult", 1.5))
    bb = calc_bollinger_bands(work, length=length, std_dev=std_dev)
    kc = calc_keltner_channels(work, length=length, atr_mult=kc_mult)

    bb_u = _arr_from_list(bb["upper"], n)
    bb_l = _arr_from_list(bb["lower"], n)
    bb_m = _arr_from_list(bb["middle"], n)
    kc_u = _arr_from_list(kc["upper"], n)
    kc_l = _arr_from_list(kc["lower"], n)
    closes = work["close"].to_numpy(dtype=float)

    sqz_on = np.zeros(n, dtype=bool)
    for i in range(n):
        if math.isfinite(bb_u[i]) and math.isfinite(kc_u[i]) and math.isfinite(bb_l[i]) and math.isfinite(kc_l[i]):
            sqz_on[i] = bool(bb_u[i] <= kc_u[i] and bb_l[i] >= kc_l[i])

    sigs = np.zeros(n, dtype=int)
    for i in range(3, n):
        recent_sqz = bool(np.any(sqz_on[i - 3 : i + 1]))
        if not recent_sqz or not (math.isfinite(bb_u[i]) and math.isfinite(bb_l[i])):
            continue
        if closes[i] > bb_u[i] and closes[i - 1] <= bb_u[i - 1]:
            sigs[i] = 1
        elif closes[i] < bb_l[i] and closes[i - 1] >= bb_l[i - 1]:
            sigs[i] = -1

    in_sqz_now = bool(sqz_on[-1]) if n > 0 else False
    if n > 0 and sigs[-1] != 0:
        conviction = 90 if sigs[-1] > 0 else -90
    elif n > 0 and math.isfinite(bb_m[-1]) and math.isfinite(bb_u[-1]) and (bb_u[-1] - bb_m[-1]) > 0:
        pos = (closes[-1] - bb_m[-1]) / (bb_u[-1] - bb_m[-1])
        conviction = int(max(-55, min(55, round(pos * 40.0))))
    else:
        conviction = 0
    detail = f"BB({length},{std_dev}) {'SQUEEZE ON' if in_sqz_now else 'Released'}"
    return sigs, conviction, detail


_INDICATOR_SPECS: List[Dict[str, Any]] = [
    {
        "id": "lux_trendlines",
        "name": "LuxAlgo Trendlines with Breaks",
        "detector": _detect_lux_trendlines,
        "grid": [
            {"length": 14, "slope_mult": 1.0, "calc_method": "ATR"},
            {"length": 10, "slope_mult": 0.8, "calc_method": "ATR"},
            {"length": 20, "slope_mult": 1.2, "calc_method": "ATR"},
            {"length": 14, "slope_mult": 1.0, "calc_method": "Stdev"},
            {"length": 14, "slope_mult": 1.0, "calc_method": "Linreg"},
        ],
    },
    {
        "id": "supertrend",
        "name": "SuperTrend",
        "detector": _detect_supertrend,
        "grid": [
            {"atr_length": 10, "multiplier": 3.0},
            {"atr_length": 7, "multiplier": 2.0},
            {"atr_length": 14, "multiplier": 2.5},
            {"atr_length": 14, "multiplier": 3.0},
        ],
    },
    {
        "id": "ema_cross",
        "name": "EMA 9/21 Trend Crossover",
        "detector": _detect_ema_cross,
        "grid": [
            {"fast": 9, "slow": 21},
            {"fast": 8, "slow": 21},
            {"fast": 12, "slow": 26},
        ],
    },
    {
        "id": "rsi_reversal",
        "name": "RSI Divergence & OB/OS Reversal",
        "detector": _detect_rsi_reversal,
        "grid": [
            {"length": 14, "oversold": 30, "overbought": 70},
            {"length": 14, "oversold": 35, "overbought": 65},
            {"length": 10, "oversold": 30, "overbought": 70},
        ],
    },
    {
        "id": "macd_flip",
        "name": "MACD Signal Cross + Hist Flip",
        "detector": _detect_macd_flip,
        "grid": [
            {"fast": 12, "slow": 26, "signal": 9},
            {"fast": 8, "slow": 21, "signal": 5},
        ],
    },
    {
        "id": "vwap_reclaim",
        "name": "VWAP Reclaim / Rejection",
        "detector": _detect_vwap_reclaim,
        "grid": [
            {"body_atr_min": 0.0},
            {"body_atr_min": 0.15},
        ],
    },
    {
        "id": "bb_squeeze",
        "name": "Bollinger Band Squeeze Breakout",
        "detector": _detect_bb_squeeze,
        "grid": [
            {"length": 20, "std_dev": 2.0, "kc_mult": 1.5},
            {"length": 20, "std_dev": 1.8, "kc_mult": 1.5},
            {"length": 15, "std_dev": 2.0, "kc_mult": 1.5},
        ],
    },
]


# ---------------------------------------------------------------------------
# Shared SQLite Paper-Trade Observer Lifecycle
# ---------------------------------------------------------------------------

def _open_paper_trade_sync(
    db_file: Path,
    table: str,
    *,
    symbol: str,
    resolution: str,
    entity_id: str,
    entity_name: str,
    side: str,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    atr_at_entry: float,
    entry_ts: int,
    detail: str = "",
    extra_col_name: Optional[str] = None,
    extra_col_val: Any = None,
) -> None:
    id_col, name_col = _VALID_PAPER_TABLES[table]
    col_name = extra_col_name or ("params_json" if table == "indicator_paper_trades" else "conviction")
    col_val = extra_col_val if extra_col_val is not None else ("{}" if table == "indicator_paper_trades" else 0)
    now_s = int(time.time())
    with sqlite3.connect(db_file) as conn:
        conn.execute(
            f"""
            INSERT OR IGNORE INTO {table} (
                symbol, resolution, {id_col}, {name_col}, side,
                entry_price, stop_loss, take_profit, atr_at_entry, entry_ts,
                status, outcome, r_multiple, bars_held, {col_name}, detail,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', 'OPEN', 0.0, 0, ?, ?, ?, ?)
            """,
            (
                symbol,
                resolution,
                entity_id,
                entity_name,
                side,
                float(entry_price),
                float(stop_loss),
                float(take_profit),
                float(atr_at_entry),
                int(entry_ts),
                col_val,
                detail,
                now_s,
                now_s,
            ),
        )
        conn.commit()


def evaluate_open_trades_on_bars(
    db_file: Path,
    table: str,
    symbol: str,
    resolution: str,
    work: pd.DataFrame,
    timeout_bars: int = DEFAULT_TIMEOUT_BARS,
) -> None:
    """Resolve OPEN paper trades against realized closed candles & 24-bar timeout."""
    if work.empty:
        return
    id_col, _ = _VALID_PAPER_TABLES[table]
    ts_arr = work["timestamp"].to_numpy(dtype=np.int64)
    hi_arr = work["high"].to_numpy(dtype=float)
    lo_arr = work["low"].to_numpy(dtype=float)
    cl_arr = work["close"].to_numpy(dtype=float)
    now_s = int(time.time())

    with sqlite3.connect(db_file) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            f"""
            SELECT id, {id_col} AS eid, side, entry_price, stop_loss, take_profit, entry_ts
            FROM {table}
            WHERE symbol = ? AND resolution = ? AND status = 'OPEN'
            """,
            (symbol, resolution),
        ).fetchall()

        for row in rows:
            entry_ts = int(row["entry_ts"])
            sub_indices = np.where(ts_arr > entry_ts)[0]
            if len(sub_indices) == 0:
                continue

            side = str(row["side"]).upper()
            entry = float(row["entry_price"])
            sl = float(row["stop_loss"])
            tp = float(row["take_profit"])
            risk = max(abs(entry - sl), 1e-9)

            bars_held = 0
            exit_px: Optional[float] = None
            exit_ts: Optional[int] = None
            exit_reason = ""
            exit_r = 0.0

            for idx in sub_indices:
                bars_held += 1
                hi = float(hi_arr[idx])
                lo = float(lo_arr[idx])
                bar_ts = int(ts_arr[idx])
                if side == "LONG":
                    if lo <= sl:
                        exit_px, exit_ts, exit_reason, exit_r = sl, bar_ts, "SL_HIT", -1.0
                        break
                    if hi >= tp:
                        exit_px, exit_ts, exit_reason, exit_r = tp, bar_ts, "TP_HIT", (tp - entry) / risk
                        break
                else:
                    if hi >= sl:
                        exit_px, exit_ts, exit_reason, exit_r = sl, bar_ts, "SL_HIT", -1.0
                        break
                    if lo <= tp:
                        exit_px, exit_ts, exit_reason, exit_r = tp, bar_ts, "TP_HIT", (entry - tp) / risk
                        break
                if bars_held >= timeout_bars:
                    exit_px = float(cl_arr[idx])
                    exit_ts = bar_ts
                    exit_reason = "TIMEOUT_24B"
                    exit_r = ((exit_px - entry) / risk) if side == "LONG" else ((entry - exit_px) / risk)
                    break

            if exit_px is not None and exit_ts is not None:
                outcome = "WIN" if exit_r > 0 else ("LOSS" if exit_r < 0 else "FLAT")
                conn.execute(
                    f"""
                    UPDATE {table}
                    SET status = 'CLOSED', outcome = ?, exit_ts = ?, exit_price = ?,
                        exit_reason = ?, r_multiple = ?, bars_held = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (outcome, int(exit_ts), float(exit_px), exit_reason, round(float(exit_r), 3), bars_held, now_s, int(row["id"])),
                )
            else:
                conn.execute(
                    f"UPDATE {table} SET bars_held = ?, updated_at = ? WHERE id = ?",
                    (bars_held, now_s, int(row["id"])),
                )
        conn.commit()


def process_live_tick_for_experiments(
    symbol: str,
    tick_price: float,
    tick_ts: Optional[int] = None,
    db_path: Optional[Path] = None,
) -> int:
    """Evaluate all OPEN indicator & strategy paper experiment trades against a real-time tick."""
    px = float(tick_price)
    if not math.isfinite(px) or px <= 0.0:
        return 0
    db_file = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(db_file)
    sym = str(symbol).upper()
    now_s = int(tick_ts or time.time())
    closed_count = 0

    with sqlite3.connect(db_file) as conn:
        conn.row_factory = sqlite3.Row
        for table in _VALID_PAPER_TABLES:
            rows = conn.execute(
                f"""
                SELECT id, side, entry_price, stop_loss, take_profit, entry_ts
                FROM {table}
                WHERE symbol = ? AND status = 'OPEN' AND entry_ts <= ?
                """,
                (sym, now_s),
            ).fetchall()
            for r in rows:
                side = str(r["side"]).upper()
                entry = float(r["entry_price"])
                sl = float(r["stop_loss"])
                tp = float(r["take_profit"])
                risk = max(abs(entry - sl), 1e-9)

                hit_reason = ""
                exit_px = px
                exit_r = 0.0
                if side == "LONG":
                    if px <= sl:
                        hit_reason, exit_px, exit_r = "SL_HIT", sl, -1.0
                    elif px >= tp:
                        hit_reason, exit_px, exit_r = "TP_HIT", tp, (tp - entry) / risk
                else:
                    if px >= sl:
                        hit_reason, exit_px, exit_r = "SL_HIT", sl, -1.0
                    elif px <= tp:
                        hit_reason, exit_px, exit_r = "TP_HIT", tp, (entry - tp) / risk

                if hit_reason:
                    outcome = "WIN" if exit_r > 0 else "LOSS"
                    conn.execute(
                        f"""
                        UPDATE {table}
                        SET status = 'CLOSED', outcome = ?, exit_ts = ?, exit_price = ?,
                            exit_reason = ?, r_multiple = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (outcome, now_s, float(exit_px), hit_reason, round(float(exit_r), 3), now_s, int(r["id"])),
                    )
                    closed_count += 1
        conn.commit()
    return closed_count


def fetch_paper_stats_map(
    db_file: Path,
    table: str,
    symbol: str,
    resolution: str,
) -> Dict[str, Dict[str, Any]]:
    id_col, _ = _VALID_PAPER_TABLES[table]
    out: Dict[str, Dict[str, Any]] = {}
    with sqlite3.connect(db_file) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            f"""
            SELECT {id_col} AS eid,
                   SUM(CASE WHEN status = 'CLOSED' AND outcome = 'WIN' THEN 1 ELSE 0 END) AS wins,
                   SUM(CASE WHEN status = 'CLOSED' AND outcome = 'LOSS' THEN 1 ELSE 0 END) AS losses,
                   SUM(CASE WHEN status = 'CLOSED' THEN 1 ELSE 0 END) AS closed_cnt,
                   SUM(CASE WHEN status = 'OPEN' THEN 1 ELSE 0 END) AS open_cnt,
                   AVG(CASE WHEN status = 'CLOSED' THEN r_multiple ELSE NULL END) AS avg_r
            FROM {table}
            WHERE symbol = ? AND resolution = ?
            GROUP BY {id_col}
            """,
            (symbol, resolution),
        ).fetchall()
        for r in rows:
            wins = int(r["wins"] or 0)
            losses = int(r["losses"] or 0)
            closed_cnt = int(r["closed_cnt"] or 0)
            live_wr = round((wins / closed_cnt) * 100.0, 2) if closed_cnt > 0 else 0.0
            out[str(r["eid"])] = {
                "live_wins": wins,
                "live_losses": losses,
                "total_live_trades": closed_cnt,
                "open_trades": int(r["open_cnt"] or 0),
                "live_win_rate": live_wr,
                "avg_r_multiple": round(float(r["avg_r"] or 0.0), 3) if r["avg_r"] is not None else 0.0,
            }
    return out


def fetch_recent_paper_trades(
    db_file: Path,
    table: str,
    symbol: str,
    resolution: Optional[str] = None,
    limit: int = 40,
) -> List[Dict[str, Any]]:
    _ensure_quant_tables_sync(db_file)
    id_col, name_col = _VALID_PAPER_TABLES[table]
    sym = str(symbol).upper()
    with sqlite3.connect(db_file) as conn:
        conn.row_factory = sqlite3.Row
        if resolution:
            rows = conn.execute(
                f"""
                SELECT id, symbol, resolution, {id_col} AS entity_id, {name_col} AS entity_name,
                       side, entry_price, stop_loss, take_profit, atr_at_entry,
                       entry_ts, exit_ts, exit_price, exit_reason, status, outcome,
                       r_multiple, bars_held, detail
                FROM {table}
                WHERE symbol = ? AND resolution = ?
                ORDER BY entry_ts DESC, id DESC
                LIMIT ?
                """,
                (sym, resolution, int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                f"""
                SELECT id, symbol, resolution, {id_col} AS entity_id, {name_col} AS entity_name,
                       side, entry_price, stop_loss, take_profit, atr_at_entry,
                       entry_ts, exit_ts, exit_price, exit_reason, status, outcome,
                       r_multiple, bars_held, detail
                FROM {table}
                WHERE symbol = ?
                ORDER BY entry_ts DESC, id DESC
                LIMIT ?
                """,
                (sym, int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]


def get_live_indicator_paper_trades(
    symbol: str,
    resolution: Optional[str] = None,
    limit: int = 40,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    db_file = Path(db_path) if db_path is not None else _SQLITE_DB
    return fetch_recent_paper_trades(db_file, "indicator_paper_trades", symbol, resolution=resolution, limit=limit)


# ---------------------------------------------------------------------------
# Main Indicator Experiment Engine + Historical Calibrator + Leaderboard
# ---------------------------------------------------------------------------

def evaluate_indicator_experiments(
    df: pd.DataFrame,
    *,
    symbol: str = "ETHUSD",
    resolution: str = "15m",
    db_path: Optional[Path] = None,
    record_live_trades: bool = True,
) -> Dict[str, Any]:
    """
    Calibrate indicator parameters over lookback history, evaluate latest closed bar signals,
    record/settle live paper experiment trades in SQLite, and return ranked leaderboard.
    """
    sym = str(symbol).upper()
    res = str(resolution)
    db_file = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(db_file)

    work = _normalize_ohlcv_df(df)
    if len(work) > 450:
        work = work.iloc[-450:].reset_index(drop=True)

    if work.empty or len(work) < 25:
        return {
            "symbol": sym,
            "resolution": res,
            "bar_ts": 0,
            "rankings": [],
            "recent_trades": [],
            "summary": {"total_indicators": len(_INDICATOR_SPECS), "active_longs": 0, "active_shorts": 0},
        }

    n = len(work)
    ts_arr = work["timestamp"].to_numpy(dtype=np.int64)
    highs = work["high"].to_numpy(dtype=float)
    lows = work["low"].to_numpy(dtype=float)
    closes = work["close"].to_numpy(dtype=float)
    tr = _true_range(work["high"], work["low"], work["close"])
    atr_arr = _wilder_rma(tr, 14).bfill().ffill().to_numpy(dtype=float)
    last_ts = int(ts_arr[-1])
    last_close = float(closes[-1])
    last_atr = float(atr_arr[-1]) if math.isfinite(atr_arr[-1]) and atr_arr[-1] > 0 else max(last_close * 0.005, 1e-6)

    # First settle any OPEN paper trades on newly closed bars
    evaluate_open_trades_on_bars(db_file, "indicator_paper_trades", sym, res, work, timeout_bars=DEFAULT_TIMEOUT_BARS)

    cache_key = (sym, res, last_ts)
    with _CALIBRATION_CACHE_LOCK:
        cached = _CALIBRATION_CACHE.get(cache_key)

    evaluated_specs: List[Dict[str, Any]] = []
    if cached is not None:
        evaluated_specs = list(cached["items"])
    else:
        for spec in _INDICATOR_SPECS:
            ind_id = spec["id"]
            ind_name = spec["name"]
            detector: Callable[[pd.DataFrame, Dict[str, Any]], Tuple[np.ndarray, int, str]] = spec["detector"]
            best_score = -1e9
            best_pack: Optional[Dict[str, Any]] = None

            for params in spec["grid"]:
                sigs, conviction, detail = detector(work, params)
                sim = simulate_signals_forward(
                    highs=highs,
                    lows=lows,
                    closes=closes,
                    atrs=atr_arr,
                    signals=sigs,
                    sl_mult=DEFAULT_SL_ATR_MULT,
                    tp_mult=DEFAULT_TP_ATR_MULT,
                    timeout_bars=DEFAULT_TIMEOUT_BARS,
                )
                tr_cnt = sim["historical_trades"]
                wr = sim["historical_win_rate"]
                pf = sim["historical_profit_factor"]
                score = wr * 0.65 + min(pf, 4.0) * 12.0 + min(tr_cnt, 15) * 0.5
                if tr_cnt < 3:
                    score -= 15.0
                if score > best_score or best_pack is None:
                    best_score = score
                    best_pack = {
                        "indicator_id": ind_id,
                        "indicator_name": ind_name,
                        "best_params": dict(params),
                        "last_signal_int": int(sigs[-1]),
                        "conviction": int(conviction),
                        "detail": detail,
                        **sim,
                    }
            if best_pack is not None:
                evaluated_specs.append(best_pack)

        with _CALIBRATION_CACHE_LOCK:
            if len(_CALIBRATION_CACHE) > 24:
                _CALIBRATION_CACHE.clear()
            _CALIBRATION_CACHE[cache_key] = {"items": list(evaluated_specs)}

    # Open live paper trades on latest confirmed bar close if LONG or SHORT emitted
    if record_live_trades:
        for item in evaluated_specs:
            sig_i = int(item["last_signal_int"])
            if sig_i == 0:
                continue
            side = "LONG" if sig_i > 0 else "SHORT"
            sl = last_close - DEFAULT_SL_ATR_MULT * last_atr if side == "LONG" else last_close + DEFAULT_SL_ATR_MULT * last_atr
            tp = last_close + DEFAULT_TP_ATR_MULT * last_atr if side == "LONG" else last_close - DEFAULT_TP_ATR_MULT * last_atr
            _open_paper_trade_sync(
                db_file,
                "indicator_paper_trades",
                symbol=sym,
                resolution=res,
                entity_id=item["indicator_id"],
                entity_name=item["indicator_name"],
                side=side,
                entry_price=last_close,
                stop_loss=sl,
                take_profit=tp,
                atr_at_entry=last_atr,
                entry_ts=last_ts,
                detail=item["detail"],
                extra_col_name="params_json",
                extra_col_val=json.dumps(item["best_params"]),
            )

    live_stats = fetch_paper_stats_map(db_file, "indicator_paper_trades", sym, res)
    now_s = int(time.time())
    leaderboard: List[Dict[str, Any]] = []

    for item in evaluated_specs:
        eid = item["indicator_id"]
        st = live_stats.get(eid) or {
            "live_wins": 0,
            "live_losses": 0,
            "total_live_trades": 0,
            "open_trades": 0,
            "live_win_rate": 0.0,
            "avg_r_multiple": item["avg_r"],
        }
        total_live = int(st["total_live_trades"])
        live_wr = float(st["live_win_rate"])
        hist_wr = float(item["historical_win_rate"])
        avg_r = float(st["avg_r_multiple"]) if total_live > 0 else float(item["avg_r"])
        sig_i = int(item["last_signal_int"])
        active_sig = "LONG" if sig_i > 0 else ("SHORT" if sig_i < 0 else "WAIT")
        raw_sig = "LONG" if sig_i > 0 else ("SHORT" if sig_i < 0 else "NEUTRAL")
        trust_badge = compute_trust_badge(
            live_trades=total_live,
            live_win_rate=live_wr,
            avg_r=avg_r,
            historical_trades=int(item["historical_trades"]),
            historical_win_rate=hist_wr,
        )
        weight = compute_vote_weight(
            live_trades=total_live,
            live_win_rate=live_wr,
            historical_win_rate=hist_wr,
            historical_pf=float(item["historical_profit_factor"]),
        )
        leaderboard.append({
            "indicator_id": eid,
            "indicator_name": item["indicator_name"],
            "active_signal": active_sig,
            "raw_signal": raw_sig,
            "conviction": int(item["conviction"]),
            "live_win_rate": round(live_wr, 2),
            "historical_win_rate": round(hist_wr, 2),
            "historical_profit_factor": round(float(item["historical_profit_factor"]), 2),
            "historical_trades": int(item["historical_trades"]),
            "avg_r_multiple": round(avg_r, 3),
            "live_wins": int(st["live_wins"]),
            "live_losses": int(st["live_losses"]),
            "total_live_trades": total_live,
            "open_trades": int(st["open_trades"]),
            "trust_badge": trust_badge,
            "weight": weight,
            "best_params": item["best_params"],
            "detail": item["detail"],
            "signal_ts": last_ts,
        })

    # Rank strictly by live win rate (when live closed trades exist), then historical WR & PF
    leaderboard.sort(
        key=lambda r: (
            1 if r["total_live_trades"] > 0 else 0,
            r["live_win_rate"],
            r["historical_win_rate"],
            r["historical_profit_factor"],
            r["avg_r_multiple"],
        ),
        reverse=True,
    )

    with sqlite3.connect(db_file) as conn:
        for idx, row in enumerate(leaderboard, start=1):
            row["rank"] = idx
            conn.execute(
                """
                INSERT INTO indicator_rankings (
                    symbol, resolution, indicator_id, indicator_name, active_signal,
                    best_params_json, live_win_rate, historical_win_rate,
                    historical_profit_factor, historical_trades, avg_r_multiple,
                    live_wins, live_losses, total_live_trades, trust_badge,
                    conviction, detail, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, resolution, indicator_id) DO UPDATE SET
                    indicator_name = excluded.indicator_name,
                    active_signal = excluded.active_signal,
                    best_params_json = excluded.best_params_json,
                    live_win_rate = excluded.live_win_rate,
                    historical_win_rate = excluded.historical_win_rate,
                    historical_profit_factor = excluded.historical_profit_factor,
                    historical_trades = excluded.historical_trades,
                    avg_r_multiple = excluded.avg_r_multiple,
                    live_wins = excluded.live_wins,
                    live_losses = excluded.live_losses,
                    total_live_trades = excluded.total_live_trades,
                    trust_badge = excluded.trust_badge,
                    conviction = excluded.conviction,
                    detail = excluded.detail,
                    updated_at = excluded.updated_at
                """,
                (
                    sym,
                    res,
                    row["indicator_id"],
                    row["indicator_name"],
                    row["active_signal"],
                    json.dumps(row["best_params"]),
                    float(row["live_win_rate"]),
                    float(row["historical_win_rate"]),
                    float(row["historical_profit_factor"]),
                    int(row["historical_trades"]),
                    float(row["avg_r_multiple"]),
                    int(row["live_wins"]),
                    int(row["live_losses"]),
                    int(row["total_live_trades"]),
                    row["trust_badge"],
                    int(row["conviction"]),
                    row["detail"],
                    now_s,
                ),
            )
        conn.commit()

    recent = fetch_recent_paper_trades(db_file, "indicator_paper_trades", sym, resolution=res, limit=30)
    return {
        "symbol": sym,
        "resolution": res,
        "bar_ts": last_ts,
        "close": round(last_close, 4),
        "atr_14": round(last_atr, 4),
        "rankings": leaderboard,
        "recent_trades": recent,
        "summary": {
            "total_indicators": len(leaderboard),
            "active_longs": sum(1 for r in leaderboard if r["active_signal"] == "LONG"),
            "active_shorts": sum(1 for r in leaderboard if r["active_signal"] == "SHORT"),
            "high_trust_count": sum(1 for r in leaderboard if r["trust_badge"] == "High Trust"),
        },
    }
