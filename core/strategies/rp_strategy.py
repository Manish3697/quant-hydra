"""
Quant Hydra — core/strategies/rp_strategy.py
==============================================
Strategy 1: Upgraded RP & ORB Liquidity Sweep (15m Both-Side Sweeps + Strict 1H Close Gate).

Mechanics (Zero Look-Ahead Bias):
    • HTF Directional Bias Filter: Evaluates causal 1H & 4H swing trend (HH/HL vs LH/LL)
      and classifies setups as `WITH-TREND (1.0x Risk)` or `COUNTER-TREND (0.5x Risk)`.
    • Session Liquidity Window Gate: Flags pre-14:00 IST ranges cleanly as
      `Asian Range Reference` and enforces active RP sweep entries from 14:00 IST onward
      (London Killzone + NY Overlap).
    • 15-Minute Both-Side Liquidity Sweep Detection:
        Runs sweep detection on 15m bars (even when viewed on 5m/1m charts) and explicitly
        marks BOTH sides (`RP High` above range/session/swing high and `RP Low` below
        range/session/swing low) independently so double-sweep range expansions stay mapped.
    • Strict 1-Hour (1H) Candle Close Confirmation Gate:
        Blocks ALL RP trade entries until a completed 1-hour (1H) candle body closes
        confirming direction strictly AFTER the 15m sweep (`1H close > swept range/structure`
        for LONG after `RP Low`; `1H close < swept range/structure` for SHORT after `RP High`).
        Never triggers on intermediate 5m or 15m closes prior to 1H bar closure.
    • Stop-Loss & Overlays:
        SL is placed strictly beyond the marked 15m `RP Low` or `RP High` extreme.
        Emits `15m Sweep Marked · Awaiting 1H Close` live status metadata while pending 1H close.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from backend.whale_psychology import apply_whale_trap_filter_and_shield
from core.config import cfg
from core.strategies.base import (
    AlphaColumnCache,
    BaseStrategy,
    TradeSignal,
    compute_dynamic_sl_tp_tiers,
    infer_resolution_from_df,
)


class RPStrategy(BaseStrategy):
    name = "rp-strategy"
    display_name = "RP & ORB Liquidity Sweep"

    def __init__(
        self,
        orb_bars: Optional[int] = None,
        ist_focus_hour: Optional[int] = None,
        rr_ratio: Optional[float] = None,
        atr_sl_mult: Optional[float] = None,
        volume_spike_mult: Optional[float] = None,
        cooldown_bars: Optional[int] = None,
        entry_mode: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        sc = cfg.get("strategy", {}).get("rp_strategy", {})
        self.orb_bars = int(orb_bars if orb_bars is not None else sc.get("orb_bars", 4))
        self.ist_focus_hour = int(ist_focus_hour if ist_focus_hour is not None else sc.get("ist_focus_hour", 14))
        self.rr_ratio = float(rr_ratio if rr_ratio is not None else sc.get("rr_ratio", 2.5))
        self.atr_sl_mult = float(atr_sl_mult if atr_sl_mult is not None else sc.get("atr_sl_mult", 1.5))
        cfg_vol = float(sc.get("volume_spike_mult", 1.20))
        self.volume_spike_mult = float(volume_spike_mult if volume_spike_mult is not None else max(1.20, cfg_vol))
        self.cooldown_bars = int(cooldown_bars if cooldown_bars is not None else sc.get("cooldown_bars", 4))
        self.entry_mode = str(entry_mode if entry_mode is not None else sc.get("entry_mode", kwargs.get("entry_mode", "aggressive")))

    def _compute_orb_table(self, df_feat: pd.DataFrame) -> pd.DataFrame:
        """
        Compute causal ORB High/Low AND Pre-14:00 IST Asian Range Reference per IST day.
        Zero look-ahead: only accumulates completed/current bars causally within the IST day.
        """
        dt_utc = pd.Series(pd.to_datetime(df_feat.index, unit="s", utc=True), index=df_feat.index)
        dt_ist = dt_utc.dt.tz_convert("Asia/Kolkata")
        ist_day = dt_ist.dt.strftime("%Y-%m-%d")
        ist_hour = dt_ist.dt.hour
        ist_min = dt_ist.dt.minute

        london_open = (ist_hour == 12) | ((ist_hour == 13) & (ist_min < 30))
        n = len(df_feat)
        days_arr = ist_day.to_numpy()
        hours_arr = ist_hour.to_numpy(dtype=int)
        hi_arr = df_feat["high"].to_numpy(dtype=float)
        lo_arr = df_feat["low"].to_numpy(dtype=float)
        lon_arr = london_open.to_numpy(dtype=bool)

        orb_high = np.full(n, np.nan)
        orb_low = np.full(n, np.nan)
        asian_ref_high = np.full(n, np.nan)
        asian_ref_low = np.full(n, np.nan)
        is_asian_window = np.zeros(n, dtype=bool)

        cur_day = None
        cur_hi = -np.inf
        cur_lo = np.inf
        bar_in_orb = 0

        asia_hi = -np.inf
        asia_lo = np.inf

        for i in range(n):
            d = days_arr[i]
            hr = int(hours_arr[i])
            if d != cur_day:
                cur_day = d
                cur_hi = -np.inf
                cur_lo = np.inf
                bar_in_orb = 0
                asia_hi = -np.inf
                asia_lo = np.inf

            h_i = float(hi_arr[i])
            l_i = float(lo_arr[i])

            # Pre-14:00 IST window tracks Asian Range Reference (05:30–13:59 IST)
            if 5 <= hr < self.ist_focus_hour:
                is_asian_window[i] = True
                if h_i > asia_hi:
                    asia_hi = h_i
                if l_i < asia_lo:
                    asia_lo = l_i

            if np.isfinite(asia_hi) and np.isfinite(asia_lo):
                asian_ref_high[i] = asia_hi
                asian_ref_low[i] = asia_lo

            # ORB opening range on London open or first `orb_bars` of day
            if bar_in_orb < self.orb_bars:
                cur_hi = max(cur_hi, h_i)
                cur_lo = min(cur_lo, l_i)
                bar_in_orb += 1
            elif lon_arr[i] and bar_in_orb < self.orb_bars * 2:
                cur_hi = max(cur_hi, h_i)
                cur_lo = min(cur_lo, l_i)
                bar_in_orb += 1

            if bar_in_orb >= self.orb_bars:
                orb_high[i] = cur_hi
                orb_low[i] = cur_lo

        return pd.DataFrame(
            {
                "day": days_arr,
                "ist_hour": hours_arr,
                "orb_high": orb_high,
                "orb_low": orb_low,
                "asian_ref_high": asian_ref_high,
                "asian_ref_low": asian_ref_low,
                "is_asian_window": is_asian_window,
            },
            index=df_feat.index,
        )

    @staticmethod
    def _classify_htf_bias(side: str, h1_bias: str, h4_bias: str, daily_bias: str, close_px: float, ema50_px: float) -> Tuple[str, float]:
        """Classify HTF directional alignment into WITH-TREND (1.0x Risk) vs COUNTER-TREND (0.5x Risk)."""
        h1 = str(h1_bias or "NEUTRAL").upper()
        h4 = str(h4_bias or "NEUTRAL").upper()
        d1 = str(daily_bias or "NEUTRAL").upper()

        if side == "LONG":
            htf_aligned = (h1 == "BULLISH" and h4 == "BULLISH") or (
                (h1 == "BULLISH" or h4 == "BULLISH") and h1 != "BEARISH" and h4 != "BEARISH"
            )
            fallback_aligned = (h1 == "NEUTRAL" and h4 == "NEUTRAL" and (d1 == "BULLISH" or (np.isfinite(ema50_px) and close_px > ema50_px)))
        else:
            htf_aligned = (h1 == "BEARISH" and h4 == "BEARISH") or (
                (h1 == "BEARISH" or h4 == "BEARISH") and h1 != "BULLISH" and h4 != "BULLISH"
            )
            fallback_aligned = (h1 == "NEUTRAL" and h4 == "NEUTRAL" and (d1 == "BEARISH" or (np.isfinite(ema50_px) and close_px < ema50_px)))

        if htf_aligned or fallback_aligned:
            return "WITH-TREND (1.0x Risk)", 1.0
        return "COUNTER-TREND (0.5x Risk)", 0.5

    def _infer_step_seconds(self, df_feat: pd.DataFrame) -> int:
        attr_res = str((getattr(df_feat, "attrs", None) or {}).get("resolution") or "").strip().lower()
        res_map = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400, "1d": 86400}
        if attr_res in res_map:
            return res_map[attr_res]
        ts = df_feat.index.to_numpy(dtype=np.int64)
        if len(ts) > 1:
            diffs = np.diff(ts[: min(len(ts), 60)])
            pos = diffs[diffs > 0]
            if len(pos) > 0:
                return int(np.median(pos))
        return 900

    def _build_causal_15m_view(self, df_feat: pd.DataFrame, step_s: int) -> pd.DataFrame:
        """
        Provide closed 15m bars strictly causal up to df_feat end timestamp:
          - If df_feat is already 15m (`step_s == 900`), reuse it directly.
          - If an explicit cached `attrs['df_15m']` is present, merge its prefix strictly
            through the last 15m close of df_feat.
          - Otherwise aggregate sub-15m bars cleanly into completed 15m buckets (`(ts // 900) * 900`).
        """
        if step_s == 900:
            return df_feat

        ts_end = int(df_feat.index[-1])
        last_close_ts = ts_end + step_s
        attr_15m = (getattr(df_feat, "attrs", None) or {}).get("df_15m")
        if isinstance(attr_15m, pd.DataFrame) and not attr_15m.empty:
            m15_closed = attr_15m[attr_15m.index.to_numpy(dtype=np.int64) + 900 <= last_close_ts]
            if len(m15_closed) >= 25:
                return m15_closed

        if step_s > 900:
            # Already coarser than 15m without cached 15m Parquet -> scan bars directly
            return df_feat

        ts_arr = df_feat.index.to_numpy(dtype=np.int64)
        opens = df_feat["open"].to_numpy(dtype=float)
        highs = df_feat["high"].to_numpy(dtype=float)
        lows = df_feat["low"].to_numpy(dtype=float)
        closes = df_feat["close"].to_numpy(dtype=float)
        vols = df_feat["volume"].to_numpy(dtype=float) if "volume" in df_feat.columns else np.ones(len(df_feat))

        rows: List[Dict[str, Any]] = []
        cur_b: Optional[int] = None
        cur_o = cur_h = cur_l = cur_c = cur_v = 0.0
        for idx in range(len(ts_arr)):
            t = int(ts_arr[idx])
            b = (t // 900) * 900
            if cur_b is None or b != cur_b:
                cur_b = b
                cur_o = float(opens[idx])
                cur_h = float(highs[idx])
                cur_l = float(lows[idx])
                cur_c = float(closes[idx])
                cur_v = float(vols[idx])
            else:
                cur_h = max(cur_h, float(highs[idx]))
                cur_l = min(cur_l, float(lows[idx]))
                cur_c = float(closes[idx])
                cur_v += float(vols[idx])

            if (t + step_s) >= (b + 900):
                rows.append({
                    "time": cur_b,
                    "open": cur_o,
                    "high": cur_h,
                    "low": cur_l,
                    "close": cur_c,
                    "volume": cur_v,
                })

        if len(rows) < 25:
            return df_feat
        out_15 = pd.DataFrame(rows).set_index("time")
        out_15.index = pd.Index(out_15.index.to_numpy(dtype=np.int64), name="timestamp")
        return out_15

    def prepare_context(self, df_feat: pd.DataFrame) -> Any:
        if df_feat.empty or len(df_feat) < 35:
            return None

        step_s = self._infer_step_seconds(df_feat)
        orb = self._compute_orb_table(df_feat)
        opens = df_feat["open"].to_numpy(dtype=float)
        highs = df_feat["high"].to_numpy(dtype=float)
        lows = df_feat["low"].to_numpy(dtype=float)
        closes = df_feat["close"].to_numpy(dtype=float)
        vols = df_feat["volume"].to_numpy(dtype=float) if "volume" in df_feat.columns else np.ones(len(df_feat))
        vol_ma = pd.Series(vols, index=df_feat.index).rolling(20, min_periods=10).mean().to_numpy(dtype=float)

        orb_hi = orb["orb_high"].to_numpy(dtype=float)
        orb_lo = orb["orb_low"].to_numpy(dtype=float)
        asia_ref_hi = orb["asian_ref_high"].to_numpy(dtype=float)
        asia_ref_lo = orb["asian_ref_low"].to_numpy(dtype=float)
        ist_hours = orb["ist_hour"].to_numpy(dtype=int)

        sw_hi_20 = df_feat["swing_high_20"].to_numpy(dtype=float) if "swing_high_20" in df_feat.columns else pd.Series(highs, index=df_feat.index).rolling(20).max().shift(1).to_numpy()
        sw_lo_20 = df_feat["swing_low_20"].to_numpy(dtype=float) if "swing_low_20" in df_feat.columns else pd.Series(lows, index=df_feat.index).rolling(20).min().shift(1).to_numpy()
        bull_fvg_col = df_feat["bull_fvg"].to_numpy(dtype=bool) if "bull_fvg" in df_feat.columns else np.zeros(len(df_feat), dtype=bool)
        bear_fvg_col = df_feat["bear_fvg"].to_numpy(dtype=bool) if "bear_fvg" in df_feat.columns else np.zeros(len(df_feat), dtype=bool)
        bull_disp_col = df_feat["bull_displacement"].to_numpy(dtype=bool) if "bull_displacement" in df_feat.columns else np.zeros(len(df_feat), dtype=bool)
        bear_disp_col = df_feat["bear_displacement"].to_numpy(dtype=bool) if "bear_displacement" in df_feat.columns else np.zeros(len(df_feat), dtype=bool)

        atrs = df_feat["atr_14"].to_numpy(dtype=float)
        ema50 = df_feat["ema_50"].to_numpy(dtype=float) if "ema_50" in df_feat.columns else np.full(len(df_feat), np.nan)
        h1_arr = df_feat["h1_bias"].astype(str).to_numpy() if "h1_bias" in df_feat.columns else np.full(len(df_feat), "NEUTRAL", dtype=object)
        h4_arr = df_feat["h4_bias"].astype(str).to_numpy() if "h4_bias" in df_feat.columns else np.full(len(df_feat), "NEUTRAL", dtype=object)
        d1_arr = df_feat["daily_bias"].astype(str).to_numpy() if "daily_bias" in df_feat.columns else np.full(len(df_feat), "NEUTRAL", dtype=object)

        # ── 1) 15-Minute Both-Side Liquidity Sweep Detection (RP High & RP Low) ──
        df_15m = self._build_causal_15m_view(df_feat, step_s)
        m15_ts = df_15m.index.to_numpy(dtype=np.int64)
        m15_step = 900 if step_s <= 900 else step_s
        m15_orb = self._compute_orb_table(df_15m)
        m15_o = df_15m["open"].to_numpy(dtype=float)
        m15_h = df_15m["high"].to_numpy(dtype=float)
        m15_l = df_15m["low"].to_numpy(dtype=float)
        m15_c = df_15m["close"].to_numpy(dtype=float)
        m15_sh20 = (
            df_15m["swing_high_20"].to_numpy(dtype=float)
            if "swing_high_20" in df_15m.columns
            else pd.Series(m15_h, index=df_15m.index).rolling(20).max().shift(1).to_numpy(dtype=float)
        )
        m15_sl20 = (
            df_15m["swing_low_20"].to_numpy(dtype=float)
            if "swing_low_20" in df_15m.columns
            else pd.Series(m15_l, index=df_15m.index).rolling(20).min().shift(1).to_numpy(dtype=float)
        )
        m15_orb_hi = m15_orb["orb_high"].to_numpy(dtype=float)
        m15_orb_lo = m15_orb["orb_low"].to_numpy(dtype=float)
        m15_asia_hi = m15_orb["asian_ref_high"].to_numpy(dtype=float)
        m15_asia_lo = m15_orb["asian_ref_low"].to_numpy(dtype=float)
        m15_atr = (
            df_15m["atr_14"].to_numpy(dtype=float)
            if "atr_14" in df_15m.columns
            else pd.Series(m15_h - m15_l, index=df_15m.index).rolling(14, min_periods=1).mean().to_numpy(dtype=float)
        )

        m15_sweeps: List[Dict[str, Any]] = []
        last_rp_high_idx = -99
        last_rp_low_idx = -99

        for k in range(4, len(df_15m)):
            atr_k = float(m15_atr[k]) if np.isfinite(m15_atr[k]) and m15_atr[k] > 0 else max(m15_c[k] * 0.004, 1e-4)
            hi_k = float(m15_h[k])
            lo_k = float(m15_l[k])
            cl_k = float(m15_c[k])
            t_k = int(m15_ts[k])
            close_ts_k = t_k + m15_step

            # Check 15m Sell-Side Sweep -> mark RP Low independently
            lo_refs = [x for x in (m15_asia_lo[k], m15_orb_lo[k], m15_sl20[k]) if np.isfinite(x)]
            swept_los = [x for x in lo_refs if lo_k < x]
            if swept_los:
                op_k = float(m15_o[k])
                ref_lo = max(swept_los)
                struct_hi = float(np.max(np.maximum(m15_o[max(0, k - 2) : k], m15_c[max(0, k - 2) : k])))
                reclaim_ok = (cl_k > ref_lo) or (cl_k > op_k and (min(cl_k, op_k) - lo_k) >= 0.35 * atr_k)
                if reclaim_ok and (k - last_rp_low_idx) >= 2:
                    m15_sweeps.append({
                        "kind": "RP_LOW",
                        "label": "RP Low",
                        "side": "LONG",
                        "time": t_k,
                        "avail_ts": close_ts_k,
                        "extreme": round(lo_k, 4),
                        "swept_level": round(float(ref_lo), 4),
                        "struct_level": round(struct_hi, 4),
                        "m15_atr": round(float(atr_k), 4),
                    })
                    last_rp_low_idx = k

            # Check 15m Buy-Side Sweep -> mark RP High independently (keep BOTH visible on double sweep!)
            hi_refs = [x for x in (m15_asia_hi[k], m15_orb_hi[k], m15_sh20[k]) if np.isfinite(x)]
            swept_his = [x for x in hi_refs if hi_k > x]
            if swept_his:
                op_k = float(m15_o[k])
                ref_hi = min(swept_his)
                struct_lo = float(np.min(np.minimum(m15_o[max(0, k - 2) : k], m15_c[max(0, k - 2) : k])))
                reject_ok = (cl_k < ref_hi) or (cl_k < op_k and (hi_k - max(cl_k, op_k)) >= 0.35 * atr_k)
                if reject_ok and (k - last_rp_high_idx) >= 2:
                    m15_sweeps.append({
                        "kind": "RP_HIGH",
                        "label": "RP High",
                        "side": "SHORT",
                        "time": t_k,
                        "avail_ts": close_ts_k,
                        "extreme": round(hi_k, 4),
                        "swept_level": round(float(ref_hi), 4),
                        "struct_level": round(struct_lo, 4),
                        "m15_atr": round(float(atr_k), 4),
                    })
                    last_rp_high_idx = k

        # ── 2) Strict 1-Hour (1H) Candle Close Confirmation Gate ──────────────
        ts_arr = df_feat.index.to_numpy(dtype=np.int64)
        n = len(df_feat)
        long_arr = np.zeros(n, dtype=bool)
        short_arr = np.zeros(n, dtype=bool)
        rp_wick_arr = np.full(n, np.nan)
        rp_low_extreme_arr = np.full(n, np.nan)
        rp_high_extreme_arr = np.full(n, np.nan)
        rp_m15_atr_arr = np.full(n, np.nan)
        h1_close_px_arr = np.full(n, np.nan)
        confirm_tags: List[str] = [""] * n

        pending_low: Optional[Dict[str, Any]] = None
        pending_high: Optional[Dict[str, Any]] = None
        sweep_ptr = 0
        m15_sw_count = len(m15_sweeps)

        cur_h1_open: Optional[int] = None
        h1_o = h1_h = h1_l = h1_c = 0.0
        h1_bars_in_bucket = 0
        h1_has_bull_fvg = False
        h1_has_bear_fvg = False
        h1_vol_sum = 0.0
        h1_vol_ma_sum = 0.0

        for i in range(n):
            t_i = int(ts_arr[i])
            bar_close_ts = t_i + step_s
            bucket_1h = (t_i // 3600) * 3600

            # Track 1H bar OHLC causally
            if cur_h1_open != bucket_1h:
                cur_h1_open = bucket_1h
                h1_o = float(opens[i])
                h1_h = float(highs[i])
                h1_l = float(lows[i])
                h1_c = float(closes[i])
                h1_bars_in_bucket = 1
                h1_has_bull_fvg = bool(bull_fvg_col[i] or bull_disp_col[i])
                h1_has_bear_fvg = bool(bear_fvg_col[i] or bear_disp_col[i])
                h1_vol_sum = float(vols[i])
                h1_vol_ma_sum = float(vol_ma[i]) if np.isfinite(vol_ma[i]) else float(vols[i])
            else:
                h1_h = max(h1_h, float(highs[i]))
                h1_l = min(h1_l, float(lows[i]))
                h1_c = float(closes[i])
                h1_bars_in_bucket += 1
                h1_has_bull_fvg = h1_has_bull_fvg or bool(bull_fvg_col[i] or bull_disp_col[i])
                h1_has_bear_fvg = h1_has_bear_fvg or bool(bear_fvg_col[i] or bear_disp_col[i])
                h1_vol_sum += float(vols[i])
                h1_vol_ma_sum += float(vol_ma[i]) if np.isfinite(vol_ma[i]) else float(vols[i])

            # Commit completed 15m sweeps whose 15m candle has finished strictly <= bar_close_ts
            while sweep_ptr < m15_sw_count and int(m15_sweeps[sweep_ptr]["avail_ts"]) <= bar_close_ts:
                sw = m15_sweeps[sweep_ptr]
                if sw["kind"] == "RP_LOW":
                    if pending_low is None or sw["time"] >= pending_low["time"]:
                        pending_low = dict(sw)
                else:
                    if pending_high is None or sw["time"] >= pending_high["time"]:
                        pending_high = dict(sw)
                sweep_ptr += 1

            # Expire stale unconfirmed sweeps after 16 hours (57,600s)
            if pending_low is not None and (t_i - int(pending_low["time"])) > 57_600:
                pending_low = None
            if pending_high is not None and (t_i - int(pending_high["time"])) > 57_600:
                pending_high = None

            if not (np.isfinite(atrs[i]) and atrs[i] > 0.0 and np.isfinite(ema50[i])):
                continue

            # Strictly verify whether the 1H candle HAS JUST CLOSED (`bar_close_ts >= bucket_1h + 3600`)
            is_h1_close_bar = bar_close_ts >= (bucket_1h + 3600)
            if not is_h1_close_bar:
                # BLOCK all RP entries prior to 1H bar closure! Never trigger on intermediate 5m/15m closes.
                continue

            # Session Liquidity Window Gate: strictly from 14:00 IST onward (blocks morning Asian chop)
            if int(ist_hours[i]) < self.ist_focus_hour:
                continue

            vol_ok = (h1_vol_ma_sum <= 0.0) or (h1_vol_sum >= h1_vol_ma_sum * self.volume_spike_mult) or (
                np.isfinite(vol_ma[i]) and vols[i] >= vol_ma[i] * self.volume_spike_mult
            )

            # Confirm LONG only when 1H body closes above swept range/structure strictly AFTER 15m RP Low
            if pending_low is not None and bar_close_ts > int(pending_low["time"]):
                sw_lvl = float(pending_low["swept_level"])
                st_lvl = float(pending_low["struct_level"])
                ext_lo = float(pending_low["extreme"])
                h1_bull_confirm = (
                    h1_c > h1_o
                    and h1_c > sw_lvl
                    and h1_c >= max(sw_lvl, st_lvl)
                    and h1_c > ext_lo
                )
                if h1_bull_confirm and (vol_ok or h1_has_bull_fvg):
                    long_arr[i] = True
                    rp_wick_arr[i] = ext_lo
                    rp_low_extreme_arr[i] = ext_lo
                    rp_m15_atr_arr[i] = float(pending_low.get("m15_atr", 0.0) or 0.0)
                    h1_close_px_arr[i] = h1_c
                    parts = ["15m RP Low", "1H Body-Close Confirm"]
                    if vol_ok:
                        parts.append("Vol>1.2x")
                    if h1_has_bull_fvg:
                        parts.append("FVG")
                    confirm_tags[i] = " + ".join(parts)
                    pending_low = None

            # Confirm SHORT only when 1H body closes below swept range/structure strictly AFTER 15m RP High
            if pending_high is not None and bar_close_ts > int(pending_high["time"]):
                sw_lvl = float(pending_high["swept_level"])
                st_lvl = float(pending_high["struct_level"])
                ext_hi = float(pending_high["extreme"])
                h1_bear_confirm = (
                    h1_c < h1_o
                    and h1_c < sw_lvl
                    and h1_c <= min(sw_lvl, st_lvl)
                    and h1_c < ext_hi
                )
                if h1_bear_confirm and (vol_ok or h1_has_bear_fvg):
                    short_arr[i] = True
                    rp_wick_arr[i] = ext_hi
                    rp_high_extreme_arr[i] = ext_hi
                    rp_m15_atr_arr[i] = float(pending_high.get("m15_atr", 0.0) or 0.0)
                    h1_close_px_arr[i] = h1_c
                    parts = ["15m RP High", "1H Body-Close Confirm"]
                    if vol_ok:
                        parts.append("Vol>1.2x")
                    if h1_has_bear_fvg:
                        parts.append("FVG")
                    confirm_tags[i] = " + ".join(parts)
                    pending_high = None

        pending_status: Optional[Dict[str, Any]] = None
        if n > 0 and (pending_low is not None or pending_high is not None):
            last_bar_ts = int(ts_arr[-1])
            next_h1_close = ((last_bar_ts // 3600) + 1) * 3600
            rem_secs = max(0, next_h1_close - (last_bar_ts + step_s))
            if pending_low is not None and pending_high is not None:
                p_side = "BOTH"
                p_lbl = "RP High & RP Low"
                newest = pending_low if pending_low["time"] >= pending_high["time"] else pending_high
            elif pending_low is not None:
                p_side = "LONG"
                p_lbl = "RP Low"
                newest = pending_low
            else:
                p_side = "SHORT"
                p_lbl = "RP High"
                newest = pending_high
            pending_status = {
                "awaiting_1h_close": True,
                "strategy": self.name,
                "side": p_side,
                "sweep_label": p_lbl,
                "sweep_ts": int(newest["time"]),
                "sweep_price": float(newest["extreme"]),
                "target_h1_close_ts": int(next_h1_close),
                "seconds_to_1h_close": int(rem_secs),
                "text": "15m Sweep Marked · Awaiting 1H Close",
                "rp_low": pending_low,
                "rp_high": pending_high,
            }

        return {
            "long_arr": long_arr,
            "short_arr": short_arr,
            "rp_wick_arr": rp_wick_arr,
            "rp_low_extreme_arr": rp_low_extreme_arr,
            "rp_high_extreme_arr": rp_high_extreme_arr,
            "rp_m15_atr_arr": rp_m15_atr_arr,
            "h1_close_px_arr": h1_close_px_arr,
            "step_s": step_s,
            "confirm_tags": confirm_tags,
            "ist_hours": ist_hours,
            "orb_hi": orb_hi,
            "orb_lo": orb_lo,
            "asia_ref_hi": asia_ref_hi,
            "asia_ref_lo": asia_ref_lo,
            "h1_arr": h1_arr,
            "h4_arr": h4_arr,
            "d1_arr": d1_arr,
            "ema50": ema50,
            "m15_sweeps": m15_sweeps,
            "pending_status": pending_status,
            "alpha_cache": AlphaColumnCache(df_feat),
        }

    def generate_signals(
        self, df_feat: pd.DataFrame, context: Optional[Any] = None
    ) -> List[TradeSignal]:
        if df_feat.empty or len(df_feat) < 60:
            return []

        ctx = context if isinstance(context, dict) else self.prepare_context(df_feat)
        if ctx is None:
            return []

        alpha_cache: AlphaColumnCache = ctx["alpha_cache"]
        long_arr: np.ndarray = ctx["long_arr"]
        short_arr: np.ndarray = ctx["short_arr"]
        rp_wick_arr: np.ndarray = ctx["rp_wick_arr"]
        confirm_tags: List[str] = ctx["confirm_tags"]
        ist_hours: np.ndarray = ctx["ist_hours"]
        orb_hi: np.ndarray = ctx["orb_hi"]
        orb_lo: np.ndarray = ctx["orb_lo"]
        asia_ref_hi: np.ndarray = ctx["asia_ref_hi"]
        asia_ref_lo: np.ndarray = ctx["asia_ref_lo"]
        h1_arr: np.ndarray = ctx["h1_arr"]
        h4_arr: np.ndarray = ctx["h4_arr"]
        d1_arr: np.ndarray = ctx["d1_arr"]
        ema50: np.ndarray = ctx["ema50"]
        rp_low_extreme_arr: np.ndarray = ctx["rp_low_extreme_arr"]
        rp_high_extreme_arr: np.ndarray = ctx["rp_high_extreme_arr"]
        rp_m15_atr_arr: np.ndarray = ctx.get("rp_m15_atr_arr", np.full(len(df_feat), np.nan))
        h1_close_px_arr: np.ndarray = ctx["h1_close_px_arr"]
        step_s = int(ctx.get("step_s", 900))

        ts_arr = df_feat.index.to_numpy()
        closes = df_feat["close"].to_numpy(dtype=float)
        atrs = df_feat["atr_14"].to_numpy(dtype=float)
        adx_arr = df_feat["adx_14"].to_numpy(dtype=float) if "adx_14" in df_feat.columns else np.full(len(df_feat), 20.0)
        sessions = df_feat["session"].astype(str).to_numpy()
        ext_hi = df_feat["external_high"].to_numpy(dtype=float) if "external_high" in df_feat.columns else df_feat["swing_high_20"].to_numpy(dtype=float)
        ext_lo = df_feat["external_low"].to_numpy(dtype=float) if "external_low" in df_feat.columns else df_feat["swing_low_20"].to_numpy(dtype=float)
        sw_hi = df_feat["swing_high_20"].to_numpy(dtype=float) if "swing_high_20" in df_feat.columns else np.full(len(df_feat), np.nan)
        sw_lo = df_feat["swing_low_20"].to_numpy(dtype=float) if "swing_low_20" in df_feat.columns else np.full(len(df_feat), np.nan)
        pdh_arr = df_feat["pdh"].to_numpy(dtype=float) if "pdh" in df_feat.columns else np.full(len(df_feat), np.nan)
        pdl_arr = df_feat["pdl"].to_numpy(dtype=float) if "pdl" in df_feat.columns else np.full(len(df_feat), np.nan)
        fvg_bull_lo = df_feat["fvg_bull_low"].to_numpy(dtype=float) if "fvg_bull_low" in df_feat.columns else np.full(len(df_feat), np.nan)
        fvg_bull_hi = df_feat["fvg_bull_high"].to_numpy(dtype=float) if "fvg_bull_high" in df_feat.columns else np.full(len(df_feat), np.nan)
        fvg_bear_lo = df_feat["fvg_bear_low"].to_numpy(dtype=float) if "fvg_bear_low" in df_feat.columns else np.full(len(df_feat), np.nan)
        fvg_bear_hi = df_feat["fvg_bear_high"].to_numpy(dtype=float) if "fvg_bear_high" in df_feat.columns else np.full(len(df_feat), np.nan)

        signals: List[TradeSignal] = []
        last_pos: Optional[int] = None
        res_label = infer_resolution_from_df(df_feat)

        for i in range(len(df_feat)):
            if last_pos is not None and (i - last_pos) < self.cooldown_bars:
                continue
            if not (long_arr[i] or short_arr[i]):
                continue

            ts = int(ts_arr[i])
            entry = float(closes[i])
            atr = float(atrs[i])
            adx_i = float(adx_arr[i]) if np.isfinite(adx_arr[i]) else 20.0
            sess = str(sessions[i])
            wick_tip = float(rp_wick_arr[i]) if np.isfinite(rp_wick_arr[i]) else entry
            post_14_tag = f"Post-{self.ist_focus_hour:02d}:00 IST" if ist_hours[i] >= self.ist_focus_hour else sess

            if long_arr[i]:
                bias_tag, risk_mult = self._classify_htf_bias("LONG", h1_arr[i], h4_arr[i], d1_arr[i], entry, float(ema50[i]))
                rp_lo_ext = float(rp_low_extreme_arr[i]) if np.isfinite(rp_low_extreme_arr[i]) else wick_tip
                m15_atr_v = float(rp_m15_atr_arr[i]) if np.isfinite(rp_m15_atr_arr[i]) and rp_m15_atr_arr[i] > 0 else atr
                tier_atr = max(atr, m15_atr_v) if step_s < 900 else atr
                tp_res = "1h" if step_s < 900 else res_label
                tiers = compute_dynamic_sl_tp_tiers(
                    entry=entry,
                    side="LONG",
                    atr=tier_atr,
                    structural_stop=rp_lo_ext,
                    atr_sl_mult=self.atr_sl_mult,
                    internal_pools=(fvg_bear_lo[i], sw_hi[i], asia_ref_hi[i]),
                    session_pools=(orb_hi[i], asia_ref_hi[i], pdh_arr[i]),
                    external_pools=(ext_hi[i], pdh_arr[i]),
                    adx_14=adx_i,
                    htf_aligned=(risk_mult >= 1.0),
                    resolution=tp_res,
                )
                if tiers is None:
                    continue
                # Enforce SL strictly beyond the marked 15m RP Low extreme
                sl = min(float(tiers["stop_loss"]), round(max(entry * 0.01, rp_lo_ext - 0.12 * tier_atr), 4))
                actual_risk = max(abs(entry - sl), 1e-9)
                tp = float(tiers["take_profit"])
                tp1_px = float(tiers["tp1_price"])
                tp2_px = float(tiers["tp2_price"])
                if actual_risk > 8.0 * tier_atr:
                    continue
                if (tp - entry) / actual_risk < 1.35:
                    target_mult = max(1.5, min(float(self.rr_ratio), 2.0))
                    tp = round(entry + target_mult * actual_risk, 4)
                    tp1_px = round(max(tp1_px, entry + 1.5 * actual_risk), 4)
                    tp2_px = round(max(tp2_px, entry + 2.5 * actual_risk), 4)
                realized_rr = round(abs(tp - entry) / actual_risk, 2)
                if realized_rr < 1.1:
                    continue

                ez_lo = float(fvg_bull_lo[i]) if (np.isfinite(fvg_bull_lo[i]) and sl < fvg_bull_lo[i] < entry) else (entry - 0.25 * atr)
                ez_hi = float(fvg_bull_hi[i]) if (np.isfinite(fvg_bull_hi[i]) and ez_lo < fvg_bull_hi[i] <= entry + 0.15 * atr) else (entry + 0.10 * atr)

                rsn = f"RP Bull [{confirm_tags[i]}] · {bias_tag} ({post_14_tag})"
                a_score, a_sum = alpha_cache.score(i, "LONG", rsn)
                adj_score = int(np.clip(round(a_score + (6 if risk_mult == 1.0 else -6)), 0, 100))

                signals.append(
                    TradeSignal(
                        timestamp=ts,
                        datetime=datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
                        side="LONG",
                        entry_price=round(entry, 4),
                        stop_loss=sl,
                        take_profit=tp,
                        contracts=1,
                        risk_reward=realized_rr,
                        session=sess,
                        reason=rsn,
                        strategy=self.name,
                        alpha_score=adj_score,
                        human_summary=a_sum,
                        metadata={
                            "htf_bias_1h": str(h1_arr[i]),
                            "htf_bias_4h": str(h4_arr[i]),
                            "bias_tag": bias_tag,
                            "risk_multiplier": risk_mult,
                            "rp_wick_tip": round(rp_lo_ext, 4),
                            "rp_low_extreme": round(rp_lo_ext, 4),
                            "rp_invalid_sl": sl,
                            "h1_confirmed_close": round(float(h1_close_px_arr[i]), 4) if np.isfinite(h1_close_px_arr[i]) else round(entry, 4),
                            "entry_zone": [round(min(ez_lo, ez_hi), 4), round(max(ez_lo, ez_hi), 4)],
                            "opposing_liquidity_tp": tp1_px,
                            "tp1_price": tp1_px,
                            "tp1_rr": round(abs(tp1_px - entry) / actual_risk, 2),
                            "tp2_price": tp2_px,
                            "tp2_rr": round(abs(tp2_px - entry) / actual_risk, 2),
                            "tp3_price": tiers["tp3_price"],
                            "tp3_rr": tiers["tp3_rr"],
                            "trailing_rule": tiers["trailing_rule"],
                            "confirmations": confirm_tags[i],
                            "session_window": post_14_tag,
                        },
                    )
                )
                last_pos = i

            elif short_arr[i]:
                bias_tag, risk_mult = self._classify_htf_bias("SHORT", h1_arr[i], h4_arr[i], d1_arr[i], entry, float(ema50[i]))
                rp_hi_ext = float(rp_high_extreme_arr[i]) if np.isfinite(rp_high_extreme_arr[i]) else wick_tip
                m15_atr_v = float(rp_m15_atr_arr[i]) if np.isfinite(rp_m15_atr_arr[i]) and rp_m15_atr_arr[i] > 0 else atr
                tier_atr = max(atr, m15_atr_v) if step_s < 900 else atr
                tp_res = "1h" if step_s < 900 else res_label
                tiers = compute_dynamic_sl_tp_tiers(
                    entry=entry,
                    side="SHORT",
                    atr=tier_atr,
                    structural_stop=rp_hi_ext,
                    atr_sl_mult=self.atr_sl_mult,
                    internal_pools=(fvg_bull_hi[i], sw_lo[i], asia_ref_lo[i]),
                    session_pools=(orb_lo[i], asia_ref_lo[i], pdl_arr[i]),
                    external_pools=(ext_lo[i], pdl_arr[i]),
                    adx_14=adx_i,
                    htf_aligned=(risk_mult >= 1.0),
                    resolution=tp_res,
                )
                if tiers is None:
                    continue
                # Enforce SL strictly beyond the marked 15m RP High extreme
                sl = max(float(tiers["stop_loss"]), round(rp_hi_ext + 0.12 * tier_atr, 4))
                actual_risk = max(abs(sl - entry), 1e-9)
                tp = float(tiers["take_profit"])
                tp1_px = float(tiers["tp1_price"])
                tp2_px = float(tiers["tp2_price"])
                if actual_risk > 8.0 * tier_atr:
                    continue
                if (entry - tp) / actual_risk < 1.35:
                    target_mult = max(1.5, min(float(self.rr_ratio), 2.0))
                    tp = round(max(entry * 0.01, entry - target_mult * actual_risk), 4)
                    tp1_px = round(min(tp1_px, max(entry * 0.01, entry - 1.5 * actual_risk)), 4)
                    tp2_px = round(min(tp2_px, max(entry * 0.01, entry - 2.5 * actual_risk)), 4)
                realized_rr = round(abs(entry - tp) / actual_risk, 2)
                if realized_rr < 1.1:
                    continue

                ez_hi = float(fvg_bear_hi[i]) if (np.isfinite(fvg_bear_hi[i]) and entry < fvg_bear_hi[i] < sl) else (entry + 0.25 * atr)
                ez_lo = float(fvg_bear_lo[i]) if (np.isfinite(fvg_bear_lo[i]) and entry - 0.15 * atr <= fvg_bear_lo[i] < ez_hi) else (entry - 0.10 * atr)

                rsn = f"RP Bear [{confirm_tags[i]}] · {bias_tag} ({post_14_tag})"
                a_score, a_sum = alpha_cache.score(i, "SHORT", rsn)
                adj_score = int(np.clip(round(a_score + (6 if risk_mult == 1.0 else -6)), 0, 100))

                signals.append(
                    TradeSignal(
                        timestamp=ts,
                        datetime=datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
                        side="SHORT",
                        entry_price=round(entry, 4),
                        stop_loss=sl,
                        take_profit=tp,
                        contracts=1,
                        risk_reward=realized_rr,
                        session=sess,
                        reason=rsn,
                        strategy=self.name,
                        alpha_score=adj_score,
                        human_summary=a_sum,
                        metadata={
                            "htf_bias_1h": str(h1_arr[i]),
                            "htf_bias_4h": str(h4_arr[i]),
                            "bias_tag": bias_tag,
                            "risk_multiplier": risk_mult,
                            "rp_wick_tip": round(rp_hi_ext, 4),
                            "rp_high_extreme": round(rp_hi_ext, 4),
                            "rp_invalid_sl": sl,
                            "h1_confirmed_close": round(float(h1_close_px_arr[i]), 4) if np.isfinite(h1_close_px_arr[i]) else round(entry, 4),
                            "entry_zone": [round(min(ez_lo, ez_hi), 4), round(max(ez_lo, ez_hi), 4)],
                            "opposing_liquidity_tp": tp1_px,
                            "tp1_price": tp1_px,
                            "tp1_rr": round(abs(entry - tp1_px) / actual_risk, 2),
                            "tp2_price": tp2_px,
                            "tp2_rr": round(abs(entry - tp2_px) / actual_risk, 2),
                            "tp3_price": tiers["tp3_price"],
                            "tp3_rr": tiers["tp3_rr"],
                            "trailing_rule": tiers["trailing_rule"],
                            "confirmations": confirm_tags[i],
                            "session_window": post_14_tag,
                        },
                    )
                )
                last_pos = i

        sym_attr = str(getattr(df_feat, "attrs", {}).get("symbol", "ETHUSD"))
        shielded = apply_whale_trap_filter_and_shield(
            signals,
            df_feat,
            symbol=sym_attr,
            entry_mode=self.entry_mode,
        )
        return [s for s in shielded if float(getattr(s, "risk_reward", 0.0) or 0.0) >= 1.05]

    def get_chart_overlays(
        self,
        df_feat: pd.DataFrame,
        signals: Optional[List[TradeSignal]] = None,
    ) -> Dict[str, Any]:
        if df_feat.empty:
            return {"lines": [], "zones": [], "markers": []}

        orb = self._compute_orb_table(df_feat.tail(600))
        lines: List[Dict[str, Any]] = []
        zones: List[Dict[str, Any]] = []
        markers: List[Dict[str, Any]] = []

        # Emit ORB High/Low lines + Pre-14:00 IST Asian Range Reference boxes (last 4 days)
        tail_orb = orb.tail(400)
        for day_val, grp in tail_orb.groupby("day"):
            valid_orb = grp.dropna(subset=["orb_high", "orb_low"])
            if not valid_orb.empty:
                t1 = int(valid_orb.index[0])
                t2 = int(valid_orb.index[-1])
                hi = float(valid_orb["orb_high"].iloc[-1])
                lo = float(valid_orb["orb_low"].iloc[-1])
                lines.append({
                    "id": f"rp_orb_hi_{day_val}",
                    "p1": {"time": t1, "price": round(hi, 4)},
                    "p2": {"time": t2, "price": round(hi, 4)},
                    "color": "#DC2626",
                    "style": "dashed",
                    "label": f"ORB H ({day_val[5:]})",
                })
                lines.append({
                    "id": f"rp_orb_lo_{day_val}",
                    "p1": {"time": t1, "price": round(lo, 4)},
                    "p2": {"time": t2, "price": round(lo, 4)},
                    "color": "#059669",
                    "style": "dashed",
                    "label": f"ORB L ({day_val[5:]})",
                })

            asia_grp = grp[grp["is_asian_window"]].dropna(subset=["asian_ref_high", "asian_ref_low"])
            if not asia_grp.empty:
                zones.append({
                    "id": f"rp_asian_ref_{day_val}",
                    "t1": int(asia_grp.index[0]),
                    "t2": int(asia_grp.index[-1]),
                    "top": round(float(asia_grp["asian_ref_high"].iloc[-1]), 4),
                    "bottom": round(float(asia_grp["asian_ref_low"].iloc[-1]), 4),
                    "color": "rgba(245, 158, 11, 0.08)",
                    "label": "Asian Range Reference (<14:00 IST)",
                })

        # Emit recent FVG zones
        fvg_rows = df_feat[df_feat["bull_fvg"] | df_feat["bear_fvg"]].tail(15)
        bar_sec = int(np.median(np.diff(df_feat.index.to_numpy()))) if len(df_feat) > 1 else 900
        for ts, row in fvg_rows.iterrows():
            if pd.notna(row["fvg_top"]) and pd.notna(row["fvg_bottom"]):
                zones.append({
                    "id": f"rp_fvg_{int(ts)}",
                    "t1": int(ts),
                    "t2": int(ts) + bar_sec * 12,
                    "top": float(row["fvg_top"]),
                    "bottom": float(row["fvg_bottom"]),
                    "color": "rgba(5,150,105,0.16)" if row["bull_fvg"] else "rgba(220,38,38,0.16)",
                    "label": "Bull FVG" if row["bull_fvg"] else "Bear FVG",
                })

        # Emit 15m Both-Side Liquidity Sweep rays & markers (keep BOTH RP High and RP Low visible!)
        ctx = self.prepare_context(df_feat)
        bar_sec = int(np.median(np.diff(df_feat.index.to_numpy()))) if len(df_feat) > 1 else 900
        last_ts = int(df_feat.index[-1])
        m15_sweeps: List[Dict[str, Any]] = (ctx or {}).get("m15_sweeps") or []
        rp_hi_list = [s for s in m15_sweeps if s["kind"] == "RP_HIGH"][-8:]
        rp_lo_list = [s for s in m15_sweeps if s["kind"] == "RP_LOW"][-8:]

        for sw in rp_hi_list + rp_lo_list:
            is_hi = sw["kind"] == "RP_HIGH"
            clr = "#EF5350" if is_hi else "#26A69A"
            sw_ts = int(sw["time"])
            snap_ts = min(max(sw_ts, int(df_feat.index[0])), last_ts)
            sw_px = float(sw["extreme"])
            ref_px = float(sw["swept_level"])
            lines.append({
                "id": f"rp_{sw['kind'].lower()}_{sw_ts}",
                "p1": {"time": snap_ts, "price": round(sw_px, 4)},
                "p2": {"time": min(last_ts, snap_ts + bar_sec * 16), "price": round(sw_px, 4)},
                "color": clr,
                "style": "dashed",
                "label": sw["label"],
                "detail": f"15m {sw['label']} (${sw_px:.2f}) swept range/session level (${ref_px:.2f})",
            })
            markers.append({
                "time": snap_ts,
                "position": "aboveBar" if is_hi else "belowBar",
                "color": clr,
                "shape": "arrowDown" if is_hi else "arrowUp",
                "text": sw["label"],
                "price": round(sw_px, 4),
                "detail": f"15m {sw['label']} Sweep @ ${sw_px:.2f} (swept ${ref_px:.2f})",
            })

        # Emit RP sweep confirmation markers + latest setup SL / Opposing Liquidity TP overlays
        sig_source = signals if signals is not None else self.generate_signals(df_feat, context=ctx)
        recent_sigs = sig_source[-15:]
        for sig in recent_sigs:
            markers.append({
                "time": sig.timestamp,
                "position": "belowBar" if sig.side == "LONG" else "aboveBar",
                "color": "#059669" if sig.side == "LONG" else "#DC2626",
                "shape": "circle",
                "text": "RP 1H✓",
                "detail": sig.reason,
            })

        if recent_sigs:
            latest_sig = recent_sigs[-1]
            meta = latest_sig.metadata or {}
            t_end = max(last_ts, latest_sig.timestamp + bar_sec * 6)
            sl_val = meta.get("rp_invalid_sl", latest_sig.stop_loss)
            lines.append({
                "id": f"rp_invalid_sl_{latest_sig.timestamp}",
                "p1": {"time": latest_sig.timestamp, "price": float(sl_val)},
                "p2": {"time": t_end, "price": float(sl_val)},
                "color": "#EF5350",
                "style": "dashed",
                "label": f"RP Invalid SL ${float(sl_val):.2f}",
            })
            tp1_val = meta.get("tp1_price", meta.get("opposing_liquidity_tp"))
            tp2_val = meta.get("tp2_price")
            tp3_val = meta.get("tp3_price", latest_sig.take_profit)
            if tp1_val is not None:
                lines.append({
                    "id": f"rp_tp1_{latest_sig.timestamp}",
                    "p1": {"time": latest_sig.timestamp, "price": float(tp1_val)},
                    "p2": {"time": t_end, "price": float(tp1_val)},
                    "color": "#26A69A",
                    "style": "dashed",
                    "label": f"TP1 50% (${float(tp1_val):.2f})",
                })
            if tp2_val is not None:
                lines.append({
                    "id": f"rp_tp2_{latest_sig.timestamp}",
                    "p1": {"time": latest_sig.timestamp, "price": float(tp2_val)},
                    "p2": {"time": t_end, "price": float(tp2_val)},
                    "color": "#10B981",
                    "style": "dashed",
                    "label": f"TP2 30% (${float(tp2_val):.2f})",
                })
            if tp3_val is not None:
                lines.append({
                    "id": f"rp_tp3_{latest_sig.timestamp}",
                    "p1": {"time": latest_sig.timestamp, "price": float(tp3_val)},
                    "p2": {"time": t_end, "price": float(tp3_val)},
                    "color": "#34D399",
                    "style": "dashed",
                    "label": f"TP3 20% (${float(tp3_val):.2f})",
                })

        out: Dict[str, Any] = {
            "lines": lines,
            "zones": zones,
            "markers": markers,
        }
        st = (ctx or {}).get("pending_status")
        if st:
            out["status"] = st
        return out
