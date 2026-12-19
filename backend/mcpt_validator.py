"""
Quant Hydra — backend/mcpt_validator.py
=======================================
`neurotrader`-style Monte Carlo Permutation Test (MCPT) & Parameter Stability Engine.

Features:
    • Bar-level position vector (`[-1, 0, +1]`) construction from causal signals
    • Vectorized forward log-return scoring (`pos[t] * log_ret[t+1]`) & Profit Factor
    • `permute_bars(df, start_index=0)`: shuffles relative log intrabar ranges
      `(H-O, L-O, C-O)` and bar-to-bar gaps `(O_t - C_{t-1})` while mathematically
      preserving start & end cumulative prices
    • In-Sample MCPT (`200` permutations) & Walk-Forward MCPT (`start_index=train_window`,
      `100` permutations) with histogram bins and significance badges:
        - `PASS` if `p < 0.01`
        - `MARGINAL` if `0.01 <= p < 0.05`
        - `OVERFIT_WARNING` ("OVERFIT WARNING") if `p >= 0.05`
    • Parameter Stability Plateau grid check around active strategy parameters
"""

from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from core.data_collector import load_candles, normalize_resolution
from core.features import compute_features


def _finite(v: Any, default: float = 0.0) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else float(default)
    except Exception:
        return float(default)


def _extract_ts_array(df: pd.DataFrame) -> np.ndarray:
    n = len(df)
    if n == 0:
        return np.zeros(0, dtype=np.int64)
    if "timestamp" in df.columns:
        ts = pd.to_numeric(df["timestamp"], errors="coerce").fillna(0).to_numpy(dtype=np.int64)
    elif "time" in df.columns:
        ts = pd.to_numeric(df["time"], errors="coerce").fillna(0).to_numpy(dtype=np.int64)
    else:
        idx_s = pd.to_numeric(pd.Series(df.index), errors="coerce")
        if idx_s.notna().all():
            ts = idx_s.to_numpy(dtype=np.int64)
        else:
            ts = np.arange(n, dtype=np.int64)
    if len(ts) > 0 and int(np.max(ts)) > 10_000_000_000:
        ts = ts // 1000
    return ts


def permute_bars(
    df: pd.DataFrame,
    start_index: int = 0,
    seed: Optional[int] = None,
) -> pd.DataFrame:
    """Shuffle relative log intrabar ranges (H-O, L-O, C-O) and bar gaps (O_t - C_{t-1}) preserving start/end prices.

    Bars ``0 .. start_index`` remain fixed anchors (used intact as Walk-Forward training anchor),
    while bars ``start_index + 1 .. N - 1`` are reconstructed from independently permuted
    relative log gaps and relative log OHLC bar bodies/wicks. Because permutation preserves sums
    of ``log(O_t / C_{t-1}) + log(C_t / O_t)``, both ``df.open.iloc[0]`` and ``df.close.iloc[-1]``
    (as well as ``df.close.iloc[start_index]``) are preserved exactly.
    """
    if df is None or len(df) < 3:
        return df.copy() if df is not None else pd.DataFrame()

    n = len(df)
    s_idx = max(0, min(int(start_index), n - 2))
    perm_start = s_idx + 1
    m = n - perm_start
    if m < 2:
        return df.copy()

    rng = np.random.default_rng(seed)

    o = np.maximum(df["open"].to_numpy(dtype=np.float64), 1e-12)
    h = np.maximum(df["high"].to_numpy(dtype=np.float64), 1e-12)
    l = np.maximum(df["low"].to_numpy(dtype=np.float64), 1e-12)
    c = np.maximum(df["close"].to_numpy(dtype=np.float64), 1e-12)

    lo = np.log(o)
    lh = np.log(h)
    ll = np.log(l)
    lc = np.log(c)

    # Relative log gaps & intrabar ranges
    r_gap = lo[perm_start:] - lc[perm_start - 1 : n - 1]
    r_h = np.maximum(0.0, lh[perm_start:] - lo[perm_start:])
    r_l = np.minimum(0.0, ll[perm_start:] - lo[perm_start:])
    r_c = lc[perm_start:] - lo[perm_start:]

    perm_gap_idx = rng.permutation(m)
    perm_bar_idx = rng.permutation(m)

    r_gap_s = r_gap[perm_gap_idx]
    r_h_s = r_h[perm_bar_idx]
    r_l_s = r_l[perm_bar_idx]
    r_c_s = r_c[perm_bar_idx]

    # Exact telescoping reconstruction preserves start[0..s_idx] and exact final close[-1]
    step_c = r_gap_s + r_c_s
    new_lc_tail = lc[s_idx] + np.cumsum(step_c)
    new_lo_tail = new_lc_tail - r_c_s
    new_lh_tail = new_lo_tail + r_h_s
    new_ll_tail = new_lo_tail + r_l_s

    new_lo = np.concatenate([lo[:perm_start], new_lo_tail])
    new_lh = np.concatenate([lh[:perm_start], new_lh_tail])
    new_ll = np.concatenate([ll[:perm_start], new_ll_tail])
    new_lc = np.concatenate([lc[:perm_start], new_lc_tail])

    out = df.copy()
    out["open"] = np.exp(new_lo)
    out["high"] = np.exp(new_lh)
    out["low"] = np.exp(new_ll)
    out["close"] = np.exp(new_lc)

    # Maintain consistency so high >= max(open, close) and low <= min(open, close)
    oc_max = np.maximum(out["open"].to_numpy(), out["close"].to_numpy())
    oc_min = np.minimum(out["open"].to_numpy(), out["close"].to_numpy())
    out["high"] = np.maximum(out["high"].to_numpy(), oc_max)
    out["low"] = np.minimum(out["low"].to_numpy(), oc_min)

    if "volume" in out.columns:
        vol = np.nan_to_num(out["volume"].to_numpy(dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
        new_vol = np.concatenate([vol[:perm_start], vol[perm_start:][perm_bar_idx]])
        out["volume"] = new_vol

    return out


def compute_log_return_series(df: pd.DataFrame) -> np.ndarray:
    """Compute forward 1-bar log returns log_ret[t] = log(close[t+1] / close[t]) (0 on final bar)."""
    if df is None or len(df) < 2:
        return np.zeros(len(df) if df is not None else 0, dtype=np.float64)
    c = np.maximum(np.nan_to_num(df["close"].to_numpy(dtype=np.float64), nan=1.0), 1e-12)
    log_c = np.log(c)
    fwd = np.zeros(len(c), dtype=np.float64)
    fwd[:-1] = log_c[1:] - log_c[:-1]
    return np.nan_to_num(fwd, nan=0.0, posinf=0.0, neginf=0.0)


def compute_position_vector(
    df: pd.DataFrame,
    signals: Sequence[Any],
    *,
    max_hold_bars: int = 24,
) -> np.ndarray:
    """Convert causal TradeSignals into bar-level position vector `pos` in {-1, 0, +1}."""
    n = len(df)
    if n == 0 or not signals:
        return np.zeros(n, dtype=np.float64)

    ts_arr = _extract_ts_array(df)
    ts_to_idx: Dict[int, int] = {int(t): idx for idx, t in enumerate(ts_arr)}
    h = np.nan_to_num(df["high"].to_numpy(dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
    l = np.nan_to_num(df["low"].to_numpy(dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)

    sig_at_idx: Dict[int, Any] = {}
    for sig in signals:
        ts_val = int(sig["timestamp"] if isinstance(sig, dict) else getattr(sig, "timestamp", 0))
        idx = ts_to_idx.get(ts_val)
        if idx is not None and 0 <= idx < n and idx not in sig_at_idx:
            sig_at_idx[idx] = sig

    pos = np.zeros(n, dtype=np.float64)
    cur_pos = 0.0
    cur_sl = 0.0
    cur_tp = 0.0
    entry_idx = -1

    for i in range(n):
        if cur_pos != 0.0 and i > entry_idx:
            # Causal barrier check on bar i
            if cur_pos > 0.0:
                if (cur_sl > 0.0 and l[i] <= cur_sl) or (cur_tp > 0.0 and h[i] >= cur_tp):
                    cur_pos = 0.0
            else:
                if (cur_sl > 0.0 and h[i] >= cur_sl) or (cur_tp > 0.0 and l[i] <= cur_tp):
                    cur_pos = 0.0
            if cur_pos != 0.0 and max_hold_bars > 0 and (i - entry_idx) >= max_hold_bars:
                cur_pos = 0.0

        sig = sig_at_idx.get(i)
        if sig is not None:
            side_raw = str(sig["side"] if isinstance(sig, dict) else getattr(sig, "side", "")).upper()
            new_pos = 1.0 if side_raw in ("LONG", "BUY") else (-1.0 if side_raw in ("SHORT", "SELL") else 0.0)
            if new_pos != 0.0 and (cur_pos == 0.0 or new_pos != cur_pos):
                cur_pos = new_pos
                cur_sl = float(sig["stop_loss"] if isinstance(sig, dict) else getattr(sig, "stop_loss", 0.0) or 0.0)
                cur_tp = float(sig["take_profit"] if isinstance(sig, dict) else getattr(sig, "take_profit", 0.0) or 0.0)
                entry_idx = i

        pos[i] = cur_pos

    return pos


def score_position_log_returns(
    pos: np.ndarray,
    log_ret_next: np.ndarray,
) -> Dict[str, Any]:
    """Compute vectorized `pos[t] * log_ret[t+1]` Profit Factor, Net Log Return & Sharpe."""
    if len(pos) == 0 or len(pos) != len(log_ret_next):
        return {
            "profit_factor": 0.0,
            "net_log_return": 0.0,
            "sharpe": 0.0,
            "active_bars": 0,
            "signal_bars": 0,
            "win_bar_rate_pct": 0.0,
        }

    p = np.clip(np.nan_to_num(pos, nan=0.0, posinf=0.0, neginf=0.0), -1.0, 1.0)
    r = np.nan_to_num(log_ret_next, nan=0.0, posinf=0.0, neginf=0.0)
    bar_ret = p * r

    active_mask = p != 0.0
    active_bars = int(np.sum(active_mask))
    if active_bars == 0:
        return {
            "profit_factor": 0.0,
            "net_log_return": 0.0,
            "sharpe": 0.0,
            "active_bars": 0,
            "signal_bars": 0,
            "win_bar_rate_pct": 0.0,
        }

    pos_ret = bar_ret[bar_ret > 0.0]
    neg_ret = bar_ret[bar_ret < 0.0]
    gross_win = float(np.sum(pos_ret))
    gross_loss = float(np.abs(np.sum(neg_ret)))

    if gross_loss > 1e-12:
        pf = min(10.0, gross_win / gross_loss)
    elif gross_win > 1e-12:
        pf = 5.0
    else:
        pf = 1.0

    net_log = float(np.sum(bar_ret))
    active_rets = bar_ret[active_mask]
    std_r = float(np.std(active_rets))
    sharpe = (float(np.mean(active_rets)) / std_r * math.sqrt(min(len(active_rets), 252 * 4))) if std_r > 1e-12 else 0.0
    win_rate = float(np.mean(active_rets > 0.0) * 100.0) if len(active_rets) > 0 else 0.0

    # Approximate entries count by position transitions into non-zero state
    prev_p = np.concatenate([[0.0], p[:-1]])
    entries = int(np.sum((p != 0.0) & (p != prev_p)))

    return {
        "profit_factor": round(_finite(pf, 0.0), 4),
        "net_log_return": round(_finite(net_log, 0.0), 6),
        "sharpe": round(_finite(sharpe, 0.0), 4),
        "active_bars": active_bars,
        "signal_bars": entries,
        "win_bar_rate_pct": round(_finite(win_rate, 0.0), 2),
    }


def _fast_mcpt_features(df: pd.DataFrame) -> pd.DataFrame:
    """Fast vectorized causal feature table mirroring compute_features columns for high-speed MCPT."""
    n = len(df)
    work = df.copy()
    o = np.nan_to_num(work["open"].to_numpy(dtype=np.float64), nan=0.0)
    h = np.nan_to_num(work["high"].to_numpy(dtype=np.float64), nan=0.0)
    l = np.nan_to_num(work["low"].to_numpy(dtype=np.float64), nan=0.0)
    c = np.nan_to_num(work["close"].to_numpy(dtype=np.float64), nan=0.0)
    v = np.nan_to_num(work["volume"].to_numpy(dtype=np.float64), nan=0.0) if "volume" in work.columns else np.ones(n, dtype=np.float64)

    close_s = pd.Series(c, index=work.index)
    high_s = pd.Series(h, index=work.index)
    low_s = pd.Series(l, index=work.index)
    vol_s = pd.Series(v, index=work.index)

    prev_c = np.empty(n, dtype=np.float64)
    prev_c[0] = c[0]
    if n > 1:
        prev_c[1:] = c[:-1]
    tr = np.maximum(h - l, np.maximum(np.abs(h - prev_c), np.abs(l - prev_c)))
    atr_14 = pd.Series(tr, index=work.index).ewm(alpha=1.0 / 14.0, adjust=False, min_periods=1).mean()

    ema21 = close_s.ewm(span=21, adjust=False).mean()
    ema50 = close_s.ewm(span=50, adjust=False).mean()
    ema200 = close_s.ewm(span=200, adjust=False).mean()

    # Fast causal ADX(14)
    up_move = high_s.diff().fillna(0.0)
    dn_move = (-low_s.diff()).fillna(0.0)
    plus_dm = np.where((up_move > dn_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((dn_move > up_move) & (dn_move > 0), dn_move, 0.0)
    atr_nz = atr_14.replace(0.0, np.nan)
    plus_di = 100.0 * pd.Series(plus_dm, index=work.index).ewm(alpha=1.0 / 14.0, adjust=False).mean() / atr_nz
    minus_di = 100.0 * pd.Series(minus_dm, index=work.index).ewm(alpha=1.0 / 14.0, adjust=False).mean() / atr_nz
    dx = (100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan)).fillna(20.0)
    adx_14 = dx.ewm(alpha=1.0 / 14.0, adjust=False).mean().fillna(20.0)

    vol_mean = vol_s.rolling(20, min_periods=1).mean()
    vol_std = vol_s.rolling(20, min_periods=1).std().replace(0.0, np.nan)
    vol_z = ((vol_s - vol_mean) / vol_std).fillna(0.0)

    sw_hi = high_s.rolling(20, min_periods=1).max().shift(1).bfill()
    sw_lo = low_s.rolling(20, min_periods=1).min().shift(1).bfill()
    don_hi = high_s.rolling(24, min_periods=1).max().shift(1).bfill()
    don_lo = low_s.rolling(24, min_periods=1).min().shift(1).bfill()
    ext_hi = high_s.rolling(48, min_periods=1).max().shift(1).bfill()
    ext_lo = low_s.rolling(48, min_periods=1).min().shift(1).bfill()

    # Causal FVG & sweep flags
    bull_fvg = np.zeros(n, dtype=bool)
    bear_fvg = np.zeros(n, dtype=bool)
    fvg_top = np.full(n, np.nan, dtype=np.float64)
    fvg_bot = np.full(n, np.nan, dtype=np.float64)
    if n >= 3:
        bull_fvg[2:] = (l[2:] > h[:-2]) & (c[1:-1] > o[1:-1])
        bear_fvg[2:] = (h[2:] < l[:-2]) & (c[1:-1] < o[1:-1])
        fvg_top[2:] = np.where(bull_fvg[2:], l[2:], np.where(bear_fvg[2:], l[:-2], np.nan))
        fvg_bot[2:] = np.where(bull_fvg[2:], h[:-2], np.where(bear_fvg[2:], h[2:], np.nan))

    bull_sweep = (l < sw_lo.to_numpy()) & (c > sw_lo.to_numpy())
    bear_sweep = (h > sw_hi.to_numpy()) & (c < sw_hi.to_numpy())
    atr_arr = atr_14.to_numpy(dtype=np.float64)
    body = np.abs(c - o)
    bull_disp = (c > o) & (body > 0.7 * atr_arr)
    bear_disp = (c < o) & (body > 0.7 * atr_arr)

    ts = _extract_ts_array(work)
    dt_ist = pd.to_datetime(ts, unit="s", utc=True).tz_convert("Asia/Kolkata")
    ist_min = (dt_ist.hour * 60 + dt_ist.minute).to_numpy(dtype=int)
    sess = np.where(
        ist_min < 810,
        "ASIA",
        np.where(ist_min < 1080, "LONDON", np.where(ist_min < 1320, "NY_OVERLAP", "OFF_PEAK")),
    )

    h1_bias = np.where(ema21.to_numpy() > ema50.to_numpy(), "BULLISH", "BEARISH")
    h4_bias = np.where(ema50.to_numpy() > ema200.to_numpy(), "BULLISH", "BEARISH")

    # Forward-filled FVG top/bottom & basic causal S/D proxies for fast custom agents
    work["atr_14"] = atr_14
    work["ema_21"] = ema21
    work["ema_50"] = ema50
    work["ema_200"] = ema200
    work["adx_14"] = adx_14
    work["volume_zscore_20"] = vol_z
    work["swing_high_20"] = sw_hi
    work["swing_low_20"] = sw_lo
    work["donchian_high_24"] = don_hi
    work["donchian_low_24"] = don_lo
    work["external_high"] = ext_hi
    work["external_low"] = ext_lo
    work["demand_zone_high"] = sw_lo + 0.35 * atr_14
    work["demand_zone_low"] = sw_lo - 0.35 * atr_14
    work["supply_zone_high"] = sw_hi + 0.35 * atr_14
    work["supply_zone_low"] = sw_hi - 0.35 * atr_14
    work["pdh"] = high_s.rolling(96, min_periods=1).max().shift(1).bfill()
    work["pdl"] = low_s.rolling(96, min_periods=1).min().shift(1).bfill()
    work["bull_sweep"] = bull_sweep
    work["bear_sweep"] = bear_sweep
    work["bull_displacement"] = bull_disp
    work["bear_displacement"] = bear_disp
    work["bull_fvg"] = bull_fvg
    work["bear_fvg"] = bear_fvg
    work["fvg_top"] = pd.Series(fvg_top, index=work.index).ffill().fillna(high_s)
    work["fvg_bottom"] = pd.Series(fvg_bot, index=work.index).ffill().fillna(low_s)
    work["h1_bias"] = h1_bias
    work["h4_bias"] = h4_bias
    work["session"] = sess
    work["ist_minutes"] = ist_min
    work["volatility_regime"] = np.where(atr_arr > pd.Series(atr_arr).rolling(50, min_periods=1).mean().to_numpy() * 1.25, "High-Volatility", "Normal")
    work["cvd_delta"] = np.where(c >= o, v, -v)
    return work


def _classify_mcpt_badge(p_value: float) -> Dict[str, str]:
    p = _finite(p_value, 1.0)
    if p < 0.01:
        return {"status": "PASS", "label": "PASS (p < 0.01)", "severity": "emerald"}
    if p >= 0.05:
        return {"status": "OVERFIT_WARNING", "label": "OVERFIT WARNING (p >= 0.05)", "severity": "rose"}
    return {"status": "MARGINAL", "label": "MARGINAL (0.01 <= p < 0.05)", "severity": "amber"}


def _build_pf_histogram(
    perm_pfs: Sequence[float],
    real_pf: float,
    bins: int = 14,
) -> Dict[str, Any]:
    arr = np.asarray([_finite(x, 0.0) for x in perm_pfs], dtype=np.float64)
    if len(arr) == 0:
        arr = np.zeros(1, dtype=np.float64)
    r_pf = _finite(real_pf, 0.0)

    lo = float(min(np.min(arr), r_pf))
    hi = float(max(np.max(arr), r_pf))
    if abs(hi - lo) < 1e-6:
        lo = max(0.0, lo - 0.5)
        hi = hi + 0.5

    n_bins = max(6, int(bins))
    counts, edges = np.histogram(arr, bins=n_bins, range=(lo, hi))
    hist_bins: List[Dict[str, Any]] = []
    for k in range(len(counts)):
        b_lo = float(edges[k])
        b_hi = float(edges[k + 1])
        is_real = (b_lo <= r_pf <= b_hi) if k == len(counts) - 1 else (b_lo <= r_pf < b_hi)
        hist_bins.append({
            "bin_start": round(b_lo, 4),
            "bin_end": round(b_hi, 4),
            "label": f"{b_lo:.2f}-{b_hi:.2f}",
            "count": int(counts[k]),
            "is_real_bucket": bool(is_real),
        })

    return {
        "bins": hist_bins,
        "real_pf": round(r_pf, 4),
        "perm_mean_pf": round(_finite(np.mean(arr), 0.0), 4),
        "perm_std_pf": round(_finite(np.std(arr), 0.0), 4),
        "perm_p50_pf": round(_finite(np.percentile(arr, 50), 0.0), 4),
        "perm_p95_pf": round(_finite(np.percentile(arr, 95), 0.0), 4),
        "perm_p99_pf": round(_finite(np.percentile(arr, 99), 0.0), 4),
        "perm_max_pf": round(_finite(np.max(arr), 0.0), 4),
    }


def _default_signal_evaluator(
    strategy_id: str,
    df_feat: pd.DataFrame,
    params: Dict[str, Any],
) -> List[Any]:
    from backend.ai_strategy_agents import (
        _apply_param_filters_and_geometry,
        _generate_strategy_agent_signals,
        classify_five_regimes,
    )

    raw_sigs = _generate_strategy_agent_signals(strategy_id, df_feat, params)
    regimes_arr, news_mask = classify_five_regimes(df_feat)
    return _apply_param_filters_and_geometry(raw_sigs, df_feat, params, regimes_arr, news_mask)


def run_in_sample_mcpt(
    df: pd.DataFrame,
    strategy_id: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    train_window: Optional[int] = None,
    n_permutations: int = 200,
    seed: int = 42,
    signal_fn: Optional[Callable[[pd.DataFrame, Dict[str, Any]], List[Any]]] = None,
    use_fast_features: bool = True,
) -> Dict[str, Any]:
    """Run In-Sample MCPT (`200` permutations default) on ``df[:train_window]``."""
    from backend.ai_strategy_agents import DEFAULT_AGENT_PARAMS

    p = {**DEFAULT_AGENT_PARAMS, **(params or {})}
    if df is None or len(df) < 60:
        badge = _classify_mcpt_badge(1.0)
        return {
            "mode": "IN_SAMPLE",
            "n_permutations": int(n_permutations),
            "bars": int(len(df) if df is not None else 0),
            "real_pf": 0.0,
            "real_net_log_return": 0.0,
            "real_sharpe": 0.0,
            "active_bars": 0,
            "signal_bars": 0,
            "p_value": 1.0,
            "beats_count": int(n_permutations),
            "badge": badge,
            "histogram": _build_pf_histogram([0.0], 0.0),
        }

    n = len(df)
    tw = int(train_window) if train_window is not None else max(60, int(n * 0.65))
    tw = max(60, min(tw, n))
    train_df = df.iloc[:tw]

    eval_fn = signal_fn or (lambda fdf, prm: _default_signal_evaluator(strategy_id, fdf, prm))
    feat_fn = _fast_mcpt_features if use_fast_features else compute_features

    real_feat = feat_fn(train_df)
    real_sigs = eval_fn(real_feat, p)
    real_pos = compute_position_vector(real_feat, real_sigs)
    real_lret = compute_log_return_series(real_feat)
    real_score = score_position_log_returns(real_pos, real_lret)
    real_pf = float(real_score["profit_factor"])

    n_perms = max(1, int(n_permutations))
    perm_pfs = np.zeros(n_perms, dtype=np.float64)
    beats = 0
    for k in range(n_perms):
        perm_df = permute_bars(train_df, start_index=0, seed=seed + k)
        perm_feat = feat_fn(perm_df)
        perm_sigs = eval_fn(perm_feat, p)
        perm_pos = compute_position_vector(perm_feat, perm_sigs)
        perm_lret = compute_log_return_series(perm_feat)
        p_pf = float(score_position_log_returns(perm_pos, perm_lret)["profit_factor"])
        perm_pfs[k] = p_pf
        if p_pf >= real_pf:
            beats += 1

    # Conservative Monte Carlo p-value: (beats + 1) / (n_perms + 1); 0/200 -> 0.00498 < 0.01
    p_value = float((beats + 1) / (n_perms + 1)) if real_score["signal_bars"] > 0 else 1.0
    return {
        "mode": "IN_SAMPLE",
        "n_permutations": n_perms,
        "bars": tw,
        "real_pf": round(real_pf, 4),
        "real_net_log_return": real_score["net_log_return"],
        "real_sharpe": real_score["sharpe"],
        "active_bars": real_score["active_bars"],
        "signal_bars": real_score["signal_bars"],
        "p_value": round(p_value, 6),
        "beats_count": int(beats),
        "badge": _classify_mcpt_badge(p_value),
        "histogram": _build_pf_histogram(perm_pfs, real_pf),
    }


def run_walk_forward_mcpt(
    df: pd.DataFrame,
    strategy_id: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    train_window: Optional[int] = None,
    n_permutations: int = 100,
    seed: int = 1042,
    signal_fn: Optional[Callable[[pd.DataFrame, Dict[str, Any]], List[Any]]] = None,
    use_fast_features: bool = True,
) -> Dict[str, Any]:
    """Run Walk-Forward MCPT (`start_index=train_window`, `100` permutations default) scoring strictly OOS bars."""
    from backend.ai_strategy_agents import DEFAULT_AGENT_PARAMS

    p = {**DEFAULT_AGENT_PARAMS, **(params or {})}
    if df is None or len(df) < 90:
        badge = _classify_mcpt_badge(1.0)
        return {
            "mode": "WALK_FORWARD",
            "n_permutations": int(n_permutations),
            "train_window": 0,
            "oos_bars": 0,
            "real_pf": 0.0,
            "real_net_log_return": 0.0,
            "real_sharpe": 0.0,
            "active_bars": 0,
            "signal_bars": 0,
            "p_value": 1.0,
            "beats_count": int(n_permutations),
            "badge": badge,
            "histogram": _build_pf_histogram([0.0], 0.0),
        }

    n = len(df)
    tw = int(train_window) if train_window is not None else max(60, int(n * 0.65))
    tw = max(60, min(tw, n - 25))
    oos_bars = n - tw

    eval_fn = signal_fn or (lambda fdf, prm: _default_signal_evaluator(strategy_id, fdf, prm))
    feat_fn = _fast_mcpt_features if use_fast_features else compute_features

    real_feat = feat_fn(df)
    real_sigs = eval_fn(real_feat, p)
    real_pos_all = compute_position_vector(real_feat, real_sigs)
    real_lret_all = compute_log_return_series(real_feat)
    real_score = score_position_log_returns(real_pos_all[tw:], real_lret_all[tw:])
    real_pf = float(real_score["profit_factor"])

    n_perms = max(1, int(n_permutations))
    perm_pfs = np.zeros(n_perms, dtype=np.float64)
    beats = 0
    for k in range(n_perms):
        perm_df = permute_bars(df, start_index=tw, seed=seed + k)
        perm_feat = feat_fn(perm_df)
        perm_sigs = eval_fn(perm_feat, p)
        perm_pos_all = compute_position_vector(perm_feat, perm_sigs)
        perm_lret_all = compute_log_return_series(perm_feat)
        p_pf = float(score_position_log_returns(perm_pos_all[tw:], perm_lret_all[tw:])["profit_factor"])
        perm_pfs[k] = p_pf
        if p_pf >= real_pf:
            beats += 1

    # Walk-Forward p-value: (beats + 1) / (n_perms + 1); note for N=100, 0 beats -> 0.009901 < 0.01
    p_value = float((beats + 1) / (n_perms + 1)) if real_score["signal_bars"] > 0 else 1.0
    return {
        "mode": "WALK_FORWARD",
        "n_permutations": n_perms,
        "train_window": tw,
        "oos_bars": oos_bars,
        "real_pf": round(real_pf, 4),
        "real_net_log_return": real_score["net_log_return"],
        "real_sharpe": real_score["sharpe"],
        "active_bars": real_score["active_bars"],
        "signal_bars": real_score["signal_bars"],
        "p_value": round(p_value, 6),
        "beats_count": int(beats),
        "badge": _classify_mcpt_badge(p_value),
        "histogram": _build_pf_histogram(perm_pfs, real_pf),
    }


def check_parameter_stability_plateau(
    df: pd.DataFrame,
    strategy_id: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    signal_fn: Optional[Callable[[pd.DataFrame, Dict[str, Any]], List[Any]]] = None,
    use_fast_features: bool = True,
) -> Dict[str, Any]:
    """Evaluate neighboring parameter grid stability around `params` (`atr_sl_mult` x `cooldown_bars`)."""
    from backend.ai_strategy_agents import DEFAULT_AGENT_PARAMS

    base_p = {**DEFAULT_AGENT_PARAMS, **(params or {})}
    if df is None or len(df) < 60:
        return {
            "verdict": "INSUFFICIENT_DATA",
            "stability_score": 0.0,
            "profitable_pct": 0.0,
            "center_pf": 0.0,
            "neighbor_mean_pf": 0.0,
            "plateau_ratio": 0.0,
            "grid": [],
            "axes": {"x": "atr_sl_mult", "y": "cooldown_bars"},
        }

    eval_fn = signal_fn or (lambda fdf, prm: _default_signal_evaluator(strategy_id, fdf, prm))
    feat_fn = _fast_mcpt_features if use_fast_features else compute_features
    df_feat = feat_fn(df)
    lret = compute_log_return_series(df_feat)

    c_atr = round(float(base_p.get("atr_sl_mult", 1.5)), 2)
    c_cd = max(2, int(base_p.get("cooldown_bars", 4)))

    atr_steps = sorted({round(max(0.6, min(3.5, c_atr + delta)), 2) for delta in (-0.3, -0.15, 0.0, 0.15, 0.3)})
    cd_steps = sorted({max(1, min(14, c_cd + delta)) for delta in (-2, -1, 0, 1, 2)})

    cells: List[Dict[str, Any]] = []
    center_pf = 0.0
    pfs: List[float] = []
    profitable_count = 0

    for cd_v in cd_steps:
        for atr_v in atr_steps:
            test_p = {**base_p, "atr_sl_mult": atr_v, "cooldown_bars": cd_v}
            sigs = eval_fn(df_feat, test_p)
            pos = compute_position_vector(df_feat, sigs)
            sc = score_position_log_returns(pos, lret)
            pf_v = float(sc["profit_factor"])
            is_center = (abs(atr_v - c_atr) < 1e-6 and cd_v == c_cd)
            if is_center:
                center_pf = pf_v
            if sc["signal_bars"] > 0 and pf_v > 1.0:
                profitable_count += 1
            pfs.append(pf_v)
            cells.append({
                "atr_sl_mult": atr_v,
                "cooldown_bars": int(cd_v),
                "profit_factor": round(pf_v, 4),
                "net_log_return": sc["net_log_return"],
                "signal_bars": sc["signal_bars"],
                "is_center": bool(is_center),
            })

    total_cells = max(1, len(cells))
    profitable_pct = 100.0 * profitable_count / total_cells
    mean_pf = float(np.mean(pfs)) if pfs else 0.0
    std_pf = float(np.std(pfs)) if pfs else 0.0
    cv = std_pf / max(mean_pf, 1e-6)
    plateau_ratio = mean_pf / max(center_pf, 1e-6) if center_pf > 0 else 0.0

    # Score combines profitability breadth across neighbors, low variance, and proximity of neighbors to center
    breadth_pts = 0.55 * profitable_pct
    smooth_pts = 25.0 * max(0.0, 1.0 - min(1.0, cv))
    ratio_pts = 20.0 * min(1.0, max(0.0, plateau_ratio))
    stability_score = round(max(0.0, min(100.0, breadth_pts + smooth_pts + ratio_pts)), 1)

    if profitable_pct >= 60.0 and stability_score >= 55.0:
        verdict = "PLATEAU_STABLE"
    elif profitable_pct >= 35.0:
        verdict = "MODERATE_PLATEAU"
    else:
        verdict = "SHARP_PEAK_FRAGILE"

    return {
        "verdict": verdict,
        "stability_score": stability_score,
        "profitable_pct": round(profitable_pct, 1),
        "center_pf": round(center_pf, 4),
        "neighbor_mean_pf": round(mean_pf, 4),
        "plateau_ratio": round(min(2.0, plateau_ratio), 4),
        "axes": {"x": "atr_sl_mult", "y": "cooldown_bars"},
        "atr_values": atr_steps,
        "cooldown_values": cd_steps,
        "grid": cells,
    }


def run_mcpt_validation(
    strategy_id: str,
    *,
    symbol: str = "ETHUSD",
    resolution: str = "15m",
    lookback_days: int = 60,
    n_insample_perms: int = 200,
    n_wf_perms: int = 100,
    train_ratio: float = 0.65,
    params: Optional[Dict[str, Any]] = None,
    df_override: Optional[pd.DataFrame] = None,
    seed: int = 42,
    use_fast_features: bool = True,
) -> Dict[str, Any]:
    """Run full In-Sample MCPT (200), Walk-Forward MCPT (100), and Parameter Stability Plateau validation."""
    from backend.ai_strategy_agents import DEFAULT_AGENT_PARAMS, load_agent_ohlcv, normalize_agent_symbol
    from core.storage import get_latest_agent_upgrade_sync

    sym = normalize_agent_symbol(symbol)
    res = normalize_resolution(resolution)

    if df_override is not None:
        df = df_override.copy()
    else:
        df = load_agent_ohlcv(sym, res, lookback_days=lookback_days)
        if df.empty:
            df = load_candles(sym, res)
        if not df.empty:
            bars_per_day = {"5m": 288, "15m": 96, "30m": 48, "1h": 24, "4h": 6, "1d": 1}.get(res, 96)
            max_bars = max(300, min(1000, int(lookback_days * bars_per_day)))
            df = df.iloc[-max_bars:]

    if params is None:
        up = get_latest_agent_upgrade_sync(strategy_id, symbol=sym)
        saved = up.get("upgraded_params", {}) if (up and isinstance(up.get("upgraded_params"), dict)) else {}
        eff_params = {**DEFAULT_AGENT_PARAMS, **saved}
    else:
        eff_params = {**DEFAULT_AGENT_PARAMS, **params}

    n = len(df)
    train_window = max(60, min(n - 25, int(n * float(train_ratio)))) if n >= 90 else max(30, n // 2)

    in_sample = run_in_sample_mcpt(
        df,
        strategy_id,
        params=eff_params,
        train_window=train_window,
        n_permutations=n_insample_perms,
        seed=seed,
        use_fast_features=use_fast_features,
    )
    walk_forward = run_walk_forward_mcpt(
        df,
        strategy_id,
        params=eff_params,
        train_window=train_window,
        n_permutations=n_wf_perms,
        seed=seed + 1000,
        use_fast_features=use_fast_features,
    )
    stability = check_parameter_stability_plateau(
        df.iloc[:train_window] if n >= 90 else df,
        strategy_id,
        params=eff_params,
        use_fast_features=use_fast_features,
    )

    is_badge = in_sample["badge"]["status"]
    wf_badge = walk_forward["badge"]["status"]
    if wf_badge == "PASS" and is_badge == "PASS":
        overall_badge = {"status": "PASS", "label": "PASS (IS & WF p < 0.01)", "severity": "emerald"}
    elif wf_badge == "OVERFIT_WARNING" or is_badge == "OVERFIT_WARNING":
        overall_badge = {"status": "OVERFIT_WARNING", "label": "OVERFIT WARNING (p >= 0.05)", "severity": "rose"}
    else:
        overall_badge = {"status": "MARGINAL", "label": "MARGINAL (0.01 <= p < 0.05)", "severity": "amber"}

    return {
        "strategy_id": strategy_id,
        "symbol": sym,
        "resolution": res,
        "bars_analyzed": n,
        "train_window": train_window,
        "oos_bars": max(0, n - train_window),
        "entry_mode": eff_params.get("entry_mode", "aggressive"),
        "params": eff_params,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "overall_badge": overall_badge,
        "in_sample": in_sample,
        "walk_forward": walk_forward,
        "stability_plateau": stability,
    }
