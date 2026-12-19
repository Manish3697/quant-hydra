"""
Quant Hydra — core/strategies/session_orb.py
============================================
Strategy: 15m Session Opening Range Breakout (`session-orb`).

Mechanics:
    • Anchors causal Opening Range Boxes on the first completed 15m candle of:
        - London Session Open: 13:30 IST (810..824 IST minutes)
        - NY Session Open:     19:00 IST (1140..1154 IST minutes)
    • Subsequent bars inside the active window closing outside the ORB High/Low
      with HTF/EMA alignment and volume expansion emit ORB breakout signals.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from backend.whale_psychology import apply_whale_trap_filter_and_shield
from core.strategies.base import (
    AlphaColumnCache,
    BaseStrategy,
    SignalCandidate,
    TradeSignal,
    build_candidate,
    compute_dynamic_sl_tp_tiers,
    infer_resolution_from_df,
)


class SessionORBStrategy(BaseStrategy):
    name = "session-orb"
    display_name = "Session ORB (15m)"

    def __init__(
        self,
        rr_ratio: float = 2.0,
        atr_sl_mult: float = 1.3,
        cooldown_bars: int = 8,
        min_vol_z: float = 0.25,
        entry_mode: str = "aggressive",
        **kwargs: Any,
    ) -> None:
        self.rr_ratio = float(rr_ratio)
        self.atr_sl_mult = float(atr_sl_mult)
        self.cooldown_bars = int(cooldown_bars)
        self.min_vol_z = float(min_vol_z)
        self.entry_mode = str(entry_mode or kwargs.get("entry_mode", "aggressive"))

    def detect_candidates(
        self, df_feat: pd.DataFrame, symbol: str = "ETHUSD"
    ) -> List[SignalCandidate]:
        n = len(df_feat)
        if n < 60:
            return []

        close = df_feat["close"].to_numpy(dtype=float)
        high = df_feat["high"].to_numpy(dtype=float)
        low = df_feat["low"].to_numpy(dtype=float)
        atr = df_feat["atr_14"].to_numpy(dtype=float)
        ema21 = df_feat["ema_21"].to_numpy(dtype=float)
        ema50 = df_feat["ema_50"].to_numpy(dtype=float)
        vol_z = df_feat["volume_zscore_20"].to_numpy(dtype=float) if "volume_zscore_20" in df_feat.columns else np.zeros(n)
        timestamps = df_feat.index.to_numpy(dtype=np.int64)

        if "ist_minutes" in df_feat.columns:
            ist_min = df_feat["ist_minutes"].to_numpy(dtype=int)
            dt_ist = pd.to_datetime(timestamps, unit="s", utc=True).tz_convert("Asia/Kolkata")
            ist_dates = dt_ist.date
        else:
            dt_ist = pd.to_datetime(timestamps, unit="s", utc=True).tz_convert("Asia/Kolkata")
            ist_min = (dt_ist.hour * 60 + dt_ist.minute).to_numpy(dtype=int)
            ist_dates = dt_ist.date

        cache = AlphaColumnCache(df_feat)
        candidates: List[SignalCandidate] = []
        last_sig = -self.cooldown_bars - 1

        orb_date = None
        orb_win = ""
        orb_hi = np.nan
        orb_lo = np.nan
        traded_window = False

        for i in range(55, n):
            m = int(ist_min[i])
            d = ist_dates[i]

            # 13:30 IST (810) London Open ORB bar; 19:00 IST (1140) NY Open ORB bar
            if 810 <= m < 825:
                orb_date, orb_win = d, "LONDON_1330"
                orb_hi, orb_lo = float(high[i]), float(low[i])
                traded_window = False
                continue
            if 1140 <= m < 1155:
                orb_date, orb_win = d, "NY_1900"
                orb_hi, orb_lo = float(high[i]), float(low[i])
                traded_window = False
                continue

            if traded_window or orb_date != d or not (np.isfinite(orb_hi) and np.isfinite(orb_lo)):
                continue
            # Trade within 3 hours (180 min) of the ORB open bar
            win_end = 990 if orb_win == "LONDON_1330" else 1320
            if m > win_end or i - last_sig < self.cooldown_bars:
                continue

            cur_atr = float(atr[i])
            if not np.isfinite(cur_atr) or cur_atr <= 0:
                continue
            vz = float(vol_z[i]) if np.isfinite(vol_z[i]) else 0.0
            if vz < self.min_vol_z:
                continue

            adx_arr = df_feat["adx_14"].to_numpy(dtype=float) if "adx_14" in df_feat.columns else np.full(n, 20.0)
            ext_hi = df_feat["external_high"].to_numpy(dtype=float) if "external_high" in df_feat.columns else np.full(n, np.nan)
            ext_lo = df_feat["external_low"].to_numpy(dtype=float) if "external_low" in df_feat.columns else np.full(n, np.nan)
            pdh_arr = df_feat["pdh"].to_numpy(dtype=float) if "pdh" in df_feat.columns else np.full(n, np.nan)
            pdl_arr = df_feat["pdl"].to_numpy(dtype=float) if "pdl" in df_feat.columns else np.full(n, np.nan)
            h1_arr = df_feat["h1_bias"].astype(str).to_numpy() if "h1_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)

            if close[i] > orb_hi and ema21[i] > ema50[i]:
                tiers = compute_dynamic_sl_tp_tiers(
                    entry=close[i],
                    side="LONG",
                    atr=cur_atr,
                    structural_stop=orb_lo,
                    atr_sl_mult=self.atr_sl_mult,
                    internal_pools=(pdh_arr[i],),
                    session_pools=(pdh_arr[i],),
                    external_pools=(ext_hi[i], pdh_arr[i]),
                    adx_14=float(adx_arr[i]) if np.isfinite(adx_arr[i]) else 20.0,
                    htf_aligned=(str(h1_arr[i]).upper() == "BULLISH"),
                    resolution=infer_resolution_from_df(df_feat),
                )
                if tiers is not None:
                    candidates.append(
                        build_candidate(
                            strategy_id=self.name,
                            symbol=symbol,
                            timestamp=int(timestamps[i]),
                            side="LONG",
                            entry=close[i],
                            sl=tiers["stop_loss"],
                            tp=tiers["take_profit"],
                            rr_ratio=tiers["realized_rr"],
                            alpha_cache=cache,
                            bar_idx=i,
                            reason=f"{orb_win} 15m ORB High breakout ({orb_hi:.2f})",
                            confidence_bonus=5.0,
                            metadata={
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
                    traded_window = True
                    last_sig = i
                    continue

            if close[i] < orb_lo and ema21[i] < ema50[i]:
                tiers = compute_dynamic_sl_tp_tiers(
                    entry=close[i],
                    side="SHORT",
                    atr=cur_atr,
                    structural_stop=orb_hi,
                    atr_sl_mult=self.atr_sl_mult,
                    internal_pools=(pdl_arr[i],),
                    session_pools=(pdl_arr[i],),
                    external_pools=(ext_lo[i], pdl_arr[i]),
                    adx_14=float(adx_arr[i]) if np.isfinite(adx_arr[i]) else 20.0,
                    htf_aligned=(str(h1_arr[i]).upper() == "BEARISH"),
                    resolution=infer_resolution_from_df(df_feat),
                )
                if tiers is not None:
                    candidates.append(
                        build_candidate(
                            strategy_id=self.name,
                            symbol=symbol,
                            timestamp=int(timestamps[i]),
                            side="SHORT",
                            entry=close[i],
                            sl=tiers["stop_loss"],
                            tp=tiers["take_profit"],
                            rr_ratio=tiers["realized_rr"],
                            alpha_cache=cache,
                            bar_idx=i,
                            reason=f"{orb_win} 15m ORB Low breakdown ({orb_lo:.2f})",
                            confidence_bonus=5.0,
                            metadata={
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
                    traded_window = True
                    last_sig = i

        return candidates

    def generate_signals(
        self, df_feat: pd.DataFrame, context: Optional[Any] = None
    ) -> List[TradeSignal]:
        sigs = [c.to_trade_signal() for c in self.detect_candidates(df_feat)]
        sym_attr = str(getattr(df_feat, "attrs", {}).get("symbol", "ETHUSD"))
        return apply_whale_trap_filter_and_shield(
            sigs,
            df_feat,
            symbol=sym_attr,
            entry_mode=self.entry_mode,
        )

    def get_chart_overlays(self, df_feat: pd.DataFrame) -> Dict[str, Any]:
        """Emit London/NY 15m Opening Range High/Low lines, zones, and breakout markers."""
        lines: List[Dict[str, Any]] = []
        zones: List[Dict[str, Any]] = []
        markers: List[Dict[str, Any]] = []
        if df_feat.empty:
            return {"lines": lines, "zones": zones, "markers": markers}

        tail = df_feat.tail(320)
        ts = tail.index.to_numpy(dtype=np.int64)
        highs = tail["high"].to_numpy(dtype=float)
        lows = tail["low"].to_numpy(dtype=float)
        dt_ist = pd.to_datetime(ts, unit="s", utc=True).tz_convert("Asia/Kolkata")
        ist_min = (dt_ist.hour * 60 + dt_ist.minute).to_numpy(dtype=int)
        bar_sec = int(np.median(np.diff(ts))) if len(ts) > 1 else 900

        orb_count = 0
        for i in range(len(tail)):
            m = int(ist_min[i])
            if 810 <= m < 825 or 1140 <= m < 1155:
                tag = "LDN" if 810 <= m < 825 else "NY"
                t1 = int(ts[i])
                t2 = int(ts[min(len(ts) - 1, i + 12)]) if i + 1 < len(ts) else t1 + bar_sec * 12
                hi, lo = float(highs[i]), float(lows[i])
                orb_count += 1
                zones.append({
                    "id": f"sorb_box_{t1}",
                    "t1": t1,
                    "t2": t2,
                    "top": round(hi, 6),
                    "bottom": round(lo, 6),
                    "color": "rgba(41,98,255,0.14)",
                    "label": f"{tag} ORB",
                })
                lines.append({
                    "id": f"sorb_hi_{t1}",
                    "p1": {"time": t1, "price": round(hi, 6)},
                    "p2": {"time": t2, "price": round(hi, 6)},
                    "color": "#ef5350",
                    "style": "dashed",
                    "label": f"{tag} ORB H",
                })
                lines.append({
                    "id": f"sorb_lo_{t1}",
                    "p1": {"time": t1, "price": round(lo, 6)},
                    "p2": {"time": t2, "price": round(lo, 6)},
                    "color": "#26a69a",
                    "style": "dashed",
                    "label": f"{tag} ORB L",
                })

        for sig in self.generate_signals(df_feat)[-15:]:
            markers.append({
                "time": sig.timestamp,
                "position": "belowBar" if sig.side == "LONG" else "aboveBar",
                "color": "#26a69a" if sig.side == "LONG" else "#ef5350",
                "shape": "circle",
                "text": "ORB",
            })

        return {"lines": lines[-16:], "zones": zones[-8:], "markers": markers}
