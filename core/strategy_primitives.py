"""
Quant Hydra — core/strategies/base.py
=======================================
Unified BaseStrategy interface, TradeSignal model, and Composite Alpha
Confidence Scoring (`0-100`) shared across all strategies.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class TradeSignal:
    timestamp: int
    datetime: str
    side: Literal["LONG", "SHORT"]
    entry_price: float
    stop_loss: float
    take_profit: float
    contracts: int
    risk_reward: float
    session: str
    reason: str
    strategy: str = "trend_liquidity_sweep"
    alpha_score: int = 50
    human_summary: str = ""
    metadata: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SignalCandidate:
    strategy_id: str
    symbol: str
    side: Literal["LONG", "SHORT"]
    entry: float
    stop_loss: float
    take_profit: float
    rr_ratio: float
    raw_confidence: float
    reason: str
    timestamp: int = 0
    datetime: str = ""
    session: str = "OFF_PEAK"
    contracts: int = 1
    human_summary: str = ""
    metadata: Optional[Dict[str, Any]] = None

    def to_trade_signal(self) -> TradeSignal:
        return TradeSignal(
            timestamp=self.timestamp,
            datetime=self.datetime,
            side=self.side,
            entry_price=round(float(self.entry), 4),
            stop_loss=round(float(self.stop_loss), 4),
            take_profit=round(float(self.take_profit), 4),
            contracts=max(1, int(self.contracts)),
            risk_reward=round(float(self.rr_ratio), 2),
            session=self.session,
            reason=self.reason,
            strategy=self.strategy_id,
            alpha_score=int(np.clip(round(self.raw_confidence), 0, 100)),
            human_summary=self.human_summary or self.reason,
            metadata=self.metadata,
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def infer_resolution_from_df(df_feat: Optional[pd.DataFrame], default: str = "15m") -> str:
    """Resolve candle timeframe label from DataFrame attrs or median timestamp spacing."""
    if df_feat is None or getattr(df_feat, "empty", True):
        return default
    attr_res = getattr(df_feat, "attrs", {}).get("resolution") if hasattr(df_feat, "attrs") else None
    if isinstance(attr_res, str) and attr_res.strip():
        return attr_res.strip().lower()
    try:
        idx = pd.Index(df_feat.index).to_numpy(dtype=np.int64)
        if len(idx) > 1:
            diffs = np.diff(idx if np.all(idx[:-1] <= idx[1:]) else np.sort(idx))
            pos = diffs[diffs > 0]
            if len(pos) > 0:
                sec = int(np.median(pos))
                if sec <= 90:
                    return "1m"
                if sec <= 210:
                    return "3m"
                if sec <= 450:
                    return "5m"
                if sec <= 1200:
                    return "15m"
                if sec <= 2400:
                    return "30m"
                if sec <= 7200:
                    return "1h"
                if sec <= 28800:
                    return "4h"
                return "1d"
    except Exception:
        pass
    return default


def timeframe_tp_profile(resolution: str = "15m") -> Dict[str, Any]:
    """Return timeframe-specific ATR primary TP caps and 3-tranche R:R bounds."""
    res = str(resolution or "15m").strip().lower()
    if res in ("1m", "3m", "5m"):
        return {
            "resolution": res,
            "is_htf": False,
            "max_primary_atr": 2.5,
            "primary_min_r": 1.8,
            "primary_max_r": 2.5,
            "tp3_cap_r": 6.0,
            "max_risk_atr": 1.38,
            "fallback_risk_atr": 1.15,
        }
    if res in ("15m", "30m"):
        return {
            "resolution": res,
            "is_htf": False,
            "max_primary_atr": 4.0,
            "primary_min_r": 2.0,
            "primary_max_r": 3.5,
            "tp3_cap_r": 6.0,
            "max_risk_atr": 2.2,
            "fallback_risk_atr": 1.5,
        }
    return {
        "resolution": res,
        "is_htf": True,
        "max_primary_atr": 6.0,
        "primary_min_r": 2.5,
        "primary_max_r": 6.0,
        "tp3_cap_r": 10.0,
        "max_risk_atr": 2.5,
        "fallback_risk_atr": 1.5,
    }


def compute_sl_tp(
    entry: float,
    side: Literal["LONG", "SHORT"],
    atr: float,
    structural_stop: Optional[float] = None,
    atr_sl_mult: float = 1.5,
    rr_target: float = 2.5,
    target_price: Optional[float] = None,
    resolution: str = "15m",
) -> Optional[Tuple[float, float, float]]:
    """
    Compute causal Stop Loss, Take Profit, and realized R:R bounded by timeframe ATR caps.
    Returns None if geometry is invalid.
    """
    if not (np.isfinite(entry) and entry > 0 and np.isfinite(atr) and atr > 0):
        return None
    prof = timeframe_tp_profile(resolution)
    max_tp_dist = prof["max_primary_atr"] * atr
    min_risk = 0.45 * atr
    max_risk = min(prof["max_risk_atr"] * atr, max(2.2 * atr, atr_sl_mult * 1.6 * atr))
    if prof["resolution"] in ("1m", "3m", "5m"):
        max_risk = min(1.38 * atr, max(min_risk, float(atr_sl_mult) * atr))
        default_risk = float(np.clip(min(float(atr_sl_mult) * atr, prof["fallback_risk_atr"] * atr), min_risk, max_risk))
    else:
        default_risk = float(np.clip(float(atr_sl_mult) * atr, min_risk, max_risk))

    if side == "LONG":
        raw_risk = (entry - structural_stop) if (structural_stop is not None and np.isfinite(structural_stop) and structural_stop < entry) else default_risk
        risk = float(np.clip(raw_risk, min_risk, max_risk))
        sl = entry - risk
        capped_rr = min(float(rr_target), max_tp_dist / max(risk, 1e-9))
        min_tp = entry + max(prof["primary_min_r"] if max_tp_dist >= prof["primary_min_r"] * risk else 0.8, min(capped_rr, prof["primary_max_r"])) * risk
        cand_tp = float(target_price) if (target_price is not None and np.isfinite(target_price) and target_price > min_tp) else min_tp
        tp = min(cand_tp, entry + max_tp_dist)
        realized_rr = (tp - entry) / max(risk, 1e-9)
    else:
        raw_risk = (structural_stop - entry) if (structural_stop is not None and np.isfinite(structural_stop) and structural_stop > entry) else default_risk
        risk = float(np.clip(raw_risk, min_risk, max_risk))
        sl = entry + risk
        capped_rr = min(float(rr_target), max_tp_dist / max(risk, 1e-9))
        min_tp = entry - max(prof["primary_min_r"] if max_tp_dist >= prof["primary_min_r"] * risk else 0.8, min(capped_rr, prof["primary_max_r"])) * risk
        cand_tp = float(target_price) if (target_price is not None and np.isfinite(target_price) and target_price < min_tp and target_price > 0) else min_tp
        tp = max(entry * 0.01, cand_tp, entry - max_tp_dist)
        realized_rr = (entry - tp) / max(risk, 1e-9)

    if sl <= 0 or tp <= 0 or realized_rr <= 0.1:
        return None
    return round(sl, 4), round(tp, 4), round(realized_rr, 2)


def compute_dynamic_sl_tp_tiers(
    *,
    entry: float,
    side: Literal["LONG", "SHORT"],
    atr: float,
    structural_stop: Optional[float] = None,
    atr_sl_mult: float = 1.5,
    internal_pools: Sequence[float] = (),
    session_pools: Sequence[float] = (),
    external_pools: Sequence[float] = (),
    adx_14: float = 20.0,
    htf_aligned: bool = False,
    resolution: str = "15m",
) -> Optional[Dict[str, Any]]:
    """
    Structure-Driven Stop-Loss + 3-Tranche Take-Profit Ladder bounded by timeframe ATR:
      - Primary TP ATR Caps:
        * 1m/3m/5m <= 2.5*ATR(14) (1:1.8-1:2.5R)
        * 15m/30m  <= 4.0*ATR(14) (1:2.0-1:3.5R)
        * 1h/4h/1d <= 6.0*ATR(14) (1:2.5-1:6.0R)
      - Tranches:
        * TP1 (50% size, move SL to Entry + 0.1R BE): 1:2.0R (capped by timeframe ATR)
        * TP2 (30% size, trail behind swing): nearest realistic liquidity in 1:3.0-1:4.0R
        * TP3 (20% trailing runner): capped at 1:6.0R intraday / 1:10.0R HTF
    """
    if not (np.isfinite(entry) and entry > 0 and np.isfinite(atr) and atr > 0):
        return None

    prof = timeframe_tp_profile(resolution)
    max_primary_dist = prof["max_primary_atr"] * atr
    tp3_cap_r = float(prof["tp3_cap_r"])
    is_htf = bool(prof["is_htf"])
    is_scalp = prof["resolution"] in ("1m", "3m", "5m")

    min_risk = 0.45 * atr
    if is_scalp:
        max_risk = min(prof["max_risk_atr"] * atr, max(min_risk, float(atr_sl_mult) * atr))
        fallback_risk = float(np.clip(min(float(atr_sl_mult) * atr, prof["fallback_risk_atr"] * atr), min_risk, max_risk))
    else:
        max_risk = max(min_risk * 1.5, min(prof["max_risk_atr"] * atr, max(2.0 * atr, float(atr_sl_mult) * 1.6 * atr)))
        fallback_risk = float(np.clip(float(atr_sl_mult) * atr, min_risk, max_risk))

    strong_trend = (float(adx_14) >= 24.0) or bool(htf_aligned)

    if side == "LONG":
        if structural_stop is not None and np.isfinite(structural_stop) and structural_stop < entry:
            raw_risk = entry - (float(structural_stop) - 0.15 * atr)
        else:
            raw_risk = fallback_risk
        risk = float(np.clip(raw_risk, min_risk, max_risk))
        sl = max(entry * 0.01, entry - risk)
        risk = entry - sl
        if risk <= 1e-9:
            return None

        def _valid_pools(pools: Sequence[float], lo_r: float, hi_r: float) -> List[float]:
            out = []
            for p in pools:
                try:
                    fp = float(p)
                except Exception:
                    continue
                if np.isfinite(fp) and entry + lo_r * risk <= fp <= entry + hi_r * risk:
                    out.append(fp)
            return sorted(out)

        # TP1: 50% size at 1:2.0R (strictly bounded by timeframe primary ATR cap)
        tp1_dist = min(2.0 * risk, max_primary_dist)
        tp1_dist = max(tp1_dist, min(max_primary_dist, 1.8 * risk))
        tp1 = entry + tp1_dist

        # TP2: 30% size at nearest realistic opposing liquidity in 1:3.0-1:4.0R
        p2_list = _valid_pools(list(internal_pools) + list(session_pools), 3.0, 4.0)
        tp2_cand = next((p for p in p2_list if p >= tp1 + 0.5 * risk), None)
        tp2 = tp2_cand if tp2_cand is not None else max(tp1 + 0.75 * risk, entry + 3.5 * risk)
        tp2 = min(tp2, entry + 4.0 * risk)

        # TP3: 20% trailing runner capped at 1:6.0R intraday / 1:10.0R HTF
        tp3_floor_r = 6.5 if (is_htf and strong_trend) else (5.0 if is_htf else 4.5)
        p3_list = _valid_pools(list(external_pools) + list(session_pools), tp3_floor_r, tp3_cap_r)
        tp3_default_r = min(tp3_cap_r, (9.0 if strong_trend else 7.0) if is_htf else (6.0 if strong_trend else 5.0))
        tp3 = p3_list[-1] if p3_list else max(tp2 + 0.75 * risk, entry + tp3_default_r * risk)
        tp3 = min(max(tp3, tp2 + 0.25 * risk), entry + tp3_cap_r * risk)

        # Headline primary TP strictly obeys timeframe ATR cap
        if is_htf:
            primary_tp = min(max(tp1, entry + 2.5 * risk, tp2), entry + max_primary_dist)
        else:
            primary_tp = tp1
    else:
        if structural_stop is not None and np.isfinite(structural_stop) and structural_stop > entry:
            raw_risk = (float(structural_stop) + 0.15 * atr) - entry
        else:
            raw_risk = fallback_risk
        risk = float(np.clip(raw_risk, min_risk, max_risk))
        sl = entry + risk
        if risk <= 1e-9:
            return None

        def _valid_pools_short(pools: Sequence[float], lo_r: float, hi_r: float) -> List[float]:
            out = []
            for p in pools:
                try:
                    fp = float(p)
                except Exception:
                    continue
                if np.isfinite(fp) and fp > 0 and entry - hi_r * risk <= fp <= entry - lo_r * risk:
                    out.append(fp)
            return sorted(out, reverse=True)

        tp1_dist = min(2.0 * risk, max_primary_dist)
        tp1_dist = max(tp1_dist, min(max_primary_dist, 1.8 * risk))
        tp1 = max(entry * 0.01, entry - tp1_dist)

        p2_list = _valid_pools_short(list(internal_pools) + list(session_pools), 3.0, 4.0)
        tp2_cand = next((p for p in p2_list if p <= tp1 - 0.5 * risk), None)
        tp2 = tp2_cand if tp2_cand is not None else min(tp1 - 0.75 * risk, entry - 3.5 * risk)
        tp2 = max(entry * 0.01, tp2, entry - 4.0 * risk)

        tp3_floor_r = 6.5 if (is_htf and strong_trend) else (5.0 if is_htf else 4.5)
        p3_list = _valid_pools_short(list(external_pools) + list(session_pools), tp3_floor_r, tp3_cap_r)
        tp3_default_r = min(tp3_cap_r, (9.0 if strong_trend else 7.0) if is_htf else (6.0 if strong_trend else 5.0))
        tp3 = p3_list[-1] if p3_list else min(tp2 - 0.75 * risk, entry - tp3_default_r * risk)
        tp3 = max(entry * 0.01, min(tp3, tp2 - 0.25 * risk), entry - tp3_cap_r * risk)

        if is_htf:
            primary_tp = max(entry * 0.01, min(tp1, entry - 2.5 * risk, tp2), entry - max_primary_dist)
        else:
            primary_tp = tp1

    tp1_rr = round(abs(tp1 - entry) / max(risk, 1e-9), 2)
    tp2_rr = round(abs(tp2 - entry) / max(risk, 1e-9), 2)
    tp3_rr = round(abs(tp3 - entry) / max(risk, 1e-9), 2)
    primary_rr = round(abs(primary_tp - entry) / max(risk, 1e-9), 2)
    return {
        "stop_loss": round(sl, 4),
        "risk_unit": round(risk, 4),
        "tp1_price": round(tp1, 4),
        "tp1_rr": tp1_rr,
        "tp1_pct": 50,
        "tp2_price": round(tp2, 4),
        "tp2_rr": tp2_rr,
        "tp2_pct": 30,
        "tp3_price": round(tp3, 4),
        "tp3_rr": tp3_rr,
        "tp3_pct": 20,
        "take_profit": round(primary_tp, 4),
        "realized_rr": primary_rr,
        "tp_cap_atr": prof["max_primary_atr"],
        "resolution": prof["resolution"],
        "trailing_rule": (
            f"Close 50% & BE (+0.1R) at TP1 ({tp1_rr:.1f}R); "
            f"close 30% & trail 15m swing at TP2 ({tp2_rr:.1f}R); "
            f"20% runner capped at 1:{tp3_cap_r:.0f}R"
        ),
    }


def build_candidate(
    *,
    strategy_id: str,
    symbol: str,
    timestamp: int,
    side: Literal["LONG", "SHORT"],
    entry: float,
    sl: float,
    tp: float,
    rr_ratio: float,
    alpha_cache: "AlphaColumnCache",
    bar_idx: int,
    reason: str,
    confidence_bonus: float = 0.0,
    metadata: Optional[Dict[str, Any]] = None,
) -> SignalCandidate:
    """Create a scored SignalCandidate using shared AlphaColumnCache."""
    alpha_score, human_summary = alpha_cache.score(bar_idx, side, reason)
    raw_conf = float(np.clip(alpha_score + confidence_bonus, 0.0, 100.0))
    ts = int(timestamp)
    dt_str = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sess = str(alpha_cache.sess[bar_idx])
    return SignalCandidate(
        strategy_id=strategy_id,
        symbol=symbol,
        side=side,
        entry=round(float(entry), 4),
        stop_loss=round(float(sl), 4),
        take_profit=round(float(tp), 4),
        rr_ratio=round(float(rr_ratio), 2),
        raw_confidence=round(raw_conf, 2),
        reason=reason,
        timestamp=ts,
        datetime=dt_str,
        session=sess,
        contracts=1,
        human_summary=human_summary,
        metadata=metadata,
    )


def _score_alpha_scalars(
    adx: float,
    vol_z: float,
    mtf: bool,
    vol_reg: str,
    sess: str,
    bull_sweep: bool,
    bear_sweep: bool,
    bull_fvg: bool,
    bear_fvg: bool,
    side: Literal["LONG", "SHORT"],
    base_reason: str,
) -> Tuple[int, str]:
    """Shared scalar alpha score calculation and plain-English explanation."""
    score = 35.0
    score += min(25.0, max(0.0, (adx - 14.0) * 1.1))
    if mtf:
        score += 15.0
    if vol_z > 0:
        score += min(15.0, vol_z * 6.0)
    if side == "LONG" and (bull_sweep or bull_fvg):
        score += 10.0
    elif side == "SHORT" and (bear_sweep or bear_fvg):
        score += 10.0
    if sess in ("LONDON", "NY_OVERLAP") and vol_reg in ("Normal", "Expansion"):
        score += 5.0

    final_score = int(np.clip(round(score), 0, 100))

    trend_txt = (
        "Strong uptrend"
        if side == "LONG" and adx >= 25
        else "Strong downtrend"
        if side == "SHORT" and adx >= 25
        else "Uptrend"
        if side == "LONG"
        else "Downtrend"
    )
    parts = [f"Score {final_score}/100 — {trend_txt} (ADX {adx:.0f})"]
    if vol_z >= 0.8:
        parts.append(f"{max(1.0, 1.0 + vol_z * 0.5):.1f}x volume surge")
    if mtf:
        parts.append("1H MTF aligned")
    parts.append(base_reason)
    parts.append(f"{vol_reg} vol · {sess}")
    return final_score, ", ".join(parts)


class AlphaColumnCache:
    """Pre-extracted numpy arrays for fast O(1) per-bar alpha scoring in loops."""

    def __init__(self, df_feat: pd.DataFrame) -> None:
        n = len(df_feat)
        self.adx = (
            df_feat["adx_14"].to_numpy(dtype=float)
            if "adx_14" in df_feat.columns
            else np.full(n, 18.0)
        )
        self.vol_z = (
            df_feat["volume_zscore_20"].to_numpy(dtype=float)
            if "volume_zscore_20" in df_feat.columns
            else np.zeros(n)
        )
        self.mtf = (
            df_feat["mtf_trend_aligned"].to_numpy(dtype=bool)
            if "mtf_trend_aligned" in df_feat.columns
            else np.zeros(n, dtype=bool)
        )
        self.vol_reg = (
            df_feat["volatility_regime"].astype(str).to_numpy()
            if "volatility_regime" in df_feat.columns
            else np.full(n, "Normal", dtype=object)
        )
        self.sess = (
            df_feat["session"].astype(str).to_numpy()
            if "session" in df_feat.columns
            else np.full(n, "OFF_PEAK", dtype=object)
        )
        self.bull_sweep = (
            df_feat["bull_sweep"].to_numpy(dtype=bool)
            if "bull_sweep" in df_feat.columns
            else np.zeros(n, dtype=bool)
        )
        self.bear_sweep = (
            df_feat["bear_sweep"].to_numpy(dtype=bool)
            if "bear_sweep" in df_feat.columns
            else np.zeros(n, dtype=bool)
        )
        self.bull_fvg = (
            df_feat["bull_fvg"].to_numpy(dtype=bool)
            if "bull_fvg" in df_feat.columns
            else np.zeros(n, dtype=bool)
        )
        self.bear_fvg = (
            df_feat["bear_fvg"].to_numpy(dtype=bool)
            if "bear_fvg" in df_feat.columns
            else np.zeros(n, dtype=bool)
        )

    def score(
        self, idx: int, side: Literal["LONG", "SHORT"], base_reason: str
    ) -> Tuple[int, str]:
        adx_val = float(self.adx[idx])
        adx = adx_val if np.isfinite(adx_val) else 18.0
        vz_val = float(self.vol_z[idx])
        vol_z = vz_val if np.isfinite(vz_val) else 0.0
        return _score_alpha_scalars(
            adx=adx,
            vol_z=vol_z,
            mtf=bool(self.mtf[idx]),
            vol_reg=str(self.vol_reg[idx]),
            sess=str(self.sess[idx]),
            bull_sweep=bool(self.bull_sweep[idx]),
            bear_sweep=bool(self.bear_sweep[idx]),
            bull_fvg=bool(self.bull_fvg[idx]),
            bear_fvg=bool(self.bear_fvg[idx]),
            side=side,
            base_reason=base_reason,
        )


def compute_alpha_profile(
    df_feat: pd.DataFrame,
    idx: int,
    side: Literal["LONG", "SHORT"],
    base_reason: str,
) -> Tuple[int, str]:
    """
    Compute causal Composite Alpha Confidence Score (0-100) and plain-English
    explanation for a signal at bar index `idx`.
    """
    row = df_feat.iloc[idx]
    adx = float(row["adx_14"]) if "adx_14" in row and pd.notna(row["adx_14"]) else 18.0
    vol_z = float(row["volume_zscore_20"]) if "volume_zscore_20" in row and pd.notna(row["volume_zscore_20"]) else 0.0
    mtf = bool(row["mtf_trend_aligned"]) if "mtf_trend_aligned" in row else False
    vol_reg = str(row["volatility_regime"]) if "volatility_regime" in row else "Normal"
    sess = str(row["session"]) if "session" in row else "OFF_PEAK"
    bull_sweep = bool(row["bull_sweep"]) if "bull_sweep" in row else False
    bear_sweep = bool(row["bear_sweep"]) if "bear_sweep" in row else False
    bull_fvg = bool(row["bull_fvg"]) if "bull_fvg" in row else False
    bear_fvg = bool(row["bear_fvg"]) if "bear_fvg" in row else False

    return _score_alpha_scalars(
        adx=adx,
        vol_z=vol_z,
        mtf=mtf,
        vol_reg=vol_reg,
        sess=sess,
        bull_sweep=bull_sweep,
        bear_sweep=bear_sweep,
        bull_fvg=bull_fvg,
        bear_fvg=bear_fvg,
        side=side,
        base_reason=base_reason,
    )


def apply_research_filters(
    signals: List[TradeSignal],
    df_feat: pd.DataFrame,
    *,
    use_ema200_filter: bool = True,
    use_zscore_filter: bool = True,
    zscore_max: float = 2.8,
    use_ibs_filter: bool = True,
    ibs_long_max: float = 0.85,
    ibs_short_min: float = 0.15,
    use_log_vol_filter: bool = True,
    min_log_vol: float = 0.0,
) -> List[TradeSignal]:
    """
    Task 2 Regime, Exhaustion & Volume Filters on TradeSignals:
      • EMA-200 macro gate: LONG > ema_200, SHORT < ema_200
      • Z-Score (20) normalized deviation filter: avoids chasing extreme |z| > zscore_max
      • Internal Bar Strength (IBS): blocks LONG when IBS > 0.85, SHORT when IBS < 0.15
      • Log-volume expansion check: ln(Vol_t / Vol_MA20) > min_log_vol
    """
    if not signals or df_feat.empty:
        return list(signals)

    ts_map = {int(t): idx for idx, t in enumerate(df_feat.index.to_numpy(dtype=np.int64))}
    closes = df_feat["close"].to_numpy(dtype=float)
    highs = df_feat["high"].to_numpy(dtype=float)
    lows = df_feat["low"].to_numpy(dtype=float)
    ema200 = df_feat["ema_200"].to_numpy(dtype=float) if "ema_200" in df_feat.columns else np.full(len(df_feat), np.nan)
    zscores = df_feat["zscore_20"].to_numpy(dtype=float) if "zscore_20" in df_feat.columns else np.zeros(len(df_feat))
    ibs_arr = df_feat["ibs"].to_numpy(dtype=float) if "ibs" in df_feat.columns else None
    log_vols = df_feat["log_vol_ratio"].to_numpy(dtype=float) if "log_vol_ratio" in df_feat.columns else None

    kept: List[TradeSignal] = []
    for sig in signals:
        idx = ts_map.get(int(sig.timestamp))
        if idx is None:
            continue

        px = float(closes[idx])
        if use_ibs_filter:
            if ibs_arr is not None:
                ibs_v = float(ibs_arr[idx])
            else:
                rng = float(highs[idx] - lows[idx])
                ibs_v = (px - float(lows[idx])) / rng if rng > 1e-12 else 0.5
            if np.isfinite(ibs_v):
                if sig.side == "LONG" and ibs_v > ibs_long_max:
                    continue
                if sig.side == "SHORT" and ibs_v < ibs_short_min:
                    continue

        if use_ema200_filter:
            e200 = float(ema200[idx])
            if np.isfinite(e200) and e200 > 0:
                if sig.side == "LONG" and px <= e200:
                    continue
                if sig.side == "SHORT" and px >= e200:
                    continue

        if use_zscore_filter:
            zv = float(zscores[idx])
            if np.isfinite(zv):
                if sig.side == "LONG" and zv > zscore_max:
                    continue
                if sig.side == "SHORT" and zv < -zscore_max:
                    continue

        if use_log_vol_filter and log_vols is not None:
            lv = float(log_vols[idx])
            if np.isfinite(lv) and lv <= min_log_vol:
                continue

        kept.append(sig)
    return kept


class BaseStrategy(ABC):
    """Abstract base class for all Quant Hydra alpha strategies."""

    name: str = "base_strategy"
    display_name: str = "Base Strategy"

    @abstractmethod
    def generate_signals(
        self, df_feat: pd.DataFrame, context: Optional[Any] = None
    ) -> List[TradeSignal]:
        """Generate causal trading signals from a feature-enriched DataFrame."""

    def prepare_context(self, df_feat: pd.DataFrame) -> Any:
        """Optional precomputed structural context reusable across parameter variants."""
        return None

    def detect_candidates(
        self, df_feat: pd.DataFrame, symbol: str = "ETHUSD"
    ) -> List[SignalCandidate]:
        """Return typed SignalCandidate objects for the given feature DataFrame."""
        signals = self.generate_signals(df_feat)
        return [
            SignalCandidate(
                strategy_id=s.strategy or self.name,
                symbol=symbol,
                side=s.side,
                entry=float(s.entry_price),
                stop_loss=float(s.stop_loss),
                take_profit=float(s.take_profit),
                rr_ratio=float(s.risk_reward),
                raw_confidence=float(s.alpha_score),
                reason=s.reason,
                timestamp=int(s.timestamp),
                datetime=s.datetime,
                session=s.session,
                contracts=int(s.contracts),
                human_summary=s.human_summary,
            )
            for s in signals
        ]

    def get_chart_overlays(self, df_feat: pd.DataFrame) -> Dict[str, Any]:
        return {"lines": [], "zones": [], "markers": []}

    @staticmethod
    def summarize(signals: List[TradeSignal]) -> Dict[str, Any]:
        long_count = sum(1 for s in signals if s.side == "LONG")
        short_count = sum(1 for s in signals if s.side == "SHORT")

        by_session: Dict[str, int] = {
            "ASIA": 0,
            "LONDON": 0,
            "NY_OVERLAP": 0,
            "OFF_PEAK": 0,
        }
        by_strategy: Dict[str, int] = {}
        for s in signals:
            by_session[s.session] = by_session.get(s.session, 0) + 1
            by_strategy[s.strategy] = by_strategy.get(s.strategy, 0) + 1

        avg_alpha = round(sum(s.alpha_score for s in signals) / len(signals), 1) if signals else 0.0

        return {
            "total_signals": len(signals),
            "long_count": long_count,
            "short_count": short_count,
            "avg_alpha_score": avg_alpha,
            "by_session": by_session,
            "by_strategy": by_strategy,
        }
