"""
Quant Hydra — backend/candlestick_patterns.py
=============================================
ATR(14)-Normalized Vectorized Candlestick Pattern Recognition Engine.

Detects institutional Reversal, Continuation, and Indecision candlestick
patterns with:
  - Dynamic ATR(14) normalization across all volatile/low-vol assets
  - Toggleable High-Confluence Filter (Key Level [BB / VWAP / Pivot S/R] or
    EMA-200 Trend Alignment + Relative Volume >= 1.20x)
  - Causal 5-bar historical win-rate calculation (strictly zero look-ahead)
  - Non-overlapping priority assignment (`primary_on_bar`) for clean UI markers

All returned numeric fields are strictly finite (`float`/`int`/`bool`/`str`).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from backend.indicators import (
    _normalize_ohlcv_df,
    _true_range,
    _wilder_rma,
    calc_bollinger_bands,
    calc_pivots,
    calc_vwap,
)


PATTERN_CATALOG: List[Dict[str, str]] = [
    {"id": "morning_star", "code": "MORN", "name": "Morning Star", "bias": "BULLISH", "group": "Reversal"},
    {"id": "evening_star", "code": "EVEN", "name": "Evening Star", "bias": "BEARISH", "group": "Reversal"},
    {"id": "three_white_soldiers", "code": "3WS", "name": "Three White Soldiers", "bias": "BULLISH", "group": "Continuation"},
    {"id": "three_black_crows", "code": "3BC", "name": "Three Black Crows", "bias": "BEARISH", "group": "Continuation"},
    {"id": "bullish_engulfing", "code": "ENG", "name": "Bullish Engulfing", "bias": "BULLISH", "group": "Reversal"},
    {"id": "bearish_engulfing", "code": "ENG", "name": "Bearish Engulfing", "bias": "BEARISH", "group": "Reversal"},
    {"id": "piercing_line", "code": "PIER", "name": "Piercing Line", "bias": "BULLISH", "group": "Reversal"},
    {"id": "dark_cloud_cover", "code": "DCC", "name": "Dark Cloud Cover", "bias": "BEARISH", "group": "Reversal"},
    {"id": "hammer", "code": "HAM", "name": "Hammer", "bias": "BULLISH", "group": "Reversal"},
    {"id": "inverted_hammer", "code": "IHAM", "name": "Inverted Hammer", "bias": "BULLISH", "group": "Reversal"},
    {"id": "shooting_star", "code": "STAR", "name": "Shooting Star", "bias": "BEARISH", "group": "Reversal"},
    {"id": "hanging_man", "code": "HANG", "name": "Hanging Man", "bias": "BEARISH", "group": "Reversal"},
    {"id": "dragonfly_doji", "code": "DFD", "name": "Dragonfly Doji", "bias": "BULLISH", "group": "Reversal"},
    {"id": "gravestone_doji", "code": "GSD", "name": "Gravestone Doji", "bias": "BEARISH", "group": "Reversal"},
    {"id": "bullish_harami", "code": "HARM", "name": "Bullish Harami", "bias": "BULLISH", "group": "Reversal"},
    {"id": "bearish_harami", "code": "HARM", "name": "Bearish Harami", "bias": "BEARISH", "group": "Reversal"},
    {"id": "bullish_marubozu", "code": "MARU", "name": "Bullish Marubozu", "bias": "BULLISH", "group": "Continuation"},
    {"id": "bearish_marubozu", "code": "MARU", "name": "Bearish Marubozu", "bias": "BEARISH", "group": "Continuation"},
    {"id": "inside_bar", "code": "IB", "name": "Inside Bar", "bias": "NEUTRAL", "group": "Continuation"},
    {"id": "doji", "code": "DOJI", "name": "Doji", "bias": "NEUTRAL", "group": "Indecision"},
]

_PRIORITY_ORDER: List[str] = [item["id"] for item in PATTERN_CATALOG]
_PRIORITY_RANK: Dict[str, int] = {pid: idx for idx, pid in enumerate(_PRIORITY_ORDER)}
_CATALOG_BY_ID: Dict[str, Dict[str, str]] = {item["id"]: item for item in PATTERN_CATALOG}


def _safe_arr(series_or_list: Sequence[Optional[float]], n: int) -> np.ndarray:
    arr = np.full(n, np.nan, dtype=float)
    limit = min(n, len(series_or_list))
    for i in range(limit):
        v = series_or_list[i]
        if v is not None:
            fv = float(v)
            if math.isfinite(fv):
                arr[i] = fv
    return arr


def _near_level(price_lo: np.ndarray, price_hi: np.ndarray, level: np.ndarray, tol: np.ndarray) -> np.ndarray:
    valid = np.isfinite(level) & np.isfinite(tol) & (tol > 0.0)
    dist = np.where(
        (price_lo <= level) & (level <= price_hi),
        0.0,
        np.minimum(np.abs(price_lo - level), np.abs(price_hi - level)),
    )
    return valid & (dist <= tol)


def detect_candlestick_patterns(
    df_ohlcv: pd.DataFrame,
    high_confluence: bool = True,
    enabled_patterns: Optional[Sequence[str]] = None,
    min_rel_volume: float = 1.20,
    max_events: int = 160,
    confluence_zone_only: bool = False,
    extra_zone_bounds: Optional[Sequence[tuple[float, float]]] = None,
) -> Dict[str, Any]:
    """
    Detect ATR(14)-normalized candlestick patterns over OHLCV bars.

    Args:
        df_ohlcv: OHLCV DataFrame (with timestamp index or column).
        high_confluence: When True (default), retain only events backed by key S/R or EMA-200
            trend confluence AND relative volume >= `min_rel_volume`.
        enabled_patterns: Optional subset of pattern IDs to include.
        min_rel_volume: Relative volume threshold for High-Confluence filter (default 1.20x).
        max_events: Maximum non-overlapping markers returned (most recent kept).
        confluence_zone_only: When True, retain only patterns occurring inside an active
            Confluence Zone (>=3 signals) or an active FVG / Supply-Demand / RP zone.
        extra_zone_bounds: Optional list of `(low_price, high_price)` intervals for external
            Confluence Zones / Supply-Demand / RP zones.
    """
    work = _normalize_ohlcv_df(df_ohlcv)
    n = len(work)
    if n < 20:
        return {
            "count": 0,
            "total_detected": 0,
            "high_confluence_only": bool(high_confluence),
            "confluence_zone_only": bool(confluence_zone_only),
            "catalog": PATTERN_CATALOG,
            "pattern_stats": {},
            "events": [],
        }

    ts = work["timestamp"].to_numpy(dtype=np.int64)
    o = work["open"].to_numpy(dtype=float)
    h = work["high"].to_numpy(dtype=float)
    l = work["low"].to_numpy(dtype=float)
    c = work["close"].to_numpy(dtype=float)
    v = work["volume"].to_numpy(dtype=float)

    tr = _true_range(work["high"], work["low"], work["close"])
    atr = _wilder_rma(tr, 14).to_numpy(dtype=float)
    vol_ma20 = work["volume"].rolling(20, min_periods=1).mean().to_numpy(dtype=float)
    rel_vol = np.where(vol_ma20 > 1e-12, v / vol_ma20, 1.0)

    ema200 = work["close"].ewm(span=200, min_periods=20, adjust=False).mean().to_numpy(dtype=float)
    bb = calc_bollinger_bands(work, length=20, std_dev=2.0)
    vwap_res = calc_vwap(work, show_bands=True)
    piv = calc_pivots(work)

    bb_u = _safe_arr(bb["upper"], n)
    bb_l = _safe_arr(bb["lower"], n)
    vwap_arr = _safe_arr(vwap_res["vwap"], n)
    vwap_u1 = _safe_arr(vwap_res["upper_1s"], n)
    vwap_l1 = _safe_arr(vwap_res["lower_1s"], n)
    piv_p = _safe_arr(piv["p"], n)
    piv_r1 = _safe_arr(piv["r1"], n)
    piv_s1 = _safe_arr(piv["s1"], n)

    body = np.abs(c - o)
    rng = np.maximum(h - l, 1e-12)
    upper_wick = h - np.maximum(o, c)
    lower_wick = np.minimum(o, c) - l
    bull = c > o
    bear = c < o

    valid_atr = np.isfinite(atr) & (atr > 1e-12)
    safe_atr = np.where(valid_atr, atr, 1.0)
    body_atr = np.where(valid_atr, body / safe_atr, 0.0)
    rng_atr = np.where(valid_atr, rng / safe_atr, 0.0)

    # Prior bar arrays (shift 1 & 2)
    o1, h1, l1, c1 = np.roll(o, 1), np.roll(h, 1), np.roll(l, 1), np.roll(c, 1)
    body1 = np.roll(body, 1)
    bull1 = np.roll(bull, 1)
    bear1 = np.roll(bear, 1)

    o2, h2, l2, c2 = np.roll(o, 2), np.roll(h, 2), np.roll(l, 2), np.roll(c, 2)
    body2 = np.roll(body, 2)
    bull2 = np.roll(bull, 2)
    bear2 = np.roll(bear, 2)

    # Short causal trend context: 5-bar prior close drift relative to ATR
    c_prev5 = np.roll(c, 5)
    prior_downtrend = (c1 < c_prev5 - 0.5 * safe_atr)
    prior_uptrend = (c1 > c_prev5 + 0.5 * safe_atr)

    # Shifted booleans valid only from warmup index >= 16
    warm = np.arange(n) >= 16
    valid = warm & valid_atr

    # ── Pattern Vector Masks ───────────────────────────────────────────────
    masks: Dict[str, np.ndarray] = {}

    # 1. Bullish / Bearish Engulfing
    masks["bullish_engulfing"] = (
        valid & bear1 & bull
        & (o <= c1 + 0.05 * safe_atr)
        & (c >= o1)
        & (body >= 0.45 * safe_atr)
        & (body > body1)
    )
    masks["bearish_engulfing"] = (
        valid & bull1 & bear
        & (o >= c1 - 0.05 * safe_atr)
        & (c <= o1)
        & (body >= 0.45 * safe_atr)
        & (body > body1)
    )

    # 2. Pin Bars: Hammer, Inverted Hammer, Shooting Star, Hanging Man
    small_body_pin = (body_atr >= 0.08) & (body_atr <= 0.65) & (rng_atr >= 0.50)
    masks["hammer"] = (
        valid & small_body_pin & prior_downtrend
        & (lower_wick >= 2.0 * body)
        & (upper_wick <= 0.6 * body)
    )
    masks["inverted_hammer"] = (
        valid & small_body_pin & prior_downtrend
        & (upper_wick >= 2.0 * body)
        & (lower_wick <= 0.6 * body)
    )
    masks["shooting_star"] = (
        valid & small_body_pin & prior_uptrend
        & (upper_wick >= 2.0 * body)
        & (lower_wick <= 0.6 * body)
    )
    masks["hanging_man"] = (
        valid & small_body_pin & prior_uptrend
        & (lower_wick >= 2.0 * body)
        & (upper_wick <= 0.6 * body)
    )

    # 3. Morning Star & Evening Star (3-candle reversals)
    star_small1 = body1 <= 0.45 * safe_atr
    mid2_bear = c2 + 0.5 * body2
    mid2_bull = o2 + 0.5 * body2
    masks["morning_star"] = (
        valid & bear2 & (body2 >= 0.50 * safe_atr)
        & star_small1
        & (np.maximum(o1, c1) <= c2 + 0.15 * safe_atr)
        & bull & (body >= 0.45 * safe_atr) & (c >= mid2_bear)
    )
    masks["evening_star"] = (
        valid & bull2 & (body2 >= 0.50 * safe_atr)
        & star_small1
        & (np.minimum(o1, c1) >= c2 - 0.15 * safe_atr)
        & bear & (body >= 0.45 * safe_atr) & (c <= mid2_bull)
    )

    # 4. Harami (Bullish / Bearish)
    masks["bullish_harami"] = (
        valid & bear1 & (body1 >= 0.65 * safe_atr)
        & bull & (body >= 0.15 * safe_atr)
        & (o >= c1) & (c <= o1)
        & (body < 0.70 * body1)
    )
    masks["bearish_harami"] = (
        valid & bull1 & (body1 >= 0.65 * safe_atr)
        & bear & (body >= 0.15 * safe_atr)
        & (o <= c1) & (c >= o1)
        & (body < 0.70 * body1)
    )

    # 5. Piercing Line & Dark Cloud Cover
    mid_prev1_bear = c1 + 0.5 * body1
    mid_prev1_bull = o1 + 0.5 * body1
    masks["piercing_line"] = (
        valid & bear1 & (body1 >= 0.55 * safe_atr)
        & bull & (o < l1 + 0.15 * body1)
        & (c > mid_prev1_bear) & (c < o1)
    )
    masks["dark_cloud_cover"] = (
        valid & bull1 & (body1 >= 0.55 * safe_atr)
        & bear & (o > h1 - 0.15 * body1)
        & (c < mid_prev1_bull) & (c > o1)
    )

    # 6. Marubozu (Strong institutional momentum candles)
    masks["bullish_marubozu"] = (
        valid & bull & (body_atr >= 1.10)
        & (upper_wick <= 0.12 * rng)
        & (lower_wick <= 0.12 * rng)
    )
    masks["bearish_marubozu"] = (
        valid & bear & (body_atr >= 1.10)
        & (upper_wick <= 0.12 * rng)
        & (lower_wick <= 0.12 * rng)
    )

    # 7. Inside Bar
    masks["inside_bar"] = (
        valid & (h < h1) & (l > l1) & (rng_atr >= 0.25)
    )

    # 8. Three White Soldiers & Three Black Crows
    masks["three_white_soldiers"] = (
        valid & bull2 & bull1 & bull
        & (body2 >= 0.45 * safe_atr) & (body1 >= 0.45 * safe_atr) & (body >= 0.45 * safe_atr)
        & (c > c1) & (c1 > c2)
        & (upper_wick <= 0.30 * rng)
    )
    masks["three_black_crows"] = (
        valid & bear2 & bear1 & bear
        & (body2 >= 0.45 * safe_atr) & (body1 >= 0.45 * safe_atr) & (body >= 0.45 * safe_atr)
        & (c < c1) & (c1 < c2)
        & (lower_wick <= 0.30 * rng)
    )

    # 9. Doji Variants (Standard, Dragonfly, Gravestone)
    doji_body = (body <= 0.12 * rng) & (rng_atr >= 0.40)
    masks["dragonfly_doji"] = (
        valid & doji_body & (lower_wick >= 0.65 * rng) & (upper_wick <= 0.18 * rng)
    )
    masks["gravestone_doji"] = (
        valid & doji_body & (upper_wick >= 0.65 * rng) & (lower_wick <= 0.18 * rng)
    )
    masks["doji"] = (
        valid & doji_body & ~masks["dragonfly_doji"] & ~masks["gravestone_doji"]
    )

    # ── Confluence Checks (Key Level OR EMA-200 Alignment + RelVol) ────────
    tol = 0.35 * safe_atr
    near_bb = _near_level(l, h, bb_u, tol) | _near_level(l, h, bb_l, tol)
    near_vwap = _near_level(l, h, vwap_arr, tol) | _near_level(l, h, vwap_u1, tol) | _near_level(l, h, vwap_l1, tol)
    near_pivot = _near_level(l, h, piv_p, tol) | _near_level(l, h, piv_r1, tol) | _near_level(l, h, piv_s1, tol)
    near_ema200 = _near_level(l, h, ema200, 0.5 * safe_atr)
    vol_confirmed = (vol_ma20 <= 1e-12) | (rel_vol >= float(min_rel_volume))

    ema200_valid = np.isfinite(ema200)
    bull_ema = ema200_valid & (c >= ema200)
    bear_ema = ema200_valid & (c <= ema200)

    # Causal FVG & liquidity sweep zone check for Task 4 decluttering
    c_prev1 = np.roll(c, 1)
    o_prev1 = np.roll(o, 1)
    h_prev2 = np.roll(h, 2)
    l_prev2 = np.roll(l, 2)
    bull_fvg_bar = np.zeros(n, dtype=bool)
    bear_fvg_bar = np.zeros(n, dtype=bool)
    if n > 2:
        bull_fvg_bar[2:] = (l[2:] > h_prev2[2:]) & (c_prev1[2:] > o_prev1[2:])
        bear_fvg_bar[2:] = (h[2:] < l_prev2[2:]) & (c_prev1[2:] < o_prev1[2:])
    fvg_b_lo = pd.Series(np.where(bull_fvg_bar, h_prev2, np.nan)).ffill().to_numpy(dtype=float)
    fvg_b_hi = pd.Series(np.where(bull_fvg_bar, l, np.nan)).ffill().to_numpy(dtype=float)
    fvg_s_lo = pd.Series(np.where(bear_fvg_bar, h, np.nan)).ffill().to_numpy(dtype=float)
    fvg_s_hi = pd.Series(np.where(bear_fvg_bar, l_prev2, np.nan)).ffill().to_numpy(dtype=float)
    sw_hi_20 = work["high"].rolling(20).max().shift(1).to_numpy(dtype=float)
    sw_lo_20 = work["low"].rolling(20).min().shift(1).to_numpy(dtype=float)
    zone_bounds_clean: List[tuple[float, float]] = []
    for zb in (extra_zone_bounds or []):
        if isinstance(zb, (tuple, list)) and len(zb) >= 2:
            z_lo_f, z_hi_f = float(zb[0]), float(zb[1])
            if math.isfinite(z_lo_f) and math.isfinite(z_hi_f):
                zone_bounds_clean.append((min(z_lo_f, z_hi_f), max(z_lo_f, z_hi_f)))

    enabled_set = {str(p).strip().lower() for p in enabled_patterns} if enabled_patterns else None

    # ── Causal 5-Bar Win Rates + Event Assembly ────────────────────────────
    # Build events chronologically per pattern so 5-bar historical win rates are strictly causal
    pattern_stats: Dict[str, Dict[str, Any]] = {}
    all_events_by_bar: Dict[int, List[Dict[str, Any]]] = {}

    for pid in _PRIORITY_ORDER:
        if enabled_set is not None and pid not in enabled_set:
            continue
        meta = _CATALOG_BY_ID[pid]
        bias = meta["bias"]
        idxs = np.flatnonzero(masks[pid])

        # Precompute 5-bar outcome for bars where j + 5 < n
        wins_prefix: List[int] = []
        closed_indices: List[int] = []
        raw_hits = 0
        hc_hits = 0
        total_wins_all = 0
        total_eval_all = 0

        for j in idxs:
            raw_hits += 1
            at_level = bool(near_bb[j] or near_vwap[j] or near_pivot[j] or near_ema200[j])
            trend_ok = bool(
                (bias == "BULLISH" and bull_ema[j])
                or (bias == "BEARISH" and bear_ema[j])
                or (bias == "NEUTRAL" and at_level)
            )
            has_vol = bool(vol_confirmed[j])
            is_hc = bool(has_vol and (at_level or trend_ok))

            tol_j = float(tol[j]) if math.isfinite(tol[j]) else 0.0
            in_local_fvg = bool(
                (np.isfinite(fvg_b_lo[j]) and h[j] >= fvg_b_lo[j] - tol_j and l[j] <= fvg_b_hi[j] + tol_j)
                or (np.isfinite(fvg_s_lo[j]) and h[j] >= fvg_s_lo[j] - tol_j and l[j] <= fvg_s_hi[j] + tol_j)
                or (np.isfinite(sw_hi_20[j]) and abs(h[j] - sw_hi_20[j]) <= tol_j)
                or (np.isfinite(sw_lo_20[j]) and abs(l[j] - sw_lo_20[j]) <= tol_j)
            )
            in_extra_zone = any(
                h[j] >= z_lo - tol_j and l[j] <= z_hi + tol_j
                for z_lo, z_hi in zone_bounds_clean
            )
            in_zone = bool(in_extra_zone or in_local_fvg)
            if is_hc:
                hc_hits += 1

            # Causal historical win rate strictly over completed 5-bar outcomes BEFORE bar j (k <= j - 5)
            prior_wins = 0
            prior_eval = 0
            for k_idx in range(len(closed_indices)):
                if closed_indices[k_idx] <= j - 5:
                    prior_eval += 1
                    prior_wins += wins_prefix[k_idx]
            causal_wr = round((prior_wins / prior_eval) * 100.0, 1) if prior_eval >= 3 else None

            if j + 5 < n:
                fut_ret = float(c[j + 5] - c[j])
                if bias == "BULLISH":
                    won = 1 if fut_ret > 0.0 else 0
                elif bias == "BEARISH":
                    won = 1 if fut_ret < 0.0 else 0
                else:
                    won = 1 if abs(fut_ret) >= 0.25 * float(safe_atr[j]) else 0
                closed_indices.append(int(j))
                wins_prefix.append(won)
                total_eval_all += 1
                total_wins_all += won

            if high_confluence and not is_hc:
                continue
            if confluence_zone_only and not in_zone:
                continue

            reasons: List[str] = []
            if in_extra_zone:
                reasons.append("Confluence Zone")
            if in_local_fvg:
                reasons.append("FVG / Sweep")
            if near_bb[j]:
                reasons.append("BB 2σ")
            if near_vwap[j]:
                reasons.append("VWAP")
            if near_pivot[j]:
                reasons.append("Pivot S/R")
            if bias == "BULLISH" and bull_ema[j]:
                reasons.append("Above EMA-200")
            elif bias == "BEARISH" and bear_ema[j]:
                reasons.append("Below EMA-200")
            if has_vol:
                reasons.append(f"Vol {rel_vol[j]:.2f}x")

            ev = {
                "bar_index": int(j),
                "time": int(ts[j]),
                "id": pid,
                "code": meta["code"],
                "name": meta["name"],
                "group": meta["group"],
                "bias": bias,
                "price": round(float(l[j] if bias == "BULLISH" else h[j]), 6),
                "close": round(float(c[j]), 6),
                "atr_body_ratio": round(float(body_atr[j]), 3),
                "volume_ratio": round(float(rel_vol[j]), 2),
                "is_high_confluence": is_hc,
                "in_confluence_zone": in_zone,
                "confluence_reasons": reasons,
                "hist_win_rate_5bar_pct": causal_wr,
                "hist_sample_count": prior_eval,
                "position": "belowBar" if bias == "BULLISH" else ("aboveBar" if bias == "BEARISH" else "inBar"),
                "color": "#26a69a" if bias == "BULLISH" else ("#ef5350" if bias == "BEARISH" else "#ff9800"),
                "priority": _PRIORITY_RANK[pid],
            }
            all_events_by_bar.setdefault(int(j), []).append(ev)

        overall_wr = round((total_wins_all / total_eval_all) * 100.0, 1) if total_eval_all > 0 else None
        pattern_stats[pid] = {
            "id": pid,
            "code": meta["code"],
            "name": meta["name"],
            "bias": bias,
            "group": meta["group"],
            "raw_count": raw_hits,
            "high_confluence_count": hc_hits,
            "win_rate_5bar_pct": overall_wr,
            "evaluated_bars": total_eval_all,
        }

    # Select one non-overlapping primary marker per bar (plus track secondary names on bar)
    selected_events: List[Dict[str, Any]] = []
    for bar_idx in sorted(all_events_by_bar.keys()):
        evs = sorted(all_events_by_bar[bar_idx], key=lambda e: e["priority"])
        primary = dict(evs[0])
        primary["primary_on_bar"] = True
        if len(evs) > 1:
            primary["secondary_patterns"] = [e["name"] for e in evs[1:]]
        else:
            primary["secondary_patterns"] = []
        primary.pop("priority", None)
        primary.pop("bar_index", None)
        selected_events.append(primary)

    total_detected = len(selected_events)
    if max_events > 0 and len(selected_events) > max_events:
        selected_events = selected_events[-max_events:]

    return {
        "count": len(selected_events),
        "total_detected": total_detected,
        "high_confluence_only": bool(high_confluence),
        "confluence_zone_only": bool(confluence_zone_only),
        "min_rel_volume": float(min_rel_volume),
        "catalog": PATTERN_CATALOG,
        "pattern_stats": pattern_stats,
        "events": selected_events,
    }
