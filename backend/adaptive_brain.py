"""
Quant Hydra — backend/adaptive_brain.py
=========================================
Adaptive Human-Like Concept Scoring Engine (`0–100%`).

Replaces rigid tick-exact geometry rejections with:
  1. **ATR-Elastic Zone Matching** (`0.25 * ATR(14)` fuzzy proximity band scaled dynamically by
     realized volatility `ATR(14) / Close`).
  2. **5-Pillar Concept Alignment Score (0–100%)**:
       - HTF Structure            (25%)
       - Location / Prem-Discount (25%)
       - Liquidity Sweep          (20%)
       - Market Shift / Displ.    (20%)
       - Volume / Regime          (10%)
  3. **Adaptive Execution Gate (`>= 72%`)**: allows strong human-like setups to execute even
     when price misses textbook bounds by a volatility-scaled margin.

Strictly causal (`[0..i]`), vectorized where applicable, and NaN-free.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd


def compute_dynamic_atr_tolerance(
    close: float,
    atr: float,
    base_atr_mult: float = 0.25,
) -> float:
    """
    Compute absolute price tolerance anchored at `base_atr_mult * ATR(14)` and
    modulated smoothly by normalized volatility `ATR(14) / Close`.
    """
    if not (math.isfinite(close) and close > 0.0):
        return 0.0
    atr_safe = float(atr) if (math.isfinite(atr) and atr > 0.0) else close * 0.004
    vol_pct = atr_safe / close
    # Scale multiplier subtly between [0.85x, 1.35x] around typical 0.6% bar volatility
    vol_scale = float(np.clip(0.85 + (vol_pct / 0.012) * 0.35, 0.85, 1.35))
    return float(max(atr_safe * float(base_atr_mult) * vol_scale, close * 1e-5))


def atr_elastic_proximity(
    price: float,
    zone_low: Optional[float],
    zone_high: Optional[float],
    atr: float,
    elastic_atr_mult: float = 0.25,
) -> Dict[str, Any]:
    """
    Fuzzy ATR-Elastic zone proximity scorer (`0.0` far away -> `1.0` inside POI).
    Inside `[zone_low, zone_high]` scores `1.0`; within `0.25 * ATR(14)` (dynamically
    scaled by `ATR/Close`) scores `>= 0.55` and passes `near_or_inside = True`.
    """
    if not (math.isfinite(price) and price > 0.0):
        return {"score": 0.0, "inside": False, "near_or_inside": False, "distance": 0.0, "tolerance": 0.0}

    lo = float(zone_low) if (zone_low is not None and math.isfinite(zone_low)) else np.nan
    hi = float(zone_high) if (zone_high is not None and math.isfinite(zone_high)) else np.nan
    if not math.isfinite(lo) and not math.isfinite(hi):
        return {"score": 0.0, "inside": False, "near_or_inside": False, "distance": 0.0, "tolerance": 0.0}
    if not math.isfinite(lo):
        lo = hi
    if not math.isfinite(hi):
        hi = lo
    if lo > hi:
        lo, hi = hi, lo

    tol = compute_dynamic_atr_tolerance(price, atr, base_atr_mult=elastic_atr_mult)
    if lo <= price <= hi:
        return {"score": 1.0, "inside": True, "near_or_inside": True, "distance": 0.0, "tolerance": round(tol, 6)}

    dist = (lo - price) if price < lo else (price - hi)
    if dist <= tol:
        score = 1.0 - 0.42 * (dist / max(tol, 1e-9))
        return {
            "score": round(float(np.clip(score, 0.55, 0.999)), 4),
            "inside": False,
            "near_or_inside": True,
            "distance": round(float(dist), 6),
            "tolerance": round(tol, 6),
        }

    score = 0.55 * math.exp(-((dist - tol) / max(tol * 1.5, 1e-9)))
    return {
        "score": round(float(np.clip(score, 0.0, 0.55)), 4),
        "inside": False,
        "near_or_inside": False,
        "distance": round(float(dist), 6),
        "tolerance": round(tol, 6),
    }


def score_5pillar_concept_alignment(
    *,
    side: str,
    close: float,
    atr: float,
    h1_bias: str = "NEUTRAL",
    h4_bias: str = "NEUTRAL",
    daily_bias: str = "NEUTRAL",
    m15_bias: str = "NEUTRAL",
    equilibrium: Optional[float] = None,
    poi_low: Optional[float] = None,
    poi_high: Optional[float] = None,
    has_sweep: bool = False,
    elastic_sweep: bool = False,
    has_market_shift: bool = False,
    has_displacement: bool = False,
    has_fvg: bool = False,
    vol_ratio: float = 1.0,
    adx_14: float = 20.0,
    threshold_pct: float = 72.0,
) -> Dict[str, Any]:
    """
    Evaluate the 5-Pillar Adaptive Concept Alignment Score (`0–100%`):
      1. HTF Structure            (25%)
      2. Location / Prem-Discount (25%)
      3. Liquidity Sweep          (20%)
      4. Market Shift / Displ.    (20%)
      5. Volume / Regime          (10%)
    """
    side_u = "LONG" if str(side).upper() == "LONG" else "SHORT"
    want_htf = "BULLISH" if side_u == "LONG" else "BEARISH"
    opp_htf = "BEARISH" if side_u == "LONG" else "BULLISH"

    # Pillar 1: HTF Structure (0..25)
    h1 = str(h1_bias or "NEUTRAL").upper()
    h4 = str(h4_bias or "NEUTRAL").upper()
    d1 = str(daily_bias or "NEUTRAL").upper()
    m15 = str(m15_bias or "NEUTRAL").upper()
    htf_pts = 0.0
    htf_pts += 11.0 if h1 == want_htf else (5.0 if h1 == "NEUTRAL" else 0.0)
    htf_pts += 7.0 if h4 == want_htf else (3.5 if h4 == "NEUTRAL" else 0.0)
    htf_pts += 4.0 if d1 == want_htf else (2.0 if d1 == "NEUTRAL" else 0.0)
    htf_pts += 3.0 if m15 == want_htf else (1.5 if m15 == "NEUTRAL" else 0.0)
    if h1 == opp_htf and h4 == opp_htf:
        htf_pts = min(htf_pts, 4.0)
    htf_score = float(np.clip(htf_pts, 0.0, 25.0))

    # Pillar 2: Location / Premium-Discount + Elastic POI Proximity (0..25)
    tol = compute_dynamic_atr_tolerance(close, atr, base_atr_mult=0.25)
    pd_pts = 8.0
    if equilibrium is not None and math.isfinite(equilibrium) and equilibrium > 0.0:
        eq = float(equilibrium)
        if side_u == "LONG":
            if close <= eq:
                pd_pts = 15.0
            elif (close - eq) <= tol:
                pd_pts = 11.5  # ATR-elastic equilibrium grace
            elif (close - eq) <= 2.0 * tol:
                pd_pts = 6.0
            else:
                pd_pts = 2.0
        else:
            if close >= eq:
                pd_pts = 15.0
            elif (eq - close) <= tol:
                pd_pts = 11.5
            elif (eq - close) <= 2.0 * tol:
                pd_pts = 6.0
            else:
                pd_pts = 2.0

    poi_res = atr_elastic_proximity(close, poi_low, poi_high, atr, elastic_atr_mult=0.25)
    poi_pts = 10.0 * float(poi_res["score"])
    location_score = float(np.clip(pd_pts + poi_pts, 0.0, 25.0))

    # Pillar 3: Liquidity Sweep (0..20)
    if has_sweep:
        sweep_score = 20.0
    elif elastic_sweep:
        sweep_score = 14.5
    else:
        sweep_score = 4.0

    # Pillar 4: Market Shift / Displacement (0..20)
    shift_pts = 0.0
    if has_market_shift:
        shift_pts += 11.0
    if has_displacement:
        shift_pts += 6.0
    if has_fvg:
        shift_pts += 3.0
    if not has_market_shift and not has_displacement and has_fvg:
        shift_pts = 7.0
    shift_score = float(np.clip(shift_pts, 0.0, 20.0))

    # Pillar 5: Volume / Regime (0..10)
    vr = float(vol_ratio) if math.isfinite(vol_ratio) and vol_ratio > 0 else 1.0
    adx_v = float(adx_14) if math.isfinite(adx_14) else 18.0
    vol_pts = 6.0 if vr >= 1.4 else (5.0 if vr >= 1.1 else (3.5 if vr >= 0.85 else 1.5))
    reg_pts = 4.0 if adx_v >= 22.0 else (3.0 if adx_v >= 16.0 else 1.5)
    volume_regime_score = float(np.clip(vol_pts + reg_pts, 0.0, 10.0))

    total = round(htf_score + location_score + sweep_score + shift_score + volume_regime_score, 1)
    total = float(np.clip(total, 0.0, 100.0))
    atr_pct = (atr / close) if (math.isfinite(close) and close > 0 and math.isfinite(atr)) else 0.005

    return {
        "side": side_u,
        "concept_score_pct": total,
        "threshold_pct": float(threshold_pct),
        "passes": bool(total >= float(threshold_pct)),
        "atr_tolerance": round(tol, 6),
        "atr_pct": round(float(atr_pct), 6),
        "poi_proximity": poi_res,
        "pillars": {
            "htf_structure": round(htf_score, 1),
            "location_pd": round(location_score, 1),
            "liquidity_sweep": round(sweep_score, 1),
            "market_shift_disp": round(shift_score, 1),
            "volume_regime": round(volume_regime_score, 1),
        },
    }


def evaluate_adaptive_concept_snapshot(
    df_feat: pd.DataFrame,
    *,
    equilibrium: Optional[float] = None,
    demand_zone: Optional[tuple[float, float]] = None,
    supply_zone: Optional[tuple[float, float]] = None,
    threshold_pct: float = 72.0,
) -> Dict[str, Any]:
    """Summarize live 5-pillar adaptive alignment for both LONG and SHORT on the final bar."""
    if df_feat is None or df_feat.empty:
        return {
            "available": False,
            "threshold_pct": float(threshold_pct),
            "dominant_side": "NEUTRAL",
            "best_score_pct": 0.0,
            "adaptive_ready": False,
            "bullish": {},
            "bearish": {},
        }

    row = df_feat.iloc[-1]
    close_now = float(row.get("close") or 0.0)
    atr_raw = row.get("atr_14")
    atr_now = float(atr_raw) if (atr_raw is not None and pd.notna(atr_raw) and float(atr_raw) > 0) else close_now * 0.005
    h1_b = str(row.get("h1_bias") or "NEUTRAL")
    h4_b = str(row.get("h4_bias") or "NEUTRAL")
    d1_b = str(row.get("daily_bias") or "NEUTRAL")
    m15_b = str(row.get("m15_bias") or "NEUTRAL")
    adx_now = float(row.get("adx_14") or 18.0) if pd.notna(row.get("adx_14")) else 18.0
    log_vr = float(row.get("log_vol_ratio") or 0.0) if pd.notna(row.get("log_vol_ratio")) else 0.0
    vr_now = float(math.exp(np.clip(log_vr, -2.0, 2.5)))

    d_lo = demand_zone[0] if demand_zone else (float(row["demand_zone_low"]) if pd.notna(row.get("demand_zone_low")) else None)
    d_hi = demand_zone[1] if demand_zone else (float(row["demand_zone_high"]) if pd.notna(row.get("demand_zone_high")) else None)
    s_lo = supply_zone[0] if supply_zone else (float(row["supply_zone_low"]) if pd.notna(row.get("supply_zone_low")) else None)
    s_hi = supply_zone[1] if supply_zone else (float(row["supply_zone_high"]) if pd.notna(row.get("supply_zone_high")) else None)

    tail3 = df_feat.iloc[-min(len(df_feat), 3) :]
    has_bull_sw = bool(tail3["bull_sweep"].any()) if "bull_sweep" in tail3.columns else False
    has_int_bull_sw = bool(tail3["internal_sweep_bull"].any()) if "internal_sweep_bull" in tail3.columns else False
    has_bear_sw = bool(tail3["bear_sweep"].any()) if "bear_sweep" in tail3.columns else False
    has_int_bear_sw = bool(tail3["internal_sweep_bear"].any()) if "internal_sweep_bear" in tail3.columns else False

    sw_lo_20 = float(row["swing_low_20"]) if pd.notna(row.get("swing_low_20")) else np.nan
    sw_hi_20 = float(row["swing_high_20"]) if pd.notna(row.get("swing_high_20")) else np.nan
    tol = compute_dynamic_atr_tolerance(close_now, atr_now, 0.25)
    el_bull_sw = bool(math.isfinite(sw_lo_20) and float(tail3["low"].min()) <= sw_lo_20 + tol and close_now > sw_lo_20)
    el_bear_sw = bool(math.isfinite(sw_hi_20) and float(tail3["high"].max()) >= sw_hi_20 - tol and close_now < sw_hi_20)

    bull_shift = bool(m15_b == "BULLISH" and str(tail3["close"].iloc[-1] > tail3["open"].iloc[-1]))
    bear_shift = bool(m15_b == "BEARISH" and str(tail3["close"].iloc[-1] < tail3["open"].iloc[-1]))
    bull_disp = bool(tail3["bull_displacement"].any()) if "bull_displacement" in tail3.columns else False
    bear_disp = bool(tail3["bear_displacement"].any()) if "bear_displacement" in tail3.columns else False
    bull_fvg = bool(tail3["bull_fvg"].any()) if "bull_fvg" in tail3.columns else False
    bear_fvg = bool(tail3["bear_fvg"].any()) if "bear_fvg" in tail3.columns else False

    bull = score_5pillar_concept_alignment(
        side="LONG",
        close=close_now,
        atr=atr_now,
        h1_bias=h1_b,
        h4_bias=h4_b,
        daily_bias=d1_b,
        m15_bias=m15_b,
        equilibrium=equilibrium,
        poi_low=d_lo,
        poi_high=d_hi,
        has_sweep=(has_bull_sw or has_int_bull_sw),
        elastic_sweep=el_bull_sw,
        has_market_shift=bull_shift,
        has_displacement=bull_disp,
        has_fvg=bull_fvg,
        vol_ratio=vr_now,
        adx_14=adx_now,
        threshold_pct=threshold_pct,
    )
    bear = score_5pillar_concept_alignment(
        side="SHORT",
        close=close_now,
        atr=atr_now,
        h1_bias=h1_b,
        h4_bias=h4_b,
        daily_bias=d1_b,
        m15_bias=m15_b,
        equilibrium=equilibrium,
        poi_low=s_lo,
        poi_high=s_hi,
        has_sweep=(has_bear_sw or has_int_bear_sw),
        elastic_sweep=el_bear_sw,
        has_market_shift=bear_shift,
        has_displacement=bear_disp,
        has_fvg=bear_fvg,
        vol_ratio=vr_now,
        adx_14=adx_now,
        threshold_pct=threshold_pct,
    )

    best_s = bull["concept_score_pct"] if bull["concept_score_pct"] >= bear["concept_score_pct"] else bear["concept_score_pct"]
    dom_side = "LONG" if bull["concept_score_pct"] > bear["concept_score_pct"] else ("SHORT" if bear["concept_score_pct"] > bull["concept_score_pct"] else "NEUTRAL")
    return {
        "available": True,
        "threshold_pct": float(threshold_pct),
        "dominant_side": dom_side,
        "best_score_pct": round(float(best_s), 1),
        "adaptive_ready": bool(best_s >= float(threshold_pct)),
        "atr_tolerance": bull["atr_tolerance"],
        "atr_pct": bull["atr_pct"],
        "bullish": bull,
        "bearish": bear,
    }
