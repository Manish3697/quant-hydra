"""
Quant Hydra — core/regime.py
==============================
Basic volatility & trend regime classifier.

Outputs one of:
    RegimeLabel.UPTREND
    RegimeLabel.DOWNTREND
    RegimeLabel.SIDEWAYS

Algorithm (Phase 1 — lightweight, no ML dependencies):
    1. Compute ATR(14) → normalised volatility
    2. Compute EMA(20) vs EMA(50) crossover direction
    3. ADX(14) > threshold → trending; else sideways
"""

from __future__ import annotations

import logging
from enum import Enum
from typing import Optional, Tuple

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Regime labels
# ---------------------------------------------------------------------------

class RegimeLabel(str, Enum):
    UPTREND = "Uptrend"
    DOWNTREND = "Downtrend"
    SIDEWAYS = "Sideways"


# ---------------------------------------------------------------------------
# Indicator helpers
# ---------------------------------------------------------------------------

def _ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def _true_range(df: pd.DataFrame) -> pd.Series:
    high, low, close = df["high"], df["low"], df["close"]
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            (high - low),
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr


def _atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    tr = _true_range(df)
    return tr.ewm(span=period, adjust=False).mean()


def _adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Wilder's ADX."""
    high, low, close = df["high"], df["low"], df["close"]
    prev_close = close.shift(1)
    prev_high = high.shift(1)
    prev_low = low.shift(1)

    # +DM / -DM
    dm_plus = (high - prev_high).clip(lower=0)
    dm_minus = (prev_low - low).clip(lower=0)
    cond = dm_plus > dm_minus
    dm_plus = dm_plus.where(cond, 0)
    dm_minus = dm_minus.where(~cond, 0)

    atr14 = _atr(df, period)
    di_plus = 100 * _ema(dm_plus, period) / atr14
    di_minus = 100 * _ema(dm_minus, period) / atr14

    dx = (100 * (di_plus - di_minus).abs() / (di_plus + di_minus + 1e-9))
    adx = dx.ewm(span=period, adjust=False).mean()
    return adx


# ---------------------------------------------------------------------------
# Public classifier
# ---------------------------------------------------------------------------

def classify_regime(
    df: pd.DataFrame,
    adx_threshold: float = 20.0,
    ema_fast: int = 20,
    ema_slow: int = 50,
    atr_period: int = 14,
) -> Tuple[RegimeLabel, dict]:
    """
    Classify the current market regime from an OHLCV DataFrame.

    Args:
        df:             DataFrame with columns: open, high, low, close, volume
        adx_threshold:  ADX above this → trending
        ema_fast:       Fast EMA period
        ema_slow:       Slow EMA period
        atr_period:     ATR period for volatility

    Returns:
        (RegimeLabel, metrics_dict)
    """
    if len(df) < max(ema_slow, 50):
        logger.warning("Insufficient data for regime classification (%d rows)", len(df))
        return RegimeLabel.SIDEWAYS, {}

    close = df["close"]

    ema_f = _ema(close, ema_fast).iloc[-1]
    ema_s = _ema(close, ema_slow).iloc[-1]
    adx = _adx(df, atr_period).iloc[-1]
    atr = _atr(df, atr_period).iloc[-1]
    atr_pct = (atr / close.iloc[-1]) * 100

    trending = adx > adx_threshold
    bull = ema_f > ema_s

    if trending and bull:
        label = RegimeLabel.UPTREND
    elif trending and not bull:
        label = RegimeLabel.DOWNTREND
    else:
        label = RegimeLabel.SIDEWAYS

    metrics = {
        "regime": label.value,
        "adx": round(float(adx), 2),
        "ema_fast": round(float(ema_f), 4),
        "ema_slow": round(float(ema_s), 4),
        "atr": round(float(atr), 4),
        "atr_pct": round(float(atr_pct), 4),
        "trending": trending,
        "bullish": bull,
    }
    logger.info("Regime: %s | ADX=%.2f | EMA_fast=%.2f > EMA_slow=%.2f=%s",
                label.value, adx, ema_f, ema_s, bull)
    return label, metrics
