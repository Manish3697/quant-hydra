"""
Quant Hydra — api/main.py
==========================
FastAPI server exposing:

    GET  /api/health                        — system health & WS status
    GET  /api/market/{symbol}               — live ticker + regime + synced candles
    GET  /api/candles/{symbol}              — synced historical + live OHLCV candles
    GET  /api/signals/{symbol}              — Phase 2 features + strategy signals + summary
    WS   /ws/live/{symbol}/{resolution}     — real-time tick & active candle stream (~300ms)
    POST /api/backtest/run                  — Phase 3 event-driven backtester
    GET  /api/backtest/pruning-matrix/{sym} — Phase 3 Keep/Watch/Drop variant matrix
    GET  /                                  — redirect to docs
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import signal
import subprocess
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, is_dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional, Sequence, Set

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from backtest.engine import BacktestConfig, BacktestEngine, drop_unclosed_last_candle
from backtest.quant_math import sanitize_for_json
from backend.adaptive_brain import evaluate_adaptive_concept_snapshot
from backend.ai_strategy_agents import apply_live_agent_upgrade_to_signals
from backend.alerts import AlertEngine, ALERT_CONDITIONS
from backend.candlestick_patterns import PATTERN_CATALOG, detect_candlestick_patterns
from backend.confluence_engine import evaluate_confluence
from backend.indicators import (
    DEFAULT_INDICATOR_IDS,
    INDICATOR_CATALOG,
    calc_orb_hit_map,
    calc_order_blocks,
    compute_indicators_payload,
    evaluate_orb_target_cap,
)
from backend.news_calendar import get_red_folder_calendar
from backend.telegram_notifier import TelegramNotifier
from backend.timesfm_cone import cap_tp_by_timesfm_p90, forecast_range_cone
from backend.strategies.qhs_strategy import QHSStrategy, get_qhs_adaptive_tuning
from backend.tradeguard import compute_edge_score, generate_session_review
from backend.whale_psychology import analyze_whale_psychology
from core.config import cfg
from core.data_collector import (
    RESOLUTION_SECONDS,
    WebSocketCollector,
    clamp_clock_offset_ms,
    detect_candle_gap_ranges,
    ensure_candle_continuity,
    fetch_ticker,
    floor_bucket_sec,
    get_current_active_bucket_sec,
    get_synced_now_sec,
    normalize_resolution,
    recover_candle_gaps,
    sync_candles_gap_range,
    sync_latest_candles,
    sync_multi_asset_history,
    update_synced_clock_offset_ms,
)
from core.features import compute_features, latest_features_dict
from core.quant_models import evaluate_multi_model_consensus
from core.quant_models.consensus import _lookup_strategy_validation, compute_seven_gate_trust_audit
from core.regime import classify_regime
from core.storage import (
    get_evolution_runs_sync,
    get_latest_ticker,
    get_shadow_research_sync,
    get_strategy_promotions_sync,
    get_workspace_state_sync,
    init_db,
    load_candles,
    save_candles,
    save_ticker_snapshot,
    save_workspace_state_sync,
    seed_notification_checkpoints_from_parquet,
)
from core.strategies import (
    EXTENDED_STRATEGY_NAMES,
    STRATEGY_NAMES,
    BaseStrategy,
    get_strategy,
    normalize_strategy_id,
)
from core.strategies.brad_goh_structure import (
    BRAD_GOH_MODULE_KEYS,
    BradGohStructureStrategy,
    normalize_brad_goh_modules,
)
from core.strategies.rp_strategy import RPStrategy
from execution.notifier import LiveSignalNotifier
from execution.paper_broker import PaperBroker, _UNSET
from risk.gatekeeper import compute_adaptive_risk_profile, evaluate_trend_is_our_friend

logging.basicConfig(
    level=getattr(logging, cfg["logging"]["level"]),
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
logger = logging.getLogger("quant_hydra.api")


# ---------------------------------------------------------------------------
# Numpy-safe JSON serialiser
# ---------------------------------------------------------------------------

def _np_safe(obj: Any) -> Any:
    """Recursively convert numpy/pandas scalars, arrays, and booleans to JSON-safe Python types."""
    return sanitize_for_json(obj)


# ---------------------------------------------------------------------------
# Shared state & WS collector
# ---------------------------------------------------------------------------

_state: Dict[str, Any] = {
    "ws_connected": False,
    "upstream_ws_connected": False,
    "ws_disconnect_reason": None,
    "rest_bridge_active": False,
    "last_tick_ts_ms": 0,
    "latest_tickers": {},   # symbol -> normalized ticker dict
    "latest_candles": {},   # (symbol, resolution) -> candle dict
    "startup_time": None,
    "server_boot_ts": int(time.time()),
    "clock_offset_ms": 0,
    "has_clock_offset": False,
    "last_trade_ids": {},   # symbol -> last executed trade_id
}


def _update_server_clock(ex_ms: Optional[Any] = None) -> int:
    """Update clamped (±5000ms) server clock offset and return synced Unix seconds."""
    if ex_ms is not None:
        try:
            ms_val = int(float(ex_ms))
        except (TypeError, ValueError):
            ms_val = 0
        if ms_val > 1_000_000_000_000:
            off, inited = update_synced_clock_offset_ms(
                ms_val,
                int(_state.get("clock_offset_ms") or 0),
                bool(_state.get("has_clock_offset")),
            )
            _state["clock_offset_ms"] = off
            _state["has_clock_offset"] = inited
    return get_synced_now_sec(int(_state.get("clock_offset_ms") or 0))


def _filter_future_df(df: pd.DataFrame, resolution: str) -> pd.DataFrame:
    """Drop any bars whose bucket timestamp exceeds current active synced bucket."""
    if df is None or df.empty:
        return df
    step_s = RESOLUTION_SECONDS.get(normalize_resolution(resolution), 900)
    active_bucket = get_current_active_bucket_sec(step_s, int(_state.get("clock_offset_ms") or 0))
    cutoff_ts = active_bucket + step_s
    if int(df.index[-1]) < cutoff_ts:
        return df
    return df[df.index < cutoff_ts]

WATCHED_SYMBOLS: List[str] = ["ETHUSD", "BTCUSD", "XAUTUSD", "SOLUSD", "ZECUSD", "XRPUSD"]
_WATCHER_INTERVAL_S = 15.0

_ws_collector: Optional[WebSocketCollector] = None
_ws_task: Optional[asyncio.Task] = None
_watcher_task: Optional[asyncio.Task] = None
_daily_report_task: Optional[asyncio.Task] = None
_paper_broker: Optional[PaperBroker] = None
_telegram_notifier: Optional[TelegramNotifier] = None
_live_signal_notifier: Optional[LiveSignalNotifier] = None
_job_manager: Optional[Any] = None
_alert_engine: Optional[AlertEngine] = None
_live_ws_subscribers: Dict[str, Set[asyncio.Queue]] = {}
_research_tick_last: Dict[str, float] = {}
_rest_fallback_task: Optional[asyncio.Task] = None
_write_queue: Optional[asyncio.Queue] = None
_write_queue_loop: Optional[asyncio.AbstractEventLoop] = None
_write_worker_task: Optional[asyncio.Task] = None
_pending_research_ticks: Dict[str, tuple[float, int]] = {}
_queued_research_syms: Set[str] = set()


def _push_live_ws_event(symbol: str, event: Dict[str, Any]) -> None:
    """Broadcast an immediate exchange tick/candle event to active browser WS streams."""
    sym = symbol.upper()
    subs = _live_ws_subscribers.get(sym)
    if not subs:
        return
    for q in list(subs):
        if q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            pass


def _get_job_manager() -> Any:
    global _job_manager
    if _job_manager is None:
        from backtest.job_manager import SweepJobManager
        _job_manager = SweepJobManager()
    return _job_manager


def _get_alert_engine() -> AlertEngine:
    global _alert_engine
    if _alert_engine is None:
        _alert_engine = AlertEngine()
    return _alert_engine
_last_candle_ts: Dict[tuple, int] = {}
_watcher_evaluated_bar: Dict[tuple, int] = {}

# Cache-First & non-blocking background refresh state
_SYNC_COOLDOWN_S = 15.0
_bg_tasks: set = set()
_sync_cooldowns: Dict[tuple, float] = {}
_sync_inflight: set = set()
_signal_cache: Dict[tuple, Dict[str, Any]] = {}
_regime_cache: Dict[tuple, tuple] = {}


def _spawn_bg(coro) -> asyncio.Task:
    """Schedule a background asyncio task tracked cleanly for lifespan shutdown."""
    task = asyncio.create_task(coro)
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)
    return task


async def _write_queue_worker() -> None:
    """Serialize heavy SQLite/Parquet background writes off the asyncio event loop."""
    global _write_queue
    q = _write_queue
    if q is None:
        return
    while True:
        try:
            item = await q.get()
        except asyncio.CancelledError:
            break
        try:
            kind = item[0]
            if kind == "research_tick":
                sym = str(item[1])
                _queued_research_syms.discard(sym)
                latest = _pending_research_ticks.pop(sym, None)
                if latest is not None:
                    px, ex_sec = latest
                    from backend.research_lab import process_live_tick_for_experiments
                    await asyncio.to_thread(process_live_tick_for_experiments, sym, px, ex_sec)
            elif kind == "call":
                fn, args, kwargs = item[1], item[2], item[3]
                await asyncio.to_thread(fn, *args, **kwargs)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.debug("Async write worker item skipped: %s", exc)
        finally:
            q.task_done()


def _ensure_write_worker() -> None:
    global _write_queue, _write_queue_loop, _write_worker_task
    cur_loop = asyncio.get_running_loop()
    if _write_queue is None or _write_queue_loop is not cur_loop:
        _queued_research_syms.clear()
        _write_queue = asyncio.Queue(maxsize=256)
        _write_queue_loop = cur_loop
        _write_worker_task = asyncio.create_task(_write_queue_worker())
    elif _write_worker_task is None or _write_worker_task.done() or _write_worker_task.get_loop() is not cur_loop:
        _write_worker_task = asyncio.create_task(_write_queue_worker())


async def _stop_write_worker() -> None:
    global _write_queue, _write_queue_loop, _write_worker_task
    cur_loop = asyncio.get_running_loop()
    task = _write_worker_task
    _write_worker_task = None
    _write_queue = None
    _write_queue_loop = None
    _queued_research_syms.clear()
    if task is not None and not task.done() and task.get_loop() is cur_loop:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


def _enqueue_disk_write(fn, *args: Any, **kwargs: Any) -> None:
    """Push a blocking SQLite/Parquet write onto the off-loop async write queue."""
    try:
        cur_loop = asyncio.get_running_loop()
    except RuntimeError:
        fn(*args, **kwargs)
        return
    if _write_queue is not None and _write_queue_loop is cur_loop:
        try:
            _write_queue.put_nowait(("call", fn, args, kwargs))
            return
        except asyncio.QueueFull:
            pass
    _spawn_bg(asyncio.to_thread(fn, *args, **kwargs))


def _enqueue_research_tick(symbol: str, price: float, ex_sec: int) -> None:
    """Coalesce and enqueue live Research Lab tick persistence off the event loop."""
    sym = symbol.upper()
    _pending_research_ticks[sym] = (float(price), int(ex_sec))
    try:
        cur_loop = asyncio.get_running_loop()
    except RuntimeError:
        from backend.research_lab import process_live_tick_for_experiments
        process_live_tick_for_experiments(sym, price, ex_sec)
        return
    if _write_queue is not None and _write_queue_loop is cur_loop:
        if sym in _queued_research_syms:
            return
        try:
            _queued_research_syms.add(sym)
            _write_queue.put_nowait(("research_tick", sym))
            return
        except asyncio.QueueFull:
            _queued_research_syms.discard(sym)
    from backend.research_lab import process_live_tick_for_experiments
    _spawn_bg(asyncio.to_thread(process_live_tick_for_experiments, sym, price, ex_sec))


async def _bg_refresh_ticker(sym: str) -> None:
    key = ("ticker", sym)
    try:
        ticker = await fetch_ticker(sym)
        if ticker:
            clean = dict(ticker)
            clean.pop("raw", None)
            _state["latest_tickers"][sym] = clean
            await save_ticker_snapshot(ticker)
    except Exception as exc:
        logger.debug("Background ticker refresh skipped/offline (%s): %s", sym, exc)
    finally:
        _sync_inflight.discard(key)


async def _bg_refresh_candles(sym: str, res: str, min_bars: int) -> None:
    key = ("candles", sym, res)
    try:
        await sync_latest_candles(sym, res, min_bars=min_bars)
    except Exception as exc:
        logger.debug("Background candle refresh skipped/offline (%s @ %s): %s", sym, res, exc)
    finally:
        _sync_inflight.discard(key)


async def _bg_recover_candle_gaps(
    sym: str,
    res: str,
    gap_ranges: List[tuple],
    active_bucket: int,
) -> None:
    key = ("gap_recover", sym, res)
    try:
        await recover_candle_gaps(
            sym,
            res,
            gap_ranges=gap_ranges,
            current_active_bucket_sec=active_bucket,
        )
    except Exception as exc:
        logger.debug("Background gap recovery skipped/offline (%s @ %s): %s", sym, res, exc)
    finally:
        _sync_inflight.discard(key)


def _schedule_background_gap_recovery(
    sym: str,
    res: str,
    gap_ranges: List[tuple],
    active_bucket: int,
) -> None:
    """Trigger targeted background gap recovery with a 15-second per-symbol/res cooldown."""
    if not gap_ranges:
        return
    now = time.monotonic()
    g_key = ("gap_recover", sym, res)
    if g_key not in _sync_inflight and (now - _sync_cooldowns.get(g_key, -1e9)) >= _SYNC_COOLDOWN_S:
        _sync_cooldowns[g_key] = now
        _sync_inflight.add(g_key)
        _spawn_bg(_bg_recover_candle_gaps(sym, res, list(gap_ranges), active_bucket))


def _schedule_background_refresh(
    sym: str,
    res: str,
    *,
    sync_candles: bool = True,
    sync_ticker: bool = True,
    min_bars: int = 200,
) -> None:
    """Trigger background REST sync with a 15-second per-symbol cooldown lock."""
    now = time.monotonic()

    if sync_ticker:
        t_key = ("ticker", sym)
        if t_key not in _sync_inflight and (now - _sync_cooldowns.get(t_key, -1e9)) >= _SYNC_COOLDOWN_S:
            _sync_cooldowns[t_key] = now
            _sync_inflight.add(t_key)
            _spawn_bg(_bg_refresh_ticker(sym))

    if sync_candles:
        c_key = ("candles", sym, res)
        if c_key not in _sync_inflight and (now - _sync_cooldowns.get(c_key, -1e9)) >= _SYNC_COOLDOWN_S:
            _sync_cooldowns[c_key] = now
            _sync_inflight.add(c_key)
            _spawn_bg(_bg_refresh_candles(sym, res, min_bars))


def _df_to_candle_dicts(df_slice: pd.DataFrame) -> List[Dict[str, Any]]:
    """Fast vectorized conversion of OHLCV DataFrame slice to JSON dicts."""
    if df_slice.empty:
        return []
    times = [int(t) for t in df_slice.index]
    opens = df_slice["open"].astype(float).tolist()
    highs = df_slice["high"].astype(float).tolist()
    lows = df_slice["low"].astype(float).tolist()
    closes = df_slice["close"].astype(float).tolist()
    vols = (
        df_slice["volume"].astype(float).tolist()
        if "volume" in df_slice.columns
        else [0.0] * len(times)
    )
    return [
        {"time": t, "open": o, "high": h, "low": l, "close": c, "volume": v}
        for t, o, h, l, c, v in zip(times, opens, highs, lows, closes, vols)
    ]


async def _get_cached_ticker(sym: str, df: pd.DataFrame) -> Dict[str, Any]:
    """Return latest in-memory or SQLite cached ticker without waiting on Delta REST."""
    cached = _state["latest_tickers"].get(sym)
    if cached:
        out = dict(cached)
        out.pop("raw", None)
        return out

    db_row = await get_latest_ticker(sym)
    if db_row:
        vol = float(db_row.get("volume") or 0.0)
        out = {
            "symbol": sym,
            "mark_price": float(db_row.get("mark_price") or 0.0),
            "spot_price": float(db_row.get("spot_price") or 0.0),
            "volume": vol,
            "volume_24h": vol,
            "open_interest": float(db_row.get("open_interest") or 0.0),
            "funding_rate": float(db_row.get("funding_rate") or 0.0),
            "best_bid": float(db_row.get("best_bid") or 0.0),
            "best_ask": float(db_row.get("best_ask") or 0.0),
            "timestamp": int(db_row.get("ts") or 0),
        }
        _state["latest_tickers"][sym] = out
        return dict(out)

    if not df.empty:
        last_close = float(df["close"].iloc[-1])
        last_vol = float(df["volume"].iloc[-1]) if "volume" in df.columns else 0.0
        return {
            "symbol": sym,
            "mark_price": last_close,
            "spot_price": last_close,
            "volume": last_vol,
            "volume_24h": last_vol,
            "open_interest": 0.0,
            "funding_rate": 0.0,
            "best_bid": last_close,
            "best_ask": last_close,
            "timestamp": int(df.index[-1]),
            "cached_fallback": True,
        }
    return {}


def _compute_mtf_features(
    sym: str, df_base: pd.DataFrame, resolution: Optional[str] = None
) -> pd.DataFrame:
    """Load cached 1H, 4H, 1D & 15m Parquet candles if present and compute zero-lookahead MTF features."""
    df_1h = load_candles(sym, "1h")
    df_4h = load_candles(sym, "4h")
    df_1d = load_candles(sym, "1d")
    res_norm = normalize_resolution(resolution) if resolution else None
    df_15m = load_candles(sym, "15m") if res_norm != "15m" else pd.DataFrame()
    if resolution and hasattr(df_base, "attrs"):
        df_base.attrs["resolution"] = resolution
    out = compute_features(
        df_base,
        df_1h=df_1h if not df_1h.empty else None,
        df_1d=df_1d if not df_1d.empty else None,
        df_4h=df_4h if not df_4h.empty else None,
    )
    if resolution and hasattr(out, "attrs"):
        out.attrs["resolution"] = resolution
    if hasattr(out, "attrs"):
        out.attrs["symbol"] = sym
        if not df_15m.empty:
            out.attrs["df_15m"] = df_15m
    return out


def _enrich_signal_dict(
    sig: Any,
    df_feat: pd.DataFrame,
    sym: str,
    account_equity: float,
    strict_trend_only: bool,
    funding_rate: float,
    ts_map: Dict[int, int],
    val_cache: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """Attach Trend Tier lot sizing & 7-Gate Trust Certificate onto a TradeSignal dict."""
    d = sig.to_dict()
    bar_ts = int(sig.timestamp)
    idx = ts_map.get(bar_ts, len(df_feat) - 1 if not df_feat.empty else None)
    h4_bias = "NEUTRAL"
    vol_ratio_val = 1.0
    vol_regime_val = "Normal"
    if idx is not None and not df_feat.empty:
        row = df_feat.iloc[idx]
        d_bias = str(row.get("daily_bias", "NEUTRAL") or "NEUTRAL")
        h_bias = str(row.get("h1_bias", "NEUTRAL") or "NEUTRAL")
        h4_bias = str(row.get("h4_bias", "NEUTRAL") or "NEUTRAL")
        m_bias = str(row.get("m15_bias", "NEUTRAL") or "NEUTRAL")
        adx_val = float(row.get("adx_14", 18.0) or 18.0)
        vz = float(row.get("volume_zscore_20", 0.0) or 0.0)
        vol_ratio_val = max(0.5, 1.0 + vz * 0.5)
        vol_regime_val = str(row.get("volatility_regime", "Normal") or "Normal")
        feat_snap = {
            "daily_bias": d_bias,
            "h1_bias": h_bias,
            "h4_bias": h4_bias,
            "m15_bias": m_bias,
            "adx_14": adx_val,
            "bull_sweep": bool(row.get("bull_sweep", False)),
            "bear_sweep": bool(row.get("bear_sweep", False)),
            "bull_fvg": bool(row.get("bull_fvg", False)),
            "bear_fvg": bool(row.get("bear_fvg", False)),
            "bull_displacement": bool(row.get("bull_displacement", False)),
            "bear_displacement": bool(row.get("bear_displacement", False)),
        }
    else:
        d_bias = h_bias = m_bias = "NEUTRAL"
        adx_val = 18.0
        feat_snap = {"daily_bias": "NEUTRAL", "h1_bias": "NEUTRAL", "h4_bias": "NEUTRAL", "m15_bias": "NEUTRAL", "adx_14": 18.0}

    t_init = evaluate_trend_is_our_friend(
        symbol=sym,
        side=sig.side,
        daily_bias=d_bias,
        h1_bias=h_bias,
        m15_bias=m_bias,
        adx_14=adx_val,
        rr_ratio=float(sig.risk_reward),
        raw_probability=float(sig.alpha_score),
        strict_trend_only=strict_trend_only,
        account_equity=account_equity,
        entry_price=float(sig.entry_price),
        stop_loss=float(sig.stop_loss),
    )
    strat_key = str(sig.strategy or "rp-strategy")
    if strat_key not in val_cache:
        val_cache[strat_key] = _lookup_strategy_validation(sym, strat_key)

    audit = compute_seven_gate_trust_audit(
        symbol=sym,
        strategy=strat_key,
        side=sig.side,
        entry_price=float(sig.entry_price),
        stop_loss=float(sig.stop_loss),
        take_profit=float(sig.take_profit),
        rr_ratio=float(sig.risk_reward),
        alpha_score=float(sig.alpha_score),
        feat_snapshot=feat_snap,
        trend_decision=t_init,
        funding_rate=funding_rate,
        signal_metadata=getattr(sig, "metadata", None),
        validation_info=val_cache[strat_key],
    )
    t_final = evaluate_trend_is_our_friend(
        symbol=sym,
        side=sig.side,
        daily_bias=d_bias,
        h1_bias=h_bias,
        m15_bias=m_bias,
        adx_14=adx_val,
        rr_ratio=float(sig.risk_reward),
        raw_probability=float(sig.alpha_score),
        strict_trend_only=strict_trend_only,
        trust_score=float(audit["trust_score"]),
        account_equity=account_equity,
        entry_price=float(sig.entry_price),
        stop_loss=float(sig.stop_loss),
    )
    meta = dict(getattr(sig, "metadata", None) or {})
    rp_mult = float(meta.get("risk_multiplier", 1.0)) if meta else 1.0
    conf_est = float(sig.alpha_score) + (8.0 if (str(h_bias).upper() == str(h4_bias).upper() and h_bias != "NEUTRAL") else 0.0)
    adp = compute_adaptive_risk_profile(
        symbol=sym,
        side=sig.side,
        base_risk_pct=1.0,
        confluence_pct=conf_est,
        h4_bias=h4_bias,
        h1_bias=h_bias,
        volume_ratio=vol_ratio_val,
        is_danger_window=False,
        volatility_regime=vol_regime_val,
        account_equity=account_equity,
        entry_price=float(sig.entry_price),
        stop_loss=float(sig.stop_loss),
    )
    eff_risk_pct = round(float(t_final.risk_pct) * rp_mult, 2)
    eff_risk_usd = round(float(t_final.risk_usd) * rp_mult, 2)
    eff_risk_inr = round(float(t_final.risk_inr) * rp_mult, 2)
    eff_lots = max(1, int(round(float(t_final.recommended_lots) * rp_mult))) if t_final.recommended_lots > 0 else 0
    d.update({
        "trend_tier": t_final.trend_tier,
        "risk_pct": eff_risk_pct,
        "risk_usd": eff_risk_usd,
        "risk_inr": eff_risk_inr,
        "recommended_lots": eff_lots,
        "recommended_qty": round(float(t_final.recommended_qty) * rp_mult, 4),
        "lot_scale_label": t_final.lot_scale_label,
        "probability_multiplier": t_final.probability_multiplier,
        "trust_score": audit["trust_score"],
        "trust_grade": audit["trust_grade"],
        "trust_gates": audit["trust_gates"],
        "metadata": meta,
        "htf_bias_tag": meta.get("bias_tag"),
        "risk_multiplier": rp_mult,
        "risk_r_multiplier": adp["risk_r_multiplier"],
        "risk_mode_label": adp["risk_mode_label"],
        "confluence_pct": adp["confluence_pct"],
        "tp1_price": meta.get("tp1_price"),
        "tp2_price": meta.get("tp2_price"),
        "tp3_price": meta.get("tp3_price"),
        "tp1_rr": meta.get("tp1_rr"),
        "tp2_rr": meta.get("tp2_rr"),
        "tp3_rr": meta.get("tp3_rr"),
        "rp_invalid_sl": meta.get("rp_invalid_sl"),
        "entry_zone": meta.get("entry_zone"),
        "opposing_liquidity_tp": meta.get("opposing_liquidity_tp"),
    })
    return d


def _chart_overlays_for(
    strat: BaseStrategy,
    df_feat: pd.DataFrame,
    signals: List[Any],
) -> Dict[str, Any]:
    """Pass precomputed signals to RPStrategy/QHSStrategy so overlay generation avoids re-scanning."""
    if isinstance(strat, (RPStrategy, QHSStrategy)):
        return strat.get_chart_overlays(df_feat, signals=signals)
    return strat.get_chart_overlays(df_feat)


def _parse_brad_goh_modules_param(raw: Optional[str]) -> Optional[Dict[str, bool]]:
    """Parse comma-separated or JSON `brad_goh_modules` query parameter into normalized bool map."""
    if raw is None:
        return None
    txt = str(raw).strip()
    if not txt:
        return None
    low = txt.lower()
    if low in ("none", "off", "empty", "[]", "{}"):
        return {k: False for k in BRAD_GOH_MODULE_KEYS}
    if low in ("all", "default"):
        return {k: True for k in BRAD_GOH_MODULE_KEYS}
    if txt.startswith("{") or txt.startswith("["):
        try:
            import json
            parsed = json.loads(txt)
            return normalize_brad_goh_modules(parsed)
        except Exception:
            pass
    parts = [p.strip() for p in txt.split(",") if p.strip()]
    return normalize_brad_goh_modules(parts)


def _merge_strategy_overlays(
    dst: Dict[str, Any],
    src: Dict[str, Any],
) -> None:
    """Append non-duplicate strategy lines/zones/markers into `dst`."""
    for bucket in ("lines", "zones", "markers"):
        seen_ids = {str(item.get("id")) for item in dst[bucket] if isinstance(item, dict) and item.get("id") is not None}
        for item in src.get(bucket, []) or []:
            item_id = item.get("id") if isinstance(item, dict) else None
            if item_id is not None and str(item_id) in seen_ids:
                continue
            if item_id is not None:
                seen_ids.add(str(item_id))
            dst[bucket].append(item)
    if src.get("status") and not dst.get("status"):
        dst["status"] = src.get("status")


def _build_strategy_with_entry_mode(
    sname: str,
    entry_mode: str = "aggressive",
    brad_goh_modules: Optional[Dict[str, bool]] = None,
    qhs_slope_mode: str = "ATR",
):
    norm = str(sname).strip().lower()
    if norm in ("brad-goh-market-structure", "brad-goh", "brad_goh_structure") and brad_goh_modules is not None:
        return BradGohStructureStrategy(entry_mode=entry_mode, modules=brad_goh_modules)
    if norm in ("qhs-strategy", "qhs_strategy", "qhs"):
        return QHSStrategy(entry_mode=entry_mode, calc_method=qhs_slope_mode)
    try:
        return get_strategy(sname, entry_mode=entry_mode)
    except TypeError:
        return get_strategy(sname)


def _slice_df_to_end_ts(df: pd.DataFrame, end_ts: Optional[int]) -> pd.DataFrame:
    """Strictly truncate OHLCV DataFrame to `index <= end_ts` for zero-leakage Bar Replay."""
    if df is None or df.empty or end_ts is None or int(end_ts) <= 0:
        return df
    sliced = df[df.index <= int(end_ts)]
    return sliced if not sliced.empty else df.iloc[:1]


def _compute_signals_payload(
    sym: str,
    res: str,
    strategy: str,
    df: pd.DataFrame,
    account_equity: float = 1000.0,
    strict_trend_only: bool = False,
    entry_mode: str = "aggressive",
    skip_drop_unclosed: bool = False,
    brad_goh_modules: Optional[Dict[str, bool]] = None,
    qhs_slope_mode: str = "ATR",
) -> Dict[str, Any]:
    """Compute features, signals, 7-gate trust proof, and chart overlays strictly on closed/replay bars."""
    if skip_drop_unclosed:
        df_eval = df
    else:
        df_closed, _ = drop_unclosed_last_candle(df, resolution=res)
        df_eval = df_closed if len(df_closed) >= 30 else df
    df_feat = _compute_mtf_features(sym, df_eval, resolution=res)

    if strategy == "all":
        active_names = list(EXTENDED_STRATEGY_NAMES) + ["qhs-strategy", "crt-strategy"]
        try:
            promos = get_strategy_promotions_sync(symbol=sym)
            promoted_set = {
                str(p["strategy_id"]) for p in promos if p.get("promoted_to_live")
            }
            if promoted_set:
                active_names = [s for s in active_names if s in promoted_set]
        except Exception:
            pass

        sig_list = []
        merged_overlays: Dict[str, Any] = {"lines": [], "zones": [], "markers": []}
        for sname in active_names:
            strat = _build_strategy_with_entry_mode(
                sname, entry_mode=entry_mode, brad_goh_modules=brad_goh_modules, qhs_slope_mode=qhs_slope_mode
            )
            sname_sigs = strat.generate_signals(df_feat)
            sname_sigs = apply_live_agent_upgrade_to_signals(sname_sigs, df_feat, sname, sym)
            sig_list.extend(sname_sigs)
            ov = _chart_overlays_for(strat, df_feat, sname_sigs)
            _merge_strategy_overlays(merged_overlays, ov)
        sig_list.sort(key=lambda s: s.timestamp)
        strategy_overlays = merged_overlays
    elif strategy == "none":
        sig_list = []
        strategy_overlays = {"lines": [], "zones": [], "markers": []}
    else:
        strat = _build_strategy_with_entry_mode(
            strategy, entry_mode=entry_mode, brad_goh_modules=brad_goh_modules, qhs_slope_mode=qhs_slope_mode
        )
        sig_list = strat.generate_signals(df_feat)
        sig_list = apply_live_agent_upgrade_to_signals(sig_list, df_feat, strategy, sym)
        ov_raw = _chart_overlays_for(strat, df_feat, sig_list)
        strategy_overlays = {
            "lines": list(ov_raw.get("lines", []) or []),
            "zones": list(ov_raw.get("zones", []) or []),
            "markers": list(ov_raw.get("markers", []) or []),
        }
        if ov_raw.get("status"):
            strategy_overlays["status"] = ov_raw.get("status")

    norm_strat = str(strategy).strip().lower()
    if (
        brad_goh_modules is not None
        and any(brad_goh_modules.values())
        and norm_strat not in ("brad-goh-market-structure", "brad-goh", "brad_goh_structure", "all")
    ):
        companion_mods = dict(brad_goh_modules)
        if norm_strat in ("crt-strategy", "crt", "candle-range-theory", "candle_range_theory"):
            companion_mods["crt"] = False
        if any(companion_mods.values()):
            bg_suite = BradGohStructureStrategy(entry_mode=entry_mode, modules=companion_mods)
            bg_sigs = bg_suite.generate_signals(df_feat)
            bg_sigs = apply_live_agent_upgrade_to_signals(bg_sigs, df_feat, bg_suite.name, sym)
            seen_sig_keys = {(int(s.timestamp), str(s.side), str(s.strategy)) for s in sig_list}
            for bsig in bg_sigs:
                sk = (int(bsig.timestamp), str(bsig.side), str(bsig.strategy))
                if sk not in seen_sig_keys:
                    seen_sig_keys.add(sk)
                    sig_list.append(bsig)
            sig_list.sort(key=lambda s: s.timestamp)
            bg_ov = _chart_overlays_for(bg_suite, df_feat, bg_sigs)
            _merge_strategy_overlays(strategy_overlays, bg_ov)

    ts_map = {int(t): idx for idx, t in enumerate(df_feat.index.to_numpy())}
    ticker_cached = _state.get("latest_tickers", {}).get(sym) or {}
    funding_rate = float(ticker_cached.get("funding_rate") or 0.0)
    val_cache: Dict[str, Dict[str, Any]] = {}

    # Compute TimesFM 2.5 Range Cone (15m/1h) & ORB Hit-Rate Map on recent tail so cache-first signals stay fast
    df_tail = df_feat.iloc[-min(len(df_feat), 500):]
    cone_payload = forecast_range_cone(df_tail, resolution=res, horizon=12, use_timesfm=True)
    orb_map_payload = calc_orb_hit_map(df_tail, orb_minutes=15)

    enriched_signals = [
        _enrich_signal_dict(s, df_feat, sym, account_equity, strict_trend_only, funding_rate, ts_map, val_cache)
        for s in sig_list
    ]
    # Auto-cap recent live TPs outside TimesFM P90 envelope or <45% ORB hit rate targets
    for d_sig in enriched_signals[-5:]:
        ep = float(d_sig.get("entry_price") or 0.0)
        slp = float(d_sig.get("stop_loss") or 0.0)
        tpp = float(d_sig.get("take_profit") or 0.0)
        s_side = str(d_sig.get("side") or "LONG")
        if ep > 0 and slp > 0 and tpp > 0:
            tp_orb, orb_capped, _ = evaluate_orb_target_cap(df_feat, ep, s_side, tpp, slp, orb_map=orb_map_payload)
            tp_cone, cone_capped, p90_bound = cap_tp_by_timesfm_p90(entry=ep, side=s_side, tp_price=tp_orb, sl_price=slp, cone=cone_payload)
            if orb_capped or cone_capped:
                d_sig["take_profit"] = tp_cone
                d_sig["risk_reward"] = round(abs(tp_cone - ep) / max(abs(ep - slp), 1e-9), 2)
                if d_sig.get("tp1_price") is not None:
                    d_sig["tp1_price"] = tp_cone
            meta_ref = dict(d_sig.get("metadata") or {})
            meta_ref["tp_capped_by_timesfm_p90"] = bool(cone_capped)
            meta_ref["tp_capped_by_orb_hit_rate"] = bool(orb_capped)
            meta_ref["timesfm_p90_bound"] = p90_bound
            d_sig["metadata"] = meta_ref

    ov_df = df_feat[
        ["ema_21", "ema_50", "swing_high_20", "swing_low_20", "bull_fvg", "bear_fvg", "fvg_top", "fvg_bottom"]
    ].tail(1000)
    ov_times = [int(t) for t in ov_df.index]
    ema21 = [round(float(v), 4) if np.isfinite(v) else None for v in ov_df["ema_21"].tolist()]
    ema50 = [round(float(v), 4) if np.isfinite(v) else None for v in ov_df["ema_50"].tolist()]
    sh20 = [round(float(v), 4) if np.isfinite(v) else None for v in ov_df["swing_high_20"].tolist()]
    sl20 = [round(float(v), 4) if np.isfinite(v) else None for v in ov_df["swing_low_20"].tolist()]
    bfvg = [bool(v) for v in ov_df["bull_fvg"].tolist()]
    sfvg = [bool(v) for v in ov_df["bear_fvg"].tolist()]
    ftop = [round(float(v), 4) if np.isfinite(v) else None for v in ov_df["fvg_top"].tolist()]
    fbot = [round(float(v), 4) if np.isfinite(v) else None for v in ov_df["fvg_bottom"].tolist()]
    overlays = [
        {
            "time": t,
            "ema_21": e21,
            "ema_50": e50,
            "swing_high_20": sh,
            "swing_low_20": sl,
            "bull_fvg": bf,
            "bear_fvg": sf,
            "fvg_top": ft,
            "fvg_bottom": fb,
        }
        for t, e21, e50, sh, sl, bf, sf, ft, fb in zip(
            ov_times, ema21, ema50, sh20, sl20, bfvg, sfvg, ftop, fbot
        )
    ]

    whale_payload = analyze_whale_psychology(df_feat.iloc[-min(len(df_feat), 500):], symbol=sym, ticker=ticker_cached)
    ob_payload = calc_order_blocks(df_tail, swing_lookback=5, impulse_lookback=10)
    sw_hi_last = float(df_feat["swing_high_20"].iloc[-1]) if "swing_high_20" in df_feat.columns and pd.notna(df_feat["swing_high_20"].iloc[-1]) else np.nan
    sw_lo_last = float(df_feat["swing_low_20"].iloc[-1]) if "swing_low_20" in df_feat.columns and pd.notna(df_feat["swing_low_20"].iloc[-1]) else np.nan
    eq_pd = 0.5 * (sw_hi_last + sw_lo_last) if (np.isfinite(sw_hi_last) and np.isfinite(sw_lo_last) and sw_hi_last > sw_lo_last) else None
    adaptive_payload = evaluate_adaptive_concept_snapshot(
        df_feat,
        equilibrium=eq_pd,
        threshold_pct=72.0,
    )

    return _np_safe({
        "symbol": sym,
        "resolution": res,
        "strategy": strategy,
        "available_strategies": EXTENDED_STRATEGY_NAMES + ["qhs-strategy", "crt-strategy", "whale-bank-liquidity", "trend_liquidity_sweep"],
        "latest_features": latest_features_dict(df_feat),
        "signals": enriched_signals,
        "summary": BaseStrategy.summarize(sig_list),
        "overlays": overlays,
        "strategy_overlays": strategy_overlays,
        "rp_status": strategy_overlays.get("status"),
        "qhs_adaptive": get_qhs_adaptive_tuning(sym, res),
        "qhs_slope_mode": qhs_slope_mode,
        "timesfm_cone": cone_payload,
        "orb_hit_map": orb_map_payload,
        "whale_psychology": whale_payload,
        "order_blocks": ob_payload,
        "adaptive_concept": adaptive_payload,
        "brad_goh_modules": brad_goh_modules,
        "entry_mode": entry_mode,
        "account_equity": float(account_equity),
        "strict_trend_only": bool(strict_trend_only),
    })


def _get_telegram_notifier() -> TelegramNotifier:
    global _telegram_notifier
    if _telegram_notifier is None:
        _telegram_notifier = TelegramNotifier()
    return _telegram_notifier


def _get_paper_broker() -> PaperBroker:
    global _paper_broker
    if _paper_broker is None:
        _paper_broker = PaperBroker(notifier=_get_telegram_notifier())
    return _paper_broker


def _get_live_notifier() -> LiveSignalNotifier:
    global _live_signal_notifier
    if _live_signal_notifier is None:
        _live_signal_notifier = LiveSignalNotifier(bot=_get_telegram_notifier())
    return _live_signal_notifier


async def _scanner_stage_a_pass(df_closed: pd.DataFrame) -> bool:
    """
    Stage 1 Scanner A (<5ms vectorized coarse filter):
    Checks non-zero recent range/volume participation on the closed candle so
    frozen/illiquid bars never invoke heavy Stage 2 MTF consensus computation.
    """
    if df_closed.empty or len(df_closed) < 25:
        return False
    tail = df_closed.iloc[-25:]
    ranges = (tail["high"] - tail["low"]).to_numpy(dtype=float)
    closes = tail["close"].to_numpy(dtype=float)
    vols = tail["volume"].to_numpy(dtype=float) if "volume" in tail.columns else np.ones(len(tail))
    med_range = float(np.median(ranges[:-1])) if len(ranges) > 1 else 0.0
    med_vol = float(np.median(vols[:-1])) if len(vols) > 1 else 0.0
    last_ret = abs(closes[-1] - closes[-2]) / max(closes[-2], 1e-9)
    return bool(
        (ranges[-1] > 0 and (med_range <= 0 or ranges[-1] >= 0.35 * med_range))
        or last_ret >= 0.0005
        or (med_vol > 0 and vols[-1] >= 0.5 * med_vol)
    )


async def _live_signal_watcher_once(
    *,
    symbols: Optional[List[str]] = None,
    resolution: str = "15m",
    notifier: Optional[LiveSignalNotifier] = None,
    strategy_ids: Optional[List[str]] = None,
    require_promotion: bool = True,
    sync_remote: bool = True,
) -> List[Dict[str, Any]]:
    """
    2-Stage Live Scanner Architecture (strictly closed candles):
      • Stage 1 (Scanner A): <5ms liquidity & volatility filter across supported symbols.
      • Stage 2 (Scanner B): Deep MTF feature synthesis + Trend Gatekeeper +
        4-Pillar Consensus + HARD Statistical Promotion Gate (`promoted_to_live == True`)
        before Telegram/live dispatch; unpromoted hits log to `shadow_research_log`.
    """
    syms = symbols or WATCHED_SYMBOLS
    res = normalize_resolution(resolution)
    res_secs = RESOLUTION_SECONDS.get(res, 900)
    target_closed_ts = (int(time.time()) // res_secs) * res_secs - res_secs
    boot_ts = int(_state.get("server_boot_ts") or int(time.time()))
    sig_notifier = notifier or _get_live_notifier()
    strats = list(strategy_ids or EXTENDED_STRATEGY_NAMES)
    dispatched: List[Dict[str, Any]] = []

    for sym_raw in syms:
        sym = sym_raw.upper()
        w_key = (sym, res)
        if _watcher_evaluated_bar.get(w_key, 0) >= target_closed_ts:
            continue
        try:
            if sync_remote:
                try:
                    await asyncio.wait_for(sync_latest_candles(sym, res, min_bars=250), timeout=3.0)
                except Exception as sync_exc:
                    logger.debug("Watcher candle sync skipped (%s %s): %s", sym, res, sync_exc)

            df = await asyncio.to_thread(load_candles, sym, res)
            if df.empty or len(df) < 60:
                continue

            df_closed, _ = await asyncio.to_thread(drop_unclosed_last_candle, df, resolution=res)
            if df_closed.empty or len(df_closed) < 60:
                continue

            newest_closed_ts = int(df_closed.index[-1])
            if not await _scanner_stage_a_pass(df_closed):
                _watcher_evaluated_bar[w_key] = max(_watcher_evaluated_bar.get(w_key, 0), newest_closed_ts)
                continue

            # Stage 2: Deep MTF + Trend Gatekeeper + 4-Pillar Consensus
            df_eval = df_closed.iloc[-500:]
            df_feat = await asyncio.to_thread(_compute_mtf_features, sym, df_eval)
            ticker = await _get_cached_ticker(sym, df_eval)
            last_row = df_feat.iloc[-1]

            for strat_name in strats:
                try:
                    strat_obj = get_strategy(strat_name)
                    sigs = await asyncio.to_thread(strat_obj.generate_signals, df_feat)
                    newest_sigs = [s for s in sigs if int(s.timestamp) == newest_closed_ts]
                    if not newest_sigs:
                        continue
                    sig = newest_sigs[-1]

                    trend_dec = evaluate_trend_is_our_friend(
                        symbol=sym,
                        side=sig.side,
                        daily_bias=str(last_row.get("daily_bias", "NEUTRAL")),
                        h1_bias=str(last_row.get("h1_bias", "NEUTRAL")),
                        m15_bias=str(last_row.get("m15_bias", "NEUTRAL")),
                        adx_14=float(last_row.get("adx_14", 18.0) or 18.0),
                        rr_ratio=float(sig.risk_reward),
                        raw_probability=float(sig.alpha_score),
                    )
                    if not trend_dec.approved:
                        continue

                    consensus = await asyncio.to_thread(
                        evaluate_multi_model_consensus,
                        symbol=sym,
                        resolution=res,
                        strategy=strat_name,
                        df_ohlcv=df_eval,
                        df_feat=df_feat,
                        signal=sig,
                        ticker=ticker,
                        resolution_seconds=res_secs,
                        db_path=sig_notifier.db_path,
                    )
                    committee_verdict = str((consensus.get("committee") or {}).get("committee_verdict", "APPROVED"))
                    if committee_verdict == "VETOED":
                        continue

                    res_send = await sig_notifier.notify_if_new(
                        symbol=sym,
                        resolution=res,
                        signal=sig,
                        consensus=consensus,
                        server_boot_ts=boot_ts,
                        require_promotion=require_promotion,
                    )
                    if res_send.get("bar_ts"):
                        dispatched.append(res_send)
                        try:
                            from backend.daily_report import record_live_signal_event_sync
                            conf_val = float(
                                consensus.get("confluence_pct")
                                or ((consensus.get("kronos") or {}).get("tp_before_sl_prob", 0.5) * 100.0)
                            )
                            _enqueue_disk_write(
                                record_live_signal_event_sync,
                                symbol=sym,
                                resolution=res,
                                strategy=strat_name,
                                side=sig.side,
                                entry_price=float(sig.entry_price),
                                stop_loss=float(sig.stop_loss),
                                take_profit=float(sig.take_profit),
                                confluence_score=conf_val,
                                status="SENT" if res_send.get("sent") else str(res_send.get("reason") or "LOGGED"),
                                promoted_to_live=bool(res_send.get("promoted_to_live")),
                                db_path=sig_notifier.db_path,
                            )
                        except Exception as rec_exc:
                            logger.debug("Live signal event logging skipped: %s", rec_exc)
                except Exception as strat_exc:
                    logger.debug("Watcher strategy eval skipped (%s %s): %s", sym, strat_name, strat_exc)

            _watcher_evaluated_bar[w_key] = max(_watcher_evaluated_bar.get(w_key, 0), newest_closed_ts)
            try:
                from backend.research_lab import evaluate_indicator_experiments, evaluate_strategy_aggregator
                await asyncio.to_thread(
                    evaluate_indicator_experiments,
                    df_eval.iloc[-420:],
                    symbol=sym,
                    resolution=res,
                    db_path=sig_notifier.db_path,
                    record_live_trades=True,
                )
                await asyncio.to_thread(
                    evaluate_strategy_aggregator,
                    df_eval.iloc[-420:],
                    symbol=sym,
                    resolution=res,
                    df_feat=df_feat.iloc[-420:],
                    db_path=sig_notifier.db_path,
                    record_live_trades=True,
                )
            except Exception as rl_exc:
                logger.debug("Watcher Research Lab eval skipped (%s): %s", sym, rl_exc)
        except Exception as exc:
            logger.debug("Watcher symbol iteration failed (%s): %s", sym, exc)

    return dispatched


async def _live_signal_watcher_loop() -> None:
    """Periodic 15s background watcher scanning closed 15m bars for live signals."""
    while True:
        try:
            await asyncio.sleep(_WATCHER_INTERVAL_S)
            await _live_signal_watcher_once()
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Live signal watcher loop error: %s", exc)


async def _rest_ticker_fallback_loop() -> None:
    """
    Lightweight 1-second REST ticker fallback poller that bridges brief upstream
    WebSocket disconnects so live forming candles never freeze, stopping immediately
    once the upstream WebSocket reconnects.
    """
    logger.info("Starting 1s REST ticker fallback bridge while upstream WS reconnects.")
    _state["rest_bridge_active"] = True
    try:
        while True:
            col = _ws_collector
            if col is not None and col.is_connected and _state.get("upstream_ws_connected"):
                break
            active_syms = list(_live_ws_subscribers.keys())
            if not active_syms:
                active_syms = [cfg["symbols"]["primary"].upper()]

            async def _poll_one(s: str) -> None:
                try:
                    t = await fetch_ticker(s)
                    if not t:
                        return
                    clean = dict(t)
                    clean.pop("raw", None)
                    _state["latest_tickers"][s] = clean
                    now_ms = int(time.time() * 1000)
                    ex_ms = int(clean.get("exchange_ts_ms") or now_ms)
                    synced_now_sec = _update_server_clock(ex_ms)
                    _state["last_tick_ts_ms"] = now_ms
                    px = float(clean.get("close") or clean.get("mark_price") or clean.get("spot_price") or 0.0)
                    if px > 0:
                        ex_sec = ex_ms // 1000 if ex_ms > 1_000_000_000_000 else int(synced_now_sec)
                        for (c_sym, c_res), c_bar in list(_state["latest_candles"].items()):
                            if c_sym != s or not isinstance(c_bar, dict):
                                continue
                            step_s = RESOLUTION_SECONDS.get(c_res, 900)
                            active_b = (synced_now_sec // step_s) * step_s
                            if int(c_bar.get("time") or 0) == active_b:
                                c_bar["close"] = px
                                if px > float(c_bar.get("high") or px):
                                    c_bar["high"] = px
                                if px < float(c_bar.get("low") or px):
                                    c_bar["low"] = px
                                c_bar["exchange_ts_ms"] = ex_ms
                        _push_live_ws_event(
                            s,
                            {
                                "event": "rest_ticker",
                                "tick_price": px,
                                "tick_size": 0.0,
                                "trade_id": "",
                                "exchange_ts_ms": ex_ms,
                            },
                        )
                        _spawn_bg(save_ticker_snapshot(t))
                except Exception as exc:
                    logger.debug("REST bridge tick poll skipped (%s): %s", s, exc)

            await asyncio.gather(*(_poll_one(s) for s in active_syms), return_exceptions=True)
            await asyncio.sleep(1.0)
    except asyncio.CancelledError:
        pass
    finally:
        _state["rest_bridge_active"] = False
        logger.info("Stopped 1s REST ticker fallback bridge.")


def _start_rest_bridge() -> None:
    global _rest_fallback_task
    _state["rest_bridge_active"] = True
    cur_loop = asyncio.get_running_loop()
    if (
        _rest_fallback_task is None
        or _rest_fallback_task.done()
        or _rest_fallback_task.get_loop() is not cur_loop
    ):
        _rest_fallback_task = asyncio.create_task(_rest_ticker_fallback_loop())


async def _stop_rest_bridge() -> None:
    global _rest_fallback_task
    _state["rest_bridge_active"] = False
    cur_loop = asyncio.get_running_loop()
    task = _rest_fallback_task
    _rest_fallback_task = None
    if task is not None and not task.done() and task.get_loop() is cur_loop:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def _on_ws_connect() -> None:
    _state["upstream_ws_connected"] = True
    _state["ws_connected"] = True
    _state["ws_disconnect_reason"] = None
    _state["last_tick_ts_ms"] = int(time.time() * 1000)
    await _stop_rest_bridge()
    now_ms = int(time.time() * 1000)
    for s in list(_live_ws_subscribers.keys()):
        _push_live_ws_event(
            s,
            {
                "event": "heartbeat",
                "tick_price": 0.0,
                "tick_size": 0.0,
                "trade_id": "",
                "exchange_ts_ms": now_ms,
            },
        )


async def _on_ws_disconnect(reason: str) -> None:
    _state["upstream_ws_connected"] = False
    _state["ws_connected"] = False
    _state["ws_disconnect_reason"] = reason or "Upstream WebSocket disconnected"
    _start_rest_bridge()
    now_ms = int(time.time() * 1000)
    for s in list(_live_ws_subscribers.keys()):
        _push_live_ws_event(
            s,
            {
                "event": "disconnect",
                "tick_price": 0.0,
                "tick_size": 0.0,
                "trade_id": "",
                "exchange_ts_ms": now_ms,
            },
        )


async def _on_ticker(symbol: str, data: Dict[str, Any]) -> None:
    _state["latest_tickers"][symbol] = data
    _state["upstream_ws_connected"] = True
    _state["ws_connected"] = True
    _state["ws_disconnect_reason"] = None
    _state["last_tick_ts_ms"] = int(time.time() * 1000)
    if _state.get("rest_bridge_active"):
        await _stop_rest_bridge()
    _update_server_clock(data.get("exchange_ts_ms"))
    mark_px = float(data.get("close") or data.get("mark_price") or 0.0)
    _push_live_ws_event(
        symbol,
        {
            "event": "ticker",
            "tick_price": mark_px,
            "tick_size": 0.0,
            "trade_id": "",
            "exchange_ts_ms": int(data.get("exchange_ts_ms") or time.time() * 1000),
        },
    )
    broker = _get_paper_broker()
    if mark_px > 0 and broker.get_open_positions():
        await broker.process_live_tick(symbol, mark_px)


async def _on_trade(symbol: str, trade: Dict[str, Any]) -> None:
    price = float(trade.get("price") or 0.0)
    if price <= 0:
        return
    size = float(trade.get("size") or 0.0)
    ex_ms = int(trade.get("exchange_ts_ms") or time.time() * 1000)
    synced_now_sec = _update_server_clock(ex_ms)
    ex_sec = ex_ms // 1000
    if ex_sec > synced_now_sec + 10:
        return

    trade_id = str(trade.get("trade_id") or "").strip()
    last_tids = _state.setdefault("last_trade_ids", {})
    is_new_trade_id = bool(trade_id) and trade_id != last_tids.get(symbol, "")
    if trade_id:
        last_tids[symbol] = trade_id
    has_executed_trade = size > 0 or is_new_trade_id

    tkr = _state["latest_tickers"].get(symbol)
    if isinstance(tkr, dict):
        tkr["close"] = price
        tkr["last_price"] = price
        tkr["exchange_ts_ms"] = ex_ms
    else:
        _state["latest_tickers"][symbol] = {
            "symbol": symbol,
            "mark_price": price,
            "close": price,
            "exchange_ts_ms": ex_ms,
        }

    for (c_sym, c_res), c_bar in list(_state["latest_candles"].items()):
        if c_sym != symbol or not isinstance(c_bar, dict):
            continue
        step_s = RESOLUTION_SECONDS.get(c_res, 900)
        active_bucket = (synced_now_sec // step_s) * step_s
        bucket_ts = floor_bucket_sec(ex_sec, step_s)
        if bucket_ts <= 0 or bucket_ts > active_bucket:
            continue
        cur_bar_ts = int(c_bar.get("time") or 0)
        if bucket_ts < cur_bar_ts:
            continue
        if cur_bar_ts == bucket_ts:
            c_bar["close"] = price
            if price > float(c_bar.get("high") or price):
                c_bar["high"] = price
            if price < float(c_bar.get("low") or price):
                c_bar["low"] = price
            if size > 0:
                c_bar["volume"] = float(c_bar.get("volume") or 0.0) + size
            c_bar["exchange_ts_ms"] = ex_ms
        elif synced_now_sec >= bucket_ts and has_executed_trade:
            _state["latest_candles"][(c_sym, c_res)] = {
                "time": bucket_ts,
                "open": price,
                "high": price,
                "low": price,
                "close": price,
                "volume": max(0.0, size),
                "exchange_ts_ms": ex_ms,
            }

    _state["upstream_ws_connected"] = True
    _state["ws_connected"] = True
    _state["ws_disconnect_reason"] = None
    _state["last_tick_ts_ms"] = int(time.time() * 1000)
    if _state.get("rest_bridge_active"):
        await _stop_rest_bridge()
    _push_live_ws_event(
        symbol,
        {
            "event": "trade",
            "tick_price": price,
            "tick_size": size,
            "trade_id": trade_id,
            "exchange_ts_ms": ex_ms,
        },
    )
    now_mono = time.time()
    if now_mono - _research_tick_last.get(symbol, 0.0) >= 0.5:
        _research_tick_last[symbol] = now_mono
        _enqueue_research_tick(symbol, price, ex_sec)


async def _on_candle(symbol: str, resolution: str, candle: Dict[str, Any]) -> None:
    key = (symbol, resolution)
    step_s = RESOLUTION_SECONDS.get(resolution, 900)
    prev_ts = _last_candle_ts.get(key)
    synced_now_sec = _update_server_clock(candle.get("exchange_ts_ms"))
    active_bucket = (synced_now_sec // step_s) * step_s
    new_ts = floor_bucket_sec(candle.get("time"), step_s)
    if new_ts <= 0 or new_ts > active_bucket:
        return
    if prev_ts is not None and new_ts < prev_ts:
        return
    prev_bar = _state["latest_candles"].get(key)
    prev_bar_ts = int(prev_bar.get("time") or 0) if isinstance(prev_bar, dict) else 0
    if prev_bar_ts > 0 and new_ts < prev_bar_ts:
        return
    vol = float(candle.get("volume") or 0.0)
    if (prev_bar_ts == 0 or new_ts > prev_bar_ts) and (synced_now_sec < new_ts or vol <= 0):
        return
    norm_candle = dict(candle)
    norm_candle["time"] = new_ts
    _state["latest_candles"][key] = norm_candle
    _state["upstream_ws_connected"] = True
    _state["ws_connected"] = True
    _state["ws_disconnect_reason"] = None
    _state["last_tick_ts_ms"] = int(time.time() * 1000)
    if _state.get("rest_bridge_active"):
        await _stop_rest_bridge()
    _push_live_ws_event(
        symbol,
        {
            "event": "candle",
            "resolution": resolution,
            "tick_price": float(norm_candle.get("close") or 0.0),
            "tick_size": vol,
            "trade_id": "",
            "exchange_ts_ms": int(norm_candle.get("exchange_ts_ms") or time.time() * 1000),
        },
    )

    broker = _get_paper_broker()
    if prev_ts is not None and new_ts > prev_ts:
        _last_candle_ts[key] = new_ts
        try:
            df = await sync_latest_candles(symbol, resolution, min_bars=300)
            if not df.empty:
                close_px = float(df["close"].iloc[-1])
                if broker.running:
                    await broker.process_live_tick(
                        symbol, close_px, candle_closed=True, candle_close_price=close_px
                    )
                    await broker.evaluate_closed_candle(symbol, df)
                df_closed_rl, _ = drop_unclosed_last_candle(df, resolution=resolution)
                if not df_closed_rl.empty and len(df_closed_rl) >= 30:
                    df_sub = df_closed_rl.iloc[-420:]
                    _spawn_bg(
                        asyncio.to_thread(
                            _run_research_lab_sync,
                            symbol,
                            resolution,
                            df_sub,
                        )
                    )
        except Exception as exc:
            logger.warning("Closed candle evaluation failed (%s @ %s): %s", symbol, resolution, exc)
    elif prev_ts is None and new_ts > 0:
        _last_candle_ts[key] = new_ts


async def _ensure_ws_collector() -> WebSocketCollector:
    global _ws_collector, _ws_task
    if _ws_collector is None:
        _ws_collector = WebSocketCollector(
            symbols=[cfg["symbols"]["primary"]],
            resolutions=[cfg["data"]["default_resolution"]],
            on_ticker=_on_ticker,
            on_candle=_on_candle,
            on_trade=_on_trade,
            on_connect=_on_ws_connect,
            on_disconnect=_on_ws_disconnect,
        )
    if _ws_task is None or _ws_task.done():
        _ws_task = asyncio.create_task(_ws_collector.run())
    return _ws_collector


# ---------------------------------------------------------------------------
# Lifespan (startup / shutdown)
# ---------------------------------------------------------------------------

def _generate_seed_candles(symbol: str, res_secs: int = 900, count: int = 200) -> List[Dict[str, Any]]:
    """Generate deterministic local fallback OHLCV candles if Parquet is empty offline."""
    now_i = int(time.time())
    last_closed = (now_i // res_secs) * res_secs - res_secs
    px = {"BTCUSD": 88000.0, "XAUTUSD": 2650.0, "SOLUSD": 195.0, "XRPUSD": 1.45}.get(symbol, 1670.0)
    rows: List[Dict[str, Any]] = []
    for i in range(count):
        ts = last_closed - (count - 1 - i) * res_secs
        step = math.sin(i * 0.27) * px * 0.0022
        o = px
        c = max(0.01, px + step)
        hi = max(o, c) + px * 0.0012
        lo = max(0.01, min(o, c) - px * 0.0012)
        rows.append({
            "time": ts,
            "open": round(o, 4),
            "high": round(hi, 4),
            "low": round(lo, 4),
            "close": round(c, 4),
            "volume": round(120.0 + abs(math.cos(i * 0.4)) * 80.0, 2),
        })
        px = c
    return rows


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _watcher_task, _daily_report_task
    now_s = int(time.time())
    _state["startup_time"] = float(now_s)
    _state["server_boot_ts"] = now_s
    await init_db()
    _ensure_write_worker()

    # Seed notification_checkpoints to latest closed Parquet bar so startup never replays old signals
    try:
        await seed_notification_checkpoints_from_parquet(
            WATCHED_SYMBOLS,
            ["15m"],
            STRATEGY_NAMES + ["trend_liquidity_sweep"],
            drop_unclosed_fn=drop_unclosed_last_candle,
            res_seconds_map=RESOLUTION_SECONDS,
        )
    except Exception as exc:
        logger.warning("Notification checkpoint seed skipped: %s", exc)

    # Pre-warm ETHUSD ticker, candles, regime, and default signal cache non-blockingly
    primary_sym = cfg["symbols"]["primary"].upper()
    default_res = normalize_resolution(cfg["data"]["default_resolution"])
    res_secs = RESOLUTION_SECONDS.get(default_res, 900)
    try:
        df_warm = await asyncio.to_thread(load_candles, primary_sym, default_res)
        if df_warm.empty:
            try:
                df_warm = await asyncio.wait_for(
                    sync_latest_candles(primary_sym, default_res, min_bars=200),
                    timeout=3.0,
                )
            except Exception as sync_exc:
                logger.warning("Startup 3s Delta fetch skipped for %s: %s", primary_sym, sync_exc)
        if df_warm.empty:
            seed_rows = _generate_seed_candles(primary_sym, res_secs=res_secs, count=200)
            await asyncio.to_thread(save_candles, seed_rows, primary_sym, default_res)
            df_warm = await asyncio.to_thread(load_candles, primary_sym, default_res)
            logger.info("Seeded %d offline fallback candles for %s @ %s", len(seed_rows), primary_sym, default_res)

        await _get_cached_ticker(primary_sym, df_warm)
        if not df_warm.empty:
            tail_df = df_warm.iloc[-200:]
            last_ts = int(tail_df.index[-1])
            if len(tail_df) >= 60:
                lbl, metrics = await asyncio.to_thread(classify_regime, tail_df)
                _regime_cache[(primary_sym, default_res, len(tail_df), last_ts)] = (
                    lbl.value,
                    _np_safe(metrics),
                )
            full_last_ts = int(df_warm.index[-1])

            async def _warm_default_signals() -> None:
                try:
                    payload = await asyncio.to_thread(
                        _compute_signals_payload, primary_sym, default_res, "rp-strategy", df_warm
                    )
                    _signal_cache[(primary_sym, default_res, "rp-strategy", len(df_warm), full_last_ts)] = payload
                except Exception as w_exc:
                    logger.debug("Background signal cache pre-warm skipped: %s", w_exc)

            _spawn_bg_task(_warm_default_signals())
    except Exception as exc:
        logger.debug("Lifespan cache pre-warm skipped: %s", exc)

    await _ensure_ws_collector()
    if _watcher_task is None or _watcher_task.done():
        _watcher_task = asyncio.create_task(_live_signal_watcher_loop())
    if _daily_report_task is None or _daily_report_task.done():
        from backend.daily_report import daily_report_scheduler_loop
        _daily_report_task = asyncio.create_task(
            daily_report_scheduler_loop(_get_telegram_notifier)
        )
    _schedule_background_refresh(primary_sym, default_res, sync_candles=True, sync_ticker=True)
    logger.info("Quant Hydra API started (Cache-First). WS collector, 15s watcher & 08:00 IST report scheduler running.")

    yield

    if _daily_report_task and not _daily_report_task.done():
        _daily_report_task.cancel()
        try:
            await _daily_report_task
        except asyncio.CancelledError:
            pass

    if _watcher_task and not _watcher_task.done():
        _watcher_task.cancel()
        try:
            await _watcher_task
        except asyncio.CancelledError:
            pass

    for task in list(_bg_tasks):
        if not task.done():
            task.cancel()
    if _bg_tasks:
        await asyncio.gather(*list(_bg_tasks), return_exceptions=True)

    if _ws_collector:
        await _ws_collector.stop()
    await _stop_rest_bridge()
    if _ws_task and not _ws_task.done():
        _ws_task.cancel()
        try:
            await _ws_task
        except asyncio.CancelledError:
            pass
    await _stop_write_worker()
    logger.info("Quant Hydra API shutdown complete.")


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Quant Hydra",
    description="Modular quantitative crypto futures trading platform — Delta Exchange India",
    version="0.3.0",
    lifespan=lifespan,
)

_ALLOWED_CORS_ORIGINS: List[str] = [
    "http://127.0.0.1:3000",
    "http://localhost:3000",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_ALLOWED_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Return structured JSON with explicit CORS headers on uncaught errors."""
    logger.exception("Unhandled API exception on %s %s: %s", request.method, request.url.path, exc)
    origin = request.headers.get("origin", "")
    allow_origin = origin if origin in _ALLOWED_CORS_ORIGINS else "*"
    headers = {
        "Access-Control-Allow-Origin": allow_origin,
        "Access-Control-Allow-Methods": "*",
        "Access-Control-Allow-Headers": "*",
        "Vary": "Origin",
    }
    if allow_origin != "*":
        headers["Access-Control-Allow-Credentials"] = "true"
    return JSONResponse(
        status_code=500,
        content={"detail": str(exc) or "Internal server error"},
        headers=headers,
    )


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------

class BacktestRunRequest(BaseModel):
    symbol: str = Field(default="ETHUSD")
    resolution: str = Field(default="15m")
    strategy: str = Field(default="rp-strategy")
    initial_capital: float = Field(default=10000.0, gt=0)
    risk_per_trade_pct: float = Field(default=1.0, gt=0, le=25.0)
    leverage: int = Field(default=10, ge=1, le=200)
    fixed_margin_usd: Optional[float] = Field(default=None, ge=0.0)
    sl_mode: Literal["intrabar", "candle_close"] = Field(default="candle_close")
    rr_ratio: float = Field(default=2.5, ge=0.5, le=10.0)
    atr_sl_mult: float = Field(default=1.5, ge=0.2, le=5.0)
    adx_min: float = Field(default=18.0, ge=0.0, le=60.0)
    slippage_pct: float = Field(default=0.0008, ge=0.0, le=0.05)
    cooldown_bars: int = Field(default=4, ge=0, le=50)
    post_sl_cooldown_bars: int = Field(default=3, ge=0, le=20)
    deduct_gst: bool = Field(default=True)
    max_concurrent_positions: int = Field(default=1, ge=1, le=10)
    use_research_filters: bool = Field(default=True)
    use_ema200_filter: bool = Field(default=True)
    use_zscore_filter: bool = Field(default=True)
    use_ibs_filter: bool = Field(default=True)
    use_log_vol_filter: bool = Field(default=True)
    inverse_vol_sizing: bool = Field(default=True)
    loss_streak_throttle: bool = Field(default=True)
    include_validation: bool = Field(default=True)
    consensus_filter: bool = Field(default=False)
    strict_trend_only: bool = Field(default=False)
    entry_mode: str = Field(default="aggressive")
    qhs_slope_mode: str = Field(default="ATR")


class IndicatorSpec(BaseModel):
    id: str
    params: Dict[str, Any] = Field(default_factory=dict)


class IndicatorComputeRequest(BaseModel):
    symbol: str = Field(default="ETHUSD")
    resolution: str = Field(default="15m")
    count: int = Field(default=500, ge=30, le=5000)
    end_ts: Optional[int] = Field(default=None)
    indicators: Optional[List[IndicatorSpec]] = None


class ValidationSweepRequest(BaseModel):
    days: int = Field(default=60, ge=30, le=120)
    symbols: Optional[List[str]] = None
    strategy_ids: Optional[List[str]] = None
    resolution: str = Field(default="15m")
    sync_before_sweep: bool = Field(default=True)
    n_insample_perms: int = Field(default=60, ge=10, le=300)
    n_wf_perms: int = Field(default=30, ge=10, le=200)
    strict_trend_only: bool = Field(default=False)


class EvolutionSweepRequest(BaseModel):
    days: int = Field(default=60, ge=30, le=120)
    symbols: Optional[List[str]] = None
    strategy_ids: Optional[List[str]] = None
    resolution: str = Field(default="15m")
    iterations_per_pair: int = Field(default=250, ge=12, le=5000)
    n_mcpt_perms: int = Field(default=50, ge=10, le=300)
    sync_before_sweep: bool = Field(default=False)
    persist: bool = Field(default=True)


class SyncHistoryRequest(BaseModel):
    days: int = Field(default=90, ge=1, le=365)
    symbols: Optional[List[str]] = None
    resolutions: Optional[List[str]] = None


class ManualOrderRequest(BaseModel):
    symbol: str = Field(default="ETHUSD")
    side: Literal["LONG", "SHORT"]
    lots: int = Field(ge=1)
    leverage: float = Field(default=10.0, ge=1.0, le=200.0)
    margin_mode: Literal["isolated", "cross"] = Field(default="isolated")
    order_type: Literal["market", "limit", "maker_only"] = Field(default="market")
    limit_price: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    enforce_tradeguard: bool = Field(default=False)
    htf_bias: Optional[str] = None


class PaperResetRequest(BaseModel):
    balance: float = Field(default=10000.0, ge=100.0, le=10_000_000.0)


class PaperToggleRequest(BaseModel):
    running: Optional[bool] = None
    strategy: Optional[str] = None
    enabled: Optional[bool] = None
    sl_mode: Optional[Literal["intrabar", "candle_close"]] = None


class KillSwitchRequest(BaseModel):
    engaged: bool
    reason: str = "Manual operator kill-switch"
    close_all: bool = False


class AlertTriggerRequest(BaseModel):
    symbol: str
    price: float
    message: str


class CreateChartAlertRequest(BaseModel):
    symbol: str = Field(default="ETHUSD")
    resolution: str = Field(default="15m")
    condition: str = Field(default="CROSSING")
    target_price: Optional[float] = Field(default=None)
    current_price: Optional[float] = Field(default=None)
    message: str = Field(default="")
    color: Optional[str] = Field(default=None)


class RearmAlertRequest(BaseModel):
    current_price: Optional[float] = Field(default=None)


class UpdatePositionBracketRequest(BaseModel):
    stop_loss: Optional[float] = Field(default=None, ge=0.0)
    take_profit: Optional[float] = Field(default=None, ge=0.0)


class WorkspaceStateRequest(BaseModel):
    workspace_id: str = Field(default="default")
    updated_at: Optional[int] = None
    state: Dict[str, Any] = Field(default_factory=dict)


class AILabRunRequest(BaseModel):
    strategy_id: str = Field(default="all")
    symbol: str = Field(default="ETHUSD")
    resolution: str = Field(default="15m")
    lookback_days: int = Field(default=180, ge=7, le=365)
    force_refresh: bool = Field(default=False)


class AILabApplyUpgradeRequest(BaseModel):
    strategy_id: str
    symbol: str = Field(default="ETHUSD")
    resolution: str = Field(default="15m")
    lookback_days: int = Field(default=180, ge=7, le=365)
    override_params: Optional[Dict[str, Any]] = None


class TradeGuardRulesRequest(BaseModel):
    max_daily_loss_r: Optional[float] = Field(default=None, ge=0.5, le=20.0)
    max_trades_per_day: Optional[int] = Field(default=None, ge=1, le=50)
    loss_streak_limit: Optional[int] = Field(default=None, ge=1, le=10)
    loss_streak_cooldown_mins: Optional[int] = Field(default=None, ge=0, le=240)
    news_lockout_mins: Optional[int] = Field(default=None, ge=0, le=60)
    require_htf_alignment: Optional[bool] = None
    require_pre_session_checklist: Optional[bool] = None


class PreSessionChecklistRequest(BaseModel):
    htf_bias_confirmed: Optional[bool] = None
    strategy_locked: Optional[bool] = None
    max_daily_risk_set: Optional[bool] = None
    red_news_checked: Optional[bool] = None
    locked_strategy: Optional[str] = None
    htf_bias_note: Optional[str] = None


class JournalUpdateRequest(BaseModel):
    emotion_tag: Optional[str] = None
    notes: Optional[str] = None
    rule_compliant: Optional[bool] = None


class AgentHarnessConfigRequest(BaseModel):
    symbol: str = Field(default="ETHUSD")
    rules_config: Optional[Dict[str, Any]] = None
    filter_guardrails: Optional[Dict[str, Any]] = None
    sl_tp_policy: Optional[Dict[str, Any]] = None


class Harness2Request(BaseModel):
    strategy_id: str
    symbol: str = Field(default="ETHUSD")
    resolution: str = Field(default="15m")
    lookback_days: int = Field(default=60, ge=30, le=180)
    mode: Literal["sequential", "parallel"] = Field(default="sequential")
    k_branches: int = Field(default=3, ge=1, le=6)
    min_pf_gain: float = Field(default=0.10, ge=0.0, le=2.0)
    max_mc_dd_pct: float = Field(default=25.0, ge=5.0, le=80.0)


class OvernightTournamentRequest(BaseModel):
    symbols: Optional[List[str]] = None
    resolution: str = Field(default="15m")
    lookback_days: int = Field(default=60, ge=30, le=180)
    top_k_promote: int = Field(default=3, ge=1, le=6)


class MCPTValidationRequest(BaseModel):
    strategy_id: str
    symbol: str = Field(default="ETHUSD")
    resolution: str = Field(default="15m")
    lookback_days: int = Field(default=60, ge=14, le=180)
    n_insample_perms: int = Field(default=200, ge=20, le=500)
    n_wf_perms: int = Field(default=100, ge=20, le=300)
    train_ratio: float = Field(default=0.65, ge=0.4, le=0.85)
    params: Optional[Dict[str, Any]] = None
    entry_mode: Optional[str] = None


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/docs")


@app.api_route("/api/health", methods=["GET", "HEAD"])
async def health():
    uptime = round(time.time() - (_state["startup_time"] or time.time()), 1)
    ws_up = bool(_ws_collector.is_connected) if _ws_collector else bool(_state["ws_connected"])
    return {
        "status": "ok",
        "platform": "Quant Hydra",
        "version": "0.3.0",
        "ws_connected": ws_up or bool(_state["ws_connected"]),
        "upstream_ws_connected": ws_up,
        "rest_bridge_active": bool(_state.get("rest_bridge_active")),
        "disconnect_reason": _state.get("ws_disconnect_reason"),
        "last_tick_ts_ms": int(_state.get("last_tick_ts_ms") or 0),
        "uptime_seconds": uptime,
        "tracked_symbols": list(_state["latest_tickers"].keys()),
    }


@app.post("/api/ws/reconnect")
async def force_ws_reconnect(
    symbol: Optional[str] = Query(None),
    resolution: Optional[str] = Query(None),
):
    """Force an immediate upstream WebSocket reset and trigger REST ticker/candle sync."""
    col = await _ensure_ws_collector()
    if symbol:
        sym = symbol.upper()
        res = normalize_resolution(resolution or cfg["data"]["default_resolution"])
        _spawn_bg(col.ensure_subscription(sym, res))
        _schedule_background_refresh(sym, res, sync_candles=True, sync_ticker=True)
    if hasattr(col, "force_reconnect"):
        await col.force_reconnect("Manual click-to-reconnect")
    return {
        "status": "reconnecting",
        "ws_connected": bool(col.is_connected),
        "rest_bridge_active": bool(_state.get("rest_bridge_active")),
        "disconnect_reason": _state.get("ws_disconnect_reason"),
    }


def _find_listening_pids(ports: Sequence[int]) -> List[int]:
    """Discover listening process IDs on given local TCP ports without popping a console."""
    pids: List[int] = []
    if os.name == "nt":
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            out = subprocess.check_output(
                ["netstat", "-ano", "-p", "TCP"],
                text=True,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )
            port_tokens = {f":{p}" for p in ports}
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[3].upper() == "LISTENING":
                    local_addr = parts[1]
                    if any(local_addr.endswith(tok) for tok in port_tokens):
                        try:
                            pid_val = int(parts[4])
                            if pid_val > 0 and pid_val not in pids:
                                pids.append(pid_val)
                        except ValueError:
                            pass
        except Exception:
            pass
    return pids


async def _shutdown_background_services(frontend_pids: List[int]) -> None:
    await asyncio.sleep(0.25)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
    for fpid in frontend_pids:
        if fpid <= 0 or fpid == os.getpid():
            continue
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(fpid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=flags,
                    check=False,
                )
            else:
                os.kill(fpid, signal.SIGTERM)
        except Exception:
            pass
    try:
        os.kill(os.getpid(), signal.SIGTERM)
    except Exception:
        os._exit(0)


@app.post("/api/system/shutdown")
async def system_shutdown_endpoint(dry_run: bool = Query(False)):
    """Cleanly terminate hidden frontend (port 3000) and backend (self) processes."""
    frontend_pids = _find_listening_pids([3000])
    payload = {
        "status": "shutting_down",
        "backend_pid": os.getpid(),
        "frontend_pids": frontend_pids,
        "dry_run": bool(dry_run),
    }
    if not dry_run:
        _spawn_bg(_shutdown_background_services(frontend_pids))
    return payload


@app.get("/api/market/{symbol}")
async def market(
    symbol: str,
    candle_count: int = Query(200, ge=1, le=2000, description="Number of candles to return"),
    resolution: str = Query("15m", description="Candle resolution"),
    sync: bool = Query(True, description="Schedule background sync of latest candles from Delta REST"),
):
    """
    Cache-First market snapshot (<100ms):
    - Immediately returns cached local Parquet candles + in-memory/SQLite ticker
    - Schedules background REST ticker/candle sync asynchronously with a 15s cooldown
    """
    sym = symbol.upper()
    res = normalize_resolution(resolution)

    collector = await _ensure_ws_collector()
    _spawn_bg(collector.ensure_subscription(sym, res))

    step_s = RESOLUTION_SECONDS.get(res, 900)
    active_bucket = get_current_active_bucket_sec(step_s, int(_state.get("clock_offset_ms") or 0))
    df = _filter_future_df(load_candles(sym, res), res)
    df_tail = df.iloc[-candle_count:] if not df.empty else df
    candles_out = ensure_candle_continuity(
        _df_to_candle_dicts(df_tail),
        res,
        current_active_bucket_sec=active_bucket,
    )
    if len(candles_out) > candle_count:
        candles_out = candles_out[-candle_count:]
    ticker = await _get_cached_ticker(sym, df)

    if sync:
        _schedule_background_refresh(
            sym,
            res,
            sync_candles=True,
            sync_ticker=True,
            min_bars=max(candle_count, 200),
        )
    else:
        _schedule_background_refresh(sym, res, sync_candles=False, sync_ticker=True)

    regime_label = "Insufficient data"
    regime_metrics: Dict[str, Any] = {}
    if len(df_tail) >= 60:
        r_key = (sym, res, len(df_tail), int(df_tail.index[-1]))
        cached_reg = _regime_cache.get(r_key)
        if cached_reg:
            regime_label, regime_metrics = cached_reg
        else:
            try:
                lbl, metrics = classify_regime(df_tail)
                regime_label = lbl.value
                regime_metrics = _np_safe(metrics)
                _regime_cache[r_key] = (regime_label, regime_metrics)
            except Exception as e:
                logger.warning("Regime classification error: %s", e)

    ws_up = bool(collector.is_connected) or _state["ws_connected"]

    return _np_safe({
        "symbol": sym,
        "ticker": ticker,
        "regime": regime_label,
        "regime_metrics": regime_metrics,
        "candles": candles_out,
        "candle_count": len(candles_out),
        "resolution": res,
        "ws_connected": ws_up,
        "cached": True,
    })


@app.get("/api/candles/{symbol}")
async def candles(
    symbol: str,
    resolution: str = Query("15m"),
    limit: int = Query(500, ge=1, le=5000),
    tail: Optional[int] = Query(None, ge=1, le=5000),
    sync: bool = Query(True, description="Schedule background sync from Delta REST"),
    from_ts: Optional[int] = Query(None, alias="from", ge=0, description="Optional start Unix ts (s) for gap backfill"),
    to_ts: Optional[int] = Query(None, alias="to", ge=0, description="Optional end Unix ts (s) for gap backfill"),
    backfill: bool = Query(False, description="Synchronously fetch missing [from, to] candles before responding"),
):
    """
    Cache-First OHLCV candles endpoint (<100ms):
    Returns cached local Parquet immediately and refreshes Delta REST asynchronously,
    or performs synchronous gap backfill when `from` / `backfill=true` is supplied.
    """
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    step_s = RESOLUTION_SECONDS.get(res, 900)
    active_bucket = get_current_active_bucket_sec(step_s, int(_state.get("clock_offset_ms") or 0))
    limit_val = limit if isinstance(limit, int) else 500
    tail_val = tail if isinstance(tail, int) else None
    sync_val = sync if isinstance(sync, bool) else True
    from_val = from_ts if isinstance(from_ts, int) else None
    to_val = to_ts if isinstance(to_ts, int) else None
    backfill_val = backfill if isinstance(backfill, bool) else False
    count_req = tail_val or limit_val

    wants_backfill = bool(backfill_val or (from_val is not None and from_val > 0))
    if wants_backfill:
        try:
            df = await asyncio.wait_for(
                sync_candles_gap_range(sym, res, start_ts=from_val, end_ts=to_val),
                timeout=5.0,
            )
        except Exception:
            df = load_candles(sym, res)
    else:
        df = load_candles(sym, res)
        if sync_val:
            _schedule_background_refresh(
                sym,
                res,
                sync_candles=True,
                sync_ticker=False,
                min_bars=count_req,
            )

    df = _filter_future_df(df, res)
    if not df.empty and from_val is not None and from_val > 0:
        df_range = df[df.index >= int(from_val)]
        if to_val is not None and to_val > 0:
            df_range = df_range[df_range.index <= int(to_val)]
        df_slice = df_range.iloc[-max(count_req, len(df_range)):] if len(df_range) <= count_req else df_range.iloc[-count_req:]
    else:
        df_slice = df.iloc[-count_req:] if not df.empty else df
    rows = _df_to_candle_dicts(df_slice)

    gap_ranges = detect_candle_gap_ranges(
        rows,
        res,
        current_active_bucket_sec=active_bucket,
    )
    if gap_ranges:
        if wants_backfill:
            try:
                df_recovered = await asyncio.wait_for(
                    recover_candle_gaps(
                        sym,
                        res,
                        gap_ranges=gap_ranges,
                        current_active_bucket_sec=active_bucket,
                    ),
                    timeout=3.0,
                )
                df_recovered = _filter_future_df(df_recovered, res)
                if not df_recovered.empty:
                    if from_val is not None and from_val > 0:
                        df_range = df_recovered[df_recovered.index >= int(from_val)]
                        if to_val is not None and to_val > 0:
                            df_range = df_range[df_range.index <= int(to_val)]
                        df_slice = df_range if len(df_range) <= count_req else df_range.iloc[-count_req:]
                    else:
                        df_slice = df_recovered.iloc[-count_req:]
                    rows = _df_to_candle_dicts(df_slice)
            except Exception as exc:
                logger.debug("Targeted backfill recovery skipped (%s @ %s): %s", sym, res, exc)
        elif sync_val:
            _schedule_background_gap_recovery(sym, res, gap_ranges, active_bucket)

    rows = ensure_candle_continuity(
        rows,
        res,
        current_active_bucket_sec=active_bucket,
    )
    if from_val is None and len(rows) > count_req:
        rows = rows[-count_req:]

    return _np_safe({
        "symbol": sym,
        "resolution": res,
        "count": len(rows),
        "candles": rows,
        "cached": not wants_backfill,
        "backfilled": wants_backfill,
        "syncing": bool(df.empty and sync_val),
    })


@app.get("/api/signals")
@app.get("/api/signals/{symbol}")
async def signals(
    symbol: str = "ETHUSD",
    resolution: str = Query("15m", description="Candle resolution"),
    strategy: str = Query("rp-strategy", description="Strategy ID or 'all'"),
    sync: bool = Query(False, description="Optionally schedule background sync"),
    account_equity: float = Query(1000.0, ge=1.0, description="Account equity USD for lot sizing"),
    strict_trend_only: bool = Query(False, description="Veto counter-trend setups against 1D/1H"),
    entry_mode: str = Query("aggressive", description="Entry mode: aggressive or conservative"),
    end_ts: Optional[int] = Query(None, description="Optional Bar Replay cutoff timestamp (Unix seconds)"),
    brad_goh_modules: Optional[str] = Query(None, description="Comma-separated or JSON Brad Goh Suite toggles"),
    qhs_slope_mode: str = Query("ATR", description="QHS LuxAlgo slope mode: ATR, Stdev, or Linreg"),
):
    """
    Cache-First Phase 2/4 feature engineering + selected strategy (or all 4) on stored candles.
    Returns latest features, signals enriched with Trend Lots & 7-Gate Trust Proof, and chart overlays.
    """
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    if not isinstance(strategy, str):
        strategy = "rp-strategy"
    else:
        strategy = normalize_strategy_id(strategy) or strategy
    if not isinstance(sync, bool):
        sync = False
    if not isinstance(account_equity, (int, float)):
        account_equity = 1000.0
    if not isinstance(strict_trend_only, bool):
        strict_trend_only = False
    if not isinstance(entry_mode, str):
        entry_mode = "aggressive"
    if not isinstance(brad_goh_modules, str):
        brad_goh_modules = None
    if not isinstance(qhs_slope_mode, str):
        qhs_slope_mode = "ATR"
    parsed_bg_mods = _parse_brad_goh_modules_param(brad_goh_modules)

    if strategy not in ("all", "none"):
        try:
            get_strategy(strategy)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    df = _filter_future_df(load_candles(sym, res), res)
    if sync or df.empty:
        _schedule_background_refresh(sym, res, sync_candles=True, sync_ticker=False, min_bars=500)

    is_replay = isinstance(end_ts, int) and end_ts > 0
    if is_replay:
        df = _slice_df_to_end_ts(df, end_ts)

    if len(df) > 1800:
        # Keep live signal/overlay computation O(1) (~18.75 days on 15m) regardless of Parquet archive growth
        df = df.iloc[-1800:]

    if df.empty:
        return _np_safe({
            "symbol": sym,
            "resolution": res,
            "strategy": strategy,
            "available_strategies": EXTENDED_STRATEGY_NAMES + ["qhs-strategy", "crt-strategy", "whale-bank-liquidity", "trend_liquidity_sweep"],
            "latest_features": {},
            "signals": [],
            "summary": {"total": 0},
            "overlays": [],
            "strategy_overlays": {"lines": [], "zones": [], "markers": []},
            "rp_status": None,
            "qhs_adaptive": get_qhs_adaptive_tuning(sym, res),
            "qhs_slope_mode": qhs_slope_mode,
            "cached": True,
            "syncing": True,
            "account_equity": float(account_equity),
            "strict_trend_only": bool(strict_trend_only),
            "entry_mode": entry_mode,
            "brad_goh_modules": parsed_bg_mods,
        })

    bg_cache_sig = (
        tuple((k, bool(parsed_bg_mods.get(k, False))) for k in BRAD_GOH_MODULE_KEYS)
        if parsed_bg_mods is not None
        else None
    )
    cache_key = (
        sym,
        res,
        strategy,
        len(df),
        int(df.index[-1]),
        round(float(account_equity), 2),
        bool(strict_trend_only),
        entry_mode,
        int(end_ts) if is_replay else 0,
        bg_cache_sig,
        qhs_slope_mode,
    )
    cached_payload = _signal_cache.get(cache_key)
    if cached_payload is not None:
        return cached_payload

    payload = await asyncio.to_thread(
        _compute_signals_payload,
        sym,
        res,
        strategy,
        df,
        float(account_equity),
        bool(strict_trend_only),
        entry_mode,
        is_replay,
        parsed_bg_mods,
        qhs_slope_mode,
    )
    if len(_signal_cache) > 32:
        _signal_cache.clear()
    _signal_cache[cache_key] = payload
    return payload


@app.get("/api/quant/consensus/{symbol}")
async def quant_consensus(
    symbol: str = "ETHUSD",
    resolution: str = Query("15m"),
    strategy: str = Query("rp-strategy"),
    account_equity: float = Query(1000.0, ge=1.0),
    strict_trend_only: bool = Query(False),
):
    """
    4-Pillar Multi-Model Quantum Consensus combining:
      1) Kronos Probabilistic OHLCV Forecaster (60 paths x 12 horizon bars)
      2) MiroFish Agent-Based Liquidity & Cascade Swarm (5 cohorts x 20 steps)
      3) TradingAgents Adversarial Bull/Bear Debate & 3-Tier Risk Committee
      4) Settle-and-Reflect Decision Memory Post-Mortem Lessons
    """
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    res_secs = RESOLUTION_SECONDS.get(res, 900)
    if not isinstance(strategy, str):
        strategy = "rp-strategy"
    else:
        strategy = normalize_strategy_id(strategy) or strategy
    if not isinstance(account_equity, (int, float)):
        account_equity = 1000.0
    if not isinstance(strict_trend_only, bool):
        strict_trend_only = False
    if strategy not in ("all", "none"):
        try:
            get_strategy(strategy)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    df = load_candles(sym, res)
    if df.empty:
        df = await _sync_and_load_closed_candles(sym, res)
    else:
        _schedule_background_refresh(sym, res, sync_candles=True, sync_ticker=True, min_bars=300)

    df_closed, _ = drop_unclosed_last_candle(df, resolution=res)
    df_eval = df_closed if len(df_closed) >= 30 else df
    ticker = await _get_cached_ticker(sym, df_eval)

    def _compute_consensus_sync() -> Dict[str, Any]:
        df_feat = _compute_mtf_features(sym, df_eval, resolution=res)
        latest_sig = None
        eval_strat = "rp-strategy" if strategy in ("all", "none") else strategy

        if strategy == "all":
            cands = []
            for sname in EXTENDED_STRATEGY_NAMES:
                sigs = get_strategy(sname).generate_signals(df_feat)
                if sigs:
                    cands.append(sigs[-1])
            if cands:
                cands.sort(key=lambda s: (int(s.timestamp), int(s.alpha_score)))
                latest_sig = cands[-1]
                eval_strat = latest_sig.strategy
        elif strategy != "none":
            sigs = get_strategy(strategy).generate_signals(df_feat)
            if sigs:
                latest_sig = sigs[-1]

        # Only attach signal as live active setup if it fired on the latest evaluated bar
        # or within the recent 2 bars; otherwise pass latest bar signal metadata or synthetic probe
        if latest_sig is not None and len(df_feat) >= 3:
            min_recent_ts = int(df_feat.index[-3])
            if int(latest_sig.timestamp) < min_recent_ts:
                latest_sig = None

        dd_pct = 0.0
        if _paper_broker is not None:
            dd_pct = max(0.0, -float(_paper_broker.get_status().get("daily_pnl_pct", 0.0)))

        return evaluate_multi_model_consensus(
            symbol=sym,
            resolution=res,
            strategy=eval_strat,
            df_ohlcv=df_eval,
            df_feat=df_feat,
            signal=latest_sig,
            ticker=ticker,
            resolution_seconds=res_secs,
            drawdown_pct=dd_pct,
            strict_trend_only=bool(strict_trend_only),
            account_equity=float(account_equity),
        )

    payload = await asyncio.to_thread(_compute_consensus_sync)
    return _np_safe(payload)


# ---------------------------------------------------------------------------
# Phase 3 Backtest Endpoints
# ---------------------------------------------------------------------------

_IST_TZ = timezone(timedelta(hours=5, minutes=30))


async def _sync_and_load_closed_candles(sym: str, res: str) -> pd.DataFrame:
    """Sync latest candles (bounded to 3s, Parquet fallback) and drop any unclosed live bar."""
    try:
        await asyncio.wait_for(sync_latest_candles(sym, res, min_bars=500), timeout=3.0)
    except Exception as exc:
        logger.debug("Bounded pre-backtest candle sync skipped (%s %s): %s", sym, res, exc)

    df = await asyncio.to_thread(load_candles, sym, res)
    if df.empty:
        raise HTTPException(status_code=404, detail=f"No candles found for {sym} @ {res}")

    df_closed, _ = await asyncio.to_thread(drop_unclosed_last_candle, df, resolution=res)
    return df_closed


def _dataset_window_metadata(df_closed: pd.DataFrame) -> Dict[str, Any]:
    """Return formatted IST start/end timestamps and closed candle count."""
    if df_closed.empty:
        return {
            "dataset_start_ist": "",
            "dataset_end_ist": "",
            "closed_bars_count": 0,
            "dataset_end_ts": 0,
        }
    start_ts = int(df_closed.index[0])
    end_ts = int(df_closed.index[-1])
    return {
        "dataset_start_ist": datetime.fromtimestamp(start_ts, tz=_IST_TZ).strftime("%d %b %Y %H:%M IST"),
        "dataset_end_ist": datetime.fromtimestamp(end_ts, tz=_IST_TZ).strftime("%d %b %Y %H:%M IST"),
        "closed_bars_count": int(len(df_closed)),
        "dataset_end_ts": end_ts,
    }


@app.post("/api/backtest/run")
async def run_backtest(req: BacktestRunRequest):
    """Run bar-by-bar event-driven backtest with Delta fees, slippage, and MFE/MAE."""
    sym = req.symbol.upper()
    res = normalize_resolution(req.resolution)
    strategy = normalize_strategy_id(req.strategy) or req.strategy

    df_closed = await _sync_and_load_closed_candles(sym, res)
    window_meta = _dataset_window_metadata(df_closed)

    bt_cfg = BacktestConfig(
        initial_capital=req.initial_capital,
        risk_per_trade_pct=req.risk_per_trade_pct,
        sl_mode=req.sl_mode,
        strategy=strategy,
        symbol=sym,
        leverage=req.leverage,
        fixed_margin_usd=req.fixed_margin_usd if (req.fixed_margin_usd and req.fixed_margin_usd > 0) else None,
        rr_ratio=req.rr_ratio,
        atr_sl_mult=req.atr_sl_mult,
        adx_min=req.adx_min,
        slippage_pct=req.slippage_pct,
        cooldown_bars=req.cooldown_bars,
        post_sl_cooldown_bars=req.post_sl_cooldown_bars,
        deduct_gst=req.deduct_gst,
        max_concurrent_positions=req.max_concurrent_positions,
        use_research_filters=req.use_research_filters,
        use_ema200_filter=req.use_ema200_filter,
        use_zscore_filter=req.use_zscore_filter,
        use_ibs_filter=req.use_ibs_filter,
        use_log_vol_filter=req.use_log_vol_filter,
        inverse_vol_sizing=req.inverse_vol_sizing,
        loss_streak_throttle=req.loss_streak_throttle,
        consensus_filter=req.consensus_filter,
        strict_trend_only=req.strict_trend_only,
        entry_mode=req.entry_mode,
        qhs_slope_mode=req.qhs_slope_mode,
        record_memory=True,
    )
    df_feat_closed = await asyncio.to_thread(_compute_mtf_features, sym, df_closed, res)
    result = await asyncio.to_thread(BacktestEngine(bt_cfg).run, df_closed, df_feat_closed, None, None, True, res)
    from backtest.pruner import summarize_sl_failure_diagnostics
    from backtest.quant_math import run_monte_carlo, run_walk_forward
    from backend.daily_report import record_backtest_activity_sync
    sl_diag = await asyncio.to_thread(summarize_sl_failure_diagnostics, result.trades, df_feat_closed)
    try:
        bt_tp = sum(1 for t in result.trades if ("TP" in str(t.exit_reason).upper()) or float(t.net_pnl) > 0)
        bt_sl = max(0, len(result.trades) - bt_tp)
        bt_net_r = float(sum(float(t.r_multiple) for t in result.trades))
        bt_wr = float((result.metrics or {}).get("win_rate_pct", 0.0))
        bt_pf = float((result.metrics or {}).get("profit_factor", 0.0))
        await asyncio.to_thread(
            record_backtest_activity_sync,
            symbol=sym,
            resolution=res,
            strategy=strategy,
            total_trades=len(result.trades),
            tp_hits=bt_tp,
            sl_hits=bt_sl,
            win_rate_pct=bt_wr,
            net_r=bt_net_r,
            profit_factor=bt_pf,
            candles_analyzed=len(df_closed),
            top_cause=str((sl_diag or {}).get("dominant_cause") or ""),
        )
    except Exception as rec_exc:
        logger.debug("Backtest activity logging skipped: %s", rec_exc)
    promos = await asyncio.to_thread(get_strategy_promotions_sync, sym, strategy)
    promo_row = promos[0] if promos else {
        "symbol": sym,
        "strategy_id": strategy,
        "promoted_to_live": False,
        "in_sample_pf": 0.0,
        "oos_walk_forward_pf": 0.0,
        "insample_mcpt_p": 1.0,
        "walk_forward_mcpt_p": 1.0,
    }
    payload: Dict[str, Any] = {
        "symbol": sym,
        "resolution": res,
        "strategy": strategy,
        "strict_trend_only": req.strict_trend_only,
        "sl_diagnostics": sl_diag,
        "promotion_status": promo_row,
        **window_meta,
        **result.to_dict(),
    }
    if req.include_validation:
        wf = await asyncio.to_thread(run_walk_forward, df_closed, BacktestEngine, bt_cfg, 0.70)
        mc = await asyncio.to_thread(
            run_monte_carlo, result.trades, req.initial_capital, 1000
        )
        payload["walk_forward"] = wf
        payload["monte_carlo"] = mc
    return _np_safe(payload)


@app.post("/api/backtest/validation-sweep")
async def backtest_validation_sweep(req: ValidationSweepRequest):
    """
    Run 45-60 day multi-asset Parquet sync + Walk-Forward + MCPT Promotion Gate +
    5-category SL Failure Diagnostics across all assets and strategies.
    """
    target_syms = [s.upper() for s in (req.symbols or WATCHED_SYMBOLS)]
    if req.sync_before_sweep:
        try:
            await asyncio.wait_for(
                sync_multi_asset_history(
                    days=req.days,
                    symbols=target_syms,
                    resolutions=["15m", "1h", "1d"],
                ),
                timeout=35.0,
            )
        except Exception as exc:
            logger.warning("Pre-sweep multi-asset sync bounded/partial: %s", exc)

    from backtest.pruner import run_multi_asset_validation_sweep
    norm_strats = (
        [normalize_strategy_id(s) or s for s in req.strategy_ids]
        if req.strategy_ids
        else None
    )
    sweep_res = await asyncio.to_thread(
        run_multi_asset_validation_sweep,
        symbols=target_syms,
        strategy_ids=norm_strats,
        resolution=normalize_resolution(req.resolution),
        n_insample_perms=req.n_insample_perms,
        n_wf_perms=req.n_wf_perms,
        strict_trend_only=req.strict_trend_only,
        persist=True,
    )
    return _np_safe(sweep_res)


@app.get("/api/strategies/promotions")
async def list_strategy_promotions(
    symbol: Optional[str] = Query(None),
    strategy_id: Optional[str] = Query(None),
):
    """Fetch statistical LIVE_PROMOTED vs RESEARCH_ONLY matrix and SHADOW_RESEARCH hits."""
    promos = await asyncio.to_thread(
        get_strategy_promotions_sync,
        symbol=symbol,
        strategy_id=strategy_id,
    )
    shadows = await asyncio.to_thread(get_shadow_research_sync, symbol=symbol, limit=30)
    return sanitize_for_json({
        "promotions": promos,
        "promoted_count": sum(1 for p in promos if p.get("promoted_to_live")),
        "total_tracked": len(promos),
        "shadow_research": shadows,
        "shadow_count": len(shadows),
    })


@app.post("/api/backtest/evolution-sweep")
async def start_backtest_evolution_sweep(req: EvolutionSweepRequest):
    """
    Launch non-blocking background AI Strategy Evolution & SL-Diagnostic Mutation Sweep
    and return `{"job_id": ..., "status": "RUNNING"}` immediately (< 20ms).
    """
    jm = _get_job_manager()
    job_meta = jm.start_evolution_job(req.model_dump())
    return sanitize_for_json(job_meta)


@app.get("/api/backtest/jobs/{job_id}")
async def get_backtest_job_status(job_id: str):
    """Poll real-time progress and sanitized final results for an evolution sweep job."""
    job = _get_job_manager().get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found")
    return sanitize_for_json(job)


@app.post("/api/backtest/jobs/{job_id}/cancel")
async def cancel_backtest_job(job_id: str):
    """Cancel a running background evolution sweep cleanly."""
    job = _get_job_manager().cancel_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found")
    return sanitize_for_json(job)


@app.get("/api/strategies/evolution-runs")
async def list_evolution_runs(
    symbol: Optional[str] = Query(None),
    strategy_id: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
):
    """Return persisted StrategyEvolutionAgent lineage, mutations, and SL diagnostics."""
    runs = await asyncio.to_thread(
        get_evolution_runs_sync,
        symbol=symbol,
        strategy_id=strategy_id,
        limit=limit,
    )
    return sanitize_for_json({"runs": runs, "count": len(runs)})


@app.post("/api/data/sync-history")
async def data_sync_history(req: SyncHistoryRequest):
    """Fetch & deduplicate 90-day multi-asset historical candles into data/ Parquet vault."""
    res = await sync_multi_asset_history(
        days=req.days,
        symbols=req.symbols,
        resolutions=req.resolutions,
    )
    return _np_safe(res)


@app.get("/api/backtest/pruning-matrix/{symbol}")
async def pruning_matrix(
    symbol: str = "ETHUSD",
    resolution: str = Query("15m"),
    strategy: str = Query("trend_liquidity_sweep", description="Strategy ID or 'all'"),
    initial_capital: float = Query(10000.0, gt=0),
    risk_per_trade_pct: float = Query(1.0, gt=0, le=25.0),
    leverage: int = Query(10, ge=1, le=200),
    fixed_margin_usd: Optional[float] = Query(None, ge=0.0),
):
    """Run multi-variant strategy sweep and classify variants into KEEP / WATCH / DROP."""
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    norm_strategy = normalize_strategy_id(strategy) or strategy

    df_closed = await _sync_and_load_closed_candles(sym, res)
    window_meta = _dataset_window_metadata(df_closed)
    fixed_margin = fixed_margin_usd if (fixed_margin_usd and fixed_margin_usd > 0) else None

    from backtest.pruner import run_pruning_matrix
    matrix = await asyncio.to_thread(
        run_pruning_matrix,
        df_closed,
        initial_capital,
        risk_per_trade_pct,
        0.0008,  # slippage_pct
        norm_strategy,
        300,
        res,
        leverage,
        fixed_margin,
        sym,
    )
    return _np_safe({
        "symbol": sym,
        "resolution": res,
        "strategy": norm_strategy,
        **window_meta,
        **matrix,
    })


# ---------------------------------------------------------------------------
# Phase 4 Paper Trading, Risk Gatekeeper & Telegram Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/paper/status")
async def paper_status():
    """Return paper account equity, daily PnL, kill-switch, positions, trades, and Execution Funnel."""
    broker = _get_paper_broker()
    return _np_safe(broker.get_status())


@app.post("/api/paper/toggle")
async def paper_toggle(req: PaperToggleRequest):
    """Start/stop live forward paper engine or toggle individual strategy execution."""
    broker = _get_paper_broker()
    if req.running is not None:
        broker.running = req.running
    if req.sl_mode is not None:
        broker.sl_mode = req.sl_mode
    if req.strategy is not None:
        if req.strategy not in broker.enabled_strategies:
            raise HTTPException(status_code=400, detail=f"Unknown strategy '{req.strategy}'")
        broker.enabled_strategies[req.strategy] = (
            bool(req.enabled) if req.enabled is not None else not broker.enabled_strategies[req.strategy]
        )
    return _np_safe(broker.get_status())


@app.post("/api/paper/close/{position_id}")
async def paper_close_position(position_id: int):
    """Manually close an open paper position at latest mark price."""
    broker = _get_paper_broker()
    res = await broker.close_position(position_id, exit_reason="MANUAL_CLOSE")
    if res is None:
        raise HTTPException(status_code=404, detail=f"Open paper position {position_id} not found")
    return _np_safe({"closed": res, "status": broker.get_status()})


@app.patch("/api/paper/position/{position_id}")
async def paper_update_position_brackets(position_id: int, req: UpdatePositionBracketRequest):
    """Live update or clear Stop-Loss / Take-Profit on an active virtual position."""
    broker = _get_paper_broker()
    sl_arg = req.stop_loss if "stop_loss" in req.model_fields_set else _UNSET
    tp_arg = req.take_profit if "take_profit" in req.model_fields_set else _UNSET
    try:
        updated = await broker.update_position_brackets(
            position_id=position_id,
            stop_loss=sl_arg,
            take_profit=tp_arg,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Open paper position {position_id} not found")
    return sanitize_for_json({"position": updated, "status": broker.get_status()})


@app.post("/api/paper/order")
async def paper_manual_order(req: ManualOrderRequest):
    """Place a manual Delta Exchange India virtual futures order (Isolated/Cross, 1x..200x)."""
    broker = _get_paper_broker()
    sym = req.symbol.upper()
    ws_t = _state["latest_tickers"].get(sym)
    mark_px = float(ws_t.get("mark_price") or ws_t.get("close") or 0.0) if ws_t else 0.0
    if mark_px <= 0:
        try:
            t_rest = await fetch_ticker(sym)
            mark_px = float(t_rest.get("mark_price") or t_rest.get("close") or 0.0)
        except Exception:
            mark_px = 0.0

    try:
        order_res = await broker.place_manual_order(
            symbol=sym,
            side=req.side,
            lots=req.lots,
            leverage=req.leverage,
            margin_mode=req.margin_mode,
            order_type=req.order_type,
            limit_price=req.limit_price,
            stop_loss=req.stop_loss,
            take_profit=req.take_profit,
            current_mark_price=mark_px if mark_px > 0 else None,
            enforce_tradeguard=req.enforce_tradeguard,
            htf_bias=req.htf_bias,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return _np_safe({"order": order_res, "status": broker.get_status()})


@app.post("/api/paper/reset")
async def paper_reset(req: PaperResetRequest):
    """Reset virtual paper balance and clear virtual positions."""
    broker = _get_paper_broker()
    return _np_safe(broker.reset_virtual_balance(req.balance))


@app.post("/api/risk/kill-switch")
async def risk_kill_switch(req: KillSwitchRequest):
    """Engage or reset emergency Risk Kill-Switch and optionally close all open paper positions."""
    broker = _get_paper_broker()
    if req.engaged:
        broker.gatekeeper.engage_kill_switch(req.reason)
        if req.close_all:
            await broker.close_all_positions(reason="KILL_SWITCH_FLATTEN")
        await broker.notifier.send_alert(
            "RISK_KILL_SWITCH",
            "Operator Kill-Switch Engaged",
            {"reason": req.reason, "closed_all": req.close_all},
        )
    else:
        broker.gatekeeper.reset_kill_switch()
    return _np_safe(broker.get_status())


@app.post("/api/telegram/test")
@app.post("/api/notifications/test")
async def notifications_test():
    """Send a test Telegram alert (or return local fallback + .env setup instructions)."""
    result = await _get_telegram_notifier().send_test_alert()
    return _np_safe(result)


@app.post("/api/alerts/trigger")
async def alerts_trigger(req: AlertTriggerRequest):
    """Forward a triggered chart price alert to Telegram / local alert log."""
    res = await _get_telegram_notifier().send_trigger_alert(
        symbol=req.symbol,
        condition="CROSSING",
        trigger_price=req.price,
        target_price=req.price,
        description=req.message,
    )
    return _np_safe(res)


@app.get("/api/reports/daily-24h")
async def get_daily_24h_report_endpoint(lookback_hours: int = Query(24, ge=1, le=168)):
    """Preview the aggregated 24-hour performance, AI Lab, and data health report."""
    from backend.daily_report import collect_24h_report_data, format_daily_report_html
    report = await asyncio.to_thread(collect_24h_report_data, lookback_hours=lookback_hours)
    return sanitize_for_json({
        "report": report,
        "html": format_daily_report_html(report),
    })


@app.post("/api/reports/daily-24h/send")
async def send_daily_24h_report_endpoint(lookback_hours: int = Query(24, ge=1, le=168)):
    """Generate the 24-hour summary report and dispatch it to Telegram immediately."""
    from backend.daily_report import generate_and_send_daily_report
    res = await generate_and_send_daily_report(
        notifier=_get_telegram_notifier(),
        trigger_mode="manual",
        lookback_hours=lookback_hours,
    )
    return sanitize_for_json(res)


@app.get("/api/alerts")
async def list_chart_alerts_endpoint(
    symbol: Optional[str] = Query(None),
    active_only: bool = Query(False),
):
    """List SQLite-persisted price and indicator alerts."""
    items = _get_alert_engine().list_alerts(symbol=symbol, active_only=active_only)
    return sanitize_for_json({
        "alerts": items,
        "conditions": list(ALERT_CONDITIONS),
        "active_count": sum(1 for a in items if a["active"] and not a["triggered"]),
        "triggered_count": sum(1 for a in items if a["triggered"]),
    })


@app.post("/api/alerts")
async def create_chart_alert_endpoint(req: CreateChartAlertRequest):
    """Persist a new price crossing or indicator condition alert in SQLite."""
    try:
        alert = _get_alert_engine().create_alert(
            symbol=req.symbol,
            resolution=req.resolution,
            condition=req.condition,
            target_price=req.target_price,
            current_price=req.current_price,
            message=req.message,
            color=req.color,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return sanitize_for_json({"alert": alert})


@app.post("/api/alerts/{alert_id}/rearm")
async def rearm_chart_alert_endpoint(alert_id: int, req: Optional[RearmAlertRequest] = None):
    """Reset a triggered alert back into active watching state."""
    curr = req.current_price if req is not None else None
    updated = _get_alert_engine().rearm_alert(alert_id, current_price=curr)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Alert {alert_id} not found")
    return sanitize_for_json({"alert": updated})


@app.delete("/api/alerts/{alert_id}")
async def delete_chart_alert_endpoint(alert_id: int):
    """Delete a persistent chart alert from SQLite."""
    deleted = _get_alert_engine().delete_alert(alert_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Alert {alert_id} not found")
    return sanitize_for_json({"deleted": True, "id": alert_id})


# ---------------------------------------------------------------------------
# Real-time WebSocket Stream Endpoint
# ---------------------------------------------------------------------------

def _eval_ws_alerts_sync(
    sym: str,
    res: str,
    live_tick_px: float,
    now_i: int,
    confluence_snapshot: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Run SQLite alert list + tick evaluation off the asyncio event loop."""
    eng = _get_alert_engine()
    active_sym_alerts = eng.list_alerts(symbol=sym, active_only=True)
    if not active_sym_alerts:
        return []
    rp_sw_flag = False
    conf_pct: Optional[float] = None
    if confluence_snapshot and any(a["condition"] in ("RP_SWEEP", "CONFLUENCE_75") for a in active_sym_alerts):
        conf_pct = max(
            float(confluence_snapshot.get("bullish_prob") or 0.0),
            float(confluence_snapshot.get("bearish_prob") or 0.0),
        )
        for v in (confluence_snapshot.get("votes") or []):
            if "RP" in str(v.get("module", "")).upper() and str(v.get("signal", "NEUTRAL")) != "NEUTRAL":
                rp_sw_flag = True
                break
    return eng.evaluate_live_tick(
        symbol=sym,
        live_price=live_tick_px,
        resolution=res,
        rp_sweep_active=rp_sw_flag,
        confluence_pct=conf_pct,
        now_ts=now_i,
    )


@app.websocket("/ws/live/{symbol}/{resolution}")
async def ws_live_stream(websocket: WebSocket, symbol: str, resolution: str):
    """
    Event-driven real-time WS relay pushing exchange trade/ticker/candle ticks
    with bidirectional ping/pong heartbeats and non-blocking off-loop SQLite/Parquet ops.
    """
    await websocket.accept()
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    res_secs = RESOLUTION_SECONDS.get(res, 900)

    collector = await _ensure_ws_collector()
    _spawn_bg(collector.ensure_subscription(sym, res))

    # Seed latest known bar & ticker immediately off the event loop
    seed_candle: Optional[Dict[str, Any]] = None
    df_seed = _filter_future_df(await asyncio.to_thread(load_candles, sym, res, tail=2), res)
    if not df_seed.empty:
        row = df_seed.iloc[-1]
        seed_candle = {
            "time": int(df_seed.index[-1]),
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": float(row.get("volume", 0)),
        }

    rest_fallback: Dict[str, Any] = await _get_cached_ticker(sym, df_seed)
    _schedule_background_refresh(sym, res, sync_candles=False, sync_ticker=True)

    sub_q: asyncio.Queue = asyncio.Queue(maxsize=16)
    subs = _live_ws_subscribers.setdefault(sym, set())
    subs.add(sub_q)

    send_lock = asyncio.Lock()
    client_closed_evt = asyncio.Event()

    async def _send_json_safe(data: Dict[str, Any]) -> None:
        async with send_lock:
            await websocket.send_json(data)

    async def _rx_client_frames() -> None:
        try:
            while not client_closed_evt.is_set():
                raw = await websocket.receive_text()
                try:
                    c_msg = json.loads(raw)
                except Exception:
                    continue
                if isinstance(c_msg, dict) and c_msg.get("type") == "ping":
                    pong_now_ms = int(time.time() * 1000)
                    up_ok = bool(collector.is_connected) or bool(_state.get("ws_connected"))
                    bridge_ok = bool(_state.get("rest_bridge_active"))
                    await _send_json_safe({
                        "type": "pong",
                        "ts": c_msg.get("ts"),
                        "server_ts_ms": pong_now_ms,
                        "ws_connected": up_ok,
                        "upstream_ws_connected": up_ok,
                        "rest_bridge_active": bridge_ok,
                        "last_tick_ts_ms": int(_state.get("last_tick_ts_ms") or pong_now_ms),
                        "disconnect_reason": _state.get("ws_disconnect_reason"),
                    })
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            client_closed_evt.set()

    rx_task = asyncio.create_task(_rx_client_frames())

    last_rest_poll = time.time()
    last_alert_eval = 0.0
    last_alert_px = 0.0
    last_seen_trade_id = ""
    first_frame = True

    try:
        while not client_closed_evt.is_set():
            latest_ev: Optional[Dict[str, Any]] = None
            if not first_frame:
                try:
                    latest_ev = await asyncio.wait_for(sub_q.get(), timeout=0.5)
                    while not sub_q.empty():
                        try:
                            latest_ev = sub_q.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                except asyncio.TimeoutError:
                    latest_ev = None
            if client_closed_evt.is_set():
                break
            first_frame = False

            now_f = time.time()
            now_i = int(now_f)
            now_ms = int(now_f * 1000)

            # Schedule background ticker refresh if WS ticker hasn't arrived yet
            ws_ticker = _state["latest_tickers"].get(sym)
            if ws_ticker is None and (now_f - last_rest_poll) >= 2.0:
                last_rest_poll = now_f
                _schedule_background_refresh(sym, res, sync_candles=False, sync_ticker=True)
                if _state["latest_tickers"].get(sym):
                    rest_fallback = dict(_state["latest_tickers"][sym])

            ticker_out = dict(ws_ticker or rest_fallback)
            ticker_out.pop("raw", None)

            raw_ws_candle = _state["latest_candles"].get((sym, res))
            ev_type = str((latest_ev or {}).get("event") or "heartbeat")
            ev_px = float((latest_ev or {}).get("tick_price") or 0.0)
            ev_size = float((latest_ev or {}).get("tick_size") or 0.0)
            ev_trade_id = str((latest_ev or {}).get("trade_id") or "").strip()
            is_new_trade_id = bool(ev_trade_id) and ev_trade_id != last_seen_trade_id
            if ev_trade_id:
                last_seen_trade_id = ev_trade_id

            # Clamp clock offset within ±5000ms so bogus timestamps cannot jump ahead into the next candle
            raw_ex_ms = int(
                (latest_ev or {}).get("exchange_ts_ms")
                or (raw_ws_candle or {}).get("exchange_ts_ms")
                or (ticker_out or {}).get("exchange_ts_ms")
                or now_ms
            )
            synced_now_sec = _update_server_clock(raw_ex_ms)
            current_active_bucket_sec = (synced_now_sec // res_secs) * res_secs
            seconds_remaining = max(0, (current_active_bucket_sec + res_secs) - synced_now_sec)
            clamped_offset = clamp_clock_offset_ms(_state.get("clock_offset_ms") or 0)
            ex_ts_ms = (
                raw_ex_ms
                if abs(raw_ex_ms - now_ms) <= 5000
                else now_ms + clamped_offset
            )

            ex_sec = raw_ex_ms // 1000
            bar_start = (ex_sec // res_secs) * res_secs
            is_future_event = bar_start > current_active_bucket_sec

            ws_candle = (
                raw_ws_candle
                if (raw_ws_candle and 0 < int(raw_ws_candle.get("time") or 0) <= current_active_bucket_sec)
                else None
            )

            cur_seed_time = int((seed_candle or {}).get("time") or 0)
            prev_close = float((seed_candle or {}).get("close") or 0.0)
            live_tick_px = ev_px if ev_px > 0 else float(
                (ticker_out or {}).get("close") or (ticker_out or {}).get("mark_price") or 0.0
            )

            if ws_candle and int(ws_candle.get("time") or 0) >= cur_seed_time:
                ws_vol = float(ws_candle.get("volume") or 0.0)
                if int(ws_candle["time"]) == cur_seed_time or ws_vol > 0:
                    active_candle = dict(ws_candle)
                    if (
                        not is_future_event
                        and int(active_candle["time"]) == bar_start
                        and live_tick_px > 0
                        and ev_type in ("trade", "rest_ticker")
                        and (ev_size > 0 or is_new_trade_id or ev_px != float(active_candle.get("close") or 0.0))
                    ):
                        active_candle["close"] = live_tick_px
                        active_candle["high"] = max(float(active_candle["high"]), live_tick_px)
                        active_candle["low"] = min(float(active_candle["low"]), live_tick_px)
                    seed_candle = dict(active_candle)
                else:
                    active_candle = seed_candle
            elif not is_future_event and seed_candle and cur_seed_time == bar_start:
                active_candle = dict(seed_candle)
                has_intra_move = (
                    (ev_type in ("trade", "rest_ticker") and (ev_size > 0 or is_new_trade_id or (ev_px > 0 and ev_px != prev_close)))
                    or ev_size > 0
                )
                if has_intra_move and live_tick_px > 0:
                    active_candle["close"] = live_tick_px
                    active_candle["high"] = max(float(active_candle["high"]), live_tick_px)
                    active_candle["low"] = min(float(active_candle["low"]), live_tick_px)
                    if ev_size > 0:
                        active_candle["volume"] = float(active_candle.get("volume") or 0.0) + ev_size
                    seed_candle = dict(active_candle)
            else:
                # Only open a new bucket when synced clock entered the bucket AND an executed trade arrived
                has_real_activity = (
                    (ev_type == "trade" and ev_px > 0 and (ev_size > 0 or is_new_trade_id))
                    or (ev_type == "candle" and ev_px > 0 and ev_size > 0)
                )
                if (
                    latest_ev is not None
                    and not is_future_event
                    and synced_now_sec >= bar_start
                    and has_real_activity
                    and live_tick_px > 0
                    and bar_start > cur_seed_time
                ):
                    active_candle = {
                        "time": bar_start,
                        "open": live_tick_px,
                        "high": live_tick_px,
                        "low": live_tick_px,
                        "close": live_tick_px,
                        "volume": max(0.0, ev_size),
                    }
                    seed_candle = dict(active_candle)
                else:
                    active_candle = seed_candle

            # Offload SQLite alert evaluation off the event loop (every >= 500ms or price move)
            triggered_alerts: List[Dict[str, Any]] = []
            if live_tick_px > 0 and ((now_f - last_alert_eval) >= 0.5 or live_tick_px != last_alert_px):
                last_alert_eval = now_f
                last_alert_px = live_tick_px
                try:
                    conf_snap: Optional[Dict[str, Any]] = None
                    for c_key, c_val in list(_confluence_cache.items()):
                        if isinstance(c_val, dict) and isinstance(c_key, tuple) and c_key[0] == sym:
                            conf_snap = c_val
                            break
                    triggered_alerts = await asyncio.to_thread(
                        _eval_ws_alerts_sync,
                        sym,
                        res,
                        live_tick_px,
                        now_i,
                        conf_snap,
                    )
                    for al in triggered_alerts:
                        _spawn_bg(
                            _get_telegram_notifier().send_trigger_alert(
                                symbol=al["symbol"],
                                condition=al.get("condition") or "CROSSING",
                                resolution=al.get("resolution") or res,
                                trigger_price=live_tick_px,
                                target_price=al.get("target_price"),
                                description=al.get("trigger_detail") or al.get("message") or "",
                                triggered_at=al.get("triggered_at") or now_i,
                            )
                        )
                except Exception as al_exc:
                    logger.debug("WS alert eval skipped: %s", al_exc)

            up_ws_ok = bool(collector.is_connected) or bool(_state.get("ws_connected"))
            payload = _np_safe({
                "type": "tick",
                "event_type": ev_type,
                "symbol": sym,
                "resolution": res,
                "ws_connected": up_ws_ok,
                "upstream_ws_connected": up_ws_ok,
                "rest_bridge_active": bool(_state.get("rest_bridge_active")),
                "disconnect_reason": _state.get("ws_disconnect_reason"),
                "last_tick_ts_ms": int(_state.get("last_tick_ts_ms") or now_ms),
                "candle": active_candle,
                "ticker": ticker_out,
                "tick_price": live_tick_px,
                "tick_size": ev_size,
                "trade_id": ev_trade_id,
                "tick_time_ms": ex_ts_ms,
                "exchange_ts_ms": ex_ts_ms,
                "clock_offset_ms": clamped_offset,
                "server_ts_ms": now_ms,
                "seconds_remaining": seconds_remaining,
                "triggered_alerts": triggered_alerts,
                "server_ts": now_i,
            })
            await _send_json_safe(payload)

    except WebSocketDisconnect:
        logger.info("Client WS disconnected: %s @ %s", sym, res)
    except Exception as exc:
        logger.debug("Client WS stream ended (%s @ %s): %s", sym, res, exc)
    finally:
        client_closed_evt.set()
        if not rx_task.done():
            rx_task.cancel()
            try:
                await rx_task
            except asyncio.CancelledError:
                pass
        subs_set = _live_ws_subscribers.get(sym)
        if subs_set is not None:
            subs_set.discard(sub_q)
            if not subs_set:
                _live_ws_subscribers.pop(sym, None)


# ---------------------------------------------------------------------------
# Phase 9: Parameterized Indicator Suite & Candlestick Patterns
# ---------------------------------------------------------------------------

@app.post("/api/indicators/compute")
async def compute_indicators_endpoint(req: IndicatorComputeRequest):
    """Compute vectorized TradingView-style overlays and sub-pane oscillators."""
    sym = req.symbol.upper()
    res = normalize_resolution(req.resolution)
    df = load_candles(sym, res)
    if df.empty:
        df = await _sync_and_load_closed_candles(sym, res)
    if req.end_ts is not None and int(req.end_ts) > 0:
        df = _slice_df_to_end_ts(df, int(req.end_ts))
    df_slice = df.iloc[-max(30, min(5000, int(req.count))):].copy()
    if hasattr(df_slice, "attrs"):
        df_slice.attrs["symbol"] = sym
    specs = (
        [{"id": s.id, "params": s.params} for s in req.indicators]
        if req.indicators is not None
        else list(DEFAULT_INDICATOR_IDS)
    )
    try:
        payload = await asyncio.to_thread(compute_indicators_payload, df_slice, specs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return sanitize_for_json({
        "symbol": sym,
        "resolution": res,
        **payload,
    })


@app.get("/api/indicators/{symbol}")
async def get_indicators_endpoint(
    symbol: str = "ETHUSD",
    resolution: str = Query("15m"),
    count: int = Query(500, ge=30, le=5000),
    ids: Optional[str] = Query(None, description="Comma-separated indicator IDs"),
    end_ts: Optional[int] = Query(None, description="Optional Bar Replay cutoff timestamp (Unix seconds)"),
):
    """Convenience GET endpoint returning vectorized indicators for the chart."""
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    df = load_candles(sym, res)
    if df.empty:
        df = await _sync_and_load_closed_candles(sym, res)
    if end_ts is not None and end_ts > 0:
        df = _slice_df_to_end_ts(df, end_ts)
    df_slice = df.iloc[-count:].copy()
    if hasattr(df_slice, "attrs"):
        df_slice.attrs["symbol"] = sym
    spec_list = (
        [tok.strip() for tok in ids.split(",") if tok.strip()]
        if ids
        else list(DEFAULT_INDICATOR_IDS)
    )
    try:
        payload = await asyncio.to_thread(compute_indicators_payload, df_slice, spec_list)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return sanitize_for_json({
        "symbol": sym,
        "resolution": res,
        **payload,
    })


_confluence_cache: Dict[tuple, Dict[str, Any]] = {}


def _get_cached_confluence(
    sym: str,
    res: str,
    df_slice: pd.DataFrame,
    strategy: str = "rp-strategy",
    currencies: Sequence[str] = ("USD",),
    replay_mode: bool = False,
) -> Dict[str, Any]:
    if df_slice.empty:
        return evaluate_confluence(sym, df_slice, resolution=res, strategy=strategy, currencies=currencies)
    ccy_key = tuple(sorted(str(c).upper() for c in currencies))
    # Include bucketed minute timestamp (60s) so news countdown stays fresh
    news_min_bucket = int(time.time() // 60)
    ck = (sym, res, strategy, len(df_slice), int(df_slice.index[-1]), ccy_key, news_min_bucket, bool(replay_mode))
    cached = _confluence_cache.get(ck)
    if cached is not None:
        return cached
    if replay_mode:
        df_eval = df_slice
    else:
        df_closed, _ = drop_unclosed_last_candle(df_slice, resolution=res)
        df_eval = df_closed if len(df_closed) >= 30 else df_slice
    df_feat = _compute_mtf_features(sym, df_eval, resolution=res)
    live_ticker = None if replay_mode else (_state.get("latest_tickers", {}).get(sym) or None)
    res_payload = evaluate_confluence(
        sym,
        df_eval,
        df_feat=df_feat,
        resolution=res,
        strategy=strategy,
        currencies=ccy_key,
        ticker=live_ticker,
    )
    if len(_confluence_cache) > 32:
        _confluence_cache.clear()
    _confluence_cache[ck] = res_payload
    return res_payload


@app.get("/api/patterns/{symbol}")
async def get_candlestick_patterns_endpoint(
    symbol: str = "ETHUSD",
    resolution: str = Query("15m"),
    count: int = Query(500, ge=30, le=5000),
    high_confluence: bool = Query(True, description="Filter by BB/VWAP/Pivot/EMA200 + RelVol >= 1.2x"),
    confluence_zone_only: bool = Query(True, description="Retain only patterns at >=3 signal Confluence Zones or active FVG/S-D/RP zones"),
    patterns: Optional[str] = Query(None, description="Comma-separated pattern IDs"),
    min_rel_volume: float = Query(1.20, ge=0.5, le=5.0),
    end_ts: Optional[int] = Query(None, description="Optional Bar Replay cutoff timestamp (Unix seconds)"),
):
    """Detect ATR(14)-normalized candlestick patterns with causal 5-bar historical win rates."""
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    df = load_candles(sym, res)
    if df.empty:
        df = await _sync_and_load_closed_candles(sym, res)
    is_replay = end_ts is not None and end_ts > 0
    if is_replay:
        df = _slice_df_to_end_ts(df, end_ts)
    df_slice = df.iloc[-count:]
    pat_list = [tok.strip() for tok in patterns.split(",") if tok.strip()] if patterns else None

    def _detect():
        extra_bounds: List[tuple[float, float]] = []
        if confluence_zone_only and not df_slice.empty:
            conf = _get_cached_confluence(sym, res, df_slice, replay_mode=is_replay)
            for z in conf.get("high_probability_zones") or []:
                extra_bounds.append((float(z["low"]), float(z["high"])))
        return detect_candlestick_patterns(
            df_slice,
            high_confluence=bool(high_confluence),
            enabled_patterns=pat_list,
            min_rel_volume=float(min_rel_volume),
            confluence_zone_only=bool(confluence_zone_only),
            extra_zone_bounds=extra_bounds,
        )

    payload = await asyncio.to_thread(_detect)
    return sanitize_for_json({
        "symbol": sym,
        "resolution": res,
        **payload,
    })


@app.get("/api/news/red-folder")
async def get_red_folder_news_endpoint(
    currencies: str = Query("USD", description="Comma-separated currencies, e.g. USD or USD,EUR,GBP,JPY"),
    include_major: bool = Query(False, description="Include EUR, GBP, JPY alongside USD"),
):
    """Forex Factory weekly High-Impact ('Red Folder') economic calendar in IST (UTC+5:30)."""
    ccy_list = [c.strip().upper() for c in currencies.split(",") if c.strip()]
    if include_major:
        for maj in ("USD", "EUR", "GBP", "JPY"):
            if maj not in ccy_list:
                ccy_list.append(maj)
    payload = await asyncio.to_thread(get_red_folder_calendar, currencies=ccy_list or ["USD"])
    return sanitize_for_json(payload)


@app.get("/api/confluence/{symbol}")
async def get_confluence_radar_endpoint(
    symbol: str = "ETHUSD",
    resolution: str = Query("15m"),
    strategy: str = Query("rp-strategy"),
    count: int = Query(500, ge=30, le=5000),
    currencies: str = Query("USD"),
    include_major: bool = Query(False),
    end_ts: Optional[int] = Query(None, description="Optional Bar Replay cutoff timestamp (Unix seconds)"),
):
    """Unified Multi-Signal Confluence Votes, Directional Probability & Clustered S/R Zones."""
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    df = load_candles(sym, res)
    if df.empty:
        df = await _sync_and_load_closed_candles(sym, res)
    is_replay = end_ts is not None and end_ts > 0
    if is_replay:
        df = _slice_df_to_end_ts(df, end_ts)
    df_slice = df.iloc[-count:]
    ccy_list = [c.strip().upper() for c in currencies.split(",") if c.strip()]
    if include_major:
        for maj in ("USD", "EUR", "GBP", "JPY"):
            if maj not in ccy_list:
                ccy_list.append(maj)
    payload = await asyncio.to_thread(
        _get_cached_confluence,
        sym,
        res,
        df_slice,
        strategy=strategy,
        currencies=ccy_list or ["USD"],
        replay_mode=is_replay,
    )
    return sanitize_for_json(payload)


def _run_research_lab_sync(
    symbol: str,
    resolution: str,
    df_eval: pd.DataFrame,
    *,
    record_live_trades: bool = True,
) -> Dict[str, Any]:
    from backend.research_lab import (
        compute_combined_confluence_radar,
        evaluate_indicator_experiments,
        evaluate_strategy_aggregator,
    )
    sym = str(symbol).upper()
    res = normalize_resolution(resolution)
    sub = df_eval.iloc[-420:] if len(df_eval) > 420 else df_eval
    df_feat = _compute_mtf_features(sym, sub, resolution=res) if len(sub) >= 30 else sub
    ind_res = evaluate_indicator_experiments(
        sub,
        symbol=sym,
        resolution=res,
        record_live_trades=record_live_trades,
    )
    strat_res = evaluate_strategy_aggregator(
        sub,
        symbol=sym,
        resolution=res,
        df_feat=df_feat,
        record_live_trades=record_live_trades,
    )
    radar_res = compute_combined_confluence_radar(
        indicator_payload=ind_res,
        strategy_payload=strat_res,
    )
    return {
        "symbol": sym,
        "resolution": res,
        "bar_ts": strat_res.get("bar_ts") or ind_res.get("bar_ts") or 0,
        "indicators": ind_res,
        "strategies": strat_res,
        "radar": radar_res,
    }


@app.get("/api/research-lab/overview/{symbol}")
async def get_research_lab_overview_endpoint(
    symbol: str = "ETHUSD",
    resolution: str = Query("15m"),
    count: int = Query(420, ge=35, le=1000),
    end_ts: Optional[int] = Query(None, description="Optional Bar Replay cutoff timestamp (Unix seconds)"),
):
    """Unified Indicator Experiment Rankings, Unified Strategy Rankings & 3-Mode Confluence Radar."""
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    df = load_candles(sym, res)
    if df.empty:
        df = await _sync_and_load_closed_candles(sym, res)
    is_replay = end_ts is not None and end_ts > 0
    if is_replay:
        df = _slice_df_to_end_ts(df, end_ts)
    else:
        df, _ = drop_unclosed_last_candle(df, resolution=res)
    df_slice = df.iloc[-count:]
    payload = await asyncio.to_thread(
        _run_research_lab_sync,
        sym,
        res,
        df_slice,
        record_live_trades=not is_replay,
    )
    return sanitize_for_json(payload)


@app.get("/api/research-lab/indicators/{symbol}")
async def get_research_lab_indicators_endpoint(
    symbol: str = "ETHUSD",
    resolution: str = Query("15m"),
    count: int = Query(420, ge=35, le=1000),
):
    """Calibrate indicator parameters, update live paper trades, and return Indicator Rank List."""
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    df = load_candles(sym, res)
    if df.empty:
        df = await _sync_and_load_closed_candles(sym, res)
    from backend.research_lab import evaluate_indicator_experiments
    df, _ = drop_unclosed_last_candle(df, resolution=res)
    payload = await asyncio.to_thread(
        evaluate_indicator_experiments,
        df.iloc[-count:],
        symbol=sym,
        resolution=res,
        record_live_trades=True,
    )
    return sanitize_for_json(payload)


@app.get("/api/research-lab/strategies/{symbol}")
async def get_research_lab_strategies_endpoint(
    symbol: str = "ETHUSD",
    resolution: str = Query("15m"),
    count: int = Query(420, ge=35, le=1000),
):
    """Evaluate all 11 unified strategies on closed candles and return Strategy Rank List."""
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    df = load_candles(sym, res)
    if df.empty:
        df = await _sync_and_load_closed_candles(sym, res)
    from backend.research_lab import evaluate_strategy_aggregator
    df, _ = drop_unclosed_last_candle(df, resolution=res)
    sub = df.iloc[-count:]
    df_feat = await asyncio.to_thread(_compute_mtf_features, sym, sub, res) if len(sub) >= 30 else sub
    payload = await asyncio.to_thread(
        evaluate_strategy_aggregator,
        sub,
        symbol=sym,
        resolution=res,
        df_feat=df_feat,
        record_live_trades=True,
    )
    return sanitize_for_json(payload)


@app.get("/api/research-lab/trades/{symbol}")
async def get_research_lab_trades_endpoint(
    symbol: str = "ETHUSD",
    resolution: Optional[str] = Query(None),
    kind: str = Query("all"),
    limit: int = Query(50, ge=1, le=200),
):
    """Return SQLite live paper experiment trades for indicators and/or strategies."""
    from backend.research_lab import get_live_indicator_paper_trades, get_live_strategy_paper_trades
    sym = symbol.upper()
    res = normalize_resolution(resolution) if resolution else None
    k = kind.strip().lower()
    ind_trades = (
        await asyncio.to_thread(get_live_indicator_paper_trades, sym, resolution=res, limit=limit)
        if k in ("all", "indicators")
        else []
    )
    strat_trades = (
        await asyncio.to_thread(get_live_strategy_paper_trades, sym, resolution=res, limit=limit)
        if k in ("all", "strategies")
        else []
    )
    return sanitize_for_json({
        "symbol": sym,
        "resolution": res,
        "indicator_trades": ind_trades,
        "strategy_trades": strat_trades,
    })


@app.get("/api/workspace/state")
async def get_workspace_state_endpoint(workspace_id: str = Query("default")):
    """Return persisted chart & panel workspace layout from SQLite."""
    payload = await asyncio.to_thread(get_workspace_state_sync, workspace_id)
    return sanitize_for_json(payload)


@app.put("/api/workspace/state")
@app.post("/api/workspace/state")
async def save_workspace_state_endpoint(req: WorkspaceStateRequest):
    """Persist chart symbol, indicator visibility/params, and HUD panel states to SQLite."""
    clean_state = sanitize_for_json(req.state)
    payload = await asyncio.to_thread(
        save_workspace_state_sync,
        clean_state,
        req.workspace_id,
        req.updated_at,
    )
    return sanitize_for_json(payload)


@app.get("/api/ai-lab/agents")
async def get_ai_lab_agents_endpoint(symbol: str = Query("ETHUSD")):
    """List all 9 Adaptive AI Strategy Agents and their active SQLite upgraded versions (`v1/v2/v3`)."""
    from backend.ai_strategy_agents import list_ai_agents
    agents = await asyncio.to_thread(list_ai_agents, symbol)
    return sanitize_for_json({"symbol": symbol.upper(), "agents": agents})


_diagnostics_jobs_lock = threading.Lock() if "threading" in dir() else None
_diagnostics_jobs: Dict[str, Dict[str, Any]] = {}


def _get_diag_lock():
    global _diagnostics_jobs_lock
    if _diagnostics_jobs_lock is None:
        import threading as _th
        _diagnostics_jobs_lock = _th.Lock()
    return _diagnostics_jobs_lock


@app.post("/api/strategy-lab/diagnostics/start")
@app.post("/api/ai-lab/diagnostics/start")
async def start_strategy_lab_diagnostics(req: AILabRunRequest):
    """
    Launch non-blocking background AI Strategy Lab diagnostics and return
    `{"job_id", "status": "running", "total_agents"}` immediately (<50ms).
    """
    import uuid
    from backend.ai_strategy_agents import (
        AI_AGENT_SPECS,
        _AGENT_SPEC_MAP,
        normalize_agent_symbol,
        run_ai_lab_suite,
    )

    norm_strategy = normalize_strategy_id(req.strategy_id or "all") or "all"
    targets = [s["strategy_id"] for s in AI_AGENT_SPECS] if norm_strategy == "all" else [norm_strategy]
    for sid in targets:
        if sid not in _AGENT_SPEC_MAP:
            raise HTTPException(status_code=400, detail=f"Unknown AI Strategy Agent: '{sid}'")

    sym = normalize_agent_symbol(req.symbol)
    res = normalize_resolution(req.resolution)
    days = int(req.lookback_days)
    first_agent_name = _AGENT_SPEC_MAP[targets[0]]["name"]
    job_id = uuid.uuid4().hex[:12]

    job_state: Dict[str, Any] = {
        "job_id": job_id,
        "status": "running",
        "symbol": sym,
        "resolution": res,
        "lookback_days": days,
        "strategy_id": norm_strategy,
        "completed_agents": 0,
        "total_agents": len(targets),
        "current_agent_name": first_agent_name,
        "percent": 0.0,
        "partial_reports": [],
        "reports": [],
        "result": None,
        "cached": False,
        "error": None,
        "created_at": time.time(),
    }

    lock = _get_diag_lock()
    with lock:
        if len(_diagnostics_jobs) >= 40:
            stale_ids = sorted(_diagnostics_jobs.keys(), key=lambda k: _diagnostics_jobs[k].get("created_at", 0))[:20]
            for sid_k in stale_ids:
                _diagnostics_jobs.pop(sid_k, None)
        _diagnostics_jobs[job_id] = job_state

    def _on_progress(done_cnt: int, total_cnt: int, cur_name: str, new_rep: Optional[Dict[str, Any]]) -> None:
        with lock:
            j = _diagnostics_jobs.get(job_id)
            if not j:
                return
            j["completed_agents"] = int(done_cnt)
            j["total_agents"] = int(max(1, total_cnt))
            j["current_agent_name"] = str(cur_name)
            j["percent"] = round((float(done_cnt) / float(max(1, total_cnt))) * 100.0, 1)
            if isinstance(new_rep, dict):
                partial = list(j["partial_reports"])
                partial.append(new_rep)
                partial.sort(key=lambda r: (r["metrics"]["profit_factor"], r["metrics"]["net_pnl_usd"]), reverse=True)
                j["partial_reports"] = partial
                j["reports"] = list(partial)

    async def _run_job() -> None:
        try:
            # Optional bounded recent candle top-up only if local Parquet is missing/stale (>15m); never block >1.5s
            try:
                existing_df = load_candles(sym, res)
                step_sec = RESOLUTION_SECONDS.get(res, 900)
                now_i = int(time.time())
                is_stale = existing_df.empty or (now_i - int(existing_df.index[-1])) > (step_sec * 2)
                if is_stale:
                    await asyncio.wait_for(
                        sync_latest_candles(sym, res, min_bars=250),
                        timeout=1.5,
                    )
            except Exception:
                pass

            payload = await asyncio.to_thread(
                run_ai_lab_suite,
                strategy_id=norm_strategy,
                symbol=sym,
                resolution=res,
                lookback_days=days,
                force_refresh=bool(req.force_refresh),
                progress_callback=_on_progress,
            )
            with lock:
                j = _diagnostics_jobs.get(job_id)
                if j is not None:
                    final_reps = list(payload.get("reports", []))
                    j["status"] = "completed"
                    j["completed_agents"] = len(targets)
                    j["total_agents"] = len(targets)
                    j["current_agent_name"] = "Completed"
                    j["percent"] = 100.0
                    j["partial_reports"] = final_reps
                    j["reports"] = final_reps
                    j["result"] = payload
                    j["cached"] = bool(payload.get("cached", False))
        except Exception as exc:
            with lock:
                j = _diagnostics_jobs.get(job_id)
                if j is not None:
                    j["status"] = "failed"
                    j["error"] = str(exc)

    asyncio.create_task(_run_job())
    return sanitize_for_json({
        "job_id": job_id,
        "status": "running",
        "total_agents": len(targets),
        "strategy_id": norm_strategy,
        "symbol": sym,
        "resolution": res,
        "lookback_days": days,
    })


@app.get("/api/strategy-lab/diagnostics/status/{job_id}")
@app.get("/api/ai-lab/diagnostics/status/{job_id}")
async def get_strategy_lab_diagnostics_status(job_id: str):
    """Poll live progress, partial agent cards, and final report for an AI Strategy Lab job."""
    lock = _get_diag_lock()
    with lock:
        job = _diagnostics_jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Diagnostics job '{job_id}' not found")
        snap = {
            "job_id": job["job_id"],
            "status": job["status"],
            "symbol": job["symbol"],
            "resolution": job["resolution"],
            "lookback_days": job["lookback_days"],
            "strategy_id": job["strategy_id"],
            "completed_agents": job["completed_agents"],
            "total_agents": job["total_agents"],
            "current_agent_name": job["current_agent_name"],
            "percent": job["percent"],
            "partial_reports": list(job["partial_reports"]),
            "reports": list(job["reports"]),
            "result": job["result"],
            "cached": job["cached"],
            "error": job["error"],
        }
    return sanitize_for_json(snap)


@app.post("/api/ai-lab/run")
async def run_ai_lab_diagnostic_endpoint(req: AILabRunRequest):
    """Run single or all AI Strategy Agents with 5-regime segmentation and TP/SL autopsy."""
    from backend.ai_strategy_agents import run_ai_lab_suite
    norm_strategy = normalize_strategy_id(req.strategy_id) or req.strategy_id
    try:
        payload = await asyncio.to_thread(
            run_ai_lab_suite,
            strategy_id=norm_strategy,
            symbol=req.symbol,
            resolution=req.resolution,
            lookback_days=req.lookback_days,
            force_refresh=bool(req.force_refresh),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return _np_safe(payload)


@app.post("/api/ai-lab/apply-upgrade")
async def apply_ai_lab_upgrade_endpoint(req: AILabApplyUpgradeRequest):
    """One-Click Strategy Upgrade (`v1 -> v2 -> v3`) with OOS validation proof and cache invalidation."""
    from backend.ai_strategy_agents import apply_agent_upgrade
    norm_strategy = normalize_strategy_id(req.strategy_id) or req.strategy_id
    try:
        payload = await asyncio.to_thread(
            apply_agent_upgrade,
            strategy_id=norm_strategy,
            symbol=req.symbol,
            resolution=req.resolution,
            lookback_days=req.lookback_days,
            override_params=req.override_params,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _signal_cache.clear()
    _confluence_cache.clear()
    return _np_safe(payload)


# ---------------------------------------------------------------------------
# Phase 13 Endpoints: Lookahead Audit, TimesFM Cone, TradeGuard, Journal, Harness² & Tournament
# ---------------------------------------------------------------------------

@app.get("/api/audit/lookahead/{symbol}")
async def lookahead_audit_endpoint(
    symbol: str = "ETHUSD",
    resolution: str = Query("15m"),
    bars: int = Query(360, ge=150, le=1500),
):
    """Automated Lookahead Bias Audit verifying truncated [0..t] vs full [0..N] outputs."""
    from backend.lookahead_audit import run_lookahead_audit
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    df = load_candles(sym, res)
    if df.empty or len(df) < 150:
        df = await _sync_and_load_closed_candles(sym, res)
    df_closed, _ = drop_unclosed_last_candle(df, resolution=res)
    df_eval = df_closed.iloc[-bars:].copy()
    if hasattr(df_eval, "attrs"):
        df_eval.attrs["resolution"] = res
    payload = await asyncio.to_thread(run_lookahead_audit, df_eval)
    return sanitize_for_json({"symbol": sym, "resolution": res, **payload})


@app.get("/api/forecast/cone/{symbol}")
async def forecast_cone_endpoint(
    symbol: str = "ETHUSD",
    resolution: str = Query("15m"),
    horizon: int = Query(12, ge=3, le=32),
    end_ts: Optional[int] = Query(None, description="Optional Bar Replay cutoff timestamp (Unix seconds)"),
):
    """TimesFM 2.5 (with ATR quantile fallback) 12-bar P10-P90 probabilistic range cone."""
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    df = load_candles(sym, res)
    if df.empty:
        df = await _sync_and_load_closed_candles(sym, res)
    is_replay = end_ts is not None and end_ts > 0
    if is_replay:
        df_eval = _slice_df_to_end_ts(df, end_ts)
    else:
        df_closed, _ = drop_unclosed_last_candle(df, resolution=res)
        df_eval = df_closed if len(df_closed) >= 20 else df
    cone = await asyncio.to_thread(forecast_range_cone, df_eval, resolution=res, horizon=horizon, use_timesfm=True)
    return sanitize_for_json({"symbol": sym, **cone})


@app.get("/api/tradeguard/status")
async def get_tradeguard_status(
    symbol: str = Query("ETHUSD"),
    side: Optional[str] = Query(None),
    htf_bias: Optional[str] = Query(None),
):
    """Return SQLite-backed TradeGuard status, 4-item Pre-Session Checklist, EdgeScore & trade journal."""
    broker = _get_paper_broker()
    guard = broker.tradeguard.evaluate_guardrails(symbol=symbol.upper(), side=side, htf_bias=htf_bias)
    journal = broker.tradeguard.list_journal(limit=60)
    return sanitize_for_json({
        **guard,
        "edge_score": compute_edge_score(journal),
        "trade_journal": journal[:30],
    })


@app.put("/api/tradeguard/rules")
@app.post("/api/tradeguard/rules")
async def update_tradeguard_rules(req: TradeGuardRulesRequest):
    """Update persistent TradeGuard guardrails in SQLite."""
    broker = _get_paper_broker()
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    rules = broker.tradeguard.update_rules(updates)
    guard = broker.tradeguard.evaluate_guardrails()
    return sanitize_for_json({"rules": rules, "tradeguard": guard})


@app.get("/api/tradeguard/checklist")
async def get_tradeguard_checklist():
    broker = _get_paper_broker()
    return sanitize_for_json(broker.tradeguard.get_checklist())


@app.post("/api/tradeguard/checklist")
@app.put("/api/tradeguard/checklist")
async def save_tradeguard_checklist(req: PreSessionChecklistRequest):
    """Persist daily 4-item Pre-Session Checklist in SQLite."""
    broker = _get_paper_broker()
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    chk = broker.tradeguard.save_checklist(updates)
    guard = broker.tradeguard.evaluate_guardrails()
    return sanitize_for_json({"checklist": chk, "tradeguard": guard})


@app.get("/api/journal")
async def list_trade_journal_endpoint(limit: int = Query(50, ge=1, le=200)):
    broker = _get_paper_broker()
    entries = broker.tradeguard.list_journal(limit=limit)
    return sanitize_for_json({
        "entries": entries,
        "edge_score": compute_edge_score(entries),
    })


@app.patch("/api/journal/{entry_id}")
async def update_trade_journal_endpoint(entry_id: int, req: JournalUpdateRequest):
    broker = _get_paper_broker()
    updated = broker.tradeguard.update_journal_entry(
        entry_id,
        emotion_tag=req.emotion_tag,
        notes=req.notes,
        rule_compliant=req.rule_compliant,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Journal entry {entry_id} not found")
    entries = broker.tradeguard.list_journal(limit=100)
    return sanitize_for_json({"entry": updated, "edge_score": compute_edge_score(entries)})


@app.post("/api/journal/session-review")
async def generate_session_review_endpoint():
    """Generate concise 3-part Session Review: 1 Winning Pattern, 1 Costly Mistake, 1 Rule for Next Session."""
    broker = _get_paper_broker()
    entries = broker.tradeguard.list_journal(limit=100)
    return sanitize_for_json({
        **generate_session_review(entries),
        "edge_score": compute_edge_score(entries),
    })


@app.put("/api/ai-lab/agents/{strategy_id}/config")
async def update_agent_harness_config_endpoint(strategy_id: str, req: AgentHarnessConfigRequest):
    """Save editable `rules_config`, `filter_guardrails`, and `sl_tp_policy` blocks."""
    from backend.ai_strategy_agents import save_agent_harness_config
    norm_strategy = normalize_strategy_id(strategy_id) or strategy_id
    try:
        payload = await asyncio.to_thread(
            save_agent_harness_config,
            strategy_id=norm_strategy,
            symbol=req.symbol,
            rules_config=req.rules_config,
            filter_guardrails=req.filter_guardrails,
            sl_tp_policy=req.sl_tp_policy,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _signal_cache.clear()
    _confluence_cache.clear()
    return _np_safe(payload)


@app.post("/api/ai-lab/harness2")
async def run_harness2_endpoint(req: Harness2Request):
    """Run Harness² Propose -> Probe -> Compose optimization on 60d rolling Parquet data."""
    from backend.ai_strategy_agents import run_harness2_optimization
    norm_strategy = normalize_strategy_id(req.strategy_id) or req.strategy_id
    try:
        payload = await asyncio.to_thread(
            run_harness2_optimization,
            strategy_id=norm_strategy,
            symbol=req.symbol,
            resolution=req.resolution,
            lookback_days=req.lookback_days,
            mode=req.mode,
            k_branches=req.k_branches,
            min_pf_gain=req.min_pf_gain,
            max_mc_dd_pct=req.max_mc_dd_pct,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _signal_cache.clear()
    _confluence_cache.clear()
    return _np_safe(payload)


@app.post("/api/ai-lab/tournament")
async def run_overnight_tournament_endpoint(req: OvernightTournamentRequest):
    """Run Overnight Tournament across ETHUSD, BTCUSD, XAUUSD, SOLUSD, ZECUSD and promote top 3 daily."""
    from backend.ai_strategy_agents import run_overnight_tournament
    syms = tuple(req.symbols) if req.symbols else ("ETHUSD", "BTCUSD", "XAUUSD", "SOLUSD", "ZECUSD")
    payload = await asyncio.to_thread(
        run_overnight_tournament,
        symbols=syms,
        resolution=req.resolution,
        lookback_days=req.lookback_days,
        top_k_promote=req.top_k_promote,
    )
    return sanitize_for_json(payload)


@app.get("/api/ai-lab/tournament/latest")
async def get_latest_tournament_endpoint():
    from backend.ai_strategy_agents import get_latest_tournament
    latest = await asyncio.to_thread(get_latest_tournament)
    return sanitize_for_json(latest or {"leaderboard": [], "promoted_top3": [], "symbols": []})


@app.post("/api/ai-lab/mcpt")
async def run_ai_lab_mcpt_endpoint(req: MCPTValidationRequest):
    """Run neurotrader In-Sample (200) & Walk-Forward (100) MCPT + Parameter Stability Plateau validation."""
    from backend.mcpt_validator import run_mcpt_validation
    norm_strategy = normalize_strategy_id(req.strategy_id) or req.strategy_id
    params_override = dict(req.params) if isinstance(req.params, dict) else None
    if req.entry_mode is not None:
        params_override = dict(params_override or {})
        params_override["entry_mode"] = req.entry_mode
    try:
        payload = await asyncio.to_thread(
            run_mcpt_validation,
            strategy_id=norm_strategy,
            symbol=req.symbol,
            resolution=req.resolution,
            lookback_days=req.lookback_days,
            n_insample_perms=req.n_insample_perms,
            n_wf_perms=req.n_wf_perms,
            train_ratio=req.train_ratio,
            params=params_override,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return _np_safe(payload)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "api.main:app",
        host=cfg["api"]["host"],
        port=cfg["api"]["port"],
        reload=cfg["api"]["reload"],
    )
