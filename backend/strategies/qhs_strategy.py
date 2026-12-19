"""
Quant Hydra — backend/strategies/qhs_strategy.py
=================================================
QHS Strategy (`qhs-strategy`): Adaptive Two-Tier LuxAlgo Trendline Break + Liquidity + FVG/iFVG System.

Zero Look-Ahead Bias (`[0..i]` strictly causal, vectorized helpers, NaN-free):
  - Non-repainting LuxAlgo Trendlines with Breaks (`length = 14`, selectable
    `calc_method` in `ATR | Stdev | Linreg`, `backpaint = False`), firing confirmed
    `B` (bullish descending-TL break) and `S` (bearish ascending-TL break) markers
    only on candle close.
  - Two Adaptive Execution Tiers:
      * Method 1 (Core — 0.5x Risk, 1:2 RR):
          Triggered on confirmed `B` / `S` break close/retest when price has either
          swept nearby liquidity (`EQH`, `EQL`, session extreme, or liquidation cluster
          within `<= 1.0 * ATR`) OR has an unobstructed opposing liquidity pool at
          `>= 1:2 RR`. SL sits beyond the breakout pivot swing.
      * Method 2 (Full Confluence A+ — 1.0x Risk, TP1 2R partial + BE -> TP2 2.5R+):
          Requires all 5 pillars:
            1. Confirmed LuxAlgo Trendline Break (`B` or `S`)
            2. Nearby Liquidity Sweep + clear opposing liquidity draw
            3. Price Action Confirmation (displacement body / engulfing / rejection wick)
            4. HTF Market Trend Alignment (`1H / 4H / Daily` structure & BOS/CHoCH)
            5. Retracement / FVG (`>= 0.25 * ATR`) / iFVG / `0.50–0.705` Fib mitigation
               overlapping the broken trendline (no chasing extended breakout bars).
  - Adaptive Self-Tuning:
      Reads live SQLite `strategy_paper_trades` Method 1 vs Method 2 Win Rate & Profit Factor
      and dynamically tightens the FVG/ATR threshold and low-volume/chop filtering to sustain
      positive expectancy.
"""

from __future__ import annotations

import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from backend.indicators import (
    _clean_float,
    _normalize_ohlcv_df,
    _true_range,
    _wilder_rma,
    calc_lux_trendlines,
)
from backend.whale_psychology import (
    apply_whale_trap_filter_and_shield,
    compute_causal_whale_arrays,
)
from core.storage import _SQLITE_DB
from core.strategy_primitives import (
    AlphaColumnCache,
    BaseStrategy,
    TradeSignal,
    infer_resolution_from_df,
)


def _normalize_slope_mode(raw: Optional[str]) -> Literal["ATR", "Stdev", "Linreg"]:
    mode = str(raw or "ATR").strip().lower()
    if mode == "stdev":
        return "Stdev"
    if mode == "linreg":
        return "Linreg"
    return "ATR"


def get_qhs_adaptive_tuning(
    symbol: str = "ETHUSD",
    resolution: str = "15m",
    *,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Query SQLite `strategy_paper_trades` for Method 1 vs Method 2 live paper-trade
    Win Rate & Profit Factor so QHS self-tunes filtering causally.
    """
    db_file = Path(db_path) if db_path is not None else _SQLITE_DB
    sym = str(symbol or "ETHUSD").upper()
    res = str(resolution or "15m")

    m1 = {"wins": 0, "losses": 0, "trades": 0, "win_rate": 0.0, "profit_factor": 1.0, "pos_r": 0.0, "neg_r": 0.0}
    m2 = {"wins": 0, "losses": 0, "trades": 0, "win_rate": 0.0, "profit_factor": 1.0, "pos_r": 0.0, "neg_r": 0.0}

    if not db_file.exists():
        return {
            "symbol": sym,
            "resolution": res,
            "method1": {k: m1[k] for k in ("wins", "losses", "trades", "win_rate", "profit_factor")},
            "method2": {k: m2[k] for k in ("wins", "losses", "trades", "win_rate", "profit_factor")},
            "m1_underperforming": False,
            "base_fvg_atr_floor": 0.25,
        }

    try:
        with sqlite3.connect(db_file) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT strategy_id, outcome, r_multiple, detail
                FROM strategy_paper_trades
                WHERE symbol = ? AND resolution = ? AND status = 'CLOSED'
                  AND (strategy_id IN ('qhs_strategy', 'qhs_method1', 'qhs_method2')
                       OR detail LIKE '[M1%' OR detail LIKE '[M2%')
                """,
                (sym, res),
            ).fetchall()
    except Exception:
        rows = []

    for r in rows:
        sid = str(r["strategy_id"] or "")
        det = str(r["detail"] or "").upper()
        outcome = str(r["outcome"] or "").upper()
        rm = float(r["r_multiple"] or 0.0)
        bucket = None
        if sid == "qhs_method2" or "[M2" in det or "METHOD 2" in det or "METHOD_2" in det:
            bucket = m2
        elif sid == "qhs_method1" or "[M1" in det or "METHOD 1" in det or "METHOD_1" in det:
            bucket = m1
        else:
            bucket = m1
        bucket["trades"] += 1
        if outcome == "WIN" or rm > 0.0:
            bucket["wins"] += 1
            bucket["pos_r"] += max(0.0, rm)
        elif outcome == "LOSS" or rm < 0.0:
            bucket["losses"] += 1
            bucket["neg_r"] += abs(rm)

    for b in (m1, m2):
        t = b["trades"]
        b["win_rate"] = round((b["wins"] / t) * 100.0, 2) if t > 0 else 0.0
        if b["neg_r"] > 1e-9:
            b["profit_factor"] = round(b["pos_r"] / b["neg_r"], 2)
        elif b["pos_r"] > 0.0:
            b["profit_factor"] = 2.5
        else:
            b["profit_factor"] = 1.0

    m1_underperforming = m1["trades"] >= 4 and (m1["profit_factor"] < 0.95 or m1["win_rate"] < 38.0)
    base_floor = 0.32 if m1_underperforming else 0.25

    return {
        "symbol": sym,
        "resolution": res,
        "method1": {k: m1[k] for k in ("wins", "losses", "trades", "win_rate", "profit_factor")},
        "method2": {k: m2[k] for k in ("wins", "losses", "trades", "win_rate", "profit_factor")},
        "m1_underperforming": m1_underperforming,
        "base_fvg_atr_floor": base_floor,
    }


def _nearest_pool_distance(
    side: str,
    entry: float,
    candidates: Sequence[float],
    min_dist: float,
) -> Optional[float]:
    valid: List[float] = []
    for raw in candidates:
        if raw is None:
            continue
        try:
            px = float(raw)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(px) or px <= 0.0:
            continue
        if side == "LONG" and px >= entry + min_dist:
            valid.append(px)
        elif side == "SHORT" and px <= entry - min_dist and px > 0.0:
            valid.append(px)
    if not valid:
        return None
    return min(valid) if side == "LONG" else max(valid)


def _has_opposing_obstacle(
    side: str,
    entry: float,
    target_px: float,
    atr: float,
    obstacles: Sequence[float],
) -> bool:
    buf = max(0.85 * atr, entry * 1e-4)
    for raw in obstacles:
        if raw is None:
            continue
        try:
            px = float(raw)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(px) or px <= 0.0:
            continue
        if side == "LONG" and (entry + 0.15 * atr) < px < min(entry + buf, target_px - 0.15 * atr):
            return True
        if side == "SHORT" and max(entry - buf, target_px + 0.15 * atr) < px < (entry - 0.15 * atr):
            return True
    return False


class QHSStrategy(BaseStrategy):
    name = "qhs-strategy"
    display_name = "QHS Strategy"

    def __init__(
        self,
        tl_length: int = 14,
        slope_mult: float = 1.0,
        calc_method: str = "ATR",
        cooldown_bars: int = 3,
        entry_mode: str = "aggressive",
        db_path: Optional[Path] = None,
        **kwargs: Any,
    ) -> None:
        self.tl_length = max(5, int(tl_length))
        self.slope_mult = max(0.25, float(slope_mult))
        raw_method = kwargs.get("slope_mode", calc_method)
        self.calc_method = _normalize_slope_mode(raw_method)
        self.cooldown_bars = max(1, int(cooldown_bars))
        self.entry_mode = str(entry_mode or "aggressive").strip().lower()
        self.db_path = Path(db_path) if db_path is not None else _SQLITE_DB

    def _scan_qhs(self, df_feat: pd.DataFrame) -> Dict[str, Any]:
        """Causal scan running LuxAlgo TL breaks, FVG/iFVG tracker, Method 1 & Method 2."""
        if df_feat is None or df_feat.empty or len(df_feat) < 35:
            return {
                "tl": {"segments": [], "breaks": [], "latest": {}},
                "fvg_zones": [],
                "markers": [],
                "signals": [],
                "adaptive": {"base_fvg_atr_floor": 0.25, "m1_underperforming": False, "tightened_bars": 0},
                "alpha_cache": AlphaColumnCache(df_feat) if df_feat is not None and not df_feat.empty else None,
            }

        res = infer_resolution_from_df(df_feat)
        sym = str((getattr(df_feat, "attrs", None) or {}).get("symbol") or "ETHUSD").upper()
        adaptive_sql = get_qhs_adaptive_tuning(sym, res, db_path=self.db_path)

        work_raw = _normalize_ohlcv_df(df_feat)
        # Preserve original timestamp index alongside 0..n-1 row indexing
        ts_arr = df_feat.index.to_numpy(dtype=np.int64)
        n = len(df_feat)
        opens = np.nan_to_num(df_feat["open"].to_numpy(dtype=float), nan=0.0)
        highs = np.nan_to_num(df_feat["high"].to_numpy(dtype=float), nan=0.0)
        lows = np.nan_to_num(df_feat["low"].to_numpy(dtype=float), nan=0.0)
        closes = np.nan_to_num(df_feat["close"].to_numpy(dtype=float), nan=0.0)
        vols = (
            np.nan_to_num(df_feat["volume"].to_numpy(dtype=float), nan=1.0)
            if "volume" in df_feat.columns
            else np.ones(n, dtype=float)
        )
        vol_ma20 = (
            pd.Series(vols).rolling(20, min_periods=1).mean().fillna(1.0).to_numpy(dtype=float)
        )

        if "atr_14" in df_feat.columns:
            raw_atr = df_feat["atr_14"].to_numpy(dtype=float)
        else:
            tr_s = _true_range(work_raw["high"], work_raw["low"], work_raw["close"])
            raw_atr = _wilder_rma(tr_s, 14).bfill().ffill().to_numpy(dtype=float)
        atrs = np.where(np.isfinite(raw_atr) & (raw_atr > 0.0), raw_atr, np.maximum(closes * 0.005, 1e-4))
        adx_arr = (
            np.nan_to_num(df_feat["adx_14"].to_numpy(dtype=float), nan=20.0)
            if "adx_14" in df_feat.columns
            else np.full(n, 20.0)
        )

        tl = calc_lux_trendlines(
            df_feat,
            length=self.tl_length,
            slope_mult=self.slope_mult,
            calc_method=self.calc_method,
            backpaint=False,
        )
        upper_arr = tl.get("upper") or [None] * n
        lower_arr = tl.get("lower") or [None] * n

        # Map non-repainting break timestamps -> break record (B for BULL_BREAK, S for BEAR_BREAK)
        break_by_ts: Dict[int, Dict[str, Any]] = {}
        raw_breaks = tl.get("breaks") or []
        # Reconstruct full break map across all bars from breaks + crossing check if >30 breaks
        for br in raw_breaks:
            bt = int(br.get("time") or 0)
            bside = str(br.get("side") or "").upper()
            lbl = "B" if bside == "BULL_BREAK" else "S"
            break_by_ts[bt] = {**br, "qhs_label": lbl}

        whale_arr = compute_causal_whale_arrays(df_feat)
        eqh_arr = whale_arr.get("eqh_levels", np.full(n, np.nan))
        eql_arr = whale_arr.get("eql_levels", np.full(n, np.nan))
        bull_idm = whale_arr.get("bull_inducement", np.zeros(n, dtype=bool))
        bear_idm = whale_arr.get("bear_inducement", np.zeros(n, dtype=bool))

        sw_hi = df_feat["swing_high_20"].to_numpy(dtype=float) if "swing_high_20" in df_feat.columns else pd.Series(highs).rolling(20).max().shift(1).to_numpy()
        sw_lo = df_feat["swing_low_20"].to_numpy(dtype=float) if "swing_low_20" in df_feat.columns else pd.Series(lows).rolling(20).min().shift(1).to_numpy()
        asia_hi = df_feat["asia_high"].to_numpy(dtype=float) if "asia_high" in df_feat.columns else np.full(n, np.nan)
        asia_lo = df_feat["asia_low"].to_numpy(dtype=float) if "asia_low" in df_feat.columns else np.full(n, np.nan)
        pdh_arr = df_feat["pdh"].to_numpy(dtype=float) if "pdh" in df_feat.columns else np.full(n, np.nan)
        pdl_arr = df_feat["pdl"].to_numpy(dtype=float) if "pdl" in df_feat.columns else np.full(n, np.nan)
        ext_hi = df_feat["external_high"].to_numpy(dtype=float) if "external_high" in df_feat.columns else sw_hi
        ext_lo = df_feat["external_low"].to_numpy(dtype=float) if "external_low" in df_feat.columns else sw_lo
        liq_short_px = df_feat["nearest_short_liq_price"].to_numpy(dtype=float) if "nearest_short_liq_price" in df_feat.columns else np.full(n, np.nan)
        liq_long_px = df_feat["nearest_long_liq_price"].to_numpy(dtype=float) if "nearest_long_liq_price" in df_feat.columns else np.full(n, np.nan)
        post_liq_bull = df_feat["post_liq_flush_bull"].to_numpy(dtype=bool) if "post_liq_flush_bull" in df_feat.columns else np.zeros(n, dtype=bool)
        post_liq_bear = df_feat["post_liq_flush_bear"].to_numpy(dtype=bool) if "post_liq_flush_bear" in df_feat.columns else np.zeros(n, dtype=bool)
        bull_sweep_col = df_feat["bull_sweep"].to_numpy(dtype=bool) if "bull_sweep" in df_feat.columns else np.zeros(n, dtype=bool)
        bear_sweep_col = df_feat["bear_sweep"].to_numpy(dtype=bool) if "bear_sweep" in df_feat.columns else np.zeros(n, dtype=bool)
        int_bull_sw = df_feat["internal_sweep_bull"].to_numpy(dtype=bool) if "internal_sweep_bull" in df_feat.columns else np.zeros(n, dtype=bool)
        int_bear_sw = df_feat["internal_sweep_bear"].to_numpy(dtype=bool) if "internal_sweep_bear" in df_feat.columns else np.zeros(n, dtype=bool)
        bull_disp = df_feat["bull_displacement"].to_numpy(dtype=bool) if "bull_displacement" in df_feat.columns else np.zeros(n, dtype=bool)
        bear_disp = df_feat["bear_displacement"].to_numpy(dtype=bool) if "bear_displacement" in df_feat.columns else np.zeros(n, dtype=bool)

        h1_arr = df_feat["h1_bias"].astype(str).to_numpy() if "h1_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
        h4_arr = df_feat["h4_bias"].astype(str).to_numpy() if "h4_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
        d1_arr = df_feat["daily_bias"].astype(str).to_numpy() if "daily_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
        m15_arr = df_feat["m15_bias"].astype(str).to_numpy() if "m15_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
        sess_arr = df_feat["session"].astype(str).to_numpy() if "session" in df_feat.columns else np.full(n, "OFF_PEAK", dtype=object)
        reg_arr = df_feat["market_regime"].astype(str).to_numpy() if "market_regime" in df_feat.columns else np.full(n, "RANGING_CHOP", dtype=object)

        alpha_cache = AlphaColumnCache(df_feat)
        signals: List[TradeSignal] = []
        fvg_zones: List[Dict[str, Any]] = []
        active_fvgs: List[Dict[str, Any]] = []
        chart_markers: List[Dict[str, Any]] = []

        pending_m2: Optional[Dict[str, Any]] = None
        last_sig_idx = -999
        tightened_bars = 0
        bar_step = int(np.median(np.diff(ts_arr))) if n > 1 else 900

        base_floor = float(adaptive_sql.get("base_fvg_atr_floor", 0.25))
        m1_weak = bool(adaptive_sql.get("m1_underperforming", False))

        # Causal bar-by-bar scan (strictly uses [0..i])
        for i in range(max(20, self.tl_length + 4), n):
            ts_i = int(ts_arr[i])
            c_i = float(closes[i])
            o_i = float(opens[i])
            h_i = float(highs[i])
            l_i = float(lows[i])
            atr_i = float(atrs[i])
            if not (math.isfinite(c_i) and c_i > 0.0 and math.isfinite(atr_i) and atr_i > 0.0):
                continue

            rel_vol = float(vols[i]) / max(float(vol_ma20[i]), 1e-9)
            sess_i = str(sess_arr[i])
            reg_i = str(reg_arr[i])
            adx_i = float(adx_arr[i])

            # Self-Tuning FVG / ATR Filter: tighten automatically during low volume or chop
            is_low_vol_sess = rel_vol < 0.85 or (sess_i == "OFF_PEAK" and rel_vol < 1.15)
            is_high_chop = reg_i == "RANGING_CHOP" or adx_i < 18.0
            dyn_fvg_min_atr = base_floor
            if is_low_vol_sess and is_high_chop:
                dyn_fvg_min_atr = min(0.45, base_floor + 0.16)
                tightened_bars += 1
            elif is_low_vol_sess or is_high_chop:
                dyn_fvg_min_atr = min(0.40, base_floor + 0.10)
                tightened_bars += 1

            # 1) Track causal FVGs and Inversion FVGs (iFVG)
            if i >= 2:
                gap_bull = float(lows[i]) - float(highs[i - 2])
                if closes[i - 1] > opens[i - 1] and gap_bull >= dyn_fvg_min_atr * atr_i:
                    z_bull = {
                        "id": f"qhs_fvg_bull_{ts_i}",
                        "dir": "BULL",
                        "kind": "FVG",
                        "top": round(float(lows[i]), 4),
                        "bottom": round(float(highs[i - 2]), 4),
                        "created_idx": i,
                        "t1": ts_i,
                        "t2": ts_i + bar_step * 12,
                        "mitigated": False,
                        "color": "rgba(38, 166, 154, 0.18)",
                        "label": "QHS Bull FVG",
                    }
                    active_fvgs.append(z_bull)
                    fvg_zones.append(z_bull)

                gap_bear = float(lows[i - 2]) - float(highs[i])
                if closes[i - 1] < opens[i - 1] and gap_bear >= dyn_fvg_min_atr * atr_i:
                    z_bear = {
                        "id": f"qhs_fvg_bear_{ts_i}",
                        "dir": "BEAR",
                        "kind": "FVG",
                        "top": round(float(lows[i - 2]), 4),
                        "bottom": round(float(highs[i]), 4),
                        "created_idx": i,
                        "t1": ts_i,
                        "t2": ts_i + bar_step * 12,
                        "mitigated": False,
                        "color": "rgba(239, 83, 80, 0.18)",
                        "label": "QHS Bear FVG",
                    }
                    active_fvgs.append(z_bear)
                    fvg_zones.append(z_bear)

            # Update mitigation & Inversion FVG flips on candle close
            next_fvgs: List[Dict[str, Any]] = []
            for z in active_fvgs:
                if (i - int(z["created_idx"])) > 28:
                    continue
                z_top = float(z["top"])
                z_bot = float(z["bottom"])
                if z["created_idx"] < i:
                    if z["dir"] == "BEAR" and z["kind"] == "FVG" and c_i > z_top:
                        # Broken Bearish FVG flips into Bullish iFVG
                        z_inv = {
                            "id": f"qhs_ifvg_bull_{ts_i}_{z['created_idx']}",
                            "dir": "BULL",
                            "kind": "iFVG",
                            "top": z_top,
                            "bottom": z_bot,
                            "created_idx": i,
                            "t1": ts_i,
                            "t2": ts_i + bar_step * 12,
                            "mitigated": False,
                            "color": "rgba(16, 185, 129, 0.22)",
                            "label": "QHS Bull iFVG",
                        }
                        next_fvgs.append(z_inv)
                        fvg_zones.append(z_inv)
                        continue
                    if z["dir"] == "BULL" and z["kind"] == "FVG" and c_i < z_bot:
                        # Broken Bullish FVG flips into Bearish iFVG
                        z_inv = {
                            "id": f"qhs_ifvg_bear_{ts_i}_{z['created_idx']}",
                            "dir": "BEAR",
                            "kind": "iFVG",
                            "top": z_top,
                            "bottom": z_bot,
                            "created_idx": i,
                            "t1": ts_i,
                            "t2": ts_i + bar_step * 12,
                            "mitigated": False,
                            "color": "rgba(244, 63, 94, 0.22)",
                            "label": "QHS Bear iFVG",
                        }
                        next_fvgs.append(z_inv)
                        fvg_zones.append(z_inv)
                        continue
                next_fvgs.append(z)
            active_fvgs = next_fvgs[-16:]

            # 2) Detect confirmed LuxAlgo Trendline Break on bar close
            brk_info = break_by_ts.get(ts_i)
            u_val = _clean_float(upper_arr[i])
            l_val = _clean_float(lower_arr[i])
            u_prev = _clean_float(upper_arr[i - 1]) if i > 0 else None
            l_prev = _clean_float(lower_arr[i - 1]) if i > 0 else None

            break_side: Optional[Literal["LONG", "SHORT"]] = None
            tl_px_at_break: Optional[float] = None
            if brk_info is not None:
                b_side_str = str(brk_info.get("side") or "").upper()
                break_side = "LONG" if b_side_str == "BULL_BREAK" else "SHORT"
                tl_px_at_break = _clean_float(brk_info.get("line_price"))
            else:
                # Direct fallback crossover detection in case >30 historical breaks exist
                if u_val is not None and u_prev is not None and c_i > u_val and closes[i - 1] <= u_prev:
                    break_side = "LONG"
                    tl_px_at_break = u_val
                elif l_val is not None and l_prev is not None and c_i < l_val and closes[i - 1] >= l_prev:
                    break_side = "SHORT"
                    tl_px_at_break = l_val

            if break_side is not None:
                is_bull_brk = break_side == "LONG"
                lbl_bs = "B" if is_bull_brk else "S"
                chart_markers.append({
                    "time": ts_i,
                    "position": "belowBar" if is_bull_brk else "aboveBar",
                    "color": "#26A69A" if is_bull_brk else "#EF5350",
                    "shape": "arrowUp" if is_bull_brk else "arrowDown",
                    "text": lbl_bs,
                    "price": round(l_i if is_bull_brk else h_i, 4),
                    "detail": (
                        f"QHS LuxAlgo {lbl_bs} ({self.calc_method} TL) @ "
                        f"${(tl_px_at_break or c_i):.2f}"
                    ),
                })

                # Evaluate sweep proximity (`<= 1.0 * ATR`) over recent 8 bars
                w_lo = max(0, i - 8)
                bull_levels_near = (eql_arr[i], asia_lo[i], pdl_arr[i], sw_lo[i], liq_long_px[i])
                bear_levels_near = (eqh_arr[i], asia_hi[i], pdh_arr[i], sw_hi[i], liq_short_px[i])

                if is_bull_brk:
                    swept_near = bool(
                        np.any(bull_sweep_col[w_lo : i + 1])
                        or np.any(int_bull_sw[w_lo : i + 1])
                        or np.any(bull_idm[w_lo : i + 1])
                        or np.any(post_liq_bull[w_lo : i + 1])
                        or any(
                            np.isfinite(float(lvl))
                            and float(np.min(lows[w_lo : i + 1])) <= float(lvl) + 0.15 * atr_i
                            and float(np.min(lows[w_lo : i + 1])) >= float(lvl) - 1.5 * atr_i
                            for lvl in bull_levels_near
                            if lvl is not None and np.isfinite(lvl)
                        )
                    )
                    piv_lo = float(np.min(lows[max(0, i - 6) : i + 1]))
                    sl_cand = piv_lo - 0.15 * atr_i
                    risk_m1 = float(np.clip(c_i - sl_cand, 0.45 * atr_i, 2.2 * atr_i))
                    sl_m1 = round(max(c_i * 0.01, c_i - risk_m1), 4)
                    opp_pool = _nearest_pool_distance(
                        "LONG", c_i, (eqh_arr[i], asia_hi[i], pdh_arr[i], sw_hi[i], ext_hi[i], liq_short_px[i]), 2.0 * risk_m1
                    )
                    unobstructed_2r = (
                        opp_pool is not None
                        and not _has_opposing_obstacle("LONG", c_i, opp_pool, atr_i, (eqh_arr[i], sw_hi[i]))
                    )
                    sw_origin = piv_lo
                    imp_hi = float(np.max(highs[max(0, i - 2) : i + 1]))
                    fib_lo = sw_origin + (imp_hi - sw_origin) * (1.0 - 0.705)
                    fib_hi = sw_origin + (imp_hi - sw_origin) * 0.50
                else:
                    swept_near = bool(
                        np.any(bear_sweep_col[w_lo : i + 1])
                        or np.any(int_bear_sw[w_lo : i + 1])
                        or np.any(bear_idm[w_lo : i + 1])
                        or np.any(post_liq_bear[w_lo : i + 1])
                        or any(
                            np.isfinite(float(lvl))
                            and float(np.max(highs[w_lo : i + 1])) >= float(lvl) - 0.15 * atr_i
                            and float(np.max(highs[w_lo : i + 1])) <= float(lvl) + 1.5 * atr_i
                            for lvl in bear_levels_near
                            if lvl is not None and np.isfinite(lvl)
                        )
                    )
                    piv_hi = float(np.max(highs[max(0, i - 6) : i + 1]))
                    sl_cand = piv_hi + 0.15 * atr_i
                    risk_m1 = float(np.clip(sl_cand - c_i, 0.45 * atr_i, 2.2 * atr_i))
                    sl_m1 = round(c_i + risk_m1, 4)
                    opp_pool = _nearest_pool_distance(
                        "SHORT", c_i, (eql_arr[i], asia_lo[i], pdl_arr[i], sw_lo[i], ext_lo[i], liq_long_px[i]), 2.0 * risk_m1
                    )
                    unobstructed_2r = (
                        opp_pool is not None
                        and not _has_opposing_obstacle("SHORT", c_i, opp_pool, atr_i, (eql_arr[i], sw_lo[i]))
                    )
                    sw_origin = piv_hi
                    imp_lo = float(np.min(lows[max(0, i - 2) : i + 1]))
                    fib_lo = imp_lo + (sw_origin - imp_lo) * 0.50
                    fib_hi = imp_lo + (sw_origin - imp_lo) * 0.705

                # Price action strength at break leg
                bar_rng = max(h_i - l_i, 1e-9)
                body_frac = abs(c_i - o_i) / bar_rng
                pa_strong = bool(
                    (bull_disp[i] if is_bull_brk else bear_disp[i])
                    or body_frac >= 0.48
                    or (is_bull_brk and c_i > o_i and c_i > highs[i - 1])
                    or ((not is_bull_brk) and c_i < o_i and c_i < lows[i - 1])
                )

                # Arm Method 2 A+ mitigation watch (prefer waiting for pullback unless aggressive M1 triggers)
                matching_fvg = [
                    z
                    for z in active_fvgs
                    if z["dir"] == ("BULL" if is_bull_brk else "BEAR") and z["created_idx"] >= i - 4
                ]
                pending_m2 = {
                    "side": break_side,
                    "break_idx": i,
                    "break_ts": ts_i,
                    "tl_price": float(tl_px_at_break or c_i),
                    "swept_near": swept_near,
                    "opp_pool": opp_pool,
                    "pa_strong": pa_strong,
                    "sw_extreme": sw_origin,
                    "fib_zone": (round(min(fib_lo, fib_hi), 4), round(max(fib_lo, fib_hi), 4)),
                    "fvgs": matching_fvg,
                    "m2_fired": False,
                }

                # Method 1 (Core Signal): Trendline Break + Liquidity Nearby (or >= 1:2 RR unobstructed) -> 0.5x risk, 1:2 RR
                skip_m1_chop = m1_weak and (is_low_vol_sess and is_high_chop)
                if (
                    self.entry_mode != "conservative"
                    and not skip_m1_chop
                    and (i - last_sig_idx) >= self.cooldown_bars
                    and (swept_near or unobstructed_2r)
                ):
                    tp_m1 = round(c_i + 2.0 * risk_m1 if is_bull_brk else c_i - 2.0 * risk_m1, 4)
                    if tp_m1 > 0.0:
                        why_liq = "Swept Liquidity<=1ATR" if swept_near else "Unobstructed>=2R Pool"
                        rsn = f"[M1 Core] QHS {lbl_bs} ({self.calc_method} TL) + {why_liq} · 0.5x Risk 1:2"
                        a_sc, a_sum = alpha_cache.score(i, break_side, rsn)
                        signals.append(
                            TradeSignal(
                                timestamp=ts_i,
                                datetime=datetime.fromtimestamp(ts_i, tz=timezone.utc).isoformat(),
                                side=break_side,
                                entry_price=round(c_i, 4),
                                stop_loss=sl_m1,
                                take_profit=tp_m1,
                                contracts=1,
                                risk_reward=2.0,
                                session=sess_i,
                                reason=rsn,
                                strategy=self.name,
                                alpha_score=int(np.clip(round(a_sc), 62, 92)),
                                human_summary=a_sum,
                                metadata={
                                    "qhs_method": "METHOD_1",
                                    "qhs_tier": "Method 1 (Core 0.5x)",
                                    "qhs_slope_mode": self.calc_method,
                                    "break_label": lbl_bs,
                                    "risk_multiplier": 0.5,
                                    "tp1_price": tp_m1,
                                    "tp1_rr": 2.0,
                                    "fvg_atr_threshold": round(dyn_fvg_min_atr, 3),
                                    "adaptive_tightened": is_low_vol_sess or is_high_chop,
                                    "tl_price": round(float(tl_px_at_break or c_i), 4),
                                },
                            )
                        )
                        last_sig_idx = i

            # 3) Check Method 2 (Full Confluence A+ Setup — FVG/iFVG/Fib Mitigation Entry, 1.0x Risk, 1:2 TP1 -> 1:2.5+ TP2)
            if (
                pending_m2 is not None
                and not pending_m2["m2_fired"]
                and i > pending_m2["break_idx"]
                and (i - pending_m2["break_idx"]) <= 12
                and (i - last_sig_idx) >= self.cooldown_bars
            ):
                p_side = pending_m2["side"]
                is_bull_m2 = p_side == "LONG"

                # Pillar 2: Liquidity Sweep + clear opposing draw
                liq_pillar = bool(
                    pending_m2["swept_near"]
                    and (
                        pending_m2["opp_pool"] is not None
                        or any(
                            np.isfinite(float(p))
                            for p in (
                                (eqh_arr[i], asia_hi[i], pdh_arr[i], ext_hi[i], liq_short_px[i])
                                if is_bull_m2
                                else (eql_arr[i], asia_lo[i], pdl_arr[i], ext_lo[i], liq_long_px[i])
                            )
                            if p is not None
                        )
                    )
                )

                # Pillar 4: HTF Market Trend Alignment (1H / 4H / Daily + M15 structure)
                h1_b = str(h1_arr[i]).upper()
                h4_b = str(h4_arr[i]).upper()
                d1_b = str(d1_arr[i]).upper()
                m15_b = str(m15_arr[i]).upper()
                if is_bull_m2:
                    htf_ok = (h1_b == "BULLISH" or h4_b == "BULLISH" or d1_b == "BULLISH") and not (
                        h1_b == "BEARISH" and h4_b == "BEARISH"
                    )
                    if not htf_ok and m15_b == "BULLISH" and h1_b != "BEARISH":
                        htf_ok = True
                else:
                    htf_ok = (h1_b == "BEARISH" or h4_b == "BEARISH" or d1_b == "BEARISH") and not (
                        h1_b == "BULLISH" and h4_b == "BULLISH"
                    )
                    if not htf_ok and m15_b == "BEARISH" and h1_b != "BULLISH":
                        htf_ok = True

                # Pillar 3: Price Action Confirmation (break displacement OR current rejection/engulfing bounce)
                bar_rng = max(h_i - l_i, 1e-9)
                low_wick = min(o_i, c_i) - l_i
                up_wick = h_i - max(o_i, c_i)
                body_sz = max(abs(c_i - o_i), 1e-9)
                pa_bounce = (
                    (c_i >= o_i or low_wick >= 1.2 * body_sz or (c_i - l_i) / bar_rng >= 0.45)
                    if is_bull_m2
                    else (c_i <= o_i or up_wick >= 1.2 * body_sz or (h_i - c_i) / bar_rng >= 0.45)
                )
                pa_pillar = bool(pending_m2["pa_strong"] and pa_bounce)

                # Pillar 5: Retracement into FVG (>= dyn_fvg_min_atr*ATR), iFVG, or 0.50-0.705 Fib overlapping broken TL
                mit_zone: Optional[Dict[str, Any]] = None
                cand_zones = [
                    z
                    for z in active_fvgs
                    if z["dir"] == ("BULL" if is_bull_m2 else "BEAR")
                    and z["created_idx"] < i
                    and (i - int(z["created_idx"])) <= 14
                ]
                for z in reversed(cand_zones):
                    zt = float(z["top"])
                    zb = float(z["bottom"])
                    touched = (l_i <= zt + 0.15 * atr_i and h_i >= zb - 0.15 * atr_i and c_i >= zb - 0.25 * atr_i) if is_bull_m2 else (h_i >= zb - 0.15 * atr_i and l_i <= zt + 0.15 * atr_i and c_i <= zt + 0.25 * atr_i)
                    if touched:
                        mit_zone = z
                        break

                if mit_zone is None:
                    f_lo, f_hi = pending_m2["fib_zone"]
                    tl_p = pending_m2["tl_price"]
                    tl_overlaps_fib = abs(0.5 * (f_lo + f_hi) - tl_p) <= max(1.2 * atr_i, (f_hi - f_lo) * 1.5)
                    fib_touched = (l_i <= f_hi + 0.10 * atr_i and h_i >= f_lo - 0.10 * atr_i) if is_bull_m2 else (h_i >= f_lo - 0.10 * atr_i and l_i <= f_hi + 0.10 * atr_i)
                    if tl_overlaps_fib and fib_touched:
                        mit_zone = {
                            "id": f"qhs_fib_{pending_m2['break_ts']}",
                            "dir": "BULL" if is_bull_m2 else "BEAR",
                            "kind": "FIB_OTE",
                            "top": round(f_hi, 4),
                            "bottom": round(f_lo, 4),
                            "created_idx": pending_m2["break_idx"],
                            "t1": int(pending_m2["break_ts"]),
                            "t2": ts_i + bar_step * 10,
                            "mitigated": False,
                            "color": "rgba(59, 130, 246, 0.16)",
                            "label": f"QHS {'Bull' if is_bull_m2 else 'Bear'} 0.50-0.705 Fib",
                        }
                        fvg_zones.append(mit_zone)

                if liq_pillar and htf_ok and pa_pillar and mit_zone is not None:
                    sw_ext = float(pending_m2["sw_extreme"])
                    zone_bot = float(mit_zone["bottom"])
                    zone_top = float(mit_zone["top"])
                    if is_bull_m2:
                        struct_stop = min(sw_ext, zone_bot) - 0.15 * atr_i
                        risk_m2 = float(np.clip(c_i - struct_stop, 0.45 * atr_i, 2.2 * atr_i))
                        sl_m2 = round(max(c_i * 0.01, c_i - risk_m2), 4)
                        tp1_m2 = round(c_i + 2.0 * risk_m2, 4)
                        opp_target = _nearest_pool_distance(
                            "LONG",
                            c_i,
                            (eqh_arr[i], asia_hi[i], pdh_arr[i], ext_hi[i], liq_short_px[i]),
                            2.5 * risk_m2,
                        )
                        tp2_cand = c_i + 2.6 * risk_m2
                        if opp_target is not None:
                            tp2_cand = min(opp_target, c_i + 3.8 * risk_m2)
                        tp2_m2 = round(max(tp2_cand, c_i + 2.5 * risk_m2), 4)
                        real_rr = round((tp2_m2 - c_i) / max(risk_m2, 1e-9), 2)
                    else:
                        struct_stop = max(sw_ext, zone_top) + 0.15 * atr_i
                        risk_m2 = float(np.clip(struct_stop - c_i, 0.45 * atr_i, 2.2 * atr_i))
                        sl_m2 = round(c_i + risk_m2, 4)
                        tp1_m2 = round(max(c_i * 0.01, c_i - 2.0 * risk_m2), 4)
                        opp_target = _nearest_pool_distance(
                            "SHORT",
                            c_i,
                            (eql_arr[i], asia_lo[i], pdl_arr[i], ext_lo[i], liq_long_px[i]),
                            2.5 * risk_m2,
                        )
                        tp2_cand = max(c_i * 0.01, c_i - 2.6 * risk_m2)
                        if opp_target is not None:
                            tp2_cand = max(opp_target, c_i - 3.8 * risk_m2)
                        tp2_m2 = round(max(c_i * 0.01, min(tp2_cand, c_i - 2.5 * risk_m2)), 4)
                        real_rr = round((c_i - tp2_m2) / max(risk_m2, 1e-9), 2)

                    if tp2_m2 > 0.0 and real_rr >= 2.45:
                        z_kind = str(mit_zone["kind"])
                        lbl_bs = "B" if is_bull_m2 else "S"
                        rsn = (
                            f"[M2 A+] QHS {lbl_bs} ({self.calc_method}) + {z_kind} Mitigation "
                            f"+ HTF {h1_b}/{h4_b} · 1.0x Risk TP1 2R BE -> TP2 {real_rr}R"
                        )
                        a_sc, a_sum = alpha_cache.score(i, p_side, rsn)
                        signals.append(
                            TradeSignal(
                                timestamp=ts_i,
                                datetime=datetime.fromtimestamp(ts_i, tz=timezone.utc).isoformat(),
                                side=p_side,
                                entry_price=round(c_i, 4),
                                stop_loss=sl_m2,
                                take_profit=tp2_m2,
                                contracts=1,
                                risk_reward=real_rr,
                                session=sess_i,
                                reason=rsn,
                                strategy=self.name,
                                alpha_score=int(np.clip(round(a_sc + 12), 78, 99)),
                                human_summary=a_sum,
                                metadata={
                                    "qhs_method": "METHOD_2",
                                    "qhs_tier": "Method 2 (A+ 1.0x)",
                                    "qhs_slope_mode": self.calc_method,
                                    "break_label": lbl_bs,
                                    "mitigation_kind": z_kind,
                                    "entry_zone": [round(zone_bot, 4), round(zone_top, 4)],
                                    "risk_multiplier": 1.0,
                                    "partial_tp1_pct": 0.60,
                                    "tp1_price": tp1_m2,
                                    "tp1_rr": 2.0,
                                    "tp2_price": tp2_m2,
                                    "tp2_rr": real_rr,
                                    "tp3_price": tp2_m2,
                                    "tp3_rr": real_rr,
                                    "trailing_rule": "TP1_60PCT_BE_RUNNER_TP2",
                                    "htf_bias_1h": h1_b,
                                    "htf_bias_4h": h4_b,
                                    "fvg_atr_threshold": round(dyn_fvg_min_atr, 3),
                                    "adaptive_tightened": is_low_vol_sess or is_high_chop,
                                    "tl_price": round(float(pending_m2["tl_price"]), 4),
                                },
                            )
                        )
                        pending_m2["m2_fired"] = True
                        last_sig_idx = i

        return {
            "tl": tl,
            "fvg_zones": fvg_zones[-12:],
            "markers": chart_markers[-24:],
            "signals": signals,
            "adaptive": {**adaptive_sql, "tightened_bars": tightened_bars},
            "alpha_cache": alpha_cache,
        }

    def generate_signals(
        self, df_feat: pd.DataFrame, context: Optional[Any] = None
    ) -> List[TradeSignal]:
        if df_feat is None or df_feat.empty or len(df_feat) < 35:
            return []
        scanned = self._scan_qhs(df_feat)
        sym = str((getattr(df_feat, "attrs", None) or {}).get("symbol") or "ETHUSD").upper()
        shielded = apply_whale_trap_filter_and_shield(
            scanned["signals"],
            df_feat,
            symbol=sym,
            entry_mode=self.entry_mode,
        )
        return shielded

    def get_chart_overlays(
        self,
        df_feat: pd.DataFrame,
        signals: Optional[List[TradeSignal]] = None,
    ) -> Dict[str, Any]:
        if df_feat is None or df_feat.empty or len(df_feat) < 35:
            return {"lines": [], "zones": [], "markers": []}

        scanned = self._scan_qhs(df_feat)
        tl = scanned["tl"]
        last_ts = int(df_feat.index[-1])
        ts_arr = df_feat.index.to_numpy(dtype=np.int64)
        bar_sec = int(np.median(np.diff(ts_arr))) if len(ts_arr) > 1 else 900

        lines: List[Dict[str, Any]] = []
        zones: List[Dict[str, Any]] = []
        markers: List[Dict[str, Any]] = list(scanned["markers"])

        # 1. Active LuxAlgo Upper & Lower Trendlines (drawn cleanly on chart)
        for seg in (tl.get("segments") or [])[-8:]:
            is_upper = str(seg.get("side", "UPPER")).upper() == "UPPER"
            clr = "#26A69A" if is_upper else "#EF5350"
            t1 = int(seg.get("t1") or last_ts)
            t2 = min(int(seg.get("t2") or last_ts), last_ts)
            if t2 < t1:
                continue
            p1 = float(seg.get("p1") or 0.0)
            p2 = float(seg.get("p2") or 0.0)
            broken = bool(seg.get("broken", False))
            lines.append({
                "id": f"qhs_tl_{seg.get('id', t1)}",
                "p1": {"time": t1, "price": round(p1, 4)},
                "p2": {"time": t2, "price": round(p2, 4)},
                "color": clr,
                "style": "dashed" if broken else "solid",
                "label": f"QHS {'UTL' if is_upper else 'LTL'}",
                "detail": f"QHS LuxAlgo {'Descending Upper' if is_upper else 'Ascending Lower'} TL ({self.calc_method}) {'Broken' if broken else 'Active'} @ ${p2:.2f}",
            })

        # 2. QHS FVG / iFVG / Fib Mitigation Zones
        for z in scanned["fvg_zones"][-8:]:
            t1 = int(z.get("t1") or last_ts)
            t2 = min(int(z.get("t2") or last_ts), last_ts)
            zones.append({
                "id": str(z.get("id")),
                "t1": t1,
                "t2": max(t1 + bar_sec, t2),
                "top": round(float(z["top"]), 4),
                "bottom": round(float(z["bottom"]), 4),
                "color": str(z.get("color") or "rgba(38, 166, 154, 0.16)"),
                "label": str(z.get("label") or "QHS FVG"),
                "mitigated": bool(z.get("mitigated", False)),
                "tier": "EXTREME_ORIGIN" if "iFVG" in str(z.get("kind", "")) else "DECISIONAL",
            })

        # 3. Latest setup TP1 (2R), TP2 (2.5R+), and SL rays
        sig_list = signals if signals is not None else self.generate_signals(df_feat)
        if sig_list:
            latest_sig = sig_list[-1]
            meta = latest_sig.metadata or {}
            t_end = max(last_ts, int(latest_sig.timestamp) + bar_sec * 6)
            sl_val = float(latest_sig.stop_loss)
            lines.append({
                "id": f"qhs_sl_{latest_sig.timestamp}",
                "p1": {"time": int(latest_sig.timestamp), "price": round(sl_val, 4)},
                "p2": {"time": t_end, "price": round(sl_val, 4)},
                "color": "#EF5350",
                "style": "dashed",
                "label": f"QHS SL ${sl_val:.2f}",
                "detail": f"{meta.get('qhs_tier', 'QHS')} Structural Stop Loss @ ${sl_val:.2f}",
            })
            tp1_val = _clean_float(meta.get("tp1_price"))
            tp2_val = _clean_float(meta.get("tp2_price"))
            if tp1_val is not None:
                lines.append({
                    "id": f"qhs_tp1_{latest_sig.timestamp}",
                    "p1": {"time": int(latest_sig.timestamp), "price": round(float(tp1_val), 4)},
                    "p2": {"time": t_end, "price": round(float(tp1_val), 4)},
                    "color": "#26A69A",
                    "style": "dashed",
                    "label": "TP1 (2R)",
                    "detail": f"QHS TP1 (2.0R Partial + Move SL to BE) @ ${float(tp1_val):.2f}",
                })
            if tp2_val is not None:
                tp2_rr = float(meta.get("tp2_rr") or latest_sig.risk_reward or 2.5)
                lines.append({
                    "id": f"qhs_tp2_{latest_sig.timestamp}",
                    "p1": {"time": int(latest_sig.timestamp), "price": round(float(tp2_val), 4)},
                    "p2": {"time": t_end, "price": round(float(tp2_val), 4)},
                    "color": "#10B981",
                    "style": "dashed",
                    "label": f"TP2 ({tp2_rr:.1f}R)",
                    "detail": f"QHS TP2 ({tp2_rr:.1f}R Opposing Liquidity Pool) @ ${float(tp2_val):.2f}",
                })

        return {"lines": lines, "zones": zones, "markers": markers}
