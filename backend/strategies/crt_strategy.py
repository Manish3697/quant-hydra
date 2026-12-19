"""
Quant Hydra — backend/strategies/crt_strategy.py
=================================================
Candle Range Theory (CRT) Strategy (`crt-strategy`).

Strictly causal (`[0..i]`):
  1. Tracks completed HTF reference candles (`1H` on LTF charts, `4H` on `1H+` charts)
     committed ONLY after the HTF bucket closes (zero lookahead).
  2. Filters for reference candles touching key POIs (Supply/Demand, Order Blocks,
     Session/Daily S&R, Equal Highs/Lows, or Premium/Discount extremes) with
     ATR-elastic `0.25*ATR(14)` tolerance from `backend/adaptive_brain.py`.
  3. Marks `CRT High` & `CRT Low` boundaries.
  4. Detects a wick sweep beyond one boundary followed by a reclaim close back inside.
  5. Supports:
       - `aggressive`: enter at reclaim sweep-candle close (POI or `>= 72%` 5-pillar score).
       - `conservative`: wait up to 8 bars for LTF displacement/FVG or sweep-zone retest.
     Targets the opposing `CRT High` / `CRT Low` with SL beyond the sweep wick.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

import numpy as np
import pandas as pd

from backend.adaptive_brain import atr_elastic_proximity, score_5pillar_concept_alignment
from backend.whale_psychology import apply_whale_trap_filter_and_shield
from core.strategy_primitives import (
    AlphaColumnCache,
    BaseStrategy,
    TradeSignal,
    compute_dynamic_sl_tp_tiers,
    infer_resolution_from_df,
)


def _infer_step_seconds(ts_arr: np.ndarray) -> int:
    if len(ts_arr) < 2:
        return 900
    diffs = np.diff(ts_arr[: min(len(ts_arr), 50)])
    pos = diffs[diffs > 0]
    return int(np.median(pos)) if len(pos) > 0 else 900


def _choose_crt_bucket_seconds(ltf_step_sec: int, resolution: str) -> int:
    res = str(resolution or "15m").lower().strip()
    if res in ("1m", "3m", "5m"):
        return 3600  # 1H reference candle for 1m/3m/5m
    if res in ("15m", "30m"):
        return 3600 if ltf_step_sec <= 1800 else 14400
    if res == "1h":
        return 14400  # 4H reference candle on 1H chart
    return max(ltf_step_sec * 4, 14400)


class CRTStrategy(BaseStrategy):
    name = "crt-strategy"
    display_name = "Candle Range Theory (CRT)"

    def __init__(
        self,
        atr_sl_mult: float = 1.4,
        cooldown_bars: int = 4,
        max_crt_bars: int = 24,
        entry_mode: str = "aggressive",
        concept_threshold: float = 72.0,
        **kwargs: Any,
    ) -> None:
        self.atr_sl_mult = float(atr_sl_mult)
        self.cooldown_bars = max(2, int(cooldown_bars))
        self.max_crt_bars = max(6, int(max_crt_bars))
        self.entry_mode = str(entry_mode or kwargs.get("entry_mode", "aggressive")).lower()
        self.concept_threshold = float(concept_threshold)

    def _scan_crt(self, df_feat: pd.DataFrame) -> Dict[str, Any]:
        """Causal scan of completed CRT reference ranges, sweeps, reclaims & entries."""
        n = len(df_feat)
        if n < 35:
            return {"ranges": [], "sweeps": [], "signals": [], "alpha_cache": AlphaColumnCache(df_feat) if n > 0 else None}

        res = infer_resolution_from_df(df_feat)
        ts_arr = df_feat.index.to_numpy(dtype=np.int64)
        step_sec = _infer_step_seconds(ts_arr)
        bucket_sec = _choose_crt_bucket_seconds(step_sec, res)
        if step_sec >= bucket_sec:
            bucket_sec = step_sec * 4

        opens = np.nan_to_num(df_feat["open"].to_numpy(dtype=float), nan=0.0)
        highs = np.nan_to_num(df_feat["high"].to_numpy(dtype=float), nan=0.0)
        lows = np.nan_to_num(df_feat["low"].to_numpy(dtype=float), nan=0.0)
        closes = np.nan_to_num(df_feat["close"].to_numpy(dtype=float), nan=0.0)
        raw_atr = df_feat["atr_14"].to_numpy(dtype=float) if "atr_14" in df_feat.columns else np.full(n, np.nan)
        atrs = np.where(np.isfinite(raw_atr) & (raw_atr > 0), raw_atr, np.maximum(closes * 0.005, 1e-4))
        adx_arr = np.nan_to_num(df_feat["adx_14"].to_numpy(dtype=float), nan=20.0) if "adx_14" in df_feat.columns else np.full(n, 20.0)
        log_vr = np.nan_to_num(df_feat["log_vol_ratio"].to_numpy(dtype=float), nan=0.0) if "log_vol_ratio" in df_feat.columns else np.zeros(n)

        h1_arr = df_feat["h1_bias"].astype(str).to_numpy() if "h1_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
        h4_arr = df_feat["h4_bias"].astype(str).to_numpy() if "h4_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
        d1_arr = df_feat["daily_bias"].astype(str).to_numpy() if "daily_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
        m15_arr = df_feat["m15_bias"].astype(str).to_numpy() if "m15_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
        sess_arr = df_feat["session"].astype(str).to_numpy() if "session" in df_feat.columns else np.full(n, "OFF_PEAK", dtype=object)

        d_lo_arr = df_feat["demand_zone_low"].to_numpy(dtype=float) if "demand_zone_low" in df_feat.columns else np.full(n, np.nan)
        d_hi_arr = df_feat["demand_zone_high"].to_numpy(dtype=float) if "demand_zone_high" in df_feat.columns else np.full(n, np.nan)
        s_lo_arr = df_feat["supply_zone_low"].to_numpy(dtype=float) if "supply_zone_low" in df_feat.columns else np.full(n, np.nan)
        s_hi_arr = df_feat["supply_zone_high"].to_numpy(dtype=float) if "supply_zone_high" in df_feat.columns else np.full(n, np.nan)
        sw_hi = df_feat["swing_high_20"].to_numpy(dtype=float) if "swing_high_20" in df_feat.columns else np.full(n, np.nan)
        sw_lo = df_feat["swing_low_20"].to_numpy(dtype=float) if "swing_low_20" in df_feat.columns else np.full(n, np.nan)
        asia_hi = df_feat["asia_high"].to_numpy(dtype=float) if "asia_high" in df_feat.columns else np.full(n, np.nan)
        asia_lo = df_feat["asia_low"].to_numpy(dtype=float) if "asia_low" in df_feat.columns else np.full(n, np.nan)
        pdh_arr = df_feat["pdh"].to_numpy(dtype=float) if "pdh" in df_feat.columns else np.full(n, np.nan)
        pdl_arr = df_feat["pdl"].to_numpy(dtype=float) if "pdl" in df_feat.columns else np.full(n, np.nan)
        bull_fvg_arr = df_feat["bull_fvg"].to_numpy(dtype=bool) if "bull_fvg" in df_feat.columns else np.zeros(n, dtype=bool)
        bear_fvg_arr = df_feat["bear_fvg"].to_numpy(dtype=bool) if "bear_fvg" in df_feat.columns else np.zeros(n, dtype=bool)
        bull_disp_arr = df_feat["bull_displacement"].to_numpy(dtype=bool) if "bull_displacement" in df_feat.columns else np.zeros(n, dtype=bool)
        bear_disp_arr = df_feat["bear_displacement"].to_numpy(dtype=bool) if "bear_displacement" in df_feat.columns else np.zeros(n, dtype=bool)
        ext_hi = df_feat["external_high"].to_numpy(dtype=float) if "external_high" in df_feat.columns else np.full(n, np.nan)
        ext_lo = df_feat["external_low"].to_numpy(dtype=float) if "external_low" in df_feat.columns else np.full(n, np.nan)

        alpha_cache = AlphaColumnCache(df_feat)

        ranges: List[Dict[str, Any]] = []
        sweeps: List[Dict[str, Any]] = []
        signals: List[TradeSignal] = []

        # Streaming causal HTF bucket aggregator
        cur_bkt = int(ts_arr[0] // bucket_sec)
        bkt_start_idx = 0
        bkt_hi = float(highs[0])
        bkt_lo = float(lows[0])
        bkt_open = float(opens[0])
        bkt_close = float(closes[0])

        active_crt: Optional[Dict[str, Any]] = None
        pending_retest: Optional[Dict[str, Any]] = None
        last_sig_i = -self.cooldown_bars
        is_conservative = any(tok in self.entry_mode for tok in ("conservative", "ltf", "retest"))

        def _check_poi_fit(ref_hi: float, ref_lo: float, idx_end: int, atr_v: float) -> tuple[bool, bool, str]:
            """Check whether completed HTF CRT candle sits at a Demand/Supply/S&R/EQ/PD POI."""
            bull_poi = False
            bear_poi = False
            tags: List[str] = []

            if np.isfinite(d_lo_arr[idx_end]) and np.isfinite(d_hi_arr[idx_end]):
                if atr_elastic_proximity(ref_lo, d_lo_arr[idx_end], d_hi_arr[idx_end], atr_v, 0.25)["near_or_inside"]:
                    bull_poi = True
                    tags.append("Demand/OB")
            if np.isfinite(s_lo_arr[idx_end]) and np.isfinite(s_hi_arr[idx_end]):
                if atr_elastic_proximity(ref_hi, s_lo_arr[idx_end], s_hi_arr[idx_end], atr_v, 0.25)["near_or_inside"]:
                    bear_poi = True
                    tags.append("Supply/OB")

            for lvl_val, lbl_tag, is_support in (
                (sw_lo[idx_end], "Swing Low", True),
                (asia_lo[idx_end], "Asia Low", True),
                (pdl_arr[idx_end], "PDL", True),
                (sw_hi[idx_end], "Swing High", False),
                (asia_hi[idx_end], "Asia High", False),
                (pdh_arr[idx_end], "PDH", False),
            ):
                if np.isfinite(lvl_val) and atr_elastic_proximity(ref_lo if is_support else ref_hi, lvl_val, lvl_val, atr_v, 0.25)["near_or_inside"]:
                    if is_support:
                        bull_poi = True
                    else:
                        bear_poi = True
                    tags.append(lbl_tag)

            # Premium/Discount check vs rolling 20-bar range
            if np.isfinite(sw_hi[idx_end]) and np.isfinite(sw_lo[idx_end]) and sw_hi[idx_end] > sw_lo[idx_end]:
                eq_mid = 0.5 * (sw_hi[idx_end] + sw_lo[idx_end])
                if ref_lo <= eq_mid:
                    bull_poi = True
                if ref_hi >= eq_mid:
                    bear_poi = True

            # Also allow symmetric key HTF candle range >= 0.45*ATR as valid CRT range when ATR-sane
            if not bull_poi and not bear_poi and (ref_hi - ref_lo) >= 0.5 * atr_v:
                bull_poi = True
                bear_poi = True
                tags.append("HTF Range")

            return bull_poi, bear_poi, " + ".join(dict.fromkeys(tags[:2])) or "POI"

        def _emit_crt_signal(
            idx_bar: int,
            side: Literal["LONG", "SHORT"],
            crt_rec: Dict[str, Any],
            sweep_wick: float,
            trigger_label: str,
            concept_res: Dict[str, Any],
        ) -> Optional[TradeSignal]:
            a_i = float(atrs[idx_bar])
            entry_px = float(closes[idx_bar])
            ts_i = int(ts_arr[idx_bar])
            if side == "LONG":
                raw_sl = float(sweep_wick) - 0.25 * a_i
                opp_target = float(crt_rec["high"])
                htf_al = str(h1_arr[idx_bar]).upper() == "BULLISH"
                ext_pool = opp_target
            else:
                raw_sl = float(sweep_wick) + 0.25 * a_i
                opp_target = float(crt_rec["low"])
                htf_al = str(h1_arr[idx_bar]).upper() == "BEARISH"
                ext_pool = opp_target

            tiers = compute_dynamic_sl_tp_tiers(
                entry=entry_px,
                side=side,
                atr=a_i,
                structural_stop=raw_sl,
                atr_sl_mult=self.atr_sl_mult,
                internal_pools=(opp_target,),
                external_pools=(ext_pool, ext_hi[idx_bar] if side == "LONG" else ext_lo[idx_bar]),
                adx_14=float(adx_arr[idx_bar]),
                htf_aligned=htf_al,
                resolution=res,
            )
            if tiers is None:
                return None

            base_reason = f"CRT {trigger_label} ({crt_rec['poi_tag']})"
            a_score, _ = alpha_cache.score(idx_bar, side, base_reason)
            c_pct = float(concept_res.get("concept_score_pct") or 72.0)
            blended_score = int(np.clip(round(0.55 * a_score + 0.45 * c_pct), 50, 98))

            return TradeSignal(
                timestamp=ts_i,
                datetime=datetime.fromtimestamp(ts_i, tz=timezone.utc).isoformat(),
                side=side,
                entry_price=round(entry_px, 4),
                stop_loss=tiers["stop_loss"],
                take_profit=tiers["take_profit"],
                contracts=1,
                risk_reward=tiers["realized_rr"],
                session=str(sess_arr[idx_bar]),
                reason=base_reason,
                strategy=self.name,
                alpha_score=blended_score,
                human_summary=f"{base_reason} · {c_pct:.0f}% Alignment",
                metadata={
                    "crt_high": round(float(crt_rec["high"]), 4),
                    "crt_low": round(float(crt_rec["low"]), 4),
                    "sweep_wick": round(float(sweep_wick), 4),
                    "poi_tag": crt_rec["poi_tag"],
                    "entry_mode": "conservative" if is_conservative else "aggressive",
                    "concept_score_pct": c_pct,
                    "concept_pillars": concept_res.get("pillars"),
                    "atr_tolerance": concept_res.get("atr_tolerance"),
                    "adaptive_execution": bool(concept_res.get("passes")),
                    "tp1_price": tiers["tp1_price"],
                    "tp1_rr": tiers["tp1_rr"],
                    "tp2_price": tiers["tp2_price"],
                    "tp2_rr": tiers["tp2_rr"],
                    "tp3_price": tiers["tp3_price"],
                    "tp3_rr": tiers["tp3_rr"],
                    "trailing_rule": tiers["trailing_rule"],
                },
            )

        for i in range(1, n):
            bkt_i = int(ts_arr[i] // bucket_sec)
            if bkt_i > cur_bkt:
                # Completed HTF candle committed causally at index i-1
                span = bkt_hi - bkt_lo
                atr_ref = float(atrs[i - 1])
                if span >= max(0.35 * atr_ref, float(closes[i - 1]) * 0.0005) and i >= 28:
                    bull_poi, bear_poi, poi_tag = _check_poi_fit(bkt_hi, bkt_lo, i - 1, atr_ref)
                    crt_obj = {
                        "t_start": int(ts_arr[bkt_start_idx]),
                        "t_confirm": int(ts_arr[i - 1]),
                        "t_end": int(ts_arr[min(n - 1, i + self.max_crt_bars)]),
                        "confirm_idx": i - 1,
                        "high": float(bkt_hi),
                        "low": float(bkt_lo),
                        "open": float(bkt_open),
                        "close": float(bkt_close),
                        "bull_poi": bull_poi,
                        "bear_poi": bear_poi,
                        "poi_tag": poi_tag,
                        "bull_swept": False,
                        "bear_swept": False,
                    }
                    active_crt = crt_obj
                    ranges.append(crt_obj)
                    pending_retest = None
                cur_bkt = bkt_i
                bkt_start_idx = i
                bkt_hi = float(highs[i])
                bkt_lo = float(lows[i])
                bkt_open = float(opens[i])
                bkt_close = float(closes[i])
            else:
                if highs[i] > bkt_hi:
                    bkt_hi = float(highs[i])
                if lows[i] < bkt_lo:
                    bkt_lo = float(lows[i])
                bkt_close = float(closes[i])

            if active_crt is None or i < 30:
                continue
            age = i - active_crt["confirm_idx"]
            if age > self.max_crt_bars:
                active_crt["t_end"] = int(ts_arr[i])
                active_crt = None
                pending_retest = None
                continue

            crt_hi = float(active_crt["high"])
            crt_lo = float(active_crt["low"])
            atr_i = float(atrs[i])
            c_i = float(closes[i])
            o_i = float(opens[i])
            h_i = float(highs[i])
            l_i = float(lows[i])
            vr_i = float(math.exp(np.clip(log_vr[i], -2.0, 2.5)))
            eq_i = 0.5 * (crt_hi + crt_lo)

            # Adaptive fuzzy sweep margin: allows sweep detection when wick reaches boundary within 0.08*ATR
            tol_sweep = 0.08 * atr_i

            # Check Bullish CRT Sweep (wick < CRT Low, body reclaim close > CRT Low inside range)
            if (
                not active_crt["bull_swept"]
                and l_i < (crt_lo + tol_sweep)
                and (crt_lo - l_i) <= 2.3 * atr_i
                and c_i > crt_lo
                and c_i < crt_hi
            ):
                active_crt["bull_swept"] = True
                active_crt["t_end"] = int(ts_arr[min(n - 1, i + 12)])
                sweeps.append({
                    "time": int(ts_arr[i]),
                    "side": "LONG",
                    "price": float(l_i),
                    "crt_low": crt_lo,
                    "crt_high": crt_hi,
                    "text": "CRT Bull Sweep",
                })
                concept_bull = score_5pillar_concept_alignment(
                    side="LONG",
                    close=c_i,
                    atr=atr_i,
                    h1_bias=str(h1_arr[i]),
                    h4_bias=str(h4_arr[i]),
                    daily_bias=str(d1_arr[i]),
                    m15_bias=str(m15_arr[i]),
                    equilibrium=eq_i,
                    poi_low=crt_lo - 0.15 * atr_i,
                    poi_high=eq_i,
                    has_sweep=(l_i < crt_lo),
                    elastic_sweep=(l_i < crt_lo + tol_sweep),
                    has_market_shift=(c_i > highs[i - 1] or c_i > o_i),
                    has_displacement=bool(bull_disp_arr[i]),
                    has_fvg=bool(bull_fvg_arr[i]),
                    vol_ratio=vr_i,
                    adx_14=float(adx_arr[i]),
                    threshold_pct=self.concept_threshold,
                )
                if not is_conservative:
                    if (i - last_sig_i) >= self.cooldown_bars and (active_crt["bull_poi"] or concept_bull["passes"]):
                        sig = _emit_crt_signal(i, "LONG", active_crt, l_i, "Sweep Reclaim", concept_bull)
                        if sig is not None:
                            signals.append(sig)
                            last_sig_i = i
                else:
                    pending_retest = {
                        "side": "LONG",
                        "sweep_idx": i,
                        "expire_idx": i + 8,
                        "sweep_wick": l_i,
                        "zone_lo": l_i,
                        "zone_hi": max(o_i, c_i),
                        "crt": active_crt,
                    }

            # Check Bearish CRT Sweep (wick > CRT High, body reclaim close < CRT High inside range)
            elif (
                not active_crt["bear_swept"]
                and h_i > (crt_hi - tol_sweep)
                and (h_i - crt_hi) <= 2.3 * atr_i
                and c_i < crt_hi
                and c_i > crt_lo
            ):
                active_crt["bear_swept"] = True
                active_crt["t_end"] = int(ts_arr[min(n - 1, i + 12)])
                sweeps.append({
                    "time": int(ts_arr[i]),
                    "side": "SHORT",
                    "price": float(h_i),
                    "crt_low": crt_lo,
                    "crt_high": crt_hi,
                    "text": "CRT Bear Sweep",
                })
                concept_bear = score_5pillar_concept_alignment(
                    side="SHORT",
                    close=c_i,
                    atr=atr_i,
                    h1_bias=str(h1_arr[i]),
                    h4_bias=str(h4_arr[i]),
                    daily_bias=str(d1_arr[i]),
                    m15_bias=str(m15_arr[i]),
                    equilibrium=eq_i,
                    poi_low=eq_i,
                    poi_high=crt_hi + 0.15 * atr_i,
                    has_sweep=(h_i > crt_hi),
                    elastic_sweep=(h_i > crt_hi - tol_sweep),
                    has_market_shift=(c_i < lows[i - 1] or c_i < o_i),
                    has_displacement=bool(bear_disp_arr[i]),
                    has_fvg=bool(bear_fvg_arr[i]),
                    vol_ratio=vr_i,
                    adx_14=float(adx_arr[i]),
                    threshold_pct=self.concept_threshold,
                )
                if not is_conservative:
                    if (i - last_sig_i) >= self.cooldown_bars and (active_crt["bear_poi"] or concept_bear["passes"]):
                        sig = _emit_crt_signal(i, "SHORT", active_crt, h_i, "Sweep Reclaim", concept_bear)
                        if sig is not None:
                            signals.append(sig)
                            last_sig_i = i
                else:
                    pending_retest = {
                        "side": "SHORT",
                        "sweep_idx": i,
                        "expire_idx": i + 8,
                        "sweep_wick": h_i,
                        "zone_lo": min(o_i, c_i),
                        "zone_hi": h_i,
                        "crt": active_crt,
                    }

            # Conservative pullback mode: LTF sweep-zone / FVG retest confirmation
            elif is_conservative and pending_retest is not None and i > pending_retest["sweep_idx"]:
                if i > pending_retest["expire_idx"]:
                    pending_retest = None
                elif (i - last_sig_i) >= self.cooldown_bars:
                    p_side: Literal["LONG", "SHORT"] = pending_retest["side"]
                    tol_retest = 0.25 * atr_i
                    if p_side == "LONG":
                        retest_hit = (
                            l_i <= pending_retest["zone_hi"] + tol_retest
                            and c_i >= pending_retest["zone_lo"]
                            and c_i > o_i
                        )
                        if retest_hit:
                            c_res = score_5pillar_concept_alignment(
                                side="LONG",
                                close=c_i,
                                atr=atr_i,
                                h1_bias=str(h1_arr[i]),
                                h4_bias=str(h4_arr[i]),
                                daily_bias=str(d1_arr[i]),
                                m15_bias=str(m15_arr[i]),
                                equilibrium=eq_i,
                                poi_low=pending_retest["zone_lo"],
                                poi_high=pending_retest["zone_hi"],
                                has_sweep=True,
                                has_market_shift=(c_i > highs[i - 1]),
                                has_displacement=bool(bull_disp_arr[i]),
                                has_fvg=bool(bull_fvg_arr[i] or bull_fvg_arr[i - 1]),
                                vol_ratio=vr_i,
                                adx_14=float(adx_arr[i]),
                                threshold_pct=self.concept_threshold,
                            )
                            sig = _emit_crt_signal(
                                i, "LONG", pending_retest["crt"], pending_retest["sweep_wick"], "LTF Retest", c_res
                            )
                            if sig is not None:
                                signals.append(sig)
                                last_sig_i = i
                            pending_retest = None
                    else:
                        retest_hit = (
                            h_i >= pending_retest["zone_lo"] - tol_retest
                            and c_i <= pending_retest["zone_hi"]
                            and c_i < o_i
                        )
                        if retest_hit:
                            c_res = score_5pillar_concept_alignment(
                                side="SHORT",
                                close=c_i,
                                atr=atr_i,
                                h1_bias=str(h1_arr[i]),
                                h4_bias=str(h4_arr[i]),
                                daily_bias=str(d1_arr[i]),
                                m15_bias=str(m15_arr[i]),
                                equilibrium=eq_i,
                                poi_low=pending_retest["zone_lo"],
                                poi_high=pending_retest["zone_hi"],
                                has_sweep=True,
                                has_market_shift=(c_i < lows[i - 1]),
                                has_displacement=bool(bear_disp_arr[i]),
                                has_fvg=bool(bear_fvg_arr[i] or bear_fvg_arr[i - 1]),
                                vol_ratio=vr_i,
                                adx_14=float(adx_arr[i]),
                                threshold_pct=self.concept_threshold,
                            )
                            sig = _emit_crt_signal(
                                i, "SHORT", pending_retest["crt"], pending_retest["sweep_wick"], "LTF Retest", c_res
                            )
                            if sig is not None:
                                signals.append(sig)
                                last_sig_i = i
                            pending_retest = None

        return {"ranges": ranges, "sweeps": sweeps, "signals": signals, "alpha_cache": alpha_cache}

    def generate_signals(
        self, df_feat: pd.DataFrame, context: Optional[Any] = None
    ) -> List[TradeSignal]:
        if df_feat is None or df_feat.empty or len(df_feat) < 35:
            return []
        scanned = self._scan_crt(df_feat)
        sym = str((getattr(df_feat, "attrs", None) or {}).get("symbol") or "ETHUSD").upper()
        protected = apply_whale_trap_filter_and_shield(
            scanned["signals"],
            df_feat,
            symbol=sym,
            entry_mode=self.entry_mode,
        )
        return [s for s in protected if float(getattr(s, "risk_reward", 0.0)) >= 1.2]

    def get_chart_overlays(self, df_feat: pd.DataFrame) -> Dict[str, Any]:
        if df_feat is None or df_feat.empty or len(df_feat) < 35:
            return {"lines": [], "zones": [], "markers": []}
        scanned = self._scan_crt(df_feat)
        last_ts = int(df_feat.index[-1])
        lines: List[Dict[str, Any]] = []
        zones: List[Dict[str, Any]] = []
        markers: List[Dict[str, Any]] = []

        for idx, r in enumerate(scanned["ranges"][-4:]):
            t_end = min(int(r["t_end"]), last_ts)
            lines.append({
                "id": f"crt_hi_{idx}_{r['t_confirm']}",
                "p1": {"time": int(r["t_confirm"]), "price": round(float(r["high"]), 4)},
                "p2": {"time": t_end, "price": round(float(r["high"]), 4)},
                "color": "#EF5350",
                "style": "dashed",
                "label": "CRT High",
            })
            lines.append({
                "id": f"crt_lo_{idx}_{r['t_confirm']}",
                "p1": {"time": int(r["t_confirm"]), "price": round(float(r["low"]), 4)},
                "p2": {"time": t_end, "price": round(float(r["low"]), 4)},
                "color": "#26A69A",
                "style": "dashed",
                "label": "CRT Low",
            })
            zones.append({
                "id": f"crt_box_{idx}_{r['t_confirm']}",
                "t1": int(r["t_start"]),
                "t2": t_end,
                "top": round(float(r["high"]), 4),
                "bottom": round(float(r["low"]), 4),
                "color": "rgba(168, 85, 247, 0.08)",
                "label": f"CRT ({r['poi_tag']})",
                "mitigated": False,
                "tier": "EXTREME_ORIGIN",
            })

        for sw in scanned["sweeps"][-10:]:
            is_bull = sw["side"] == "LONG"
            markers.append({
                "time": int(sw["time"]),
                "position": "belowBar" if is_bull else "aboveBar",
                "color": "#A855F7" if is_bull else "#F97316",
                "shape": "arrowUp" if is_bull else "arrowDown",
                "text": str(sw["text"]),
                "price": round(float(sw["price"]), 4) if sw.get("price") is not None else None,
                "detail": f"{sw['text']} (CRT ${float(sw['crt_low']):.2f}–${float(sw['crt_high']):.2f})",
            })

        return {"lines": lines, "zones": zones, "markers": markers}
