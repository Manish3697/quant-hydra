"""
Quant Hydra — backend/strategies/retracement_finder.py
=========================================================
Causal Retracement Finder Strategy (Fib 0.50-0.705 / 0.618-0.705 OTE + FVG + Internal Sweep):
  1. Detect recent BOS impulse swing (Low->High bullish, High->Low bearish) using strictly
     confirmed causal fractal pivots.
  2. Isolate the 0.50-0.705 Fib retracement zone (0.618-0.705 Optimal Trade Entry).
  3. Require an unmitigated 3-candle FVG intersecting the 0.50-0.705 Fib zone (Primary POI).
  4. Require an internal liquidity sweep into that Fib+FVG overlap without closing past
     the 1.0 Fib extreme.
  5. Trigger entry ONLY on a confirming Engulfing candle close or causal CVD delta flip
     inside the overlap, aligned with 1H / 4H trend bias.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from backend.adaptive_brain import (
    atr_elastic_proximity,
    compute_dynamic_atr_tolerance,
    score_5pillar_concept_alignment,
)
from backend.whale_psychology import apply_whale_trap_filter_and_shield
from core.strategy_primitives import (
    AlphaColumnCache,
    BaseStrategy,
    TradeSignal,
    compute_dynamic_sl_tp_tiers,
    infer_resolution_from_df,
)


def _compute_causal_bar_delta(
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    volume: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute causal volume-weighted close-location bar delta and 6-bar rolling CVD."""
    rng = np.maximum(high - low, 1e-9)
    clv = np.clip((close - low) / rng, 0.0, 1.0)
    bar_delta = np.nan_to_num((2.0 * clv - 1.0) * np.maximum(volume, 0.0), nan=0.0, posinf=0.0, neginf=0.0)
    # Break exact doji ties using close - open sign so zero-wick candles stay informative
    flat_mask = (high - low) <= 1e-9
    if np.any(flat_mask):
        sign = np.where(close >= open_, 1.0, -1.0)
        bar_delta = np.where(flat_mask, sign * np.maximum(volume, 0.0), bar_delta)
    roll_cvd = (
        pd.Series(bar_delta)
        .rolling(6, min_periods=1)
        .sum()
        .fillna(0.0)
        .to_numpy(dtype=float)
    )
    return bar_delta, roll_cvd


class RetracementFinderStrategy(BaseStrategy):
    name = "retracement_finder"
    display_name = "Retracement Finder (Fib OTE + FVG)"

    def __init__(
        self,
        rr_ratio: float = 2.0,
        atr_sl_mult: float = 1.4,
        cooldown_bars: int = 6,
        swing_order: int = 3,
        max_impulse_age: int = 72,
        entry_mode: str = "aggressive",
        **kwargs: Any,
    ) -> None:
        self.rr_ratio = float(rr_ratio)
        self.atr_sl_mult = float(atr_sl_mult)
        self.cooldown_bars = max(1, int(cooldown_bars))
        self.swing_order = max(2, int(swing_order))
        self.max_impulse_age = max(16, int(max_impulse_age))
        self.entry_mode = str(entry_mode or kwargs.get("entry_mode", "aggressive"))

    @staticmethod
    def _is_htf_aligned(side: str, h1_val: Any, h4_val: Any) -> bool:
        """Verify signal aligns with 1H/4H trend (at least one supports, neither opposes)."""
        h1 = str(h1_val or "NEUTRAL").upper()
        h4 = str(h4_val or "NEUTRAL").upper()
        if side == "LONG":
            return (h1 == "BULLISH" or h4 == "BULLISH") and h1 != "BEARISH" and h4 != "BEARISH"
        return (h1 == "BEARISH" or h4 == "BEARISH") and h1 != "BULLISH" and h4 != "BULLISH"

    def _analyze_setups(self, df_feat: pd.DataFrame) -> Dict[str, Any]:
        """Causally detect BOS impulses, 0.50-0.705 Fib + FVG POIs, internal sweeps, and triggers."""
        if df_feat.empty or len(df_feat) < 30:
            return {"signals": [], "poi_zones": [], "bos_lines": [], "active_zones": []}

        n = len(df_feat)
        ts_arr = df_feat.index.to_numpy(dtype=np.int64)
        opens = np.nan_to_num(df_feat["open"].to_numpy(dtype=float), nan=0.0)
        highs = np.nan_to_num(df_feat["high"].to_numpy(dtype=float), nan=0.0)
        lows = np.nan_to_num(df_feat["low"].to_numpy(dtype=float), nan=0.0)
        closes = np.nan_to_num(df_feat["close"].to_numpy(dtype=float), nan=0.0)
        vols = (
            np.nan_to_num(df_feat["volume"].to_numpy(dtype=float), nan=0.0)
            if "volume" in df_feat.columns
            else np.ones(n, dtype=float)
        )
        raw_atr = (
            df_feat["atr_14"].to_numpy(dtype=float)
            if "atr_14" in df_feat.columns
            else np.full(n, np.nan)
        )
        atrs = np.where(np.isfinite(raw_atr) & (raw_atr > 0), raw_atr, np.maximum(closes * 0.005, 1e-4))
        adx_arr = (
            np.nan_to_num(df_feat["adx_14"].to_numpy(dtype=float), nan=20.0)
            if "adx_14" in df_feat.columns
            else np.full(n, 20.0)
        )
        sessions = df_feat["session"].astype(str).to_numpy() if "session" in df_feat.columns else np.full(n, "OFF_PEAK", dtype=object)
        h1_arr = df_feat["h1_bias"].astype(str).to_numpy() if "h1_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
        h4_arr = df_feat["h4_bias"].astype(str).to_numpy() if "h4_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
        d1_arr = df_feat["daily_bias"].astype(str).to_numpy() if "daily_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
        m15_arr = df_feat["m15_bias"].astype(str).to_numpy() if "m15_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
        log_vr = (
            np.nan_to_num(df_feat["log_vol_ratio"].to_numpy(dtype=float), nan=0.0)
            if "log_vol_ratio" in df_feat.columns
            else np.zeros(n, dtype=float)
        )
        bull_disp_arr = (
            df_feat["bull_displacement"].to_numpy(dtype=bool)
            if "bull_displacement" in df_feat.columns
            else np.zeros(n, dtype=bool)
        )
        bear_disp_arr = (
            df_feat["bear_displacement"].to_numpy(dtype=bool)
            if "bear_displacement" in df_feat.columns
            else np.zeros(n, dtype=bool)
        )
        int_sw_bull = (
            df_feat["internal_sweep_bull"].to_numpy(dtype=bool)
            if "internal_sweep_bull" in df_feat.columns
            else np.zeros(n, dtype=bool)
        )
        int_sw_bear = (
            df_feat["internal_sweep_bear"].to_numpy(dtype=bool)
            if "internal_sweep_bear" in df_feat.columns
            else np.zeros(n, dtype=bool)
        )
        sw_hi = df_feat["swing_high_20"].to_numpy(dtype=float) if "swing_high_20" in df_feat.columns else np.full(n, np.nan)
        sw_lo = df_feat["swing_low_20"].to_numpy(dtype=float) if "swing_low_20" in df_feat.columns else np.full(n, np.nan)
        ext_hi = df_feat["external_high"].to_numpy(dtype=float) if "external_high" in df_feat.columns else sw_hi
        ext_lo = df_feat["external_low"].to_numpy(dtype=float) if "external_low" in df_feat.columns else sw_lo
        pdh_arr = df_feat["pdh"].to_numpy(dtype=float) if "pdh" in df_feat.columns else np.full(n, np.nan)
        pdl_arr = df_feat["pdl"].to_numpy(dtype=float) if "pdl" in df_feat.columns else np.full(n, np.nan)
        asia_hi = df_feat["asia_high"].to_numpy(dtype=float) if "asia_high" in df_feat.columns else np.full(n, np.nan)
        asia_lo = df_feat["asia_low"].to_numpy(dtype=float) if "asia_low" in df_feat.columns else np.full(n, np.nan)

        bar_delta, roll_cvd = _compute_causal_bar_delta(opens, highs, lows, closes, vols)
        res_label = infer_resolution_from_df(df_feat)
        alpha_cache = AlphaColumnCache(df_feat)

        k = self.swing_order
        last_sh_idx: Optional[int] = None
        last_sh_px: Optional[float] = None
        last_sl_idx: Optional[int] = None
        last_sl_px: Optional[float] = None
        broken_sh_idx: Optional[int] = None
        broken_sl_idx: Optional[int] = None

        fvgs: List[Dict[str, Any]] = []
        bull_imp: Optional[Dict[str, Any]] = None
        bear_imp: Optional[Dict[str, Any]] = None

        signals: List[TradeSignal] = []
        poi_zones: List[Dict[str, Any]] = []
        bos_lines: List[Dict[str, Any]] = []
        last_sig_idx: Optional[int] = None

        def _fib_levels_bull(lo_px: float, hi_px: float) -> Dict[str, float]:
            rng = hi_px - lo_px
            return {
                "rng": rng,
                "fib_50": hi_px - 0.50 * rng,
                "fib_618": hi_px - 0.618 * rng,
                "fib_705": hi_px - 0.705 * rng,
                "fib_100": lo_px,
            }

        def _fib_levels_bear(hi_px: float, lo_px: float) -> Dict[str, float]:
            rng = hi_px - lo_px
            return {
                "rng": rng,
                "fib_50": lo_px + 0.50 * rng,
                "fib_618": lo_px + 0.618 * rng,
                "fib_705": lo_px + 0.705 * rng,
                "fib_100": hi_px,
            }

        for i in range(n):
            c_i = float(closes[i])
            o_i = float(opens[i])
            h_i = float(highs[i])
            l_i = float(lows[i])
            atr_i = float(atrs[i])
            ts = int(ts_arr[i])

            # 1. Confirm causal pivot k bars back (never uses bars beyond i)
            if i >= 2 * k:
                p = i - k
                win_h = highs[p - k : i + 1]
                win_l = lows[p - k : i + 1]
                if len(win_h) == 2 * k + 1 and highs[p] >= float(np.max(win_h)):
                    last_sh_idx, last_sh_px = p, float(highs[p])
                if len(win_l) == 2 * k + 1 and lows[p] <= float(np.min(win_l)):
                    last_sl_idx, last_sl_px = p, float(lows[p])

            # 2. Mitigate prior 3-candle FVGs on candle closes before detecting new bar FVGs
            for f in fvgs:
                if f["mitigated"]:
                    continue
                if i - f["idx"] > self.max_impulse_age:
                    f["mitigated"] = True
                    continue
                if f["dir"] == "BULL" and c_i < f["bot"]:
                    f["mitigated"] = True
                elif f["dir"] == "BEAR" and c_i > f["top"]:
                    f["mitigated"] = True

            # Record new causal 3-candle FVG [i-2, i-1, i]
            if i >= 2:
                if lows[i] > highs[i - 2] and closes[i - 1] > opens[i - 1] and (lows[i] - highs[i - 2]) >= 0.08 * atr_i:
                    fvgs.append({
                        "dir": "BULL",
                        "idx": i,
                        "ts": int(ts_arr[i - 1]),
                        "bot": float(highs[i - 2]),
                        "top": float(lows[i]),
                        "mitigated": False,
                        "used": False,
                    })
                if highs[i] < lows[i - 2] and closes[i - 1] < opens[i - 1] and (lows[i - 2] - highs[i]) >= 0.08 * atr_i:
                    fvgs.append({
                        "dir": "BEAR",
                        "idx": i,
                        "ts": int(ts_arr[i - 1]),
                        "bot": float(highs[i]),
                        "top": float(lows[i - 2]),
                        "mitigated": False,
                        "used": False,
                    })
                if len(fvgs) > 120:
                    fvgs = [f for f in fvgs[-80:] if not f["mitigated"] or (i - f["idx"]) <= 24]

            # 3. Detect fresh BOS impulse swings (Low->High bullish, High->Low bearish)
            if (
                last_sh_idx is not None
                and last_sh_px is not None
                and last_sh_idx != broken_sh_idx
                and i > last_sh_idx
                and c_i > last_sh_px
                and (i == 0 or closes[i - 1] <= last_sh_px)
            ):
                orig_slice_start = max(0, (last_sl_idx if last_sl_idx is not None and last_sl_idx >= last_sh_idx - 20 else max(0, last_sh_idx - 6)))
                orig_win = lows[orig_slice_start : i + 1]
                imp_lo = float(np.min(orig_win))
                orig_idx = int(orig_slice_start + np.argmin(orig_win))
                imp_hi = float(np.max(highs[max(orig_idx, last_sh_idx) : i + 1]))
                if (imp_hi - imp_lo) >= 0.8 * atr_i:
                    broken_sh_idx = last_sh_idx
                    bull_imp = {
                        "bos_idx": i,
                        "origin_idx": orig_idx,
                        "bos_ts": int(ts_arr[last_sh_idx]),
                        "bos_price": float(last_sh_px),
                        "imp_lo": imp_lo,
                        "imp_hi": imp_hi,
                        "peak_idx": i,
                        "swept_poi": False,
                        "sweep_idx": None,
                        "sweep_wick": None,
                        "used": False,
                    }
                    bos_lines.append({
                        "dir": "BULL",
                        "t1": int(ts_arr[last_sh_idx]),
                        "t2": ts,
                        "price": float(last_sh_px),
                    })

            if (
                last_sl_idx is not None
                and last_sl_px is not None
                and last_sl_idx != broken_sl_idx
                and i > last_sl_idx
                and c_i < last_sl_px
                and (i == 0 or closes[i - 1] >= last_sl_px)
            ):
                orig_slice_start = max(0, (last_sh_idx if last_sh_idx is not None and last_sh_idx >= last_sl_idx - 20 else max(0, last_sl_idx - 6)))
                orig_win = highs[orig_slice_start : i + 1]
                imp_hi = float(np.max(orig_win))
                orig_idx = int(orig_slice_start + np.argmax(orig_win))
                imp_lo = float(np.min(lows[max(orig_idx, last_sl_idx) : i + 1]))
                if (imp_hi - imp_lo) >= 0.8 * atr_i:
                    broken_sl_idx = last_sl_idx
                    bear_imp = {
                        "bos_idx": i,
                        "origin_idx": orig_idx,
                        "bos_ts": int(ts_arr[last_sl_idx]),
                        "bos_price": float(last_sl_px),
                        "imp_hi": imp_hi,
                        "imp_lo": imp_lo,
                        "peak_idx": i,
                        "swept_poi": False,
                        "sweep_idx": None,
                        "sweep_wick": None,
                        "used": False,
                    }
                    bos_lines.append({
                        "dir": "BEAR",
                        "t1": int(ts_arr[last_sl_idx]),
                        "t2": ts,
                        "price": float(last_sl_px),
                    })

            # Confirming candle triggers on bar i
            engulf_bull = (
                i >= 1
                and c_i > o_i
                and closes[i - 1] < opens[i - 1]
                and c_i >= opens[i - 1]
                and o_i <= closes[i - 1] + 0.12 * atr_i
            )
            engulf_bear = (
                i >= 1
                and c_i < o_i
                and closes[i - 1] > opens[i - 1]
                and c_i <= opens[i - 1]
                and o_i >= closes[i - 1] - 0.12 * atr_i
            )
            cvd_flip_bull = (
                i >= 1
                and c_i > o_i
                and bar_delta[i] > 0
                and (bar_delta[i - 1] <= 0 or (roll_cvd[i - 1] <= 0 < roll_cvd[i]))
            )
            cvd_flip_bear = (
                i >= 1
                and c_i < o_i
                and bar_delta[i] < 0
                and (bar_delta[i - 1] >= 0 or (roll_cvd[i - 1] >= 0 > roll_cvd[i]))
            )

            # 4. Evaluate Bullish Retracement Finder POI & Trigger
            if bull_imp is not None:
                if (
                    bull_imp["used"]
                    or (i - bull_imp["bos_idx"]) > self.max_impulse_age
                    or c_i < bull_imp["imp_lo"]
                ):
                    bull_imp = None
                else:
                    # Extend impulse extreme if market is still pushing before retracing into Fib 0.50
                    if not bull_imp["swept_poi"] and h_i > bull_imp["imp_hi"]:
                        bull_imp["imp_hi"] = h_i
                        bull_imp["peak_idx"] = i

                    fib = _fib_levels_bull(bull_imp["imp_lo"], bull_imp["imp_hi"])
                    if fib["rng"] >= 0.8 * atr_i:
                        fib_top = fib["fib_50"]
                        fib_bot = fib["fib_705"]
                        # Find unmitigated Bull FVG intersecting [fib_705, fib_50]
                        cand_pois = []
                        for f in fvgs:
                            if f["dir"] != "BULL" or f["mitigated"] or f["used"]:
                                continue
                            if f["idx"] < bull_imp["origin_idx"] or f["idx"] > i:
                                continue
                            ov_bot = max(f["bot"], fib_bot)
                            ov_top = min(f["top"], fib_top)
                            if ov_top > ov_bot:
                                cand_pois.append((f, ov_bot, ov_top))

                        if cand_pois:
                            # Prefer FVG overlapping deepest toward 0.618-0.705 OTE, or most recent
                            cand_pois.sort(key=lambda item: (item[1] <= fib["fib_618"], item[0]["idx"]))
                            sel_fvg, poi_bot, poi_top = cand_pois[-1]

                            # Internal liquidity sweep of post-peak pullback low into Fib+FVG overlap without closing past 1.0 Fib extreme
                            sw_start = max(bull_imp["peak_idx"], sel_fvg["idx"], i - 8)
                            int_slice = lows[sw_start:i] if sw_start < i else np.array([], dtype=float)
                            valid_int_lows = int_slice[int_slice > (fib["fib_100"] + 0.05 * atr_i)]
                            prev_int_low = float(np.min(valid_int_lows)) if len(valid_int_lows) > 0 else l_i
                            swept_now = (
                                i > sel_fvg["idx"]
                                and l_i <= poi_top + 0.10 * atr_i
                                and c_i >= fib["fib_100"]
                                and (l_i < prev_int_low or bool(int_sw_bull[i]))
                            )
                            if swept_now:
                                bull_imp["swept_poi"] = True
                                bull_imp["sweep_idx"] = i
                                prev_wk = bull_imp["sweep_wick"]
                                bull_imp["sweep_wick"] = l_i if prev_wk is None else min(float(prev_wk), l_i)

                            in_sweep_win = (
                                bull_imp["swept_poi"]
                                and bull_imp["sweep_idx"] is not None
                                and 0 <= (i - int(bull_imp["sweep_idx"])) <= 3
                            )
                            el_tol = compute_dynamic_atr_tolerance(c_i, atr_i, base_atr_mult=0.25)
                            prox_bull = atr_elastic_proximity(c_i, poi_bot, poi_top, atr_i, elastic_atr_mult=0.25)
                            eq_bull = float(fib.get("fib_50", c_i))
                            vr_i = float(np.exp(np.clip(log_vr[i], -2.0, 2.5)))
                            concept_bull = score_5pillar_concept_alignment(
                                side="LONG",
                                close=c_i,
                                atr=atr_i,
                                h1_bias=str(h1_arr[i]),
                                h4_bias=str(h4_arr[i]),
                                daily_bias=str(d1_arr[i]),
                                m15_bias=str(m15_arr[i]),
                                equilibrium=eq_bull,
                                poi_low=poi_bot,
                                poi_high=poi_top,
                                has_sweep=bool(bull_imp["swept_poi"]),
                                elastic_sweep=bool(l_i <= poi_top + el_tol and c_i >= fib["fib_100"]),
                                has_market_shift=(engulf_bull or cvd_flip_bull),
                                has_displacement=bool(bull_disp_arr[i]),
                                has_fvg=True,
                                vol_ratio=vr_i,
                                adx_14=float(adx_arr[i]),
                                threshold_pct=72.0,
                            )
                            in_overlap = (
                                ((l_i <= poi_top + 0.15 * atr_i) and (c_i >= poi_bot - 0.15 * atr_i))
                                or (bool(prox_bull["near_or_inside"]) and bool(concept_bull["passes"]))
                            ) and (c_i >= fib["fib_100"])
                            in_discount = c_i <= eq_bull

                            cooldown_ok = (last_sig_idx is None) or ((i - last_sig_idx) >= self.cooldown_bars)
                            if (
                                cooldown_ok
                                and in_sweep_win
                                and in_overlap
                                and in_discount
                                and (engulf_bull or cvd_flip_bull)
                                and self._is_htf_aligned("LONG", h1_arr[i], h4_arr[i])
                            ):
                                trig_lbl = (
                                    "Engulfing + CVD Flip"
                                    if (engulf_bull and cvd_flip_bull)
                                    else ("Engulfing" if engulf_bull else "CVD Delta Flip")
                                )
                                in_ote = l_i <= fib["fib_618"] and float(bull_imp["sweep_wick"] or l_i) >= fib["fib_100"]
                                struct_sl = min(float(bull_imp["sweep_wick"] or l_i), poi_bot)
                                struct_sl = max(struct_sl, fib["fib_100"] - 0.15 * atr_i)
                                tiers = compute_dynamic_sl_tp_tiers(
                                    entry=c_i,
                                    side="LONG",
                                    atr=atr_i,
                                    structural_stop=struct_sl,
                                    atr_sl_mult=self.atr_sl_mult,
                                    internal_pools=(sw_hi[i], asia_hi[i], bull_imp["imp_hi"]),
                                    session_pools=(asia_hi[i], pdh_arr[i], bull_imp["imp_hi"]),
                                    external_pools=(ext_hi[i], pdh_arr[i]),
                                    adx_14=float(adx_arr[i]),
                                    htf_aligned=True,
                                    resolution=res_label,
                                )
                                if tiers is not None:
                                    ote_tag = "0.618-0.705 OTE" if in_ote else "0.50-0.705 Fib"
                                    rsn = f"Retracement Finder LONG [{ote_tag} + FVG Overlap · {trig_lbl}]"
                                    a_score, a_sum = alpha_cache.score(i, "LONG", rsn)
                                    bonus = 10 + (6 if in_ote else 0) + (4 if str(h1_arr[i]).upper() == "BULLISH" and str(h4_arr[i]).upper() == "BULLISH" else 0)
                                    adj_score = int(np.clip(a_score + bonus, 0, 100))
                                    signals.append(
                                        TradeSignal(
                                            timestamp=ts,
                                            datetime=datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
                                            side="LONG",
                                            entry_price=round(c_i, 4),
                                            stop_loss=tiers["stop_loss"],
                                            take_profit=tiers["take_profit"],
                                            contracts=1,
                                            risk_reward=tiers["realized_rr"],
                                            session=str(sessions[i]),
                                            reason=rsn,
                                            strategy=self.name,
                                            alpha_score=adj_score,
                                            human_summary=a_sum,
                                            metadata={
                                                "trigger_type": trig_lbl,
                                                "in_ote": bool(in_ote),
                                                "fib_zone": [round(fib["fib_705"], 4), round(fib["fib_50"], 4)],
                                                "ote_zone": [round(fib["fib_705"], 4), round(fib["fib_618"], 4)],
                                                "fib_100": round(fib["fib_100"], 4),
                                                "sweep_wick_extreme": round(float(bull_imp["sweep_wick"] or l_i), 4),
                                                "fvg_zone": [round(sel_fvg["bot"], 4), round(sel_fvg["top"], 4)],
                                                "poi_overlap": [round(poi_bot, 4), round(poi_top, 4)],
                                                "htf_bias_1h": str(h1_arr[i]),
                                                "htf_bias_4h": str(h4_arr[i]),
                                                "concept_score_pct": concept_bull["concept_score_pct"],
                                                "concept_pillars": concept_bull["pillars"],
                                                "atr_tolerance": concept_bull["atr_tolerance"],
                                                "tp1_price": tiers["tp1_price"],
                                                "tp1_rr": tiers["tp1_rr"],
                                                "tp2_price": tiers["tp2_price"],
                                                "tp2_rr": tiers["tp2_rr"],
                                                "tp3_price": tiers["tp3_price"],
                                                "tp3_rr": tiers["tp3_rr"],
                                                "trailing_rule": tiers["trailing_rule"],
                                            },
                                        )
                                    )
                                    poi_zones.append({
                                        "dir": "BULL",
                                        "t1": int(ts_arr[bull_imp["origin_idx"]]),
                                        "t2": ts,
                                        "fib_top": fib["fib_50"],
                                        "fib_bot": fib["fib_705"],
                                        "ote_top": fib["fib_618"],
                                        "poi_top": poi_top,
                                        "poi_bot": poi_bot,
                                    })
                                    sel_fvg["used"] = True
                                    bull_imp["used"] = True
                                    last_sig_idx = i

            # 5. Evaluate Bearish Retracement Finder POI & Trigger
            if bear_imp is not None:
                if (
                    bear_imp["used"]
                    or (i - bear_imp["bos_idx"]) > self.max_impulse_age
                    or c_i > bear_imp["imp_hi"]
                ):
                    bear_imp = None
                else:
                    if not bear_imp["swept_poi"] and l_i < bear_imp["imp_lo"]:
                        bear_imp["imp_lo"] = l_i
                        bear_imp["peak_idx"] = i

                    fib = _fib_levels_bear(bear_imp["imp_hi"], bear_imp["imp_lo"])
                    if fib["rng"] >= 0.8 * atr_i:
                        fib_bot = fib["fib_50"]
                        fib_top = fib["fib_705"]
                        cand_pois = []
                        for f in fvgs:
                            if f["dir"] != "BEAR" or f["mitigated"] or f["used"]:
                                continue
                            if f["idx"] < bear_imp["origin_idx"] or f["idx"] > i:
                                continue
                            ov_bot = max(f["bot"], fib_bot)
                            ov_top = min(f["top"], fib_top)
                            if ov_top > ov_bot:
                                cand_pois.append((f, ov_bot, ov_top))

                        if cand_pois:
                            cand_pois.sort(key=lambda item: (item[2] >= fib["fib_618"], item[0]["idx"]))
                            sel_fvg, poi_bot, poi_top = cand_pois[-1]

                            sw_start = max(bear_imp["peak_idx"], sel_fvg["idx"], i - 8)
                            int_slice = highs[sw_start:i] if sw_start < i else np.array([], dtype=float)
                            valid_int_highs = int_slice[int_slice < (fib["fib_100"] - 0.05 * atr_i)]
                            prev_int_hi = float(np.max(valid_int_highs)) if len(valid_int_highs) > 0 else h_i
                            swept_now = (
                                i > sel_fvg["idx"]
                                and h_i >= poi_bot - 0.10 * atr_i
                                and c_i <= fib["fib_100"]
                                and (h_i > prev_int_hi or bool(int_sw_bear[i]))
                            )
                            if swept_now:
                                bear_imp["swept_poi"] = True
                                bear_imp["sweep_idx"] = i
                                prev_wk = bear_imp["sweep_wick"]
                                bear_imp["sweep_wick"] = h_i if prev_wk is None else max(float(prev_wk), h_i)

                            in_sweep_win = (
                                bear_imp["swept_poi"]
                                and bear_imp["sweep_idx"] is not None
                                and 0 <= (i - int(bear_imp["sweep_idx"])) <= 3
                            )
                            el_tol = compute_dynamic_atr_tolerance(c_i, atr_i, base_atr_mult=0.25)
                            prox_bear = atr_elastic_proximity(c_i, poi_bot, poi_top, atr_i, elastic_atr_mult=0.25)
                            eq_bear = float(fib.get("fib_50", c_i))
                            vr_i = float(np.exp(np.clip(log_vr[i], -2.0, 2.5)))
                            concept_bear = score_5pillar_concept_alignment(
                                side="SHORT",
                                close=c_i,
                                atr=atr_i,
                                h1_bias=str(h1_arr[i]),
                                h4_bias=str(h4_arr[i]),
                                daily_bias=str(d1_arr[i]),
                                m15_bias=str(m15_arr[i]),
                                equilibrium=eq_bear,
                                poi_low=poi_bot,
                                poi_high=poi_top,
                                has_sweep=bool(bear_imp["swept_poi"]),
                                elastic_sweep=bool(h_i >= poi_bot - el_tol and c_i <= fib["fib_100"]),
                                has_market_shift=(engulf_bear or cvd_flip_bear),
                                has_displacement=bool(bear_disp_arr[i]),
                                has_fvg=True,
                                vol_ratio=vr_i,
                                adx_14=float(adx_arr[i]),
                                threshold_pct=72.0,
                            )
                            in_overlap = (
                                ((h_i >= poi_bot - 0.15 * atr_i) and (c_i <= poi_top + 0.15 * atr_i))
                                or (bool(prox_bear["near_or_inside"]) and bool(concept_bear["passes"]))
                            ) and (c_i <= fib["fib_100"])
                            in_premium = c_i >= eq_bear

                            cooldown_ok = (last_sig_idx is None) or ((i - last_sig_idx) >= self.cooldown_bars)
                            if (
                                cooldown_ok
                                and in_sweep_win
                                and in_overlap
                                and in_premium
                                and (engulf_bear or cvd_flip_bear)
                                and self._is_htf_aligned("SHORT", h1_arr[i], h4_arr[i])
                            ):
                                trig_lbl = (
                                    "Engulfing + CVD Flip"
                                    if (engulf_bear and cvd_flip_bear)
                                    else ("Engulfing" if engulf_bear else "CVD Delta Flip")
                                )
                                in_ote = h_i >= fib["fib_618"] and float(bear_imp["sweep_wick"] or h_i) <= fib["fib_100"]
                                struct_sl = max(float(bear_imp["sweep_wick"] or h_i), poi_top)
                                struct_sl = min(struct_sl, fib["fib_100"] + 0.15 * atr_i)
                                tiers = compute_dynamic_sl_tp_tiers(
                                    entry=c_i,
                                    side="SHORT",
                                    atr=atr_i,
                                    structural_stop=struct_sl,
                                    atr_sl_mult=self.atr_sl_mult,
                                    internal_pools=(sw_lo[i], asia_lo[i], bear_imp["imp_lo"]),
                                    session_pools=(asia_lo[i], pdl_arr[i], bear_imp["imp_lo"]),
                                    external_pools=(ext_lo[i], pdl_arr[i]),
                                    adx_14=float(adx_arr[i]),
                                    htf_aligned=True,
                                    resolution=res_label,
                                )
                                if tiers is not None:
                                    ote_tag = "0.618-0.705 OTE" if in_ote else "0.50-0.705 Fib"
                                    rsn = f"Retracement Finder SHORT [{ote_tag} + FVG Overlap · {trig_lbl}]"
                                    a_score, a_sum = alpha_cache.score(i, "SHORT", rsn)
                                    bonus = 10 + (6 if in_ote else 0) + (4 if str(h1_arr[i]).upper() == "BEARISH" and str(h4_arr[i]).upper() == "BEARISH" else 0)
                                    adj_score = int(np.clip(a_score + bonus, 0, 100))
                                    signals.append(
                                        TradeSignal(
                                            timestamp=ts,
                                            datetime=datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
                                            side="SHORT",
                                            entry_price=round(c_i, 4),
                                            stop_loss=tiers["stop_loss"],
                                            take_profit=tiers["take_profit"],
                                            contracts=1,
                                            risk_reward=tiers["realized_rr"],
                                            session=str(sessions[i]),
                                            reason=rsn,
                                            strategy=self.name,
                                            alpha_score=adj_score,
                                            human_summary=a_sum,
                                            metadata={
                                                "trigger_type": trig_lbl,
                                                "in_ote": bool(in_ote),
                                                "fib_zone": [round(fib["fib_50"], 4), round(fib["fib_705"], 4)],
                                                "ote_zone": [round(fib["fib_618"], 4), round(fib["fib_705"], 4)],
                                                "fib_100": round(fib["fib_100"], 4),
                                                "sweep_wick_extreme": round(float(bear_imp["sweep_wick"] or h_i), 4),
                                                "fvg_zone": [round(sel_fvg["bot"], 4), round(sel_fvg["top"], 4)],
                                                "poi_overlap": [round(poi_bot, 4), round(poi_top, 4)],
                                                "htf_bias_1h": str(h1_arr[i]),
                                                "htf_bias_4h": str(h4_arr[i]),
                                                "concept_score_pct": concept_bear["concept_score_pct"],
                                                "concept_pillars": concept_bear["pillars"],
                                                "atr_tolerance": concept_bear["atr_tolerance"],
                                                "tp1_price": tiers["tp1_price"],
                                                "tp1_rr": tiers["tp1_rr"],
                                                "tp2_price": tiers["tp2_price"],
                                                "tp2_rr": tiers["tp2_rr"],
                                                "tp3_price": tiers["tp3_price"],
                                                "tp3_rr": tiers["tp3_rr"],
                                                "trailing_rule": tiers["trailing_rule"],
                                            },
                                        )
                                    )
                                    poi_zones.append({
                                        "dir": "BEAR",
                                        "t1": int(ts_arr[bear_imp["origin_idx"]]),
                                        "t2": ts,
                                        "fib_top": fib["fib_705"],
                                        "fib_bot": fib["fib_50"],
                                        "ote_bot": fib["fib_618"],
                                        "poi_top": poi_top,
                                        "poi_bot": poi_bot,
                                    })
                                    sel_fvg["used"] = True
                                    bear_imp["used"] = True
                                    last_sig_idx = i

        # Capture currently active unconsumed Fib+FVG overlap zones (for Confluence Engine & Chart Overlays)
        active_zones: List[Dict[str, Any]] = []
        last_ts = int(ts_arr[-1])
        for imp, direction in ((bull_imp, "BULL"), (bear_imp, "BEAR")):
            if imp is None or imp.get("used"):
                continue
            if direction == "BULL":
                fib = _fib_levels_bull(imp["imp_lo"], imp["imp_hi"])
                z_lo, z_hi = fib["fib_705"], fib["fib_50"]
            else:
                fib = _fib_levels_bear(imp["imp_hi"], imp["imp_lo"])
                z_lo, z_hi = fib["fib_50"], fib["fib_705"]
            for f in fvgs:
                if f["dir"] != direction or f["mitigated"] or f["used"]:
                    continue
                if f["idx"] < imp["origin_idx"]:
                    continue
                ov_bot = max(f["bot"], z_lo)
                ov_top = min(f["top"], z_hi)
                if ov_top > ov_bot:
                    active_zones.append({
                        "dir": direction,
                        "t1": int(ts_arr[imp["origin_idx"]]),
                        "t2": last_ts,
                        "fib_top": round(z_hi, 4),
                        "fib_bot": round(z_lo, 4),
                        "poi_top": round(ov_top, 4),
                        "poi_bot": round(ov_bot, 4),
                        "swept_poi": bool(imp.get("swept_poi")),
                    })
                    break

        from dataclasses import is_dataclass, replace as _dc_replace
        from backend.indicators import compute_causal_bos_and_order_blocks

        ob_pd_ctx = compute_causal_bos_and_order_blocks(
            df_feat,
            swing_lookback=max(2, self.swing_order),
            impulse_lookback=10,
        )
        eq_series = ob_pd_ctx.get("equilibrium", [])
        sh_series = ob_pd_ctx.get("swing_high", [])
        sl_series = ob_pd_ctx.get("swing_low", [])
        ts_idx_map = {int(t): idx for idx, t in enumerate(ob_pd_ctx.get("times", []))}
        active_obs = [ob for ob in ob_pd_ctx.get("order_blocks", []) if not ob.get("mitigated", False)]

        enriched_signals = []
        for s in signals:
            s_idx = ts_idx_map.get(int(getattr(s, "timestamp", 0)))
            meta = dict(getattr(s, "metadata", None) or {})
            entry_px = float(getattr(s, "entry_price", 0.0))
            side_up = str(getattr(s, "side", "")).upper()
            if s_idx is not None and s_idx < len(eq_series):
                eq_val = eq_series[s_idx]
                meta["bos_equilibrium"] = eq_val
                meta["bos_swing_high"] = sh_series[s_idx] if s_idx < len(sh_series) else None
                meta["bos_swing_low"] = sl_series[s_idx] if s_idx < len(sl_series) else None
                meta["pd_zone"] = "DISCOUNT" if (eq_val is not None and entry_px <= float(eq_val)) else "PREMIUM"
            matched_ob = next(
                (
                    ob for ob in reversed(active_obs)
                    if ob.get("dir") == ("BULL" if side_up == "LONG" else "BEAR")
                    and float(ob.get("bottom", 0)) <= entry_px <= float(ob.get("top", 0))
                ),
                None,
            )
            if matched_ob is not None:
                meta["ob_tier"] = matched_ob.get("tier")
                meta["ob_fvg_confirmed"] = True
                meta["zone_top"] = matched_ob.get("top")
                meta["zone_bottom"] = matched_ob.get("bottom")
            meta["entry_mode"] = self.entry_mode
            enriched_signals.append(_dc_replace(s, metadata=meta) if is_dataclass(s) else s)
        signals = enriched_signals

        sym_attr = str(getattr(df_feat, "attrs", {}).get("symbol", "ETHUSD"))
        signals = apply_whale_trap_filter_and_shield(
            signals,
            df_feat,
            symbol=sym_attr,
            entry_mode=self.entry_mode,
        )
        return {
            "signals": signals,
            "poi_zones": poi_zones,
            "bos_lines": bos_lines,
            "active_zones": active_zones,
        }

    def generate_signals(
        self, df_feat: pd.DataFrame, context: Optional[Any] = None
    ) -> List[TradeSignal]:
        return self._analyze_setups(df_feat)["signals"]

    def get_chart_overlays(self, df_feat: pd.DataFrame) -> Dict[str, Any]:
        """Emit Fib 0.50-0.705 / OTE zones, Primary FVG+Fib POI overlaps, BOS lines, and TP/SL."""
        lines: List[Dict[str, Any]] = []
        zones: List[Dict[str, Any]] = []
        markers: List[Dict[str, Any]] = []
        if df_feat.empty or len(df_feat) < 30:
            return {"lines": lines, "zones": zones, "markers": markers}

        analyzed = self._analyze_setups(df_feat)
        ts_arr = df_feat.index.to_numpy(dtype=np.int64)
        bar_sec = int(np.median(np.diff(ts_arr))) if len(ts_arr) > 1 else 900
        last_ts = int(ts_arr[-1])

        for idx, b in enumerate(analyzed["bos_lines"][-10:]):
            lines.append({
                "id": f"rf_bos_{idx}_{b['t1']}",
                "p1": {"time": b["t1"], "price": round(b["price"], 4)},
                "p2": {"time": b["t2"], "price": round(b["price"], 4)},
                "color": "#10B981" if b["dir"] == "BULL" else "#EF4444",
                "style": "dashed",
                "label": f"{b['dir']} BOS",
            })

        for idx, z in enumerate((analyzed["poi_zones"][-4:] + analyzed["active_zones"][-2:])):
            is_bull = z["dir"] == "BULL"
            zones.append({
                "id": f"rf_fib_{idx}_{z['t1']}",
                "t1": int(z["t1"]),
                "t2": int(z["t2"]) + bar_sec * 4,
                "top": round(float(z["fib_top"]), 4),
                "bottom": round(float(z["fib_bot"]), 4),
                "color": "rgba(59,130,246,0.10)" if is_bull else "rgba(249,115,22,0.10)",
                "label": "0.50-0.705 Fib",
            })
            zones.append({
                "id": f"rf_poi_{idx}_{z['t1']}",
                "t1": int(z["t1"]),
                "t2": int(z["t2"]) + bar_sec * 6,
                "top": round(float(z["poi_top"]), 4),
                "bottom": round(float(z["poi_bot"]), 4),
                "color": "rgba(16,185,129,0.22)" if is_bull else "rgba(239,68,68,0.22)",
                "label": "Fib+FVG POI",
            })

        # Overlay 3-Rule Valid Order Blocks (Origin vs Decisional, greyed-out when mitigated) + 50% P/D EQ
        from backend.indicators import compute_causal_bos_and_order_blocks

        ob_pd_ctx = compute_causal_bos_and_order_blocks(
            df_feat,
            swing_lookback=max(2, self.swing_order),
            impulse_lookback=10,
        )
        cur_pd = ob_pd_ctx.get("current_pd", {})
        if cur_pd and cur_pd.get("equilibrium"):
            lines.append({
                "id": "rf_pd_equilibrium",
                "p1": {"time": int(ts_arr[0]), "price": round(float(cur_pd["equilibrium"]), 4)},
                "p2": {"time": last_ts, "price": round(float(cur_pd["equilibrium"]), 4)},
                "color": "#38bdf8",
                "style": "dashed",
                "label": f"50% EQ ({cur_pd.get('zone', 'EQ')})",
            })
        for ob in ob_pd_ctx.get("order_blocks", [])[-8:]:
            zones.append({
                "id": f"rf_{ob['id']}",
                "t1": int(ob["t1"]),
                "t2": int(ob.get("end_time") or last_ts),
                "top": round(float(ob["top"]), 4),
                "bottom": round(float(ob["bottom"]), 4),
                "color": str(ob["color"]),
                "label": str(ob["label"]),
                "mitigated": bool(ob.get("mitigated", False)),
                "tier": str(ob.get("tier", "DECISIONAL")),
            })

        recent_sigs = analyzed["signals"][-12:]
        for sig in recent_sigs:
            markers.append({
                "time": sig.timestamp,
                "position": "belowBar" if sig.side == "LONG" else "aboveBar",
                "color": "#10B981" if sig.side == "LONG" else "#EF4444",
                "shape": "arrowUp" if sig.side == "LONG" else "arrowDown",
                "text": "RF OTE" if (sig.metadata or {}).get("in_ote") else "RF",
            })

        if recent_sigs:
            latest = recent_sigs[-1]
            meta = latest.metadata or {}
            t_end = max(last_ts, latest.timestamp + bar_sec * 8)
            lines.append({
                "id": f"rf_sl_{latest.timestamp}",
                "p1": {"time": latest.timestamp, "price": float(latest.stop_loss)},
                "p2": {"time": t_end, "price": float(latest.stop_loss)},
                "color": "#EF5350",
                "style": "dashed",
                "label": f"RF SL ${float(latest.stop_loss):.2f}",
            })
            for k_lbl, k_px, k_col in (
                ("TP1 50%", meta.get("tp1_price", latest.take_profit), "#26A69A"),
                ("TP2 30%", meta.get("tp2_price"), "#10B981"),
                ("TP3 20%", meta.get("tp3_price"), "#34D399"),
            ):
                if k_px is not None:
                    lines.append({
                        "id": f"rf_{k_lbl}_{latest.timestamp}",
                        "p1": {"time": latest.timestamp, "price": float(k_px)},
                        "p2": {"time": t_end, "price": float(k_px)},
                        "color": k_col,
                        "style": "dashed",
                        "label": f"{k_lbl} (${float(k_px):.2f})",
                    })

        return {"lines": lines, "zones": zones, "markers": markers}
