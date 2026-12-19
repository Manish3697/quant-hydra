"""
Quant Hydra — core/strategies/brad_goh_structure.py
=====================================================
Strategy 3: Brad Goh Mechanical Market Structure & Modular Suite (`brad-goh-market-structure`).

Zero Look-Ahead Bias across all 6 Suite Modules (`BRAD_GOH_MODULE_KEYS`):
  1. `crt`: Candle Range Theory (1H/4H/15m CRT High/Low sweeps & reclaim entries).
  2. `market_structure`: External (`1H`) vs Internal (`15m`) Swing Structure with
     strict candle body-close BOS/CHoCH breaks and Strong/Weak tags.
  3. `market_shift_scalper`: 3-Step (`1H -> 15m -> 5m`) Sweep -> Body-Close Shift -> LTF Retest.
  4. `liquidity_targeting`: Protected High/Low tagging after sweeps + Sequential Liquidity
     Cascade projection (`Internal Inducement -> Secondary Internal -> External Swing`).
  5. `dlc_mechanical`: Daily Liquidity Cycle (Asia range sweep -> London/NY expansion).
  6. `order_blocks_pd`: Strict 3-Rule Order Blocks + 50% Premium/Discount Equilibrium gate
     with ATR-elastic Adaptive Concept scoring (`>= 72%` 5-pillar score).
"""

from __future__ import annotations

from dataclasses import is_dataclass, replace as _dc_replace
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from backend.adaptive_brain import atr_elastic_proximity, score_5pillar_concept_alignment
from backend.strategies.crt_strategy import CRTStrategy
from backend.whale_psychology import apply_whale_trap_filter_and_shield
from core.config import cfg
from core.strategies.base import (
    AlphaColumnCache,
    BaseStrategy,
    TradeSignal,
    compute_dynamic_sl_tp_tiers,
    infer_resolution_from_df,
)

BRAD_GOH_MODULE_KEYS: Tuple[str, ...] = (
    "crt",
    "market_structure",
    "market_shift_scalper",
    "liquidity_targeting",
    "dlc_mechanical",
    "order_blocks_pd",
)


def normalize_brad_goh_modules(
    modules: Optional[Sequence[str] | Dict[str, Any] | str] = None,
) -> Dict[str, bool]:
    """Normalize explicit module dict/list/csv cleanly; None enables all 6 suite modules."""
    if modules is None:
        return {k: True for k in BRAD_GOH_MODULE_KEYS}
    if isinstance(modules, str):
        toks = {t.strip().lower() for t in modules.split(",") if t.strip()}
        return {k: (k in toks) for k in BRAD_GOH_MODULE_KEYS}
    if isinstance(modules, dict):
        return {k: bool(modules.get(k, False)) for k in BRAD_GOH_MODULE_KEYS}
    toks = {str(t).strip().lower() for t in modules if str(t).strip()}
    return {k: (k in toks) for k in BRAD_GOH_MODULE_KEYS}


class BradGohStructureStrategy(BaseStrategy):
    name = "brad-goh-market-structure"
    display_name = "Brad Goh Market Structure & Orderflow"

    def __init__(
        self,
        swing_lookback: Optional[int] = None,
        rr_ratio: Optional[float] = None,
        atr_sl_mult: Optional[float] = None,
        cooldown_bars: Optional[int] = None,
        entry_mode: Optional[str] = None,
        modules: Optional[Sequence[str] | Dict[str, Any] | str] = None,
        **kwargs: Any,
    ) -> None:
        sc = cfg.get("strategy", {}).get("brad_goh_structure", {})
        self.swing_lookback = int(swing_lookback if swing_lookback is not None else sc.get("swing_lookback", 5))
        self.rr_ratio = float(rr_ratio if rr_ratio is not None else sc.get("rr_ratio", 2.5))
        self.atr_sl_mult = float(atr_sl_mult if atr_sl_mult is not None else sc.get("atr_sl_mult", 1.5))
        self.cooldown_bars = int(cooldown_bars if cooldown_bars is not None else sc.get("cooldown_bars", 4))
        self.entry_mode = str(entry_mode if entry_mode is not None else sc.get("entry_mode", kwargs.get("entry_mode", "aggressive")))
        raw_mods = modules if modules is not None else kwargs.get("modules")
        self.modules: Dict[str, bool] = normalize_brad_goh_modules(raw_mods)

    def _analyze_structure(self, df_feat: pd.DataFrame) -> Dict[str, Any]:
        """
        Causal scan of:
          - External (1H) & Internal (15m) body-close BOS / CHoCH + Strong/Weak swings
          - Protected Highs / Protected Lows post-sweep
          - Strict 3-Rule Demand/Supply Order Blocks & 4 Phases of Orderflow
          - 3-Step Market Shift Scalper triggers & DLC sweep triggers
        """
        opens = np.nan_to_num(df_feat["open"].to_numpy(dtype=float), nan=0.0)
        highs = np.nan_to_num(df_feat["high"].to_numpy(dtype=float), nan=0.0)
        lows = np.nan_to_num(df_feat["low"].to_numpy(dtype=float), nan=0.0)
        closes = np.nan_to_num(df_feat["close"].to_numpy(dtype=float), nan=0.0)
        adxs = np.nan_to_num(df_feat["adx_14"].to_numpy(dtype=float), nan=15.0) if "adx_14" in df_feat.columns else np.full(len(df_feat), 18.0)
        raw_atr = df_feat["atr_14"].to_numpy(dtype=float) if "atr_14" in df_feat.columns else np.full(len(df_feat), np.nan)
        atrs = np.where(np.isfinite(raw_atr) & (raw_atr > 0), raw_atr, np.maximum(closes * 0.005, 1e-4))
        ext_hi_col = df_feat["external_high"].to_numpy(dtype=float) if "external_high" in df_feat.columns else np.full(len(df_feat), np.nan)
        ext_lo_col = df_feat["external_low"].to_numpy(dtype=float) if "external_low" in df_feat.columns else np.full(len(df_feat), np.nan)
        int_sw_bull = df_feat["internal_sweep_bull"].to_numpy(dtype=bool) if "internal_sweep_bull" in df_feat.columns else np.zeros(len(df_feat), dtype=bool)
        int_sw_bear = df_feat["internal_sweep_bear"].to_numpy(dtype=bool) if "internal_sweep_bear" in df_feat.columns else np.zeros(len(df_feat), dtype=bool)
        bull_sw_col = df_feat["bull_sweep"].to_numpy(dtype=bool) if "bull_sweep" in df_feat.columns else np.zeros(len(df_feat), dtype=bool)
        bear_sw_col = df_feat["bear_sweep"].to_numpy(dtype=bool) if "bear_sweep" in df_feat.columns else np.zeros(len(df_feat), dtype=bool)
        ts_arr = df_feat.index.to_numpy(dtype=np.int64)
        n = len(df_feat)

        L = self.swing_lookback
        R = 2

        last_sh_idx, last_sh_px = 0, float(highs[0])
        last_sl_idx, last_sl_px = 0, float(lows[0])
        last_ext_sh_idx, last_ext_sh_px = 0, float(highs[0])
        last_ext_sl_idx, last_ext_sl_px = 0, float(lows[0])
        ext_bias = 0
        trend_bias = 0  # +1 bullish, -1 bearish

        events: List[Dict[str, Any]] = []
        ext_events: List[Dict[str, Any]] = []
        sd_zones: List[Dict[str, Any]] = []
        active_zones: List[Dict[str, Any]] = []
        phases = ["Consolidation"] * n
        swing_tags: List[Dict[str, Any]] = []
        protected_levels: List[Dict[str, Any]] = []
        shift_setups: List[Dict[str, Any]] = []

        last_broken_ext_hi = np.nan
        last_broken_ext_lo = np.nan
        pending_shift: Optional[Dict[str, Any]] = None

        for i in range(L + R, n):
            p = i - R
            h_p = float(highs[p])
            l_p = float(lows[p])
            if h_p == float(highs[p - L : p + R + 1].max()):
                last_sh_idx, last_sh_px = p, h_p
                strength = "Strong SH" if trend_bias == -1 else "Weak SH"
                swing_tags.append({"idx": p, "time": int(ts_arr[p]), "price": last_sh_px, "tag": strength, "side": "high"})
            if l_p == float(lows[p - L : p + R + 1].min()):
                last_sl_idx, last_sl_px = p, l_p
                strength = "Strong SL" if trend_bias == 1 else "Weak SL"
                swing_tags.append({"idx": p, "time": int(ts_arr[p]), "price": last_sl_px, "tag": strength, "side": "low"})

            # External (1H) swing tracking via causal external_high / external_low transitions
            eh_i = float(ext_hi_col[i]) if np.isfinite(ext_hi_col[i]) else np.nan
            el_i = float(ext_lo_col[i]) if np.isfinite(ext_lo_col[i]) else np.nan
            if np.isfinite(eh_i) and eh_i != last_ext_sh_px:
                last_ext_sh_idx, last_ext_sh_px = i, eh_i
            if np.isfinite(el_i) and el_i != last_ext_sl_px:
                last_ext_sl_idx, last_ext_sl_px = i, el_i

            c = float(closes[i])
            c_prev = float(closes[i - 1])
            adx_v = float(adxs[i]) if np.isfinite(adxs[i]) else 15.0
            atr_i = float(atrs[i])

            # 1H External Structure Body-Close Breaks
            if np.isfinite(eh_i) and c > eh_i and c_prev <= eh_i and eh_i != last_broken_ext_hi:
                ev_ext = "CHoCH" if ext_bias == -1 else "BOS"
                ext_bias = 1
                last_broken_ext_hi = eh_i
                ext_events.append({
                    "idx": i,
                    "t1": int(ts_arr[max(0, last_ext_sh_idx - 4)]),
                    "t2": int(ts_arr[i]),
                    "price": eh_i,
                    "type": ev_ext,
                    "tier": "EXTERNAL",
                    "dir": "BULL",
                })
            elif np.isfinite(el_i) and c < el_i and c_prev >= el_i and el_i != last_broken_ext_lo:
                ev_ext = "CHoCH" if ext_bias == 1 else "BOS"
                ext_bias = -1
                last_broken_ext_lo = el_i
                ext_events.append({
                    "idx": i,
                    "t1": int(ts_arr[max(0, last_ext_sl_idx - 4)]),
                    "t2": int(ts_arr[i]),
                    "price": el_i,
                    "type": ev_ext,
                    "tier": "EXTERNAL",
                    "dir": "BEAR",
                })

            # Internal 15m Fractal Body-Close BOS / CHoCH
            if c > last_sh_px and c_prev <= last_sh_px:
                ev_type = "CHoCH" if trend_bias == -1 else "BOS"
                prev_bias_local = trend_bias
                trend_bias = 1
                events.append({
                    "idx": i,
                    "t1": int(ts_arr[last_sh_idx]),
                    "t2": int(ts_arr[i]),
                    "price": last_sh_px,
                    "type": ev_type,
                    "tier": "INTERNAL",
                    "dir": "BULL",
                })
                # Protected Low after sweep + body-close break
                sw_slice_idx = max(0, last_sl_idx)
                win_start = max(0, min(sw_slice_idx, i - 6))
                prot_rel = int(np.argmin(lows[win_start : i + 1]))
                prot_idx = win_start + prot_rel
                if np.any(bull_sw_col[win_start : i + 1]) or np.any(int_sw_bull[win_start : i + 1]) or ev_type == "CHoCH":
                    protected_levels.append({
                        "idx": i,
                        "time": int(ts_arr[prot_idx]),
                        "confirm_time": int(ts_arr[i]),
                        "price": float(lows[prot_idx]),
                        "tag": "Protected Low",
                        "side": "low",
                    })

                imp_start = max(2, last_sl_idx)
                has_bull_fvg = any(
                    float(lows[k]) > float(highs[k - 2]) and float(closes[k - 1]) > float(opens[k - 1])
                    for k in range(imp_start, i + 1)
                )
                if has_bull_fvg:
                    d_idx = max(0, last_sl_idx)
                    for k in range(i - 1, max(-1, d_idx - 1), -1):
                        if closes[k] < opens[k]:
                            d_idx = k
                            break
                    ob_tier = "EXTREME_ORIGIN" if (ev_type == "CHoCH" or prev_bias_local != 1 or abs(d_idx - last_sl_idx) <= 2) else "DECISIONAL"
                    z_new = {
                        "idx": i,
                        "ob_idx": d_idx,
                        "t1": int(ts_arr[d_idx]),
                        "top": float(highs[d_idx]),
                        "bottom": float(lows[d_idx]),
                        "dir": "DEMAND",
                        "tier": ob_tier,
                        "structure_event": ev_type,
                        "fvg_confirmed": True,
                        "mitigated": False,
                        "mitigated_idx": None,
                        "mitigated_time": None,
                        "status": "UNMITIGATED",
                    }
                    sd_zones.append(z_new)
                    active_zones.append(z_new)

                    # Arm Step-2 Market Shift Scalper zone retest (5m LTF zone retest after sweep+body-close shift)
                    pending_shift = {
                        "dir": "LONG",
                        "shift_idx": i,
                        "expire_idx": i + 10,
                        "zone_top": float(highs[d_idx]),
                        "zone_bot": float(lows[prot_idx]),
                        "label": "Market Shift",
                    }
                phases[i] = "Reversal" if ev_type == "CHoCH" else "Expansion"

            elif c < last_sl_px and c_prev >= last_sl_px:
                ev_type = "CHoCH" if trend_bias == 1 else "BOS"
                prev_bias_local = trend_bias
                trend_bias = -1
                events.append({
                    "idx": i,
                    "t1": int(ts_arr[last_sl_idx]),
                    "t2": int(ts_arr[i]),
                    "price": last_sl_px,
                    "type": ev_type,
                    "tier": "INTERNAL",
                    "dir": "BEAR",
                })
                sw_slice_idx = max(0, last_sh_idx)
                win_start = max(0, min(sw_slice_idx, i - 6))
                prot_rel = int(np.argmax(highs[win_start : i + 1]))
                prot_idx = win_start + prot_rel
                if np.any(bear_sw_col[win_start : i + 1]) or np.any(int_sw_bear[win_start : i + 1]) or ev_type == "CHoCH":
                    protected_levels.append({
                        "idx": i,
                        "time": int(ts_arr[prot_idx]),
                        "confirm_time": int(ts_arr[i]),
                        "price": float(highs[prot_idx]),
                        "tag": "Protected High",
                        "side": "high",
                    })

                imp_start = max(2, last_sh_idx)
                has_bear_fvg = any(
                    float(highs[k]) < float(lows[k - 2]) and float(closes[k - 1]) < float(opens[k - 1])
                    for k in range(imp_start, i + 1)
                )
                if has_bear_fvg:
                    s_idx = max(0, last_sh_idx)
                    for k in range(i - 1, max(-1, s_idx - 1), -1):
                        if closes[k] > opens[k]:
                            s_idx = k
                            break
                    ob_tier = "EXTREME_ORIGIN" if (ev_type == "CHoCH" or prev_bias_local != -1 or abs(s_idx - last_sh_idx) <= 2) else "DECISIONAL"
                    z_new = {
                        "idx": i,
                        "ob_idx": s_idx,
                        "t1": int(ts_arr[s_idx]),
                        "top": float(highs[s_idx]),
                        "bottom": float(lows[s_idx]),
                        "dir": "SUPPLY",
                        "tier": ob_tier,
                        "structure_event": ev_type,
                        "fvg_confirmed": True,
                        "mitigated": False,
                        "mitigated_idx": None,
                        "mitigated_time": None,
                        "status": "UNMITIGATED",
                    }
                    sd_zones.append(z_new)
                    active_zones.append(z_new)

                    pending_shift = {
                        "dir": "SHORT",
                        "shift_idx": i,
                        "expire_idx": i + 10,
                        "zone_top": float(highs[prot_idx]),
                        "zone_bot": float(lows[s_idx]),
                        "label": "Market Shift",
                    }
                phases[i] = "Reversal" if ev_type == "CHoCH" else "Expansion"
            else:
                if adx_v < 18.0:
                    phases[i] = "Consolidation"
                elif (trend_bias == 1 and c < c_prev) or (trend_bias == -1 and c > c_prev):
                    phases[i] = "Retracement"
                else:
                    phases[i] = "Expansion"

            # Check Step-3 Market Shift 5m/LTF Zone Retest
            if pending_shift is not None and i > pending_shift["shift_idx"]:
                if i > pending_shift["expire_idx"]:
                    pending_shift = None
                else:
                    tol_ms = 0.25 * atr_i
                    if pending_shift["dir"] == "LONG":
                        if lows[i] <= pending_shift["zone_top"] + tol_ms and c >= pending_shift["zone_bot"] and c > opens[i]:
                            shift_setups.append({
                                "idx": i,
                                "time": int(ts_arr[i]),
                                "side": "LONG",
                                "stop": pending_shift["zone_bot"] - 0.25 * atr_i,
                                "zone_top": pending_shift["zone_top"],
                                "zone_bot": pending_shift["zone_bot"],
                            })
                            pending_shift = None
                    else:
                        if highs[i] >= pending_shift["zone_bot"] - tol_ms and c <= pending_shift["zone_top"] and c < opens[i]:
                            shift_setups.append({
                                "idx": i,
                                "time": int(ts_arr[i]),
                                "side": "SHORT",
                                "stop": pending_shift["zone_top"] + 0.25 * atr_i,
                                "zone_top": pending_shift["zone_top"],
                                "zone_bot": pending_shift["zone_bot"],
                            })
                            pending_shift = None

            # Check single-touch mitigation of unmitigated active zones
            if active_zones:
                low_i = float(lows[i])
                high_i = float(highs[i])
                still_active: List[Dict[str, Any]] = []
                for z in active_zones:
                    if z["idx"] >= i:
                        still_active.append(z)
                    elif z["dir"] == "DEMAND" and low_i <= z["top"]:
                        z["mitigated"] = True
                        z["mitigated_idx"] = i
                        z["mitigated_time"] = int(ts_arr[i])
                        z["status"] = "MITIGATED"
                    elif z["dir"] == "SUPPLY" and high_i >= z["bottom"]:
                        z["mitigated"] = True
                        z["mitigated_idx"] = i
                        z["mitigated_time"] = int(ts_arr[i])
                        z["status"] = "MITIGATED"
                    else:
                        still_active.append(z)
                active_zones = still_active

        return {
            "events": events,
            "ext_events": ext_events,
            "zones": sd_zones,
            "active_zones": active_zones,
            "phases": phases,
            "swing_tags": swing_tags,
            "protected_levels": protected_levels,
            "shift_setups": shift_setups,
            "trend_bias": trend_bias,
            "ext_bias": ext_bias,
        }

    def prepare_context(self, df_feat: pd.DataFrame) -> Any:
        if df_feat.empty or len(df_feat) < 60:
            return None
        return {
            "struct": self._analyze_structure(df_feat),
            "alpha_cache": AlphaColumnCache(df_feat),
        }

    def _build_cascade_targets(
        self,
        *,
        side: str,
        entry: float,
        sw_pool: float,
        asia_pool: float,
        ext_pool: float,
        pd_pool: float,
    ) -> List[Dict[str, Any]]:
        """Project sequential liquidity targets: Internal Inducement -> Secondary Internal -> External Swing."""
        raw: List[tuple[str, float]] = []
        if side == "LONG":
            candidates = [("Internal Inducement", sw_pool), ("Secondary Internal", asia_pool), ("External Swing", ext_pool), ("External Swing", pd_pool)]
            ordered = sorted(
                [(lbl, float(v)) for lbl, v in candidates if np.isfinite(v) and float(v) > entry],
                key=lambda x: x[1],
            )
        else:
            candidates = [("Internal Inducement", sw_pool), ("Secondary Internal", asia_pool), ("External Swing", ext_pool), ("External Swing", pd_pool)]
            ordered = sorted(
                [(lbl, float(v)) for lbl, v in candidates if np.isfinite(v) and float(v) < entry],
                key=lambda x: x[1],
                reverse=True,
            )
        labels = ("Internal Inducement", "Secondary Internal", "External Swing")
        out: List[Dict[str, Any]] = []
        seen_px: set = set()
        for _, px in ordered:
            r_px = round(px, 4)
            if any(abs(r_px - sp) / max(entry, 1e-9) < 0.001 for sp in seen_px):
                continue
            seen_px.add(r_px)
            stage_lbl = labels[min(len(out), len(labels) - 1)]
            out.append({"stage": stage_lbl, "price": r_px})
            if len(out) >= 3:
                break
        return out

    def generate_signals(
        self, df_feat: pd.DataFrame, context: Optional[Any] = None
    ) -> List[TradeSignal]:
        if df_feat.empty or len(df_feat) < 60:
            return []

        mods = self.modules
        if not any(mods.values()):
            return []

        ctx = context if isinstance(context, dict) else self.prepare_context(df_feat)
        if ctx is None:
            return []
        struct = ctx["struct"]
        events = struct["events"]
        zones = struct["zones"]
        phases = struct["phases"]
        shift_setups_by_idx = {s["idx"]: s for s in (struct.get("shift_setups") or [])}

        opens = df_feat["open"].to_numpy(dtype=float)
        highs = df_feat["high"].to_numpy(dtype=float)
        lows = df_feat["low"].to_numpy(dtype=float)
        closes = df_feat["close"].to_numpy(dtype=float)
        atrs = np.where(
            np.isfinite(df_feat["atr_14"].to_numpy(dtype=float)) & (df_feat["atr_14"].to_numpy(dtype=float) > 0),
            df_feat["atr_14"].to_numpy(dtype=float),
            np.maximum(closes * 0.005, 1e-4),
        )
        adx_arr = df_feat["adx_14"].to_numpy(dtype=float) if "adx_14" in df_feat.columns else np.full(len(df_feat), 20.0)
        log_vr = np.nan_to_num(df_feat["log_vol_ratio"].to_numpy(dtype=float), nan=0.0) if "log_vol_ratio" in df_feat.columns else np.zeros(len(df_feat))
        ext_hi = df_feat["external_high"].to_numpy(dtype=float) if "external_high" in df_feat.columns else np.full(len(df_feat), np.nan)
        ext_lo = df_feat["external_low"].to_numpy(dtype=float) if "external_low" in df_feat.columns else np.full(len(df_feat), np.nan)
        sw_hi = df_feat["swing_high_20"].to_numpy(dtype=float) if "swing_high_20" in df_feat.columns else np.full(len(df_feat), np.nan)
        sw_lo = df_feat["swing_low_20"].to_numpy(dtype=float) if "swing_low_20" in df_feat.columns else np.full(len(df_feat), np.nan)
        asia_hi = df_feat["asia_high"].to_numpy(dtype=float) if "asia_high" in df_feat.columns else np.full(len(df_feat), np.nan)
        asia_lo = df_feat["asia_low"].to_numpy(dtype=float) if "asia_low" in df_feat.columns else np.full(len(df_feat), np.nan)
        pdh_arr = df_feat["pdh"].to_numpy(dtype=float) if "pdh" in df_feat.columns else np.full(len(df_feat), np.nan)
        pdl_arr = df_feat["pdl"].to_numpy(dtype=float) if "pdl" in df_feat.columns else np.full(len(df_feat), np.nan)
        h1_arr = df_feat["h1_bias"].astype(str).to_numpy() if "h1_bias" in df_feat.columns else np.full(len(df_feat), "NEUTRAL", dtype=object)
        h4_arr = df_feat["h4_bias"].astype(str).to_numpy() if "h4_bias" in df_feat.columns else np.full(len(df_feat), "NEUTRAL", dtype=object)
        d1_arr = df_feat["daily_bias"].astype(str).to_numpy() if "daily_bias" in df_feat.columns else np.full(len(df_feat), "NEUTRAL", dtype=object)
        m15_arr = df_feat["m15_bias"].astype(str).to_numpy() if "m15_bias" in df_feat.columns else np.full(len(df_feat), "NEUTRAL", dtype=object)
        bull_disp = df_feat["bull_displacement"].to_numpy(dtype=bool) if "bull_displacement" in df_feat.columns else np.zeros(len(df_feat), dtype=bool)
        bear_disp = df_feat["bear_displacement"].to_numpy(dtype=bool) if "bear_displacement" in df_feat.columns else np.zeros(len(df_feat), dtype=bool)
        bull_fvg_arr = df_feat["bull_fvg"].to_numpy(dtype=bool) if "bull_fvg" in df_feat.columns else np.zeros(len(df_feat), dtype=bool)
        bear_fvg_arr = df_feat["bear_fvg"].to_numpy(dtype=bool) if "bear_fvg" in df_feat.columns else np.zeros(len(df_feat), dtype=bool)
        bull_sw = df_feat["bull_sweep"].to_numpy(dtype=bool) if "bull_sweep" in df_feat.columns else np.zeros(len(df_feat), dtype=bool)
        bear_sw = df_feat["bear_sweep"].to_numpy(dtype=bool) if "bear_sweep" in df_feat.columns else np.zeros(len(df_feat), dtype=bool)
        london_sw = df_feat["london_sweep_state"].astype(str).to_numpy() if "london_sweep_state" in df_feat.columns else np.full(len(df_feat), "UNSWEPT", dtype=object)
        ts_arr = df_feat.index.to_numpy(dtype=np.int64)
        sessions = df_feat["session"].astype(str).to_numpy()
        res = infer_resolution_from_df(df_feat)

        from backend.indicators import compute_causal_bos_and_order_blocks

        ob_pd_ctx = compute_causal_bos_and_order_blocks(
            df_feat,
            swing_lookback=self.swing_lookback,
            impulse_lookback=max(10, self.swing_lookback * 2),
        )
        eq_series = ob_pd_ctx.get("equilibrium", [])
        sh_series = ob_pd_ctx.get("swing_high", [])
        sl_series = ob_pd_ctx.get("swing_low", [])

        event_by_idx = {e["idx"]: e for e in events}
        all_dem = [z for z in zones if z["dir"] == "DEMAND"]
        all_sup = [z for z in zones if z["dir"] == "SUPPLY"]
        dem_ptr = 0
        sup_ptr = 0
        len_dem = len(all_dem)
        len_sup = len(all_sup)
        alpha_cache: AlphaColumnCache = ctx["alpha_cache"]

        signals: List[TradeSignal] = []
        last_pos: Optional[int] = None

        run_ms_or_ob = mods["market_structure"] or mods["order_blocks_pd"]
        for i in range(60, len(df_feat)):
            while dem_ptr < len_dem and all_dem[dem_ptr]["idx"] < i:
                dem_ptr += 1
            while sup_ptr < len_sup and all_sup[sup_ptr]["idx"] < i:
                sup_ptr += 1

            if last_pos is not None and (i - last_pos) < self.cooldown_bars:
                continue
            atr = float(atrs[i])
            if not np.isfinite(atr) or atr <= 0:
                continue

            ts = int(ts_arr[i])
            entry = float(closes[i])
            sess = str(sessions[i])
            phase = phases[i]
            adx_i = float(adx_arr[i]) if np.isfinite(adx_arr[i]) else 20.0
            vr_i = float(np.exp(np.clip(log_vr[i], -2.0, 2.5)))
            eq_val = eq_series[i] if i < len(eq_series) else None
            ev = event_by_idx.get(i)
            ms_hit = shift_setups_by_idx.get(i) if mods["market_shift_scalper"] else None

            # DLC Mechanical System trigger (Asia/PDH/PDL sweep + displacement in active London/NY session)
            dlc_side: Optional[str] = None
            if mods["dlc_mechanical"] and sess in ("LONDON", "NY_OVERLAP"):
                if (
                    (np.isfinite(asia_lo[i]) and lows[i] < asia_lo[i] and entry > asia_lo[i])
                    or (london_sw[i] == "SWEPT_LOW_ONLY" and bull_disp[i])
                ) and entry > opens[i]:
                    dlc_side = "LONG"
                elif (
                    (np.isfinite(asia_hi[i]) and highs[i] > asia_hi[i] and entry < asia_hi[i])
                    or (london_sw[i] == "SWEPT_HIGH_ONLY" and bear_disp[i])
                ) and entry < opens[i]:
                    dlc_side = "SHORT"

            # Liquidity Targeting sweep+reclaim setup
            liq_side: Optional[str] = None
            if mods["liquidity_targeting"]:
                if bull_sw[i] and entry > opens[i]:
                    liq_side = "LONG"
                elif bear_sw[i] and entry < opens[i]:
                    liq_side = "SHORT"

            active_demand = [z for z in all_dem[:dem_ptr] if z["mitigated_idx"] is None or z["mitigated_idx"] >= i][-2:]
            active_supply = [z for z in all_sup[:sup_ptr] if z["mitigated_idx"] is None or z["mitigated_idx"] >= i][-2:]

            # Exact + ATR-elastic zone pullback check via adaptive_brain
            exact_dem = any(lows[i] <= z["top"] and entry > z["bottom"] and entry > opens[i] for z in active_demand)
            elastic_dem = False
            if not exact_dem and active_demand and entry > opens[i]:
                top_z = active_demand[-1]
                prox = atr_elastic_proximity(lows[i], top_z["bottom"], top_z["top"], atr, 0.25)
                elastic_dem = bool(prox["near_or_inside"])

            exact_sup = any(highs[i] >= z["bottom"] and entry < z["top"] and entry < opens[i] for z in active_supply)
            elastic_sup = False
            if not exact_sup and active_supply and entry < opens[i]:
                top_z = active_supply[-1]
                prox = atr_elastic_proximity(highs[i], top_z["bottom"], top_z["top"], atr, 0.25)
                elastic_sup = bool(prox["near_or_inside"])

            bull_concept = score_5pillar_concept_alignment(
                side="LONG",
                close=entry,
                atr=atr,
                h1_bias=str(h1_arr[i]),
                h4_bias=str(h4_arr[i]),
                daily_bias=str(d1_arr[i]),
                m15_bias=str(m15_arr[i]),
                equilibrium=float(eq_val) if eq_val is not None else None,
                poi_low=active_demand[-1]["bottom"] if active_demand else None,
                poi_high=active_demand[-1]["top"] if active_demand else None,
                has_sweep=bool(bull_sw[i]),
                elastic_sweep=bool(elastic_dem),
                has_market_shift=bool((ev and ev["dir"] == "BULL") or (ms_hit and ms_hit["side"] == "LONG")),
                has_displacement=bool(bull_disp[i]),
                has_fvg=bool(bull_fvg_arr[i]),
                vol_ratio=vr_i,
                adx_14=adx_i,
                threshold_pct=72.0,
            )
            bear_concept = score_5pillar_concept_alignment(
                side="SHORT",
                close=entry,
                atr=atr,
                h1_bias=str(h1_arr[i]),
                h4_bias=str(h4_arr[i]),
                daily_bias=str(d1_arr[i]),
                m15_bias=str(m15_arr[i]),
                equilibrium=float(eq_val) if eq_val is not None else None,
                poi_low=active_supply[-1]["bottom"] if active_supply else None,
                poi_high=active_supply[-1]["top"] if active_supply else None,
                has_sweep=bool(bear_sw[i]),
                elastic_sweep=bool(elastic_sup),
                has_market_shift=bool((ev and ev["dir"] == "BEAR") or (ms_hit and ms_hit["side"] == "SHORT")),
                has_displacement=bool(bear_disp[i]),
                has_fvg=bool(bear_fvg_arr[i]),
                vol_ratio=vr_i,
                adx_14=adx_i,
                threshold_pct=72.0,
            )

            bull_trigger = (
                (run_ms_or_ob and (exact_dem or (elastic_dem and bull_concept["passes"]) or (ev and ev["dir"] == "BULL" and ev["type"] == "CHoCH")))
                or (ms_hit is not None and ms_hit["side"] == "LONG")
                or (dlc_side == "LONG")
                or (liq_side == "LONG" and bull_concept["passes"])
            )
            bear_trigger = (
                (run_ms_or_ob and (exact_sup or (elastic_sup and bear_concept["passes"]) or (ev and ev["dir"] == "BEAR" and ev["type"] == "CHoCH")))
                or (ms_hit is not None and ms_hit["side"] == "SHORT")
                or (dlc_side == "SHORT")
                or (liq_side == "SHORT" and bear_concept["passes"])
            )

            if bull_trigger:
                zone_bottom = (
                    active_demand[-1]["bottom"]
                    if (exact_dem or elastic_dem) and active_demand
                    else (ms_hit["stop"] if ms_hit and ms_hit["side"] == "LONG" else float(lows[max(0, i - 3) : i + 1].min()))
                )
                cascade = self._build_cascade_targets(
                    side="LONG", entry=entry, sw_pool=sw_hi[i], asia_pool=asia_hi[i], ext_pool=ext_hi[i], pd_pool=pdh_arr[i]
                ) if mods["liquidity_targeting"] else []
                ext_targs = tuple(c_item["price"] for c_item in cascade) if cascade else (ext_hi[i], pdh_arr[i])
                tiers = compute_dynamic_sl_tp_tiers(
                    entry=entry,
                    side="LONG",
                    atr=atr,
                    structural_stop=zone_bottom,
                    atr_sl_mult=self.atr_sl_mult,
                    internal_pools=(sw_hi[i], asia_hi[i]),
                    session_pools=(asia_hi[i], pdh_arr[i]),
                    external_pools=ext_targs,
                    adx_14=adx_i,
                    htf_aligned=(str(h1_arr[i]).upper() == "BULLISH"),
                    resolution=res,
                )
                if tiers is not None:
                    if ms_hit and ms_hit["side"] == "LONG":
                        label = "Market Shift Scalper"
                    elif dlc_side == "LONG":
                        label = "DLC Mechanical Long"
                    elif exact_dem:
                        label = "Demand Pullback"
                    elif elastic_dem:
                        label = "Adaptive Demand Entry"
                    elif liq_side == "LONG":
                        label = "Liquidity Sweep Target"
                    else:
                        label = "Bullish CHoCH"
                    rsn = f"Brad Goh {label} ({phase})"
                    a_score, a_sum = alpha_cache.score(i, "LONG", rsn)
                    signals.append(
                        TradeSignal(
                            timestamp=ts,
                            datetime=datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
                            side="LONG",
                            entry_price=round(entry, 4),
                            stop_loss=tiers["stop_loss"],
                            take_profit=tiers["take_profit"],
                            contracts=1,
                            risk_reward=tiers["realized_rr"],
                            session=sess,
                            reason=rsn,
                            strategy=self.name,
                            alpha_score=a_score,
                            human_summary=a_sum,
                            metadata={
                                "tp1_price": tiers["tp1_price"],
                                "tp1_rr": tiers["tp1_rr"],
                                "tp2_price": tiers["tp2_price"],
                                "tp2_rr": tiers["tp2_rr"],
                                "tp3_price": tiers["tp3_price"],
                                "tp3_rr": tiers["tp3_rr"],
                                "trailing_rule": tiers["trailing_rule"],
                                "concept_score_pct": bull_concept["concept_score_pct"],
                                "concept_pillars": bull_concept["pillars"],
                                "adaptive_execution": bool(elastic_dem and not exact_dem),
                                "liquidity_cascade": cascade,
                            },
                        )
                    )
                    last_pos = i
                    continue

            if bear_trigger:
                zone_top = (
                    active_supply[-1]["top"]
                    if (exact_sup or elastic_sup) and active_supply
                    else (ms_hit["stop"] if ms_hit and ms_hit["side"] == "SHORT" else float(highs[max(0, i - 3) : i + 1].max()))
                )
                cascade = self._build_cascade_targets(
                    side="SHORT", entry=entry, sw_pool=sw_lo[i], asia_pool=asia_lo[i], ext_pool=ext_lo[i], pd_pool=pdl_arr[i]
                ) if mods["liquidity_targeting"] else []
                ext_targs = tuple(c_item["price"] for c_item in cascade) if cascade else (ext_lo[i], pdl_arr[i])
                tiers = compute_dynamic_sl_tp_tiers(
                    entry=entry,
                    side="SHORT",
                    atr=atr,
                    structural_stop=zone_top,
                    atr_sl_mult=self.atr_sl_mult,
                    internal_pools=(sw_lo[i], asia_lo[i]),
                    session_pools=(asia_lo[i], pdl_arr[i]),
                    external_pools=ext_targs,
                    adx_14=adx_i,
                    htf_aligned=(str(h1_arr[i]).upper() == "BEARISH"),
                    resolution=res,
                )
                if tiers is not None:
                    if ms_hit and ms_hit["side"] == "SHORT":
                        label = "Market Shift Scalper"
                    elif dlc_side == "SHORT":
                        label = "DLC Mechanical Short"
                    elif exact_sup:
                        label = "Supply Pullback"
                    elif elastic_sup:
                        label = "Adaptive Supply Entry"
                    elif liq_side == "SHORT":
                        label = "Liquidity Sweep Target"
                    else:
                        label = "Bearish CHoCH"
                    rsn = f"Brad Goh {label} ({phase})"
                    a_score, a_sum = alpha_cache.score(i, "SHORT", rsn)
                    signals.append(
                        TradeSignal(
                            timestamp=ts,
                            datetime=datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
                            side="SHORT",
                            entry_price=round(entry, 4),
                            stop_loss=tiers["stop_loss"],
                            take_profit=tiers["take_profit"],
                            contracts=1,
                            risk_reward=tiers["realized_rr"],
                            session=sess,
                            reason=rsn,
                            strategy=self.name,
                            alpha_score=a_score,
                            human_summary=a_sum,
                            metadata={
                                "tp1_price": tiers["tp1_price"],
                                "tp1_rr": tiers["tp1_rr"],
                                "tp2_price": tiers["tp2_price"],
                                "tp2_rr": tiers["tp2_rr"],
                                "tp3_price": tiers["tp3_price"],
                                "tp3_rr": tiers["tp3_rr"],
                                "trailing_rule": tiers["trailing_rule"],
                                "concept_score_pct": bear_concept["concept_score_pct"],
                                "concept_pillars": bear_concept["pillars"],
                                "adaptive_execution": bool(elastic_sup and not exact_sup),
                                "liquidity_cascade": cascade,
                            },
                        )
                    )
                    last_pos = i

        # Optionally include CRT module signals under Brad Goh Suite (pre-shielded; shielded once below)
        if mods["crt"]:
            try:
                crt_sigs = CRTStrategy(entry_mode=self.entry_mode)._scan_crt(df_feat)["signals"]
                existing_ts = {s.timestamp for s in signals}
                for cs in crt_sigs:
                    if all(abs(cs.timestamp - ets) >= 1800 for ets in existing_ts):
                        signals.append(_dc_replace(cs, strategy=self.name) if is_dataclass(cs) else cs)
                signals.sort(key=lambda s: int(s.timestamp))
            except Exception:
                pass

        ts_idx_map = {int(t): idx for idx, t in enumerate(ob_pd_ctx.get("times", []))}
        gated_signals: List[TradeSignal] = []
        enforce_pd = bool(mods["order_blocks_pd"])
        for s in signals:
            s_idx = ts_idx_map.get(int(getattr(s, "timestamp", 0)))
            if s_idx is not None and s_idx < len(eq_series):
                eq_val = eq_series[s_idx]
                sh_val = sh_series[s_idx] if s_idx < len(sh_series) else None
                sl_val = sl_series[s_idx] if s_idx < len(sl_series) else None
                entry_px = float(getattr(s, "entry_price", 0.0))
                side_up = str(getattr(s, "side", "")).upper()
                if enforce_pd and eq_val is not None:
                    if side_up == "LONG" and entry_px > float(eq_val):
                        continue
                    if side_up == "SHORT" and entry_px < float(eq_val):
                        continue
                meta = dict(getattr(s, "metadata", None) or {})
                meta["bos_equilibrium"] = eq_val
                meta["bos_swing_high"] = sh_val
                meta["bos_swing_low"] = sl_val
                meta["pd_zone"] = "DISCOUNT" if (eq_val is not None and entry_px <= float(eq_val)) else "PREMIUM"
                meta["entry_mode"] = self.entry_mode
                meta["active_modules"] = [k for k, v in mods.items() if v]
                s = _dc_replace(s, metadata=meta) if is_dataclass(s) else s
            gated_signals.append(s)

        sym_attr = str(getattr(df_feat, "attrs", {}).get("symbol", "ETHUSD"))
        protected = apply_whale_trap_filter_and_shield(
            gated_signals,
            df_feat,
            symbol=sym_attr,
            entry_mode=self.entry_mode,
        )
        return [s for s in protected if float(getattr(s, "risk_reward", 0.0)) >= 1.2]

    def get_chart_overlays(self, df_feat: pd.DataFrame) -> Dict[str, Any]:
        if df_feat.empty or len(df_feat) < 30:
            return {"lines": [], "zones": [], "markers": []}

        mods = self.modules
        if not any(mods.values()):
            return {"lines": [], "zones": [], "markers": []}

        from backend.indicators import compute_causal_bos_and_order_blocks

        struct = self._analyze_structure(df_feat)
        ob_pd_ctx = compute_causal_bos_and_order_blocks(
            df_feat,
            swing_lookback=self.swing_lookback,
            impulse_lookback=max(10, self.swing_lookback * 2),
        )
        first_ts = int(df_feat.index[0])
        last_ts = int(df_feat.index[-1])

        lines: List[Dict[str, Any]] = []
        zones: List[Dict[str, Any]] = []
        markers: List[Dict[str, Any]] = []

        if mods["market_structure"]:
            for idx, ev in enumerate(struct["events"][-10:]):
                lines.append({
                    "id": f"bg_{ev['type']}_{idx}",
                    "p1": {"time": ev["t1"], "price": round(ev["price"], 4)},
                    "p2": {"time": ev["t2"], "price": round(ev["price"], 4)},
                    "color": "#059669" if ev["dir"] == "BULL" else "#DC2626",
                    "style": "solid" if ev["type"] == "CHoCH" else "dashed",
                    "label": f"INT {ev['type']}",
                })
            for idx, ev in enumerate((struct.get("ext_events") or [])[-6:]):
                lines.append({
                    "id": f"bg_ext_{ev['type']}_{idx}",
                    "p1": {"time": ev["t1"], "price": round(ev["price"], 4)},
                    "p2": {"time": ev["t2"], "price": round(ev["price"], 4)},
                    "color": "#10B981" if ev["dir"] == "BULL" else "#F43F5E",
                    "style": "solid",
                    "label": f"EXT {ev['type']}",
                })
            for tag in struct["swing_tags"][-10:]:
                markers.append({
                    "time": tag["time"],
                    "position": "aboveBar" if tag["side"] == "high" else "belowBar",
                    "color": "#059669" if "Strong" in tag["tag"] else "#6B7280",
                    "shape": "square",
                    "text": tag["tag"],
                    "price": round(float(tag["price"]), 4) if tag.get("price") is not None else None,
                    "detail": f"{tag['tag']} structural swing pivot",
                })

        if mods["liquidity_targeting"]:
            for pl in (struct.get("protected_levels") or [])[-8:]:
                is_low = pl["side"] == "low"
                markers.append({
                    "time": pl["time"],
                    "position": "belowBar" if is_low else "aboveBar",
                    "color": "#0EA5E9",
                    "shape": "arrowUp" if is_low else "arrowDown",
                    "text": pl["tag"],
                    "price": round(float(pl["price"]), 4),
                    "confirm_time": int(pl.get("confirm_time") or pl["time"]),
                    "detail": f"{pl['tag']} (Post-Sweep + Body-Close BOS)",
                })

        if mods["market_shift_scalper"]:
            for ms in (struct.get("shift_setups") or [])[-6:]:
                is_bull = ms["side"] == "LONG"
                markers.append({
                    "time": ms["time"],
                    "position": "belowBar" if is_bull else "aboveBar",
                    "color": "#F59E0B",
                    "shape": "arrowUp" if is_bull else "arrowDown",
                    "text": "MS Entry",
                    "price": round(float(ms.get("zone_top") if is_bull else ms.get("zone_bot")), 4) if ms.get("zone_top") is not None else None,
                    "detail": f"Market Shift {ms['side']} zone retest (${ms.get('zone_bot', 0):.2f}–${ms.get('zone_top', 0):.2f})",
                })

        if mods["order_blocks_pd"]:
            cur_pd = ob_pd_ctx.get("current_pd", {})
            if cur_pd and cur_pd.get("equilibrium"):
                lines.append({
                    "id": "bg_pd_equilibrium",
                    "p1": {"time": first_ts, "price": round(float(cur_pd["equilibrium"]), 4)},
                    "p2": {"time": last_ts, "price": round(float(cur_pd["equilibrium"]), 4)},
                    "color": "#38bdf8",
                    "style": "dashed",
                    "label": f"50% EQ ({cur_pd.get('zone', 'EQ')})",
                })

            unmitigated = [z for z in struct["zones"] if not z["mitigated"]][-6:]
            mitigated_recent = [z for z in struct["zones"] if z["mitigated"]][-4:]
            for idx, z in enumerate(unmitigated):
                tier_tag = "Origin" if z.get("tier") == "EXTREME_ORIGIN" else "Decisional"
                zones.append({
                    "id": f"bg_sd_unmit_{idx}_{z['t1']}",
                    "t1": z["t1"],
                    "t2": last_ts,
                    "top": round(z["top"], 4),
                    "bottom": round(z["bottom"], 4),
                    "color": "rgba(16, 185, 129, 0.18)" if z["dir"] == "DEMAND" else "rgba(244, 63, 94, 0.18)",
                    "label": f"{tier_tag} {z['dir']} OB ({z.get('structure_event', 'BOS')}+FVG)",
                    "mitigated": False,
                    "tier": z.get("tier", "EXTREME_ORIGIN"),
                })
            for idx, z in enumerate(mitigated_recent):
                zones.append({
                    "id": f"bg_sd_mit_{idx}_{z['t1']}",
                    "t1": z["t1"],
                    "t2": int(z.get("mitigated_time") or last_ts),
                    "top": round(z["top"], 4),
                    "bottom": round(z["bottom"], 4),
                    "color": "rgba(148, 163, 184, 0.14)",
                    "label": f"{z['dir']} OB [Mitigated]",
                    "mitigated": True,
                    "tier": z.get("tier", "DECISIONAL"),
                })

        if mods["crt"]:
            try:
                crt_ov = CRTStrategy(entry_mode=self.entry_mode).get_chart_overlays(df_feat)
                lines.extend(crt_ov.get("lines") or [])
                zones.extend(crt_ov.get("zones") or [])
                markers.extend(crt_ov.get("markers") or [])
            except Exception:
                pass

        return {"lines": lines, "zones": zones, "markers": markers}
