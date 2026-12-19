"""
Quant Hydra — backend/whale_psychology.py
=========================================
Vectorized, Strictly Causal, NaN-Free Whale & Crowd Psychology Engine.

Modules:
  1. Liquidity Pool ($$$) Detector: Equal Highs/Lows within `0.15 * ATR(14)`,
     prior session extremes (PDH/PDL, Asia H/L, 20-bar H/L), and scaled
     psychological round numbers (`% 50 == 0` / `% 10 == 0`).
  2. Two-Sided Sweep & Inducement ($) Tracker: Internal inducement levels just
     before HTF/Supply/Demand zones, confirmed two-sided sweeps (`wick_beyond` +
     `close_back_inside` + `volume >= 1.6 * Vol_MA20`), and opposing target projection.
  3. Whale Absorption Detector: Bars at S/R or Supply/Demand with
     `Volume >= 1.8 * Vol_MA20` and `abs(Close - Open) <= 0.30 * (High - Low)`.
  4. Leverage Crowd Squeeze Guard: Live Delta Exchange `open_interest` &
     `funding_rate` (`LONG_SQUEEZE_RISK` at resistance, `SHORT_SQUEEZE_RISK` at support).
  5. Pre-Sweep Trap Filter & Whale-Proof SL Shield (`sweep_wick_extreme ± 0.25*ATR(14)`
     + nudging away from `0.15*ATR(14)` trap zones around round numbers & EQH/EQL).
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import is_dataclass, replace
from pathlib import Path
from typing import Any, Dict, Iterable, List, Literal, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from core.config import cfg


def _clean_float(v: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _compute_atr_volma(
    df: pd.DataFrame,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return `(opens, highs, lows, closes, atr14, vol_ma20)` cleanly without NaN."""
    n = len(df)
    opens = np.nan_to_num(df["open"].to_numpy(dtype=float), nan=0.0)
    highs = np.nan_to_num(df["high"].to_numpy(dtype=float), nan=0.0)
    lows = np.nan_to_num(df["low"].to_numpy(dtype=float), nan=0.0)
    closes = np.nan_to_num(df["close"].to_numpy(dtype=float), nan=0.0)
    vols = (
        np.nan_to_num(df["volume"].to_numpy(dtype=float), nan=0.0)
        if "volume" in df.columns
        else np.ones(n, dtype=float)
    )

    if "atr_14" in df.columns:
        raw_atr = df["atr_14"].to_numpy(dtype=float)
    else:
        prev_c = pd.Series(closes).shift(1).fillna(closes[0] if n else 0.0)
        tr = pd.concat(
            [
                pd.Series(highs - lows),
                (pd.Series(highs) - prev_c).abs(),
                (pd.Series(lows) - prev_c).abs(),
            ],
            axis=1,
        ).max(axis=1)
        raw_atr = tr.ewm(alpha=1.0 / 14.0, adjust=False, min_periods=1).mean().to_numpy(dtype=float)

    fallback_atr = np.maximum(np.maximum(highs - lows, closes * 0.004), 1e-4)
    atr14 = np.where(np.isfinite(raw_atr) & (raw_atr > 0), raw_atr, fallback_atr)

    vol_ma20 = (
        pd.Series(vols)
        .rolling(20, min_periods=1)
        .mean()
        .fillna(0.0)
        .to_numpy(dtype=float)
    )
    vol_ma20 = np.where(np.isfinite(vol_ma20) & (vol_ma20 > 0), vol_ma20, np.maximum(vols, 1e-9))
    return opens, highs, lows, closes, atr14, vol_ma20


def scaled_round_steps(price: float, symbol: str = "") -> Tuple[float, float]:
    """
    Return `(major_step, minor_step)` corresponding to `% 50 == 0` / `% 10 == 0`
    scaled cleanly to the asset's price magnitude.
    """
    px = abs(_clean_float(price, 100.0) or 100.0)
    if px >= 20000.0:
        return 500.0, 100.0
    if px >= 500.0:
        return 50.0, 10.0
    if px >= 50.0:
        return 5.0, 1.0
    if px >= 5.0:
        return 1.0, 0.5
    return 0.10, 0.05


def round_numbers_near(price: float, symbol: str = "", count_each_side: int = 2) -> List[float]:
    """Return psychological round levels surrounding `price`."""
    px = _clean_float(price)
    if px is None or px <= 0:
        return []
    major, minor = scaled_round_steps(px, symbol=symbol)
    levels: set[float] = set()
    for step in (major, minor):
        base = math.floor(px / step) * step
        for k in range(-count_each_side, count_each_side + 2):
            lvl = round(base + k * step, 6)
            if lvl > 0:
                levels.add(lvl)
    return sorted(levels)


def is_near_round_number(price: float, atr: float, symbol: str = "", tol_atr: float = 0.15) -> Optional[float]:
    """Return nearest psychological round number within `tol_atr * ATR(14)`, or None."""
    px = _clean_float(price)
    a = _clean_float(atr)
    if px is None or px <= 0 or a is None or a <= 0:
        return None
    tol = tol_atr * a
    cands = round_numbers_near(px, symbol=symbol, count_each_side=2)
    near = [c for c in cands if abs(px - c) <= tol]
    if not near:
        return None
    return min(near, key=lambda c: abs(px - c))


_WHALE_CTX_CACHE: Dict[Tuple[Any, ...], Dict[str, Any]] = {}


ENTRY_MODE_AGGRESSIVE = "aggressive"
ENTRY_MODE_CONSERVATIVE = "conservative"


def normalize_entry_mode(mode: Optional[str]) -> str:
    """Normalize strategy entry mode to canonical 'aggressive' or 'conservative'."""
    if not mode:
        return ENTRY_MODE_AGGRESSIVE
    raw = str(mode).strip().lower()
    if any(tok in raw for tok in ("conservative", "ltf", "retest", "shift")):
        return ENTRY_MODE_CONSERVATIVE
    return ENTRY_MODE_AGGRESSIVE


_NEWS_TS_CACHE: Tuple[float, List[int]] = (-1.0, [])


def _load_cached_news_timestamps() -> List[int]:
    """Read locally cached Red Folder timestamps cached by mtime (zero repeated disk I/O)."""
    global _NEWS_TS_CACHE
    try:
        import json
        from backend.news_calendar import DEFAULT_CACHE_PATH
        if not DEFAULT_CACHE_PATH.exists():
            return []
        mtime = float(DEFAULT_CACHE_PATH.stat().st_mtime)
        if _NEWS_TS_CACHE[0] == mtime:
            return _NEWS_TS_CACHE[1]
        payload = json.loads(DEFAULT_CACHE_PATH.read_text(encoding="utf-8"))
        events = payload.get("events", []) if isinstance(payload, dict) else []
        out = sorted({int(ev["timestamp"]) for ev in events if isinstance(ev, dict) and ev.get("timestamp") is not None})
        _NEWS_TS_CACHE = (mtime, out)
        return out
    except Exception:
        return []


def _extract_timestamps_int64(df: pd.DataFrame) -> np.ndarray:
    """Extract int64 epoch seconds from timestamp/time column or DataFrame index."""
    n = len(df)
    if n == 0:
        return np.zeros(0, dtype=np.int64)
    if "timestamp" in df.columns:
        vals = pd.to_numeric(df["timestamp"], errors="coerce").fillna(0).to_numpy(dtype=np.int64)
    elif "time" in df.columns:
        vals = pd.to_numeric(df["time"], errors="coerce").fillna(0).to_numpy(dtype=np.int64)
    else:
        idx_vals = pd.to_numeric(pd.Series(df.index), errors="coerce")
        if idx_vals.notna().all() and float(idx_vals.max()) > 1_000_000:
            vals = idx_vals.to_numpy(dtype=np.int64)
        else:
            vals = np.arange(n, dtype=np.int64)
    if len(vals) > 0 and int(np.max(vals)) > 10_000_000_000:
        vals = vals // 1000
    return vals


def _compute_atr14_array(h: np.ndarray, l: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Compute causal Wilder ATR(14) without NaNs."""
    n = len(c)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    prev_c = np.empty(n, dtype=np.float64)
    prev_c[0] = c[0]
    if n > 1:
        prev_c[1:] = c[:-1]
    tr = np.maximum(h - l, np.maximum(np.abs(h - prev_c), np.abs(l - prev_c)))
    tr = np.nan_to_num(tr, nan=0.0, posinf=0.0, neginf=0.0)
    atr = pd.Series(tr).ewm(alpha=1.0 / 14.0, adjust=False, min_periods=1).mean().to_numpy(dtype=np.float64)
    return np.nan_to_num(atr, nan=0.0, posinf=0.0, neginf=0.0)


def detect_first_mitigation_inducement_traps(
    df: pd.DataFrame,
    *,
    atr: Optional[np.ndarray] = None,
    pivot_order: int = 3,
    eq_atr_mult: float = 0.20,
) -> Dict[str, Any]:
    """Flag zone bounces leaving Equal Highs/Lows within 0.2*ATR(14) as INDUCEMENT_TRAP until 2nd sweep."""
    n = len(df)
    if n == 0:
        empty_b = np.zeros(0, dtype=bool)
        return {
            "inducement_trap_long": empty_b,
            "inducement_trap_short": empty_b,
            "second_sweep_long": empty_b,
            "second_sweep_short": empty_b,
            "trap_markers": [],
        }

    h = np.nan_to_num(df["high"].astype(float).to_numpy(), nan=0.0, posinf=0.0, neginf=0.0)
    l = np.nan_to_num(df["low"].astype(float).to_numpy(), nan=0.0, posinf=0.0, neginf=0.0)
    c = np.nan_to_num(df["close"].astype(float).to_numpy(), nan=0.0, posinf=0.0, neginf=0.0)
    o = np.nan_to_num(df["open"].astype(float).to_numpy(), nan=0.0, posinf=0.0, neginf=0.0)
    ts = _extract_timestamps_int64(df)

    if atr is None:
        if "atr_14" in df.columns:
            atr = np.nan_to_num(df["atr_14"].to_numpy(dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
        else:
            atr = _compute_atr14_array(h, l, c)

    order = max(2, int(pivot_order))
    tol_mult = max(0.05, float(eq_atr_mult))

    trap_long = np.zeros(n, dtype=bool)
    trap_short = np.zeros(n, dtype=bool)
    second_sweep_long = np.zeros(n, dtype=bool)
    second_sweep_short = np.zeros(n, dtype=bool)
    markers: List[Dict[str, Any]] = []

    if n < 2 * order + 1:
        return {
            "inducement_trap_long": trap_long,
            "inducement_trap_short": trap_short,
            "second_sweep_long": second_sweep_long,
            "second_sweep_short": second_sweep_short,
            "trap_markers": markers,
        }

    # Vectorized C-speed causal pivot precomputation
    w_len = 2 * order + 1
    sw_h = np.lib.stride_tricks.sliding_window_view(h, w_len)
    sw_l = np.lib.stride_tricks.sliding_window_view(l, w_len)
    c_h = h[order : n - order]
    c_l = l[order : n - order]
    piv_h_mask = (c_h >= np.max(sw_h, axis=1)) & (c_h > np.min(sw_h, axis=1)) & (
        (c_h > h[order - 1 : n - order - 1]) | (c_h > h[order + 1 : n - order + 1])
    )
    piv_l_mask = (c_l <= np.min(sw_l, axis=1)) & (c_l < np.max(sw_l, axis=1)) & (
        (c_l < l[order - 1 : n - order - 1]) | (c_l < l[order + 1 : n - order + 1])
    )
    atr_floor = np.maximum(atr, np.maximum(np.abs(c), 1.0) * 1e-4)

    pivot_highs: List[Tuple[int, float]] = []
    pivot_lows: List[Tuple[int, float]] = []
    active_eqh: Optional[Dict[str, Any]] = None
    active_eql: Optional[Dict[str, Any]] = None

    for i in range(2 * order, n):
        atr_i = float(atr_floor[i])
        p = i - order
        k_sw = p - order

        if piv_h_mask[k_sw]:
            p_px = float(h[p])
            tol_h = tol_mult * max(atr_i, float(atr[p]))
            for prev_idx, prev_px in reversed(pivot_highs):
                if (p - prev_idx) >= 3 and abs(p_px - prev_px) <= tol_h:
                    lvl = 0.5 * (prev_px + p_px)
                    active_eqh = {"level": lvl, "formed_idx": i, "swept": False, "sweep_idx": None}
                    markers.append({
                        "idx": i,
                        "time": int(ts[i]),
                        "price": round(lvl, 6),
                        "kind": "INDUCEMENT_TRAP",
                        "side": "SHORT",
                        "label": "INDUCEMENT_TRAP (EQH <=0.2*ATR)",
                        "detail": f"EQH Inducement Trap <= {tol_mult:.2f}*ATR @ {lvl:.4f} (wait 2nd sweep)",
                        "severity": "HIGH",
                    })
                    break
            pivot_highs.append((p, p_px))
            if len(pivot_highs) > 12:
                pivot_highs.pop(0)

        if piv_l_mask[k_sw]:
            p_px = float(l[p])
            tol_l = tol_mult * max(atr_i, float(atr[p]))
            for prev_idx, prev_px in reversed(pivot_lows):
                if (p - prev_idx) >= 3 and abs(p_px - prev_px) <= tol_l:
                    lvl = 0.5 * (prev_px + p_px)
                    active_eql = {"level": lvl, "formed_idx": i, "swept": False, "sweep_idx": None}
                    markers.append({
                        "idx": i,
                        "time": int(ts[i]),
                        "price": round(lvl, 6),
                        "kind": "INDUCEMENT_TRAP",
                        "side": "LONG",
                        "label": "INDUCEMENT_TRAP (EQL <=0.2*ATR)",
                        "detail": f"EQL Inducement Trap <= {tol_mult:.2f}*ATR @ {lvl:.4f} (wait 2nd sweep)",
                        "severity": "HIGH",
                    })
                    break
            pivot_lows.append((p, p_px))
            if len(pivot_lows) > 12:
                pivot_lows.pop(0)

        if active_eql is not None:
            lvl = float(active_eql["level"])
            if not active_eql["swept"] and i > active_eql["formed_idx"]:
                if float(l[i]) < lvl - 0.02 * atr_i and float(c[i]) >= lvl - 0.35 * atr_i:
                    active_eql["swept"] = True
                    active_eql["sweep_idx"] = i
                    second_sweep_long[i] = True
                elif float(c[i]) < lvl - 1.5 * atr_i:
                    active_eql = None
                elif lvl < float(c[i]) <= lvl + 2.2 * atr_i and float(c[i]) >= float(o[i]):
                    trap_long[i] = True
            elif active_eql["swept"] and active_eql["sweep_idx"] is not None:
                if (i - int(active_eql["sweep_idx"])) <= 8:
                    second_sweep_long[i] = True

        if active_eqh is not None:
            lvl = float(active_eqh["level"])
            if not active_eqh["swept"] and i > active_eqh["formed_idx"]:
                if float(h[i]) > lvl + 0.02 * atr_i and float(c[i]) <= lvl + 0.35 * atr_i:
                    active_eqh["swept"] = True
                    active_eqh["sweep_idx"] = i
                    second_sweep_short[i] = True
                elif float(c[i]) > lvl + 1.5 * atr_i:
                    active_eqh = None
                elif lvl - 2.2 * atr_i <= float(c[i]) < lvl and float(c[i]) <= float(o[i]):
                    trap_short[i] = True
            elif active_eqh["swept"] and active_eqh["sweep_idx"] is not None:
                if (i - int(active_eqh["sweep_idx"])) <= 8:
                    second_sweep_short[i] = True

    return {
        "inducement_trap_long": trap_long,
        "inducement_trap_short": trap_short,
        "second_sweep_long": second_sweep_long,
        "second_sweep_short": second_sweep_short,
        "trap_markers": markers[-24:],
    }


def detect_consolidation_second_move(
    df: pd.DataFrame,
    *,
    atr: Optional[np.ndarray] = None,
    box_window: int = 8,
    box_atr_mult: float = 1.5,
) -> Dict[str, Any]:
    """Detect tight boxes (<1.5*ATR): flag 1st breakout as FAKEOUT_SWEEP, trigger 2nd Move on opposite boundary break."""
    n = len(df)
    if n == 0:
        empty_b = np.zeros(0, dtype=bool)
        empty_f = np.zeros(0, dtype=np.float64)
        return {
            "fakeout_sweep": empty_b,
            "fakeout_suppress_long": empty_b,
            "fakeout_suppress_short": empty_b,
            "second_move_long": empty_b,
            "second_move_short": empty_b,
            "box_high": empty_f,
            "box_low": empty_f,
            "trap_markers": [],
        }

    h = np.nan_to_num(df["high"].astype(float).to_numpy(), nan=0.0, posinf=0.0, neginf=0.0)
    l = np.nan_to_num(df["low"].astype(float).to_numpy(), nan=0.0, posinf=0.0, neginf=0.0)
    c = np.nan_to_num(df["close"].astype(float).to_numpy(), nan=0.0, posinf=0.0, neginf=0.0)
    ts = _extract_timestamps_int64(df)

    if atr is None:
        if "atr_14" in df.columns:
            atr = np.nan_to_num(df["atr_14"].to_numpy(dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
        else:
            atr = _compute_atr14_array(h, l, c)

    w = max(4, int(box_window))
    fakeout_sweep = np.zeros(n, dtype=bool)
    fakeout_suppress_long = np.zeros(n, dtype=bool)
    fakeout_suppress_short = np.zeros(n, dtype=bool)
    second_move_long = np.zeros(n, dtype=bool)
    second_move_short = np.zeros(n, dtype=bool)
    box_high_arr = np.full(n, np.nan, dtype=np.float64)
    box_low_arr = np.full(n, np.nan, dtype=np.float64)
    markers: List[Dict[str, Any]] = []

    if n <= w:
        return {
            "fakeout_sweep": fakeout_sweep,
            "fakeout_suppress_long": fakeout_suppress_long,
            "fakeout_suppress_short": fakeout_suppress_short,
            "second_move_long": second_move_long,
            "second_move_short": second_move_short,
            "box_high": box_high_arr,
            "box_low": box_low_arr,
            "trap_markers": markers,
        }

    # Vectorized C-speed consolidation box computation for [i - w .. i - 1]
    win_hi_all = np.max(np.lib.stride_tricks.sliding_window_view(h[: n - 1], w), axis=1)
    win_lo_all = np.min(np.lib.stride_tricks.sliding_window_view(l[: n - 1], w), axis=1)
    win_rng_all = win_hi_all - win_lo_all
    atr_cur = np.maximum(atr[w:], np.maximum(np.abs(c[w:]), 1.0) * 1e-4)
    atr_prev_v = np.maximum(atr[w - 1 : n - 1], atr_cur)
    tight_mask = (win_rng_all > 1e-9) & (win_rng_all < float(box_atr_mult) * atr_prev_v)
    broke_up_v = tight_mask & (h[w:] > win_hi_all + 0.02 * atr_prev_v) & (c[w:] >= win_hi_all - 0.15 * win_rng_all)
    broke_dn_v = tight_mask & (l[w:] < win_lo_all - 0.02 * atr_prev_v) & (c[w:] <= win_lo_all + 0.15 * win_rng_all)
    cand_indices = np.flatnonzero(broke_up_v ^ broke_dn_v) + w

    state_end = w - 1
    for i_start in cand_indices:
        if i_start <= state_end:
            continue
        k0 = i_start - w
        b_hi = float(win_hi_all[k0])
        b_lo = float(win_lo_all[k0])
        fakeout_dir = "BULL" if broke_up_v[k0] else "BEAR"

        fakeout_sweep[i_start] = True
        box_high_arr[i_start] = b_hi
        box_low_arr[i_start] = b_lo
        if fakeout_dir == "BULL":
            fakeout_suppress_long[i_start] = True
            reentered = float(c[i_start]) <= b_hi
            markers.append({
                "idx": int(i_start),
                "time": int(ts[i_start]),
                "price": round(float(h[i_start]), 6),
                "kind": "FAKEOUT_SWEEP",
                "side": "LONG",
                "label": "FAKEOUT_SWEEP (Tight Box 1st Break Up)",
                "detail": f"Tight Box (<{box_atr_mult:.1f}*ATR) 1st Break Up above {b_hi:.4f}",
                "severity": "MEDIUM",
            })
        else:
            fakeout_suppress_short[i_start] = True
            reentered = float(c[i_start]) >= b_lo
            markers.append({
                "idx": int(i_start),
                "time": int(ts[i_start]),
                "price": round(float(l[i_start]), 6),
                "kind": "FAKEOUT_SWEEP",
                "side": "SHORT",
                "label": "FAKEOUT_SWEEP (Tight Box 1st Break Down)",
                "detail": f"Tight Box (<{box_atr_mult:.1f}*ATR) 1st Break Down below {b_lo:.4f}",
                "severity": "MEDIUM",
            })

        limit = min(n, i_start + 21)
        resolved_at = i_start
        for i in range(i_start + 1, limit):
            resolved_at = i
            age = i - i_start
            box_high_arr[i] = b_hi
            box_low_arr[i] = b_lo
            if fakeout_dir == "BULL":
                if age <= 3:
                    fakeout_suppress_long[i] = True
                if not reentered and float(l[i]) <= b_hi:
                    reentered = True
                if reentered and float(c[i]) < b_lo:
                    second_move_short[i] = True
                    break
            else:
                if age <= 3:
                    fakeout_suppress_short[i] = True
                if not reentered and float(h[i]) >= b_lo:
                    reentered = True
                if reentered and float(c[i]) > b_hi:
                    second_move_long[i] = True
                    break
        state_end = resolved_at

    return {
        "fakeout_sweep": fakeout_sweep,
        "fakeout_suppress_long": fakeout_suppress_long,
        "fakeout_suppress_short": fakeout_suppress_short,
        "second_move_long": second_move_long,
        "second_move_short": second_move_short,
        "box_high": box_high_arr,
        "box_low": box_low_arr,
        "trap_markers": markers[-24:],
    }


def detect_post_news_fast_sweep_slow_drift(
    df: pd.DataFrame,
    *,
    news_timestamps: Optional[Sequence[int]] = None,
    atr: Optional[np.ndarray] = None,
) -> Dict[str, Any]:
    """Suppress entries for 15m post Red Folder news, then detect 15m-45m opposite reversal Slow Drift."""
    n = len(df)
    if n == 0:
        empty_b = np.zeros(0, dtype=bool)
        return {
            "news_suppress": empty_b,
            "slow_drift_long": empty_b,
            "slow_drift_short": empty_b,
            "trap_markers": [],
        }

    ev_list = sorted(set(int(x) for x in news_timestamps)) if news_timestamps is not None else _load_cached_news_timestamps()
    if not ev_list:
        empty_b = np.zeros(n, dtype=bool)
        return {
            "news_suppress": empty_b,
            "slow_drift_long": empty_b,
            "slow_drift_short": empty_b,
            "trap_markers": [],
        }

    h = np.nan_to_num(df["high"].astype(float).to_numpy(), nan=0.0, posinf=0.0, neginf=0.0)
    l = np.nan_to_num(df["low"].astype(float).to_numpy(), nan=0.0, posinf=0.0, neginf=0.0)
    c = np.nan_to_num(df["close"].astype(float).to_numpy(), nan=0.0, posinf=0.0, neginf=0.0)
    o = np.nan_to_num(df["open"].astype(float).to_numpy(), nan=0.0, posinf=0.0, neginf=0.0)
    ts = _extract_timestamps_int64(df)

    news_suppress = np.zeros(n, dtype=bool)
    slow_drift_long = np.zeros(n, dtype=bool)
    slow_drift_short = np.zeros(n, dtype=bool)
    markers: List[Dict[str, Any]] = []

    ev_idx = 0
    num_ev = len(ev_list)
    active_ev: Optional[int] = None
    pre_close: float = float(c[0])
    spike_hi: float = float(h[0])
    spike_lo: float = float(l[0])
    spike_dir: int = 0
    drift_hi_ref: Optional[float] = None
    drift_lo_ref: Optional[float] = None
    drift_fired: bool = False

    for i in range(n):
        t_i = int(ts[i])
        while ev_idx < num_ev and ev_list[ev_idx] <= t_i:
            active_ev = ev_list[ev_idx]
            pre_close = float(c[max(0, i - 1)])
            spike_hi = float(h[i])
            spike_lo = float(l[i])
            spike_dir = 0
            drift_hi_ref = None
            drift_lo_ref = None
            drift_fired = False
            ev_idx += 1

        if active_ev is None:
            continue

        dt = t_i - active_ev
        if 0 <= dt <= 900:
            # First 15m post-news: Fast Sweep -> suppress all entries and measure spike direction
            news_suppress[i] = True
            spike_hi = max(spike_hi, float(h[i]))
            spike_lo = min(spike_lo, float(l[i]))
            up_exc = spike_hi - pre_close
            dn_exc = pre_close - spike_lo
            if up_exc > dn_exc:
                spike_dir = 1
            elif dn_exc > up_exc:
                spike_dir = -1
            drift_lo_ref = float(l[i]) if drift_lo_ref is None else min(drift_lo_ref, float(l[i]))
            drift_hi_ref = float(h[i]) if drift_hi_ref is None else max(drift_hi_ref, float(h[i]))
        elif 900 < dt <= 2700:
            # 15m-45m window: scan for reversal structure break opposite to initial news spike
            if i > 0:
                prev_low = float(np.min(l[max(0, i - 3) : i]))
                prev_high = float(np.max(h[max(0, i - 3) : i]))
                lo_trigger = prev_low if drift_lo_ref is None else max(prev_low, drift_lo_ref)
                hi_trigger = prev_high if drift_hi_ref is None else min(prev_high, drift_hi_ref)

                if spike_dir == 1 and not drift_fired and float(c[i]) < lo_trigger and float(c[i]) <= float(o[i]):
                    slow_drift_short[i] = True
                    drift_fired = True
                    markers.append({
                        "idx": i,
                        "time": t_i,
                        "price": round(float(c[i]), 6),
                        "kind": "POST_NEWS_DRIFT",
                        "side": "SHORT",
                        "label": "Fast Sweep Up -> Slow Drift Bear Reversal",
                        "severity": "MEDIUM",
                    })
                elif spike_dir == -1 and not drift_fired and float(c[i]) > hi_trigger and float(c[i]) >= float(o[i]):
                    slow_drift_long[i] = True
                    drift_fired = True
                    markers.append({
                        "idx": i,
                        "time": t_i,
                        "price": round(float(c[i]), 6),
                        "kind": "POST_NEWS_DRIFT",
                        "side": "LONG",
                        "label": "Fast Sweep Down -> Slow Drift Bull Reversal",
                        "severity": "MEDIUM",
                    })

    return {
        "news_suppress": news_suppress,
        "slow_drift_long": slow_drift_long,
        "slow_drift_short": slow_drift_short,
        "trap_markers": markers[-16:],
    }


def evaluate_entry_mode_gate(
    df: pd.DataFrame,
    idx: int,
    side: str,
    *,
    entry_mode: str = ENTRY_MODE_AGGRESSIVE,
    zone_low: Optional[float] = None,
    zone_high: Optional[float] = None,
    lookback: int = 4,
) -> bool:
    """Apply Dual Entry Mode check: 'aggressive' (Liquidation Close) vs 'conservative' (LTF Shift + Retest)."""
    mode = normalize_entry_mode(entry_mode)
    if mode == ENTRY_MODE_AGGRESSIVE:
        return True

    if idx < 3 or idx >= len(df):
        return False

    h = df["high"].astype(float).to_numpy()
    l = df["low"].astype(float).to_numpy()
    c = df["close"].astype(float).to_numpy()
    o = df["open"].astype(float).to_numpy()

    s_norm = str(side).upper()
    lb = max(2, min(int(lookback), idx))
    # Require LTF micro shift (prior bar broke micro swing or engulfed) + current bar retest into zone/midpoint
    if s_norm == "LONG":
        z_hi = float(zone_high) if zone_high is not None else float(np.max(h[idx - lb : idx]))
        z_lo = float(zone_low) if zone_low is not None else float(np.min(l[idx - lb : idx]))
        ltf_shift = float(np.max(c[idx - lb : idx])) > float(np.max(o[idx - lb : idx])) and float(c[idx]) > float(o[idx])
        retest_ok = float(l[idx]) <= z_hi and float(c[idx]) >= z_lo
        return bool(ltf_shift and retest_ok)

    if s_norm == "SHORT":
        z_hi = float(zone_high) if zone_high is not None else float(np.max(h[idx - lb : idx]))
        z_lo = float(zone_low) if zone_low is not None else float(np.min(l[idx - lb : idx]))
        ltf_shift = float(np.min(c[idx - lb : idx])) < float(np.min(o[idx - lb : idx])) and float(c[idx]) < float(o[idx])
        retest_ok = float(h[idx]) >= z_lo and float(c[idx]) <= z_hi
        return bool(ltf_shift and retest_ok)

    return True


def _enrich_causal_whale_arrays(fn: Any) -> Any:
    """Decorator adding Anti-Trap (Inducement, Consolidation 2nd Move, Post-News Drift) arrays to whale context."""
    def wrapper(
        df: pd.DataFrame,
        *,
        symbol: str = "ETHUSD",
        pivot_order: int = 3,
        eq_atr_mult: float = 0.15,
        sweep_vol_mult: float = 1.6,
        absorb_vol_mult: float = 1.8,
        news_timestamps: Optional[Sequence[int]] = None,
    ) -> Dict[str, Any]:
        ctx = fn(
            df,
            symbol=symbol,
            pivot_order=pivot_order,
            eq_atr_mult=eq_atr_mult,
            sweep_vol_mult=sweep_vol_mult,
            absorb_vol_mult=absorb_vol_mult,
        )
        atr = ctx.get("atr")
        ind_res = detect_first_mitigation_inducement_traps(df, atr=atr, pivot_order=pivot_order, eq_atr_mult=0.20)
        box_res = detect_consolidation_second_move(df, atr=atr, box_window=8, box_atr_mult=1.5)
        news_res = detect_post_news_fast_sweep_slow_drift(df, news_timestamps=news_timestamps, atr=atr)

        ctx["inducement_trap_long"] = ind_res["inducement_trap_long"]
        ctx["inducement_trap_short"] = ind_res["inducement_trap_short"]
        ctx["inducement_second_sweep_long"] = ind_res["second_sweep_long"]
        ctx["inducement_second_sweep_short"] = ind_res["second_sweep_short"]

        ctx["fakeout_sweep"] = box_res["fakeout_sweep"]
        ctx["fakeout_suppress_long"] = box_res["fakeout_suppress_long"]
        ctx["fakeout_suppress_short"] = box_res["fakeout_suppress_short"]
        ctx["second_move_long"] = box_res["second_move_long"]
        ctx["second_move_short"] = box_res["second_move_short"]
        ctx["consolidation_box_high"] = box_res["box_high"]
        ctx["consolidation_box_low"] = box_res["box_low"]

        ctx["news_suppress"] = news_res["news_suppress"]
        ctx["slow_drift_long"] = news_res["slow_drift_long"]
        ctx["slow_drift_short"] = news_res["slow_drift_short"]

        base_markers = list(ctx.get("trap_markers") or [])
        seen = {(int(m.get("idx", -1)), str(m.get("kind", ""))) for m in base_markers}
        for extra_list in (ind_res["trap_markers"], box_res["trap_markers"], news_res["trap_markers"]):
            for m in extra_list:
                key = (int(m.get("idx", -1)), str(m.get("kind", "")))
                if key not in seen:
                    seen.add(key)
                    base_markers.append(m)
        base_markers.sort(key=lambda m: int(m.get("idx", 0)))
        ctx["trap_markers"] = base_markers[-40:]
        return ctx

    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


@_enrich_causal_whale_arrays
def compute_causal_whale_arrays(
    df: pd.DataFrame,
    *,
    symbol: str = "ETHUSD",
    pivot_order: int = 3,
    eq_atr_mult: float = 0.15,
    sweep_vol_mult: float = 1.6,
    absorb_vol_mult: float = 1.8,
) -> Dict[str, Any]:
    """
    Vectorized + strictly causal (`[0..i]` only) per-bar whale telemetry so every
    downstream strategy remains bit-identical under `lookahead_audit.py`.
    """
    n = len(df)
    if n == 0:
        return {
            "n": 0,
            "timestamps": np.array([], dtype=np.int64),
            "atr14": np.array([], dtype=float),
            "vol_ma20": np.array([], dtype=float),
            "eq_high": np.array([], dtype=float),
            "eq_low": np.array([], dtype=float),
            "bull_sweep": np.zeros(0, dtype=bool),
            "bear_sweep": np.zeros(0, dtype=bool),
            "sweep_wick": np.array([], dtype=float),
            "absorb_bull": np.zeros(0, dtype=bool),
            "absorb_bear": np.zeros(0, dtype=bool),
            "inducement_bull": np.array([], dtype=float),
            "inducement_bear": np.array([], dtype=float),
            "liquidity_lines": [],
            "trap_markers": [],
            "inducement_levels": [],
            "session_extremes": [],
            "opposing_above": np.array([], dtype=float),
            "opposing_below": np.array([], dtype=float),
        }

    opens, highs, lows, closes, atr14, vol_ma20 = _compute_atr_volma(df)
    vols = (
        np.nan_to_num(df["volume"].to_numpy(dtype=float), nan=0.0)
        if "volume" in df.columns
        else np.ones(n, dtype=float)
    )
    ts_arr = (
        df["timestamp"].to_numpy(dtype=np.int64)
        if "timestamp" in df.columns
        else df.index.to_numpy(dtype=np.int64)
    )

    k = max(2, int(pivot_order))
    feat_sig = tuple(
        col for col in ("atr_14", "pdh", "pdl", "asia_high", "asia_low", "swing_high_20", "swing_low_20")
        if col in df.columns
    )
    cache_key = (
        str(symbol or "ETHUSD").upper(),
        n,
        int(ts_arr[0]),
        int(ts_arr[-1]),
        round(float(np.sum(highs)), 6),
        round(float(np.sum(lows)), 6),
        round(float(np.sum(closes)), 6),
        round(float(np.sum(vols)), 4),
        k,
        round(float(eq_atr_mult), 4),
        round(float(sweep_vol_mult), 4),
        round(float(absorb_vol_mult), 4),
        feat_sig,
    )
    cached_ctx = _WHALE_CTX_CACHE.get(cache_key)
    if cached_ctx is not None:
        return cached_ctx

    eq_high_arr = np.full(n, np.nan)
    eq_low_arr = np.full(n, np.nan)
    bull_sweep_arr = np.zeros(n, dtype=bool)
    bear_sweep_arr = np.zeros(n, dtype=bool)
    sweep_wick_arr = np.full(n, np.nan)
    absorb_bull_arr = np.zeros(n, dtype=bool)
    absorb_bear_arr = np.zeros(n, dtype=bool)
    ind_bull_arr = np.full(n, np.nan)
    ind_bear_arr = np.full(n, np.nan)
    opp_above_arr = np.full(n, np.nan)
    opp_below_arr = np.full(n, np.nan)

    # Vectorized causal pivot windows (`[c_idx - k .. i]` where `i = c_idx + k`)
    win_size = 2 * k + 1
    two_k = 2 * k
    roll_max_piv = pd.Series(highs).rolling(win_size, min_periods=win_size).max().to_numpy(dtype=float)
    roll_min_piv = pd.Series(lows).rolling(win_size, min_periods=win_size).min().to_numpy(dtype=float)
    piv_hi_mask = np.zeros(n, dtype=bool)
    piv_lo_mask = np.zeros(n, dtype=bool)
    if n > two_k:
        piv_hi_mask[two_k:] = highs[k : n - k] >= roll_max_piv[two_k:] - 1e-12
        piv_lo_mask[two_k:] = lows[k : n - k] <= roll_min_piv[two_k:] + 1e-12

    # Vectorized Whale Absorption & sweep volume masks
    candle_rng = highs - lows
    body_abs = np.abs(closes - opens)
    raw_absorb_mask = (
        (candle_rng > 1e-9)
        & (vols >= absorb_vol_mult * vol_ma20)
        & (body_abs <= 0.30 * candle_rng)
    )
    vol_sweep_mask = vols >= sweep_vol_mult * vol_ma20

    # Prior session / 20-bar swings (strictly shifted by 1 bar -> causal)
    pdh_col = df["pdh"].to_numpy(dtype=float) if "pdh" in df.columns else np.full(n, np.nan)
    pdl_col = df["pdl"].to_numpy(dtype=float) if "pdl" in df.columns else np.full(n, np.nan)
    asia_hi_col = df["asia_high"].to_numpy(dtype=float) if "asia_high" in df.columns else np.full(n, np.nan)
    asia_lo_col = df["asia_low"].to_numpy(dtype=float) if "asia_low" in df.columns else np.full(n, np.nan)
    sw_hi_20 = (
        df["swing_high_20"].to_numpy(dtype=float)
        if "swing_high_20" in df.columns
        else pd.Series(highs).rolling(20, min_periods=5).max().shift(1).to_numpy(dtype=float)
    )
    sw_lo_20 = (
        df["swing_low_20"].to_numpy(dtype=float)
        if "swing_low_20" in df.columns
        else pd.Series(lows).rolling(20, min_periods=5).min().shift(1).to_numpy(dtype=float)
    )

    pivot_highs: List[Dict[str, Any]] = []
    pivot_lows: List[Dict[str, Any]] = []
    eq_pools_all: List[Dict[str, Any]] = []
    active_eqh: List[Dict[str, Any]] = []
    active_eql: List[Dict[str, Any]] = []
    trap_markers: List[Dict[str, Any]] = []
    inducement_levels: List[Dict[str, Any]] = []
    seen_idm_keys: set[Tuple[str, int]] = set()

    seen_eqh_keys: set[Tuple[int, int]] = set()
    seen_eql_keys: set[Tuple[int, int]] = set()

    for i in range(n):
        c_i = float(closes[i])
        h_i = float(highs[i])
        l_i = float(lows[i])
        atr_i = float(atr14[i])
        ts_i = int(ts_arr[i])
        tol = eq_atr_mult * atr_i

        # 1. Confirm causal pivot at c_idx = i - k using vectorized mask on [0..i]
        if i >= two_k:
            c_idx = i - k
            if piv_hi_mask[i]:
                cand_hi = float(highs[c_idx])
                for prev in reversed(pivot_highs[-10:]):
                    gap = c_idx - prev["idx"]
                    if gap < 3 or gap > 80:
                        continue
                    if abs(cand_hi - prev["price"]) <= tol:
                        key_pair = (prev["idx"], c_idx)
                        if key_pair not in seen_eqh_keys:
                            seen_eqh_keys.add(key_pair)
                            lvl = 0.5 * (cand_hi + prev["price"])
                            pool = {
                                "id": f"eqh_{prev['idx']}_{c_idx}",
                                "kind": "EQH",
                                "label": "$$$ EQH",
                                "side": "BEARISH",
                                "price": round(lvl, 6),
                                "t1": int(ts_arr[prev["idx"]]),
                                "pivot2_time": int(ts_arr[c_idx]),
                                "t2": ts_i,
                                "confirmed_idx": i,
                                "swept": False,
                                "swept_idx": None,
                                "swept_time": None,
                                "detail": f"Equal Highs (<= {eq_atr_mult}*ATR(14))",
                            }
                            eq_pools_all.append(pool)
                            active_eqh.append(pool)
                            if len(active_eqh) > 16:
                                active_eqh = active_eqh[-16:]
                        break
                pivot_highs.append({"idx": c_idx, "price": cand_hi, "ts": int(ts_arr[c_idx])})
                if len(pivot_highs) > 40:
                    pivot_highs = pivot_highs[-40:]

            if piv_lo_mask[i]:
                cand_lo = float(lows[c_idx])
                for prev in reversed(pivot_lows[-10:]):
                    gap = c_idx - prev["idx"]
                    if gap < 3 or gap > 80:
                        continue
                    if abs(cand_lo - prev["price"]) <= tol:
                        key_pair = (prev["idx"], c_idx)
                        if key_pair not in seen_eql_keys:
                            seen_eql_keys.add(key_pair)
                            lvl = 0.5 * (cand_lo + prev["price"])
                            pool = {
                                "id": f"eql_{prev['idx']}_{c_idx}",
                                "kind": "EQL",
                                "label": "$$$ EQL",
                                "side": "BULLISH",
                                "price": round(lvl, 6),
                                "t1": int(ts_arr[prev["idx"]]),
                                "pivot2_time": int(ts_arr[c_idx]),
                                "t2": ts_i,
                                "confirmed_idx": i,
                                "swept": False,
                                "swept_idx": None,
                                "swept_time": None,
                                "detail": f"Equal Lows (<= {eq_atr_mult}*ATR(14))",
                            }
                            eq_pools_all.append(pool)
                            active_eql.append(pool)
                            if len(active_eql) > 16:
                                active_eql = active_eql[-16:]
                        break
                pivot_lows.append({"idx": c_idx, "price": cand_lo, "ts": int(ts_arr[c_idx])})
                if len(pivot_lows) > 40:
                    pivot_lows = pivot_lows[-40:]

        if len(eq_pools_all) > 64:
            eq_pools_all = eq_pools_all[-64:]

        # 2. Track internal inducement pools ($) sitting right before major swing extremes
        if pivot_lows:
            sw_l = float(sw_lo_20[i])
            if math.isfinite(sw_l):
                latest_pl_rec = pivot_lows[-1]
                latest_pl = latest_pl_rec["price"]
                if sw_l < latest_pl <= sw_l + 1.5 * atr_i:
                    ind_bull_arr[i] = latest_pl
                    pl_ts = int(latest_pl_rec["ts"])
                    if ("BULLISH", pl_ts) not in seen_idm_keys:
                        seen_idm_keys.add(("BULLISH", pl_ts))
                        inducement_levels.append({
                            "id": f"idm_bull_{pl_ts}",
                            "side": "BULLISH",
                            "label": "$ Inducement Low",
                            "price": round(float(latest_pl), 4),
                            "t1": pl_ts,
                            "t2": ts_i,
                            "confirmed_idx": i,
                            "swept": False,
                            "swept_idx": None,
                            "swept_time": None,
                            "detail": "Internal Bullish Inducement ahead of swing low (<= 1.5*ATR)",
                        })
        if pivot_highs:
            sw_h = float(sw_hi_20[i])
            if math.isfinite(sw_h):
                latest_ph_rec = pivot_highs[-1]
                latest_ph = latest_ph_rec["price"]
                if sw_h - 1.5 * atr_i <= latest_ph < sw_h:
                    ind_bear_arr[i] = latest_ph
                    ph_ts = int(latest_ph_rec["ts"])
                    if ("BEARISH", ph_ts) not in seen_idm_keys:
                        seen_idm_keys.add(("BEARISH", ph_ts))
                        inducement_levels.append({
                            "id": f"idm_bear_{ph_ts}",
                            "side": "BEARISH",
                            "label": "$ Inducement High",
                            "price": round(float(latest_ph), 4),
                            "t1": ph_ts,
                            "t2": ts_i,
                            "confirmed_idx": i,
                            "swept": False,
                            "swept_idx": None,
                            "swept_time": None,
                            "detail": "Internal Bearish Inducement ahead of swing high (<= 1.5*ATR)",
                        })

        for idm_item in inducement_levels:
            if not idm_item["swept"] and i > int(idm_item["confirmed_idx"]):
                idm_px = float(idm_item["price"])
                if idm_item["side"] == "BULLISH" and l_i < idm_px:
                    idm_item["swept"] = True
                    idm_item["swept_idx"] = i
                    idm_item["swept_time"] = ts_i
                    idm_item["t2"] = ts_i
                elif idm_item["side"] == "BEARISH" and h_i > idm_px:
                    idm_item["swept"] = True
                    idm_item["swept_idx"] = i
                    idm_item["swept_time"] = ts_i
                    idm_item["t2"] = ts_i
                else:
                    idm_item["t2"] = ts_i

        # Update active unswept EQH / EQL pools + detect Two-Sided Sweeps
        vol_sweep_ok = bool(vol_sweep_mask[i])
        best_eqh: Optional[float] = None
        best_eql: Optional[float] = None
        swept_bull_lvl: Optional[float] = None
        swept_bear_lvl: Optional[float] = None

        if active_eqh:
            next_eqh: List[Dict[str, Any]] = []
            for p in active_eqh:
                p_px = float(p["price"])
                if i > p["confirmed_idx"]:
                    if h_i > p_px and c_i < p_px and vol_sweep_ok:
                        p["swept"] = True
                        p["swept_idx"] = i
                        p["swept_time"] = ts_i
                        p["t2"] = ts_i
                        swept_bear_lvl = p_px
                        continue
                    if c_i > p_px + 0.15 * atr_i:
                        p["swept"] = True
                        p["swept_idx"] = i
                        p["swept_time"] = ts_i
                        p["t2"] = ts_i
                        continue
                    p["t2"] = ts_i
                    if p_px >= c_i - 0.35 * atr_i:
                        if best_eqh is None or abs(p_px - c_i) < abs(best_eqh - c_i):
                            best_eqh = p_px
                next_eqh.append(p)
            active_eqh = next_eqh

        if active_eql:
            next_eql: List[Dict[str, Any]] = []
            for p in active_eql:
                p_px = float(p["price"])
                if i > p["confirmed_idx"]:
                    if l_i < p_px and c_i > p_px and vol_sweep_ok:
                        p["swept"] = True
                        p["swept_idx"] = i
                        p["swept_time"] = ts_i
                        p["t2"] = ts_i
                        swept_bull_lvl = p_px
                        continue
                    if c_i < p_px - 0.15 * atr_i:
                        p["swept"] = True
                        p["swept_idx"] = i
                        p["swept_time"] = ts_i
                        p["t2"] = ts_i
                        continue
                    p["t2"] = ts_i
                    if p_px <= c_i + 0.35 * atr_i:
                        if best_eql is None or abs(p_px - c_i) < abs(best_eql - c_i):
                            best_eql = p_px
                next_eql.append(p)
            active_eql = next_eql

        if best_eqh is not None:
            eq_high_arr[i] = best_eqh
        if best_eql is not None:
            eq_low_arr[i] = best_eql

        is_abs = bool(raw_absorb_mask[i])
        if vol_sweep_ok or is_abs or i == n - 1:
            up_levels: List[float] = []
            dn_levels: List[float] = []
            for arr_val in (float(sw_hi_20[i]), float(pdh_col[i]), float(asia_hi_col[i])):
                if math.isfinite(arr_val) and arr_val > c_i - 2.0 * atr_i:
                    up_levels.append(arr_val)
            for arr_val in (float(sw_lo_20[i]), float(pdl_col[i]), float(asia_lo_col[i])):
                if math.isfinite(arr_val) and arr_val > 0 and arr_val < c_i + 2.0 * atr_i:
                    dn_levels.append(arr_val)
            if best_eqh is not None:
                up_levels.append(best_eqh)
            if best_eql is not None:
                dn_levels.append(best_eql)

            if vol_sweep_ok:
                if swept_bull_lvl is None:
                    ind_b = float(ind_bull_arr[i])
                    cands_b = dn_levels + ([ind_b] if math.isfinite(ind_b) else [])
                    for ref_lvl in cands_b:
                        if l_i < ref_lvl and c_i > ref_lvl:
                            swept_bull_lvl = ref_lvl
                            break
                if swept_bear_lvl is None:
                    ind_s = float(ind_bear_arr[i])
                    cands_s = up_levels + ([ind_s] if math.isfinite(ind_s) else [])
                    for ref_lvl in cands_s:
                        if h_i > ref_lvl and c_i < ref_lvl:
                            swept_bear_lvl = ref_lvl
                            break

            opp_up = math.inf
            up_thresh = c_i + 0.25 * atr_i
            for u in up_levels:
                if up_thresh < u < opp_up:
                    opp_up = u
            if opp_up < math.inf:
                opp_above_arr[i] = opp_up

            opp_dn = 0.0
            dn_thresh = c_i - 0.25 * atr_i
            for d_lvl in dn_levels:
                if opp_dn < d_lvl < dn_thresh:
                    opp_dn = d_lvl
            if opp_dn > 0.0:
                opp_below_arr[i] = opp_dn

            if is_abs:
                o_i = float(opens[i])
                v_i = float(vols[i])
                vma_i = float(vol_ma20[i])
                near_round = is_near_round_number(c_i, atr_i, symbol=symbol, tol_atr=0.45) is not None
                near_sup = any(abs(l_i - ref) <= 0.55 * atr_i for ref in dn_levels)
                near_res = any(abs(h_i - ref) <= 0.55 * atr_i for ref in up_levels)
                if near_sup or near_res or near_round:
                    lower_wick = max(0.0, min(o_i, c_i) - l_i)
                    upper_wick = max(0.0, h_i - max(o_i, c_i))
                    if lower_wick > upper_wick * 1.2:
                        is_buy_abs = True
                    elif upper_wick > lower_wick * 1.2:
                        is_buy_abs = False
                    else:
                        is_buy_abs = near_sup or (not near_res and c_i >= o_i)
                    if is_buy_abs:
                        absorb_bull_arr[i] = True
                        trap_markers.append({
                            "time": ts_i,
                            "kind": "ABSORB",
                            "side": "BULLISH",
                            "price": round(l_i, 4),
                            "vol_ratio": round(v_i / max(vma_i, 1e-9), 2),
                            "label": "ABSORB",
                            "detail": f"Whale buy absorption ({v_i / max(vma_i, 1e-9):.1f}x Vol)",
                        })
                    else:
                        absorb_bear_arr[i] = True
                        trap_markers.append({
                            "time": ts_i,
                            "kind": "ABSORB",
                            "side": "BEARISH",
                            "price": round(h_i, 4),
                            "vol_ratio": round(v_i / max(vma_i, 1e-9), 2),
                            "label": "ABSORB",
                            "detail": f"Whale sell absorption ({v_i / max(vma_i, 1e-9):.1f}x Vol)",
                        })

        if swept_bull_lvl is not None:
            v_i = float(vols[i])
            vma_i = float(vol_ma20[i])
            bull_sweep_arr[i] = True
            sweep_wick_arr[i] = l_i
            trap_markers.append({
                "time": ts_i,
                "kind": "SWEPT",
                "side": "BULLISH",
                "price": round(l_i, 4),
                "swept_level": round(swept_bull_lvl, 4),
                "vol_ratio": round(v_i / max(vma_i, 1e-9), 2),
                "label": "SWEPT",
                "detail": f"Bull sweep below {swept_bull_lvl:.2f} ({v_i / max(vma_i, 1e-9):.1f}x Vol)",
            })

        if swept_bear_lvl is not None:
            v_i = float(vols[i])
            vma_i = float(vol_ma20[i])
            bear_sweep_arr[i] = True
            if not np.isfinite(sweep_wick_arr[i]):
                sweep_wick_arr[i] = h_i
            trap_markers.append({
                "time": ts_i,
                "kind": "SWEPT",
                "side": "BEARISH",
                "price": round(h_i, 4),
                "swept_level": round(swept_bear_lvl, 4),
                "vol_ratio": round(v_i / max(vma_i, 1e-9), 2),
                "label": "SWEPT",
                "detail": f"Bear sweep above {swept_bear_lvl:.2f} ({v_i / max(vma_i, 1e-9):.1f}x Vol)",
            })

    # Keep most recent active/swept internal inducement levels (always preserve active tails)
    active_idm = [x for x in inducement_levels if not x["swept"]]
    swept_idm = [x for x in inducement_levels if x["swept"]]
    inducement_levels = (swept_idm[-6:] + active_idm[-6:])[-12:]

    # Latest session extremes snapshot
    session_extremes: List[Dict[str, Any]] = []
    for col_arr, lbl, side_lbl in (
        (pdh_col, "PDH $$$", "BEARISH"),
        (pdl_col, "PDL $$$", "BULLISH"),
        (asia_hi_col, "Asia High $$$", "BEARISH"),
        (asia_lo_col, "Asia Low $$$", "BULLISH"),
    ):
        v = _clean_float(col_arr[-1])
        if v is not None and v > 0:
            session_extremes.append({"label": lbl, "price": round(v, 4), "side": side_lbl})

    out_ctx = {
        "n": n,
        "timestamps": ts_arr,
        "atr14": atr14,
        "vol_ma20": vol_ma20,
        "eq_high": eq_high_arr,
        "eq_low": eq_low_arr,
        "bull_sweep": bull_sweep_arr,
        "bear_sweep": bear_sweep_arr,
        "sweep_wick": sweep_wick_arr,
        "absorb_bull": absorb_bull_arr,
        "absorb_bear": absorb_bear_arr,
        "inducement_bull": ind_bull_arr,
        "inducement_bear": ind_bear_arr,
        "liquidity_lines": eq_pools_all[-16:],
        "trap_markers": trap_markers[-36:],
        "inducement_levels": inducement_levels,
        "session_extremes": session_extremes,
        "opposing_above": opp_above_arr,
        "opposing_below": opp_below_arr,
    }
    if len(_WHALE_CTX_CACHE) >= 32:
        _WHALE_CTX_CACHE.pop(next(iter(_WHALE_CTX_CACHE)))
    _WHALE_CTX_CACHE[cache_key] = out_ctx
    return out_ctx


def _lookup_prev_open_interest_sqlite(
    symbol: str,
    *,
    db_path: Optional[Path] = None,
) -> Optional[float]:
    db_file = Path(db_path) if db_path is not None else Path(cfg["data"]["sqlite_db"])
    if not db_file.exists():
        return None
    try:
        with sqlite3.connect(db_file) as conn:
            rows = conn.execute(
                """SELECT open_interest FROM ticker_snapshots
                   WHERE symbol=? AND open_interest IS NOT NULL AND open_interest > 0
                   ORDER BY ts DESC LIMIT 6""",
                (symbol.upper(),),
            ).fetchall()
        vals = [float(r[0]) for r in rows if r and _clean_float(r[0]) and float(r[0]) > 0]
        if len(vals) >= 2:
            # Skip index 0 (newest) vs median/mean of slightly older snapshots
            return float(np.median(vals[1:]))
    except Exception:
        return None
    return None


def evaluate_crowd_squeeze_guard(
    *,
    symbol: str,
    close_price: float,
    atr14: float,
    open_interest: Optional[float] = None,
    prev_open_interest: Optional[float] = None,
    funding_rate: Optional[float] = None,
    oi_rising: Optional[bool] = None,
    resistance_levels: Sequence[float] = (),
    support_levels: Sequence[float] = (),
    ticker: Optional[Dict[str, Any]] = None,
    df: Optional[pd.DataFrame] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Evaluate Delta Exchange `open_interest` and `funding_rate` crowd leverage:
      - `LONG_SQUEEZE_RISK`: `funding_rate > 0.0003` + rising OI near resistance
      - `SHORT_SQUEEZE_RISK`: `funding_rate < -0.0003` + rising OI near support
    """
    tkr = ticker or {}
    sym = str(symbol or "ETHUSD").upper()
    fr = _clean_float(
        funding_rate
        if funding_rate is not None
        else (tkr.get("funding_rate") if tkr else (df["funding_rate"].iloc[-1] if df is not None and not df.empty and "funding_rate" in df.columns else 0.0)),
        0.0,
    ) or 0.0
    oi_now = _clean_float(
        open_interest
        if open_interest is not None
        else (tkr.get("open_interest") if tkr else (df["open_interest"].iloc[-1] if df is not None and not df.empty and "open_interest" in df.columns else 0.0)),
        0.0,
    ) or 0.0

    # Determine whether Open Interest is rising
    oi_prev = _clean_float(prev_open_interest)
    if oi_prev is None and tkr and _clean_float(tkr.get("prev_open_interest")) is not None:
        oi_prev = _clean_float(tkr.get("prev_open_interest"))
    if oi_prev is None and df is not None and len(df) >= 2 and "open_interest" in df.columns:
        prev_slice = df["open_interest"].iloc[-min(len(df), 6) : -1].dropna()
        if not prev_slice.empty:
            oi_prev = _clean_float(prev_slice.mean())
    if oi_prev is None and oi_now > 0:
        oi_prev = _lookup_prev_open_interest_sqlite(sym, db_path=db_path)

    if oi_rising is not None:
        is_oi_rising = bool(oi_rising)
    elif oi_prev is not None and oi_prev > 0 and oi_now > 0:
        is_oi_rising = oi_now > oi_prev
    elif tkr and _clean_float(tkr.get("oi_change_pct")) is not None:
        is_oi_rising = float(tkr["oi_change_pct"]) > 0.0
    else:
        is_oi_rising = False

    cp = float(close_price or 0.0)
    a = max(float(atr14 or 0.0), cp * 0.002, 1e-6)
    res_cands = [float(r) for r in resistance_levels if _clean_float(r) is not None and float(r) > 0]
    sup_cands = [float(s) for s in support_levels if _clean_float(s) is not None and float(s) > 0]

    at_resistance = any((r - 0.85 * a) <= cp <= (r + 0.35 * a) for r in res_cands)
    at_support = any((s - 0.35 * a) <= cp <= (s + 0.85 * a) for s in sup_cands)

    flag = "BALANCED"
    bias_vote = 0
    detail = f"Funding {fr * 100:.3f}% · OI {'Rising' if is_oi_rising else 'Steady'}"

    if fr > 0.0003 and is_oi_rising and at_resistance:
        flag = "LONG_SQUEEZE_RISK"
        bias_vote = -1
        detail = f"Longs crowded at resistance (Fund {fr:+.5f}, Rising OI)"
    elif fr < -0.0003 and is_oi_rising and at_support:
        flag = "SHORT_SQUEEZE_RISK"
        bias_vote = 1
        detail = f"Shorts crowded at support (Fund {fr:+.5f}, Rising OI)"

    return {
        "flag": flag,
        "bias_vote": bias_vote,
        "funding_rate": round(fr, 6),
        "open_interest": round(oi_now, 2),
        "prev_open_interest": round(oi_prev, 2) if oi_prev is not None else None,
        "oi_rising": bool(is_oi_rising),
        "at_resistance": bool(at_resistance),
        "at_support": bool(at_support),
        "detail": detail,
    }


def compute_whale_shield_stop(
    *,
    entry: float,
    side: Literal["LONG", "SHORT"],
    atr: float,
    base_sl: Optional[float] = None,
    sweep_wick_extreme: Optional[float] = None,
    equal_levels: Sequence[float] = (),
    symbol: str = "ETHUSD",
) -> Dict[str, Any]:
    """
    Whale-Proof Stop-Loss Shield:
      1. Place structural SL beyond `sweep_wick_extreme ± 0.25 * ATR(14)` when available.
      2. Nudge SL out of any `0.15 * ATR(14)` trap zone around psychological round numbers
         or `$$$` Equal Highs / Equal Lows.
    """
    ep = float(entry)
    a = max(float(atr), ep * 0.002, 1e-6)
    sl_val = float(base_sl) if (base_sl is not None and math.isfinite(float(base_sl)) and float(base_sl) > 0) else (
        ep - 1.5 * a if side == "LONG" else ep + 1.5 * a
    )

    wick = _clean_float(sweep_wick_extreme)
    wick_anchored = False
    max_shield_dist = max(2.4 * a, abs(ep - sl_val) + 0.45 * a)

    if side == "LONG":
        if wick is not None and 0 < wick < ep:
            target_wick_sl = max(ep * 0.01, wick - 0.25 * a)
            if (ep - target_wick_sl) <= max_shield_dist:
                sl_val = min(sl_val, target_wick_sl) if abs(ep - sl_val) <= max_shield_dist else target_wick_sl
                wick_anchored = True
        sl_val = min(sl_val, ep - 0.45 * a)
    else:
        if wick is not None and wick > ep:
            target_wick_sl = wick + 0.25 * a
            if (target_wick_sl - ep) <= max_shield_dist:
                sl_val = max(sl_val, target_wick_sl) if abs(sl_val - ep) <= max_shield_dist else target_wick_sl
                wick_anchored = True
        sl_val = max(sl_val, ep + 0.45 * a)

    # Check trap levels (O(1) round numbers + Equal Highs / Equal Lows) within 0.15*ATR(14)
    trap_tol = 0.15 * a
    nudge_reasons: List[str] = []
    major_step, minor_step = scaled_round_steps(sl_val, symbol=symbol)
    trap_pairs: List[Tuple[float, str]] = []
    seen_tpx: set[float] = set()
    for step in (major_step, minor_step):
        cand_r = round(round(sl_val / step) * step, 6)
        if cand_r > 0 and cand_r not in seen_tpx:
            seen_tpx.add(cand_r)
            trap_pairs.append((cand_r, f"Round {cand_r:g}"))
    if equal_levels:
        for lvl in equal_levels:
            eq = _clean_float(lvl)
            if eq is not None and eq > 0:
                trap_pairs.append((eq, "Equal H/L"))

    for trap_px, trap_tag in trap_pairs:
        if abs(sl_val - trap_px) <= trap_tol:
            if side == "LONG":
                nudged = max(ep * 0.01, trap_px - 0.20 * a)
                if nudged < sl_val and (ep - nudged) <= max_shield_dist * 1.15:
                    sl_val = nudged
                    nudge_reasons.append(trap_tag)
            else:
                nudged = trap_px + 0.20 * a
                if nudged > sl_val and (nudged - ep) <= max_shield_dist * 1.15:
                    sl_val = nudged
                    nudge_reasons.append(trap_tag)

    return {
        "stop_loss": round(max(0.0001, sl_val), 4),
        "wick_anchored": wick_anchored,
        "nudged": bool(nudge_reasons),
        "nudge_reasons": nudge_reasons[:3],
    }


def apply_whale_trap_filter_and_shield(
    signals: List[Any],
    df_feat: pd.DataFrame,
    *,
    symbol: str = "ETHUSD",
    whale_ctx: Optional[Dict[str, Any]] = None,
    block_pre_sweep_traps: bool = True,
) -> List[Any]:
    """
    Apply causal Pre-Sweep Trap Filter & Whale-Proof SL Shield across generated TradeSignals:
      - Penalizes / blocks raw breakout entries directly into un-swept `$$$` Equal H/L
        when there is no recent liquidity sweep (`<= 4 bars`).
      - Boosts alpha score (`+8`) when signal fires *after* a confirmed sweep or absorption.
      - Places Stop-Losses via `compute_whale_shield_stop` (`sweep_wick_extreme ± 0.25*ATR`
        and outside `0.15*ATR` trap zones around round numbers / Equal H/L).
    """
    if not signals or df_feat.empty:
        return list(signals)

    ctx = whale_ctx if whale_ctx is not None else compute_causal_whale_arrays(df_feat, symbol=symbol)
    n = int(ctx["n"])
    if n == 0:
        return list(signals)

    ts_map = {int(t): idx for idx, t in enumerate(ctx["timestamps"])}
    atr_arr = ctx["atr14"]
    eq_hi_arr = ctx["eq_high"]
    eq_lo_arr = ctx["eq_low"]
    b_sw = ctx["bull_sweep"]
    s_sw = ctx["bear_sweep"]
    sw_wick = ctx["sweep_wick"]
    abs_b = ctx["absorb_bull"]
    abs_s = ctx["absorb_bear"]

    closes = np.nan_to_num(df_feat["close"].to_numpy(dtype=float), nan=0.0)
    feat_b_sw = df_feat["bull_sweep"].to_numpy(dtype=bool) if "bull_sweep" in df_feat.columns else np.zeros(n, dtype=bool)
    feat_s_sw = df_feat["bear_sweep"].to_numpy(dtype=bool) if "bear_sweep" in df_feat.columns else np.zeros(n, dtype=bool)

    protected: List[Any] = []
    for sig in signals:
        idx = ts_map.get(int(sig.timestamp))
        if idx is None or idx >= n:
            protected.append(sig)
            continue

        a_i = float(atr_arr[idx])
        ep = float(sig.entry_price)
        meta = dict(getattr(sig, "metadata", None) or {})
        win_lo = max(0, idx - 4)

        if sig.side == "LONG":
            recent_sweep = bool(np.any(b_sw[win_lo : idx + 1]) or np.any(feat_b_sw[win_lo : idx + 1]))
            recent_abs = bool(np.any(abs_b[win_lo : idx + 1]))
            eqh = _clean_float(eq_hi_arr[idx])
            raw_eqh_trap = (
                eqh is not None
                and not recent_sweep
                and not recent_abs
                and abs(eqh - closes[idx]) <= 0.35 * a_i
                and closes[idx] <= eqh + 0.10 * a_i
                and "Sweep" not in str(sig.reason)
                and "RP" not in str(sig.reason)
            )
            if raw_eqh_trap and block_pre_sweep_traps:
                continue

            wick_candidates = [
                float(sw_wick[k_idx])
                for k_idx in range(win_lo, idx + 1)
                if b_sw[k_idx] and np.isfinite(sw_wick[k_idx]) and sw_wick[k_idx] < ep
            ]
            wick_ext = min(wick_candidates) if wick_candidates else _clean_float(
                meta.get("sweep_wick_extreme") or meta.get("rp_wick_tip")
            )
            eq_list = [lvl for lvl in (_clean_float(eq_lo_arr[idx]),) if lvl is not None]
            shield = compute_whale_shield_stop(
                entry=ep,
                side="LONG",
                atr=a_i,
                base_sl=float(sig.stop_loss),
                sweep_wick_extreme=wick_ext,
                equal_levels=eq_list,
                symbol=symbol,
            )
        else:
            recent_sweep = bool(np.any(s_sw[win_lo : idx + 1]) or np.any(feat_s_sw[win_lo : idx + 1]))
            recent_abs = bool(np.any(abs_s[win_lo : idx + 1]))
            eql = _clean_float(eq_lo_arr[idx])
            raw_eql_trap = (
                eql is not None
                and not recent_sweep
                and not recent_abs
                and abs(closes[idx] - eql) <= 0.35 * a_i
                and closes[idx] >= eql - 0.10 * a_i
                and "Sweep" not in str(sig.reason)
                and "RP" not in str(sig.reason)
            )
            if raw_eql_trap and block_pre_sweep_traps:
                continue

            wick_candidates = [
                float(sw_wick[k_idx])
                for k_idx in range(win_lo, idx + 1)
                if s_sw[k_idx] and np.isfinite(sw_wick[k_idx]) and sw_wick[k_idx] > ep
            ]
            wick_ext = max(wick_candidates) if wick_candidates else _clean_float(
                meta.get("sweep_wick_extreme") or meta.get("rp_wick_tip")
            )
            eq_list = [lvl for lvl in (_clean_float(eq_hi_arr[idx]),) if lvl is not None]
            shield = compute_whale_shield_stop(
                entry=ep,
                side="SHORT",
                atr=a_i,
                base_sl=float(sig.stop_loss),
                sweep_wick_extreme=wick_ext,
                equal_levels=eq_list,
                symbol=symbol,
            )

        new_sl = float(shield["stop_loss"])
        new_risk = abs(ep - new_sl)
        tp = float(sig.take_profit)
        new_rr = round(abs(tp - ep) / max(new_risk, 1e-9), 2) if new_risk > 0 else float(sig.risk_reward)

        delta_score = 8 if (recent_sweep or recent_abs) else 0
        new_alpha = int(np.clip(int(sig.alpha_score) + delta_score, 0, 100))

        if "rp_invalid_sl" in meta:
            meta["rp_invalid_sl"] = new_sl
        meta["whale_shield"] = {
            "wick_anchored": shield["wick_anchored"],
            "nudged_from_trap": shield["nudged"],
            "nudge_reasons": shield["nudge_reasons"],
            "post_sweep_boost": delta_score > 0,
        }
        if is_dataclass(sig):
            protected.append(
                replace(
                    sig,
                    stop_loss=new_sl,
                    risk_reward=new_rr,
                    alpha_score=new_alpha,
                    metadata=meta,
                )
            )
        else:
            sig_cls = type(sig)
            sig_dict = sig.to_dict() if hasattr(sig, "to_dict") else dict(sig.__dict__)
            sig_dict["stop_loss"] = new_sl
            sig_dict["risk_reward"] = new_rr
            sig_dict["alpha_score"] = new_alpha
            sig_dict["metadata"] = meta
            protected.append(sig_cls(**sig_dict))

    return protected


_base_apply_whale_trap_filter_and_shield = apply_whale_trap_filter_and_shield


def apply_whale_trap_filter_and_shield(
    signals: List[Any],
    df_feat: pd.DataFrame,
    *,
    symbol: str = "ETHUSD",
    whale_ctx: Optional[Dict[str, Any]] = None,
    block_pre_sweep_traps: bool = True,
    anti_trap_enabled: bool = True,
    entry_mode: str = ENTRY_MODE_AGGRESSIVE,
    news_timestamps: Optional[Sequence[int]] = None,
) -> List[Any]:
    """Apply legacy EQH/EQL + Institutional Anti-Trap (Inducement, Consolidation 2nd Move, Post-News Drift) and Entry Mode."""
    if df_feat is None or df_feat.empty:
        return list(signals or [])

    ctx = whale_ctx
    if ctx is None:
        ctx = compute_causal_whale_arrays(
            df_feat,
            symbol=symbol,
            news_timestamps=news_timestamps,
        )
    elif news_timestamps is not None and not np.any(ctx.get("news_suppress", False)):
        news_res = detect_post_news_fast_sweep_slow_drift(
            df_feat,
            news_timestamps=news_timestamps,
            atr=ctx.get("atr"),
        )
        ctx = dict(ctx)
        ctx["news_suppress"] = news_res["news_suppress"]
        ctx["slow_drift_long"] = news_res["slow_drift_long"]
        ctx["slow_drift_short"] = news_res["slow_drift_short"]

    filtered = _base_apply_whale_trap_filter_and_shield(
        signals,
        df_feat,
        symbol=symbol,
        whale_ctx=ctx,
        block_pre_sweep_traps=block_pre_sweep_traps,
    )

    if not filtered:
        return []

    mode = normalize_entry_mode(entry_mode)
    ts_arr = _extract_timestamps_int64(df_feat)
    ts_to_idx: Dict[int, int] = {int(t): idx for idx, t in enumerate(ts_arr)}

    ind_long = ctx.get("inducement_trap_long")
    ind_short = ctx.get("inducement_trap_short")
    sec_sw_long = ctx.get("inducement_second_sweep_long")
    sec_sw_short = ctx.get("inducement_second_sweep_short")
    fake_sup_long = ctx.get("fakeout_suppress_long")
    fake_sup_short = ctx.get("fakeout_suppress_short")
    sec_move_long = ctx.get("second_move_long")
    sec_move_short = ctx.get("second_move_short")
    news_sup = ctx.get("news_suppress")
    drift_long = ctx.get("slow_drift_long")
    drift_short = ctx.get("slow_drift_short")

    out: List[Any] = []
    for sig in filtered:
        ts_val = int(sig["timestamp"] if isinstance(sig, dict) else getattr(sig, "timestamp", 0))
        side_raw = str(sig["side"] if isinstance(sig, dict) else getattr(sig, "side", "")).upper()
        side = "LONG" if side_raw in ("LONG", "BUY") else ("SHORT" if side_raw in ("SHORT", "SELL") else side_raw)
        idx = ts_to_idx.get(ts_val)

        if idx is not None and anti_trap_enabled:
            if news_sup is not None and bool(news_sup[idx]):
                continue
            if side == "LONG":
                if (
                    ind_long is not None
                    and bool(ind_long[idx])
                    and not (sec_sw_long is not None and bool(sec_sw_long[idx]))
                    and not bool(ctx.get("bull_sweep", np.zeros(len(df_feat), dtype=bool))[idx])
                ):
                    continue
                if fake_sup_long is not None and bool(fake_sup_long[idx]):
                    continue
            elif side == "SHORT":
                if (
                    ind_short is not None
                    and bool(ind_short[idx])
                    and not (sec_sw_short is not None and bool(sec_sw_short[idx]))
                    and not bool(ctx.get("bear_sweep", np.zeros(len(df_feat), dtype=bool))[idx])
                ):
                    continue
                if fake_sup_short is not None and bool(fake_sup_short[idx]):
                    continue

        if idx is not None and mode == ENTRY_MODE_CONSERVATIVE:
            meta_dict = sig.get("metadata") if isinstance(sig, dict) else getattr(sig, "metadata", None)
            z_lo = meta_dict.get("zone_bottom") if isinstance(meta_dict, dict) else None
            z_hi = meta_dict.get("zone_top") if isinstance(meta_dict, dict) else None
            if not evaluate_entry_mode_gate(df_feat, idx, side, entry_mode=mode, zone_low=z_lo, zone_high=z_hi):
                continue

        # Annotate entry_mode & anti-trap confirmations on surviving signal metadata
        if isinstance(sig, dict):
            meta = dict(sig.get("metadata") or {})
            meta["entry_mode"] = mode
            if idx is not None:
                meta["second_sweep_confirmed"] = bool(
                    (side == "LONG" and sec_sw_long is not None and bool(sec_sw_long[idx]))
                    or (side == "SHORT" and sec_sw_short is not None and bool(sec_sw_short[idx]))
                )
                meta["second_move_confirmed"] = bool(
                    (side == "LONG" and sec_move_long is not None and bool(sec_move_long[idx]))
                    or (side == "SHORT" and sec_move_short is not None and bool(sec_move_short[idx]))
                )
                meta["post_news_slow_drift"] = bool(
                    (side == "LONG" and drift_long is not None and bool(drift_long[idx]))
                    or (side == "SHORT" and drift_short is not None and bool(drift_short[idx]))
                )
            sig["metadata"] = meta
        else:
            from dataclasses import is_dataclass, replace as _dc_replace

            meta = dict(getattr(sig, "metadata", None) or {})
            meta["entry_mode"] = mode
            if idx is not None:
                meta["second_sweep_confirmed"] = bool(
                    (side == "LONG" and sec_sw_long is not None and bool(sec_sw_long[idx]))
                    or (side == "SHORT" and sec_sw_short is not None and bool(sec_sw_short[idx]))
                )
                meta["second_move_confirmed"] = bool(
                    (side == "LONG" and sec_move_long is not None and bool(sec_move_long[idx]))
                    or (side == "SHORT" and sec_move_short is not None and bool(sec_move_short[idx]))
                )
                meta["post_news_slow_drift"] = bool(
                    (side == "LONG" and drift_long is not None and bool(drift_long[idx]))
                    or (side == "SHORT" and drift_short is not None and bool(drift_short[idx]))
                )
            if is_dataclass(sig):
                sig = _dc_replace(sig, metadata=meta)
            else:
                try:
                    sig.metadata = meta
                except Exception:
                    pass
        out.append(sig)
    return out


def _enrich_whale_report(fn: Any) -> Any:
    """Decorator enriching analyze_whale_psychology reports with Anti-Trap telemetry."""
    def wrapper(
        df: pd.DataFrame,
        *,
        symbol: str = "ETHUSD",
        ticker: Optional[Dict[str, Any]] = None,
        open_interest: Optional[float] = None,
        funding_rate: Optional[float] = None,
        prev_open_interest: Optional[float] = None,
        oi_rising: Optional[bool] = None,
        supply_zones: Sequence[Dict[str, Any]] = (),
        demand_zones: Sequence[Dict[str, Any]] = (),
        db_path: Optional[Path] = None,
        news_timestamps: Optional[Sequence[int]] = None,
    ) -> Dict[str, Any]:
        report = fn(
            df,
            symbol=symbol,
            ticker=ticker,
            open_interest=open_interest,
            funding_rate=funding_rate,
            prev_open_interest=prev_open_interest,
            oi_rising=oi_rising,
            supply_zones=supply_zones,
            demand_zones=demand_zones,
            db_path=db_path,
        )
        if df is None or len(df) == 0:
            report["anti_trap"] = {
                "inducement_trap_active": False,
                "inducement_trap_side": None,
                "second_sweep_ready": False,
                "fakeout_sweep_active": False,
                "second_move_ready_side": None,
                "news_suppressed": False,
                "post_news_slow_drift_side": None,
                "inducement_count": 0,
                "fakeout_count": 0,
            }
            return report

        ctx = compute_causal_whale_arrays(df, symbol=symbol, news_timestamps=news_timestamps)
        markers = list(report.get("trap_markers") or [])
        seen = {(int(m.get("idx", -1)), str(m.get("kind", ""))) for m in markers}
        for m in ctx.get("trap_markers") or []:
            k = (int(m.get("idx", -1)), str(m.get("kind", "")))
            if k not in seen:
                seen.add(k)
                markers.append(m)
        markers.sort(key=lambda m: int(m.get("idx", 0)))
        report["trap_markers"] = markers[-40:]

        ind_l = bool(ctx["inducement_trap_long"][-1])
        ind_s = bool(ctx["inducement_trap_short"][-1])
        sw2_l = bool(ctx["inducement_second_sweep_long"][-1])
        sw2_s = bool(ctx["inducement_second_sweep_short"][-1])
        fk = bool(ctx["fakeout_sweep"][-1])
        m2_l = bool(ctx["second_move_long"][-1])
        m2_s = bool(ctx["second_move_short"][-1])
        ns = bool(ctx["news_suppress"][-1])
        dr_l = bool(ctx["slow_drift_long"][-1])
        dr_s = bool(ctx["slow_drift_short"][-1])

        report["anti_trap"] = {
            "inducement_trap_active": bool(ind_l or ind_s),
            "inducement_trap_side": "LONG" if ind_l else ("SHORT" if ind_s else None),
            "second_sweep_ready": bool(sw2_l or sw2_s),
            "second_sweep_side": "LONG" if sw2_l else ("SHORT" if sw2_s else None),
            "fakeout_sweep_active": fk,
            "second_move_ready_side": "LONG" if m2_l else ("SHORT" if m2_s else None),
            "news_suppressed": ns,
            "post_news_slow_drift_side": "LONG" if dr_l else ("SHORT" if dr_s else None),
            "inducement_count": int(sum(1 for m in markers if m.get("kind") == "INDUCEMENT_TRAP")),
            "fakeout_count": int(sum(1 for m in markers if m.get("kind") == "FAKEOUT_SWEEP")),
        }
        return report

    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


@_enrich_whale_report
def analyze_whale_psychology(
    df: pd.DataFrame,
    *,
    symbol: str = "ETHUSD",
    ticker: Optional[Dict[str, Any]] = None,
    open_interest: Optional[float] = None,
    funding_rate: Optional[float] = None,
    prev_open_interest: Optional[float] = None,
    oi_rising: Optional[bool] = None,
    supply_zones: Sequence[Dict[str, Any]] = (),
    demand_zones: Sequence[Dict[str, Any]] = (),
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Full Whale & Crowd Psychology snapshot for Confluence Radar (weight 2.0) and chart overlays.
    """
    if df is None or df.empty or len(df) < 15:
        return {
            "symbol": str(symbol).upper(),
            "vote": 0,
            "signal_label": "Neutral",
            "status_label": "Quiet / Balanced",
            "detail": "Insufficient bars for whale telemetry",
            "squeeze_guard": {
                "flag": "BALANCED",
                "bias_vote": 0,
                "funding_rate": 0.0,
                "open_interest": 0.0,
                "oi_rising": False,
                "detail": "Awaiting live derivatives feed",
            },
            "liquidity_lines": [],
            "trap_markers": [],
            "inducement_levels": [],
            "round_numbers": [],
            "opposing_target": None,
        }

    ctx = compute_causal_whale_arrays(df, symbol=symbol)
    n = int(ctx["n"])
    close_now = float(df["close"].iloc[-1])
    atr14 = float(ctx["atr14"][-1])

    # Build resistance & support reference pools for squeeze guard
    res_lvls: List[float] = []
    sup_lvls: List[float] = []
    for p in ctx["liquidity_lines"]:
        if not p["swept"]:
            (res_lvls if p["kind"] == "EQH" else sup_lvls).append(float(p["price"]))
    for s in ctx["session_extremes"]:
        (res_lvls if s["side"] == "BEARISH" else sup_lvls).append(float(s["price"]))
    for z in supply_zones:
        bot = _clean_float(z.get("bottom"))
        if bot:
            res_lvls.append(bot)
    for z in demand_zones:
        top = _clean_float(z.get("top"))
        if top:
            sup_lvls.append(top)

    squeeze = evaluate_crowd_squeeze_guard(
        symbol=symbol,
        close_price=close_now,
        atr14=atr14,
        open_interest=open_interest,
        prev_open_interest=prev_open_interest,
        funding_rate=funding_rate,
        oi_rising=oi_rising,
        resistance_levels=res_lvls,
        support_levels=sup_lvls,
        ticker=ticker,
        df=df,
        db_path=db_path,
    )

    # Evaluate directional whale vote from recent sweeps, absorption, and crowd squeeze
    win_start = max(0, n - 4)
    recent_bull_sw = bool(np.any(ctx["bull_sweep"][win_start:]))
    recent_bear_sw = bool(np.any(ctx["bear_sweep"][win_start:]))
    recent_bull_abs = bool(np.any(ctx["absorb_bull"][win_start:]))
    recent_bear_abs = bool(np.any(ctx["absorb_bear"][win_start:]))

    bull_pts = (2 if recent_bull_sw else 0) + (1 if recent_bull_abs else 0) + (1 if squeeze["bias_vote"] > 0 else 0)
    bear_pts = (2 if recent_bear_sw else 0) + (1 if recent_bear_abs else 0) + (1 if squeeze["bias_vote"] < 0 else 0)

    if bull_pts > bear_pts:
        vote = 1
        signal_label = "Bullish"
    elif bear_pts > bull_pts:
        vote = -1
        signal_label = "Bearish"
    else:
        vote = 0
        signal_label = "Neutral"

    if squeeze["flag"] == "LONG_SQUEEZE_RISK":
        status_label = "LONG SQUEEZE RISK"
    elif squeeze["flag"] == "SHORT_SQUEEZE_RISK":
        status_label = "SHORT SQUEEZE RISK"
    elif recent_bull_sw and recent_bull_abs:
        status_label = "Bull Sweep + Absorption"
    elif recent_bear_sw and recent_bear_abs:
        status_label = "Bear Sweep + Absorption"
    elif recent_bull_sw:
        status_label = "EQL $$$ Swept (Bull)"
    elif recent_bear_sw:
        status_label = "EQH $$$ Swept (Bear)"
    elif recent_bull_abs:
        status_label = "Whale Buy Absorption"
    elif recent_bear_abs:
        status_label = "Whale Sell Absorption"
    else:
        eq_count = sum(1 for p in ctx["liquidity_lines"] if not p["swept"])
        status_label = f"{eq_count} Unswept $$$ Pools" if eq_count > 0 else "Balanced Flow"

    opp_above = _clean_float(ctx["opposing_above"][-1])
    opp_below = _clean_float(ctx["opposing_below"][-1])
    opp_target = opp_above if vote > 0 else (opp_below if vote < 0 else (opp_above or opp_below))

    detail_parts = [status_label]
    if opp_target is not None:
        detail_parts.append(f"Target ${opp_target:,.2f}")
    if squeeze["flag"] != "BALANCED":
        detail_parts.append(squeeze["detail"])

    return {
        "symbol": str(symbol).upper(),
        "vote": vote,
        "signal_label": signal_label,
        "status_label": status_label,
        "detail": " · ".join(detail_parts),
        "squeeze_guard": squeeze,
        "liquidity_lines": ctx["liquidity_lines"],
        "trap_markers": ctx["trap_markers"],
        "inducement_levels": ctx["inducement_levels"],
        "session_extremes": ctx["session_extremes"],
        "round_numbers": round_numbers_near(close_now, symbol=symbol, count_each_side=1),
        "opposing_target": round(opp_target, 4) if opp_target is not None else None,
        "eqh_active": _clean_float(ctx["eq_high"][-1]),
        "eql_active": _clean_float(ctx["eq_low"][-1]),
    }
