"""
Quant Hydra — core/strategy_rp.py
===================================
Modular alpha strategy engine (Phase 2).

Provides:
    • TradeSignal                — structured signal payload
    • BaseStrategy               — abstract base class for all strategies
    • TrendLiquiditySweepStrategy — EMA trend + ADX filter + 20-bar liquidity
                                    sweep + FVG/breakout confirmation (1:2.5 R:R)
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

import numpy as np
import pandas as pd

from core.config import cfg
from core.strategies.base import AlphaColumnCache, BaseStrategy, TradeSignal

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Trend + Liquidity Sweep Strategy
# ---------------------------------------------------------------------------

class TrendLiquiditySweepStrategy(BaseStrategy):
    """
    Phase 2 Trend & Liquidity Sweep Strategy.

    LONG:
        1. ema_21 > ema_50 and adx_14 >= adx_min
        2. bull_sweep occurred in last `sweep_lookback` closed candles
        3. Current candle confirms with bull_fvg OR close > high.shift(1)

    SHORT:
        1. ema_21 < ema_50 and adx_14 >= adx_min
        2. bear_sweep occurred in last `sweep_lookback` closed candles
        3. Current candle confirms with bear_fvg OR close < low.shift(1)
    """

    name: str = "trend_liquidity_sweep"

    def __init__(
        self,
        adx_min: Optional[float] = None,
        sweep_lookback: Optional[int] = None,
        atr_sl_mult: Optional[float] = None,
        rr_ratio: Optional[float] = None,
        default_contracts: Optional[int] = None,
        max_risk_usd_per_trade: Optional[float] = None,
        cooldown_bars: Optional[int] = None,
    ) -> None:
        strat_cfg = cfg.get("strategy", {}).get("trend_liquidity_sweep", {})
        self.adx_min = float(adx_min if adx_min is not None else strat_cfg.get("adx_min", 18.0))
        self.sweep_lookback = int(sweep_lookback if sweep_lookback is not None else strat_cfg.get("sweep_lookback", 3))
        self.atr_sl_mult = float(atr_sl_mult if atr_sl_mult is not None else strat_cfg.get("atr_sl_mult", 1.5))
        self.rr_ratio = float(rr_ratio if rr_ratio is not None else strat_cfg.get("rr_ratio", 2.5))
        self.default_contracts = max(
            1,
            int(default_contracts if default_contracts is not None else strat_cfg.get("default_contracts", 1)),
        )
        self.max_risk_usd_per_trade = float(
            max_risk_usd_per_trade
            if max_risk_usd_per_trade is not None
            else strat_cfg.get("max_risk_usd_per_trade", 50.0)
        )
        self.cooldown_bars = int(
            cooldown_bars if cooldown_bars is not None else strat_cfg.get("cooldown_bars", 3)
        )

    def _calc_contracts(self, risk_dist: float) -> int:
        """Compute whole integer contract size (minimum 1)."""
        if risk_dist <= 0 or not np.isfinite(risk_dist):
            return self.default_contracts
        sized = int(self.max_risk_usd_per_trade // risk_dist)
        return max(1, self.default_contracts, sized)

    def generate_signals(
        self, df_feat: pd.DataFrame, context: Optional[Any] = None
    ) -> List[TradeSignal]:
        """Scan feature DataFrame sequentially and return causal TradeSignals."""
        required_cols = {
            "open", "high", "low", "close",
            "ema_21", "ema_50", "adx_14", "atr_14",
            "bull_sweep", "bear_sweep", "bull_fvg", "bear_fvg", "session",
        }
        missing = required_cols - set(df_feat.columns)
        if missing:
            raise ValueError(f"Missing required feature columns: {sorted(missing)}")

        if df_feat.empty:
            return []

        df = df_feat.copy()

        # Lookback sweep presence within last `sweep_lookback` closed candles (causal)
        recent_bull_sweep = (
            df["bull_sweep"]
            .astype(int)
            .rolling(self.sweep_lookback, min_periods=1)
            .max()
            .astype(bool)
        )
        recent_bear_sweep = (
            df["bear_sweep"]
            .astype(int)
            .rolling(self.sweep_lookback, min_periods=1)
            .max()
            .astype(bool)
        )

        # Structural sweep extreme within the lookback window
        sweep_low_series = (
            df["low"]
            .where(df["bull_sweep"])
            .rolling(self.sweep_lookback, min_periods=1)
            .min()
        )
        sweep_high_series = (
            df["high"]
            .where(df["bear_sweep"])
            .rolling(self.sweep_lookback, min_periods=1)
            .max()
        )

        bull_break = df["close"] > df["high"].shift(1)
        bear_break = df["close"] < df["low"].shift(1)

        valid_indicators = (
            df["ema_21"].notna()
            & df["ema_50"].notna()
            & df["adx_14"].notna()
            & df["atr_14"].notna()
            & (df["atr_14"] > 0)
        )

        trending = df["adx_14"] >= self.adx_min
        uptrend = df["ema_21"] > df["ema_50"]
        downtrend = df["ema_21"] < df["ema_50"]

        long_mask = (
            valid_indicators
            & uptrend
            & trending
            & recent_bull_sweep
            & (df["bull_fvg"] | bull_break)
        )
        short_mask = (
            valid_indicators
            & downtrend
            & trending
            & recent_bear_sweep
            & (df["bear_fvg"] | bear_break)
        )

        signals: List[TradeSignal] = []
        last_long_pos: Optional[int] = None
        last_short_pos: Optional[int] = None

        timestamps = df.index.to_numpy()
        closes = df["close"].to_numpy(dtype=float)
        atrs = df["atr_14"].to_numpy(dtype=float)
        sweep_lows = sweep_low_series.to_numpy(dtype=float)
        sweep_highs = sweep_high_series.to_numpy(dtype=float)
        bull_fvgs = df["bull_fvg"].to_numpy(dtype=bool)
        bear_fvgs = df["bear_fvg"].to_numpy(dtype=bool)
        sessions = df["session"].astype(str).to_numpy()
        long_arr = long_mask.to_numpy(dtype=bool)
        short_arr = short_mask.to_numpy(dtype=bool)
        alpha_cache = AlphaColumnCache(df_feat)

        for i in range(len(df)):
            if not (long_arr[i] or short_arr[i]):
                continue
            ts = int(timestamps[i])
            iso_dt = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
            entry = float(closes[i])
            atr = float(atrs[i])
            sess = str(sessions[i])

            if long_arr[i]:
                if last_long_pos is None or (i - last_long_pos) >= self.cooldown_bars:
                    sw_low = float(sweep_lows[i]) if np.isfinite(sweep_lows[i]) else entry - self.atr_sl_mult * atr
                    stop_loss = min(sw_low, entry - self.atr_sl_mult * atr)
                    risk = entry - stop_loss
                    if risk > 0:
                        take_profit = entry + self.rr_ratio * risk
                        confirm_txt = "Bullish FVG" if bull_fvgs[i] else "Prior High Break"
                        reason = f"Uptrend + 20-bar Low Sweep + {confirm_txt}"
                        a_score, a_sum = alpha_cache.score(i, "LONG", reason)
                        signals.append(
                            TradeSignal(
                                timestamp=ts,
                                datetime=iso_dt,
                                side="LONG",
                                entry_price=round(entry, 4),
                                stop_loss=round(stop_loss, 4),
                                take_profit=round(take_profit, 4),
                                contracts=self._calc_contracts(risk),
                                risk_reward=self.rr_ratio,
                                session=sess,
                                reason=reason,
                                alpha_score=a_score,
                                human_summary=a_sum,
                            )
                        )
                        last_long_pos = i

            elif short_arr[i]:
                if last_short_pos is None or (i - last_short_pos) >= self.cooldown_bars:
                    sw_high = float(sweep_highs[i]) if np.isfinite(sweep_highs[i]) else entry + self.atr_sl_mult * atr
                    stop_loss = max(sw_high, entry + self.atr_sl_mult * atr)
                    risk = stop_loss - entry
                    if risk > 0:
                        take_profit = entry - self.rr_ratio * risk
                        confirm_txt = "Bearish FVG" if bear_fvgs[i] else "Prior Low Break"
                        reason = f"Downtrend + 20-bar High Sweep + {confirm_txt}"
                        a_score, a_sum = alpha_cache.score(i, "SHORT", reason)
                        signals.append(
                            TradeSignal(
                                timestamp=ts,
                                datetime=iso_dt,
                                side="SHORT",
                                entry_price=round(entry, 4),
                                stop_loss=round(stop_loss, 4),
                                take_profit=round(take_profit, 4),
                                contracts=self._calc_contracts(risk),
                                risk_reward=self.rr_ratio,
                                session=sess,
                                reason=reason,
                                alpha_score=a_score,
                                human_summary=a_sum,
                            )
                        )
                        last_short_pos = i

        logger.info(
            "%s generated %d signals (%d LONG, %d SHORT)",
            self.name,
            len(signals),
            sum(1 for s in signals if s.side == "LONG"),
            sum(1 for s in signals if s.side == "SHORT"),
        )
        return signals
