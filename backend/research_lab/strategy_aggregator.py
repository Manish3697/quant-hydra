"""
Quant Hydra — backend/research_lab/strategy_aggregator.py
==========================================================
Unified Strategy Signal Aggregator, Live SQLite Paper-Trade Observer, Strategy
Rank List, and Win-Rate-Weighted Multi-Mode Confluence Radar Engine.

Evaluates all 11 Quant Hydra strategy archetypes in one unified pass per candle close:
  1. BG Scalp
  2. Retracement Finder
  3. DLC Mechanical
  4. Liquidity Targeting
  5. Session Displacement ORB
  6. RP Strategy
  7. Validated Structure S&D 2.5R
  8. Donchian Breakout
  9. Trend Join Long
  10. Tori Trades Trendline
  11. Wyckoff Cycle
"""

from __future__ import annotations

import math
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from backend.indicators import (
    _clean_float,
    _normalize_ohlcv_df,
    _true_range,
    _wilder_rma,
    calc_lux_trendlines,
)
from backend.research_lab.indicator_experiments import (
    DEFAULT_SL_ATR_MULT,
    DEFAULT_TIMEOUT_BARS,
    _open_paper_trade_sync,
    compute_trust_badge,
    compute_vote_weight,
    evaluate_open_trades_on_bars,
    fetch_paper_stats_map,
    fetch_recent_paper_trades,
    simulate_signals_forward,
)
from backend.strategies.qhs_strategy import QHSStrategy, get_qhs_adaptive_tuning
from backend.strategies.retracement_finder import RetracementFinderStrategy
from core.features import compute_features
from core.storage import _SQLITE_DB, _ensure_quant_tables_sync
from core.strategies.brad_goh_structure import BradGohStructureStrategy
from core.strategies.rp_strategy import RPStrategy
from core.strategies.session_orb import SessionORBStrategy
from core.strategies.whale_bank_liquidity import WhaleBankLiquidityStrategy

_STRAT_CACHE_LOCK = threading.Lock()
_STRAT_CACHE: Dict[Tuple[str, str, int], Dict[str, Any]] = {}

UNIFIED_STRATEGY_CATALOG: List[Dict[str, str]] = [
    {"id": "qhs_strategy", "name": "QHS Strategy", "short": "QHS"},
    {"id": "bg_scalp", "name": "BG Scalp", "short": "BG Scalp"},
    {"id": "retracement_finder", "name": "Retracement Finder", "short": "Retrace"},
    {"id": "dlc_mechanical", "name": "DLC Mechanical", "short": "DLC Mech"},
    {"id": "liquidity_targeting", "name": "Liquidity Targeting", "short": "Liq Tgt"},
    {"id": "session_orb", "name": "Session Displacement ORB", "short": "Sess ORB"},
    {"id": "rp_strategy", "name": "RP Strategy", "short": "RP Strat"},
    {"id": "validated_sd_25r", "name": "Validated Structure S&D 2.5R", "short": "S&D 2.5R"},
    {"id": "donchian_breakout", "name": "Donchian Breakout", "short": "Donchian"},
    {"id": "trend_join_long", "name": "Trend Join Long", "short": "Trend Join"},
    {"id": "tori_trades_trendline", "name": "Tori Trades Trendline", "short": "Tori TL"},
    {"id": "wyckoff_cycle", "name": "Wyckoff Cycle", "short": "Wyckoff"},
]


def _build_strategy_arrays_from_signals(
    sigs: List[Any],
    ts_arr: np.ndarray,
    closes: np.ndarray,
    atrs: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, Optional[Dict[str, Any]], int]:
    """Map BaseStrategy TradeSignal list onto bar-aligned signal, SL, and TP arrays."""
    n = len(ts_arr)
    ts_to_idx = {int(ts_arr[i]): i for i in range(n)}
    sig_arr = np.zeros(n, dtype=int)
    sl_arr = np.full(n, np.nan, dtype=float)
    tp_arr = np.full(n, np.nan, dtype=float)
    last_bar_meta: Optional[Dict[str, Any]] = None
    last_sig_idx = -1
    last_sig_side = 0

    for s in sigs:
        idx = ts_to_idx.get(int(getattr(s, "timestamp", 0)))
        if idx is None:
            continue
        side_str = str(getattr(s, "side", "")).upper()
        if side_str not in ("LONG", "SHORT"):
            continue
        side_i = 1 if side_str == "LONG" else -1
        entry_px = float(getattr(s, "entry_price", closes[idx]) or closes[idx])
        atr_v = float(atrs[idx]) if math.isfinite(atrs[idx]) and atrs[idx] > 0 else max(entry_px * 0.005, 1e-6)
        sl = _clean_float(getattr(s, "stop_loss", None))
        tp = _clean_float(getattr(s, "take_profit", None))
        if sl is None or sl <= 0.0 or abs(entry_px - sl) <= 1e-9:
            sl = entry_px - DEFAULT_SL_ATR_MULT * atr_v if side_i > 0 else entry_px + DEFAULT_SL_ATR_MULT * atr_v
        if tp is None or tp <= 0.0:
            risk = abs(entry_px - sl)
            tp = entry_px + 2.0 * risk if side_i > 0 else entry_px - 2.0 * risk

        sig_arr[idx] = side_i
        sl_arr[idx] = float(sl)
        tp_arr[idx] = float(tp)
        last_sig_idx = idx
        last_sig_side = side_i
        if idx == n - 1:
            meta_sig = getattr(s, "metadata", None) or {}
            last_bar_meta = {
                "side": side_str,
                "entry": entry_px,
                "stop_loss": float(sl),
                "take_profit": float(tp),
                "alpha_score": float(getattr(s, "alpha_score", 70.0) or 70.0),
                "reason": str(meta_sig.get("qhs_tier") and f"[{meta_sig['qhs_tier']}] {getattr(s, 'reason', side_str)}" or getattr(s, "human_summary", None) or getattr(s, "reason", side_str)),
            }

    conviction = 0
    if last_bar_meta is not None:
        base_conv = max(68, min(98, int(round(last_bar_meta["alpha_score"]))))
        conviction = base_conv if sig_arr[-1] > 0 else -base_conv
    elif last_sig_idx >= 0 and (n - 1 - last_sig_idx) <= 8:
        decay = max(25, 65 - (n - 1 - last_sig_idx) * 6)
        conviction = decay if last_sig_side > 0 else -decay

    return sig_arr, sl_arr, tp_arr, last_bar_meta, conviction


def _eval_donchian_breakout(work: pd.DataFrame, atrs: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray, Optional[Dict[str, Any]], int, str]:
    n = len(work)
    highs = work["high"].to_numpy(dtype=float)
    lows = work["low"].to_numpy(dtype=float)
    closes = work["close"].to_numpy(dtype=float)
    sig_arr = np.zeros(n, dtype=int)
    sl_arr = np.full(n, np.nan, dtype=float)
    tp_arr = np.full(n, np.nan, dtype=float)
    look = 20
    last_dir = 0
    last_meta: Optional[Dict[str, Any]] = None

    for i in range(look, n):
        ch_hi = float(np.max(highs[i - look : i]))
        ch_lo = float(np.min(lows[i - look : i]))
        atr_v = float(atrs[i]) if math.isfinite(atrs[i]) and atrs[i] > 0 else max(closes[i] * 0.005, 1e-6)
        if closes[i] > ch_hi and closes[i - 1] <= float(np.max(highs[max(0, i - 1 - look) : max(1, i - 1)])):
            sig_arr[i] = 1
            sl_arr[i] = closes[i] - 1.5 * atr_v
            tp_arr[i] = closes[i] + 3.0 * atr_v
            last_dir = 1
        elif closes[i] < ch_lo and closes[i - 1] >= float(np.min(lows[max(0, i - 1 - look) : max(1, i - 1)])):
            sig_arr[i] = -1
            sl_arr[i] = closes[i] + 1.5 * atr_v
            tp_arr[i] = closes[i] - 3.0 * atr_v
            last_dir = -1

    if sig_arr[-1] != 0:
        side = "LONG" if sig_arr[-1] > 0 else "SHORT"
        last_meta = {
            "side": side,
            "entry": float(closes[-1]),
            "stop_loss": float(sl_arr[-1]),
            "take_profit": float(tp_arr[-1]),
            "reason": f"20-bar Donchian {side} close breakout",
        }
        conviction = 86 if sig_arr[-1] > 0 else -86
    elif n > look:
        ch_hi = float(np.max(highs[-look - 1 : -1]))
        ch_lo = float(np.min(lows[-look - 1 : -1]))
        pos = ((closes[-1] - ch_lo) / max(ch_hi - ch_lo, 1e-9)) * 2.0 - 1.0
        conviction = int(max(-60, min(60, round(pos * 50.0))))
    else:
        conviction = 0

    detail = f"20-Bar Channel · {'Breakout' if sig_arr[-1] != 0 else 'Inside Range'}"
    return sig_arr, sl_arr, tp_arr, last_meta, conviction, detail


def _eval_trend_join_long(df_feat: pd.DataFrame, closes: np.ndarray, lows: np.ndarray, opens: np.ndarray, atrs: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray, Optional[Dict[str, Any]], int, str]:
    n = len(df_feat)
    sig_arr = np.zeros(n, dtype=int)
    sl_arr = np.full(n, np.nan, dtype=float)
    tp_arr = np.full(n, np.nan, dtype=float)

    ema20 = df_feat["ema_20"].to_numpy(dtype=float) if "ema_20" in df_feat.columns else pd.Series(closes).ewm(span=20, adjust=False).mean().to_numpy()
    ema50 = df_feat["ema_50"].to_numpy(dtype=float) if "ema_50" in df_feat.columns else pd.Series(closes).ewm(span=50, adjust=False).mean().to_numpy()
    ema200 = df_feat["ema_200"].to_numpy(dtype=float) if "ema_200" in df_feat.columns else pd.Series(closes).ewm(span=200, adjust=False).mean().to_numpy()
    adx = df_feat["adx_14"].to_numpy(dtype=float) if "adx_14" in df_feat.columns else np.full(n, 20.0)

    for i in range(2, n):
        if not (math.isfinite(ema20[i]) and math.isfinite(ema50[i]) and math.isfinite(ema200[i])):
            continue
        uptrend = ema20[i] > ema50[i] > ema200[i] and float(adx[i]) >= 16.0
        if uptrend and lows[i] <= ema20[i] and closes[i] > ema20[i] and closes[i] > opens[i]:
            atr_v = float(atrs[i]) if math.isfinite(atrs[i]) and atrs[i] > 0 else max(closes[i] * 0.005, 1e-6)
            sig_arr[i] = 1
            sl_arr[i] = min(float(lows[i]), float(ema50[i])) - 0.35 * atr_v
            risk = max(closes[i] - sl_arr[i], atr_v)
            tp_arr[i] = closes[i] + 2.0 * risk

    last_meta: Optional[Dict[str, Any]] = None
    if sig_arr[-1] == 1:
        last_meta = {
            "side": "LONG",
            "entry": float(closes[-1]),
            "stop_loss": float(sl_arr[-1]),
            "take_profit": float(tp_arr[-1]),
            "reason": "EMA 20/50/200 uptrend pullback reclaim",
        }
        conviction = 88
    elif n > 0 and math.isfinite(ema20[-1]) and math.isfinite(ema50[-1]) and math.isfinite(ema200[-1]):
        if ema20[-1] > ema50[-1] > ema200[-1]:
            conviction = 56
        elif ema20[-1] < ema50[-1] < ema200[-1]:
            conviction = -35  # Long-only strategy stays cautious/bearish bias in downtrend
        else:
            conviction = 10 if closes[-1] > ema20[-1] else -10
    else:
        conviction = 0

    detail = "EMA20>50>200 Uptrend Pullback" if (n > 0 and ema20[-1] > ema50[-1]) else "HTF Trend Not Aligned"
    return sig_arr, sl_arr, tp_arr, last_meta, conviction, detail


def _eval_tori_trendline(work: pd.DataFrame, closes: np.ndarray, atrs: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray, Optional[Dict[str, Any]], int, str]:
    n = len(work)
    sig_arr = np.zeros(n, dtype=int)
    sl_arr = np.full(n, np.nan, dtype=float)
    tp_arr = np.full(n, np.nan, dtype=float)

    tl = calc_lux_trendlines(work, length=14, slope_mult=1.0, calc_method="Linreg", backpaint=False)
    ts_arr = work["timestamp"].to_numpy(dtype=np.int64)
    ts_to_idx = {int(ts_arr[i]): i for i in range(n)}

    for brk in tl.get("breaks") or []:
        idx = ts_to_idx.get(int(brk.get("time") or 0))
        if idx is None:
            continue
        atr_v = float(atrs[idx]) if math.isfinite(atrs[idx]) and atrs[idx] > 0 else max(closes[idx] * 0.005, 1e-6)
        if str(brk.get("side", "")).upper() == "BULL_BREAK":
            sig_arr[idx] = 1
            sl_arr[idx] = closes[idx] - 1.5 * atr_v
            tp_arr[idx] = closes[idx] + 3.0 * atr_v
        else:
            sig_arr[idx] = -1
            sl_arr[idx] = closes[idx] + 1.5 * atr_v
            tp_arr[idx] = closes[idx] - 3.0 * atr_v

    lat = tl.get("latest") or {}
    last_side = str(lat.get("last_break_side") or "")
    last_meta: Optional[Dict[str, Any]] = None
    if sig_arr[-1] != 0:
        side = "LONG" if sig_arr[-1] > 0 else "SHORT"
        last_meta = {
            "side": side,
            "entry": float(closes[-1]),
            "stop_loss": float(sl_arr[-1]),
            "take_profit": float(tp_arr[-1]),
            "reason": f"Linreg Trendline {side} break",
        }
        conviction = 85 if sig_arr[-1] > 0 else -85
    elif last_side == "BULL_BREAK":
        conviction = 48
    elif last_side == "BEAR_BREAK":
        conviction = -48
    else:
        conviction = 0
    detail = f"Linreg Swing TL · {last_side or 'Watching Breaks'}"
    return sig_arr, sl_arr, tp_arr, last_meta, conviction, detail


def _eval_wyckoff_cycle(work: pd.DataFrame, opens: np.ndarray, highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, vols: np.ndarray, atrs: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray, Optional[Dict[str, Any]], int, str]:
    n = len(work)
    sig_arr = np.zeros(n, dtype=int)
    sl_arr = np.full(n, np.nan, dtype=float)
    tp_arr = np.full(n, np.nan, dtype=float)
    vol_ma = pd.Series(vols).rolling(20, min_periods=1).mean().to_numpy(dtype=float)
    look = 28

    for i in range(look, n):
        box_hi = float(np.max(highs[i - look : i]))
        box_lo = float(np.min(lows[i - look : i]))
        atr_v = float(atrs[i]) if math.isfinite(atrs[i]) and atrs[i] > 0 else max(closes[i] * 0.005, 1e-6)
        vol_ok = vols[i] >= 1.25 * max(vol_ma[i], 1e-9)

        # Wyckoff Spring (Accumulation Phase C): sweeps trading range low + reclaims inside + strong bull close
        if lows[i] < box_lo and closes[i] > box_lo and closes[i] > opens[i] and vol_ok:
            sig_arr[i] = 1
            sl_arr[i] = lows[i] - 0.25 * atr_v
            risk = max(closes[i] - sl_arr[i], atr_v)
            tp_arr[i] = closes[i] + 2.0 * risk
        # Wyckoff UTAD (Distribution Phase C): sweeps range high + closes back inside + bear bar
        elif highs[i] > box_hi and closes[i] < box_hi and closes[i] < opens[i] and vol_ok:
            sig_arr[i] = -1
            sl_arr[i] = highs[i] + 0.25 * atr_v
            risk = max(sl_arr[i] - closes[i], atr_v)
            tp_arr[i] = closes[i] - 2.0 * risk

    last_meta: Optional[Dict[str, Any]] = None
    phase_lbl = "Range Equilibrium"
    if sig_arr[-1] != 0:
        side = "LONG" if sig_arr[-1] > 0 else "SHORT"
        phase_lbl = "Phase C Spring" if side == "LONG" else "Phase C UTAD"
        last_meta = {
            "side": side,
            "entry": float(closes[-1]),
            "stop_loss": float(sl_arr[-1]),
            "take_profit": float(tp_arr[-1]),
            "reason": f"Wyckoff {phase_lbl} confirmed close",
        }
        conviction = 88 if sig_arr[-1] > 0 else -88
    elif n > look:
        box_hi = float(np.max(highs[-look - 1 : -1]))
        box_lo = float(np.min(lows[-look - 1 : -1]))
        mid = 0.5 * (box_hi + box_lo)
        pos = (closes[-1] - mid) / max((box_hi - box_lo) * 0.5, 1e-9)
        conviction = int(max(-55, min(55, round(pos * 42.0))))
        phase_lbl = "Markup" if pos > 0.35 else ("Markdown" if pos < -0.35 else "Accumulation/Dist Box")
    else:
        conviction = 0

    return sig_arr, sl_arr, tp_arr, last_meta, conviction, f"Wyckoff · {phase_lbl}"


def get_live_strategy_paper_trades(
    symbol: str,
    resolution: Optional[str] = None,
    limit: int = 40,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    db_file = Path(db_path) if db_path is not None else _SQLITE_DB
    return fetch_recent_paper_trades(db_file, "strategy_paper_trades", symbol, resolution=resolution, limit=limit)


# ---------------------------------------------------------------------------
# Unified Strategy Signal Aggregator + Paper Observer
# ---------------------------------------------------------------------------

def evaluate_strategy_aggregator(
    df: pd.DataFrame,
    *,
    symbol: str = "ETHUSD",
    resolution: str = "15m",
    df_feat: Optional[pd.DataFrame] = None,
    db_path: Optional[Path] = None,
    record_live_trades: bool = True,
) -> Dict[str, Any]:
    """
    Evaluate all 11 Quant Hydra strategies in one unified causal pass on closed candles,
    settle/open live paper trades in `strategy_paper_trades`, and return the ranked list.
    """
    sym = str(symbol).upper()
    res = str(resolution)
    db_file = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(db_file)

    work = _normalize_ohlcv_df(df)
    if len(work) > 420:
        work = work.iloc[-420:].reset_index(drop=True)

    if work.empty or len(work) < 30:
        return {
            "symbol": sym,
            "resolution": res,
            "bar_ts": 0,
            "rankings": [],
            "recent_trades": [],
            "summary": {"total_strategies": len(UNIFIED_STRATEGY_CATALOG), "active_longs": 0, "active_shorts": 0},
        }

    ts_arr = work["timestamp"].to_numpy(dtype=np.int64)
    opens = work["open"].to_numpy(dtype=float)
    highs = work["high"].to_numpy(dtype=float)
    lows = work["low"].to_numpy(dtype=float)
    closes = work["close"].to_numpy(dtype=float)
    vols = work["volume"].to_numpy(dtype=float)
    tr = _true_range(work["high"], work["low"], work["close"])
    atr_arr = _wilder_rma(tr, 14).bfill().ffill().to_numpy(dtype=float)
    last_ts = int(ts_arr[-1])
    last_close = float(closes[-1])
    last_atr = float(atr_arr[-1]) if math.isfinite(atr_arr[-1]) and atr_arr[-1] > 0 else max(last_close * 0.005, 1e-6)

    # Settle open strategy paper trades first
    evaluate_open_trades_on_bars(db_file, "strategy_paper_trades", sym, res, work, timeout_bars=DEFAULT_TIMEOUT_BARS)

    cache_key = (sym, res, last_ts)
    with _STRAT_CACHE_LOCK:
        cached = _STRAT_CACHE.get(cache_key)

    evaluated: List[Dict[str, Any]] = []
    if cached is not None:
        evaluated = list(cached["items"])
    else:
        feat_input = df_feat
        if feat_input is None or len(feat_input) != len(work):
            idx_df = work.set_index("timestamp")
            idx_df["datetime"] = pd.to_datetime(idx_df.index, unit="s", utc=True)
            idx_df.attrs["resolution"] = res
            idx_df.attrs["symbol"] = sym
            feat_input = compute_features(idx_df)
        elif hasattr(feat_input, "attrs"):
            feat_input.attrs["resolution"] = res
            feat_input.attrs["symbol"] = sym

        strat_evaluators: List[Tuple[str, str, str, Any]] = [
            ("qhs_strategy", "QHS Strategy", "QHS", QHSStrategy(db_path=db_file)),
            ("bg_scalp", "BG Scalp", "BG Scalp", BradGohStructureStrategy(modules=["market_shift_scalper", "market_structure"])),
            ("retracement_finder", "Retracement Finder", "Retrace", RetracementFinderStrategy()),
            ("dlc_mechanical", "DLC Mechanical", "DLC Mech", BradGohStructureStrategy(modules=["dlc_mechanical"])),
            ("liquidity_targeting", "Liquidity Targeting", "Liq Tgt", BradGohStructureStrategy(modules=["liquidity_targeting"])),
            ("session_orb", "Session Displacement ORB", "Sess ORB", SessionORBStrategy()),
            ("rp_strategy", "RP Strategy", "RP Strat", RPStrategy()),
            ("validated_sd_25r", "Validated Structure S&D 2.5R", "S&D 2.5R", BradGohStructureStrategy(modules=["order_blocks_pd", "market_structure"], rr_ratio=2.5)),
        ]

        for sid, sname, short_lbl, sobj in strat_evaluators:
            try:
                sigs = sobj.generate_signals(feat_input)
            except Exception:
                sigs = []
            # Augment Liquidity Targeting with WhaleBankLiquidityStrategy if sparse
            if sid == "liquidity_targeting" and len(sigs) < 2:
                try:
                    w_sigs = WhaleBankLiquidityStrategy().generate_signals(feat_input)
                    sigs = sorted(list(sigs) + list(w_sigs), key=lambda x: int(getattr(x, "timestamp", 0)))
                except Exception:
                    pass

            sig_arr, sl_arr, tp_arr, last_meta, conviction, = _build_strategy_arrays_from_signals(sigs, ts_arr, closes, atr_arr)
            sim = simulate_signals_forward(
                highs=highs,
                lows=lows,
                closes=closes,
                atrs=atr_arr,
                signals=sig_arr,
                custom_sl=sl_arr,
                custom_tp=tp_arr,
                timeout_bars=DEFAULT_TIMEOUT_BARS,
            )
            detail = (
                last_meta["reason"]
                if last_meta
                else (f"{len(sigs)} causal setups evaluated" if sigs else "Awaiting setup alignment")
            )
            evaluated.append({
                "strategy_id": sid,
                "strategy_name": sname,
                "short_label": short_lbl,
                "last_signal_int": int(sig_arr[-1]),
                "last_meta": last_meta,
                "conviction": int(conviction),
                "detail": detail,
                **sim,
            })

        # 4 vectorized structural/trend/Wyckoff strategies in unified pass
        vec_runs = [
            ("donchian_breakout", "Donchian Breakout", "Donchian", _eval_donchian_breakout(work, atr_arr)),
            ("trend_join_long", "Trend Join Long", "Trend Join", _eval_trend_join_long(feat_input, closes, lows, opens, atr_arr)),
            ("tori_trades_trendline", "Tori Trades Trendline", "Tori TL", _eval_tori_trendline(work, closes, atr_arr)),
            ("wyckoff_cycle", "Wyckoff Cycle", "Wyckoff", _eval_wyckoff_cycle(work, opens, highs, lows, closes, vols, atr_arr)),
        ]
        for sid, sname, short_lbl, (sig_arr, sl_arr, tp_arr, last_meta, conviction, detail) in vec_runs:
            sim = simulate_signals_forward(
                highs=highs,
                lows=lows,
                closes=closes,
                atrs=atr_arr,
                signals=sig_arr,
                custom_sl=sl_arr,
                custom_tp=tp_arr,
                timeout_bars=DEFAULT_TIMEOUT_BARS,
            )
            evaluated.append({
                "strategy_id": sid,
                "strategy_name": sname,
                "short_label": short_lbl,
                "last_signal_int": int(sig_arr[-1]),
                "last_meta": last_meta,
                "conviction": int(conviction),
                "detail": detail,
                **sim,
            })

        with _STRAT_CACHE_LOCK:
            if len(_STRAT_CACHE) > 24:
                _STRAT_CACHE.clear()
            _STRAT_CACHE[cache_key] = {"items": list(evaluated)}

    if record_live_trades:
        for item in evaluated:
            sig_i = int(item["last_signal_int"])
            if sig_i == 0:
                continue
            meta = item.get("last_meta") or {}
            side = "LONG" if sig_i > 0 else "SHORT"
            entry_px = float(meta.get("entry") or last_close)
            sl_px = float(meta.get("stop_loss") or (entry_px - 1.5 * last_atr if side == "LONG" else entry_px + 1.5 * last_atr))
            tp_px = float(meta.get("take_profit") or (entry_px + 2.0 * abs(entry_px - sl_px) if side == "LONG" else entry_px - 2.0 * abs(entry_px - sl_px)))
            _open_paper_trade_sync(
                db_file,
                "strategy_paper_trades",
                symbol=sym,
                resolution=res,
                entity_id=item["strategy_id"],
                entity_name=item["strategy_name"],
                side=side,
                entry_price=entry_px,
                stop_loss=sl_px,
                take_profit=tp_px,
                atr_at_entry=last_atr,
                entry_ts=last_ts,
                detail=str(item["detail"]),
                extra_col_name="conviction",
                extra_col_val=int(item["conviction"]),
            )

    live_stats = fetch_paper_stats_map(db_file, "strategy_paper_trades", sym, res)
    rankings: List[Dict[str, Any]] = []

    for item in evaluated:
        sid = item["strategy_id"]
        st = live_stats.get(sid) or {
            "live_wins": 0,
            "live_losses": 0,
            "total_live_trades": 0,
            "open_trades": 0,
            "live_win_rate": 0.0,
            "avg_r_multiple": item["avg_r"],
        }
        total_live = int(st["total_live_trades"])
        live_wr = float(st["live_win_rate"])
        hist_wr = float(item["historical_win_rate"])
        pf = float(item["historical_profit_factor"])
        avg_r = float(st["avg_r_multiple"]) if total_live > 0 else float(item["avg_r"])
        sig_i = int(item["last_signal_int"])
        active_sig = "LONG" if sig_i > 0 else ("SHORT" if sig_i < 0 else "NO SETUP")
        trust_badge = compute_trust_badge(
            live_trades=total_live,
            live_win_rate=live_wr,
            avg_r=avg_r,
            historical_trades=int(item["historical_trades"]),
            historical_win_rate=hist_wr,
        )
        weight = compute_vote_weight(
            live_trades=total_live,
            live_win_rate=live_wr,
            historical_win_rate=hist_wr,
            historical_pf=pf,
        )
        rankings.append({
            "strategy_id": sid,
            "strategy_name": item["strategy_name"],
            "short_label": item["short_label"],
            "active_signal": active_sig,
            "conviction": int(item["conviction"]),
            "live_win_rate": round(live_wr, 2),
            "historical_win_rate": round(hist_wr, 2),
            "historical_profit_factor": round(pf, 2),
            "historical_trades": int(item["historical_trades"]),
            "avg_r_multiple": round(avg_r, 3),
            "live_wins": int(st["live_wins"]),
            "live_losses": int(st["live_losses"]),
            "total_live_trades": total_live,
            "open_trades": int(st["open_trades"]),
            "trust_badge": trust_badge,
            "weight": weight,
            "detail": item["detail"],
            "entry_price": item["last_meta"]["entry"] if item.get("last_meta") else None,
            "stop_loss": item["last_meta"]["stop_loss"] if item.get("last_meta") else None,
            "take_profit": item["last_meta"]["take_profit"] if item.get("last_meta") else None,
            "signal_ts": last_ts,
        })

    # Sort strictly by Live Win Rate, Historical Win Rate, Profit Factor
    rankings.sort(
        key=lambda r: (
            1 if r["total_live_trades"] > 0 else 0,
            r["live_win_rate"],
            r["historical_win_rate"],
            r["historical_profit_factor"],
            r["avg_r_multiple"],
        ),
        reverse=True,
    )
    for idx, row in enumerate(rankings, start=1):
        row["rank"] = idx

    recent = fetch_recent_paper_trades(db_file, "strategy_paper_trades", sym, resolution=res, limit=30)
    qhs_tuning = get_qhs_adaptive_tuning(sym, res, db_path=db_file)
    return {
        "symbol": sym,
        "resolution": res,
        "bar_ts": last_ts,
        "close": round(last_close, 4),
        "atr_14": round(last_atr, 4),
        "rankings": rankings,
        "recent_trades": recent,
        "qhs_adaptive_tuning": qhs_tuning,
        "summary": {
            "total_strategies": len(rankings),
            "active_longs": sum(1 for r in rankings if r["active_signal"] == "LONG"),
            "active_shorts": sum(1 for r in rankings if r["active_signal"] == "SHORT"),
            "high_trust_count": sum(1 for r in rankings if r["trust_badge"] == "High Trust"),
        },
    }


# ---------------------------------------------------------------------------
# Multi-Mode Win-Rate-Weighted Confluence Radar (Indicators | Strategies | Combined)
# ---------------------------------------------------------------------------

def _score_consensus_group(spokes: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute Win-Rate-Weighted Confluence Score (%) and Net Bias for a spoke list."""
    if not spokes:
        return {
            "confluence_score_pct": 0.0,
            "bullish_pct": 0.0,
            "bearish_pct": 0.0,
            "neutral_pct": 100.0,
            "net_bias": "NEUTRAL",
            "weighted_conviction": 0.0,
            "agreeing": [],
            "conflicting": [],
            "neutral": [],
            "spokes": [],
        }

    total_w = sum(max(0.1, float(s.get("weight") or 1.0)) for s in spokes)
    bull_w = 0.0
    bear_w = 0.0
    signed_sum = 0.0

    for s in spokes:
        w = max(0.1, float(s.get("weight") or 1.0))
        conv = float(s.get("conviction") or 0.0)
        strength = min(1.0, abs(conv) / 100.0)
        signed_sum += w * (conv / 100.0)
        if conv >= 15.0:
            bull_w += w * (0.45 + 0.55 * strength)
        elif conv <= -15.0:
            bear_w += w * (0.45 + 0.55 * strength)

    norm_signed = (signed_sum / total_w) * 100.0 if total_w > 0 else 0.0
    bull_pct = round(min(100.0, (bull_w / total_w) * 100.0), 1)
    bear_pct = round(min(100.0, (bear_w / total_w) * 100.0), 1)
    neut_pct = round(max(0.0, 100.0 - bull_pct - bear_pct), 1)

    if norm_signed >= 38.0 or (bull_pct >= 62.0 and bull_pct > bear_pct + 18.0):
        net_bias = "STRONG LONG"
        dom_dir = 1
    elif norm_signed >= 12.0 or (bull_pct >= 42.0 and bull_pct > bear_pct + 8.0):
        net_bias = "LONG"
        dom_dir = 1
    elif norm_signed <= -38.0 or (bear_pct >= 62.0 and bear_pct > bull_pct + 18.0):
        net_bias = "STRONG SHORT"
        dom_dir = -1
    elif norm_signed <= -12.0 or (bear_pct >= 42.0 and bear_pct > bull_pct + 8.0):
        net_bias = "SHORT"
        dom_dir = -1
    else:
        net_bias = "NEUTRAL"
        dom_dir = 0

    confluence_score_pct = round(
        max(bull_pct, bear_pct) if dom_dir != 0 else max(0.0, 100.0 - abs(bull_pct - bear_pct) - 35.0),
        1,
    )
    if dom_dir == 0:
        confluence_score_pct = round(max(bull_pct, bear_pct, 50.0 - abs(norm_signed) * 0.5), 1)

    agreeing: List[Dict[str, Any]] = []
    conflicting: List[Dict[str, Any]] = []
    neutral: List[Dict[str, Any]] = []

    for s in spokes:
        conv = float(s.get("conviction") or 0.0)
        entry = {
            "id": s["id"],
            "name": s["name"],
            "short_label": s["short_label"],
            "kind": s["kind"],
            "conviction": int(round(conv)),
            "active_signal": s["active_signal"],
            "weight": s["weight"],
            "win_rate": s["win_rate"],
            "trust_badge": s["trust_badge"],
        }
        if dom_dir > 0:
            if conv >= 15.0:
                agreeing.append(entry)
            elif conv <= -15.0:
                conflicting.append(entry)
            else:
                neutral.append(entry)
        elif dom_dir < 0:
            if conv <= -15.0:
                agreeing.append(entry)
            elif conv >= 15.0:
                conflicting.append(entry)
            else:
                neutral.append(entry)
        else:
            if abs(conv) < 15.0:
                agreeing.append(entry)
            else:
                conflicting.append(entry)

    return {
        "confluence_score_pct": confluence_score_pct,
        "bullish_pct": bull_pct,
        "bearish_pct": bear_pct,
        "neutral_pct": neut_pct,
        "net_bias": net_bias,
        "weighted_conviction": round(norm_signed, 1),
        "agreeing": agreeing,
        "conflicting": conflicting,
        "neutral": neutral,
        "spokes": spokes,
    }


def compute_combined_confluence_radar(
    *,
    indicator_payload: Dict[str, Any],
    strategy_payload: Dict[str, Any],
) -> Dict[str, Any]:
    """Assemble Indicators, Strategies, and Combined radial radar datasets with Win-Rate weighting."""
    short_ind_names = {
        "lux_trendlines": "LuxAlgo TL",
        "supertrend": "SuperTrend",
        "ema_cross": "EMA 9/21",
        "rsi_reversal": "RSI Rev",
        "macd_flip": "MACD Flip",
        "vwap_reclaim": "VWAP",
        "bb_squeeze": "BB Sqz",
    }

    ind_spokes: List[Dict[str, Any]] = []
    for r in indicator_payload.get("rankings") or []:
        wr = float(r["live_win_rate"]) if int(r.get("total_live_trades") or 0) > 0 else float(r.get("historical_win_rate") or 0.0)
        ind_spokes.append({
            "id": r["indicator_id"],
            "name": r["indicator_name"],
            "short_label": short_ind_names.get(r["indicator_id"], r["indicator_name"][:10]),
            "kind": "indicator",
            "rank": int(r.get("rank") or 0),
            "conviction": int(r.get("conviction") or 0),
            "active_signal": r.get("active_signal", "WAIT"),
            "weight": float(r.get("weight") or 1.0),
            "win_rate": round(wr, 1),
            "trust_badge": r.get("trust_badge", "Testing"),
            "detail": r.get("detail", ""),
        })

    strat_spokes: List[Dict[str, Any]] = []
    for r in strategy_payload.get("rankings") or []:
        wr = float(r["live_win_rate"]) if int(r.get("total_live_trades") or 0) > 0 else float(r.get("historical_win_rate") or 0.0)
        strat_spokes.append({
            "id": r["strategy_id"],
            "name": r["strategy_name"],
            "short_label": r.get("short_label") or r["strategy_name"][:10],
            "kind": "strategy",
            "rank": int(r.get("rank") or 0),
            "conviction": int(r.get("conviction") or 0),
            "active_signal": r.get("active_signal", "NO SETUP"),
            "weight": float(r.get("weight") or 1.0),
            "win_rate": round(wr, 1),
            "trust_badge": r.get("trust_badge", "Testing"),
            "detail": r.get("detail", ""),
        })

    # Rank boost gives #1/#2 higher voting influence in Combined consensus
    combined_spokes: List[Dict[str, Any]] = []
    for sp in ind_spokes + strat_spokes:
        rank = max(1, int(sp.get("rank") or 5))
        rank_mult = 1.25 if rank <= 2 else (1.10 if rank <= 4 else 1.0)
        combined_spokes.append({
            **sp,
            "weight": round(float(sp["weight"]) * rank_mult, 3),
        })

    return {
        "symbol": strategy_payload.get("symbol") or indicator_payload.get("symbol"),
        "resolution": strategy_payload.get("resolution") or indicator_payload.get("resolution"),
        "bar_ts": strategy_payload.get("bar_ts") or indicator_payload.get("bar_ts") or 0,
        "modes": {
            "indicators": _score_consensus_group(ind_spokes),
            "strategies": _score_consensus_group(strat_spokes),
            "combined": _score_consensus_group(combined_spokes),
        },
    }
