"""
Quant Hydra — core/features.py
================================
Vectorised, zero-look-ahead-bias feature engineering pipeline.

Usage:
    from core.features import compute_features
    df_feat = compute_features(df_ohlcv)

Input DataFrame:
    - Integer Unix-second index (time)
    - Columns: open, high, low, close, volume
    - Optional: datetime (UTC Timestamp) — added by storage.py

Output DataFrame:
    All original columns PLUS the feature columns listed below.
    NaN rows at the head (warm-up period) are preserved — callers
    must decide whether to drop them.

Feature groups
--------------
Trend / Momentum:
    ema_21, ema_50
    ema_slope        : normalised 3-bar slope of EMA-21
    adx_14           : Wilder ADX (always uses only past data)
    rsi_14           : RSI-14

Volatility:
    atr_14           : Wilder Average True Range
    atr_pct          : atr_14 / close

Market Structure (Liquidity Sweeps):
    swing_high_20    : rolling-20 max-high, shifted 1 bar (no look-ahead)
    swing_low_20     : rolling-20 min-low,  shifted 1 bar
    bull_sweep       : low < swing_low_20  AND close > swing_low_20
    bear_sweep       : high > swing_high_20 AND close < swing_high_20

Fair Value Gaps (FVG):
    bull_fvg         : gap above t-2 high, with bullish candle at t-1
    bear_fvg         : gap below t-2 low,  with bearish candle at t-1
    fvg_top          : upper edge of the most recent FVG (NaN if none)
    fvg_bottom       : lower edge of the most recent FVG (NaN if none)

Session tagging (UTC → IST aware):
    session          : ASIA | LONDON | NY_OVERLAP | OFF_PEAK
"""

from __future__ import annotations

import logging
from datetime import timezone
from typing import Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Session boundaries  (IST = UTC + 05:30)
# ---------------------------------------------------------------------------
#   Asia:       05:00–13:00 IST  (300..779 min)
#   London:     13:00–18:00 IST  (780..1079 min)
#   NY Overlap: 18:00–23:00 IST  (1080..1379 min)
#   Off-Peak:   23:00–05:00 IST

_SESSION_HOURS = {
    "ASIA":       (5, 13),
    "LONDON":     (13, 18),
    "NY_OVERLAP": (18, 23),
    "OFF_PEAK":   (23, 29),
}


# ---------------------------------------------------------------------------
# Private helpers  (all operate on Series, return Series)
# ---------------------------------------------------------------------------

def _ema(s: pd.Series, span: int) -> pd.Series:
    """Exponential moving average (adjust=False → Wilder-compatible)."""
    return s.ewm(span=span, adjust=False, min_periods=span).mean()


def _rma(s: pd.Series, period: int) -> pd.Series:
    """Wilder / RMA smoothing (alpha = 1/period)."""
    return s.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def _true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    hl = df["high"] - df["low"]
    hc = (df["high"] - prev_close).abs()
    lc = (df["low"]  - prev_close).abs()
    return pd.concat([hl, hc, lc], axis=1).max(axis=1)


def _atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    return _rma(_true_range(df), period)


def _rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain  = delta.clip(lower=0)
    loss  = (-delta).clip(lower=0)
    avg_gain = _rma(gain, period)
    avg_loss = _rma(loss, period)
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100.0 - (100.0 / (1.0 + rs))


def _adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Wilder ADX — purely historical, zero look-ahead."""
    high, low = df["high"], df["low"]
    prev_high = high.shift(1)
    prev_low  = low.shift(1)

    # Directional movement
    up_move   = high - prev_high
    down_move = prev_low - low
    plus_dm   = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm  = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

    plus_dm_s  = pd.Series(plus_dm,  index=df.index)
    minus_dm_s = pd.Series(minus_dm, index=df.index)

    atr14      = _atr(df, period)
    plus_di    = 100 * _rma(plus_dm_s,  period) / atr14.replace(0, np.nan)
    minus_di   = 100 * _rma(minus_dm_s, period) / atr14.replace(0, np.nan)

    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return _rma(dx, period)


def _session_label(dt_utc: pd.Series) -> pd.Series:
    """Convert UTC timestamps to IST (Asia/Kolkata) and map to trading session."""
    dt_ist = dt_utc.dt.tz_convert("Asia/Kolkata")
    ist_minutes = dt_ist.dt.hour * 60 + dt_ist.dt.minute

    # IST Liquidity Sessions:
    #   ASIA       : 05:00–13:00 IST (300..779)
    #   LONDON     : 13:00–18:00 IST (780..1079)
    #   NY_OVERLAP : 18:00–23:00 IST (1080..1379)
    #   OFF_PEAK   : 23:00–05:00 IST
    conditions = [
        (ist_minutes >= 300) & (ist_minutes < 780),
        (ist_minutes >= 780) & (ist_minutes < 1080),
        (ist_minutes >= 1080) & (ist_minutes < 1380),
    ]
    choices = ["ASIA", "LONDON", "NY_OVERLAP"]
    return pd.Series(
        np.select(conditions, choices, default="OFF_PEAK"),
        index=dt_utc.index,
        dtype="object",
    )


def _resample_ohlcv(df_bars: pd.DataFrame, dt_utc: pd.Series, rule: str) -> pd.DataFrame:
    """Causal left-labeled OHLCV resample from base bars."""
    tmp = pd.DataFrame(
        {
            "open": df_bars["open"].to_numpy(dtype=float),
            "high": df_bars["high"].to_numpy(dtype=float),
            "low": df_bars["low"].to_numpy(dtype=float),
            "close": df_bars["close"].to_numpy(dtype=float),
            "volume": df_bars["volume"].to_numpy(dtype=float) if "volume" in df_bars.columns else 0.0,
        },
        index=pd.DatetimeIndex(dt_utc),
    )
    res = tmp.resample(rule, label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    )
    return res.dropna(subset=["close"])


def _htf_bias_series(htf_df: pd.DataFrame) -> pd.DataFrame:
    """
    Compute causal EMA structure and swing-confirmed HTF bias on an OHLCV HTF frame.
    Returns DataFrame indexed by bar timestamp with bias, ema21, ema50, ema200,
    prev_high, prev_low, ext_high, ext_low.
    """
    c = htf_df["close"].astype(float)
    h = htf_df["high"].astype(float)
    l = htf_df["low"].astype(float)

    ema21 = c.ewm(span=21, adjust=False, min_periods=1).mean()
    ema50 = c.ewm(span=50, adjust=False, min_periods=1).mean()
    ema200 = c.ewm(span=200, adjust=False, min_periods=1).mean()

    # Causal confirmed 3-bar pivot highs/lows (pivot at j-1 confirmed on bar j)
    sh = (h.shift(1) > h.shift(2)) & (h.shift(1) > h)
    sl = (l.shift(1) < l.shift(2)) & (l.shift(1) < l)
    n = len(htf_df)
    h_vals = h.to_numpy(dtype=float)
    l_vals = l.to_numpy(dtype=float)
    c_vals = c.to_numpy(dtype=float)
    e21_vals = ema21.to_numpy(dtype=float)
    e50_vals = ema50.to_numpy(dtype=float)
    sh_vals = sh.fillna(False).to_numpy(dtype=bool)
    sl_vals = sl.fillna(False).to_numpy(dtype=bool)

    bias_arr = np.full(n, "NEUTRAL", dtype=object)
    last_sh = h_vals[0] if n else np.nan
    prev_sh = last_sh
    last_sl = l_vals[0] if n else np.nan
    prev_sl = last_sl
    sh_count = 0
    sl_count = 0

    for i in range(n):
        if i >= 2 and sh_vals[i]:
            prev_sh = last_sh
            last_sh = h_vals[i - 1]
            sh_count += 1
        if i >= 2 and sl_vals[i]:
            prev_sl = last_sl
            last_sl = l_vals[i - 1]
            sl_count += 1

        higher_struct = (
            (last_sl >= prev_sl or last_sh >= prev_sh)
            if (sh_count >= 2 or sl_count >= 2)
            else (c_vals[i] >= last_sl)
        )
        lower_struct = (
            (last_sh <= prev_sh or last_sl <= prev_sl)
            if (sh_count >= 2 or sl_count >= 2)
            else (c_vals[i] <= last_sh)
        )

        if c_vals[i] > e21_vals[i] > e50_vals[i] and higher_struct:
            bias_arr[i] = "BULLISH"
        elif c_vals[i] < e21_vals[i] < e50_vals[i] and lower_struct:
            bias_arr[i] = "BEARISH"
        else:
            bias_arr[i] = "NEUTRAL"

    return pd.DataFrame(
        {
            "bias": bias_arr,
            "ema21": ema21.to_numpy(dtype=float),
            "ema50": ema50.to_numpy(dtype=float),
            "ema200": ema200.to_numpy(dtype=float),
            "bar_high": h_vals,
            "bar_low": l_vals,
            "ext_high": h.rolling(48, min_periods=1).max().to_numpy(dtype=float),
            "ext_low": l.rolling(48, min_periods=1).min().to_numpy(dtype=float),
        },
        index=htf_df.index,
    )


def _align_htf_to_ltf(
    dt_utc: pd.Series,
    htf_df: pd.DataFrame,
    horizon: pd.Timedelta,
) -> pd.DataFrame:
    """
    Backward merge_asof completed HTF bars onto LTF timestamps.
    A bar starting at T_open is strictly unavailable until T_open + horizon,
    guaranteeing zero look-ahead bias even inside an active HTF candle.
    """
    n = len(dt_utc)
    if htf_df is None or htf_df.empty:
        return pd.DataFrame(
            {
                "bias": ["NEUTRAL"] * n,
                "ema21": np.nan,
                "ema50": np.nan,
                "ema200": np.nan,
                "bar_high": np.nan,
                "bar_low": np.nan,
                "ext_high": np.nan,
                "ext_low": np.nan,
            }
        )

    htf_dt = (
        pd.to_datetime(htf_df["datetime"], utc=True)
        if "datetime" in htf_df.columns
        else (
            htf_df.index.tz_convert("UTC")
            if isinstance(htf_df.index, pd.DatetimeIndex) and htf_df.index.tz is not None
            else (
                htf_df.index.tz_localize("UTC")
                if isinstance(htf_df.index, pd.DatetimeIndex)
                else pd.to_datetime(htf_df.index, unit="s", utc=True)
            )
        )
    )
    work = htf_df[["open", "high", "low", "close"]].copy()
    work.index = pd.DatetimeIndex(htf_dt)
    work = work.sort_index()
    work = work[~work.index.duplicated(keep="last")]

    stats = _htf_bias_series(work)
    stats = stats.copy()
    stats["htf_open_time"] = work.index
    stats = stats.reset_index(drop=True)
    # Available strictly AFTER bar completes at htf_open_time + horizon
    stats["avail_time"] = stats["htf_open_time"] + horizon

    bar_times = pd.DataFrame({"bar_time": pd.DatetimeIndex(dt_utc), "_pos": np.arange(n)})
    merged = pd.merge_asof(
        bar_times.sort_values("bar_time"),
        stats.sort_values("avail_time"),
        left_on="bar_time",
        right_on="avail_time",
        direction="backward",
    ).sort_values("_pos")
    merged["bias"] = merged["bias"].fillna("NEUTRAL")
    return merged.reset_index(drop=True)


def _compute_validated_swing_state(
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Deterministic causal M15 minor-structure state machine:
      - Maintains m15_bias ('BULLISH' | 'BEARISH'), valid_low, valid_high.
      - Flips m15_bias ONLY on full-body close beyond validated structural point
        (never on wick-only pokes).
    """
    n = len(close)
    bias = np.full(n, "BULLISH", dtype=object)
    v_low = np.zeros(n, dtype=float)
    v_high = np.zeros(n, dtype=float)
    if n == 0:
        return bias, v_low, v_high

    state = "BULLISH" if close[0] >= open_[0] else "BEARISH"
    cur_v_low = float(low[0])
    cur_v_high = float(high[0])
    pullback_low = float(low[0])
    pullback_high = float(high[0])
    peak_low = float(low[0])
    trough_high = float(high[0])
    pullback_seen = False

    for i in range(n):
        hi = float(high[i])
        lo = float(low[i])
        cl = float(close[i])

        if state == "BULLISH":
            if i == 0:
                pass
            elif cl < cur_v_low:
                # Full-body CHoCH below validated low -> flip BEARISH
                state = "BEARISH"
                cur_v_high = max(pullback_high, cur_v_high)
                cur_v_low = lo
                pullback_high = hi
                trough_high = hi
                pullback_seen = False
            elif cl > cur_v_high:
                # Full-body BOS upward -> lock valid_low if a pullback occurred
                if pullback_seen:
                    cur_v_low = max(cur_v_low, min(pullback_low, lo))
                cur_v_high = hi
                pullback_low = hi
                peak_low = lo
                pullback_seen = False
            else:
                if hi > cur_v_high:
                    # Wick poke above valid_high keeps state bullish & raises structural target
                    cur_v_high = hi
                    peak_low = lo
                    pullback_seen = False
                elif hi < cur_v_high and lo < peak_low:
                    pullback_seen = True
                if lo < pullback_low:
                    pullback_low = lo
                if hi > pullback_high:
                    pullback_high = hi
        else:
            if i == 0:
                pass
            elif cl > cur_v_high:
                # Full-body CHoCH above validated high -> flip BULLISH
                state = "BULLISH"
                cur_v_low = min(pullback_low, cur_v_low)
                cur_v_high = hi
                pullback_low = lo
                peak_low = lo
                pullback_seen = False
            elif cl < cur_v_low:
                # Full-body BOS downward -> lock valid_high if a bounce occurred
                if pullback_seen:
                    cur_v_high = min(cur_v_high, max(pullback_high, hi))
                cur_v_low = lo
                pullback_high = lo
                trough_high = hi
                pullback_seen = False
            else:
                if lo < cur_v_low:
                    cur_v_low = lo
                    trough_high = hi
                    pullback_seen = False
                elif lo > cur_v_low and hi > trough_high:
                    pullback_seen = True
                if hi > pullback_high:
                    pullback_high = hi
                if lo < pullback_low:
                    pullback_low = lo

        bias[i] = state
        v_low[i] = cur_v_low
        v_high[i] = cur_v_high

    return bias, v_low, v_high


def _compute_session_liquidity(
    dt_utc: pd.Series,
    session: pd.Series,
    high: np.ndarray,
    low: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Causal IST Asia High/Low tracker + London sweep state per IST session day.
    Never peeks future bars; carries forward completed Asia range until next IST Asia open.
    """
    n = len(high)
    asia_hi_arr = np.full(n, np.nan, dtype=float)
    asia_lo_arr = np.full(n, np.nan, dtype=float)
    sweep_arr = np.full(n, "NONE", dtype=object)
    if n == 0:
        return asia_hi_arr, asia_lo_arr, sweep_arr

    dt_ist = dt_utc.dt.tz_convert("Asia/Kolkata")
    dates = dt_ist.dt.date.to_numpy()
    sess_vals = session.to_numpy()

    cur_asia_hi = np.nan
    cur_asia_lo = np.nan
    active_asia_date = None
    swept_high = False
    swept_low = False
    sweep_date = None

    for i in range(n):
        d = dates[i]
        s = sess_vals[i]
        if s == "ASIA":
            if active_asia_date != d:
                active_asia_date = d
                cur_asia_hi = float(high[i])
                cur_asia_lo = float(low[i])
                swept_high = False
                swept_low = False
                sweep_date = d
            else:
                if float(high[i]) > cur_asia_hi:
                    cur_asia_hi = float(high[i])
                if float(low[i]) < cur_asia_lo:
                    cur_asia_lo = float(low[i])
        elif s in ("LONDON", "NY_OVERLAP") and np.isfinite(cur_asia_hi) and np.isfinite(cur_asia_lo):
            if sweep_date != active_asia_date and active_asia_date is not None:
                swept_high = False
                swept_low = False
                sweep_date = active_asia_date
            if s == "LONDON" and d == active_asia_date:
                if float(high[i]) > cur_asia_hi:
                    swept_high = True
                if float(low[i]) < cur_asia_lo:
                    swept_low = True

        asia_hi_arr[i] = cur_asia_hi
        asia_lo_arr[i] = cur_asia_lo
        if swept_high and swept_low:
            sweep_arr[i] = "SWEPT_BOTH"
        elif swept_high:
            sweep_arr[i] = "SWEPT_HIGH_ONLY"
        elif swept_low:
            sweep_arr[i] = "SWEPT_LOW_ONLY"
        else:
            sweep_arr[i] = "UNSWEPT"

    return asia_hi_arr, asia_lo_arr, sweep_arr


def _compute_supply_demand_zones(
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    bull_disp: np.ndarray,
    bear_disp: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """
    Causal origin Supply/Demand zone tracker with mitigation status:
      - Pre-impulse opposing candle (`i-3` or `i-2` before displacement) marks origin zone.
      - Marks `mitigated=True` once subsequent price retests deep into the zone.
    """
    n = len(close)
    d_lo = np.full(n, np.nan, dtype=float)
    d_hi = np.full(n, np.nan, dtype=float)
    d_mit = np.zeros(n, dtype=bool)
    s_lo = np.full(n, np.nan, dtype=float)
    s_hi = np.full(n, np.nan, dtype=float)
    s_mit = np.zeros(n, dtype=bool)
    if n == 0:
        return d_lo, d_hi, d_mit, s_lo, s_hi, s_mit

    cur_d_lo, cur_d_hi, cur_d_mit = np.nan, np.nan, False
    cur_s_lo, cur_s_hi, cur_s_mit = np.nan, np.nan, False

    for i in range(n):
        if i >= 3 and bull_disp[i]:
            # Single pre-impulse down/origin candle (scan t-3..t-1 for bearish/lowest base)
            orig = i - 3 if close[i - 3] <= open_[i - 3] else (i - 2 if close[i - 2] <= open_[i - 2] else i - 3)
            cur_d_lo = float(low[orig])
            cur_d_hi = float(max(open_[orig], close[orig]))
            if cur_d_hi <= cur_d_lo:
                cur_d_hi = float(high[orig])
            cur_d_mit = False
        elif np.isfinite(cur_d_lo) and not cur_d_mit and float(low[i]) <= cur_d_hi:
            cur_d_mit = True

        if i >= 3 and bear_disp[i]:
            orig = i - 3 if close[i - 3] >= open_[i - 3] else (i - 2 if close[i - 2] >= open_[i - 2] else i - 3)
            cur_s_hi = float(high[orig])
            cur_s_lo = float(min(open_[orig], close[orig]))
            if cur_s_lo >= cur_s_hi:
                cur_s_lo = float(low[orig])
            cur_s_mit = False
        elif np.isfinite(cur_s_hi) and not cur_s_mit and float(high[i]) >= cur_s_lo:
            cur_s_mit = True

        d_lo[i], d_hi[i], d_mit[i] = cur_d_lo, cur_d_hi, cur_d_mit
        s_lo[i], s_hi[i], s_mit[i] = cur_s_lo, cur_s_hi, cur_s_mit

    return d_lo, d_hi, d_mit, s_lo, s_hi, s_mit


def synthesize_deterministic_liquidations(
    df: pd.DataFrame,
    ticker: Optional[Dict[str, Any]] = None,
) -> pd.DataFrame:
    """
    Deterministic causal fallback liquidation synthesizer when CoinGlass API v4
    is unavailable or lacks coverage (e.g., XAUTUSD).

    Strictly causal (uses ONLY rolling/shifted past windows):
      - Estimates long/short liquidation USD flow from sharp wicks sweeping prior
        20-bar swings weighted by dollar volume and open-interest scaling.
      - Computes leveraged liquidation cluster magnets (10x/20x/50x bands anchored
        to recent structural highs/lows and causal rolling volatility).
    """
    n = len(df)
    if n == 0:
        return pd.DataFrame(
            columns=[
                "liq_long_usd",
                "liq_short_usd",
                "nearest_short_liq_price",
                "nearest_long_liq_price",
                "liq_source",
            ],
            index=df.index,
        )

    close = df["close"].astype(float)
    open_ = df["open"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    vol = df["volume"].astype(float) if "volume" in df.columns else pd.Series(1.0, index=df.index)

    sh20 = high.rolling(20, min_periods=1).max().shift(1).bfill().fillna(high)
    sl20 = low.rolling(20, min_periods=1).min().shift(1).bfill().fillna(low)
    atr_est = _true_range(df).rolling(14, min_periods=1).mean().clip(lower=1e-6)

    dollar_vol = (vol.clip(lower=0.0) * close.clip(lower=1e-6)).rolling(20, min_periods=1).mean().clip(lower=1000.0)
    oi_val = float((ticker or {}).get("open_interest") or 0.0)
    oi_mult = float(np.clip(np.log1p(max(0.0, oi_val)) / 10.0, 0.5, 3.0)) if oi_val > 0 else 1.0

    # Lower wick vs upper wick flush intensity
    body_lo = np.minimum(open_, close)
    body_hi = np.maximum(open_, close)
    lower_wick = (body_lo - low).clip(lower=0.0)
    upper_wick = (high - body_hi).clip(lower=0.0)
    red_drop = (open_ - close).clip(lower=0.0)
    green_surge = (close - open_).clip(lower=0.0)

    long_pressure = ((lower_wick + 0.5 * red_drop) / atr_est) * (1.0 + 1.5 * ((low < sl20).astype(float)))
    short_pressure = ((upper_wick + 0.5 * green_surge) / atr_est) * (1.0 + 1.5 * ((high > sh20).astype(float)))

    vol_ratio = ((vol.clip(lower=0.0) * close) / dollar_vol).clip(0.25, 6.0)
    liq_long_usd = (long_pressure.clip(lower=0.0) * dollar_vol * 0.015 * oi_mult * np.sqrt(vol_ratio)).fillna(0.0)
    liq_short_usd = (short_pressure.clip(lower=0.0) * dollar_vol * 0.015 * oi_mult * np.sqrt(vol_ratio)).fillna(0.0)

    # Leveraged cluster bands (50x ~ 1.9%, 20x ~ 4.8%, 10x ~ 9.5%) around prior swing levels
    short_50x = np.maximum(close * 1.019, sh20 * 1.006)
    short_20x = sh20 * 1.022
    short_10x = sh20 * 1.055
    nearest_short = pd.Series(
        np.where(close < short_50x, short_50x, np.where(close < short_20x, short_20x, np.maximum(close * 1.015, short_10x))),
        index=df.index,
        dtype=float,
    )

    long_50x = np.minimum(close * 0.981, sl20 * 0.994)
    long_20x = sl20 * 0.978
    long_10x = sl20 * 0.945
    nearest_long = pd.Series(
        np.where(close > long_50x, long_50x, np.where(close > long_20x, long_20x, np.minimum(close * 0.985, long_10x))),
        index=df.index,
        dtype=float,
    ).clip(lower=1e-6)

    return pd.DataFrame(
        {
            "liq_long_usd": np.round(liq_long_usd.to_numpy(dtype=float), 2),
            "liq_short_usd": np.round(liq_short_usd.to_numpy(dtype=float), 2),
            "nearest_short_liq_price": np.round(nearest_short.to_numpy(dtype=float), 4),
            "nearest_long_liq_price": np.round(nearest_long.to_numpy(dtype=float), 4),
            "liq_source": ["SYNTHETIC_FALLBACK"] * n,
        },
        index=df.index,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def compute_features(
    df: pd.DataFrame,
    df_1h: Optional[pd.DataFrame] = None,
    df_1d: Optional[pd.DataFrame] = None,
    df_4h: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """
    Compute all execution and multi-timeframe features on an OHLCV DataFrame.

    ZERO look-ahead bias guaranteed:
        • All rolling windows use only past bars (default right-aligned).
        • Swing high/low uses .shift(1) before comparison.
        • FVG detection references t-2 and t-1 candles via .shift().
        • HTF 1H, 4H & 1D frames merge backward strictly AFTER bar completion.

    Args:
        df: DataFrame with columns [open, high, low, close, volume]
            and an integer Unix-second index (or DatetimeIndex).
        df_1h: Optional 1H OHLCV DataFrame for major intraday trend alignment.
        df_1d: Optional 1D OHLCV DataFrame for daily bias, PDH/PDL, and EMA200.
        df_4h: Optional 4H OHLCV DataFrame for 4H swing trend alignment.

    Returns:
        New DataFrame with original columns + all feature columns.
        Does NOT mutate the input.
    """
    out = df.copy()
    close = out["close"]
    high  = out["high"]
    low   = out["low"]
    open_ = out["open"]

    # ── Trend / Momentum ─────────────────────────────────────────────────
    out["ema_21"]  = _ema(close, 21)
    out["ema_50"]  = _ema(close, 50)

    # Normalised 3-bar slope of EMA-21: (ema_21 - ema_21.shift(3)) / ema_21.shift(3)
    e21 = out["ema_21"]
    out["ema_slope"] = (e21 - e21.shift(3)) / e21.shift(3).replace(0, np.nan)

    out["adx_14"]  = _adx(out, 14)
    out["rsi_14"]  = _rsi(close, 14)

    # ── Volatility ────────────────────────────────────────────────────────
    out["atr_14"]  = _atr(out, 14)
    out["atr_pct"] = out["atr_14"] / close.replace(0, np.nan)

    # ── Market Structure: Liquidity Sweeps ────────────────────────────────
    # shift(1) → we see only the highest/lowest of the PREVIOUS 20 bars
    out["swing_high_20"] = high.rolling(20).max().shift(1)
    out["swing_low_20"]  = low.rolling(20).min().shift(1)

    # Bull sweep: price dips below prior swing low then reclaims it
    out["bull_sweep"] = (low < out["swing_low_20"]) & (close > out["swing_low_20"])
    # Bear sweep: price spikes above prior swing high then rejects
    out["bear_sweep"] = (high > out["swing_high_20"]) & (close < out["swing_high_20"])

    # ── Fair Value Gaps ───────────────────────────────────────────────────
    # Bull FVG:  current candle's low > high 2 bars ago,
    #            with a bullish candle at t-1
    bull_fvg_cond = (low > high.shift(2)) & (close.shift(1) > open_.shift(1))
    out["bull_fvg"]    = bull_fvg_cond
    out["fvg_top"]     = np.where(bull_fvg_cond, low,          np.nan)
    out["fvg_bottom"]  = np.where(bull_fvg_cond, high.shift(2), np.nan)

    # Bear FVG:  current candle's high < low 2 bars ago,
    #            with a bearish candle at t-1
    bear_fvg_cond = (high < low.shift(2)) & (close.shift(1) < open_.shift(1))
    out["bear_fvg"] = bear_fvg_cond

    # Overwrite fvg_top/bottom where bear FVG takes precedence
    out["fvg_top"]    = np.where(bear_fvg_cond, low.shift(2),  out["fvg_top"])
    out["fvg_bottom"] = np.where(bear_fvg_cond, high,          out["fvg_bottom"])

    # Dedicated bull / bear FVG bounds carried causally forward for PA confluence
    out["fvg_bull_low"]  = pd.Series(np.where(bull_fvg_cond, high.shift(2), np.nan), index=out.index).ffill()
    out["fvg_bull_high"] = pd.Series(np.where(bull_fvg_cond, low, np.nan), index=out.index).ffill()
    out["fvg_bear_low"]  = pd.Series(np.where(bear_fvg_cond, high, np.nan), index=out.index).ffill()
    out["fvg_bear_high"] = pd.Series(np.where(bear_fvg_cond, low.shift(2), np.nan), index=out.index).ffill()

    # ── Session Tagging (UTC → IST aware) ─────────────────────────────────
    if "datetime" in out.columns:
        dt_utc = pd.Series(pd.to_datetime(out["datetime"], utc=True), index=out.index)
    else:
        # Reconstruct from Unix-second index
        dt_utc = pd.Series(pd.to_datetime(out.index, unit="s", utc=True), index=out.index)

    out["session"] = _session_label(dt_utc)

    # ── Statistical & Multi-Timeframe Features (Zero Look-Ahead Bias) ─────
    ret_1 = close.pct_change()
    ret_mean = ret_1.rolling(20, min_periods=10).mean()
    ret_std = ret_1.rolling(20, min_periods=10).std().replace(0, np.nan)
    out["return_zscore_20"] = ((ret_1 - ret_mean) / ret_std).fillna(0.0)

    vol_mean = out["volume"].rolling(20, min_periods=10).mean()
    vol_std = out["volume"].rolling(20, min_periods=10).std().replace(0, np.nan)
    out["volume_zscore_20"] = ((out["volume"] - vol_mean) / vol_std).fillna(0.0)

    # ── Task 2 Research Filters (EMA-200, Z-Score 20, IBS, Log-Volume) ────
    out["ema_200"] = close.ewm(span=200, adjust=False, min_periods=20).mean()
    px_mean_20 = close.rolling(20, min_periods=10).mean()
    px_std_20 = close.rolling(20, min_periods=10).std().replace(0, np.nan)
    out["zscore_20"] = (((close - px_mean_20) / px_std_20).replace([np.inf, -np.inf], np.nan)).fillna(0.0)
    bar_span = (high - low).replace(0, np.nan)
    out["ibs"] = (((close - low) / bar_span).replace([np.inf, -np.inf], np.nan).fillna(0.5)).clip(0.0, 1.0)
    out["log_vol_ratio"] = (
        np.log(out["volume"].clip(lower=1e-9) / vol_mean.clip(lower=1e-9))
        .replace([np.inf, -np.inf], np.nan)
        .fillna(0.0)
    )

    atr_base = out["atr_pct"].rolling(50, min_periods=20).mean()
    vol_ratio = out["atr_pct"] / atr_base.replace(0, np.nan)
    out["volatility_regime"] = pd.Series(
        np.select(
            [vol_ratio < 0.80, vol_ratio > 1.25],
            ["Low", "Expansion"],
            default="Normal",
        ),
        index=out.index,
        dtype="object",
    )

    # ── Quantified Volatility, Displacement & Supply/Demand Zones ─────────
    out["atr14"] = out["atr_14"]
    atr_safe = out["atr14"].replace(0, np.nan)
    three_same_bull = (close > open_) & (close.shift(1) > open_.shift(1)) & (close.shift(2) > open_.shift(2))
    three_same_bear = (close < open_) & (close.shift(1) < open_.shift(1)) & (close.shift(2) < open_.shift(2))
    three_bar_bull = (close - open_.shift(2)) >= (1.5 * atr_safe)
    three_bar_bear = (open_.shift(2) - close) >= (1.5 * atr_safe)
    bull_fvg_recent = out["bull_fvg"] | out["bull_fvg"].shift(1, fill_value=False) | out["bull_fvg"].shift(2, fill_value=False)
    bear_fvg_recent = out["bear_fvg"] | out["bear_fvg"].shift(1, fill_value=False) | out["bear_fvg"].shift(2, fill_value=False)
    out["bull_displacement"] = (three_bar_bull & (three_same_bull | bull_fvg_recent)).fillna(False).astype(bool)
    out["bear_displacement"] = (three_bar_bear & (three_same_bear | bear_fvg_recent)).fillna(False).astype(bool)

    d_lo, d_hi, d_mit, s_lo, s_hi, s_mit = _compute_supply_demand_zones(
        open_.to_numpy(dtype=float),
        high.to_numpy(dtype=float),
        low.to_numpy(dtype=float),
        close.to_numpy(dtype=float),
        out["bull_displacement"].to_numpy(dtype=bool),
        out["bear_displacement"].to_numpy(dtype=bool),
    )
    out["demand_zone_low"] = d_lo
    out["demand_zone_high"] = d_hi
    out["demand_zone_mitigated"] = d_mit
    out["supply_zone_low"] = s_lo
    out["supply_zone_high"] = s_hi
    out["supply_zone_mitigated"] = s_mit

    # ── Liquidity Tiers: Internal vs External & Protected Levels ──────────
    int_high_10 = high.rolling(10).max().shift(1)
    int_low_10 = low.rolling(10).min().shift(1)
    out["internal_sweep_bull"] = ((low < int_low_10) & (close > int_low_10)).fillna(False).astype(bool)
    out["internal_sweep_bear"] = ((high > int_high_10) & (close < int_high_10)).fillna(False).astype(bool)

    bull_prot_trig = out["bull_displacement"] & (
        out["bull_sweep"]
        | out["bull_sweep"].shift(1, fill_value=False)
        | out["bull_sweep"].shift(2, fill_value=False)
        | out["internal_sweep_bull"]
        | out["internal_sweep_bull"].shift(1, fill_value=False)
        | out["internal_sweep_bull"].shift(2, fill_value=False)
    )
    bear_prot_trig = out["bear_displacement"] & (
        out["bear_sweep"]
        | out["bear_sweep"].shift(1, fill_value=False)
        | out["bear_sweep"].shift(2, fill_value=False)
        | out["internal_sweep_bear"]
        | out["internal_sweep_bear"].shift(1, fill_value=False)
        | out["internal_sweep_bear"].shift(2, fill_value=False)
    )
    out["protected_low"] = pd.Series(
        np.where(bull_prot_trig, low.rolling(3, min_periods=1).min(), np.nan),
        index=out.index,
    ).ffill()
    out["protected_high"] = pd.Series(
        np.where(bear_prot_trig, high.rolling(3, min_periods=1).max(), np.nan),
        index=out.index,
    ).ffill()

    # ── Donchian Channels & Causal Intraday HOD ───────────────────────────
    out["donchian_high_24"] = high.rolling(24).max().shift(1)
    out["donchian_low_24"] = low.rolling(24).min().shift(1)
    dt_ist = dt_utc.dt.tz_convert("Asia/Kolkata")
    out["ist_minutes"] = (dt_ist.dt.hour * 60 + dt_ist.dt.minute).to_numpy(dtype=int)
    ist_dates = dt_ist.dt.date
    out["intraday_hod"] = (
        pd.Series(high.to_numpy(dtype=float), index=out.index)
        .groupby(ist_dates)
        .apply(lambda s: s.expanding().max().shift(1))
        .reset_index(level=0, drop=True)
        .reindex(out.index)
    )

    # ── Causal Session Range & London Sweep State ─────────────────────────
    asia_hi, asia_lo, london_sweep = _compute_session_liquidity(
        dt_utc, out["session"], high.to_numpy(dtype=float), low.to_numpy(dtype=float)
    )
    out["asia_high"] = asia_hi
    out["asia_low"] = asia_lo
    out["london_sweep_state"] = pd.Series(london_sweep, index=out.index, dtype="object")

    # ── Minor Timeframe Validated Swing State Machine (15m) ───────────────
    m15_bias, valid_low, valid_high = _compute_validated_swing_state(
        open_.to_numpy(dtype=float),
        high.to_numpy(dtype=float),
        low.to_numpy(dtype=float),
        close.to_numpy(dtype=float),
    )
    out["m15_bias"] = pd.Series(m15_bias, index=out.index, dtype="object")
    out["valid_low"] = valid_low
    out["valid_high"] = valid_high

    # ── Multi-Timeframe Causal Alignment (1H & 1D via backward merge_asof)
    try:
        src_1h = df_1h if (df_1h is not None and not df_1h.empty) else _resample_ohlcv(out, dt_utc, "1h")
        aligned_1h = _align_htf_to_ltf(dt_utc, src_1h, pd.Timedelta(hours=1))
        out["h1_bias"] = pd.Series(aligned_1h["bias"].to_numpy(), index=out.index, dtype="object")
        out["external_high"] = aligned_1h["ext_high"].to_numpy(dtype=float)
        out["external_low"] = aligned_1h["ext_low"].to_numpy(dtype=float)
        htf_bull_aligned = (aligned_1h["ema21"] > aligned_1h["ema50"]).fillna(False).to_numpy(dtype=bool)
        htf_bear_aligned = (aligned_1h["ema21"] < aligned_1h["ema50"]).fillna(False).to_numpy(dtype=bool)
        ltf_bull = (out["ema_21"] > out["ema_50"]).to_numpy(dtype=bool)
        ltf_bear = (out["ema_21"] < out["ema_50"]).to_numpy(dtype=bool)
        out["mtf_trend_aligned"] = (ltf_bull & htf_bull_aligned) | (ltf_bear & htf_bear_aligned)
    except Exception:
        out["h1_bias"] = "NEUTRAL"
        out["external_high"] = out["swing_high_20"]
        out["external_low"] = out["swing_low_20"]
        out["mtf_trend_aligned"] = False

    try:
        if df_4h is not None and not df_4h.empty:
            src_4h = df_4h
        elif df_1h is not None and not df_1h.empty:
            dt_1h = (
                pd.Series(pd.to_datetime(df_1h["datetime"], utc=True), index=df_1h.index)
                if "datetime" in df_1h.columns
                else pd.Series(pd.to_datetime(df_1h.index, unit="s", utc=True), index=df_1h.index)
            )
            src_4h = _resample_ohlcv(df_1h, dt_1h, "4h")
        else:
            src_4h = _resample_ohlcv(out, dt_utc, "4h")
        aligned_4h = _align_htf_to_ltf(dt_utc, src_4h, pd.Timedelta(hours=4))
        out["h4_bias"] = pd.Series(aligned_4h["bias"].to_numpy(), index=out.index, dtype="object")
    except Exception:
        out["h4_bias"] = "NEUTRAL"

    try:
        src_1d = df_1d if (df_1d is not None and not df_1d.empty) else _resample_ohlcv(out, dt_utc, "1D")
        aligned_1d = _align_htf_to_ltf(dt_utc, src_1d, pd.Timedelta(days=1))
        out["daily_bias"] = pd.Series(aligned_1d["bias"].to_numpy(), index=out.index, dtype="object")
        out["pdh"] = aligned_1d["bar_high"].to_numpy(dtype=float)
        out["pdl"] = aligned_1d["bar_low"].to_numpy(dtype=float)
        out["daily_ema_200"] = aligned_1d["ema200"].to_numpy(dtype=float)
    except Exception:
        out["daily_bias"] = "NEUTRAL"
        out["pdh"] = np.nan
        out["pdl"] = np.nan
        out["daily_ema_200"] = np.nan

    # ── Liquidation Features (Pre-merged CoinGlass or Causal Fallback) ────
    synth_liq = synthesize_deterministic_liquidations(out)
    for col_name in ("liq_long_usd", "liq_short_usd", "nearest_short_liq_price", "nearest_long_liq_price"):
        if col_name in out.columns:
            out[col_name] = pd.to_numeric(out[col_name], errors="coerce").fillna(synth_liq[col_name])
        else:
            out[col_name] = synth_liq[col_name]

    out["liq_net_delta"] = out["liq_short_usd"] - out["liq_long_usd"]
    liq_total = (out["liq_long_usd"] + out["liq_short_usd"]).clip(lower=0.0)
    liq_mean_48 = liq_total.rolling(48, min_periods=10).mean()
    liq_std_48 = liq_total.rolling(48, min_periods=10).std().replace(0, np.nan)
    out["liq_spike_z"] = (((liq_total - liq_mean_48) / liq_std_48).replace([np.inf, -np.inf], np.nan)).fillna(0.0)

    atr_div = out["atr14"].fillna(close * 0.005).clip(lower=1e-6)
    out["dist_to_short_liq_atr"] = ((out["nearest_short_liq_price"] - close) / atr_div).clip(lower=0.0).fillna(1.5)
    out["dist_to_long_liq_atr"] = ((close - out["nearest_long_liq_price"]) / atr_div).clip(lower=0.0).fillna(1.5)

    spike_recent_long = (out["liq_spike_z"] > 2.0) & (out["liq_long_usd"] >= out["liq_short_usd"])
    spike_recent_short = (out["liq_spike_z"] > 2.0) & (out["liq_short_usd"] >= out["liq_long_usd"])
    out["post_liq_flush_bull"] = (
        (spike_recent_long | spike_recent_long.shift(1, fill_value=False))
        & ((close > open_) | (close > out["swing_low_20"]))
    ).fillna(False).astype(bool)
    out["post_liq_flush_bear"] = (
        (spike_recent_short | spike_recent_short.shift(1, fill_value=False))
        & ((close < open_) | (close < out["swing_high_20"]))
    ).fillna(False).astype(bool)

    # ── Market Regime Tagging (TRENDING_BULL / TRENDING_BEAR / RANGING_CHOP)
    adx_s = out["adx_14"].fillna(15.0)
    d_b = out["daily_bias"].astype(str)
    h_b = out["h1_bias"].astype(str)
    bull_trend_cond = (adx_s >= 20.0) & (
        (d_b == "BULLISH")
        | ((d_b != "BEARISH") & (h_b == "BULLISH"))
        | ((d_b == "NEUTRAL") & (h_b == "NEUTRAL") & (out["ema_21"] > out["ema_50"]))
    )
    bear_trend_cond = (adx_s >= 20.0) & (
        (d_b == "BEARISH")
        | ((d_b != "BULLISH") & (h_b == "BEARISH"))
        | ((d_b == "NEUTRAL") & (h_b == "NEUTRAL") & (out["ema_21"] < out["ema_50"]))
    )
    out["market_regime"] = pd.Series(
        np.select([bull_trend_cond, bear_trend_cond], ["TRENDING_BULL", "TRENDING_BEAR"], default="RANGING_CHOP"),
        index=out.index,
        dtype="object",
    )

    if "resolution" in df.attrs:
        out.attrs["resolution"] = df.attrs["resolution"]
    logger.debug(
        "compute_features: %d rows → %d feature columns",
        len(out), len(out.columns) - len(df.columns),
    )
    return out


# ---------------------------------------------------------------------------
# Convenience: latest feature snapshot as a plain dict
# ---------------------------------------------------------------------------

def latest_features_dict(df_feat: pd.DataFrame) -> dict:
    """Return the most-recent (last) row as a JSON-safe dict."""
    row = df_feat.iloc[-1]
    return {
        "ema_21":        round(float(row["ema_21"]),  4) if pd.notna(row["ema_21"])  else None,
        "ema_50":        round(float(row["ema_50"]),  4) if pd.notna(row["ema_50"])  else None,
        "ema_spread":    round(float(row["ema_21"] - row["ema_50"]), 4)
                         if pd.notna(row["ema_21"]) and pd.notna(row["ema_50"]) else None,
        "ema_slope":     round(float(row["ema_slope"]), 6) if pd.notna(row["ema_slope"]) else None,
        "adx_14":        round(float(row["adx_14"]),  2) if pd.notna(row["adx_14"])  else None,
        "rsi_14":        round(float(row["rsi_14"]),  2) if pd.notna(row["rsi_14"])  else None,
        "atr_14":        round(float(row["atr_14"]),  4) if pd.notna(row["atr_14"])  else None,
        "atr_pct":       round(float(row["atr_pct"]), 6) if pd.notna(row["atr_pct"]) else None,
        "swing_high_20": round(float(row["swing_high_20"]), 4) if pd.notna(row["swing_high_20"]) else None,
        "swing_low_20":  round(float(row["swing_low_20"]),  4) if pd.notna(row["swing_low_20"])  else None,
        "bull_sweep":    bool(row["bull_sweep"]),
        "bear_sweep":    bool(row["bear_sweep"]),
        "bull_fvg":      bool(row["bull_fvg"]),
        "bear_fvg":      bool(row["bear_fvg"]),
        "session":       str(row["session"]),
        "return_zscore_20": round(float(row["return_zscore_20"]), 2) if "return_zscore_20" in row and pd.notna(row["return_zscore_20"]) else 0.0,
        "volume_zscore_20": round(float(row["volume_zscore_20"]), 2) if "volume_zscore_20" in row and pd.notna(row["volume_zscore_20"]) else 0.0,
        "ema_200":       round(float(row["ema_200"]), 4) if "ema_200" in row and pd.notna(row["ema_200"]) else None,
        "zscore_20":     round(float(row["zscore_20"]), 2) if "zscore_20" in row and pd.notna(row["zscore_20"]) else 0.0,
        "ibs":           round(float(row["ibs"]), 3) if "ibs" in row and pd.notna(row["ibs"]) else 0.5,
        "log_vol_ratio": round(float(row["log_vol_ratio"]), 3) if "log_vol_ratio" in row and pd.notna(row["log_vol_ratio"]) else 0.0,
        "volatility_regime": str(row["volatility_regime"]) if "volatility_regime" in row else "Normal",
        "market_regime": str(row["market_regime"]) if "market_regime" in row else "RANGING_CHOP",
        "mtf_trend_aligned": bool(row["mtf_trend_aligned"]) if "mtf_trend_aligned" in row else False,
        "daily_bias":    str(row["daily_bias"]) if "daily_bias" in row else "NEUTRAL",
        "h4_bias":       str(row["h4_bias"]) if "h4_bias" in row else "NEUTRAL",
        "h1_bias":       str(row["h1_bias"]) if "h1_bias" in row else "NEUTRAL",
        "m15_bias":      str(row["m15_bias"]) if "m15_bias" in row else "NEUTRAL",
        "valid_low":     round(float(row["valid_low"]), 4) if "valid_low" in row and pd.notna(row["valid_low"]) else None,
        "valid_high":    round(float(row["valid_high"]), 4) if "valid_high" in row and pd.notna(row["valid_high"]) else None,
        "external_high": round(float(row["external_high"]), 4) if "external_high" in row and pd.notna(row["external_high"]) else None,
        "external_low":  round(float(row["external_low"]), 4) if "external_low" in row and pd.notna(row["external_low"]) else None,
        "asia_high":     round(float(row["asia_high"]), 4) if "asia_high" in row and pd.notna(row["asia_high"]) else None,
        "asia_low":      round(float(row["asia_low"]), 4) if "asia_low" in row and pd.notna(row["asia_low"]) else None,
        "london_sweep_state": str(row["london_sweep_state"]) if "london_sweep_state" in row else "UNSWEPT",
        "bull_displacement": bool(row["bull_displacement"]) if "bull_displacement" in row else False,
        "bear_displacement": bool(row["bear_displacement"]) if "bear_displacement" in row else False,
        "liq_long_usd":  round(float(row["liq_long_usd"]), 2) if "liq_long_usd" in row and pd.notna(row["liq_long_usd"]) else 0.0,
        "liq_short_usd": round(float(row["liq_short_usd"]), 2) if "liq_short_usd" in row and pd.notna(row["liq_short_usd"]) else 0.0,
        "liq_net_delta": round(float(row["liq_net_delta"]), 2) if "liq_net_delta" in row and pd.notna(row["liq_net_delta"]) else 0.0,
        "liq_spike_z":   round(float(row["liq_spike_z"]), 2) if "liq_spike_z" in row and pd.notna(row["liq_spike_z"]) else 0.0,
        "nearest_short_liq_price": round(float(row["nearest_short_liq_price"]), 4) if "nearest_short_liq_price" in row and pd.notna(row["nearest_short_liq_price"]) else None,
        "nearest_long_liq_price":  round(float(row["nearest_long_liq_price"]), 4) if "nearest_long_liq_price" in row and pd.notna(row["nearest_long_liq_price"]) else None,
        "dist_to_short_liq_atr": round(float(row["dist_to_short_liq_atr"]), 2) if "dist_to_short_liq_atr" in row and pd.notna(row["dist_to_short_liq_atr"]) else 1.5,
        "dist_to_long_liq_atr":  round(float(row["dist_to_long_liq_atr"]), 2) if "dist_to_long_liq_atr" in row and pd.notna(row["dist_to_long_liq_atr"]) else 1.5,
        "post_liq_flush_bull": bool(row["post_liq_flush_bull"]) if "post_liq_flush_bull" in row else False,
        "post_liq_flush_bear": bool(row["post_liq_flush_bear"]) if "post_liq_flush_bear" in row else False,
        "close":         round(float(row["close"]), 4),
        "timestamp":     int(df_feat.index[-1]),
    }
