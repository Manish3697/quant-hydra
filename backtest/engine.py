"""
Quant Hydra — backtest/engine.py
=================================
Phase 3 Event-Driven + Vectorized Backtesting Engine.

Features:
    • Zero look-ahead bias bar-by-bar execution
    • Delta Exchange India fees (maker 0.02%, taker 0.05%) + slippage (0.01%)
    • Dual Stop-Loss modes:
        - "intrabar"     : stops out if candle High/Low touches SL
        - "candle_close" : stops out only if candle closes beyond SL,
                           protected by a 2x catastrophic hard stop intrabar
    • Per-trade MFE & MAE tracking (in R multiples)
    • Equity curve, drawdown curve, Sharpe, Profit Factor, Expectancy,
      Session breakdown, and Regime breakdown
"""

from __future__ import annotations

import logging
import math
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

import numpy as np
import pandas as pd

from backtest.quant_math import (
    build_metric_interpretations,
    compute_calmar_ratio,
    compute_sortino_ratio,
    evaluate_strategy_survival_gate,
    sanitize_for_json,
)
from core.config import cfg
from core.data_collector import RESOLUTION_SECONDS
from core.features import compute_features
from core.quant_models.adversarial_committee import format_post_mortem_lesson
from core.quant_models.consensus import evaluate_multi_model_consensus
from core.storage import get_recent_decision_memory_sync, record_decision_memory_sync
from core.strategies import TradeSignal, get_strategy, normalize_strategy_id
from core.strategies.base import apply_research_filters
from risk.gatekeeper import compute_adaptive_risk_profile, evaluate_trend_is_our_friend

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Configuration & Models
# ---------------------------------------------------------------------------

DELTA_MMR: Dict[str, float] = {
    "ETHUSD": 0.0025,
    "BTCUSD": 0.0025,
    "XAUTUSD": 0.005,
    "SOLUSD": 0.005,
    "XRPUSD": 0.005,
}
for _sym_spec in cfg.get("symbols", {}).get("all", []):
    if isinstance(_sym_spec, dict) and _sym_spec.get("symbol"):
        DELTA_MMR[str(_sym_spec["symbol"]).upper()] = float(
            _sym_spec.get("maint_margin_rate", 0.005)
        )


def _get_symbol_mmr(symbol: str) -> float:
    """Return Delta Exchange India maintenance margin rate for a symbol."""
    return DELTA_MMR.get(symbol.upper(), 0.005)


def _calc_isolated_liq_price(
    side: Literal["LONG", "SHORT"],
    entry_price: float,
    leverage: float,
    mmr_rate: float,
) -> float:
    """Compute Delta Exchange India isolated margin liquidation price."""
    lev = max(1.0, float(leverage))
    if side == "LONG":
        return round(max(0.01, entry_price * (1.0 - (1.0 / lev) + mmr_rate)), 4)
    return round(entry_price * (1.0 + (1.0 / lev) - mmr_rate), 4)


@dataclass
class BacktestConfig:
    initial_capital: float = 10000.0
    risk_per_trade_pct: float = 1.0
    sl_mode: Literal["intrabar", "candle_close"] = "candle_close"
    strategy: str = "trend_liquidity_sweep"
    symbol: str = "ETHUSD"
    maker_fee: float = float(cfg.get("fees", {}).get("maker", 0.0002))
    taker_fee: float = float(cfg.get("fees", {}).get("taker", 0.0005))
    gst_rate: float = float(cfg.get("fees", {}).get("gst_rate", 0.18))
    deduct_gst: bool = True
    slippage_pct: float = 0.0008
    catastrophic_sl_mult: float = 2.0
    leverage: int = 10
    fixed_margin_usd: Optional[float] = None
    rr_ratio: float = float(
        cfg.get("strategy", {}).get("trend_liquidity_sweep", {}).get("rr_ratio", 2.5)
    )
    atr_sl_mult: float = float(
        cfg.get("strategy", {}).get("trend_liquidity_sweep", {}).get("atr_sl_mult", 1.5)
    )
    adx_min: float = float(
        cfg.get("strategy", {}).get("trend_liquidity_sweep", {}).get("adx_min", 18.0)
    )
    sweep_lookback: int = int(
        cfg.get("strategy", {}).get("trend_liquidity_sweep", {}).get("sweep_lookback", 3)
    )
    cooldown_bars: int = 4
    post_sl_cooldown_bars: int = 3
    max_concurrent_positions: int = 1
    use_maker_for_tp: bool = False
    max_leverage: float = 10.0
    consensus_filter: bool = False
    strict_trend_only: bool = False
    use_research_filters: bool = True
    use_ema200_filter: bool = True
    use_zscore_filter: bool = True
    use_ibs_filter: bool = True
    use_log_vol_filter: bool = True
    inverse_vol_sizing: bool = True
    loss_streak_throttle: bool = True
    dynamic_tp_tiers: bool = True
    dynamic_risk_scaling: bool = True
    entry_mode: str = "aggressive"
    qhs_slope_mode: str = "ATR"
    record_memory: bool = False
    memory_db_path: Optional[str] = None

    def __post_init__(self) -> None:
        if self.strategy:
            self.strategy = normalize_strategy_id(self.strategy)

    def effective_leverage(self) -> float:
        """Resolve active leverage respecting both `leverage` and legacy `max_leverage`."""
        if self.leverage != 10:
            return max(1.0, float(self.leverage))
        if self.max_leverage != 10.0:
            return max(1.0, float(self.max_leverage))
        return 10.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BacktestTrade:
    trade_id: int
    entry_time: int
    exit_time: int
    entry_datetime: str
    exit_datetime: str
    side: Literal["LONG", "SHORT"]
    contracts: int
    entry_price: float
    exit_price: float
    stop_loss: float
    take_profit: float
    gross_pnl: float
    fees: float
    net_pnl: float
    r_multiple: float
    mfe_r: float
    mae_r: float
    exit_reason: str
    session: str
    regime: str
    reason: str
    strategy: str = ""
    leverage: float = 10.0
    notional_usd: float = 0.0
    margin_used_usd: float = 0.0
    liquidation_price: float = 0.0
    planned_rr: float = 0.0
    gst_usd: float = 0.0
    fees_with_gst_usd: float = 0.0
    duration_seconds: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BacktestResult:
    config: Dict[str, Any]
    metrics: Dict[str, Any]
    session_breakdown: Dict[str, Dict[str, Any]]
    regime_breakdown: Dict[str, Dict[str, Any]]
    equity_curve: List[Dict[str, Any]]
    trades: List[Dict[str, Any]]

    def to_dict(self) -> Dict[str, Any]:
        return sanitize_for_json({
            "config": self.config,
            "metrics": self.metrics,
            "session_breakdown": self.session_breakdown,
            "regime_breakdown": self.regime_breakdown,
            "equity_curve": self.equity_curve,
            "trades": self.trades,
        })


# ---------------------------------------------------------------------------
# Causal Regime Tagging
# ---------------------------------------------------------------------------

def _causal_regime_series(df_feat: pd.DataFrame, adx_threshold: float = 20.0) -> pd.Series:
    """Zero-look-ahead per-bar regime label from precomputed causal indicators."""
    trending = df_feat["adx_14"] >= adx_threshold
    bull = df_feat["ema_21"] > df_feat["ema_50"]
    bear = df_feat["ema_21"] < df_feat["ema_50"]

    conditions = [
        trending & bull,
        trending & bear,
    ]
    choices = ["Uptrend", "Downtrend"]
    return pd.Series(
        np.select(conditions, choices, default="Sideways"),
        index=df_feat.index,
        dtype="object",
    )


def build_strategy_for_config(bt_cfg: BacktestConfig):
    """Instantiate the configured surviving strategy object from a BacktestConfig."""
    strat_name = normalize_strategy_id(bt_cfg.strategy)
    if strat_name == "trend_liquidity_sweep":
        return get_strategy(
            strat_name,
            adx_min=bt_cfg.adx_min,
            sweep_lookback=bt_cfg.sweep_lookback,
            atr_sl_mult=bt_cfg.atr_sl_mult,
            rr_ratio=bt_cfg.rr_ratio,
            cooldown_bars=bt_cfg.cooldown_bars,
        )
    if strat_name == "qhs-strategy":
        return get_strategy(
            strat_name,
            calc_method=getattr(bt_cfg, "qhs_slope_mode", "ATR"),
            cooldown_bars=bt_cfg.cooldown_bars,
            entry_mode=bt_cfg.entry_mode,
        )
    return get_strategy(
        strat_name,
        rr_ratio=bt_cfg.rr_ratio,
        atr_sl_mult=bt_cfg.atr_sl_mult,
        cooldown_bars=bt_cfg.cooldown_bars,
        entry_mode=bt_cfg.entry_mode,
    )


# ---------------------------------------------------------------------------
# Backtest Engine
# ---------------------------------------------------------------------------

def _infer_resolution_seconds(
    timestamps: Any,
    resolution: Optional[str] = None,
) -> int:
    """Resolve candle interval in seconds from explicit resolution string or bar timestamps."""
    if resolution:
        key = resolution.strip().lower()
        if key in RESOLUTION_SECONDS:
            return int(RESOLUTION_SECONDS[key])
    ts_arr = np.asarray(timestamps, dtype=np.int64)
    if len(ts_arr) > 1:
        diffs = np.diff(ts_arr if np.all(ts_arr[:-1] <= ts_arr[1:]) else np.sort(ts_arr))
        pos = diffs[diffs > 0]
        if len(pos) > 0:
            return int(np.median(pos))
    return 900


def drop_unclosed_last_candle(
    df_ohlcv: pd.DataFrame,
    df_feat: Optional[pd.DataFrame] = None,
    resolution: Optional[str] = None,
    now_utc: Optional[float] = None,
) -> Tuple[pd.DataFrame, Optional[pd.DataFrame]]:
    """
    Exclude the final OHLCV candle when its interval is still forming
    (`now_utc < bar_open_utc + resolution_seconds`) so backtests remain
    100% immutable across live ticks.
    """
    if isinstance(df_feat, str) and resolution is None:
        resolution = df_feat
        df_feat = None
    if df_ohlcv.empty or len(df_ohlcv) < 2:
        return df_ohlcv, df_feat

    df_sorted = df_ohlcv if df_ohlcv.index.is_monotonic_increasing else df_ohlcv.sort_index()
    res_secs = _infer_resolution_seconds(df_sorted.index, resolution=resolution)
    last_bar_open = int(df_sorted.index[-1])
    current_utc = time.time() if now_utc is None else float(now_utc)

    if current_utc < (last_bar_open + res_secs):
        df_trimmed = df_sorted.iloc[:-1]
        if df_feat is None:
            return df_trimmed, None
        feat_sorted = df_feat if df_feat.index.is_monotonic_increasing else df_feat.sort_index()
        if len(feat_sorted) == len(df_sorted) and int(feat_sorted.index[-1]) == last_bar_open:
            feat_trimmed = feat_sorted.iloc[:-1]
        else:
            feat_trimmed = feat_sorted.loc[feat_sorted.index.isin(df_trimmed.index)]
        return df_trimmed, feat_trimmed

    return df_sorted, df_feat


class BacktestEngine:
    """
    Bar-by-bar simulator supporting dual stop-loss modes, realistic fees &
    slippage, MFE/MAE excursion tracking, and full institutional metrics.
    """

    def __init__(self, config: Optional[BacktestConfig] = None) -> None:
        self.cfg = config or BacktestConfig()

    @staticmethod
    def prepare_simulation_cache(
        df_ohlcv: pd.DataFrame,
        df_feat: Optional[pd.DataFrame] = None,
        resolution: Optional[str] = None,
        now_utc: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Extract immutable numpy arrays and bar metadata once across closed historical candles."""
        df, df_feat_clean = drop_unclosed_last_candle(
            df_ohlcv, df_feat, resolution=resolution, now_utc=now_utc
        )
        if df_feat_clean is not None and {"ema_21", "ema_50", "adx_14", "session"}.issubset(df_feat_clean.columns):
            regime_series = _causal_regime_series(df_feat_clean)
            session_series = df_feat_clean["session"].astype(str)
        else:
            regime_series = pd.Series("Sideways", index=df.index, dtype="object")
            session_series = pd.Series("OFF_PEAK", index=df.index, dtype="object")

        timestamps = df.index.to_numpy(dtype=np.int64)
        n_bars = len(timestamps)
        median_sec = float(_infer_resolution_seconds(timestamps, resolution=resolution))
        bars_per_year = (365.0 * 86400.0) / max(median_sec, 60.0)
        span_seconds = float(timestamps[-1] - timestamps[0]) if n_bars > 1 else 86400.0

        if df_feat_clean is not None and "atr_pct" in df_feat_clean.columns:
            atr_pct_arr = pd.to_numeric(df_feat_clean["atr_pct"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
        else:
            c_arr = df["close"].to_numpy(dtype=float)
            hl_arr = np.maximum(0.0, df["high"].to_numpy(dtype=float) - df["low"].to_numpy(dtype=float))
            atr_pct_arr = np.where(c_arr > 0, hl_arr / np.maximum(c_arr, 1e-9), 0.005)
        pos_sigmas = atr_pct_arr[np.isfinite(atr_pct_arr) & (atr_pct_arr > 1e-6)]
        baseline_sigma = float(np.median(pos_sigmas)) if len(pos_sigmas) > 0 else 0.005

        if "atr_14" in df_feat_clean.columns if df_feat_clean is not None else False:
            atr14_arr = pd.to_numeric(df_feat_clean["atr_14"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
        else:
            atr14_arr = np.maximum(0.0, df["high"].to_numpy(dtype=float) - df["low"].to_numpy(dtype=float))

        return {
            "n_bars": n_bars,
            "timestamps": timestamps,
            "highs": df["high"].to_numpy(dtype=float),
            "lows": df["low"].to_numpy(dtype=float),
            "closes": df["close"].to_numpy(dtype=float),
            "atr_14": atr14_arr,
            "atr_pct": atr_pct_arr,
            "baseline_sigma": baseline_sigma,
            "regimes": regime_series.to_numpy(),
            "sessions": session_series.to_numpy(),
            "bars_per_year": bars_per_year,
            "span_seconds": span_seconds,
        }

    def _size_position(
        self,
        equity: float,
        entry_fill: float,
        stop_loss: float,
        *,
        cur_sigma: Optional[float] = None,
        baseline_sigma: Optional[float] = None,
        consecutive_losses: int = 0,
        risk_r_multiplier: float = 1.0,
    ) -> int:
        eff_lev = self.cfg.effective_leverage()
        if self.cfg.fixed_margin_usd is not None and self.cfg.fixed_margin_usd > 0:
            notional_budget = float(self.cfg.fixed_margin_usd) * eff_lev
            return max(1, int(math.floor(notional_budget / max(entry_fill, 1e-6))))
        risk_unit = abs(entry_fill - stop_loss)
        if risk_unit <= 0 or equity <= 0:
            return 1

        vol_scalar = 1.0
        if (
            self.cfg.inverse_vol_sizing
            and cur_sigma is not None
            and baseline_sigma is not None
            and math.isfinite(cur_sigma)
            and cur_sigma > 1e-6
            and baseline_sigma > 1e-6
        ):
            vol_scalar = max(0.40, min(1.60, float(baseline_sigma) / float(cur_sigma)))

        streak_scalar = 0.50 if (self.cfg.loss_streak_throttle and consecutive_losses >= 3) else 1.0
        eff_risk_pct = float(self.cfg.risk_per_trade_pct) * max(0.25, float(risk_r_multiplier)) * vol_scalar * streak_scalar
        risk_budget = equity * (eff_risk_pct / 100.0)
        qty_by_risk = int(risk_budget // risk_unit)
        max_notional = equity * eff_lev
        qty_by_lev = int(max_notional // max(entry_fill, 1e-6))
        if qty_by_lev <= 0:
            return 1
        return max(1, min(qty_by_risk, qty_by_lev))

    def _build_group_breakdown(
        self,
        trades: List[BacktestTrade],
        keys: List[str],
        attr: str,
    ) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        for k in keys:
            subset = [t for t in trades if getattr(t, attr) == k]
            n = len(subset)
            wins = sum(1 for t in subset if t.net_pnl > 0)
            net_pnl = round(sum(t.net_pnl for t in subset), 2)
            win_rate = round((wins / n) * 100.0, 2) if n > 0 else 0.0
            out[k] = {
                "trades": n,
                "wins": wins,
                "win_rate_pct": win_rate,
                "net_pnl_usd": net_pnl,
            }
        return out

    def run(
        self,
        df_ohlcv: pd.DataFrame,
        df_feat: Optional[pd.DataFrame] = None,
        strategy_context: Optional[Any] = None,
        sim_cache: Optional[Dict[str, Any]] = None,
        include_equity_curve: bool = True,
        resolution: Optional[str] = None,
        now_utc: Optional[float] = None,
    ) -> BacktestResult:
        """Compute features + signals on strictly closed historical candles and simulate bar-by-bar."""
        if df_ohlcv.empty:
            raise ValueError("Cannot run backtest on empty OHLCV DataFrame.")

        df_closed, feat_closed = drop_unclosed_last_candle(
            df_ohlcv, df_feat, resolution=resolution, now_utc=now_utc
        )
        feat_df = feat_closed if feat_closed is not None else compute_features(df_closed)
        if resolution and hasattr(feat_df, "attrs"):
            feat_df.attrs["resolution"] = resolution
        strategy = build_strategy_for_config(self.cfg)
        signals = strategy.generate_signals(feat_df, context=strategy_context)
        if self.cfg.use_research_filters and signals:
            signals = apply_research_filters(
                signals,
                feat_df,
                use_ema200_filter=bool(self.cfg.use_ema200_filter),
                use_zscore_filter=bool(self.cfg.use_zscore_filter),
                use_ibs_filter=bool(self.cfg.use_ibs_filter),
                use_log_vol_filter=bool(self.cfg.use_log_vol_filter),
            )
        if self.cfg.strict_trend_only and signals:
            ts_map = {int(t): idx for idx, t in enumerate(feat_df.index.to_numpy())}
            filtered_sigs: List[TradeSignal] = []
            for s in signals:
                idx = ts_map.get(int(s.timestamp))
                if idx is None:
                    continue
                row = feat_df.iloc[idx]
                dec = evaluate_trend_is_our_friend(
                    symbol=self.cfg.symbol,
                    side=s.side,
                    daily_bias=str(row.get("daily_bias", "NEUTRAL")),
                    h1_bias=str(row.get("h1_bias", "NEUTRAL")),
                    m15_bias=str(row.get("m15_bias", "NEUTRAL")),
                    adx_14=float(row.get("adx_14", 18.0) or 18.0),
                    rr_ratio=float(s.risk_reward),
                    raw_probability=float(s.alpha_score),
                    strict_trend_only=True,
                )
                if dec.approved:
                    filtered_sigs.append(s)
            signals = filtered_sigs
        return self.simulate_from_signals(
            df_closed,
            signals,
            df_feat=feat_df,
            sim_cache=sim_cache,
            include_equity_curve=include_equity_curve,
            resolution=resolution,
            now_utc=now_utc,
        )

    def simulate_from_signals(
        self,
        df_ohlcv: pd.DataFrame,
        signals: List[TradeSignal],
        df_feat: Optional[pd.DataFrame] = None,
        sim_cache: Optional[Dict[str, Any]] = None,
        include_equity_curve: bool = True,
        resolution: Optional[str] = None,
        now_utc: Optional[float] = None,
    ) -> BacktestResult:
        """
        Simulate a list of pre-generated TradeSignals over OHLCV bars.
        """
        if df_ohlcv.empty:
            raise ValueError("Cannot simulate on empty OHLCV DataFrame.")

        cache = (
            sim_cache
            if sim_cache is not None
            else self.prepare_simulation_cache(
                df_ohlcv, df_feat, resolution=resolution, now_utc=now_utc
            )
        )
        df_closed_view, feat_closed_view = drop_unclosed_last_candle(
            df_ohlcv, df_feat, resolution=resolution, now_utc=now_utc
        )
        if self.cfg.consensus_filter and feat_closed_view is None:
            feat_closed_view = compute_features(df_closed_view)

        mem_db = Path(self.cfg.memory_db_path) if self.cfg.memory_db_path else None
        in_run_lessons: deque[Dict[str, Any]] = deque(maxlen=10)
        if self.cfg.consensus_filter:
            for row in reversed(
                get_recent_decision_memory_sync(self.cfg.symbol, strategy=self.cfg.strategy, limit=10, db_path=mem_db)
            ):
                in_run_lessons.append(row)

        consensus_evaluated = 0
        consensus_approved = 0
        consensus_vetoed = 0
        res_secs = _infer_resolution_seconds(cache["timestamps"], resolution=resolution)
        res_str = resolution or "15m"

        # Map signal timestamp -> signal (first signal if duplicate timestamps)
        signal_by_ts: Dict[int, TradeSignal] = {}
        for s in signals:
            if s.timestamp not in signal_by_ts:
                signal_by_ts[s.timestamp] = s

        n_bars = cache["n_bars"]
        timestamps = cache["timestamps"]
        highs = cache["highs"]
        lows = cache["lows"]
        closes = cache["closes"]
        atr14_arr = cache.get("atr_14")
        atr_pct_arr = cache.get("atr_pct")
        baseline_sigma = float(cache.get("baseline_sigma", 0.005))
        regimes = cache["regimes"]
        sessions = cache["sessions"]

        feat_h1 = (
            feat_closed_view["h1_bias"].astype(str).to_numpy()
            if feat_closed_view is not None and "h1_bias" in feat_closed_view.columns
            else None
        )
        feat_h4 = (
            feat_closed_view["h4_bias"].astype(str).to_numpy()
            if feat_closed_view is not None and "h4_bias" in feat_closed_view.columns
            else None
        )
        feat_vol_z = (
            feat_closed_view["volume_zscore_20"].to_numpy(dtype=float)
            if feat_closed_view is not None and "volume_zscore_20" in feat_closed_view.columns
            else None
        )
        feat_vol_reg = (
            feat_closed_view["volatility_regime"].astype(str).to_numpy()
            if feat_closed_view is not None and "volatility_regime" in feat_closed_view.columns
            else None
        )
        feat_mtf = (
            feat_closed_view["mtf_trend_aligned"].to_numpy(dtype=bool)
            if feat_closed_view is not None and "mtf_trend_aligned" in feat_closed_view.columns
            else None
        )

        equity = float(self.cfg.initial_capital)
        peak_equity = equity
        max_dd_usd = 0.0
        max_dd_pct = 0.0
        gst_rate = max(0.0, float(self.cfg.gst_rate))
        deduct_gst = bool(self.cfg.deduct_gst)
        eff_leverage = self.cfg.effective_leverage()
        mmr_rate = _get_symbol_mmr(self.cfg.symbol)
        max_concurrent = max(1, int(self.cfg.max_concurrent_positions))
        cooldown_bars = max(0, int(self.cfg.cooldown_bars))
        post_sl_cooldown_bars = max(0, int(self.cfg.post_sl_cooldown_bars))

        equity_curve: List[Dict[str, Any]] = []
        eq_vals_arr = np.empty(n_bars, dtype=float)
        closed_trades: List[BacktestTrade] = []

        # Active trade positions, post-exit/post-SL cooldown & consecutive loss throttle state
        active_positions: List[Dict[str, Any]] = []
        last_exit_idx: Optional[int] = None
        last_sl_exit_idx: Optional[int] = None
        consecutive_losses = 0
        trade_seq = 0

        for i in range(n_bars):
            ts = int(timestamps[i])
            bar_high = float(highs[i])
            bar_low = float(lows[i])
            bar_close = float(closes[i])
            bar_atr = float(atr14_arr[i]) if (atr14_arr is not None and i < len(atr14_arr) and math.isfinite(float(atr14_arr[i]))) else max(1e-6, bar_high - bar_low)

            # 1. Manage open positions on bar i (entered strictly prior to bar i)
            still_open: List[Dict[str, Any]] = []
            for active in active_positions:
                if i <= active["entry_idx"]:
                    still_open.append(active)
                    continue
                side = active["side"]
                entry_fill = active["entry_fill"]
                sl = active["stop_loss"]
                tp = active["take_profit"]
                tp1_px = active.get("tp1_price")
                tp2_px = active.get("tp2_price")
                risk_unit = active["risk_unit"]

                # Update MFE & MAE in R
                if side == "LONG":
                    fav_r = max(0.0, (bar_high - entry_fill) / risk_unit)
                    adv_r = max(0.0, (entry_fill - bar_low) / risk_unit)
                else:
                    fav_r = max(0.0, (entry_fill - bar_low) / risk_unit)
                    adv_r = max(0.0, (bar_high - entry_fill) / risk_unit)

                active["mfe_r"] = max(active["mfe_r"], fav_r)
                active["mae_r"] = max(active["mae_r"], adv_r)

                exit_raw: Optional[float] = None
                exit_reason: Optional[str] = None
                is_tp_exit = False
                liq_px = float(active.get("liquidation_price", 0.0))

                # Step A: Check liquidation or SL first (conservative tie-break)
                if self.cfg.sl_mode == "intrabar":
                    if side == "LONG":
                        if liq_px > 0 and bar_low <= liq_px and liq_px >= sl:
                            exit_raw, exit_reason = liq_px, "LIQUIDATED"
                        elif bar_low <= sl:
                            exit_raw = sl
                            exit_reason = "BE_SL_HIT" if active.get("sl_is_be") else ("TRAIL_SL_HIT" if active.get("tp2_hit") else "SL_INTRABAR")
                        elif liq_px > 0 and bar_low <= liq_px:
                            exit_raw, exit_reason = liq_px, "LIQUIDATED"
                    else:
                        if liq_px > 0 and bar_high >= liq_px and liq_px <= sl:
                            exit_raw, exit_reason = liq_px, "LIQUIDATED"
                        elif bar_high >= sl:
                            exit_raw = sl
                            exit_reason = "BE_SL_HIT" if active.get("sl_is_be") else ("TRAIL_SL_HIT" if active.get("tp2_hit") else "SL_INTRABAR")
                        elif liq_px > 0 and bar_high >= liq_px:
                            exit_raw, exit_reason = liq_px, "LIQUIDATED"
                else:
                    cat_dist = self.cfg.catastrophic_sl_mult * risk_unit
                    if side == "LONG":
                        cat_sl = entry_fill - cat_dist
                        if liq_px > 0 and bar_low <= liq_px and liq_px >= cat_sl:
                            exit_raw, exit_reason = liq_px, "LIQUIDATED"
                        elif bar_low <= cat_sl:
                            exit_raw, exit_reason = cat_sl, "SL_CATASTROPHIC"
                        elif bar_close <= sl:
                            exit_raw = bar_close
                            exit_reason = "BE_SL_HIT" if active.get("sl_is_be") else ("TRAIL_SL_HIT" if active.get("tp2_hit") else "SL_CANDLE_CLOSE")
                        elif liq_px > 0 and bar_low <= liq_px:
                            exit_raw, exit_reason = liq_px, "LIQUIDATED"
                    else:
                        cat_sl = entry_fill + cat_dist
                        if liq_px > 0 and bar_high >= liq_px and liq_px <= cat_sl:
                            exit_raw, exit_reason = liq_px, "LIQUIDATED"
                        elif bar_high >= cat_sl:
                            exit_raw, exit_reason = cat_sl, "SL_CATASTROPHIC"
                        elif bar_close >= sl:
                            exit_raw = bar_close
                            exit_reason = "BE_SL_HIT" if active.get("sl_is_be") else ("TRAIL_SL_HIT" if active.get("tp2_hit") else "SL_CANDLE_CLOSE")
                        elif liq_px > 0 and bar_high >= liq_px:
                            exit_raw, exit_reason = liq_px, "LIQUIDATED"

                # Step B: Partial TP1 (50% + move SL -> BE +0.1R) and TP2 (30% + trail 15m swing)
                if exit_raw is None and self.cfg.dynamic_tp_tiers and tp1_px is not None:
                    tp1_reached = (bar_high >= tp1_px) if side == "LONG" else (bar_low <= tp1_px)
                    if tp1_reached and not active["tp1_hit"]:
                        active["tp1_hit"] = True
                        active["sl_is_be"] = True
                        be_px = entry_fill + 0.10 * risk_unit if side == "LONG" else entry_fill - 0.10 * risk_unit
                        active["stop_loss"] = max(active["stop_loss"], be_px) if side == "LONG" else min(active["stop_loss"], be_px)
                        rem_q = active["remaining_qty"]
                        if rem_q > 1:
                            p1_frac = float(active.get("partial_tp1_pct") or 0.50)
                            part_q = max(1, min(rem_q - 1, int(round(active["contracts"] * p1_frac))))
                            exit_fee_rate = self.cfg.maker_fee if self.cfg.use_maker_for_tp else self.cfg.taker_fee
                            p_gross = (tp1_px - entry_fill) * part_q if side == "LONG" else (entry_fill - tp1_px) * part_q
                            p_fee = part_q * entry_fill * self.cfg.taker_fee + part_q * tp1_px * exit_fee_rate
                            p_gst = p_fee * gst_rate
                            equity += p_gross - p_fee - (p_gst if deduct_gst else 0.0)
                            active["realized_gross"] += p_gross
                            active["realized_fees"] += p_fee
                            active["realized_gst"] += p_gst
                            active["remaining_qty"] -= part_q

                if exit_raw is None and self.cfg.dynamic_tp_tiers and tp2_px is not None:
                    tp2_reached = (bar_high >= tp2_px) if side == "LONG" else (bar_low <= tp2_px)
                    if tp2_reached and not active["tp2_hit"]:
                        active["tp2_hit"] = True
                        active["sl_is_be"] = False
                        rem_q = active["remaining_qty"]
                        if rem_q > 1:
                            part_q = max(1, min(rem_q - 1, int(round(active["contracts"] * 0.30))))
                            exit_fee_rate = self.cfg.maker_fee if self.cfg.use_maker_for_tp else self.cfg.taker_fee
                            p_gross = (tp2_px - entry_fill) * part_q if side == "LONG" else (entry_fill - tp2_px) * part_q
                            p_fee = part_q * entry_fill * self.cfg.taker_fee + part_q * tp2_px * exit_fee_rate
                            p_gst = p_fee * gst_rate
                            equity += p_gross - p_fee - (p_gst if deduct_gst else 0.0)
                            active["realized_gross"] += p_gross
                            active["realized_fees"] += p_fee
                            active["realized_gst"] += p_gst
                            active["remaining_qty"] -= part_q

                # Step C: Final full TP hit (TP3 runner or single-TP fallback)
                if exit_raw is None:
                    tp_reached = (bar_high >= tp) if side == "LONG" else (bar_low <= tp)
                    if tp_reached:
                        exit_raw, exit_reason, is_tp_exit = tp, "TP_HIT", True

                # Trailing 15m swing protection after TP2 when remaining runner stays open
                if exit_raw is None and self.cfg.dynamic_tp_tiers and active.get("tp2_hit") and i >= 2:
                    sw_win_lo = float(min(lows[max(0, i - 2) : i + 1])) - 0.15 * bar_atr
                    sw_win_hi = float(max(highs[max(0, i - 2) : i + 1])) + 0.15 * bar_atr
                    if side == "LONG" and sw_win_lo < bar_close:
                        active["stop_loss"] = max(active["stop_loss"], sw_win_lo)
                    elif side == "SHORT" and sw_win_hi > bar_close:
                        active["stop_loss"] = min(active["stop_loss"], sw_win_hi)

                # Force EOD close on final candle if still open
                if exit_raw is None and i == n_bars - 1:
                    exit_raw, exit_reason = bar_close, "EOD_CLOSE"

                if exit_raw is not None and exit_reason is not None:
                    # Apply exit slippage (adverse); liquidation fills directly at liq price
                    if exit_reason == "LIQUIDATED":
                        exit_fill = exit_raw
                        exit_fee_rate = self.cfg.taker_fee
                    elif is_tp_exit and self.cfg.use_maker_for_tp:
                        exit_fill = exit_raw
                        exit_fee_rate = self.cfg.maker_fee
                    elif is_tp_exit:
                        if side == "LONG":
                            exit_fill = exit_raw * (1.0 - self.cfg.slippage_pct)
                        else:
                            exit_fill = exit_raw * (1.0 + self.cfg.slippage_pct)
                        exit_fee_rate = self.cfg.taker_fee
                    else:
                        if side == "LONG":
                            exit_fill = exit_raw * (1.0 - self.cfg.slippage_pct)
                        else:
                            exit_fill = exit_raw * (1.0 + self.cfg.slippage_pct)
                        exit_fee_rate = self.cfg.taker_fee

                    orig_qty = active["contracts"]
                    rem_qty = active["remaining_qty"]
                    entry_fee = rem_qty * entry_fill * self.cfg.taker_fee
                    exit_fee = rem_qty * exit_fill * exit_fee_rate
                    rem_fees = entry_fee + exit_fee
                    rem_gst = rem_fees * gst_rate

                    if side == "LONG":
                        rem_gross = (exit_fill - entry_fill) * rem_qty
                    else:
                        rem_gross = (entry_fill - exit_fill) * rem_qty

                    equity += rem_gross - rem_fees - (rem_gst if deduct_gst else 0.0)
                    gross_pnl = active["realized_gross"] + rem_gross
                    fees = active["realized_fees"] + rem_fees
                    trade_gst = active["realized_gst"] + rem_gst
                    net_pnl = gross_pnl - fees - (trade_gst if deduct_gst else 0.0)
                    r_mult = net_pnl / max(risk_unit * orig_qty, 1e-9)
                    notional = orig_qty * entry_fill
                    qty = orig_qty

                    # Track consecutive losses for 50% step-down recovery & post-exit / post-SL cooldown
                    if net_pnl > 0:
                        consecutive_losses = 0
                    else:
                        consecutive_losses += 1
                    last_exit_idx = i
                    if ("SL" in exit_reason) or (exit_reason == "LIQUIDATED"):
                        last_sl_exit_idx = i

                    trade_seq += 1
                    closed_trades.append(
                        BacktestTrade(
                            trade_id=trade_seq,
                            entry_time=active["entry_time"],
                            exit_time=ts,
                            entry_datetime=datetime.fromtimestamp(active["entry_time"], tz=timezone.utc).isoformat(),
                            exit_datetime=datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
                            side=side,
                            contracts=qty,
                            entry_price=round(entry_fill, 4),
                            exit_price=round(exit_fill, 4),
                            stop_loss=round(sl, 4),
                            take_profit=round(tp, 4),
                            gross_pnl=round(gross_pnl, 4),
                            fees=round(fees, 4),
                            net_pnl=round(net_pnl, 4),
                            r_multiple=round(r_mult, 3),
                            mfe_r=round(active["mfe_r"], 3),
                            mae_r=round(active["mae_r"], 3),
                            exit_reason=exit_reason,
                            session=active["session"],
                            regime=active["regime"],
                            reason=active["reason"],
                            strategy=active.get("strategy", self.cfg.strategy),
                            leverage=round(eff_leverage, 1),
                            notional_usd=round(notional, 2),
                            margin_used_usd=round(notional / eff_leverage, 2),
                            liquidation_price=round(liq_px, 4),
                            planned_rr=round(abs(tp - entry_fill) / max(risk_unit, 1e-9), 2),
                            gst_usd=round(trade_gst, 4),
                            fees_with_gst_usd=round(fees + trade_gst, 4),
                            duration_seconds=max(0, ts - int(active["entry_time"])),
                        )
                    )
                    if self.cfg.consensus_filter or self.cfg.record_memory:
                        t_last = closed_trades[-1]
                        out_lbl, lesson_txt = format_post_mortem_lesson(
                            symbol=self.cfg.symbol,
                            strategy=t_last.strategy,
                            side=t_last.side,
                            session=t_last.session,
                            regime=t_last.regime,
                            exit_reason=t_last.exit_reason,
                            r_multiple=t_last.r_multiple,
                            net_pnl=t_last.net_pnl,
                        )
                        in_run_lessons.append({
                            "symbol": self.cfg.symbol.upper(),
                            "strategy": t_last.strategy,
                            "session": t_last.session,
                            "regime": t_last.regime,
                            "side": t_last.side,
                            "outcome": out_lbl,
                            "r_multiple": t_last.r_multiple,
                            "net_pnl": t_last.net_pnl,
                            "lesson_text": lesson_txt,
                            "ts": t_last.exit_time,
                        })
                else:
                    still_open.append(active)
            active_positions = still_open

            # 2. Enter new position on bar i close if slots available, past post-exit / post-SL cooldown, and signal exists
            in_cooldown = (
                ((last_exit_idx is not None) and ((i - last_exit_idx) < cooldown_bars))
                or ((last_sl_exit_idx is not None) and ((i - last_sl_exit_idx) < post_sl_cooldown_bars))
            )
            if len(active_positions) < max_concurrent and not in_cooldown and ts in signal_by_ts and i < n_bars - 1:
                sig = signal_by_ts[ts]
                committee_verdict = "APPROVED"
                if self.cfg.consensus_filter:
                    consensus_evaluated += 1
                    slice_start = max(0, i - 127)
                    bar_ohlcv = df_closed_view.iloc[slice_start : i + 1]
                    bar_feat = (
                        feat_closed_view.iloc[slice_start : i + 1]
                        if feat_closed_view is not None
                        else bar_ohlcv
                    )
                    curr_dd = ((peak_equity - equity) / peak_equity) * 100.0 if peak_equity > 0 else 0.0
                    cons = evaluate_multi_model_consensus(
                        symbol=self.cfg.symbol,
                        resolution=res_str,
                        strategy=str(getattr(sig, "strategy", "") or self.cfg.strategy),
                        df_ohlcv=bar_ohlcv,
                        df_feat=bar_feat,
                        signal=sig,
                        resolution_seconds=res_secs,
                        drawdown_pct=curr_dd,
                        recent_lessons=list(reversed(in_run_lessons)),
                        db_path=mem_db,
                    )
                    committee_verdict = str(cons["committee"]["committee_verdict"])
                    if committee_verdict == "VETOED":
                        consensus_vetoed += 1
                        sig = None
                    else:
                        consensus_approved += 1

                if sig is not None:
                    raw_entry = float(sig.entry_price)
                    raw_sl = float(sig.stop_loss)
                    raw_tp = float(sig.take_profit)
                    if not (math.isfinite(raw_entry) and math.isfinite(raw_sl) and math.isfinite(raw_tp)):
                        sig = None
                if sig is not None:
                    raw_entry = float(sig.entry_price)
                    if sig.side == "LONG":
                        entry_fill = raw_entry * (1.0 + self.cfg.slippage_pct)
                    else:
                        entry_fill = raw_entry * (1.0 - self.cfg.slippage_pct)

                    risk_unit = abs(entry_fill - float(sig.stop_loss))
                    if math.isfinite(risk_unit) and risk_unit > 1e-9:
                        cur_sigma = float(atr_pct_arr[i]) if (atr_pct_arr is not None and i < len(atr_pct_arr)) else baseline_sigma
                        r_mult_risk = 1.0
                        if self.cfg.dynamic_risk_scaling:
                            vz = float(feat_vol_z[i]) if (feat_vol_z is not None and i < len(feat_vol_z) and math.isfinite(float(feat_vol_z[i]))) else 0.0
                            vol_ratio_est = max(0.5, 1.0 + vz * 0.5)
                            conf_est = float(sig.alpha_score) + (8.0 if (feat_mtf is not None and bool(feat_mtf[i])) else 0.0)
                            adp = compute_adaptive_risk_profile(
                                symbol=self.cfg.symbol,
                                side=sig.side,
                                base_risk_pct=self.cfg.risk_per_trade_pct,
                                confluence_pct=conf_est,
                                h4_bias=str(feat_h4[i]) if (feat_h4 is not None and i < len(feat_h4)) else "NEUTRAL",
                                h1_bias=str(feat_h1[i]) if (feat_h1 is not None and i < len(feat_h1)) else "NEUTRAL",
                                volume_ratio=vol_ratio_est,
                                is_danger_window=False,
                                volatility_regime=str(feat_vol_reg[i]) if (feat_vol_reg is not None and i < len(feat_vol_reg)) else "Normal",
                            )
                            r_mult_risk = float(adp["risk_r_multiplier"])

                        meta_d = getattr(sig, "metadata", None) or {}
                        sig_risk_mult = float(meta_d.get("risk_multiplier") or 1.0)
                        if sig_risk_mult > 0.0 and abs(sig_risk_mult - 1.0) > 1e-6:
                            r_mult_risk = float(np.clip(r_mult_risk * sig_risk_mult, 0.25, 2.0))
                        qty = self._size_position(
                            equity,
                            entry_fill,
                            float(sig.stop_loss),
                            cur_sigma=cur_sigma,
                            baseline_sigma=baseline_sigma,
                            consecutive_losses=consecutive_losses,
                            risk_r_multiplier=r_mult_risk,
                        )
                        if self.cfg.consensus_filter and committee_verdict == "REDUCED_SIZE" and self.cfg.fixed_margin_usd is None:
                            qty = max(1, qty // 2)
                        liq_px = _calc_isolated_liq_price(sig.side, entry_fill, eff_leverage, mmr_rate)
                        runner_tp = (
                            float(meta_d["tp3_price"])
                            if (self.cfg.dynamic_tp_tiers and meta_d.get("tp3_price") is not None)
                            else float(sig.take_profit)
                        )
                        active_positions.append({
                            "entry_idx": i,
                            "entry_time": ts,
                            "side": sig.side,
                            "contracts": qty,
                            "remaining_qty": qty,
                            "realized_gross": 0.0,
                            "realized_fees": 0.0,
                            "realized_gst": 0.0,
                            "tp1_hit": False,
                            "tp2_hit": False,
                            "sl_is_be": False,
                            "partial_tp1_pct": float(meta_d.get("partial_tp1_pct") or 0.50),
                            "tp1_price": float(meta_d["tp1_price"]) if meta_d.get("tp1_price") is not None else None,
                            "tp2_price": float(meta_d["tp2_price"]) if meta_d.get("tp2_price") is not None else None,
                            "entry_fill": entry_fill,
                            "stop_loss": float(sig.stop_loss),
                            "take_profit": runner_tp,
                            "liquidation_price": liq_px,
                            "risk_unit": risk_unit,
                            "mfe_r": 0.0,
                            "mae_r": 0.0,
                            "session": str(sig.session or sessions[i]),
                            "regime": str(regimes[i]),
                            "reason": sig.reason,
                            "strategy": str(getattr(sig, "strategy", "") or self.cfg.strategy),
                        })

            # 3. Record equity & drawdown at bar i
            if equity > peak_equity:
                peak_equity = equity
            dd_usd = peak_equity - equity
            dd_pct = (dd_usd / peak_equity) * 100.0 if peak_equity > 0 else 0.0
            if dd_usd > max_dd_usd:
                max_dd_usd = dd_usd
            if dd_pct > max_dd_pct:
                max_dd_pct = dd_pct

            eq_r = round(equity, 4)
            eq_vals_arr[i] = eq_r
            if include_equity_curve:
                equity_curve.append({
                    "time": ts,
                    "equity": eq_r,
                    "drawdown_pct": round(dd_pct, 4),
                })

        # Compute aggregate metrics
        total_trades = len(closed_trades)
        wins = [t for t in closed_trades if t.net_pnl > 0]
        losses = [t for t in closed_trades if t.net_pnl <= 0]

        gross_pnl_usd = sum(t.gross_pnl for t in closed_trades)
        total_fees_usd = sum(t.fees for t in closed_trades)
        net_pnl_usd = equity - self.cfg.initial_capital
        net_pnl_pct = (net_pnl_usd / self.cfg.initial_capital) * 100.0 if self.cfg.initial_capital > 0 else 0.0

        gross_win_sum = sum(t.net_pnl for t in wins)
        gross_loss_sum = abs(sum(t.net_pnl for t in losses))
        if gross_loss_sum > 0:
            profit_factor = gross_win_sum / gross_loss_sum
        elif gross_win_sum > 0:
            profit_factor = 99.99
        else:
            profit_factor = 0.0

        win_rate_pct = (len(wins) / total_trades) * 100.0 if total_trades > 0 else 0.0
        expectancy_usd = net_pnl_usd / total_trades if total_trades > 0 else 0.0
        expectancy_r = sum(t.r_multiple for t in closed_trades) / total_trades if total_trades > 0 else 0.0
        avg_win_usd = gross_win_sum / len(wins) if wins else 0.0
        avg_loss_usd = -(gross_loss_sum / len(losses)) if losses else 0.0
        avg_mfe_r = sum(t.mfe_r for t in closed_trades) / total_trades if total_trades > 0 else 0.0
        avg_mae_r = sum(t.mae_r for t in closed_trades) / total_trades if total_trades > 0 else 0.0

        # Annualized Sharpe, Sortino & Calmar Ratios from bar equity curve
        sharpe_ratio = 0.0
        sortino_ratio = 0.0
        bars_per_year = cache["bars_per_year"]
        if n_bars > 2:
            denom_eq = np.where(np.isfinite(eq_vals_arr[:-1]) & (eq_vals_arr[:-1] > 0), eq_vals_arr[:-1], 1.0)
            rets = np.diff(eq_vals_arr) / denom_eq
            rets = rets[np.isfinite(rets)]
            std = float(np.std(rets, ddof=1)) if len(rets) > 1 else 0.0
            if np.isfinite(std) and std > 1e-12 and np.isfinite(bars_per_year) and bars_per_year > 0:
                sr = float((np.mean(rets) / std) * np.sqrt(bars_per_year))
                sharpe_ratio = sr if np.isfinite(sr) else 0.0
            sortino_ratio = compute_sortino_ratio(eq_vals_arr, bars_per_year)

        span_seconds = cache["span_seconds"]
        calmar_ratio = compute_calmar_ratio(net_pnl_pct, max_dd_pct, span_seconds)
        gst_usd = round(total_fees_usd * gst_rate, 4)
        total_fees_with_gst = round(total_fees_usd + gst_usd, 4)
        net_pnl_after_gst = round(net_pnl_usd, 4) if deduct_gst else round(net_pnl_usd - gst_usd, 4)

        metrics = {
            "initial_capital": round(self.cfg.initial_capital, 2),
            "final_equity": round(equity, 4),
            "net_pnl_usd": round(net_pnl_usd, 4),
            "net_pnl_pct": round(net_pnl_pct, 2),
            "gross_pnl_usd": round(gross_pnl_usd, 4),
            "total_fees_usd": round(total_fees_usd, 4),
            "gst_usd": gst_usd,
            "total_fees_with_gst_usd": total_fees_with_gst,
            "net_pnl_after_gst_usd": net_pnl_after_gst,
            "total_trades": total_trades,
            "winning_trades": len(wins),
            "losing_trades": len(losses),
            "win_rate_pct": round(win_rate_pct, 2),
            "profit_factor": round(profit_factor, 3),
            "expectancy_usd": round(expectancy_usd, 2),
            "expectancy_r": round(expectancy_r, 3),
            "max_drawdown_pct": round(max_dd_pct, 2),
            "max_drawdown_usd": round(max_dd_usd, 2),
            "sharpe_ratio": round(sharpe_ratio, 3),
            "sortino_ratio": round(sortino_ratio, 3),
            "calmar_ratio": round(calmar_ratio, 3),
            "avg_win_usd": round(avg_win_usd, 2),
            "avg_loss_usd": round(avg_loss_usd, 2),
            "avg_mfe_r": round(avg_mfe_r, 3),
            "avg_mae_r": round(avg_mae_r, 3),
            "closed_bars_count": n_bars,
            "consensus_filter": bool(self.cfg.consensus_filter),
            "consensus_evaluated": consensus_evaluated,
            "consensus_approved": consensus_approved,
            "consensus_vetoed": consensus_vetoed,
        }
        metrics["interpretations"] = build_metric_interpretations(metrics)
        metrics["survival_gate"] = evaluate_strategy_survival_gate(
            profit_factor=profit_factor,
            net_pnl_usd=net_pnl_usd,
            total_trades=total_trades,
        )

        if self.cfg.record_memory and in_run_lessons:
            try:
                for lesson in list(in_run_lessons)[-10:]:
                    record_decision_memory_sync(
                        symbol=lesson["symbol"],
                        strategy=lesson["strategy"],
                        session=lesson["session"],
                        regime=lesson["regime"],
                        outcome=lesson["outcome"],
                        r_multiple=lesson["r_multiple"],
                        lesson_text=lesson["lesson_text"],
                        side=lesson.get("side", ""),
                        net_pnl=lesson.get("net_pnl", 0.0),
                        source="backtest",
                        ts=lesson["ts"],
                        db_path=mem_db,
                    )
            except Exception as exc:
                logger.debug("Backtest decision memory persistence skipped: %s", exc)

        session_breakdown = self._build_group_breakdown(
            closed_trades, ["ASIA", "LONDON", "NY_OVERLAP", "OFF_PEAK"], "session"
        )
        regime_breakdown = self._build_group_breakdown(
            closed_trades, ["Uptrend", "Downtrend", "Sideways"], "regime"
        )

        return BacktestResult(
            config=sanitize_for_json(self.cfg.to_dict()),
            metrics=sanitize_for_json(metrics),
            session_breakdown=sanitize_for_json(session_breakdown),
            regime_breakdown=sanitize_for_json(regime_breakdown),
            equity_curve=sanitize_for_json(equity_curve),
            trades=sanitize_for_json([t.to_dict() for t in closed_trades]),
        )
