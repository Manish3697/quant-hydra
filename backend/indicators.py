"""
Quant Hydra — backend/indicators.py
===================================
Vectorized, zero-lookahead TradingView-grade Technical Indicator Suite.

Supports parameterized computation for:
Overlays:
  - ema / ema_9 / ema_20 / ema_50 / ema_200
  - sma / sma_9
  - bb (Bollinger Bands + %B)
  - kc (Keltner Channels)
  - supertrend (ATR-based trend + Buy/Sell flip markers)
  - ichimoku (Tenkan, Kijun, causal Senkou A/B + forward cloud projection)
  - psar (Parabolic SAR)
  - vwap (Session-anchored IST VWAP + 1σ / 2σ bands)
  - pivots (Previous-day IST Floor Pivot Points P/R1/R2/S1/S2 + S/R levels)
  - vpvr (Volume Profile Visible Range histogram + POC / VAH / VAL)

Oscillators (Sub-Chart Panes):
  - volume (+ Vol MA 20)
  - rsi (Wilder RMA + RSI MA)
  - macd (12, 26, 9 + 4-color histogram ramp)
  - atr (Wilder RMA)
  - stoch_rsi (14, 14, 3, 3)
  - adx_dmi (14 Wilder ADX + +DI / -DI)
  - obv (On-Balance Volume + OBV MA)
  - mfi (Money Flow Index 14)

All numerical values pass through finite sanitization (`None` or finite `float`).
Zero NaN or Inf values ever escape into JSON responses.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

IST_OFFSET_SEC = 19800  # UTC+05:30


# ---------------------------------------------------------------------------
# Sanitization & Low-Level Vectorized Math Helpers
# ---------------------------------------------------------------------------

def _clean_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _series_to_list(values: Iterable[Any], decimals: int = 6) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    for v in values:
        f = _clean_float(v)
        out.append(round(f, decimals) if f is not None else None)
    return out


def _wilder_rma(series: pd.Series, length: int) -> pd.Series:
    n = max(1, int(length))
    if series.empty:
        return pd.Series(dtype=float, index=series.index)
    # Wilder RMA equals EWM with alpha = 1 / n
    return series.ewm(alpha=1.0 / float(n), min_periods=n, adjust=False).mean()


def _true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    prev_close = close.shift(1)
    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()
    return pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)


def _timestamps_array(df: pd.DataFrame) -> np.ndarray:
    if "timestamp" in df.columns:
        return df["timestamp"].to_numpy(dtype=np.int64)
    return df.index.to_numpy(dtype=np.int64)


def _normalize_ohlcv_df(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
    ts_vals = df["timestamp"].to_numpy() if "timestamp" in df.columns else df.index.to_numpy()
    work = df.reset_index(drop=True).copy()
    work["timestamp"] = pd.to_numeric(pd.Series(ts_vals, index=work.index), errors="coerce").fillna(0).astype(np.int64)
    for col in ("open", "high", "low", "close"):
        work[col] = pd.to_numeric(work[col], errors="coerce").astype(float)
    if "volume" in work.columns:
        work["volume"] = pd.to_numeric(work["volume"], errors="coerce").fillna(0.0).astype(float)
    else:
        work["volume"] = 0.0
    work = work.sort_values("timestamp").reset_index(drop=True)
    return work


# ---------------------------------------------------------------------------
# Catalog Metadata (Powers Frontend Indicators (fx) Modal)
# ---------------------------------------------------------------------------

INDICATOR_CATALOG: List[Dict[str, Any]] = [
    {"id": "ema_9", "base": "ema", "name": "EMA 9", "category": "Trend", "pane": "overlay", "default_params": {"length": 9}, "color": "#2962ff"},
    {"id": "ema_20", "base": "ema", "name": "EMA 20", "category": "Trend", "pane": "overlay", "default_params": {"length": 20}, "color": "#ff9800"},
    {"id": "ema_50", "base": "ema", "name": "EMA 50", "category": "Trend", "pane": "overlay", "default_params": {"length": 50}, "color": "#ab47bc"},
    {"id": "ema_200", "base": "ema", "name": "EMA 200", "category": "Trend", "pane": "overlay", "default_params": {"length": 200}, "color": "#ef5350"},
    {"id": "sma_9", "base": "sma", "name": "SMA 9", "category": "Trend", "pane": "overlay", "default_params": {"length": 9}, "color": "#26a69a"},
    {"id": "bb", "base": "bb", "name": "Bollinger Bands", "category": "Volatility", "pane": "overlay", "default_params": {"length": 20, "std_dev": 2.0}, "color": "#2962ff"},
    {"id": "kc", "base": "kc", "name": "Keltner Channels", "category": "Volatility", "pane": "overlay", "default_params": {"length": 20, "atr_mult": 1.5}, "color": "#26c6da"},
    {"id": "supertrend", "base": "supertrend", "name": "SuperTrend", "category": "Trend", "pane": "overlay", "default_params": {"atr_length": 10, "multiplier": 3.0}, "color": "#26a69a"},
    {"id": "ichimoku", "base": "ichimoku", "name": "Ichimoku Cloud", "category": "Trend", "pane": "overlay", "default_params": {"tenkan_len": 9, "kijun_len": 26, "senkou_b_len": 52, "displacement": 26}, "color": "#00bcd4"},
    {"id": "psar", "base": "psar", "name": "Parabolic SAR", "category": "Trend", "pane": "overlay", "default_params": {"step": 0.02, "max_step": 0.20}, "color": "#2962ff"},
    {"id": "vwap", "base": "vwap", "name": "Session VWAP", "category": "Volume", "pane": "overlay", "default_params": {"show_bands": True}, "color": "#ffeb3b"},
    {"id": "pivots", "base": "pivots", "name": "Auto Pivot Points (S/R)", "category": "Trend", "pane": "overlay", "default_params": {"left": 5, "right": 5}, "color": "#78909c"},
    {"id": "vpvr", "base": "vpvr", "name": "VPVR (Volume Profile)", "category": "Volume", "pane": "overlay", "default_params": {"bins": 24, "lookback": 200}, "color": "#2962ff"},
    {"id": "lux_trendlines", "base": "lux_trendlines", "name": "LuxAlgo Trendlines with Breaks", "category": "Trend", "pane": "overlay", "default_params": {"length": 14, "slope_mult": 1.0, "calc_method": "ATR", "backpaint": False}, "color": "#26a69a"},
    {"id": "lux_sessions", "base": "lux_sessions", "name": "LuxAlgo Sessions", "category": "Trend", "pane": "overlay", "default_params": {"show_midpoints": True, "show_sydney": True, "show_tokyo": True, "show_london": True, "show_ny": True}, "color": "#2962ff"},
    {"id": "volume", "base": "volume", "name": "Volume + MA 20", "category": "Volume", "pane": "oscillator", "default_params": {"ma_length": 20}, "color": "#26a69a"},
    {"id": "rsi", "base": "rsi", "name": "RSI (14)", "category": "Momentum", "pane": "oscillator", "default_params": {"length": 14, "ma_length": 14}, "color": "#7e57c2"},
    {"id": "macd", "base": "macd", "name": "MACD (12, 26, 9)", "category": "Momentum", "pane": "oscillator", "default_params": {"fast": 12, "slow": 26, "signal": 9}, "color": "#2962ff"},
    {"id": "atr", "base": "atr", "name": "ATR (14)", "category": "Volatility", "pane": "oscillator", "default_params": {"length": 14}, "color": "#b71c1c"},
    {"id": "stoch_rsi", "base": "stoch_rsi", "name": "Stochastic RSI", "category": "Momentum", "pane": "oscillator", "default_params": {"rsi_len": 14, "stoch_len": 14, "k_smooth": 3, "d_smooth": 3}, "color": "#2962ff"},
    {"id": "adx_dmi", "base": "adx_dmi", "name": "ADX / DMI", "category": "Trend", "pane": "oscillator", "default_params": {"length": 14}, "color": "#ef5350"},
    {"id": "obv", "base": "obv", "name": "On-Balance Volume (OBV)", "category": "Volume", "pane": "oscillator", "default_params": {"ma_length": 20}, "color": "#2962ff"},
    {"id": "mfi", "base": "mfi", "name": "Money Flow Index (MFI)", "category": "Momentum", "pane": "oscillator", "default_params": {"length": 14}, "color": "#7e57c2"},
    {"id": "squeeze_momentum", "base": "squeeze_momentum", "name": "Squeeze Momentum (LazyBear)", "category": "Momentum", "pane": "oscillator", "default_params": {"length": 20, "bb_mult": 2.0, "kc_mult": 1.5}, "color": "#26a69a"},
    {"id": "kalman_supertrend", "base": "kalman_supertrend", "name": "Kalman SuperTrend", "category": "Trend", "pane": "overlay", "default_params": {"atr_length": 14, "multiplier": 2.5}, "color": "#00e676"},
    {"id": "wavetrend", "base": "wavetrend", "name": "WaveTrend (LazyBear)", "category": "Momentum", "pane": "oscillator", "default_params": {"n1": 10, "n2": 21}, "color": "#29b6f6"},
    {"id": "orderflow_sr", "base": "orderflow_sr", "name": "OrderFlow Volume S/R", "category": "Volume", "pane": "overlay", "default_params": {"bins": 20, "lookback": 120, "absorption_mult": 1.3}, "color": "#f59e0b"},
    {"id": "orb_hit_map", "base": "orb_hit_map", "name": "ORB Hit-Rate Map", "category": "Trend", "pane": "overlay", "default_params": {"orb_minutes": 15}, "color": "#a855f7"},
    {"id": "knn_grader", "base": "knn_grader", "name": "kNN Signal Grader (k=15)", "category": "Momentum", "pane": "oscillator", "default_params": {"k": 15, "forward_bars": 8}, "color": "#ec4899"},
    {"id": "order_blocks", "base": "order_blocks", "name": "3-Rule Order Blocks + P/D", "category": "Trend", "pane": "overlay", "default_params": {"swing_lookback": 5, "impulse_lookback": 10}, "color": "#10b981"},
    {"id": "whale_liquidity", "base": "whale_liquidity", "name": "Whale & Bank Liquidity", "category": "Volume", "pane": "overlay", "default_params": {"eq_atr_mult": 0.15, "sweep_vol_mult": 1.6, "absorb_vol_mult": 1.8}, "color": "#f59e0b"},
]


def compute_premium_discount_state(
    swing_low: float,
    swing_high: float,
    price: float,
) -> Dict[str, Any]:
    """Compute causal 50% Premium / Discount equilibrium metrics on an active BOS range."""
    lo = float(swing_low) if np.isfinite(swing_low) else 0.0
    hi = float(swing_high) if np.isfinite(swing_high) else lo
    if hi < lo:
        lo, hi = hi, lo
    px = float(price) if np.isfinite(price) else lo
    rng = max(0.0, hi - lo)
    eq = lo + 0.5 * rng
    pct = (px - lo) / rng if rng > 1e-12 else 0.5
    if px > eq:
        zone = "PREMIUM"
    elif px < eq:
        zone = "DISCOUNT"
    else:
        zone = "EQUILIBRIUM"
    return {
        "swing_low": round(lo, 6),
        "swing_high": round(hi, 6),
        "equilibrium": round(eq, 6),
        "zone": zone,
        "pct": round(float(pct), 4),
        "allow_long": bool(px <= eq),
        "allow_short": bool(px >= eq),
    }


def compute_causal_bos_and_order_blocks(
    df: pd.DataFrame,
    swing_lookback: int = 5,
    impulse_lookback: int = 10,
    fvg_min_atr_frac: float = 0.0,
) -> Dict[str, Any]:
    """Causal 3-Rule Order Block (FVG + BOS/CHoCH + single-touch unmitigated) and BOS 50% Equilibrium engine."""
    work = _normalize_ohlcv_df(df)
    n = len(work)
    if n == 0:
        return {
            "times": [],
            "equilibrium": [],
            "swing_high": [],
            "swing_low": [],
            "pd_zone": [],
            "active_bull_ob_top": [],
            "active_bull_ob_bot": [],
            "active_bear_ob_top": [],
            "active_bear_ob_bot": [],
            "order_blocks": [],
            "bos_events": [],
            "unmitigated_count": 0,
            "mitigated_count": 0,
            "current_pd": compute_premium_discount_state(0.0, 0.0, 0.0),
        }

    ts = _timestamps_array(work)
    o = np.nan_to_num(work["open"].to_numpy(dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
    h = np.nan_to_num(work["high"].to_numpy(dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
    l = np.nan_to_num(work["low"].to_numpy(dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
    c = np.nan_to_num(work["close"].to_numpy(dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)

    tr = _true_range(work["high"], work["low"], work["close"])
    atr_s = _wilder_rma(tr, 14).fillna(tr).fillna(0.0)
    atr = np.nan_to_num(atr_s.to_numpy(dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)

    lb = max(2, int(swing_lookback))
    imp_lb = max(4, int(impulse_lookback))

    # Vectorized causal 3-candle FVG detection (confirmed when bar k closes)
    bull_fvg_mask = np.zeros(n, dtype=bool)
    bear_fvg_mask = np.zeros(n, dtype=bool)
    if n >= 3:
        min_gap = float(max(0.0, fvg_min_atr_frac)) * atr[2:]
        bull_fvg_mask[2:] = (l[2:] > h[:-2]) & (c[1:-1] > o[1:-1]) & ((l[2:] - h[:-2]) > min_gap)
        bear_fvg_mask[2:] = (h[2:] < l[:-2]) & (c[1:-1] < o[1:-1]) & ((l[:-2] - h[2:]) > min_gap)

    eq_arr = np.zeros(n, dtype=np.float64)
    bos_sh_arr = np.zeros(n, dtype=np.float64)
    bos_sl_arr = np.zeros(n, dtype=np.float64)
    pd_zone_arr: List[str] = ["EQUILIBRIUM"] * n
    bull_ob_top_arr = np.full(n, np.nan, dtype=np.float64)
    bull_ob_bot_arr = np.full(n, np.nan, dtype=np.float64)
    bear_ob_top_arr = np.full(n, np.nan, dtype=np.float64)
    bear_ob_bot_arr = np.full(n, np.nan, dtype=np.float64)

    all_obs: List[Dict[str, Any]] = []
    active_obs: List[Dict[str, Any]] = []
    bos_events: List[Dict[str, Any]] = []

    last_sh_px: Optional[float] = None
    last_sh_idx: int = 0
    last_sl_px: Optional[float] = None
    last_sl_idx: int = 0
    last_broken_sh_idx: int = -1
    last_broken_sl_idx: int = -1

    trend_bias: int = 0
    bull_leg_origin_idx: int = 0
    bull_leg_has_origin_ob: bool = False
    bear_leg_origin_idx: int = 0
    bear_leg_has_origin_ob: bool = False

    active_bos_low: float = float(l[0])
    active_bos_high: float = float(h[0])
    bos_range_active: bool = False

    used_ob_candles: set = set()

    for i in range(n):
        if i >= 2 * lb:
            p = i - lb
            win_h = h[p - lb : i + 1]
            win_l = l[p - lb : i + 1]
            if (
                len(win_h) == (2 * lb + 1)
                and float(h[p]) >= float(np.max(win_h))
                and float(h[p]) > float(np.min(win_h))
                and (float(h[p]) > float(h[p - 1]) or float(h[p]) > float(h[p + 1]))
            ):
                if last_sh_idx != p:
                    last_sh_px = float(h[p])
                    last_sh_idx = p
            if (
                len(win_l) == (2 * lb + 1)
                and float(l[p]) <= float(np.min(win_l))
                and float(l[p]) < float(np.max(win_l))
                and (float(l[p]) < float(l[p - 1]) or float(l[p]) < float(l[p + 1]))
            ):
                if last_sl_idx != p:
                    last_sl_px = float(l[p])
                    last_sl_idx = p

        if not bos_range_active:
            w0 = max(0, i - max(20, 4 * lb) + 1)
            active_bos_low = float(np.min(l[w0 : i + 1]))
            active_bos_high = float(np.max(h[w0 : i + 1]))
        else:
            if trend_bias >= 0 and float(h[i]) > active_bos_high:
                active_bos_high = float(h[i])
            elif trend_bias < 0 and float(l[i]) < active_bos_low:
                active_bos_low = float(l[i])

        if i > 0 and last_sh_px is not None and last_sh_idx != last_broken_sh_idx:
            if float(c[i]) > last_sh_px and float(c[i - 1]) <= last_sh_px:
                ev_type = "CHoCH" if trend_bias == -1 else "BOS"
                prev_bias = trend_bias
                trend_bias = 1
                last_broken_sh_idx = last_sh_idx

                search_start = max(0, min(last_sl_idx, max(0, i - imp_lb)))
                swing_slice_lo = l[search_start : i + 1]
                origin_rel = int(np.argmin(swing_slice_lo))
                origin_idx = search_start + origin_rel
                leg_low = float(l[origin_idx])
                leg_high = float(np.max(h[origin_idx : i + 1]))
                active_bos_low = leg_low
                active_bos_high = leg_high
                bos_range_active = True

                if prev_bias != 1 or ev_type == "CHoCH":
                    bull_leg_origin_idx = origin_idx
                    bull_leg_has_origin_ob = False

                bos_events.append({
                    "idx": i,
                    "time": int(ts[i]),
                    "type": ev_type,
                    "dir": "BULL",
                    "broken_level": round(float(last_sh_px), 6),
                    "swing_low": round(leg_low, 6),
                    "swing_high": round(leg_high, 6),
                })

                # Rule (a) + (b): Must break structure (BOS/CHoCH) AND print a 3-candle Bullish FVG
                fvg_indices = [
                    k for k in range(max(2, origin_idx), i + 1) if bool(bull_fvg_mask[k])
                ]
                if fvg_indices:
                    first_fvg_k = fvg_indices[0]
                    ob_idx: Optional[int] = None
                    scan_hi = min(i - 1, max(origin_idx, first_fvg_k - 1))
                    for k in range(scan_hi, max(-1, origin_idx - 1), -1):
                        if float(c[k]) < float(o[k]):
                            ob_idx = k
                            break
                    if ob_idx is None:
                        for k in range(i - 1, max(-1, origin_idx - 1), -1):
                            if float(c[k]) < float(o[k]):
                                ob_idx = k
                                break

                    if ob_idx is not None and ("BULL", ob_idx) not in used_ob_candles:
                        used_ob_candles.add(("BULL", ob_idx))
                        if ev_type == "CHoCH" or not bull_leg_has_origin_ob or ob_idx <= bull_leg_origin_idx + 2:
                            tier = "EXTREME_ORIGIN"
                            bull_leg_has_origin_ob = True
                        else:
                            tier = "DECISIONAL"

                        ob_bot = float(l[ob_idx])
                        ob_top = float(h[ob_idx])
                        fvg_k = fvg_indices[-1]
                        ob_rec: Dict[str, Any] = {
                            "id": f"ob_bull_{ob_idx}_{i}",
                            "dir": "BULL",
                            "tier": tier,
                            "structure_event": ev_type,
                            "fvg_confirmed": True,
                            "fvg_top": round(float(l[fvg_k]), 6),
                            "fvg_bottom": round(float(h[fvg_k - 2]), 6),
                            "ob_idx": ob_idx,
                            "created_idx": i,
                            "t1": int(ts[ob_idx]),
                            "t2": int(ts[i]),
                            "top": round(ob_top, 6),
                            "bottom": round(ob_bot, 6),
                            "mid": round(0.5 * (ob_top + ob_bot), 6),
                            "mitigated": False,
                            "mitigated_idx": None,
                            "mitigated_time": None,
                            "status": "UNMITIGATED",
                            "color": "rgba(16, 185, 129, 0.22)" if tier == "EXTREME_ORIGIN" else "rgba(56, 189, 248, 0.18)",
                            "label": f"{'Extreme' if tier == 'EXTREME_ORIGIN' else 'Decisional'} Bull OB ({ev_type}+FVG)",
                        }
                        all_obs.append(ob_rec)
                        active_obs.append(ob_rec)

        if i > 0 and last_sl_px is not None and last_sl_idx != last_broken_sl_idx:
            if float(c[i]) < last_sl_px and float(c[i - 1]) >= last_sl_px:
                ev_type = "CHoCH" if trend_bias == 1 else "BOS"
                prev_bias = trend_bias
                trend_bias = -1
                last_broken_sl_idx = last_sl_idx

                search_start = max(0, min(last_sh_idx, max(0, i - imp_lb)))
                swing_slice_hi = h[search_start : i + 1]
                origin_rel = int(np.argmax(swing_slice_hi))
                origin_idx = search_start + origin_rel
                leg_high = float(h[origin_idx])
                leg_low = float(np.min(l[origin_idx : i + 1]))
                active_bos_high = leg_high
                active_bos_low = leg_low
                bos_range_active = True

                if prev_bias != -1 or ev_type == "CHoCH":
                    bear_leg_origin_idx = origin_idx
                    bear_leg_has_origin_ob = False

                bos_events.append({
                    "idx": i,
                    "time": int(ts[i]),
                    "type": ev_type,
                    "dir": "BEAR",
                    "broken_level": round(float(last_sl_px), 6),
                    "swing_low": round(leg_low, 6),
                    "swing_high": round(leg_high, 6),
                })

                # Rule (a) + (b): Must break structure (BOS/CHoCH) AND print a 3-candle Bearish FVG
                fvg_indices = [
                    k for k in range(max(2, origin_idx), i + 1) if bool(bear_fvg_mask[k])
                ]
                if fvg_indices:
                    first_fvg_k = fvg_indices[0]
                    ob_idx = None
                    scan_hi = min(i - 1, max(origin_idx, first_fvg_k - 1))
                    for k in range(scan_hi, max(-1, origin_idx - 1), -1):
                        if float(c[k]) > float(o[k]):
                            ob_idx = k
                            break
                    if ob_idx is None:
                        for k in range(i - 1, max(-1, origin_idx - 1), -1):
                            if float(c[k]) > float(o[k]):
                                ob_idx = k
                                break

                    if ob_idx is not None and ("BEAR", ob_idx) not in used_ob_candles:
                        used_ob_candles.add(("BEAR", ob_idx))
                        if ev_type == "CHoCH" or not bear_leg_has_origin_ob or ob_idx <= bear_leg_origin_idx + 2:
                            tier = "EXTREME_ORIGIN"
                            bear_leg_has_origin_ob = True
                        else:
                            tier = "DECISIONAL"

                        ob_bot = float(l[ob_idx])
                        ob_top = float(h[ob_idx])
                        fvg_k = fvg_indices[-1]
                        ob_rec = {
                            "id": f"ob_bear_{ob_idx}_{i}",
                            "dir": "BEAR",
                            "tier": tier,
                            "structure_event": ev_type,
                            "fvg_confirmed": True,
                            "fvg_top": round(float(l[fvg_k - 2]), 6),
                            "fvg_bottom": round(float(h[fvg_k]), 6),
                            "ob_idx": ob_idx,
                            "created_idx": i,
                            "t1": int(ts[ob_idx]),
                            "t2": int(ts[i]),
                            "top": round(ob_top, 6),
                            "bottom": round(ob_bot, 6),
                            "mid": round(0.5 * (ob_top + ob_bot), 6),
                            "mitigated": False,
                            "mitigated_idx": None,
                            "mitigated_time": None,
                            "status": "UNMITIGATED",
                            "color": "rgba(244, 63, 94, 0.22)" if tier == "EXTREME_ORIGIN" else "rgba(251, 146, 60, 0.18)",
                            "label": f"{'Extreme' if tier == 'EXTREME_ORIGIN' else 'Decisional'} Bear OB ({ev_type}+FVG)",
                        }
                        all_obs.append(ob_rec)
                        active_obs.append(ob_rec)

        unmit_bull = [ob for ob in active_obs if ob["dir"] == "BULL" and ob["created_idx"] < i]
        unmit_bear = [ob for ob in active_obs if ob["dir"] == "BEAR" and ob["created_idx"] < i]
        if unmit_bull:
            bull_ob_top_arr[i] = float(unmit_bull[-1]["top"])
            bull_ob_bot_arr[i] = float(unmit_bull[-1]["bottom"])
        if unmit_bear:
            bear_ob_top_arr[i] = float(unmit_bear[-1]["top"])
            bear_ob_bot_arr[i] = float(unmit_bear[-1]["bottom"])

        # Rule (c): Single-touch auto-expire once price touches an unmitigated OB
        still_active: List[Dict[str, Any]] = []
        low_i = float(l[i])
        high_i = float(h[i])
        for ob in active_obs:
            if ob["created_idx"] >= i:
                still_active.append(ob)
                continue
            touched = (
                (ob["dir"] == "BULL" and low_i <= ob["top"])
                or (ob["dir"] == "BEAR" and high_i >= ob["bottom"])
            )
            if touched:
                ob["mitigated"] = True
                ob["mitigated_idx"] = i
                ob["mitigated_time"] = int(ts[i])
                ob["status"] = "MITIGATED"
                ob["color"] = "rgba(148, 163, 184, 0.14)"
                ob["label"] = f"{ob['label']} [Mitigated]"
            else:
                still_active.append(ob)
        active_obs = still_active

        pd_state = compute_premium_discount_state(active_bos_low, active_bos_high, float(c[i]))
        eq_arr[i] = float(pd_state["equilibrium"])
        bos_sh_arr[i] = float(pd_state["swing_high"])
        bos_sl_arr[i] = float(pd_state["swing_low"])
        pd_zone_arr[i] = str(pd_state["zone"])

    last_pd = compute_premium_discount_state(
        float(bos_sl_arr[-1]),
        float(bos_sh_arr[-1]),
        float(c[-1]),
    )
    last_ts = int(ts[-1])
    for ob in all_obs:
        ob["end_time"] = int(ob["mitigated_time"]) if ob["mitigated"] and ob["mitigated_time"] is not None else last_ts

    return {
        "times": [int(t) for t in ts],
        "equilibrium": _series_to_list(eq_arr),
        "swing_high": _series_to_list(bos_sh_arr),
        "swing_low": _series_to_list(bos_sl_arr),
        "pd_zone": pd_zone_arr,
        "active_bull_ob_top": _series_to_list(bull_ob_top_arr),
        "active_bull_ob_bot": _series_to_list(bull_ob_bot_arr),
        "active_bear_ob_top": _series_to_list(bear_ob_top_arr),
        "active_bear_ob_bot": _series_to_list(bear_ob_bot_arr),
        "order_blocks": all_obs[-32:],
        "unmitigated_count": int(sum(1 for ob in all_obs if not ob["mitigated"])),
        "mitigated_count": int(sum(1 for ob in all_obs if ob["mitigated"])),
        "bos_events": bos_events[-16:],
        "current_pd": last_pd,
    }


def calc_order_blocks(
    df: pd.DataFrame,
    swing_lookback: int = 5,
    impulse_lookback: int = 10,
) -> Dict[str, Any]:
    """Indicator wrapper exposing 3-Rule Order Blocks + active BOS 50% Equilibrium."""
    res = compute_causal_bos_and_order_blocks(
        df,
        swing_lookback=swing_lookback,
        impulse_lookback=impulse_lookback,
    )
    return {
        "times": res["times"],
        "line": res["equilibrium"],
        "equilibrium": res["equilibrium"],
        "upper": res["swing_high"],
        "lower": res["swing_low"],
        "pd_zone": res["pd_zone"],
        "order_blocks": res["order_blocks"],
        "bos_events": res["bos_events"],
        "unmitigated_count": res["unmitigated_count"],
        "mitigated_count": res["mitigated_count"],
        "current_pd": res["current_pd"],
    }


# ---------------------------------------------------------------------------
# Individual Vectorized Indicator Calculators
# ---------------------------------------------------------------------------

def calc_ema(df: pd.DataFrame, length: int = 20) -> Dict[str, Any]:
    n = max(1, int(length))
    s = df["close"].ewm(span=n, min_periods=1, adjust=False).mean()
    return {"length": n, "values": _series_to_list(s)}


def calc_sma(df: pd.DataFrame, length: int = 9) -> Dict[str, Any]:
    n = max(1, int(length))
    s = df["close"].rolling(n, min_periods=n).mean()
    return {"length": n, "values": _series_to_list(s)}


def calc_bollinger_bands(df: pd.DataFrame, length: int = 20, std_dev: float = 2.0) -> Dict[str, Any]:
    n = max(2, int(length))
    k = max(0.1, float(std_dev))
    mid = df["close"].rolling(n, min_periods=n).mean()
    sd = df["close"].rolling(n, min_periods=n).std(ddof=0)
    upper = mid + k * sd
    lower = mid - k * sd
    width = (upper - lower).replace(0.0, np.nan)
    bbr = (df["close"] - lower) / width
    return {
        "length": n,
        "std_dev": k,
        "upper": _series_to_list(upper),
        "middle": _series_to_list(mid),
        "lower": _series_to_list(lower),
        "bbr": _series_to_list(bbr, decimals=4),
    }


def calc_keltner_channels(df: pd.DataFrame, length: int = 20, atr_mult: float = 1.5) -> Dict[str, Any]:
    n = max(2, int(length))
    m = max(0.1, float(atr_mult))
    mid = df["close"].ewm(span=n, min_periods=n, adjust=False).mean()
    tr = _true_range(df["high"], df["low"], df["close"])
    atr = _wilder_rma(tr, n)
    upper = mid + m * atr
    lower = mid - m * atr
    return {
        "length": n,
        "atr_mult": m,
        "upper": _series_to_list(upper),
        "middle": _series_to_list(mid),
        "lower": _series_to_list(lower),
    }


def calc_supertrend(df: pd.DataFrame, atr_length: int = 10, multiplier: float = 3.0) -> Dict[str, Any]:
    n = max(2, int(atr_length))
    mult = max(0.1, float(multiplier))
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)
    ts = _timestamps_array(df)

    tr = _true_range(df["high"], df["low"], df["close"])
    atr = _wilder_rma(tr, n).to_numpy(dtype=float)
    hl2 = (high + low) * 0.5
    basic_ub = hl2 + mult * atr
    basic_lb = hl2 - mult * atr

    size = len(df)
    final_ub = np.full(size, np.nan, dtype=float)
    final_lb = np.full(size, np.nan, dtype=float)
    st = np.full(size, np.nan, dtype=float)
    direction = np.zeros(size, dtype=int)
    buy_signals: List[Dict[str, Any]] = []
    sell_signals: List[Dict[str, Any]] = []

    first_valid = int(np.argmax(~np.isnan(atr))) if size > 0 and np.any(~np.isnan(atr)) else size
    if first_valid < size:
        final_ub[first_valid] = basic_ub[first_valid]
        final_lb[first_valid] = basic_lb[first_valid]
        direction[first_valid] = 1
        st[first_valid] = final_lb[first_valid]
        for i in range(first_valid + 1, size):
            if np.isnan(atr[i]):
                continue
            prev_ub = final_ub[i - 1]
            prev_lb = final_lb[i - 1]
            prev_close = close[i - 1]

            final_ub[i] = (
                basic_ub[i]
                if (np.isnan(prev_ub) or basic_ub[i] < prev_ub or prev_close > prev_ub)
                else prev_ub
            )
            final_lb[i] = (
                basic_lb[i]
                if (np.isnan(prev_lb) or basic_lb[i] > prev_lb or prev_close < prev_lb)
                else prev_lb
            )

            prev_dir = direction[i - 1]
            if prev_dir == -1 and close[i] > final_ub[i]:
                direction[i] = 1
                st[i] = final_lb[i]
                buy_signals.append({"time": int(ts[i]), "price": round(float(low[i]), 6)})
            elif prev_dir == 1 and close[i] < final_lb[i]:
                direction[i] = -1
                st[i] = final_ub[i]
                sell_signals.append({"time": int(ts[i]), "price": round(float(high[i]), 6)})
            else:
                direction[i] = prev_dir
                st[i] = final_lb[i] if direction[i] == 1 else final_ub[i]

    return {
        "atr_length": n,
        "multiplier": mult,
        "line": _series_to_list(st),
        "direction": [int(d) for d in direction],
        "buy_signals": buy_signals,
        "sell_signals": sell_signals,
    }


def calc_ichimoku(
    df: pd.DataFrame,
    tenkan_len: int = 9,
    kijun_len: int = 26,
    senkou_b_len: int = 52,
    displacement: int = 26,
) -> Dict[str, Any]:
    t_len = max(2, int(tenkan_len))
    k_len = max(2, int(kijun_len))
    b_len = max(2, int(senkou_b_len))
    disp = max(1, int(displacement))

    high = df["high"]
    low = df["low"]

    tenkan = (high.rolling(t_len, min_periods=t_len).max() + low.rolling(t_len, min_periods=t_len).min()) * 0.5
    kijun = (high.rolling(k_len, min_periods=k_len).max() + low.rolling(k_len, min_periods=k_len).min()) * 0.5
    raw_senkou_a = (tenkan + kijun) * 0.5
    raw_senkou_b = (high.rolling(b_len, min_periods=b_len).max() + low.rolling(b_len, min_periods=b_len).min()) * 0.5

    # Causal displaced spans on historical bars (shifted forward by +disp bars -> read past disp bars)
    senkou_a = raw_senkou_a.shift(disp)
    senkou_b = raw_senkou_b.shift(disp)

    # Future cloud projection beyond latest bar (strictly computed from past bars [T - disp .. T - 1])
    future_cloud: List[Dict[str, Any]] = []
    ts = _timestamps_array(df)
    if len(ts) >= 2:
        diffs = np.diff(ts)
        pos_diffs = diffs[diffs > 0]
        step_sec = int(np.median(pos_diffs)) if len(pos_diffs) > 0 else 900
        last_ts = int(ts[-1])
        n_rows = len(df)
        for offset in range(1, min(disp, n_rows) + 1):
            src_idx = n_rows - disp - 1 + offset
            if 0 <= src_idx < n_rows:
                sa = _clean_float(raw_senkou_a.iloc[src_idx])
                sb = _clean_float(raw_senkou_b.iloc[src_idx])
                if sa is not None or sb is not None:
                    future_cloud.append({
                        "time": int(last_ts + offset * step_sec),
                        "senkou_a": round(sa, 6) if sa is not None else None,
                        "senkou_b": round(sb, 6) if sb is not None else None,
                    })

    return {
        "tenkan_len": t_len,
        "kijun_len": k_len,
        "senkou_b_len": b_len,
        "displacement": disp,
        "tenkan": _series_to_list(tenkan),
        "kijun": _series_to_list(kijun),
        "senkou_a": _series_to_list(senkou_a),
        "senkou_b": _series_to_list(senkou_b),
        "future_cloud": future_cloud,
    }


def calc_psar(df: pd.DataFrame, step: float = 0.02, max_step: float = 0.20) -> Dict[str, Any]:
    af_step = max(0.001, float(step))
    af_max = max(af_step, float(max_step))
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)
    n = len(df)
    sar = np.full(n, np.nan, dtype=float)
    direction = np.zeros(n, dtype=int)

    if n >= 2:
        bull = close[1] >= close[0]
        af = af_step
        ep = high[0] if bull else low[0]
        sar_val = low[0] if bull else high[0]
        sar[0] = sar_val
        direction[0] = 1 if bull else -1

        for i in range(1, n):
            prev_sar = sar_val
            if bull:
                sar_val = prev_sar + af * (ep - prev_sar)
                if i >= 1:
                    sar_val = min(sar_val, low[i - 1])
                if i >= 2:
                    sar_val = min(sar_val, low[i - 2])
                if low[i] < sar_val:
                    bull = False
                    sar_val = ep
                    ep = low[i]
                    af = af_step
                else:
                    if high[i] > ep:
                        ep = high[i]
                        af = min(af_max, af + af_step)
            else:
                sar_val = prev_sar + af * (ep - prev_sar)
                if i >= 1:
                    sar_val = max(sar_val, high[i - 1])
                if i >= 2:
                    sar_val = max(sar_val, high[i - 2])
                if high[i] > sar_val:
                    bull = True
                    sar_val = ep
                    ep = high[i]
                    af = af_step
                else:
                    if low[i] < ep:
                        ep = low[i]
                        af = min(af_max, af + af_step)

            sar[i] = sar_val
            direction[i] = 1 if bull else -1

    return {
        "step": af_step,
        "max_step": af_max,
        "values": _series_to_list(sar),
        "direction": [int(d) for d in direction],
    }


def calc_vwap(df: pd.DataFrame, show_bands: bool = True) -> Dict[str, Any]:
    if df.empty:
        return {"vwap": [], "upper_1s": [], "lower_1s": [], "upper_2s": [], "lower_2s": []}
    ts = _timestamps_array(df)
    ist_day = (ts + IST_OFFSET_SEC) // 86400
    tp = (df["high"] + df["low"] + df["close"]) / 3.0
    vol = df["volume"].clip(lower=0.0)
    # Fallback unit weight for zero-volume bars so VWAP stays continuous & finite
    eff_vol = vol.where(vol > 0.0, 1.0)
    tpv = tp * eff_vol
    tp2v = (tp * tp) * eff_vol

    grp_day = pd.Series(ist_day, index=df.index)
    cum_vol = eff_vol.groupby(grp_day).cumsum()
    cum_tpv = tpv.groupby(grp_day).cumsum()
    cum_tp2v = tp2v.groupby(grp_day).cumsum()

    vwap = cum_tpv / cum_vol.replace(0.0, np.nan)
    variance = (cum_tp2v / cum_vol.replace(0.0, np.nan)) - (vwap * vwap)
    stdev = np.sqrt(variance.clip(lower=0.0))

    res: Dict[str, Any] = {
        "show_bands": bool(show_bands),
        "vwap": _series_to_list(vwap),
    }
    if show_bands:
        res["upper_1s"] = _series_to_list(vwap + stdev)
        res["lower_1s"] = _series_to_list(vwap - stdev)
        res["upper_2s"] = _series_to_list(vwap + 2.0 * stdev)
        res["lower_2s"] = _series_to_list(vwap - 2.0 * stdev)
    else:
        res["upper_1s"] = []
        res["lower_1s"] = []
        res["upper_2s"] = []
        res["lower_2s"] = []
    return res


def calc_pivots(df: pd.DataFrame, left: int = 5, right: int = 5) -> Dict[str, Any]:
    if df.empty:
        return {"p": [], "r1": [], "r2": [], "s1": [], "s2": [], "latest": {}, "sr_levels": []}

    ts = _timestamps_array(df)
    ist_day = pd.Series((ts + IST_OFFSET_SEC) // 86400, index=df.index)
    daily = pd.DataFrame({
        "day": ist_day,
        "high": df["high"],
        "low": df["low"],
        "close": df["close"],
    }).groupby("day").agg({"high": "max", "low": "min", "close": "last"})

    prev_h = daily["high"].shift(1)
    prev_l = daily["low"].shift(1)
    prev_c = daily["close"].shift(1)

    p = (prev_h + prev_l + prev_c) / 3.0
    r1 = 2.0 * p - prev_l
    s1 = 2.0 * p - prev_h
    r2 = p + (prev_h - prev_l)
    s2 = p - (prev_h - prev_l)

    p_map = ist_day.map(p)
    r1_map = ist_day.map(r1)
    r2_map = ist_day.map(r2)
    s1_map = ist_day.map(s1)
    s2_map = ist_day.map(s2)

    # Causal swing S/R levels (pivot confirmed only after `right` bars)
    l_bars = max(2, int(left))
    r_bars = max(1, int(right))
    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    sr_levels: List[Dict[str, Any]] = []
    n = len(df)
    if n > l_bars + r_bars + 2:
        for i in range(l_bars, n - r_bars):
            win_h = highs[i - l_bars : i + r_bars + 1]
            win_l = lows[i - l_bars : i + r_bars + 1]
            if highs[i] >= np.max(win_h):
                sr_levels.append({
                    "kind": "RESISTANCE",
                    "price": round(float(highs[i]), 6),
                    "pivot_time": int(ts[i]),
                    "confirmed_time": int(ts[i + r_bars]),
                })
            if lows[i] <= np.min(win_l):
                sr_levels.append({
                    "kind": "SUPPORT",
                    "price": round(float(lows[i]), 6),
                    "pivot_time": int(ts[i]),
                    "confirmed_time": int(ts[i + r_bars]),
                })
    # Keep most recent 8 S/R levels
    sr_levels = sr_levels[-8:]

    latest = {
        "p": _clean_float(p.iloc[-1]) if not p.empty else None,
        "r1": _clean_float(r1.iloc[-1]) if not r1.empty else None,
        "r2": _clean_float(r2.iloc[-1]) if not r2.empty else None,
        "s1": _clean_float(s1.iloc[-1]) if not s1.empty else None,
        "s2": _clean_float(s2.iloc[-1]) if not s2.empty else None,
    }
    return {
        "left": l_bars,
        "right": r_bars,
        "p": _series_to_list(p_map),
        "r1": _series_to_list(r1_map),
        "r2": _series_to_list(r2_map),
        "s1": _series_to_list(s1_map),
        "s2": _series_to_list(s2_map),
        "latest": {k: (round(v, 6) if v is not None else None) for k, v in latest.items()},
        "sr_levels": sr_levels,
    }


def calc_vpvr(df: pd.DataFrame, bins: int = 24, lookback: int = 200) -> Dict[str, Any]:
    n_bins = max(6, min(64, int(bins)))
    lb = max(10, int(lookback))
    if df.empty:
        return {"bins": [], "poc": None, "vah": None, "val": None, "total_volume": 0.0}

    window = df.iloc[-lb:]
    lo = float(window["low"].min())
    hi = float(window["high"].max())
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        mid = _clean_float(window["close"].iloc[-1])
        return {"bins": [], "poc": mid, "vah": mid, "val": mid, "total_volume": 0.0}

    edges = np.linspace(lo, hi, n_bins + 1)
    buy_vols = np.zeros(n_bins, dtype=float)
    sell_vols = np.zeros(n_bins, dtype=float)

    opens = window["open"].to_numpy(dtype=float)
    closes = window["close"].to_numpy(dtype=float)
    highs = window["high"].to_numpy(dtype=float)
    lows = window["low"].to_numpy(dtype=float)
    vols = window["volume"].to_numpy(dtype=float)

    tp = (highs + lows + closes) / 3.0
    bin_idx = np.clip(np.searchsorted(edges, tp, side="right") - 1, 0, n_bins - 1)
    is_bull = closes >= opens
    np.add.at(buy_vols, bin_idx[is_bull], vols[is_bull])
    np.add.at(sell_vols, bin_idx[~is_bull], vols[~is_bull])

    tot_vols = buy_vols + sell_vols
    grand_total = float(tot_vols.sum())
    poc_idx = int(np.argmax(tot_vols)) if grand_total > 0 else n_bins // 2
    poc_price = float((edges[poc_idx] + edges[poc_idx + 1]) * 0.5)

    # 70% Value Area expansion centered at POC
    va_low_idx = poc_idx
    va_high_idx = poc_idx
    va_vol = float(tot_vols[poc_idx])
    target_vol = 0.70 * grand_total
    while va_vol < target_vol and (va_low_idx > 0 or va_high_idx < n_bins - 1):
        left_v = float(tot_vols[va_low_idx - 1]) if va_low_idx > 0 else -1.0
        right_v = float(tot_vols[va_high_idx + 1]) if va_high_idx < n_bins - 1 else -1.0
        if right_v >= left_v and va_high_idx < n_bins - 1:
            va_high_idx += 1
            va_vol += max(0.0, right_v)
        elif va_low_idx > 0:
            va_low_idx -= 1
            va_vol += max(0.0, left_v)
        else:
            break

    vah = float(edges[va_high_idx + 1])
    val = float(edges[va_low_idx])

    out_bins: List[Dict[str, Any]] = []
    for b in range(n_bins):
        out_bins.append({
            "price_low": round(float(edges[b]), 6),
            "price_high": round(float(edges[b + 1]), 6),
            "price_mid": round(float((edges[b] + edges[b + 1]) * 0.5), 6),
            "volume": round(float(tot_vols[b]), 4),
            "buy_volume": round(float(buy_vols[b]), 4),
            "sell_volume": round(float(sell_vols[b]), 4),
            "in_value_area": bool(va_low_idx <= b <= va_high_idx),
            "is_poc": bool(b == poc_idx),
        })

    return {
        "n_bins": n_bins,
        "lookback": int(len(window)),
        "poc": round(poc_price, 6),
        "vah": round(vah, 6),
        "val": round(val, 6),
        "total_volume": round(grand_total, 4),
        "bins": out_bins,
    }


def calc_volume_pane(df: pd.DataFrame, ma_length: int = 20) -> Dict[str, Any]:
    n = max(1, int(ma_length))
    vol = df["volume"].clip(lower=0.0)
    vol_ma = vol.rolling(n, min_periods=1).mean()
    color_dir = [1 if float(c) >= float(o) else -1 for o, c in zip(df["open"], df["close"])]
    return {
        "ma_length": n,
        "volume": _series_to_list(vol, decimals=4),
        "vol_ma": _series_to_list(vol_ma, decimals=4),
        "color_dir": color_dir,
    }


def calc_rsi(df: pd.DataFrame, length: int = 14, ma_length: int = 14) -> Dict[str, Any]:
    n = max(2, int(length))
    m = max(1, int(ma_length))
    delta = df["close"].diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = _wilder_rma(gain, n)
    avg_loss = _wilder_rma(loss, n)
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    # When avg_loss == 0 and avg_gain > 0 -> RSI = 100; both 0 -> RSI = 50
    both_zero = (avg_gain == 0.0) & (avg_loss == 0.0)
    only_gain = (avg_gain > 0.0) & (avg_loss == 0.0)
    rsi = rsi.where(~both_zero, 50.0).where(~only_gain, 100.0)
    rsi_ma = rsi.rolling(m, min_periods=1).mean()
    return {
        "length": n,
        "ma_length": m,
        "overbought": 70.0,
        "oversold": 30.0,
        "rsi": _series_to_list(rsi, decimals=4),
        "rsi_ma": _series_to_list(rsi_ma, decimals=4),
    }


def calc_macd(df: pd.DataFrame, fast: int = 12, slow: int = 26, signal: int = 9) -> Dict[str, Any]:
    f = max(2, int(fast))
    s = max(f + 1, int(slow))
    sig_n = max(1, int(signal))
    ema_fast = df["close"].ewm(span=f, min_periods=1, adjust=False).mean()
    ema_slow = df["close"].ewm(span=s, min_periods=1, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    sig_line = macd_line.ewm(span=sig_n, min_periods=1, adjust=False).mean()
    hist = macd_line - sig_line

    hist_arr = hist.to_numpy(dtype=float)
    colors: List[str] = []
    for i, val in enumerate(hist_arr):
        if not math.isfinite(val):
            colors.append("#26a69a")
            continue
        prev = hist_arr[i - 1] if i > 0 and math.isfinite(hist_arr[i - 1]) else 0.0
        if val >= 0:
            colors.append("#26a69a" if val >= prev else "#b2dfdb")
        else:
            colors.append("#ef5350" if val <= prev else "#ffcdd2")

    return {
        "fast": f,
        "slow": s,
        "signal_len": sig_n,
        "macd": _series_to_list(macd_line),
        "signal": _series_to_list(sig_line),
        "hist": _series_to_list(hist),
        "hist_color": colors,
    }


def calc_atr_pane(df: pd.DataFrame, length: int = 14) -> Dict[str, Any]:
    n = max(1, int(length))
    tr = _true_range(df["high"], df["low"], df["close"])
    atr = _wilder_rma(tr, n)
    atr_pct = (atr / df["close"].replace(0.0, np.nan)) * 100.0
    return {
        "length": n,
        "atr": _series_to_list(atr),
        "atr_pct": _series_to_list(atr_pct, decimals=4),
    }


def calc_stoch_rsi(
    df: pd.DataFrame,
    rsi_len: int = 14,
    stoch_len: int = 14,
    k_smooth: int = 3,
    d_smooth: int = 3,
) -> Dict[str, Any]:
    r_n = max(2, int(rsi_len))
    s_n = max(2, int(stoch_len))
    k_n = max(1, int(k_smooth))
    d_n = max(1, int(d_smooth))

    delta = df["close"].diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    rs = _wilder_rma(gain, r_n) / _wilder_rma(loss, r_n).replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    min_rsi = rsi.rolling(s_n, min_periods=s_n).min()
    max_rsi = rsi.rolling(s_n, min_periods=s_n).max()
    denom = (max_rsi - min_rsi).replace(0.0, np.nan)
    raw_k = ((rsi - min_rsi) / denom) * 100.0
    k = raw_k.rolling(k_n, min_periods=1).mean().clip(0.0, 100.0)
    d = k.rolling(d_n, min_periods=1).mean().clip(0.0, 100.0)

    return {
        "rsi_len": r_n,
        "stoch_len": s_n,
        "k_smooth": k_n,
        "d_smooth": d_n,
        "overbought": 80.0,
        "oversold": 20.0,
        "k": _series_to_list(k, decimals=4),
        "d": _series_to_list(d, decimals=4),
    }


def calc_adx_dmi(df: pd.DataFrame, length: int = 14) -> Dict[str, Any]:
    n = max(2, int(length))
    high = df["high"]
    low = df["low"]
    up_move = high.diff()
    down_move = -low.diff()

    plus_dm = up_move.where((up_move > down_move) & (up_move > 0.0), 0.0)
    minus_dm = down_move.where((down_move > up_move) & (down_move > 0.0), 0.0)

    tr = _true_range(high, low, df["close"])
    tr_rma = _wilder_rma(tr, n).replace(0.0, np.nan)
    plus_di = 100.0 * _wilder_rma(plus_dm, n) / tr_rma
    minus_di = 100.0 * _wilder_rma(minus_dm, n) / tr_rma

    di_sum = (plus_di + minus_di).replace(0.0, np.nan)
    dx = 100.0 * (plus_di - minus_di).abs() / di_sum
    adx = _wilder_rma(dx, n)

    return {
        "length": n,
        "adx": _series_to_list(adx, decimals=4),
        "plus_di": _series_to_list(plus_di, decimals=4),
        "minus_di": _series_to_list(minus_di, decimals=4),
    }


def calc_obv(df: pd.DataFrame, ma_length: int = 20) -> Dict[str, Any]:
    m = max(1, int(ma_length))
    close_diff = df["close"].diff().fillna(0.0)
    sign = np.where(close_diff > 0.0, 1.0, np.where(close_diff < 0.0, -1.0, 0.0))
    obv = pd.Series(sign * df["volume"].to_numpy(dtype=float), index=df.index).cumsum()
    obv_ma = obv.rolling(m, min_periods=1).mean()
    return {
        "ma_length": m,
        "obv": _series_to_list(obv, decimals=4),
        "obv_ma": _series_to_list(obv_ma, decimals=4),
    }


def calc_mfi(df: pd.DataFrame, length: int = 14) -> Dict[str, Any]:
    n = max(2, int(length))
    tp = (df["high"] + df["low"] + df["close"]) / 3.0
    rmf = tp * df["volume"].clip(lower=0.0)
    tp_diff = tp.diff()

    pos_mf = rmf.where(tp_diff > 0.0, 0.0).rolling(n, min_periods=n).sum()
    neg_mf = rmf.where(tp_diff < 0.0, 0.0).rolling(n, min_periods=n).sum()
    mfr = pos_mf / neg_mf.replace(0.0, np.nan)
    mfi = 100.0 - (100.0 / (1.0 + mfr))
    both_zero = (pos_mf == 0.0) & (neg_mf == 0.0)
    only_pos = (pos_mf > 0.0) & (neg_mf == 0.0)
    mfi = mfi.where(~both_zero, 50.0).where(~only_pos, 100.0)

    return {
        "length": n,
        "overbought": 80.0,
        "oversold": 20.0,
        "mfi": _series_to_list(mfi, decimals=4),
    }


def calc_lux_trendlines(
    df: pd.DataFrame,
    length: int = 14,
    slope_mult: float = 1.0,
    calc_method: str = "ATR",
    backpaint: bool = False,
) -> Dict[str, Any]:
    """
    LuxAlgo 'Trendlines with Breaks' implementation (non-repainting by default).

    Detects causal pivot highs/lows (`pivothigh/pivotlow` with `length` confirmation bars),
    projects descending resistance (`upper - slope_ph * n`) and ascending support
    (`lower + slope_pl * n`) trendlines via ATR / Stdev / Linreg slope, and emits
    non-repainting `BULL_BREAK` / `BEAR_BREAK` ('B') crossover events.
    """
    from datetime import datetime, timedelta, timezone  # keep local import check free

    _ = (datetime, timedelta, timezone)
    n = max(2, int(length))
    mult = max(0.05, float(slope_mult))
    method = str(calc_method or "ATR").strip().lower()
    if method not in ("atr", "stdev", "linreg"):
        method = "atr"
    bp = bool(backpaint)

    total = len(df)
    ts = _timestamps_array(df)
    high_s = df["high"].astype(float)
    low_s = df["low"].astype(float)
    close_s = df["close"].astype(float)

    high_vals = high_s.to_numpy(dtype=float)
    low_vals = low_s.to_numpy(dtype=float)
    close_vals = close_s.to_numpy(dtype=float)

    if total == 0:
        return {
            "length": n,
            "slope_mult": mult,
            "calc_method": method.upper() if method == "atr" else method.capitalize(),
            "backpaint": bp,
            "upper": [],
            "lower": [],
            "segments": [],
            "breaks": [],
            "latest": {"upper": None, "lower": None, "slope_ph": 0.0, "slope_pl": 0.0, "upos": 0, "dnos": 0, "last_break_side": None, "last_break_time": None},
        }

    if method == "stdev":
        raw_slope = close_s.rolling(n, min_periods=min(n, total)).std(ddof=0) / float(n) * mult
    elif method == "linreg":
        x = np.arange(n, dtype=float)
        x_c = x - x.mean()
        denom = float(np.sum(x_c * x_c))
        lr_arr = np.zeros(total, dtype=float)
        if denom > 0.0 and total >= n:
            for idx in range(n - 1, total):
                win = close_vals[idx - n + 1 : idx + 1]
                if np.all(np.isfinite(win)):
                    lr_arr[idx] = abs(float(np.dot(x_c, win)) / denom) / 2.0 * mult
        raw_slope = pd.Series(lr_arr, index=df.index)
    else:
        tr = _true_range(high_s, low_s, close_s)
        raw_slope = _wilder_rma(tr, n) / float(n) * mult

    slope_arr = raw_slope.to_numpy(dtype=float)
    fallback_slope = float(np.nanmedian((high_vals - low_vals))) / float(n) * mult if total > 0 else 0.0
    if not math.isfinite(fallback_slope) or fallback_slope < 0.0:
        fallback_slope = 0.0

    upper_line: List[Optional[float]] = [None] * total
    lower_line: List[Optional[float]] = [None] * total
    segments: List[Dict[str, Any]] = []
    breaks: List[Dict[str, Any]] = []

    ph_active = False
    pl_active = False
    upper = float("nan")
    lower = float("nan")
    slope_ph = 0.0
    slope_pl = 0.0
    upos = 0
    dnos = 0
    active_ph_seg: Optional[Dict[str, Any]] = None
    active_pl_seg: Optional[Dict[str, Any]] = None
    last_break_side: Optional[str] = None
    last_break_time: Optional[int] = None

    for i in range(total):
        sl_v = float(slope_arr[i]) if math.isfinite(slope_arr[i]) and slope_arr[i] > 0.0 else fallback_slope
        is_ph = False
        is_pl = False

        if i >= 2 * n:
            p = i - n
            hi_left = high_vals[p - n : p]
            hi_right = high_vals[p + 1 : i + 1]
            if len(hi_left) > 0 and len(hi_right) > 0:
                if math.isfinite(high_vals[p]) and high_vals[p] >= float(np.max(hi_left)) and high_vals[p] > float(np.max(hi_right)):
                    is_ph = True
            lo_left = low_vals[p - n : p]
            lo_right = low_vals[p + 1 : i + 1]
            if len(lo_left) > 0 and len(lo_right) > 0:
                if math.isfinite(low_vals[p]) and low_vals[p] <= float(np.min(lo_left)) and low_vals[p] < float(np.min(lo_right)):
                    is_pl = True

        if is_ph:
            p = i - n
            slope_ph = sl_v
            anchor_val = float(high_vals[p])
            proj_at_i = anchor_val - slope_ph * float(n)
            upper = proj_at_i
            ph_active = True
            upos = 0
            active_ph_seg = {
                "id": f"lux_ph_{int(ts[p])}",
                "side": "UPPER",
                "t1": int(ts[p] if bp else ts[i]),
                "p1": round(anchor_val if bp else proj_at_i, 6),
                "t2": int(ts[i]),
                "p2": round(proj_at_i, 6),
                "slope": round(slope_ph, 6),
                "broken": False,
                "break_time": None,
                "color": "#26a69a",
            }
            segments.append(active_ph_seg)
        elif ph_active:
            upper -= slope_ph

        if ph_active and math.isfinite(upper):
            u_clean = _clean_float(upper)
            if u_clean is not None:
                upper_line[i] = round(u_clean, 6)
                if active_ph_seg is not None:
                    active_ph_seg["t2"] = int(ts[i])
                    active_ph_seg["p2"] = round(u_clean, 6)
                if not is_ph and upos == 0 and math.isfinite(close_vals[i]) and close_vals[i] > u_clean:
                    upos = 1
                    last_break_side = "BULL_BREAK"
                    last_break_time = int(ts[i])
                    if active_ph_seg is not None:
                        active_ph_seg["broken"] = True
                        active_ph_seg["break_time"] = int(ts[i])
                    breaks.append({
                        "time": int(ts[i]),
                        "side": "BULL_BREAK",
                        "label": "B",
                        "price": round(float(low_vals[i]), 6),
                        "line_price": round(u_clean, 6),
                        "close": round(float(close_vals[i]), 6),
                        "position": "belowBar",
                        "color": "#26a69a",
                    })

        if is_pl:
            p = i - n
            slope_pl = sl_v
            anchor_val = float(low_vals[p])
            proj_at_i = anchor_val + slope_pl * float(n)
            lower = proj_at_i
            pl_active = True
            dnos = 0
            active_pl_seg = {
                "id": f"lux_pl_{int(ts[p])}",
                "side": "LOWER",
                "t1": int(ts[p] if bp else ts[i]),
                "p1": round(anchor_val if bp else proj_at_i, 6),
                "t2": int(ts[i]),
                "p2": round(proj_at_i, 6),
                "slope": round(slope_pl, 6),
                "broken": False,
                "break_time": None,
                "color": "#ef5350",
            }
            segments.append(active_pl_seg)
        elif pl_active:
            lower += slope_pl

        if pl_active and math.isfinite(lower):
            l_clean = _clean_float(lower)
            if l_clean is not None:
                lower_line[i] = round(l_clean, 6)
                if active_pl_seg is not None:
                    active_pl_seg["t2"] = int(ts[i])
                    active_pl_seg["p2"] = round(l_clean, 6)
                if not is_pl and dnos == 0 and math.isfinite(close_vals[i]) and close_vals[i] < l_clean:
                    dnos = 1
                    last_break_side = "BEAR_BREAK"
                    last_break_time = int(ts[i])
                    if active_pl_seg is not None:
                        active_pl_seg["broken"] = True
                        active_pl_seg["break_time"] = int(ts[i])
                    breaks.append({
                        "time": int(ts[i]),
                        "side": "BEAR_BREAK",
                        "label": "B",
                        "price": round(float(high_vals[i]), 6),
                        "line_price": round(l_clean, 6),
                        "close": round(float(close_vals[i]), 6),
                        "position": "aboveBar",
                        "color": "#ef5350",
                    })

    method_display = "ATR" if method == "atr" else ("Stdev" if method == "stdev" else "Linreg")
    return {
        "length": n,
        "slope_mult": mult,
        "calc_method": method_display,
        "backpaint": bp,
        "upper": upper_line,
        "lower": lower_line,
        "segments": segments[-18:],
        "breaks": breaks[-30:],
        "latest": {
            "upper": upper_line[-1],
            "lower": lower_line[-1],
            "slope_ph": round(float(slope_ph), 6) if math.isfinite(slope_ph) else 0.0,
            "slope_pl": round(float(slope_pl), 6) if math.isfinite(slope_pl) else 0.0,
            "upos": int(upos),
            "dnos": int(dnos),
            "last_break_side": last_break_side,
            "last_break_time": last_break_time,
        },
    }


def calc_lux_sessions(
    df: pd.DataFrame,
    show_midpoints: bool = True,
    show_sydney: bool = True,
    show_tokyo: bool = True,
    show_london: bool = True,
    show_ny: bool = True,
) -> Dict[str, Any]:
    """
    LuxAlgo Sessions converted to IST (UTC+05:30):
      - Sydney:   03:30–12:30 IST (22:00–07:00 UTC)
      - Tokyo:    05:30–14:30 IST (00:00–09:00 UTC)
      - London:   13:30–22:30 IST (08:00–17:00 UTC)
      - New York: 18:30–03:30 IST (13:00–22:00 UTC)
    Returns range boxes (`t_start, t_end, high, low, mid`) & latest session liquidity levels.
    """
    from datetime import datetime, timedelta, timezone

    ist_tz = timezone(timedelta(hours=5, minutes=30))
    ts = _timestamps_array(df)
    total = len(df)
    if total == 0:
        return {
            "show_midpoints": bool(show_midpoints),
            "sessions": [],
            "latest_sessions": {},
        }

    opens = df["open"].to_numpy(dtype=float)
    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)

    session_specs = [
        {
            "key": "Sydney",
            "enabled": bool(show_sydney),
            "start_min": 210,
            "end_min": 750,
            "overnight": False,
            "ist_window": "03:30–12:30 IST",
            "color": "rgba(171, 71, 188, 0.10)",
            "border_color": "#ab47bc",
        },
        {
            "key": "Tokyo",
            "enabled": bool(show_tokyo),
            "start_min": 330,
            "end_min": 870,
            "overnight": False,
            "ist_window": "05:30–14:30 IST",
            "color": "rgba(255, 152, 0, 0.10)",
            "border_color": "#ff9800",
        },
        {
            "key": "London",
            "enabled": bool(show_london),
            "start_min": 810,
            "end_min": 1350,
            "overnight": False,
            "ist_window": "13:30–22:30 IST",
            "color": "rgba(41, 98, 255, 0.11)",
            "border_color": "#2962ff",
        },
        {
            "key": "New York",
            "enabled": bool(show_ny),
            "start_min": 1110,
            "end_min": 210,
            "overnight": True,
            "ist_window": "18:30–03:30 IST",
            "color": "rgba(38, 166, 154, 0.11)",
            "border_color": "#26a69a",
        },
    ]

    ist_dts = [datetime.fromtimestamp(int(t), tz=ist_tz) for t in ts]
    ist_mins = [d.hour * 60 + d.minute for d in ist_dts]
    last_bar_idx = total - 1

    all_boxes: List[Dict[str, Any]] = []
    latest_sessions: Dict[str, Dict[str, Any]] = {}

    for spec in session_specs:
        if not spec["enabled"]:
            continue
        blocks: Dict[str, Dict[str, Any]] = {}
        ordered_keys: List[str] = []

        for i in range(total):
            m = ist_mins[i]
            if spec["overnight"]:
                in_sess = (m >= spec["start_min"]) or (m < spec["end_min"])
                if not in_sess:
                    continue
                day_dt = ist_dts[i] - timedelta(days=1) if m < spec["end_min"] else ist_dts[i]
            else:
                in_sess = spec["start_min"] <= m < spec["end_min"]
                if not in_sess:
                    continue
                day_dt = ist_dts[i]

            d_key = f"{spec['key']}_{day_dt.strftime('%Y-%m-%d')}"
            hi_v = float(highs[i])
            lo_v = float(lows[i])
            op_v = float(opens[i])
            cl_v = float(closes[i])
            if not (math.isfinite(hi_v) and math.isfinite(lo_v)):
                continue

            if d_key not in blocks:
                blocks[d_key] = {
                    "id": d_key.lower().replace(" ", "_"),
                    "name": spec["key"],
                    "ist_window": spec["ist_window"],
                    "date_ist": day_dt.strftime("%Y-%m-%d"),
                    "t_start": int(ts[i]),
                    "t_end": int(ts[i]),
                    "high": hi_v,
                    "low": lo_v,
                    "mid": round((hi_v + lo_v) / 2.0, 6),
                    "open_price": round(op_v, 6) if math.isfinite(op_v) else round(cl_v, 6),
                    "close_price": round(cl_v, 6) if math.isfinite(cl_v) else round(hi_v, 6),
                    "active": (i == last_bar_idx),
                    "color": spec["color"],
                    "border_color": spec["border_color"],
                    "last_idx": i,
                }
                ordered_keys.append(d_key)
            else:
                blk = blocks[d_key]
                blk["t_end"] = int(ts[i])
                blk["high"] = max(blk["high"], hi_v)
                blk["low"] = min(blk["low"], lo_v)
                blk["mid"] = round((blk["high"] + blk["low"]) / 2.0, 6)
                if math.isfinite(cl_v):
                    blk["close_price"] = round(cl_v, 6)
                blk["active"] = (i == last_bar_idx)
                blk["last_idx"] = i

        for k in ordered_keys[-6:]:
            blk = dict(blocks[k])
            blk["high"] = round(float(blk["high"]), 6)
            blk["low"] = round(float(blk["low"]), 6)
            blk.pop("last_idx", None)
            all_boxes.append(blk)

        if ordered_keys:
            latest_blk = dict(blocks[ordered_keys[-1]])
            latest_blk["high"] = round(float(latest_blk["high"]), 6)
            latest_blk["low"] = round(float(latest_blk["low"]), 6)
            latest_blk.pop("last_idx", None)
            latest_sessions[spec["key"]] = latest_blk

    all_boxes.sort(key=lambda b: (b["t_start"], b["name"]))
    return {
        "show_midpoints": bool(show_midpoints),
        "sessions": all_boxes[-24:],
        "latest_sessions": latest_sessions,
    }


# ---------------------------------------------------------------------------
# Phase 13: 6 High-Edge Non-Redundant Indicators (Strictly Causal & NaN-Free)
# ---------------------------------------------------------------------------

def _rolling_linreg_endpoint(values: np.ndarray, length: int) -> np.ndarray:
    """Causal rolling linear regression endpoint (`linreg(y, length, 0)`)."""
    n = max(2, int(length))
    total = len(values)
    out = np.full(total, np.nan, dtype=float)
    if total < n:
        return out
    x = np.arange(n, dtype=float)
    x_mean = float(x.mean())
    denom = float(np.sum((x - x_mean) ** 2))
    # Linear weights w_j so dot(window, w) equals intercept + slope * (n - 1)
    weights = (1.0 / float(n)) + ((n - 1.0 - x_mean) * (x - x_mean) / max(denom, 1e-12))
    for i in range(n - 1, total):
        win = values[i - n + 1 : i + 1]
        if np.all(np.isfinite(win)):
            out[i] = float(np.dot(win, weights))
    return out


def calc_squeeze_momentum(
    df: pd.DataFrame,
    length: int = 20,
    bb_mult: float = 2.0,
    kc_mult: float = 1.5,
) -> Dict[str, Any]:
    """
    LazyBear Squeeze Momentum Indicator:
      - Squeeze ON when BB(length, bb_mult) sits strictly inside KC(length, kc_mult).
      - Momentum histogram = causal linreg(close - avg(donchian_mid, sma(close)), length).
    """
    n = max(5, int(length))
    bb_m = max(0.5, float(bb_mult))
    kc_m = max(0.5, float(kc_mult))
    total = len(df)
    if total == 0:
        return {
            "length": n,
            "bb_mult": bb_m,
            "kc_mult": kc_m,
            "histogram": [],
            "sqz_on": [],
            "sqz_off": [],
            "colors": [],
            "latest": {"histogram": None, "sqz_on": False, "sqz_off": False, "state": "NO_SQZ"},
        }

    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)

    basis = close.rolling(n, min_periods=n).mean()
    dev = bb_m * close.rolling(n, min_periods=n).std(ddof=0)
    upper_bb = basis + dev
    lower_bb = basis - dev

    tr = _true_range(high, low, close)
    rng_ma = _wilder_rma(tr, n)
    kc_mid = close.rolling(n, min_periods=n).mean()
    upper_kc = kc_mid + kc_m * rng_ma
    lower_kc = kc_mid - kc_m * rng_ma

    sqz_on_s = ((lower_bb > lower_kc) & (upper_bb < upper_kc)).fillna(False)
    sqz_off_s = ((lower_bb < lower_kc) & (upper_bb > upper_kc)).fillna(False)

    hh = high.rolling(n, min_periods=n).max()
    ll = low.rolling(n, min_periods=n).min()
    avg_hl = 0.5 * (hh + ll)
    mid_anchor = 0.5 * (avg_hl + basis)
    val_src = (close - mid_anchor).to_numpy(dtype=float)
    hist_arr = _rolling_linreg_endpoint(val_src, n)

    hist_list = _series_to_list(hist_arr, decimals=6)
    colors: List[str] = []
    for i, val in enumerate(hist_list):
        prev = hist_list[i - 1] if i > 0 else None
        if val is None:
            colors.append("#787b86")
        elif val >= 0:
            colors.append("#26a69a" if (prev is None or val >= prev) else "#004d40")
        else:
            colors.append("#ef5350" if (prev is None or val <= prev) else "#7f1d1d")

    sqz_on_list = [bool(v) for v in sqz_on_s.to_list()]
    sqz_off_list = [bool(v) for v in sqz_off_s.to_list()]
    last_on = sqz_on_list[-1] if sqz_on_list else False
    last_off = sqz_off_list[-1] if sqz_off_list else False
    last_h = next((v for v in reversed(hist_list) if v is not None), None)
    state_lbl = "SQUEEZE_ON" if last_on else ("SQUEEZE_FIRE" if last_off else "NO_SQZ")

    return {
        "length": n,
        "bb_mult": bb_m,
        "kc_mult": kc_m,
        "histogram": hist_list,
        "sqz_on": sqz_on_list,
        "sqz_off": sqz_off_list,
        "colors": colors,
        "latest": {
            "histogram": last_h,
            "sqz_on": last_on,
            "sqz_off": last_off,
            "state": state_lbl,
        },
    }


def calc_kalman_supertrend(
    df: pd.DataFrame,
    atr_length: int = 14,
    multiplier: float = 2.5,
    process_var: float = 0.025,
    meas_var: float = 0.15,
) -> Dict[str, Any]:
    """
    Causal 1D Kalman Filter baseline ± 2.5 * ATR(14) SuperTrend.
    Eliminates EMA lag while keeping causal stop/trend latching.
    """
    n = max(2, int(atr_length))
    mult = max(0.5, float(multiplier))
    q = max(1e-5, float(process_var))
    r = max(1e-4, float(meas_var))
    size = len(df)
    if size == 0:
        return {
            "atr_length": n,
            "multiplier": mult,
            "kalman": [],
            "line": [],
            "direction": [],
            "buy_signals": [],
            "sell_signals": [],
            "latest": {"kalman": None, "line": None, "direction": 0},
        }

    close = df["close"].to_numpy(dtype=float)
    ts = _timestamps_array(df)
    tr = _true_range(df["high"], df["low"], df["close"])
    atr = _wilder_rma(tr, n).to_numpy(dtype=float)

    kf = np.full(size, np.nan, dtype=float)
    x_est = float(close[0]) if np.isfinite(close[0]) else 0.0
    p_cov = 1.0
    for i in range(size):
        z = float(close[i])
        if not np.isfinite(z):
            kf[i] = x_est
            continue
        p_pred = p_cov + q
        gain = p_pred / (p_pred + r)
        x_est = x_est + gain * (z - x_est)
        p_cov = (1.0 - gain) * p_pred
        kf[i] = x_est

    basic_ub = kf + mult * atr
    basic_lb = kf - mult * atr
    final_ub = np.full(size, np.nan, dtype=float)
    final_lb = np.full(size, np.nan, dtype=float)
    line = np.full(size, np.nan, dtype=float)
    direction = np.zeros(size, dtype=int)
    buy_signals: List[Dict[str, Any]] = []
    sell_signals: List[Dict[str, Any]] = []

    first_valid = int(np.argmax(~np.isnan(atr))) if np.any(~np.isnan(atr)) else size
    if first_valid < size:
        final_ub[first_valid] = basic_ub[first_valid]
        final_lb[first_valid] = basic_lb[first_valid]
        direction[first_valid] = 1
        line[first_valid] = final_lb[first_valid]
        for i in range(first_valid + 1, size):
            if np.isnan(atr[i]):
                continue
            prev_ub = final_ub[i - 1]
            prev_lb = final_lb[i - 1]
            prev_c = close[i - 1]
            final_ub[i] = basic_ub[i] if (np.isnan(prev_ub) or basic_ub[i] < prev_ub or prev_c > prev_ub) else prev_ub
            final_lb[i] = basic_lb[i] if (np.isnan(prev_lb) or basic_lb[i] > prev_lb or prev_c < prev_lb) else prev_lb
            prev_dir = direction[i - 1] or 1
            if prev_dir == 1:
                if close[i] < final_lb[i]:
                    direction[i] = -1
                    line[i] = final_ub[i]
                    sell_signals.append({"time": int(ts[i]), "price": round(float(close[i]), 4)})
                else:
                    direction[i] = 1
                    line[i] = final_lb[i]
            else:
                if close[i] > final_ub[i]:
                    direction[i] = 1
                    line[i] = final_lb[i]
                    buy_signals.append({"time": int(ts[i]), "price": round(float(close[i]), 4)})
                else:
                    direction[i] = -1
                    line[i] = final_ub[i]

    line_list = _series_to_list(line)
    kf_list = _series_to_list(kf)
    return {
        "atr_length": n,
        "multiplier": mult,
        "kalman": kf_list,
        "line": line_list,
        "direction": direction.tolist(),
        "buy_signals": buy_signals[-40:],
        "sell_signals": sell_signals[-40:],
        "latest": {
            "kalman": next((v for v in reversed(kf_list) if v is not None), None),
            "line": next((v for v in reversed(line_list) if v is not None), None),
            "direction": int(direction[-1]) if size > 0 else 0,
        },
    }


def calc_wavetrend(
    df: pd.DataFrame,
    n1: int = 10,
    n2: int = 21,
    ob_level: float = 53.0,
    ob_extreme: float = 60.0,
) -> Dict[str, Any]:
    """
    LazyBear WaveTrend Oscillator (`n1=10, n2=21`) with ±53 / ±60 crosses and
    strictly causal confirmed pivot divergence flags (`BULL_DIV` / `BEAR_DIV`).
    """
    c_n1 = max(2, int(n1))
    c_n2 = max(2, int(n2))
    lvl1 = float(ob_level)
    lvl2 = float(ob_extreme)
    size = len(df)
    if size == 0:
        return {
            "n1": c_n1,
            "n2": c_n2,
            "wt1": [],
            "wt2": [],
            "crosses": [],
            "divergences": [],
            "latest": {"wt1": None, "wt2": None, "cross": None, "divergence": None},
        }

    ts = _timestamps_array(df)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    close = df["close"].astype(float)
    ap = (high + low + close) / 3.0
    esa = ap.ewm(span=c_n1, min_periods=1, adjust=False).mean()
    d = (ap - esa).abs().ewm(span=c_n1, min_periods=1, adjust=False).mean().replace(0.0, np.nan)
    ci = ((ap - esa) / (0.015 * d)).fillna(0.0).clip(-150.0, 150.0)
    wt1 = ci.ewm(span=c_n2, min_periods=1, adjust=False).mean()
    wt2 = wt1.rolling(4, min_periods=1).mean()

    w1 = wt1.to_numpy(dtype=float)
    w2 = wt2.to_numpy(dtype=float)
    h_arr = high.to_numpy(dtype=float)
    l_arr = low.to_numpy(dtype=float)

    crosses: List[Dict[str, Any]] = []
    divergences: List[Dict[str, Any]] = []
    piv_lows: List[tuple[int, float, float]] = []
    piv_highs: List[tuple[int, float, float]] = []
    k = 3

    for i in range(1, size):
        if w1[i] > w2[i] and w1[i - 1] <= w2[i - 1] and (w1[i] <= -lvl1 or w2[i] <= -lvl1):
            crosses.append({
                "time": int(ts[i]),
                "side": "BULL_CROSS",
                "wt1": round(float(w1[i]), 2),
                "extreme": bool(w1[i] <= -lvl2),
            })
        elif w1[i] < w2[i] and w1[i - 1] >= w2[i - 1] and (w1[i] >= lvl1 or w2[i] >= lvl1):
            crosses.append({
                "time": int(ts[i]),
                "side": "BEAR_CROSS",
                "wt1": round(float(w1[i]), 2),
                "extreme": bool(w1[i] >= lvl2),
            })

        # Causal confirmed pivot check on p = i - k strictly using bars <= i
        if i >= 2 * k:
            p = i - k
            if w1[p] <= float(np.min(w1[p - k : i + 1])) and w1[p] < -20.0:
                if piv_lows and p - piv_lows[-1][0] >= 5:
                    prev_p, prev_l, prev_w = piv_lows[-1]
                    if l_arr[p] < prev_l and w1[p] > prev_w:
                        divergences.append({
                            "time": int(ts[i]),
                            "pivot_time": int(ts[p]),
                            "side": "BULL_DIV",
                            "wt1": round(float(w1[p]), 2),
                        })
                piv_lows.append((p, float(l_arr[p]), float(w1[p])))
            if w1[p] >= float(np.max(w1[p - k : i + 1])) and w1[p] > 20.0:
                if piv_highs and p - piv_highs[-1][0] >= 5:
                    prev_p, prev_h, prev_w = piv_highs[-1]
                    if h_arr[p] > prev_h and w1[p] < prev_w:
                        divergences.append({
                            "time": int(ts[i]),
                            "pivot_time": int(ts[p]),
                            "side": "BEAR_DIV",
                            "wt1": round(float(w1[p]), 2),
                        })
                piv_highs.append((p, float(h_arr[p]), float(w1[p])))

    w1_list = _series_to_list(w1, decimals=3)
    w2_list = _series_to_list(w2, decimals=3)
    return {
        "n1": c_n1,
        "n2": c_n2,
        "ob_level": lvl1,
        "ob_extreme": lvl2,
        "wt1": w1_list,
        "wt2": w2_list,
        "crosses": crosses[-30:],
        "divergences": divergences[-20:],
        "latest": {
            "wt1": w1_list[-1],
            "wt2": w2_list[-1],
            "cross": crosses[-1] if crosses and crosses[-1]["time"] >= int(ts[-1]) - 6 * (int(ts[-1] - ts[-2]) if size > 1 else 900) else None,
            "divergence": divergences[-1] if divergences and divergences[-1]["time"] >= int(ts[-1]) - 8 * (int(ts[-1] - ts[-2]) if size > 1 else 900) else None,
        },
    }


def calc_orderflow_sr(
    df: pd.DataFrame,
    bins: int = 20,
    lookback: int = 120,
    absorption_mult: float = 1.3,
) -> Dict[str, Any]:
    """
    Causal OrderFlow Volume Support/Resistance shelves with Buy/Sell Volume Delta
    and >1.3x institutional absorption badge (`absorption: True`).
    """
    b_cnt = max(8, min(48, int(bins)))
    lb = max(20, int(lookback))
    abs_m = max(1.05, float(absorption_mult))
    size = len(df)
    if size == 0:
        return {
            "bins": b_cnt,
            "lookback": lb,
            "absorption_mult": abs_m,
            "shelves": [],
            "nearest_resistance": [],
            "nearest_support": [],
            "latest": {"support": None, "resistance": None, "absorption_count": 0},
        }

    tail = df.iloc[-lb:]
    hi_max = float(tail["high"].max())
    lo_min = float(tail["low"].min())
    close_now = float(tail["close"].iloc[-1])
    if not (math.isfinite(hi_max) and math.isfinite(lo_min) and hi_max > lo_min):
        return {
            "bins": b_cnt,
            "lookback": lb,
            "absorption_mult": abs_m,
            "shelves": [],
            "nearest_resistance": [None] * size,
            "nearest_support": [None] * size,
            "latest": {"support": None, "resistance": None, "absorption_count": 0},
        }

    edges = np.linspace(lo_min, hi_max, b_cnt + 1)
    buy_bins = np.zeros(b_cnt, dtype=float)
    sell_bins = np.zeros(b_cnt, dtype=float)

    t_o = tail["open"].to_numpy(dtype=float)
    t_h = tail["high"].to_numpy(dtype=float)
    t_l = tail["low"].to_numpy(dtype=float)
    t_c = tail["close"].to_numpy(dtype=float)
    t_v = tail["volume"].to_numpy(dtype=float)

    for j in range(len(tail)):
        v = max(0.0, float(t_v[j])) if math.isfinite(float(t_v[j])) else 0.0
        if v <= 0:
            continue
        rng = max(float(t_h[j] - t_l[j]), 1e-9)
        clv = float(np.clip((t_c[j] - t_l[j]) / rng, 0.0, 1.0)) if rng > 1e-9 else (1.0 if t_c[j] >= t_o[j] else 0.0)
        tp = (float(t_h[j]) + float(t_l[j]) + float(t_c[j])) / 3.0
        b_idx = int(np.clip(np.searchsorted(edges, tp, side="right") - 1, 0, b_cnt - 1))
        buy_bins[b_idx] += v * clv
        sell_bins[b_idx] += v * (1.0 - clv)

    tot_bins = buy_bins + sell_bins
    med_vol = float(np.median(tot_bins[tot_bins > 0])) if np.any(tot_bins > 0) else 0.0
    shelves: List[Dict[str, Any]] = []
    for k in range(b_cnt):
        tv = float(tot_bins[k])
        if tv <= 0 or tv < med_vol * 1.1:
            continue
        bv = float(buy_bins[k])
        sv = float(sell_bins[k])
        lo_p = float(edges[k])
        hi_p = float(edges[k + 1])
        mid_p = 0.5 * (lo_p + hi_p)
        dom_ratio = max(bv, sv) / max(min(bv, sv), 1e-9)
        is_abs = dom_ratio >= abs_m
        role = "RESISTANCE" if mid_p > close_now else "SUPPORT"
        shelves.append({
            "price_low": round(lo_p, 4),
            "price_high": round(hi_p, 4),
            "price_mid": round(mid_p, 4),
            "total_volume": round(tv, 2),
            "buy_volume": round(bv, 2),
            "sell_volume": round(sv, 2),
            "delta": round(bv - sv, 2),
            "delta_ratio": round(min(dom_ratio, 99.0), 2),
            "absorption": bool(is_abs),
            "absorption_side": "BUY_ABSORPTION" if (is_abs and bv >= sv) else ("SELL_ABSORPTION" if is_abs else "BALANCED"),
            "role": role,
        })

    shelves.sort(key=lambda s: s["total_volume"], reverse=True)
    top_shelves = shelves[:8]
    top_res = sorted([s for s in top_shelves if s["price_mid"] > close_now], key=lambda s: s["price_mid"])
    top_sup = sorted([s for s in top_shelves if s["price_mid"] <= close_now], key=lambda s: s["price_mid"], reverse=True)

    # Causal rolling pivot anchor lines
    res_series = df["high"].rolling(min(lb, 24), min_periods=3).max().shift(1)
    sup_series = df["low"].rolling(min(lb, 24), min_periods=3).min().shift(1)
    abs_cnt = sum(1 for s in top_shelves if s["absorption"])

    return {
        "bins": b_cnt,
        "lookback": lb,
        "absorption_mult": abs_m,
        "shelves": top_shelves,
        "nearest_resistance": _series_to_list(res_series, decimals=4),
        "nearest_support": _series_to_list(sup_series, decimals=4),
        "latest": {
            "resistance": top_res[0]["price_mid"] if top_res else _clean_float(res_series.iloc[-1]),
            "support": top_sup[0]["price_mid"] if top_sup else _clean_float(sup_series.iloc[-1]),
            "absorption_count": int(abs_cnt),
            "top_absorption_shelf": next((s for s in top_shelves if s["absorption"]), None),
        },
    }


def calc_orb_hit_map(
    df: pd.DataFrame,
    orb_minutes: int = 15,
    min_samples: int = 3,
    min_hit_rate_pct: float = 45.0,
) -> Dict[str, Any]:
    """
    Historical ORB Hit-Rate Map across completed 15m IST Opening Range breaks
    (`VWAP`, `PDH`, `PDL`). Flags targets with `< 45%` historical hit rate for
    automatic TP capping.
    """
    _ = int(orb_minutes)
    size = len(df)
    if size < 30:
        return {
            "min_hit_rate_pct": float(min_hit_rate_pct),
            "targets": {
                "VWAP": {"price": None, "hit_rate_pct": 55.0, "hits": 0, "samples": 0, "capped": False},
                "PDH": {"price": None, "hit_rate_pct": 50.0, "hits": 0, "samples": 0, "capped": False},
                "PDL": {"price": None, "hit_rate_pct": 50.0, "hits": 0, "samples": 0, "capped": False},
            },
            "capped_targets": [],
            "latest_orb": None,
        }

    ts = _timestamps_array(df)
    dt_ist = pd.to_datetime(ts, unit="s", utc=True).tz_convert("Asia/Kolkata")
    ist_dates = dt_ist.date
    ist_mins = (dt_ist.hour * 60 + dt_ist.minute).to_numpy(dtype=int)

    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)
    vwap_raw = calc_vwap(df, show_bands=False)["vwap"]
    vwap_arr = np.array([float(v) if v is not None else np.nan for v in vwap_raw], dtype=float)

    # Build strict causal previous-day high / low (PDH / PDL)
    pdh_arr = np.full(size, np.nan, dtype=float)
    pdl_arr = np.full(size, np.nan, dtype=float)
    prev_day = None
    prev_hi = np.nan
    prev_lo = np.nan
    cur_hi = highs[0]
    cur_lo = lows[0]
    for i in range(size):
        d = ist_dates[i]
        if prev_day is None:
            prev_day = d
        elif d != prev_day:
            prev_hi, prev_lo = cur_hi, cur_lo
            cur_hi, cur_lo = highs[i], lows[i]
            prev_day = d
        else:
            cur_hi = max(cur_hi, highs[i])
            cur_lo = min(cur_lo, lows[i])
        pdh_arr[i] = prev_hi
        pdl_arr[i] = prev_lo

    # Track completed historical ORB breaks strictly inside finished 24-bar horizons
    stats = {"VWAP": [0, 0], "PDH": [0, 0], "PDL": [0, 0]}
    latest_orb: Optional[Dict[str, Any]] = None
    i = 0
    while i < size:
        m = int(ist_mins[i])
        if 810 <= m < 825 or 1140 <= m < 1155:
            tag = "LONDON" if 810 <= m < 825 else "NY"
            o_hi, o_lo = float(highs[i]), float(lows[i])
            latest_orb = {"session": tag, "time": int(ts[i]), "high": round(o_hi, 4), "low": round(o_lo, 4)}
            # Only audit ORB breakout inside strictly finished historical windows (j + 16 < size - 1)
            for j in range(i + 1, min(size, i + 13)):
                is_long = closes[j] > o_hi
                is_short = closes[j] < o_lo
                if not (is_long or is_short):
                    continue
                if j + 16 >= size:
                    break
                # Evaluate whether VWAP / PDH / PDL was touched before opposing ORB side within 20 bars
                end_h = min(size, j + 21)
                fut_h = highs[j + 1 : end_h]
                fut_l = lows[j + 1 : end_h]
                sl_lvl = o_lo if is_long else o_hi
                sl_idx = np.where((fut_l <= sl_lvl) if is_long else (fut_h >= sl_lvl))[0]
                cut = int(sl_idx[0]) + 1 if len(sl_idx) > 0 else len(fut_h)

                for key_t, lvl_t in (("VWAP", vwap_arr[j]), ("PDH", pdh_arr[j]), ("PDL", pdl_arr[j])):
                    if not (math.isfinite(lvl_t) and lvl_t > 0):
                        continue
                    if is_long and lvl_t > closes[j]:
                        stats[key_t][1] += 1
                        if np.any(fut_h[:cut] >= lvl_t):
                            stats[key_t][0] += 1
                    elif is_short and lvl_t < closes[j]:
                        stats[key_t][1] += 1
                        if np.any(fut_l[:cut] <= lvl_t):
                            stats[key_t][0] += 1
                break
        i += 1

    latest_prices = {
        "VWAP": _clean_float(vwap_arr[-1]),
        "PDH": _clean_float(pdh_arr[-1]),
        "PDL": _clean_float(pdl_arr[-1]),
    }
    targets_out: Dict[str, Dict[str, Any]] = {}
    capped_targets: List[str] = []
    for k_t in ("VWAP", "PDH", "PDL"):
        hits, smp = stats[k_t]
        hr = round((hits / smp) * 100.0, 1) if smp > 0 else 50.0
        is_capped = bool(smp >= min_samples and hr < float(min_hit_rate_pct))
        if is_capped:
            capped_targets.append(k_t)
        targets_out[k_t] = {
            "price": round(float(latest_prices[k_t]), 4) if latest_prices[k_t] is not None else None,
            "hit_rate_pct": hr,
            "hits": hits,
            "samples": smp,
            "capped": is_capped,
        }

    return {
        "min_hit_rate_pct": float(min_hit_rate_pct),
        "targets": targets_out,
        "capped_targets": capped_targets,
        "latest_orb": latest_orb,
    }


def evaluate_orb_target_cap(
    df_ohlcv: pd.DataFrame,
    entry: float,
    side: str,
    tp_price: float,
    sl_price: float,
    orb_map: Optional[Dict[str, Any]] = None,
) -> Tuple[float, bool, Dict[str, Any]]:
    """Auto-cap TP at or below any ORB map target (`VWAP`, `PDH`, `PDL`) with `< 45%` hit rate."""
    omap = orb_map if orb_map is not None else calc_orb_hit_map(df_ohlcv)
    capped = False
    adj_tp = float(tp_price)
    capped_list = set(omap.get("capped_targets") or [])
    if not capped_list:
        return round(adj_tp, 4), False, omap

    targets = omap.get("targets") or {}
    if side == "LONG":
        for k_t in capped_list:
            px = _clean_float((targets.get(k_t) or {}).get("price"))
            if px is not None and entry < px < adj_tp:
                adj_tp = px
                capped = True
        adj_tp = max(adj_tp, entry + max(abs(entry - sl_price) * 0.8, 1e-6))
    else:
        for k_t in capped_list:
            px = _clean_float((targets.get(k_t) or {}).get("price"))
            if px is not None and adj_tp < px < entry:
                adj_tp = px
                capped = True
        adj_tp = min(adj_tp, entry - max(abs(sl_price - entry) * 0.8, 1e-6))
    return round(float(adj_tp), 4), capped, omap


def calc_knn_grader(
    df: pd.DataFrame,
    k: int = 15,
    forward_bars: int = 8,
    max_history: int = 400,
) -> Dict[str, Any]:
    """
    Causal k=15 Cosine-Similarity Signal Grader on 4 standardized features:
    `(RSI_14, ATR_pct, Vol_ratio, EMA200_dist)`.
    Strictly scans completed historical states at `j <= i - forward_bars` so zero future
    outcomes ever leak into bar `i`. Returns 1-4 Quality Grade & Neighbor Win%.
    """
    knn_k = max(3, int(k))
    fwd = max(2, int(forward_bars))
    size = len(df)
    if size == 0:
        return {
            "k": knn_k,
            "forward_bars": fwd,
            "grades": [],
            "win_pcts": [],
            "latest": {"grade": 2, "win_pct": 50.0, "bull_win_pct": 50.0, "bear_win_pct": 50.0, "neighbors": 0},
        }

    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    vol = df["volume"].astype(float).clip(lower=0.0)

    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    rs = _wilder_rma(gain, 14) / _wilder_rma(loss, 14).replace(0.0, np.nan)
    rsi = (100.0 - (100.0 / (1.0 + rs))).fillna(50.0)

    tr = _true_range(high, low, close)
    atr = _wilder_rma(tr, 14)
    atr_pct = ((atr / close.replace(0.0, np.nan)) * 100.0).fillna(0.5)

    vol_ma20 = vol.rolling(20, min_periods=1).mean().replace(0.0, np.nan)
    vol_ratio = (vol / vol_ma20).fillna(1.0).clip(0.0, 10.0)

    ema200 = close.ewm(span=200, min_periods=1, adjust=False).mean().replace(0.0, np.nan)
    ema_dist = (((close - ema200) / ema200) * 100.0).fillna(0.0)

    raw_mat = np.column_stack([
        rsi.to_numpy(dtype=float),
        atr_pct.to_numpy(dtype=float),
        vol_ratio.to_numpy(dtype=float),
        ema_dist.to_numpy(dtype=float),
    ])

    # Strictly causal z-score normalization over prior rolling 200 bars
    feats = np.zeros_like(raw_mat, dtype=float)
    for col_i in range(4):
        s_col = pd.Series(raw_mat[:, col_i])
        r_m = s_col.rolling(200, min_periods=20).mean().bfill().fillna(0.0)
        r_s = s_col.rolling(200, min_periods=20).std(ddof=0).replace(0.0, 1.0).bfill().fillna(1.0)
        feats[:, col_i] = np.nan_to_num(((s_col - r_m) / r_s).to_numpy(dtype=float), nan=0.0).clip(-4.0, 4.0)

    norms = np.linalg.norm(feats, axis=1).clip(min=1e-9)
    close_arr = close.to_numpy(dtype=float)

    grades: List[Optional[int]] = [None] * size
    win_pcts: List[Optional[float]] = [None] * size
    latest_bull = 50.0
    latest_bear = 50.0
    latest_neighbors = 0

    eval_start = 30 + fwd
    for i in range(eval_start, size):
        hi_cand = i - fwd
        lo_cand = max(20, hi_cand - int(max_history))
        if hi_cand - lo_cand < knn_k:
            grades[i] = 2
            win_pcts[i] = 50.0
            continue
        q_vec = feats[i]
        cands = feats[lo_cand:hi_cand]
        sims = (cands @ q_vec) / (norms[lo_cand:hi_cand] * norms[i])
        top_k_idx = np.argpartition(sims, -knn_k)[-knn_k:]
        cand_indices = lo_cand + top_k_idx
        fwd_rets = (close_arr[cand_indices + fwd] - close_arr[cand_indices]) / np.maximum(close_arr[cand_indices], 1e-9)

        bull_wr = float(np.mean(fwd_rets > 0.0) * 100.0)
        bear_wr = float(np.mean(fwd_rets < 0.0) * 100.0)
        dom_wr = round(max(bull_wr, bear_wr), 1)
        grade = 4 if dom_wr >= 65.0 else (3 if dom_wr >= 55.0 else (2 if dom_wr >= 45.0 else 1))
        grades[i] = int(grade)
        win_pcts[i] = dom_wr
        if i == size - 1:
            latest_bull = round(bull_wr, 1)
            latest_bear = round(bear_wr, 1)
            latest_neighbors = knn_k

    last_grade = next((g for g in reversed(grades) if g is not None), 2)
    last_wr = next((w for w in reversed(win_pcts) if w is not None), 50.0)
    return {
        "k": knn_k,
        "forward_bars": fwd,
        "grades": grades,
        "win_pcts": win_pcts,
        "latest": {
            "grade": int(last_grade),
            "win_pct": float(last_wr),
            "bull_win_pct": float(latest_bull),
            "bear_win_pct": float(latest_bear),
            "neighbors": int(latest_neighbors),
        },
    }


# ---------------------------------------------------------------------------
# Unified Dispatch & Payload Builder
# ---------------------------------------------------------------------------

def compute_single_indicator(
    df: pd.DataFrame,
    ind_id: str,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compute a single indicator by ID (`ema_9`, `bb`, `rsi`, etc.) with custom params."""
    p = dict(params or {})
    key = str(ind_id).strip().lower()

    if key in ("ema_9", "ema_20", "ema_50", "ema_200") or key.startswith("ema"):
        default_len = int(key.split("_")[1]) if "_" in key and key.split("_")[1].isdigit() else 20
        return {"id": key, "pane": "overlay", "data": calc_ema(df, length=int(p.get("length", default_len)))}
    if key == "sma_9" or key.startswith("sma"):
        default_len = int(key.split("_")[1]) if "_" in key and key.split("_")[1].isdigit() else 9
        return {"id": key, "pane": "overlay", "data": calc_sma(df, length=int(p.get("length", default_len)))}
    if key in ("bb", "bollinger", "bollinger_bands"):
        return {
            "id": "bb",
            "pane": "overlay",
            "data": calc_bollinger_bands(df, length=int(p.get("length", 20)), std_dev=float(p.get("std_dev", 2.0))),
        }
    if key in ("kc", "keltner", "keltner_channels"):
        return {
            "id": "kc",
            "pane": "overlay",
            "data": calc_keltner_channels(df, length=int(p.get("length", 20)), atr_mult=float(p.get("atr_mult", 1.5))),
        }
    if key == "supertrend":
        return {
            "id": "supertrend",
            "pane": "overlay",
            "data": calc_supertrend(
                df,
                atr_length=int(p.get("atr_length", 10)),
                multiplier=float(p.get("multiplier", 3.0)),
            ),
        }
    if key == "ichimoku":
        return {
            "id": "ichimoku",
            "pane": "overlay",
            "data": calc_ichimoku(
                df,
                tenkan_len=int(p.get("tenkan_len", 9)),
                kijun_len=int(p.get("kijun_len", 26)),
                senkou_b_len=int(p.get("senkou_b_len", 52)),
                displacement=int(p.get("displacement", 26)),
            ),
        }
    if key in ("psar", "parabolic_sar"):
        return {
            "id": "psar",
            "pane": "overlay",
            "data": calc_psar(df, step=float(p.get("step", 0.02)), max_step=float(p.get("max_step", 0.20))),
        }
    if key == "vwap":
        return {"id": "vwap", "pane": "overlay", "data": calc_vwap(df, show_bands=bool(p.get("show_bands", True)))}
    if key in ("pivots", "auto_pivots", "sr"):
        return {
            "id": "pivots",
            "pane": "overlay",
            "data": calc_pivots(df, left=int(p.get("left", 5)), right=int(p.get("right", 5))),
        }
    if key == "vpvr":
        return {
            "id": "vpvr",
            "pane": "overlay",
            "data": calc_vpvr(df, bins=int(p.get("bins", 24)), lookback=int(p.get("lookback", 200))),
        }
    if key in ("lux_trendlines", "trendlines_with_breaks", "luxalgo_trendlines"):
        return {
            "id": "lux_trendlines",
            "pane": "overlay",
            "data": calc_lux_trendlines(
                df,
                length=int(p.get("length", 14)),
                slope_mult=float(p.get("slope_mult", 1.0)),
                calc_method=str(p.get("calc_method", "ATR")),
                backpaint=bool(p.get("backpaint", False)),
            ),
        }
    if key in ("lux_sessions", "luxalgo_sessions", "sessions"):
        return {
            "id": "lux_sessions",
            "pane": "overlay",
            "data": calc_lux_sessions(
                df,
                show_midpoints=bool(p.get("show_midpoints", True)),
                show_sydney=bool(p.get("show_sydney", True)),
                show_tokyo=bool(p.get("show_tokyo", True)),
                show_london=bool(p.get("show_london", True)),
                show_ny=bool(p.get("show_ny", True)),
            ),
        }
    if key == "volume":
        return {"id": "volume", "pane": "oscillator", "data": calc_volume_pane(df, ma_length=int(p.get("ma_length", 20)))}
    if key == "rsi":
        return {
            "id": "rsi",
            "pane": "oscillator",
            "data": calc_rsi(df, length=int(p.get("length", 14)), ma_length=int(p.get("ma_length", 14))),
        }
    if key == "macd":
        return {
            "id": "macd",
            "pane": "oscillator",
            "data": calc_macd(
                df,
                fast=int(p.get("fast", 12)),
                slow=int(p.get("slow", 26)),
                signal=int(p.get("signal", 9)),
            ),
        }
    if key == "atr":
        return {"id": "atr", "pane": "oscillator", "data": calc_atr_pane(df, length=int(p.get("length", 14)))}
    if key in ("stoch_rsi", "stochrsi"):
        return {
            "id": "stoch_rsi",
            "pane": "oscillator",
            "data": calc_stoch_rsi(
                df,
                rsi_len=int(p.get("rsi_len", 14)),
                stoch_len=int(p.get("stoch_len", 14)),
                k_smooth=int(p.get("k_smooth", 3)),
                d_smooth=int(p.get("d_smooth", 3)),
            ),
        }
    if key in ("adx_dmi", "adx", "dmi"):
        return {"id": "adx_dmi", "pane": "oscillator", "data": calc_adx_dmi(df, length=int(p.get("length", 14)))}
    if key == "obv":
        return {"id": "obv", "pane": "oscillator", "data": calc_obv(df, ma_length=int(p.get("ma_length", 20)))}
    if key == "mfi":
        return {"id": "mfi", "pane": "oscillator", "data": calc_mfi(df, length=int(p.get("length", 14)))}
    if key in ("squeeze_momentum", "sqz_mom", "lazybear_squeeze"):
        return {
            "id": "squeeze_momentum",
            "pane": "oscillator",
            "data": calc_squeeze_momentum(
                df,
                length=int(p.get("length", 20)),
                bb_mult=float(p.get("bb_mult", 2.0)),
                kc_mult=float(p.get("kc_mult", 1.5)),
            ),
        }
    if key in ("kalman_supertrend", "kalman_st"):
        return {
            "id": "kalman_supertrend",
            "pane": "overlay",
            "data": calc_kalman_supertrend(
                df,
                atr_length=int(p.get("atr_length", 14)),
                multiplier=float(p.get("multiplier", 2.5)),
            ),
        }
    if key in ("wavetrend", "wt", "lazybear_wavetrend"):
        return {
            "id": "wavetrend",
            "pane": "oscillator",
            "data": calc_wavetrend(
                df,
                n1=int(p.get("n1", 10)),
                n2=int(p.get("n2", 21)),
            ),
        }
    if key in ("orderflow_sr", "of_sr", "orderflow"):
        return {
            "id": "orderflow_sr",
            "pane": "overlay",
            "data": calc_orderflow_sr(
                df,
                bins=int(p.get("bins", 20)),
                lookback=int(p.get("lookback", 120)),
                absorption_mult=float(p.get("absorption_mult", 1.3)),
            ),
        }
    if key in ("orb_hit_map", "orb_hit_rate", "orb_map"):
        return {
            "id": "orb_hit_map",
            "pane": "overlay",
            "data": calc_orb_hit_map(df, orb_minutes=int(p.get("orb_minutes", 15))),
        }
    if key in ("knn_grader", "knn", "knn_signal_grader"):
        return {
            "id": "knn_grader",
            "pane": "oscillator",
            "data": calc_knn_grader(
                df,
                k=int(p.get("k", 15)),
                forward_bars=int(p.get("forward_bars", 8)),
            ),
        }

    if key in ("order_blocks", "order_block", "ob", "smc_ob"):
        return {
            "id": "order_blocks",
            "pane": "overlay",
            "data": calc_order_blocks(
                df,
                swing_lookback=int(p.get("swing_lookback", 5)),
                impulse_lookback=int(p.get("impulse_lookback", 10)),
            ),
        }

    if key in ("whale_liquidity", "whale_bank_liquidity", "whale_psychology", "whale"):
        from backend.whale_psychology import analyze_whale_psychology, compute_causal_whale_arrays

        sym_arg = str(p.get("symbol") or (getattr(df, "attrs", None) or {}).get("symbol") or "ETHUSD").upper()
        ctx = compute_causal_whale_arrays(
            df,
            symbol=sym_arg,
            eq_atr_mult=float(p.get("eq_atr_mult", 0.15)),
            sweep_vol_mult=float(p.get("sweep_vol_mult", 1.6)),
            absorb_vol_mult=float(p.get("absorb_vol_mult", 1.8)),
        )
        wp = analyze_whale_psychology(df, symbol=sym_arg)
        wp["eq_atr_mult"] = float(p.get("eq_atr_mult", 0.15))
        wp["sweep_vol_mult"] = float(p.get("sweep_vol_mult", 1.6))
        wp["absorb_vol_mult"] = float(p.get("absorb_vol_mult", 1.8))
        wp["pool_count"] = len(ctx.get("liquidity_lines") or [])
        return {
            "id": "whale_liquidity",
            "pane": "overlay",
            "data": wp,
        }

    raise ValueError(f"Unknown indicator '{ind_id}'.")


DEFAULT_INDICATOR_IDS: Tuple[str, ...] = (
    "ema_20",
    "ema_50",
    "ema_200",
    "vwap",
    "lux_trendlines",
    "lux_sessions",
    "volume",
    "rsi",
)


def compute_indicators_payload(
    df_ohlcv: pd.DataFrame,
    indicators: Optional[Sequence[Dict[str, Any] | str]] = None,
) -> Dict[str, Any]:
    """
    Compute requested indicators on OHLCV DataFrame and return a JSON-safe payload
    aligned to `timestamps`.
    """
    work = _normalize_ohlcv_df(df_ohlcv)
    timestamps = [int(t) for t in _timestamps_array(work)] if not work.empty else []

    specs: List[Tuple[str, Dict[str, Any]]] = []
    if indicators is None:
        specs = [(ind, {}) for ind in DEFAULT_INDICATOR_IDS]
    else:
        for item in indicators:
            if isinstance(item, str):
                specs.append((item, {}))
            elif isinstance(item, dict) and item.get("id"):
                specs.append((str(item["id"]), dict(item.get("params") or {})))

    computed: Dict[str, Any] = {}
    for ind_id, params in specs:
        res = compute_single_indicator(work, ind_id, params)
        computed[res["id"]] = {
            "pane": res["pane"],
            **res["data"],
        }

    return {
        "count": len(timestamps),
        "timestamps": timestamps,
        "catalog": INDICATOR_CATALOG,
        "indicators": computed,
    }
