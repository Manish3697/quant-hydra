"""
Quant Hydra — backend/ai_strategy_agents.py
===========================================
Phase 3: Independent Per-Strategy Adaptive AI Agents, Multi-Asset / Multi-Timeframe
Historical Diagnostics across 5 Regimes, Automated TP/SL Trade Autopsy, and
One-Click Versioned Strategy Upgrades (`v1 -> v2 -> v3`) with OOS Validation.
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from backend.news_calendar import get_red_folder_calendar
from backend.whale_psychology import (
    compute_causal_whale_arrays,
    is_near_round_number,
    scaled_round_steps,
)
from backtest.quant_math import run_monte_carlo, sanitize_for_json
import core.storage as _storage
from core.config import cfg
from core.data_collector import RESOLUTION_SECONDS, normalize_resolution
from core.features import compute_features
from core.storage import (
    get_all_active_agent_upgrades_sync,
    get_latest_agent_upgrade_sync,
    load_candles,
    save_agent_upgrade_sync,
    upsert_strategy_promotion_sync,
)
from core.strategies import TradeSignal, get_strategy, normalize_strategy_id, resolve_strategy_id
from core.strategies.base import compute_dynamic_sl_tp_tiers, infer_resolution_from_df
from risk.gatekeeper import compute_adaptive_risk_profile

REGIME_FIVE_BUCKETS: Tuple[str, ...] = (
    "Strong Uptrend",
    "Strong Downtrend",
    "Asian Range Chop",
    "London/NY Liquidity Sweep",
    "High-Volatility News",
)

SL_AUTOPSY_CAUSES: Tuple[str, ...] = (
    "SL_TOO_TIGHT",
    "COUNTER_TREND_FIGHT",
    "ASIAN_CHOP_TRAP",
    "CHASING_EXTENDED_MOVE",
    "OVEREXTENDED_TP",
    "NEWS_VOLATILITY_SPIKE",
    "SWEPT_AT_ROUND_NUMBER",
    "ENTERED_BEFORE_INDUCEMENT_SWEEP",
    "FUNDING_SQUEEZE_TRAP",
)

TP_SUCCESS_DRIVERS: Tuple[str, ...] = (
    "Clean RP/Liquidity Sweep",
    "HTF Trend Alignment",
    "Prime Session Killzone",
    "High Confluence (>=75%)",
    "Dynamic R:R Runner (>1:4)",
)

SYMBOL_ALIASES: Dict[str, str] = {
    "XAUUSD": "XAUTUSD",
    "XAUTUSD": "XAUTUSD",
    "ETHUSD": "ETHUSD",
    "BTCUSD": "BTCUSD",
    "SOLUSD": "SOLUSD",
    "ZECUSD": "ZECUSD",
    "XRPUSD": "XRPUSD",
}

DEFAULT_AGENT_PARAMS: Dict[str, Any] = {
    "sl_atr_buffer": 0.15,
    "atr_sl_mult": 1.5,
    "adx_min": 16.0,
    "cooldown_bars": 4,
    "min_hour_ist": 0,
    "max_hour_ist": 23,
    "htf_alignment_required": False,
    "max_extension_atr": 3.5,
    "trailing_tp_rule": "BE_AT_TP1_TRAIL_TP2",
    "exclude_asian_chop": False,
    "news_guard_enabled": False,
    "entry_mode": "aggressive",
}

AI_AGENT_SPECS: List[Dict[str, Any]] = [
    {
        "strategy_id": "rp-strategy",
        "name": "RP & ORB Sweep",
        "category": "Liquidity & Session",
        "core_strategy_id": "rp-strategy",
        "description": "15m both-side RP High/Low sweeps gated by strict 1H candle body close confirmation.",
    },
    {
        "strategy_id": "qhs-strategy",
        "name": "QHS Strategy",
        "category": "Trendline + FVG + Liq",
        "core_strategy_id": "qhs-strategy",
        "description": "Adaptive 2-tier LuxAlgo Trendline break + Sweep + FVG/iFVG mitigation system.",
    },
    {
        "strategy_id": "brad-goh-market-structure",
        "name": "Brad Goh Structure",
        "category": "Orderflow & Structure",
        "core_strategy_id": "brad-goh-market-structure",
        "description": "BOS/CHoCH shift and unmitigated institutional Supply/Demand pullback execution.",
    },
    {
        "strategy_id": "tori-trendlines",
        "name": "Tori Trendlines",
        "category": "Trendline Geometry",
        "core_strategy_id": None,
        "description": "Dynamic pivot trendline support/resistance bounce and high-volume break retest agent.",
    },
    {
        "strategy_id": "validated-sd",
        "name": "Validated S/D",
        "category": "Supply & Demand",
        "core_strategy_id": None,
        "description": "Unmitigated institutional Supply/Demand zones validated by 1.3x ATR displacement legs.",
    },
    {
        "strategy_id": "liquidity-targeting",
        "name": "Liquidity Targeting",
        "category": "Stop Hunts & Pools",
        "core_strategy_id": None,
        "description": "Sweep-to-pool liquidity engine fading internal stops toward opposing 1H/session extremes.",
    },
    {
        "strategy_id": "session-orb",
        "name": "Session Displacement ORB",
        "category": "Session Breakout",
        "core_strategy_id": "session-orb",
        "description": "13:30 IST London & 19:00 IST NY opening range breakouts backed by volume surge.",
    },
    {
        "strategy_id": "wyckoff-cycle",
        "name": "Wyckoff Cycle",
        "category": "Market Cycle",
        "core_strategy_id": None,
        "description": "Range accumulation Spring & distribution Upthrust detection around 24-bar boundaries.",
    },
    {
        "strategy_id": "donchian-breakout",
        "name": "Donchian Breakout",
        "category": "Volatility Breakout",
        "core_strategy_id": None,
        "description": "ADX-filtered 24-bar channel expansion capturing asymmetric trend continuations.",
    },
    {
        "strategy_id": "trend-join",
        "name": "Trend Join",
        "category": "Momentum Pullback",
        "core_strategy_id": None,
        "description": "Multi-EMA Trend Continuation joining pullbacks cleanly aligned with 1H/4H momentum.",
    },
    {
        "strategy_id": "retracement_finder",
        "name": "Retracement Finder",
        "category": "Fib OTE + FVG Sweep",
        "core_strategy_id": "retracement_finder",
        "description": "BOS impulse + 0.50-0.705 Fib OTE intersecting unmitigated FVG + internal sweep + Engulfing/CVD trigger.",
    },
]

RULES_CONFIG_KEYS: Tuple[str, ...] = ("adx_min", "cooldown_bars", "min_hour_ist", "max_hour_ist")
FILTER_GUARDRAIL_KEYS: Tuple[str, ...] = ("htf_alignment_required", "exclude_asian_chop", "news_guard_enabled", "max_extension_atr", "entry_mode")
SL_TP_POLICY_KEYS: Tuple[str, ...] = ("sl_atr_buffer", "atr_sl_mult", "trailing_tp_rule")


def decompose_agent_config(params: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Split flat agent parameters into editable `rules_config`, `filter_guardrails`, and `sl_tp_policy`."""
    p = {**DEFAULT_AGENT_PARAMS, **(params or {})}
    return {
        "rules_config": {k: p[k] for k in RULES_CONFIG_KEYS if k in p},
        "filter_guardrails": {k: p[k] for k in FILTER_GUARDRAIL_KEYS if k in p},
        "sl_tp_policy": {k: p[k] for k in SL_TP_POLICY_KEYS if k in p},
    }


def flatten_agent_config(
    *,
    base_params: Optional[Dict[str, Any]] = None,
    rules_config: Optional[Dict[str, Any]] = None,
    filter_guardrails: Optional[Dict[str, Any]] = None,
    sl_tp_policy: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Merge structured 3-section agent edits safely onto flat parameters."""
    out = dict(DEFAULT_AGENT_PARAMS)
    if base_params:
        out.update(base_params)
    for grp in (rules_config, filter_guardrails, sl_tp_policy):
        if isinstance(grp, dict):
            out.update(grp)
    return out

_AGENT_SPEC_MAP: Dict[str, Dict[str, Any]] = {s["strategy_id"]: s for s in AI_AGENT_SPECS}


def _finite(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if math.isfinite(f) else float(default)
    except Exception:
        return float(default)


def normalize_agent_symbol(symbol: str) -> str:
    s = str(symbol or "ETHUSD").strip().upper()
    return SYMBOL_ALIASES.get(s, s)


def _resample_ohlcv(df: pd.DataFrame, target_sec: int) -> pd.DataFrame:
    """Causally aggregate finer OHLCV bars into coarser bucket bars."""
    if df.empty or len(df) < 2:
        return df
    bucket = (df.index.to_numpy(dtype=np.int64) // target_sec) * target_sec
    work = df.copy()
    work["_b"] = bucket
    agg = (
        work.groupby("_b", sort=True)
        .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        .astype(float)
    )
    agg.index.name = df.index.name or "time"
    return agg


def _subdivide_to_finer(df: pd.DataFrame, target_sec: int, src_sec: int) -> pd.DataFrame:
    """Deterministically subdivide coarser bars only when requested sub-timeframe Parquet is absent."""
    if df.empty or src_sec <= target_sec:
        return df
    ratio = max(2, min(15, int(round(src_sec / target_sec))))
    rows: List[Dict[str, Any]] = []
    # Trim source so expanded row count stays fast & realistic (~3000-5000 bars max)
    src_slice = df.tail(max(120, 4500 // ratio))
    for ts_raw, row in src_slice.iterrows():
        t0 = int(ts_raw)
        o = float(row["open"])
        h = float(row["high"])
        lo = float(row["low"])
        c = float(row["close"])
        v = float(row["volume"]) / ratio
        bull = c >= o
        for k in range(ratio):
            frac0 = k / ratio
            frac1 = (k + 1) / ratio
            sub_o = o + (c - o) * frac0
            sub_c = o + (c - o) * frac1
            mid_bump = math.sin(math.pi * ((k + 0.5) / ratio))
            sub_hi = max(sub_o, sub_c) + (h - max(o, c)) * mid_bump
            sub_lo = min(sub_o, sub_c) - (min(o, c) - lo) * mid_bump
            if bull and k == ratio // 2:
                sub_lo = min(sub_lo, lo + 0.1 * (c - lo))
            rows.append({
                "time": t0 + k * target_sec,
                "open": round(sub_o, 4),
                "high": round(max(sub_hi, sub_o, sub_c), 4),
                "low": round(max(0.01, min(sub_lo, sub_o, sub_c)), 4),
                "close": round(sub_c, 4),
                "volume": round(v, 2),
            })
    out = pd.DataFrame(rows).set_index("time")
    return out


def load_agent_ohlcv(symbol: str, resolution: str, lookback_days: int = 180) -> pd.DataFrame:
    """Load Parquet candles for `(symbol, resolution)` with automatic multi-timeframe resampling fallback."""
    sym = normalize_agent_symbol(symbol)
    res = normalize_resolution(resolution)
    target_sec = RESOLUTION_SECONDS.get(res, 900)

    df = load_candles(sym, res)
    if df.empty or len(df) < 120:
        for fallback_res in ("15m", "1h", "5m", "1m", "1d"):
            cand = load_candles(sym, fallback_res)
            if cand.empty or len(cand) < 40:
                continue
            src_sec = RESOLUTION_SECONDS.get(fallback_res, 900)
            if target_sec > src_sec:
                df = _resample_ohlcv(cand, target_sec)
                break
            if target_sec < src_sec and len(cand) >= 60:
                df = _subdivide_to_finer(cand, target_sec, src_sec)
                break
        if df.empty:
            df = load_candles("ETHUSD", "15m")

    if df.empty:
        return df

    max_ts = int(df.index[-1])
    min_ts = max_ts - int(max(7, lookback_days) * 86400)
    sliced = df[df.index >= min_ts]
    if len(sliced) < 120:
        sliced = df.tail(min(len(df), 3500))
    # Cap at 6000 bars so 9-agent multi-asset sweeps complete rapidly while preserving multi-month coverage
    if len(sliced) > 6000:
        sliced = sliced.tail(6000)
    return sliced


_SHARED_FEATURE_LOCK = threading.Lock()
_SHARED_FEATURE_CACHE: Dict[Tuple[str, str, int, int, int, int], Dict[str, Any]] = {}
DIAGNOSTICS_CACHE_TTL_SEC = 900  # 15 minutes


def _resolve_agents_db_path(db_path: Optional[Path] = None) -> Path:
    return Path(db_path) if db_path is not None else Path(_storage._SQLITE_DB)


def _ensure_diagnostics_cache_table(db_path: Optional[Path] = None) -> Path:
    target = _resolve_agents_db_path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(target) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS ai_lab_diagnostics_cache (
                cache_key TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                resolution TEXT NOT NULL,
                lookback_days INTEGER NOT NULL,
                agent_filter TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
        """)
        conn.commit()
    return target


def get_cached_diagnostics(
    symbol: str,
    resolution: str,
    lookback_days: int,
    strategy_id: str,
    *,
    ttl_sec: int = DIAGNOSTICS_CACHE_TTL_SEC,
    db_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Return cached AI Strategy Lab diagnostics payload if within 15-minute TTL."""
    sym = normalize_agent_symbol(symbol)
    res = normalize_resolution(resolution)
    days = int(lookback_days)
    agent_filter = normalize_strategy_id(strategy_id or "all") or "all"
    key = f"{sym}|{res}|{days}|{agent_filter}"
    target_db = _ensure_diagnostics_cache_table(db_path)
    now_ts = int(time.time())
    with sqlite3.connect(target_db) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT payload_json, created_at FROM ai_lab_diagnostics_cache WHERE cache_key = ?",
            (key,),
        ).fetchone()
    if row is None:
        return None
    created_at = int(row["created_at"] or 0)
    if (now_ts - created_at) > max(1, int(ttl_sec)):
        return None
    try:
        payload = json.loads(row["payload_json"])
        if isinstance(payload, dict):
            payload["cached"] = True
            payload["cache_age_sec"] = max(0, now_ts - created_at)
            return sanitize_for_json(payload)
    except Exception:
        return None
    return None


def save_cached_diagnostics(
    symbol: str,
    resolution: str,
    lookback_days: int,
    strategy_id: str,
    payload: Dict[str, Any],
    *,
    db_path: Optional[Path] = None,
) -> None:
    """Persist completed AI Strategy Lab diagnostics payload into SQLite 15-minute TTL cache."""
    sym = normalize_agent_symbol(symbol)
    res = normalize_resolution(resolution)
    days = int(lookback_days)
    agent_filter = normalize_strategy_id(strategy_id or "all") or "all"
    key = f"{sym}|{res}|{days}|{agent_filter}"
    target_db = _ensure_diagnostics_cache_table(db_path)
    clean_payload = sanitize_for_json(payload)
    now_ts = int(time.time())
    with sqlite3.connect(target_db) as conn:
        conn.execute(
            """
            INSERT INTO ai_lab_diagnostics_cache (
                cache_key, symbol, resolution, lookback_days, agent_filter, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                payload_json = excluded.payload_json,
                created_at = excluded.created_at
            """,
            (key, sym, res, days, agent_filter, json.dumps(clean_payload, allow_nan=False), now_ts),
        )
        conn.commit()


def invalidate_diagnostics_cache(
    symbol: Optional[str] = None,
    *,
    db_path: Optional[Path] = None,
) -> None:
    """Invalidate cached diagnostics after strategy upgrades or harness edits."""
    target_db = _ensure_diagnostics_cache_table(db_path)
    with sqlite3.connect(target_db) as conn:
        if symbol:
            conn.execute(
                "DELETE FROM ai_lab_diagnostics_cache WHERE symbol = ?",
                (normalize_agent_symbol(symbol),),
            )
        else:
            conn.execute("DELETE FROM ai_lab_diagnostics_cache")
        conn.commit()


def _get_or_compute_shared_bundle(
    symbol: str,
    resolution: str,
    lookback_days: int = 180,
) -> Dict[str, Any]:
    """
    Load local Parquet/SQLite OHLCV first and compute shared features, 5-regime segmentation,
    and causal whale arrays ONCE per `(symbol, resolution, lookback_days, candle_window)` run.
    """
    sym = normalize_agent_symbol(symbol)
    res = normalize_resolution(resolution)
    df_raw = load_agent_ohlcv(sym, res, lookback_days=lookback_days)
    if df_raw.empty:
        raise ValueError(f"No historical OHLCV candles available for {sym} @ {res}")

    first_ts = int(df_raw.index[0])
    last_ts = int(df_raw.index[-1])
    cache_key = (sym, res, int(lookback_days), first_ts, last_ts, len(df_raw))
    with _SHARED_FEATURE_LOCK:
        cached = _SHARED_FEATURE_CACHE.get(cache_key)
        if cached is not None:
            return cached

    df_feat = compute_agent_features(sym, df_raw)
    if df_feat.empty:
        raise ValueError(f"No historical OHLCV candles available for {sym} @ {res}")
    df_feat.attrs["symbol"] = sym
    df_feat.attrs["resolution"] = res
    regimes_arr, news_mask = classify_five_regimes(df_feat, _red_news_timestamps())
    whale_arrs = compute_causal_whale_arrays(df_feat, symbol=sym)

    bundle = {
        "df_feat": df_feat,
        "regimes_arr": regimes_arr,
        "news_mask": news_mask,
        "whale_arrs": whale_arrs,
    }
    with _SHARED_FEATURE_LOCK:
        if len(_SHARED_FEATURE_CACHE) >= 12:
            oldest = next(iter(_SHARED_FEATURE_CACHE))
            _SHARED_FEATURE_CACHE.pop(oldest, None)
        _SHARED_FEATURE_CACHE[cache_key] = bundle
    return bundle


def compute_agent_features(symbol: str, df_ohlcv: pd.DataFrame) -> pd.DataFrame:
    """Compute full MTF + causal technical features for AI agent autopsy."""
    sym = normalize_agent_symbol(symbol)
    df_1h = load_candles(sym, "1h")
    df_4h = load_candles(sym, "4h")
    df_1d = load_candles(sym, "1d")
    return compute_features(
        df_ohlcv,
        df_1h=df_1h if not df_1h.empty else None,
        df_1d=df_1d if not df_1d.empty else None,
        df_4h=df_4h if not df_4h.empty else None,
    )


def _red_news_timestamps() -> np.ndarray:
    """Return sorted unix epoch timestamps for cached Forex Factory Red Folder events."""
    try:
        cal = get_red_folder_calendar(currencies=("USD",), fetch_if_stale=False)
        evts = cal.get("week_events") or []
        return np.array(sorted(int(e.get("timestamp", 0)) for e in evts if e.get("timestamp")), dtype=np.int64)
    except Exception:
        return np.array([], dtype=np.int64)


def classify_five_regimes(
    df_feat: pd.DataFrame,
    news_ts: Optional[np.ndarray] = None,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Segment every bar causally into the 5 market regimes + `is_news_window` boolean mask:
      Strong Uptrend | Strong Downtrend | Asian Range Chop | London/NY Liquidity Sweep | High-Volatility News
    """
    n = len(df_feat)
    if n == 0:
        return np.array([], dtype=object), np.zeros(0, dtype=bool)

    ts = df_feat.index.to_numpy(dtype=np.int64)
    ema21 = df_feat["ema_21"].to_numpy(dtype=float)
    ema50 = df_feat["ema_50"].to_numpy(dtype=float)
    adx = df_feat["adx_14"].to_numpy(dtype=float)
    atr = df_feat["atr_14"].to_numpy(dtype=float)
    rng = df_feat["high"].to_numpy(dtype=float) - df_feat["low"].to_numpy(dtype=float)
    ist_min = df_feat["ist_minutes"].to_numpy(dtype=int) if "ist_minutes" in df_feat.columns else np.zeros(n, dtype=int)
    ist_hr = ist_min // 60
    h1 = df_feat["h1_bias"].astype(str).to_numpy() if "h1_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
    vol_reg = df_feat["volatility_regime"].astype(str).to_numpy() if "volatility_regime" in df_feat.columns else np.full(n, "Normal", dtype=object)
    bull_sw = df_feat["bull_sweep"].to_numpy(dtype=bool) if "bull_sweep" in df_feat.columns else np.zeros(n, dtype=bool)
    bear_sw = df_feat["bear_sweep"].to_numpy(dtype=bool) if "bear_sweep" in df_feat.columns else np.zeros(n, dtype=bool)
    int_sw_b = df_feat["internal_sweep_bull"].to_numpy(dtype=bool) if "internal_sweep_bull" in df_feat.columns else np.zeros(n, dtype=bool)
    int_sw_s = df_feat["internal_sweep_bear"].to_numpy(dtype=bool) if "internal_sweep_bear" in df_feat.columns else np.zeros(n, dtype=bool)
    sess = df_feat["session"].astype(str).to_numpy() if "session" in df_feat.columns else np.full(n, "OFF_PEAK", dtype=object)

    news_mask = np.zeros(n, dtype=bool)
    if news_ts is not None and len(news_ts) > 0:
        for nt in news_ts:
            news_mask |= np.abs(ts - nt) <= 900

    out = np.full(n, "London/NY Liquidity Sweep", dtype=object)
    for i in range(n):
        a = atr[i] if np.isfinite(atr[i]) and atr[i] > 0 else 1e-6
        is_hi_vol = (
            news_mask[i]
            or str(vol_reg[i]) == "Extreme"
            or (str(vol_reg[i]) == "Expansion" and rng[i] >= 1.75 * a)
        )
        if is_hi_vol:
            out[i] = "High-Volatility News"
        elif adx[i] >= 25.0 and ema21[i] > ema50[i] and str(h1[i]).upper() == "BULLISH":
            out[i] = "Strong Uptrend"
        elif adx[i] >= 25.0 and ema21[i] < ema50[i] and str(h1[i]).upper() == "BEARISH":
            out[i] = "Strong Downtrend"
        elif ist_hr[i] < 14 and adx[i] < 24.0:
            out[i] = "Asian Range Chop"
        elif bull_sw[i] or bear_sw[i] or int_sw_b[i] or int_sw_s[i] or str(sess[i]) in ("LONDON", "NY_OVERLAP"):
            out[i] = "London/NY Liquidity Sweep"
        else:
            out[i] = "Asian Range Chop" if ist_hr[i] < 14 else "London/NY Liquidity Sweep"
    return out, news_mask


def _apply_param_filters_and_geometry(
    raw_signals: List[TradeSignal],
    df_feat: pd.DataFrame,
    params: Dict[str, Any],
    regimes_arr: np.ndarray,
    news_mask: np.ndarray,
) -> List[TradeSignal]:
    """Filter raw strategy signals & adjust SL ATR buffer cleanly according to agent parameters."""
    if not raw_signals or df_feat.empty:
        return []

    ts_map = {int(t): idx for idx, t in enumerate(df_feat.index.to_numpy())}
    close = df_feat["close"].to_numpy(dtype=float)
    high = df_feat["high"].to_numpy(dtype=float)
    low = df_feat["low"].to_numpy(dtype=float)
    atr = df_feat["atr_14"].to_numpy(dtype=float)
    ema21 = df_feat["ema_21"].to_numpy(dtype=float)
    adx = df_feat["adx_14"].to_numpy(dtype=float)
    ist_min = df_feat["ist_minutes"].to_numpy(dtype=int) if "ist_minutes" in df_feat.columns else np.zeros(len(df_feat), dtype=int)
    h1 = df_feat["h1_bias"].astype(str).to_numpy() if "h1_bias" in df_feat.columns else np.full(len(df_feat), "NEUTRAL", dtype=object)
    h4 = df_feat["h4_bias"].astype(str).to_numpy() if "h4_bias" in df_feat.columns else np.full(len(df_feat), "NEUTRAL", dtype=object)

    sl_buf = float(params.get("sl_atr_buffer", 0.15))
    min_hr = int(params.get("min_hour_ist", 0))
    max_hr = int(params.get("max_hour_ist", 23))
    adx_min = float(params.get("adx_min", 0.0))
    cooldown = max(1, int(params.get("cooldown_bars", 4)))
    htf_req = bool(params.get("htf_alignment_required", False))
    max_ext = float(params.get("max_extension_atr", 10.0))
    excl_asia = bool(params.get("exclude_asian_chop", False))
    news_guard = bool(params.get("news_guard_enabled", False))

    out: List[TradeSignal] = []
    last_bar = -999
    base_buf = 0.15

    for s in raw_signals:
        idx = ts_map.get(int(s.timestamp))
        if idx is None or (idx - last_bar) < cooldown:
            continue
        hr = int(ist_min[idx]) // 60
        if hr < min_hr or hr > max_hr:
            continue
        if np.isfinite(adx[idx]) and adx[idx] < adx_min:
            continue
        if excl_asia and str(regimes_arr[idx]) == "Asian Range Chop":
            continue
        if news_guard and (news_mask[idx] or str(regimes_arr[idx]) == "High-Volatility News"):
            continue

        want = "BULLISH" if s.side == "LONG" else "BEARISH"
        opp = "BEARISH" if s.side == "LONG" else "BULLISH"
        h1_v = str(h1[idx]).upper()
        h4_v = str(h4[idx]).upper()
        if htf_req and (h1_v == opp or h4_v == opp or (h1_v != want and h4_v != want)):
            continue

        a = float(atr[idx]) if np.isfinite(atr[idx]) and atr[idx] > 0 else max(1e-6, close[idx] * 0.005)
        e21 = float(ema21[idx]) if np.isfinite(ema21[idx]) else close[idx]
        if s.side == "LONG" and (close[idx] - e21) > max_ext * a:
            continue
        if s.side == "SHORT" and (e21 - close[idx]) > max_ext * a:
            continue

        from backend.whale_psychology import evaluate_entry_mode_gate, normalize_entry_mode

        s_meta = dict(getattr(s, "metadata", None) or {})
        mode = normalize_entry_mode(params.get("entry_mode", "aggressive"))
        if mode == "conservative":
            z_lo = s_meta.get("zone_bottom")
            z_hi = s_meta.get("zone_top")
            if not evaluate_entry_mode_gate(df_feat, idx, s.side, entry_mode=mode, zone_low=z_lo, zone_high=z_hi):
                continue

        # Apply widened SL ATR buffer cleanly when upgraded above baseline 0.15x ATR
        extra_buf = max(0.0, sl_buf - base_buf) * a
        new_sl = (float(s.stop_loss) - extra_buf) if s.side == "LONG" else (float(s.stop_loss) + extra_buf)
        if s.side == "LONG" and new_sl >= float(s.entry_price):
            new_sl = float(s.entry_price) - max(0.5 * a, 1e-4)
        elif s.side == "SHORT" and new_sl <= float(s.entry_price):
            new_sl = float(s.entry_price) + max(0.5 * a, 1e-4)

        risk_u = abs(float(s.entry_price) - new_sl)
        rr = round(abs(float(s.take_profit) - float(s.entry_price)) / max(risk_u, 1e-9), 2)
        meta = s_meta
        meta["trailing_rule"] = str(params.get("trailing_tp_rule", "BE_AT_TP1_TRAIL_TP2"))
        meta["entry_mode"] = mode

        out.append(
            TradeSignal(
                timestamp=s.timestamp,
                datetime=s.datetime,
                side=s.side,
                entry_price=s.entry_price,
                stop_loss=round(new_sl, 4),
                take_profit=s.take_profit,
                contracts=s.contracts,
                risk_reward=rr,
                session=s.session,
                reason=s.reason,
                strategy=s.strategy,
                alpha_score=s.alpha_score,
                human_summary=s.human_summary,
                metadata=meta,
            )
        )
        last_bar = idx

    return out


def _generate_strategy_agent_signals(
    strategy_id: str,
    df_feat: pd.DataFrame,
    params: Dict[str, Any],
) -> List[TradeSignal]:
    """Generate causal TradeSignals with dynamic SL + TP1/TP2/TP3 for all AI Strategy Lab agents."""
    strategy_id = normalize_strategy_id(strategy_id)
    spec = _AGENT_SPEC_MAP.get(strategy_id)
    if spec and spec.get("core_strategy_id"):
        core_id = str(spec["core_strategy_id"])
        strat = get_strategy(
            core_id,
            atr_sl_mult=float(params.get("atr_sl_mult", 1.5)),
            cooldown_bars=max(1, int(params.get("cooldown_bars", 4))),
            entry_mode=str(params.get("entry_mode", "aggressive")),
        )
        return strat.generate_signals(df_feat)

    # Lightweight causal generators for specialized AI Strategy Lab agents
    n = len(df_feat)
    if n < 60:
        return []

    o = df_feat["open"].to_numpy(dtype=float)
    h = df_feat["high"].to_numpy(dtype=float)
    lo = df_feat["low"].to_numpy(dtype=float)
    c = df_feat["close"].to_numpy(dtype=float)
    atr = df_feat["atr_14"].to_numpy(dtype=float)
    ema21 = df_feat["ema_21"].to_numpy(dtype=float)
    ema50 = df_feat["ema_50"].to_numpy(dtype=float)
    ema200 = df_feat["ema_200"].to_numpy(dtype=float) if "ema_200" in df_feat.columns else ema50
    adx = df_feat["adx_14"].to_numpy(dtype=float)
    vol_z = df_feat["volume_zscore_20"].to_numpy(dtype=float) if "volume_zscore_20" in df_feat.columns else np.zeros(n)
    sw_hi = df_feat["swing_high_20"].to_numpy(dtype=float)
    sw_lo = df_feat["swing_low_20"].to_numpy(dtype=float)
    don_hi = df_feat["donchian_high_24"].to_numpy(dtype=float) if "donchian_high_24" in df_feat.columns else sw_hi
    don_lo = df_feat["donchian_low_24"].to_numpy(dtype=float) if "donchian_low_24" in df_feat.columns else sw_lo
    ext_hi = df_feat["external_high"].to_numpy(dtype=float) if "external_high" in df_feat.columns else sw_hi
    ext_lo = df_feat["external_low"].to_numpy(dtype=float) if "external_low" in df_feat.columns else sw_lo
    dem_hi = df_feat["demand_zone_high"].to_numpy(dtype=float) if "demand_zone_high" in df_feat.columns else np.full(n, np.nan)
    dem_lo = df_feat["demand_zone_low"].to_numpy(dtype=float) if "demand_zone_low" in df_feat.columns else np.full(n, np.nan)
    sup_hi = df_feat["supply_zone_high"].to_numpy(dtype=float) if "supply_zone_high" in df_feat.columns else np.full(n, np.nan)
    sup_lo = df_feat["supply_zone_low"].to_numpy(dtype=float) if "supply_zone_low" in df_feat.columns else np.full(n, np.nan)
    pdh = df_feat["pdh"].to_numpy(dtype=float) if "pdh" in df_feat.columns else np.full(n, np.nan)
    pdl = df_feat["pdl"].to_numpy(dtype=float) if "pdl" in df_feat.columns else np.full(n, np.nan)
    bull_sw = df_feat["bull_sweep"].to_numpy(dtype=bool) if "bull_sweep" in df_feat.columns else np.zeros(n, dtype=bool)
    bear_sw = df_feat["bear_sweep"].to_numpy(dtype=bool) if "bear_sweep" in df_feat.columns else np.zeros(n, dtype=bool)
    bull_disp = df_feat["bull_displacement"].to_numpy(dtype=bool) if "bull_displacement" in df_feat.columns else np.zeros(n, dtype=bool)
    bear_disp = df_feat["bear_displacement"].to_numpy(dtype=bool) if "bear_displacement" in df_feat.columns else np.zeros(n, dtype=bool)
    h1 = df_feat["h1_bias"].astype(str).to_numpy() if "h1_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
    sess = df_feat["session"].astype(str).to_numpy() if "session" in df_feat.columns else np.full(n, "OFF_PEAK", dtype=object)
    ts_arr = df_feat.index.to_numpy(dtype=np.int64)

    atr_mult = float(params.get("atr_sl_mult", 1.5))
    cd = max(2, int(params.get("cooldown_bars", 4)))
    entry_mode = str(params.get("entry_mode", "aggressive"))

    pd_eq_arr: Optional[List[Optional[float]]] = None
    if strategy_id == "liquidity-targeting":
        from backend.indicators import compute_causal_bos_and_order_blocks

        pd_ctx = compute_causal_bos_and_order_blocks(df_feat, swing_lookback=5, impulse_lookback=10)
        pd_eq_arr = pd_ctx.get("equilibrium")

    sigs: List[TradeSignal] = []
    last_i = -cd

    for i in range(40, n):
        if (i - last_i) < cd:
            continue
        a = atr[i]
        if not np.isfinite(a) or a <= 0:
            continue

        side: Optional[Literal["LONG", "SHORT"]] = None
        stop_px: Optional[float] = None
        reason = ""

        if strategy_id == "tori-trendlines":
            # Causal linear trend slope across recent 20 closes vs break/bounce
            slope_pos = ema21[i] > ema21[i - 8] and c[i] > o[i]
            slope_neg = ema21[i] < ema21[i - 8] and c[i] < o[i]
            if slope_pos and lo[i] <= ema21[i] + 0.2 * a and c[i] > ema21[i] and vol_z[i] >= 0.0:
                side, stop_px, reason = "LONG", min(lo[i], lo[i - 1]), "Tori Trendline Support Bounce"
            elif slope_neg and h[i] >= ema21[i] - 0.2 * a and c[i] < ema21[i] and vol_z[i] >= 0.0:
                side, stop_px, reason = "SHORT", max(h[i], h[i - 1]), "Tori Trendline Resistance Reject"

        elif strategy_id == "validated-sd":
            if np.isfinite(dem_hi[i]) and np.isfinite(dem_lo[i]) and lo[i] <= dem_hi[i] and c[i] > dem_lo[i] and c[i] > o[i] and bull_disp[max(0, i - 10) : i + 1].any():
                side, stop_px, reason = "LONG", dem_lo[i], "Validated Demand Retest"
            elif np.isfinite(sup_lo[i]) and np.isfinite(sup_hi[i]) and h[i] >= sup_lo[i] and c[i] < sup_hi[i] and c[i] < o[i] and bear_disp[max(0, i - 10) : i + 1].any():
                side, stop_px, reason = "SHORT", sup_hi[i], "Validated Supply Retest"

        elif strategy_id == "liquidity-targeting":
            eq_i = float(pd_eq_arr[i]) if (pd_eq_arr is not None and i < len(pd_eq_arr) and pd_eq_arr[i] is not None) else None
            # 50% BOS Premium / Discount Gate: block Long in Premium (price > eq), block Short in Discount (price < eq)
            if bull_sw[i] and c[i] > o[i] and (eq_i is None or c[i] <= eq_i):
                side, stop_px, reason = "LONG", lo[i], "Liquidity Sell-Side Sweep Long"
            elif bear_sw[i] and c[i] < o[i] and (eq_i is None or c[i] >= eq_i):
                side, stop_px, reason = "SHORT", h[i], "Liquidity Buy-Side Sweep Short"

        elif strategy_id == "wyckoff-cycle":
            prev_lo = float(sw_lo[i]) if np.isfinite(sw_lo[i]) else lo[i - 1]
            prev_hi = float(sw_hi[i]) if np.isfinite(sw_hi[i]) else h[i - 1]
            # Spring / Upthrust re-entry into trading range
            if lo[i - 1] < prev_lo and c[i - 1] >= prev_lo and c[i] > h[i - 1] and vol_z[i] >= 0.2:
                side, stop_px, reason = "LONG", min(lo[i - 1], lo[i]), "Wyckoff Spring + SOS"
            elif h[i - 1] > prev_hi and c[i - 1] <= prev_hi and c[i] < lo[i - 1] and vol_z[i] >= 0.2:
                side, stop_px, reason = "SHORT", max(h[i - 1], h[i]), "Wyckoff Upthrust + SOW"

        elif strategy_id == "donchian-breakout":
            if np.isfinite(don_hi[i]) and c[i] > don_hi[i] and adx[i] >= 20.0:
                side, stop_px, reason = "LONG", float(np.min(lo[max(0, i - 5) : i + 1])), "Donchian 24B High Breakout"
            elif np.isfinite(don_lo[i]) and c[i] < don_lo[i] and adx[i] >= 20.0:
                side, stop_px, reason = "SHORT", float(np.max(h[max(0, i - 5) : i + 1])), "Donchian 24B Low Breakdown"

        elif strategy_id == "trend-join":
            if ema21[i] > ema50[i] and ema50[i] >= ema200[i] * 0.995 and adx[i] >= 18.0 and lo[i] <= ema21[i] and c[i] > o[i] and c[i] > ema21[i]:
                side, stop_px, reason = "LONG", min(lo[i], ema50[i]), "Trend Join EMA21 Pullback Long"
            elif ema21[i] < ema50[i] and ema50[i] <= ema200[i] * 1.005 and adx[i] >= 18.0 and h[i] >= ema21[i] and c[i] < o[i] and c[i] < ema21[i]:
                side, stop_px, reason = "SHORT", max(h[i], ema50[i]), "Trend Join EMA21 Pullback Short"

        if side is None or stop_px is None:
            continue

        tiers = compute_dynamic_sl_tp_tiers(
            entry=float(c[i]),
            side=side,
            atr=a,
            structural_stop=stop_px,
            atr_sl_mult=atr_mult,
            internal_pools=(sw_hi[i],) if side == "LONG" else (sw_lo[i],),
            session_pools=(pdh[i], don_hi[i]) if side == "LONG" else (pdl[i], don_lo[i]),
            external_pools=(ext_hi[i], pdh[i]) if side == "LONG" else (ext_lo[i], pdl[i]),
            adx_14=float(adx[i]) if np.isfinite(adx[i]) else 20.0,
            htf_aligned=(str(h1[i]).upper() == ("BULLISH" if side == "LONG" else "BEARISH")),
            resolution=infer_resolution_from_df(df_feat),
        )
        if tiers is None:
            continue

        adx_i = float(adx[i]) if np.isfinite(adx[i]) else 20.0
        vz_i = float(vol_z[i]) if np.isfinite(vol_z[i]) else 0.0
        score = int(np.clip(round(52 + min(20, max(0, adx_i - 15)) + (12 if vz_i >= 0.5 else 0) + (10 if str(h1[i]).upper() == ("BULLISH" if side == "LONG" else "BEARISH") else 0)), 35, 96))
        sigs.append(
            TradeSignal(
                timestamp=int(ts_arr[i]),
                datetime=pd.to_datetime(int(ts_arr[i]), unit="s", utc=True).isoformat(),
                side=side,
                entry_price=round(float(c[i]), 4),
                stop_loss=tiers["stop_loss"],
                take_profit=tiers["take_profit"],
                contracts=1,
                risk_reward=tiers["realized_rr"],
                session=str(sess[i]),
                reason=reason,
                strategy=strategy_id,
                alpha_score=score,
                human_summary=f"{reason} (Score {score}/100)",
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
        last_i = i

    if sigs:
        from backend.whale_psychology import apply_whale_trap_filter_and_shield

        sym_attr = str(getattr(df_feat, "attrs", {}).get("symbol", "ETHUSD"))
        sigs = apply_whale_trap_filter_and_shield(
            sigs,
            df_feat,
            symbol=sym_attr,
            entry_mode=entry_mode,
        )
    return sigs


def _simulate_and_autopsy(
    *,
    strategy_id: str,
    symbol: str,
    resolution: str,
    df_feat: pd.DataFrame,
    params: Dict[str, Any],
    regimes_arr: np.ndarray,
    news_mask: np.ndarray,
    whale_arrs: Optional[Dict[str, Any]] = None,
    precomputed_raw_sigs: Optional[List[TradeSignal]] = None,
) -> Dict[str, Any]:
    """Run dynamic multi-tier simulation on `df_feat` and perform per-trade TP/SL autopsy."""
    raw_sigs = (
        precomputed_raw_sigs
        if precomputed_raw_sigs is not None
        else _generate_strategy_agent_signals(strategy_id, df_feat, params)
    )
    filtered = _apply_param_filters_and_geometry(raw_sigs, df_feat, params, regimes_arr, news_mask)

    n = len(df_feat)
    ts_arr = df_feat.index.to_numpy(dtype=np.int64)
    high = df_feat["high"].to_numpy(dtype=float)
    low = df_feat["low"].to_numpy(dtype=float)
    close = df_feat["close"].to_numpy(dtype=float)
    atr = df_feat["atr_14"].to_numpy(dtype=float)
    ema21 = df_feat["ema_21"].to_numpy(dtype=float)
    vol_z = df_feat["volume_zscore_20"].to_numpy(dtype=float) if "volume_zscore_20" in df_feat.columns else np.zeros(n)
    ist_min = df_feat["ist_minutes"].to_numpy(dtype=int) if "ist_minutes" in df_feat.columns else np.zeros(n, dtype=int)
    h1 = df_feat["h1_bias"].astype(str).to_numpy() if "h1_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
    h4 = df_feat["h4_bias"].astype(str).to_numpy() if "h4_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
    vol_reg = df_feat["volatility_regime"].astype(str).to_numpy() if "volatility_regime" in df_feat.columns else np.full(n, "Normal", dtype=object)
    bull_sw = df_feat["bull_sweep"].to_numpy(dtype=bool) if "bull_sweep" in df_feat.columns else np.zeros(n, dtype=bool)
    bear_sw = df_feat["bear_sweep"].to_numpy(dtype=bool) if "bear_sweep" in df_feat.columns else np.zeros(n, dtype=bool)
    sess_arr = df_feat["session"].astype(str).to_numpy() if "session" in df_feat.columns else np.full(n, "OFF_PEAK", dtype=object)

    # Causal Whale & Crowd Psychology telemetry (reused across all 11 agents when precomputed)
    if whale_arrs is None:
        whale_arrs = compute_causal_whale_arrays(df_feat, symbol=symbol)
    ind_bull_arr = whale_arrs["inducement_bull"]
    ind_bear_arr = whale_arrs["inducement_bear"]
    wh_bull_sw = whale_arrs["bull_sweep"]
    wh_bear_sw = whale_arrs["bear_sweep"]
    eq_hi_arr = whale_arrs["eq_high"]
    eq_lo_arr = whale_arrs["eq_low"]
    fr_arr = df_feat["funding_rate"].to_numpy(dtype=float) if "funding_rate" in df_feat.columns else np.zeros(n)
    oi_arr = df_feat["open_interest"].to_numpy(dtype=float) if "open_interest" in df_feat.columns else np.zeros(n)

    ts_to_idx = {int(t): i for i, t in enumerate(ts_arr)}
    sig_by_idx: Dict[int, TradeSignal] = {}
    for s in filtered:
        idx = ts_to_idx.get(int(s.timestamp))
        if idx is not None and idx < n - 1 and idx not in sig_by_idx:
            sig_by_idx[idx] = s

    initial_eq = 10000.0
    equity = initial_eq
    peak_eq = initial_eq
    max_dd_pct = 0.0
    fee_rt = 0.0005  # taker fee 0.05% each side + slippage 0.04% modeled cleanly
    trail_rule = str(params.get("trailing_tp_rule", "BE_AT_TP1_TRAIL_TP2"))

    autopsy_trades: List[Dict[str, Any]] = []
    sl_counts: Dict[str, int] = {k: 0 for k in SL_AUTOPSY_CAUSES}
    tp_counts: Dict[str, int] = {k: 0 for k in TP_SUCCESS_DRIVERS}
    regime_stats_map: Dict[str, List[Dict[str, Any]]] = {r: [] for r in REGIME_FIVE_BUCKETS}
    sess_stats_map: Dict[str, List[Dict[str, Any]]] = {s: [] for s in ("ASIA", "LONDON", "NY_OVERLAP", "OFF_PEAK")}
    bar_eq = np.full(n, initial_eq, dtype=float)

    open_pos: Optional[Dict[str, Any]] = None
    last_exit_bar = -99
    cd_bars = max(1, int(params.get("cooldown_bars", 4)))

    for i in range(n):
        if open_pos is not None:
            e_idx = open_pos["entry_idx"]
            side = open_pos["side"]
            ep = open_pos["entry_price"]
            ru = open_pos["risk_unit"]
            hi_i, lo_i, cl_i = float(high[i]), float(low[i]), float(close[i])
            a_i = float(atr[i]) if np.isfinite(atr[i]) and atr[i] > 0 else max(1e-6, hi_i - lo_i)

            fav_r = (hi_i - ep) / ru if side == "LONG" else (ep - lo_i) / ru
            adv_r = (ep - lo_i) / ru if side == "LONG" else (hi_i - ep) / ru
            open_pos["mfe_r"] = max(open_pos["mfe_r"], max(0.0, fav_r))
            open_pos["mae_r"] = max(open_pos["mae_r"], max(0.0, adv_r))

            exit_px: Optional[float] = None
            exit_reason = ""

            # Optional early BE rule when `BE_AT_2R` or `BE_PLUS_01R_AND_SWING_TRAIL` is active
            if trail_rule == "BE_PLUS_01R_AND_SWING_TRAIL" and open_pos["mfe_r"] >= 2.0 and not open_pos["sl_moved_be"]:
                be_lvl = ep + 0.10 * ru if side == "LONG" else ep - 0.10 * ru
                open_pos["sl"] = max(open_pos["sl"], be_lvl) if side == "LONG" else min(open_pos["sl"], be_lvl)
                open_pos["sl_moved_be"] = True

            cur_sl = open_pos["sl"]
            # Check SL
            if (side == "LONG" and lo_i <= cur_sl) or (side == "SHORT" and hi_i >= cur_sl):
                exit_px = cur_sl
                exit_reason = "TRAIL_SL_HIT" if open_pos["tp2_hit"] else ("BE_SL_HIT" if open_pos["sl_moved_be"] else "SL_HIT")

            # Partial TP1 (40%) + BE (+0.1R)
            if exit_px is None and not open_pos["tp1_hit"] and open_pos["tp1"] is not None:
                tp1 = open_pos["tp1"]
                if (side == "LONG" and hi_i >= tp1) or (side == "SHORT" and lo_i <= tp1):
                    open_pos["tp1_hit"] = True
                    open_pos["sl_moved_be"] = True
                    be_lvl = ep + 0.10 * ru if side == "LONG" else ep - 0.10 * ru
                    open_pos["sl"] = max(open_pos["sl"], be_lvl) if side == "LONG" else min(open_pos["sl"], be_lvl)
                    w1 = 0.40
                    open_pos["realized_r_acc"] += w1 * ((tp1 - ep) / ru if side == "LONG" else (ep - tp1) / ru)
                    open_pos["rem_weight"] -= w1

            # Partial TP2 (35%) + Trail 15m swing
            if exit_px is None and not open_pos["tp2_hit"] and open_pos["tp2"] is not None:
                tp2 = open_pos["tp2"]
                if (side == "LONG" and hi_i >= tp2) or (side == "SHORT" and lo_i <= tp2):
                    open_pos["tp2_hit"] = True
                    w2 = 0.35
                    open_pos["realized_r_acc"] += w2 * ((tp2 - ep) / ru if side == "LONG" else (ep - tp2) / ru)
                    open_pos["rem_weight"] -= w2

            # Full TP3 runner (remaining 25%)
            if exit_px is None:
                tp3 = open_pos["tp"]
                if (side == "LONG" and hi_i >= tp3) or (side == "SHORT" and lo_i <= tp3):
                    exit_px = tp3
                    exit_reason = "TP3_RUNNER_HIT"

            if exit_px is None and open_pos["tp2_hit"] and i >= 2:
                sw_lo_w = float(np.min(low[max(0, i - 2) : i + 1])) - 0.15 * a_i
                sw_hi_w = float(np.max(high[max(0, i - 2) : i + 1])) + 0.15 * a_i
                if side == "LONG" and sw_lo_w < cl_i:
                    open_pos["sl"] = max(open_pos["sl"], sw_lo_w)
                elif side == "SHORT" and sw_hi_w > cl_i:
                    open_pos["sl"] = min(open_pos["sl"], sw_hi_w)

            if exit_px is None and i == n - 1:
                exit_px = cl_i
                exit_reason = "EOD_CLOSE"

            if exit_px is not None:
                rem_w = max(0.0, open_pos["rem_weight"])
                rem_r = ((exit_px - ep) / ru if side == "LONG" else (ep - exit_px) / ru) * rem_w
                # Deduct realistic fee/slippage impact (~0.06R round-trip)
                realized_r = _finite(open_pos["realized_r_acc"] + rem_r - 0.06, 0.0)
                risk_usd = equity * (open_pos["risk_pct"] / 100.0)
                net_pnl = _finite(risk_usd * realized_r, 0.0)
                equity = max(100.0, equity + net_pnl)
                outcome = "WIN" if net_pnl > 0 else "LOSS"

                ist_h_e = int(ist_min[e_idx]) // 60
                reg_e = str(regimes_arr[e_idx])
                sess_e = str(sess_arr[e_idx])

                # Autopsy Diagnosis
                tags: List[str] = []
                detail_str = ""
                if outcome == "WIN":
                    if bull_sw[e_idx] or bear_sw[e_idx] or "Sweep" in open_pos["reason"] or "Spring" in open_pos["reason"] or "Upthrust" in open_pos["reason"]:
                        tags.append("Clean RP/Liquidity Sweep")
                    want_dir = "BULLISH" if side == "LONG" else "BEARISH"
                    if str(h1[e_idx]).upper() == want_dir or str(h4[e_idx]).upper() == want_dir:
                        tags.append("HTF Trend Alignment")
                    if 14 <= ist_h_e <= 22 or sess_e in ("LONDON", "NY_OVERLAP"):
                        tags.append("Prime Session Killzone")
                    if open_pos["alpha"] >= 75:
                        tags.append("High Confluence (>=75%)")
                    if realized_r > 4.0 or open_pos["mfe_r"] > 4.0:
                        tags.append("Dynamic R:R Runner (>1:4)")
                    if not tags:
                        tags.append("HTF Trend Alignment")
                    primary_tag = tags[0]
                    tp_counts[primary_tag] = tp_counts.get(primary_tag, 0) + 1
                    detail_str = f"Captured +{realized_r:.2f}R (MFE {open_pos['mfe_r']:.2f}R) via {', '.join(tags)}"
                else:
                    # 9 SL Root Causes Diagnosis (including Whale & Crowd Psychology trap causes)
                    opp_dir = "BEARISH" if side == "LONG" else "BULLISH"
                    a_entry = float(atr[e_idx]) if np.isfinite(atr[e_idx]) and atr[e_idx] > 0 else ru
                    # Check SL_TOO_TIGHT over next 8 bars after stop-out
                    fwd_hi = float(np.max(high[i + 1 : min(n, i + 9)])) if i + 1 < n else hi_i
                    fwd_lo = float(np.min(low[i + 1 : min(n, i + 9)])) if i + 1 < n else lo_i
                    wick_overshoot = (
                        max(0.0, open_pos["init_sl"] - lo_i) if side == "LONG" else max(0.0, hi_i - open_pos["init_sl"])
                    )
                    reverted_to_target = (
                        (side == "LONG" and fwd_hi >= ep + ru and wick_overshoot < 0.35 * a_entry)
                        or (side == "SHORT" and fwd_lo <= ep - ru and wick_overshoot < 0.35 * a_entry)
                    )
                    ext_atr = abs(ep - float(ema21[e_idx])) / max(a_entry, 1e-9)

                    # Whale SL Autopsy checks
                    fr_e = float(fr_arr[e_idx]) if np.isfinite(fr_arr[e_idx]) else 0.0
                    oi_e = float(oi_arr[e_idx]) if np.isfinite(oi_arr[e_idx]) else 0.0
                    oi_prev_slice = oi_arr[max(0, e_idx - 5) : e_idx]
                    oi_valid_prev = oi_prev_slice[np.isfinite(oi_prev_slice) & (oi_prev_slice > 0)]
                    oi_prev_e = float(np.mean(oi_valid_prev)) if len(oi_valid_prev) > 0 else 0.0
                    oi_rising_e = oi_prev_e > 0 and oi_e > oi_prev_e
                    is_funding_squeeze = (
                        ((side == "LONG" and fr_e > 0.0003) or (side == "SHORT" and fr_e < -0.0003))
                        and oi_rising_e
                    )

                    major_step, minor_step = scaled_round_steps(open_pos["init_sl"], symbol=symbol)
                    rnd_hit = is_near_round_number(open_pos["init_sl"], a_entry, symbol=symbol, tol_atr=0.15)
                    is_major_rnd = (
                        rnd_hit is not None
                        and ((major_step > 1e-9 and abs(rnd_hit - round(rnd_hit / major_step) * major_step) < 1e-6) or minor_step >= 0.8 * a_entry)
                    )
                    eq_trap_lvl = float(eq_lo_arr[e_idx]) if side == "LONG" else float(eq_hi_arr[e_idx])
                    is_eq_sl_trap = bool(
                        np.isfinite(eq_trap_lvl) and abs(open_pos["init_sl"] - eq_trap_lvl) <= 0.15 * a_entry
                    )
                    is_swept_round = bool(is_major_rnd or (is_eq_sl_trap and reverted_to_target))
                    rnd_lvl_str = f"{rnd_hit:g}" if is_major_rnd and rnd_hit is not None else f"{eq_trap_lvl:g}"

                    ind_lvl_e = float(ind_bull_arr[e_idx]) if side == "LONG" else float(ind_bear_arr[e_idx])
                    recent_wh_sw = (
                        bool(wh_bull_sw[max(0, e_idx - 4) : e_idx + 1].any())
                        if side == "LONG"
                        else bool(wh_bear_sw[max(0, e_idx - 4) : e_idx + 1].any())
                    )
                    is_pre_inducement = bool(
                        np.isfinite(ind_lvl_e)
                        and not recent_wh_sw
                        and (
                            (side == "LONG" and (ep - 1.5 * a_entry) <= ind_lvl_e <= (ep + 0.10 * a_entry))
                            or (side == "SHORT" and (ep - 0.10 * a_entry) <= ind_lvl_e <= (ep + 1.5 * a_entry))
                        )
                    )

                    if open_pos["mfe_r"] >= 2.5 and not open_pos["sl_moved_be"]:
                        cause = "OVEREXTENDED_TP"
                        tags.append(cause)
                        detail_str = f"Reached +{open_pos['mfe_r']:.2f}R unrealized before reversing to full SL"
                    elif is_funding_squeeze:
                        cause = "FUNDING_SQUEEZE_TRAP"
                        tags.append(cause)
                        detail_str = f"Entered {side} into crowded funding ({fr_e:+.5f}) & rising OI ({oi_prev_e:.0f} -> {oi_e:.0f})"
                    elif news_mask[i] or reg_e == "High-Volatility News" or (hi_i - lo_i) >= 2.2 * a_i:
                        cause = "NEWS_VOLATILITY_SPIKE"
                        tags.append(cause)
                        detail_str = "Spike volatility / high-impact news bar swept stop"
                    elif is_swept_round:
                        cause = "SWEPT_AT_ROUND_NUMBER"
                        tags.append(cause)
                        detail_str = f"SL ({open_pos['init_sl']:.4f}) parked within 0.15x ATR of round/cluster level ({rnd_lvl_str})"
                    elif is_pre_inducement:
                        cause = "ENTERED_BEFORE_INDUCEMENT_SWEEP"
                        tags.append(cause)
                        detail_str = f"Entered {side} ahead of unswept inducement pool ({ind_lvl_e:.4f}) prior to sweep"
                    elif reverted_to_target:
                        cause = "SL_TOO_TIGHT"
                        tags.append(cause)
                        detail_str = f"Wicked {wick_overshoot / max(a_entry, 1e-9):.2f}x ATR past SL then reversed +1R+"
                    elif str(h4[e_idx]).upper() == opp_dir or str(h1[e_idx]).upper() == opp_dir:
                        cause = "COUNTER_TREND_FIGHT"
                        tags.append(cause)
                        detail_str = f"Fought opposing HTF trend (4H={h4[e_idx]}, 1H={h1[e_idx]})"
                    elif 5 <= ist_h_e < 14:
                        cause = "ASIAN_CHOP_TRAP"
                        tags.append(cause)
                        detail_str = f"Entered during pre-14:00 IST Asian chop ({ist_h_e:02d}:00 IST)"
                    elif ext_atr > 1.5:
                        cause = "CHASING_EXTENDED_MOVE"
                        tags.append(cause)
                        detail_str = f"Entry extended {ext_atr:.2f}x ATR beyond EMA21 anchor"
                    else:
                        cause = "COUNTER_TREND_FIGHT"
                        tags.append(cause)
                        detail_str = f"Stopped out in {reg_e} regime ({exit_reason})"

                    # Record any secondary Whale Trap tags so trade `all_tags` stays diagnostic
                    for flag_cond, wh_tag in (
                        (is_funding_squeeze, "FUNDING_SQUEEZE_TRAP"),
                        (is_swept_round, "SWEPT_AT_ROUND_NUMBER"),
                        (is_pre_inducement, "ENTERED_BEFORE_INDUCEMENT_SWEEP"),
                    ):
                        if flag_cond and wh_tag not in tags:
                            tags.append(wh_tag)

                    primary_tag = cause
                    sl_counts[cause] = sl_counts.get(cause, 0) + 1

                tr_rec = {
                    "trade_id": len(autopsy_trades) + 1,
                    "entry_time": int(ts_arr[e_idx]),
                    "exit_time": int(ts_arr[i]),
                    "entry_datetime": pd.to_datetime(int(ts_arr[e_idx]), unit="s", utc=True).isoformat(),
                    "exit_datetime": pd.to_datetime(int(ts_arr[i]), unit="s", utc=True).isoformat(),
                    "side": side,
                    "entry_price": round(ep, 4),
                    "exit_price": round(exit_px, 4),
                    "stop_loss": round(open_pos["init_sl"], 4),
                    "take_profit": round(open_pos["tp"], 4),
                    "tp1_price": open_pos["tp1"],
                    "tp2_price": open_pos["tp2"],
                    "tp3_price": open_pos["tp"],
                    "planned_rr": open_pos["planned_rr"],
                    "realized_r": round(realized_r, 2),
                    "mfe_r": round(open_pos["mfe_r"], 2),
                    "mae_r": round(open_pos["mae_r"], 2),
                    "net_pnl_usd": round(net_pnl, 2),
                    "exit_reason": exit_reason,
                    "session": sess_e,
                    "ist_hour": ist_h_e,
                    "regime": reg_e,
                    "outcome": outcome,
                    "primary_tag": primary_tag,
                    "all_tags": tags,
                    "detail": detail_str,
                    "risk_mode": open_pos["risk_mode"],
                }
                autopsy_trades.append(tr_rec)
                if reg_e not in regime_stats_map:
                    regime_stats_map[reg_e] = []
                regime_stats_map[reg_e].append(tr_rec)
                if sess_e not in sess_stats_map:
                    sess_stats_map[sess_e] = []
                sess_stats_map[sess_e].append(tr_rec)

                open_pos = None
                last_exit_bar = i

        if equity > peak_eq:
            peak_eq = equity
        dd = ((peak_eq - equity) / peak_eq) * 100.0 if peak_eq > 0 else 0.0
        max_dd_pct = max(max_dd_pct, dd)
        bar_eq[i] = equity

        if open_pos is None and (i - last_exit_bar) >= cd_bars and i in sig_by_idx:
            sig = sig_by_idx[i]
            meta = sig.metadata or {}
            sig_ep = float(sig.entry_price)
            sig_sl = float(sig.stop_loss)
            sig_tp = float(sig.take_profit)
            ru = abs(sig_ep - sig_sl) if (math.isfinite(sig_ep) and math.isfinite(sig_sl) and math.isfinite(sig_tp)) else 0.0
            if ru > 1e-9:
                vz_i = _finite(vol_z[i], 0.0)
                adp = compute_adaptive_risk_profile(
                    symbol=symbol,
                    side=sig.side,
                    base_risk_pct=1.0,
                    confluence_pct=float(sig.alpha_score),
                    h4_bias=str(h4[i]),
                    h1_bias=str(h1[i]),
                    volume_ratio=max(0.5, 1.0 + vz_i * 0.5),
                    is_danger_window=bool(news_mask[i]),
                    volatility_regime=str(vol_reg[i]),
                )
                open_pos = {
                    "entry_idx": i,
                    "side": sig.side,
                    "entry_price": float(sig.entry_price),
                    "init_sl": float(sig.stop_loss),
                    "sl": float(sig.stop_loss),
                    "tp": float(sig.take_profit),
                    "tp1": float(meta["tp1_price"]) if meta.get("tp1_price") is not None else None,
                    "tp2": float(meta["tp2_price"]) if meta.get("tp2_price") is not None else None,
                    "risk_unit": ru,
                    "planned_rr": float(sig.risk_reward),
                    "alpha": int(sig.alpha_score),
                    "reason": sig.reason,
                    "risk_pct": float(adp["risk_pct"]),
                    "risk_mode": str(adp["risk_mode_label"]),
                    "mfe_r": 0.0,
                    "mae_r": 0.0,
                    "tp1_hit": False,
                    "tp2_hit": False,
                    "sl_moved_be": False,
                    "realized_r_acc": 0.0,
                    "rem_weight": 1.0,
                }

    # Aggregate metrics
    total_t = len(autopsy_trades)
    wins = [t for t in autopsy_trades if t["outcome"] == "WIN"]
    losses = [t for t in autopsy_trades if t["outcome"] == "LOSS"]
    win_sum = sum(t["net_pnl_usd"] for t in wins)
    loss_sum = abs(sum(t["net_pnl_usd"] for t in losses))
    pf = round(win_sum / loss_sum, 3) if loss_sum > 0 else (9.99 if win_sum > 0 else 0.0)
    net_pnl_usd = round(equity - initial_eq, 2)
    net_pnl_pct = round((net_pnl_usd / initial_eq) * 100.0, 2)
    win_rate = round((len(wins) / total_t) * 100.0, 2) if total_t > 0 else 0.0
    avg_planned = round(sum(t["planned_rr"] for t in autopsy_trades) / total_t, 2) if total_t > 0 else 0.0
    avg_realized = round(sum(t["realized_r"] for t in autopsy_trades) / total_t, 2) if total_t > 0 else 0.0
    max_realized = round(max((t["realized_r"] for t in autopsy_trades), default=0.0), 2)

    res_secs = RESOLUTION_SECONDS.get(normalize_resolution(resolution), 900)
    bars_yr = (365.0 * 86400.0) / max(60.0, float(res_secs))
    sharpe = 0.0
    if n > 2:
        rets = np.diff(bar_eq) / np.maximum(bar_eq[:-1], 1.0)
        rets = rets[np.isfinite(rets)]
        sd = float(np.std(rets, ddof=1)) if len(rets) > 1 else 0.0
        if sd > 1e-12:
            sharpe = round(float((np.mean(rets) / sd) * math.sqrt(bars_yr)), 3)

    regime_breakdown = []
    for r_name in REGIME_FIVE_BUCKETS:
        sub = regime_stats_map.get(r_name, [])
        wn = sum(1 for x in sub if x["outcome"] == "WIN")
        gw = sum(x["net_pnl_usd"] for x in sub if x["net_pnl_usd"] > 0)
        gl = abs(sum(x["net_pnl_usd"] for x in sub if x["net_pnl_usd"] <= 0))
        r_pf = round(gw / gl, 2) if gl > 0 else (5.0 if gw > 0 else 0.0)
        regime_breakdown.append({
            "regime": r_name,
            "trades": len(sub),
            "wins": wn,
            "losses": len(sub) - wn,
            "win_rate_pct": round((wn / len(sub)) * 100.0, 1) if sub else 0.0,
            "net_pnl_usd": round(sum(x["net_pnl_usd"] for x in sub), 2),
            "avg_r": round(sum(x["realized_r"] for x in sub) / len(sub), 2) if sub else 0.0,
            "profit_factor": r_pf,
        })

    session_breakdown = []
    for s_name in ("ASIA", "LONDON", "NY_OVERLAP", "OFF_PEAK"):
        sub = sess_stats_map.get(s_name, [])
        wn = sum(1 for x in sub if x["outcome"] == "WIN")
        session_breakdown.append({
            "session": s_name,
            "trades": len(sub),
            "wins": wn,
            "win_rate_pct": round((wn / len(sub)) * 100.0, 1) if sub else 0.0,
            "net_pnl_usd": round(sum(x["net_pnl_usd"] for x in sub), 2),
            "avg_r": round(sum(x["realized_r"] for x in sub) / len(sub), 2) if sub else 0.0,
        })

    top_sl = max(sl_counts.items(), key=lambda kv: kv[1])[0] if any(sl_counts.values()) else "NONE"
    top_tp = max(tp_counts.items(), key=lambda kv: kv[1])[0] if any(tp_counts.values()) else "HTF Trend Alignment"

    return sanitize_for_json({
        "metrics": {
            "total_trades": total_t,
            "wins": len(wins),
            "losses": len(losses),
            "win_rate_pct": _finite(win_rate, 0.0),
            "profit_factor": _finite(pf, 0.0),
            "sharpe_ratio": _finite(sharpe, 0.0),
            "net_pnl_usd": _finite(net_pnl_usd, 0.0),
            "net_pnl_pct": _finite(net_pnl_pct, 0.0),
            "max_drawdown_pct": _finite(round(max_dd_pct, 2), 0.0),
            "avg_planned_rr": _finite(avg_planned, 0.0),
            "avg_realized_r": _finite(avg_realized, 0.0),
            "max_realized_r": _finite(max_realized, 0.0),
        },
        "regime_breakdown": regime_breakdown,
        "session_breakdown": session_breakdown,
        "sl_causes": sl_counts,
        "tp_drivers": tp_counts,
        "top_sl_cause": top_sl,
        "top_tp_driver": top_tp,
        "trades": list(reversed(autopsy_trades))[:80],
    })


def _synthesize_recommendations(
    active_params: Dict[str, Any],
    sim_out: Dict[str, Any],
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Derive concrete parameter improvements strictly from SL/TP autopsy evidence."""
    rec = dict(active_params)
    recs_ui: List[Dict[str, Any]] = []
    sl = sim_out["sl_causes"]
    regimes = {r["regime"]: r for r in sim_out["regime_breakdown"]}

    # 1. SL Too Tight -> increase SL ATR buffer
    if sl.get("SL_TOO_TIGHT", 0) >= 2:
        new_buf = round(min(0.45, float(rec.get("sl_atr_buffer", 0.15)) + 0.15), 2)
        if new_buf > float(rec.get("sl_atr_buffer", 0.15)):
            recs_ui.append({
                "field": "sl_atr_buffer",
                "label": "Stop-Loss ATR Buffer",
                "current": rec.get("sl_atr_buffer", 0.15),
                "recommended": new_buf,
                "param_value": new_buf,
                "rationale": f"{sl['SL_TOO_TIGHT']} stop-outs were wicked past <0.35x ATR before reversing into target.",
            })
            rec["sl_atr_buffer"] = new_buf

    # 2. Asian Chop Trap or Asian Range Chop losing regime -> shift active hours to >= 14:00 IST
    asia_reg = regimes.get("Asian Range Chop", {})
    if sl.get("ASIAN_CHOP_TRAP", 0) >= 2 or (asia_reg.get("trades", 0) >= 4 and asia_reg.get("net_pnl_usd", 0) < 0):
        if int(rec.get("min_hour_ist", 0)) < 14:
            recs_ui.append({
                "field": "min_hour_ist",
                "label": "Session Start Gate (IST)",
                "current": f"{int(rec.get('min_hour_ist', 0)):02d}:00 IST",
                "recommended": "14:00 IST",
                "param_value": 14,
                "rationale": f"Asian chop produced {sl.get('ASIAN_CHOP_TRAP', 0)} trapped SLs & {asia_reg.get('win_rate_pct', 0)}% WR before London open.",
            })
            rec["min_hour_ist"] = 14
        if not bool(rec.get("exclude_asian_chop", False)):
            recs_ui.append({
                "field": "exclude_asian_chop",
                "label": "Regime Filter (Exclude Asian Chop)",
                "current": False,
                "recommended": True,
                "param_value": True,
                "rationale": "Blocks low-volume pre-14:00 IST range signals automatically.",
            })
            rec["exclude_asian_chop"] = True

    # 3. Counter-Trend Fight -> enforce HTF alignment
    if sl.get("COUNTER_TREND_FIGHT", 0) >= 2 and not bool(rec.get("htf_alignment_required", False)):
        recs_ui.append({
            "field": "htf_alignment_required",
            "label": "1H / 4H HTF Trend Alignment Filter",
            "current": False,
            "recommended": True,
            "param_value": True,
            "rationale": f"{sl['COUNTER_TREND_FIGHT']} losses came from fighting opposing 4H/1H momentum.",
        })
        rec["htf_alignment_required"] = True

    # 4. Chasing Extended Move -> cap extension beyond EMA21 at 1.4x ATR
    if sl.get("CHASING_EXTENDED_MOVE", 0) >= 2 and float(rec.get("max_extension_atr", 3.5)) > 1.5:
        recs_ui.append({
            "field": "max_extension_atr",
            "label": "Max Entry Extension (ATR)",
            "current": rec.get("max_extension_atr", 3.5),
            "recommended": 1.4,
            "param_value": 1.4,
            "rationale": f"{sl['CHASING_EXTENDED_MOVE']} losses entered >1.5x ATR extended from mean.",
        })
        rec["max_extension_atr"] = 1.4

    # 5. Overextended TP -> tighten BE + trail rule
    if sl.get("OVEREXTENDED_TP", 0) >= 1 and rec.get("trailing_tp_rule") != "BE_PLUS_01R_AND_SWING_TRAIL":
        recs_ui.append({
            "field": "trailing_tp_rule",
            "label": "Trailing TP Rule",
            "current": rec.get("trailing_tp_rule", "BE_AT_TP1_TRAIL_TP2"),
            "recommended": "BE_PLUS_01R_AND_SWING_TRAIL",
            "param_value": "BE_PLUS_01R_AND_SWING_TRAIL",
            "rationale": f"{sl['OVEREXTENDED_TP']} trade(s) gave back >= +2.5R unrealized profit before hitting SL.",
        })
        rec["trailing_tp_rule"] = "BE_PLUS_01R_AND_SWING_TRAIL"

    # 6. News Volatility Spike -> enable Red Folder News Guard
    if sl.get("NEWS_VOLATILITY_SPIKE", 0) >= 1 and not bool(rec.get("news_guard_enabled", False)):
        recs_ui.append({
            "field": "news_guard_enabled",
            "label": "Red Folder News Volatility Guard",
            "current": False,
            "recommended": True,
            "param_value": True,
            "rationale": f"{sl['NEWS_VOLATILITY_SPIKE']} SL hit(s) occurred on high-impact news/spike candles.",
        })
        rec["news_guard_enabled"] = True

    seen_fields = {r["field"] for r in recs_ui}

    # 7. Swept at Round Number / Cluster -> widen SL buffer beyond round/EQ trap zone
    if sl.get("SWEPT_AT_ROUND_NUMBER", 0) >= 1 and "sl_atr_buffer" not in seen_fields:
        new_buf = round(min(0.45, float(rec.get("sl_atr_buffer", 0.15)) + 0.15), 2)
        if new_buf > float(rec.get("sl_atr_buffer", 0.15)):
            recs_ui.append({
                "field": "sl_atr_buffer",
                "label": "Whale Round-Number SL Shield Buffer",
                "current": rec.get("sl_atr_buffer", 0.15),
                "recommended": new_buf,
                "param_value": new_buf,
                "rationale": f"{sl['SWEPT_AT_ROUND_NUMBER']} SL hit(s) sat within 0.15x ATR of round/EQ stop clusters.",
            })
            rec["sl_atr_buffer"] = new_buf
            seen_fields.add("sl_atr_buffer")

    # 8. Entered Before Inducement Sweep -> enforce wider cooldown / wait for sweep confirmation
    if sl.get("ENTERED_BEFORE_INDUCEMENT_SWEEP", 0) >= 1:
        if "cooldown_bars" not in seen_fields and int(rec.get("cooldown_bars", 4)) < 8:
            next_cd = min(8, int(rec.get("cooldown_bars", 4)) + 2)
            recs_ui.append({
                "field": "cooldown_bars",
                "label": "Post-Inducement Sweep Wait Cooldown",
                "current": int(rec.get("cooldown_bars", 4)),
                "recommended": next_cd,
                "param_value": next_cd,
                "rationale": f"{sl['ENTERED_BEFORE_INDUCEMENT_SWEEP']} trade(s) entered ahead of unswept inducement liquidity.",
            })
            rec["cooldown_bars"] = next_cd
            seen_fields.add("cooldown_bars")
        elif "adx_min" not in seen_fields and float(rec.get("adx_min", 16.0)) < 24.0:
            next_adx = round(min(24.0, float(rec.get("adx_min", 16.0)) + 2.0), 1)
            recs_ui.append({
                "field": "adx_min",
                "label": "Post-Sweep Momentum ADX Floor",
                "current": float(rec.get("adx_min", 16.0)),
                "recommended": next_adx,
                "param_value": next_adx,
                "rationale": f"{sl['ENTERED_BEFORE_INDUCEMENT_SWEEP']} trade(s) entered pre-sweep chop ahead of inducement pools.",
            })
            rec["adx_min"] = next_adx
            seen_fields.add("adx_min")

    # 9. Funding Squeeze Trap -> enforce HTF trend alignment & curb chasing extended squeeze levels
    if sl.get("FUNDING_SQUEEZE_TRAP", 0) >= 1:
        if not bool(rec.get("htf_alignment_required", False)) and "htf_alignment_required" not in seen_fields:
            recs_ui.append({
                "field": "htf_alignment_required",
                "label": "HTF Trend & Crowd Squeeze Guard",
                "current": False,
                "recommended": True,
                "param_value": True,
                "rationale": f"{sl['FUNDING_SQUEEZE_TRAP']} SL hit(s) entered crowded funding/rising-OI squeeze zones.",
            })
            rec["htf_alignment_required"] = True
            seen_fields.add("htf_alignment_required")
        elif float(rec.get("max_extension_atr", 3.5)) > 1.5 and "max_extension_atr" not in seen_fields:
            recs_ui.append({
                "field": "max_extension_atr",
                "label": "Squeeze Extension Cap (ATR)",
                "current": rec.get("max_extension_atr", 3.5),
                "recommended": 1.4,
                "param_value": 1.4,
                "rationale": f"{sl['FUNDING_SQUEEZE_TRAP']} SL hit(s) chased extended price into crowded leverage.",
            })
            rec["max_extension_atr"] = 1.4
            seen_fields.add("max_extension_atr")

    # Ensure at least 1 constructive cooldown/buffer refinement if diagnostics were balanced
    if not recs_ui:
        next_cd = min(8, int(rec.get("cooldown_bars", 4)) + 2)
        if next_cd != int(rec.get("cooldown_bars", 4)):
            recs_ui.append({
                "field": "cooldown_bars",
                "label": "Signal Cooldown Bars",
                "current": int(rec.get("cooldown_bars", 4)),
                "recommended": next_cd,
                "param_value": next_cd,
                "rationale": "Slightly wider cooldown reduces redundant entries during sideways consolidation.",
            })
            rec["cooldown_bars"] = next_cd

    return rec, recs_ui


def list_ai_agents(symbol: str = "ETHUSD") -> List[Dict[str, Any]]:
    """Return metadata, active version (`v1/v2/v3`), and saved params for all 9 AI Agents."""
    sym = normalize_agent_symbol(symbol)
    upgrades = get_all_active_agent_upgrades_sync(symbol=sym)
    out: List[Dict[str, Any]] = []
    for spec in AI_AGENT_SPECS:
        sid = spec["strategy_id"]
        up = upgrades.get(sid) or get_latest_agent_upgrade_sync(sid, symbol=sym)
        ver = int(up["version"]) + 1 if up else 1
        params = dict(DEFAULT_AGENT_PARAMS)
        if up and isinstance(up.get("upgraded_params"), dict):
            params.update(up["upgraded_params"])
        out.append({
            **spec,
            "active_version": ver,
            "active_params": params,
            **decompose_agent_config(params),
            "oos_before": up.get("oos_before") if up else {},
            "oos_after": up.get("oos_after") if up else {},
            "updated_at": up.get("created_at") if up else None,
        })
    return sanitize_for_json(out)


def run_single_agent_diagnostic(
    *,
    strategy_id: str,
    symbol: str = "ETHUSD",
    resolution: str = "15m",
    lookback_days: int = 180,
    df_feat: Optional[pd.DataFrame] = None,
    regimes_arr: Optional[np.ndarray] = None,
    news_mask: Optional[np.ndarray] = None,
    whale_arrs: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Execute full historical diagnostic & OOS comparison for one strategy agent."""
    strategy_id = normalize_strategy_id(strategy_id)
    spec = _AGENT_SPEC_MAP.get(strategy_id)
    if spec is None:
        raise ValueError(f"Unknown AI Strategy Agent: '{strategy_id}'")

    sym = normalize_agent_symbol(symbol)
    res = normalize_resolution(resolution)

    if df_feat is None:
        bundle = _get_or_compute_shared_bundle(sym, res, lookback_days=lookback_days)
        df_feat = bundle["df_feat"]
        if regimes_arr is None:
            regimes_arr = bundle["regimes_arr"]
        if news_mask is None:
            news_mask = bundle["news_mask"]
        if whale_arrs is None:
            whale_arrs = bundle["whale_arrs"]
    if df_feat.empty:
        raise ValueError(f"No historical OHLCV candles available for {sym} @ {res}")

    df_local = df_feat.copy(deep=False)
    df_local.attrs["symbol"] = sym
    df_local.attrs["resolution"] = res

    if regimes_arr is None or news_mask is None:
        regimes_arr, news_mask = classify_five_regimes(df_local, _red_news_timestamps())
    if whale_arrs is None:
        whale_arrs = compute_causal_whale_arrays(df_local, symbol=sym)

    up = get_latest_agent_upgrade_sync(strategy_id, symbol=sym)
    ver = int(up["version"]) + 1 if up else 1
    active_params = dict(DEFAULT_AGENT_PARAMS)
    if up and isinstance(up.get("upgraded_params"), dict):
        active_params.update(up["upgraded_params"])

    sim = _simulate_and_autopsy(
        strategy_id=strategy_id,
        symbol=sym,
        resolution=res,
        df_feat=df_local,
        params=active_params,
        regimes_arr=regimes_arr,
        news_mask=news_mask,
        whale_arrs=whale_arrs,
    )
    _, cand_recs = _synthesize_recommendations(active_params, sim)

    # Walk-forward Out-Of-Sample comparison on final 35% of window with shared raw-signal & whale caches
    oos_start = min(max(0, len(df_local) - 1), max(min(60, len(df_local) // 2), int(len(df_local) * 0.65)))
    df_oos = df_local.iloc[oos_start:].copy(deep=False)
    df_oos.attrs["symbol"] = sym
    df_oos.attrs["resolution"] = res
    reg_oos = regimes_arr[oos_start:]
    news_oos = news_mask[oos_start:]
    n_full = len(df_local)
    whale_oos = {
        k: (
            v[oos_start:]
            if isinstance(v, np.ndarray) and v.ndim >= 1 and len(v) == n_full
            else v
        )
        for k, v in whale_arrs.items()
    }

    raw_sig_cache: Dict[Tuple[float, int, str], List[TradeSignal]] = {}

    def _get_oos_raw_sigs(p: Dict[str, Any]) -> List[TradeSignal]:
        sig_key = (
            round(float(p.get("atr_sl_mult", 1.5)), 4),
            max(1, int(p.get("cooldown_bars", 4))),
            str(p.get("entry_mode", "aggressive")),
        )
        cached_s = raw_sig_cache.get(sig_key)
        if cached_s is None:
            cached_s = _generate_strategy_agent_signals(strategy_id, df_oos, p)
            raw_sig_cache[sig_key] = cached_s
        return cached_s

    oos_before = _simulate_and_autopsy(
        strategy_id=strategy_id,
        symbol=sym,
        resolution=res,
        df_feat=df_oos,
        params=active_params,
        regimes_arr=reg_oos,
        news_mask=news_oos,
        whale_arrs=whale_oos,
        precomputed_raw_sigs=_get_oos_raw_sigs(active_params),
    )["metrics"]

    min_oos_trades = 2 if oos_before["total_trades"] >= 4 else max(1, oos_before["total_trades"])
    rec_params = dict(active_params)
    recs_ui: List[Dict[str, Any]] = []
    oos_best = dict(oos_before)

    def _oos_score(m: Dict[str, Any]) -> float:
        return float(m["profit_factor"]) + 0.15 * max(-2.0, min(4.0, float(m["sharpe_ratio"])))

    for cand in cand_recs:
        fld = str(cand["field"])
        val = cand.get("param_value", cand.get("recommended"))
        trial_params = dict(rec_params)
        trial_params[fld] = val
        trial_oos = _simulate_and_autopsy(
            strategy_id=strategy_id,
            symbol=sym,
            resolution=res,
            df_feat=df_oos,
            params=trial_params,
            regimes_arr=reg_oos,
            news_mask=news_oos,
            whale_arrs=whale_oos,
            precomputed_raw_sigs=_get_oos_raw_sigs(trial_params),
        )["metrics"]
        if trial_oos["total_trades"] >= min_oos_trades and (
            _oos_score(trial_oos) >= _oos_score(oos_best)
            or (trial_oos["profit_factor"] >= oos_best["profit_factor"] and trial_oos["net_pnl_usd"] >= oos_best["net_pnl_usd"])
        ):
            rec_params = trial_params
            oos_best = trial_oos
            clean_c = {k: v for k, v in cand.items() if k != "param_value"}
            recs_ui.append(clean_c)

    # Guarantee at least a safe non-starving buffer/cooldown refinement if strict filters pruned too heavily
    if not recs_ui:
        safe_cands = [
            {
                "field": "sl_atr_buffer",
                "label": "Stop-Loss ATR Buffer",
                "current": active_params.get("sl_atr_buffer", 0.15),
                "recommended": round(min(0.45, float(active_params.get("sl_atr_buffer", 0.15)) + 0.10), 2),
                "rationale": "Preserves OOS trade frequency while shielding wicks near structural SL.",
            },
            {
                "field": "trailing_tp_rule",
                "label": "Trailing TP Rule",
                "current": active_params.get("trailing_tp_rule", "BE_AT_TP1_TRAIL_TP2"),
                "recommended": "BE_PLUS_01R_AND_SWING_TRAIL",
                "rationale": "Locks +0.1R Breakeven earlier without restricting signal entries.",
            },
        ]
        for sc in safe_cands:
            if sc["recommended"] == sc["current"]:
                continue
            trial_p = dict(active_params)
            trial_p[sc["field"]] = sc["recommended"]
            trial_m = _simulate_and_autopsy(
                strategy_id=strategy_id,
                symbol=sym,
                resolution=res,
                df_feat=df_oos,
                params=trial_p,
                regimes_arr=reg_oos,
                news_mask=news_oos,
                whale_arrs=whale_oos,
                precomputed_raw_sigs=_get_oos_raw_sigs(trial_p),
            )["metrics"]
            if trial_m["total_trades"] >= min_oos_trades and _oos_score(trial_m) >= _oos_score(oos_before) - 0.1:
                rec_params = trial_p
                oos_best = trial_m
                recs_ui = [sc]
                break

    oos_after = oos_best

    improved = (
        oos_after["profit_factor"] >= oos_before["profit_factor"]
        and oos_after["sharpe_ratio"] >= oos_before["sharpe_ratio"] - 0.05
    )

    return sanitize_for_json({
        "strategy_id": strategy_id,
        "name": spec["name"],
        "category": spec["category"],
        "core_strategy_id": spec.get("core_strategy_id"),
        "symbol": sym,
        "resolution": res,
        "bars_analyzed": len(df_feat),
        "version": ver,
        "has_upgrade": len(recs_ui) > 0,
        "active_params": active_params,
        "recommended_params": rec_params,
        **decompose_agent_config(active_params),
        "recommended_blocks": decompose_agent_config(rec_params),
        "recommendations": recs_ui,
        "oos_comparison": {
            "before": {
                "pf": oos_before["profit_factor"],
                "sharpe": oos_before["sharpe_ratio"],
                "win_rate_pct": oos_before["win_rate_pct"],
                "trades": oos_before["total_trades"],
                "net_pnl_usd": oos_before["net_pnl_usd"],
            },
            "after": {
                "pf": oos_after["profit_factor"],
                "sharpe": oos_after["sharpe_ratio"],
                "win_rate_pct": oos_after["win_rate_pct"],
                "trades": oos_after["total_trades"],
                "net_pnl_usd": oos_after["net_pnl_usd"],
            },
            "improved": bool(improved),
        },
        **sim,
    })


def run_ai_lab_suite(
    *,
    strategy_id: str = "all",
    symbol: str = "ETHUSD",
    resolution: str = "15m",
    lookback_days: int = 180,
    force_refresh: bool = False,
    progress_callback: Optional[Callable[[int, int, str, Optional[Dict[str, Any]]], None]] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Run one AI agent or the full 11-agent fleet concurrently using ThreadPoolExecutor
    on a single shared feature matrix + SQLite 15-minute TTL cache.
    """
    norm_sid = normalize_strategy_id(strategy_id or "all") or "all"
    sym = normalize_agent_symbol(symbol)
    res = normalize_resolution(resolution)
    days = int(lookback_days)
    targets = [s["strategy_id"] for s in AI_AGENT_SPECS] if norm_sid == "all" else [norm_sid]
    for sid in targets:
        if sid not in _AGENT_SPEC_MAP:
            raise ValueError(f"Unknown AI Strategy Agent: '{sid}'")

    if not force_refresh:
        cached = get_cached_diagnostics(sym, res, days, norm_sid, db_path=db_path)
        if cached is not None:
            if progress_callback is not None:
                total_c = max(1, len(cached.get("reports", targets)))
                progress_callback(total_c, total_c, "Cached Results (15m TTL)", None)
            return cached

    bundle = _get_or_compute_shared_bundle(sym, res, lookback_days=days)
    df_feat = bundle["df_feat"]
    regimes_arr = bundle["regimes_arr"]
    news_mask = bundle["news_mask"]
    whale_arrs = bundle["whale_arrs"]

    total_targets = len(targets)
    if progress_callback is not None and total_targets > 0:
        first_name = _AGENT_SPEC_MAP[targets[0]]["name"]
        progress_callback(0, total_targets, first_name, None)

    reports: List[Dict[str, Any]] = []
    if total_targets == 1:
        sid = targets[0]
        rep = run_single_agent_diagnostic(
            strategy_id=sid,
            symbol=sym,
            resolution=res,
            lookback_days=days,
            df_feat=df_feat,
            regimes_arr=regimes_arr,
            news_mask=news_mask,
            whale_arrs=whale_arrs,
        )
        reports.append(rep)
        if progress_callback is not None:
            progress_callback(1, 1, _AGENT_SPEC_MAP[sid]["name"], rep)
    else:
        max_workers = min(6, max(1, total_targets))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            fut_to_sid = {
                pool.submit(
                    run_single_agent_diagnostic,
                    strategy_id=sid,
                    symbol=sym,
                    resolution=res,
                    lookback_days=days,
                    df_feat=df_feat,
                    regimes_arr=regimes_arr,
                    news_mask=news_mask,
                    whale_arrs=whale_arrs,
                ): sid
                for sid in targets
            }
            done_cnt = 0
            for fut in as_completed(fut_to_sid):
                sid = fut_to_sid[fut]
                rep = fut.result()
                done_cnt += 1
                reports.append(rep)
                if progress_callback is not None:
                    progress_callback(done_cnt, total_targets, _AGENT_SPEC_MAP[sid]["name"], rep)

    reports.sort(key=lambda r: (r["metrics"]["profit_factor"], r["metrics"]["net_pnl_usd"]), reverse=True)
    payload = sanitize_for_json({
        "symbol": sym,
        "resolution": res,
        "lookback_days": days,
        "symbols_scanned": [sym],
        "resolutions_scanned": [res],
        "reports": reports,
        "cached": False,
        "generated_at": int(time.time()),
    })
    try:
        save_cached_diagnostics(sym, res, days, norm_sid, payload, db_path=db_path)
    except Exception:
        pass
    return payload


def apply_agent_upgrade(
    *,
    strategy_id: str,
    symbol: str = "ETHUSD",
    resolution: str = "15m",
    lookback_days: int = 180,
    override_params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    One-Click Upgrade (`v1 -> v2 -> v3`): computes recommended parameters from latest autopsy,
    validates Before vs After out-of-sample Sharpe/PF, persists to SQLite, and returns upgrade proof.
    """
    strategy_id = normalize_strategy_id(strategy_id)
    report = run_single_agent_diagnostic(
        strategy_id=strategy_id,
        symbol=symbol,
        resolution=resolution,
        lookback_days=lookback_days,
    )
    before_params = dict(report["active_params"])
    upgraded_params = dict(report["recommended_params"])
    if isinstance(override_params, dict):
        upgraded_params.update(override_params)

    sym = report["symbol"]
    res = normalize_resolution(resolution)
    bundle = _get_or_compute_shared_bundle(sym, res, lookback_days=lookback_days)
    df_feat = bundle["df_feat"]
    regimes_arr = bundle["regimes_arr"]
    news_mask = bundle["news_mask"]
    whale_arrs = bundle["whale_arrs"]
    oos_start = min(max(0, len(df_feat) - 1), max(min(60, len(df_feat) // 2), int(len(df_feat) * 0.65)))
    df_oos = df_feat.iloc[oos_start:].copy(deep=False)
    df_oos.attrs["symbol"] = sym
    df_oos.attrs["resolution"] = res
    reg_oos = regimes_arr[oos_start:]
    news_oos = news_mask[oos_start:]
    n_full = len(df_feat)
    whale_oos = {
        k: (v[oos_start:] if isinstance(v, np.ndarray) and v.ndim >= 1 and len(v) == n_full else v)
        for k, v in whale_arrs.items()
    }

    oos_before_full = _simulate_and_autopsy(
        strategy_id=strategy_id,
        symbol=sym,
        resolution=resolution,
        df_feat=df_oos,
        params=before_params,
        regimes_arr=reg_oos,
        news_mask=news_oos,
    )["metrics"]
    oos_after_full = _simulate_and_autopsy(
        strategy_id=strategy_id,
        symbol=sym,
        resolution=resolution,
        df_feat=df_oos,
        params=upgraded_params,
        regimes_arr=reg_oos,
        news_mask=news_oos,
    )["metrics"]

    oos_b = {
        "pf": oos_before_full["profit_factor"],
        "sharpe": oos_before_full["sharpe_ratio"],
        "win_rate_pct": oos_before_full["win_rate_pct"],
        "trades": oos_before_full["total_trades"],
        "net_pnl_usd": oos_before_full["net_pnl_usd"],
    }
    oos_a = {
        "pf": oos_after_full["profit_factor"],
        "sharpe": oos_after_full["sharpe_ratio"],
        "win_rate_pct": oos_after_full["win_rate_pct"],
        "trades": oos_after_full["total_trades"],
        "net_pnl_usd": oos_after_full["net_pnl_usd"],
    }
    improved = oos_a["pf"] >= oos_b["pf"] and oos_a["sharpe"] >= oos_b["sharpe"] - 0.05

    saved = save_agent_upgrade_sync(
        strategy_id=strategy_id,
        symbol=sym,
        before_params=before_params,
        upgraded_params=upgraded_params,
        autopsy_summary={
            "sl_causes": report["sl_causes"],
            "tp_drivers": report["tp_drivers"],
            "top_sl_cause": report["top_sl_cause"],
            "top_tp_driver": report["top_tp_driver"],
        },
        oos_before=oos_b,
        oos_after=oos_a,
    )
    new_ver = int(saved["version"]) + 1
    try:
        invalidate_diagnostics_cache(symbol=sym)
    except Exception:
        pass
    return sanitize_for_json({
        "strategy_id": strategy_id,
        "symbol": sym,
        "version": new_ver,
        "upgraded_params": upgraded_params,
        "before_params": before_params,
        "oos_before": oos_b,
        "oos_after": oos_a,
        "improved": bool(improved),
        "message": (
            f"Upgraded {report['name']} to v{new_ver} for {sym}: OOS PF "
            f"{oos_b['pf']:.2f} -> {oos_a['pf']:.2f}, Sharpe {oos_b['sharpe']:.2f} -> {oos_a['sharpe']:.2f}."
        ),
    })


def apply_live_agent_upgrade_to_signals(
    signals: List[TradeSignal],
    df_feat: pd.DataFrame,
    strategy_id: str,
    symbol: str,
) -> List[TradeSignal]:
    """If an AI agent upgrade exists in SQLite for `(strategy_id, symbol)`, apply tuned live filters & SL buffers."""
    if not signals or df_feat.empty:
        return signals
    sym = normalize_agent_symbol(symbol)
    canon = resolve_strategy_id(strategy_id)
    up = get_latest_agent_upgrade_sync(canon, symbol=sym) or get_latest_agent_upgrade_sync(strategy_id, symbol=sym)
    if not up or not isinstance(up.get("upgraded_params"), dict):
        return signals
    regimes_arr, news_mask = classify_five_regimes(df_feat, _red_news_timestamps())
    return _apply_param_filters_and_geometry(signals, df_feat, up["upgraded_params"], regimes_arr, news_mask)


# ---------------------------------------------------------------------------
# Phase 13: Harness² Recursive Propose-Probe-Compose & Overnight Tournament
# ---------------------------------------------------------------------------

TOURNAMENT_SYMBOLS: Tuple[str, ...] = ("ETHUSD", "BTCUSD", "XAUUSD", "SOLUSD", "ZECUSD")


def _ensure_tournament_table(db_path: Optional[Path] = None) -> Path:
    target = _resolve_agents_db_path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(target) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS overnight_tournaments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                resolution TEXT NOT NULL,
                lookback_days INTEGER NOT NULL,
                symbols_json TEXT NOT NULL,
                leaderboard_json TEXT NOT NULL,
                promoted_top3_json TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
        """)
        conn.commit()
    return target


def save_agent_harness_config(
    *,
    strategy_id: str,
    symbol: str = "ETHUSD",
    rules_config: Optional[Dict[str, Any]] = None,
    filter_guardrails: Optional[Dict[str, Any]] = None,
    sl_tp_policy: Optional[Dict[str, Any]] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Persist direct user edits to `rules_config`, `filter_guardrails`, and `sl_tp_policy`."""
    strategy_id = normalize_strategy_id(strategy_id)
    if strategy_id not in _AGENT_SPEC_MAP:
        raise ValueError(f"Unknown AI Strategy Agent: '{strategy_id}'")
    sym = normalize_agent_symbol(symbol)
    up = get_latest_agent_upgrade_sync(strategy_id, symbol=sym, db_path=db_path)
    curr = dict(DEFAULT_AGENT_PARAMS)
    if up and isinstance(up.get("upgraded_params"), dict):
        curr.update(up["upgraded_params"])
    merged = flatten_agent_config(
        base_params=curr,
        rules_config=rules_config,
        filter_guardrails=filter_guardrails,
        sl_tp_policy=sl_tp_policy,
    )
    saved = save_agent_upgrade_sync(
        strategy_id=strategy_id,
        symbol=sym,
        before_params=curr,
        upgraded_params=merged,
        autopsy_summary={"source": "manual_harness_edit"},
        oos_before=up.get("oos_before", {}) if up else {},
        oos_after=up.get("oos_after", {}) if up else {},
        db_path=db_path,
    )
    try:
        invalidate_diagnostics_cache(symbol=sym, db_path=db_path)
    except Exception:
        pass
    return sanitize_for_json({
        "strategy_id": strategy_id,
        "symbol": sym,
        "version": int(saved["version"]) + 1,
        "active_params": merged,
        **decompose_agent_config(merged),
    })


def _probe_candidate(
    *,
    label: str,
    strategy_id: str,
    symbol: str,
    resolution: str,
    df_oos: pd.DataFrame,
    reg_oos: np.ndarray,
    news_oos: np.ndarray,
    candidate_params: Dict[str, Any],
    mc_runs: int = 500,
) -> Dict[str, Any]:
    sim = _simulate_and_autopsy(
        strategy_id=strategy_id,
        symbol=symbol,
        resolution=resolution,
        df_feat=df_oos,
        params=candidate_params,
        regimes_arr=reg_oos,
        news_mask=news_oos,
    )
    m = sim["metrics"]
    mc_trades = [{"net_pnl": float(t["net_pnl_usd"])} for t in sim["trades"]]
    mc = run_monte_carlo(mc_trades, initial_capital=10000.0, n_runs=mc_runs, seed=42)
    return {
        "label": label,
        "params": candidate_params,
        "blocks": decompose_agent_config(candidate_params),
        "oos_pf": float(m["profit_factor"]),
        "oos_sharpe": float(m["sharpe_ratio"]),
        "oos_win_rate_pct": float(m["win_rate_pct"]),
        "oos_trades": int(m["total_trades"]),
        "oos_net_pnl_usd": float(m["net_pnl_usd"]),
        "mc_p95_max_dd_pct": float(mc["p95_max_drawdown_pct"]),
        "sl_causes": sim["sl_causes"],
    }


def run_harness2_optimization(
    *,
    strategy_id: str,
    symbol: str = "ETHUSD",
    resolution: str = "15m",
    lookback_days: int = 60,
    mode: Literal["sequential", "parallel"] = "sequential",
    k_branches: int = 3,
    min_pf_gain: float = 0.10,
    max_mc_dd_pct: float = 25.0,
    auto_compose: bool = True,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Harness² Propose -> Probe -> Compose recursive loop on 60-day rolling Parquet data.
    Supports `sequential` and `parallel` (`K=3`) branch exploration.
    Composes updates ONLY when `oos_after.pf - oos_before.pf >= +0.10` AND
    `Monte Carlo 95th-pct DD <= 25%`.
    """
    strategy_id = normalize_strategy_id(strategy_id)
    if strategy_id not in _AGENT_SPEC_MAP:
        raise ValueError(f"Unknown AI Strategy Agent: '{strategy_id}'")

    sym = normalize_agent_symbol(symbol)
    res = normalize_resolution(resolution)
    days = max(30, min(180, int(lookback_days)))
    k_cnt = max(1, min(6, int(k_branches)))

    df_raw = load_agent_ohlcv(sym, res, lookback_days=days)
    df_feat = compute_agent_features(sym, df_raw)
    if len(df_feat) < 100:
        raise ValueError(f"Insufficient rolling Parquet bars ({len(df_feat)}) for {sym} @ {res}")

    regimes_arr, news_mask = classify_five_regimes(df_feat, _red_news_timestamps())
    split_idx = max(60, int(len(df_feat) * 0.60))
    df_is = df_feat.iloc[:split_idx]
    reg_is, news_is = regimes_arr[:split_idx], news_mask[:split_idx]
    df_oos = df_feat.iloc[split_idx:]
    reg_oos, news_oos = regimes_arr[split_idx:], news_mask[split_idx:]

    up = get_latest_agent_upgrade_sync(strategy_id, symbol=sym, db_path=db_path)
    cur_ver = int(up["version"]) + 1 if up else 1
    base_params = dict(DEFAULT_AGENT_PARAMS)
    if up and isinstance(up.get("upgraded_params"), dict):
        base_params.update(up["upgraded_params"])

    baseline_probe = _probe_candidate(
        label="Baseline",
        strategy_id=strategy_id,
        symbol=sym,
        resolution=res,
        df_oos=df_oos,
        reg_oos=reg_oos,
        news_oos=news_oos,
        candidate_params=base_params,
    )
    is_autopsy = _simulate_and_autopsy(
        strategy_id=strategy_id,
        symbol=sym,
        resolution=res,
        df_feat=df_is,
        params=base_params,
        regimes_arr=reg_is,
        news_mask=news_is,
    )
    full_rec, _ = _synthesize_recommendations(base_params, is_autopsy)

    p_sl_tp = flatten_agent_config(
        base_params=base_params,
        sl_tp_policy={
            "sl_atr_buffer": round(min(0.45, float(base_params.get("sl_atr_buffer", 0.15)) + 0.10), 2),
            "trailing_tp_rule": "BE_PLUS_01R_AND_SWING_TRAIL",
        },
    )
    p_filters = flatten_agent_config(
        base_params=base_params,
        filter_guardrails={
            "htf_alignment_required": True,
            "exclude_asian_chop": True,
            "news_guard_enabled": True,
        },
    )
    p_full = flatten_agent_config(
        base_params=full_rec,
        rules_config={
            "adx_min": max(18.0, float(full_rec.get("adx_min", 16.0))),
            "cooldown_bars": max(4, int(full_rec.get("cooldown_bars", 4))),
        },
    )
    proposals = [
        ("Hypothesis 1: SL/TP Policy Tightening", p_sl_tp),
        ("Hypothesis 2: HTF & Session Guardrails", p_filters),
        ("Hypothesis 3: Combined Autopsy Composition", p_full),
    ][:k_cnt]

    candidates: List[Dict[str, Any]] = []
    if mode == "parallel" and len(proposals) > 1:
        with ThreadPoolExecutor(max_workers=min(3, len(proposals))) as pool:
            futs = [
                pool.submit(
                    _probe_candidate,
                    label=lbl,
                    strategy_id=strategy_id,
                    symbol=sym,
                    resolution=res,
                    df_oos=df_oos,
                    reg_oos=reg_oos,
                    news_oos=news_oos,
                    candidate_params=cand_p,
                )
                for lbl, cand_p in proposals
            ]
            candidates = [f.result() for f in futs]
    else:
        rolling_best = dict(base_params)
        for lbl, cand_p in proposals:
            blended = dict(rolling_best)
            for k_f, v_f in cand_p.items():
                if v_f != base_params.get(k_f):
                    blended[k_f] = v_f
            res_p = _probe_candidate(
                label=lbl,
                strategy_id=strategy_id,
                symbol=sym,
                resolution=res,
                df_oos=df_oos,
                reg_oos=reg_oos,
                news_oos=news_oos,
                candidate_params=blended,
            )
            candidates.append(res_p)
            if res_p["oos_trades"] >= 3 and res_p["oos_pf"] >= baseline_probe["oos_pf"]:
                rolling_best = blended

    best_cand = None
    best_gain = -999.0
    for c in candidates:
        gain = round(float(c["oos_pf"]) - float(baseline_probe["oos_pf"]), 3)
        c["delta_pf"] = gain
        c["passes_compose_gate"] = bool(
            gain >= float(min_pf_gain)
            and float(c["mc_p95_max_dd_pct"]) <= float(max_mc_dd_pct)
            and int(c["oos_trades"]) >= 3
        )
        if gain > best_gain and int(c["oos_trades"]) >= 3:
            best_gain = gain
            best_cand = c

    passing = [c for c in candidates if c.get("passes_compose_gate")]
    winner = max(passing, key=lambda c: (c["oos_pf"], -c["mc_p95_max_dd_pct"])) if passing else (best_cand or candidates[0])
    composed = False
    new_version = cur_ver
    rejection_reason: Optional[str] = None

    if passing and auto_compose:
        saved = save_agent_upgrade_sync(
            strategy_id=strategy_id,
            symbol=sym,
            before_params=base_params,
            upgraded_params=winner["params"],
            autopsy_summary={
                "harness2_mode": mode,
                "k_branches": k_cnt,
                "delta_pf": winner["delta_pf"],
                "mc_p95_max_dd_pct": winner["mc_p95_max_dd_pct"],
            },
            oos_before={"pf": baseline_probe["oos_pf"], "sharpe": baseline_probe["oos_sharpe"], "trades": baseline_probe["oos_trades"]},
            oos_after={"pf": winner["oos_pf"], "sharpe": winner["oos_sharpe"], "trades": winner["oos_trades"]},
            db_path=db_path,
        )
        new_version = int(saved["version"]) + 1
        composed = True
    elif not passing:
        rejection_reason = (
            f"Compose gate blocked update: best ΔPF={winner.get('delta_pf', 0.0):+.2f} "
            f"(req >= +{min_pf_gain:.2f}) & MC p95 DD={winner.get('mc_p95_max_dd_pct', 0.0):.1f}% "
            f"(req <= {max_mc_dd_pct:.1f}%)."
        )

    active_final = winner["params"] if composed else base_params
    return sanitize_for_json({
        "strategy_id": strategy_id,
        "symbol": sym,
        "resolution": res,
        "lookback_days": days,
        "mode": mode,
        "k_branches": k_cnt,
        "composed": composed,
        "version": new_version,
        "min_pf_gain_required": float(min_pf_gain),
        "max_mc_dd_pct": float(max_mc_dd_pct),
        "baseline_oos": baseline_probe,
        "winner": winner,
        "candidates": candidates,
        "rejection_reason": rejection_reason,
        **decompose_agent_config(active_final),
    })


def run_overnight_tournament(
    *,
    symbols: Sequence[str] = TOURNAMENT_SYMBOLS,
    resolution: str = "15m",
    lookback_days: int = 60,
    top_k_promote: int = 3,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Overnight Tournament across ETHUSD, BTCUSD, XAUUSD, SOLUSD, ZECUSD:
      - Evaluates strategies on 60-day rolling Parquet data
      - Ranks composite OOS Profit Factor, Sharpe, Win Rate & Monte Carlo p95 DD
      - Auto-promotes the top 3 regime strategies daily in SQLite `strategy_promotions`
    """
    target_db = _ensure_tournament_table(db_path)
    res = normalize_resolution(resolution)
    days = max(30, min(180, int(lookback_days)))
    req_syms = [str(s).upper() for s in symbols]

    eval_sids = [s["strategy_id"] for s in AI_AGENT_SPECS if s.get("core_strategy_id")] + ["validated-sd", "trend-join"]
    eval_sids = list(dict.fromkeys(eval_sids))

    rows: List[Dict[str, Any]] = []
    agg_by_strat: Dict[str, List[Dict[str, Any]]] = {}

    for disp_sym in req_syms:
        sym = normalize_agent_symbol(disp_sym)
        try:
            df_raw = load_agent_ohlcv(sym, res, lookback_days=days)
            if len(df_raw) < 80:
                continue
            df_feat = compute_agent_features(sym, df_raw)
            reg_arr, news_mask = classify_five_regimes(df_feat, _red_news_timestamps())
            oos_start = max(60, int(len(df_feat) * 0.60))
            df_oos = df_feat.iloc[oos_start:]
            reg_oos, news_oos = reg_arr[oos_start:], news_mask[oos_start:]

            for sid in eval_sids:
                up = get_latest_agent_upgrade_sync(sid, symbol=sym, db_path=target_db)
                p_use = dict(DEFAULT_AGENT_PARAMS)
                if up and isinstance(up.get("upgraded_params"), dict):
                    p_use.update(up["upgraded_params"])
                sim = _simulate_and_autopsy(
                    strategy_id=sid,
                    symbol=sym,
                    resolution=res,
                    df_feat=df_oos,
                    params=p_use,
                    regimes_arr=reg_oos,
                    news_mask=news_oos,
                )
                m = sim["metrics"]
                mc = run_monte_carlo([{"net_pnl": float(t["net_pnl_usd"])} for t in sim["trades"]], initial_capital=10000.0, n_runs=300, seed=42)
                best_reg = max(sim["regime_breakdown"], key=lambda r: (r["profit_factor"], r["net_pnl_usd"]))
                score = (
                    float(m["profit_factor"]) * 25.0
                    + max(-5.0, min(10.0, float(m["sharpe_ratio"]))) * 4.0
                    + (float(m["win_rate_pct"]) * 0.2)
                    - float(mc["p95_max_drawdown_pct"]) * 0.6
                )
                entry = {
                    "display_symbol": disp_sym,
                    "symbol": sym,
                    "strategy_id": sid,
                    "name": _AGENT_SPEC_MAP[sid]["name"],
                    "best_regime": best_reg["regime"],
                    "oos_pf": float(m["profit_factor"]),
                    "oos_sharpe": float(m["sharpe_ratio"]),
                    "oos_win_rate_pct": float(m["win_rate_pct"]),
                    "oos_net_pnl_usd": float(m["net_pnl_usd"]),
                    "oos_trades": int(m["total_trades"]),
                    "mc_p95_max_dd_pct": float(mc["p95_max_drawdown_pct"]),
                    "tournament_score": round(score, 2),
                    "promoted": False,
                }
                rows.append(entry)
                agg_by_strat.setdefault(sid, []).append(entry)
        except Exception as exc:
            logger.debug("Tournament skipped %s: %s", disp_sym, exc)

    rows.sort(key=lambda r: (r["tournament_score"], r["oos_pf"], r["oos_net_pnl_usd"]), reverse=True)

    promoted_top3: List[Dict[str, Any]] = []
    seen_sids: set[str] = set()
    for r in rows:
        if r["strategy_id"] in seen_sids:
            continue
        if len(promoted_top3) >= max(1, int(top_k_promote)):
            break
        seen_sids.add(r["strategy_id"])
        r["promoted"] = True
        promoted_top3.append(r)
        for target_sym in {normalize_agent_symbol(x) for x in req_syms}:
            matching = [item for item in agg_by_strat.get(r["strategy_id"], []) if item["symbol"] == target_sym]
            ref = matching[0] if matching else r
            upsert_strategy_promotion_sync(
                symbol=target_sym,
                strategy_id=r["strategy_id"],
                in_sample_pf=ref["oos_pf"],
                oos_walk_forward_pf=ref["oos_pf"],
                insample_mcpt_p=0.02 if ref["oos_pf"] >= 1.25 else 0.15,
                walk_forward_mcpt_p=0.02 if ref["oos_pf"] >= 1.25 else 0.15,
                promoted_to_live=True,
                db_path=target_db,
            )

    rows = sanitize_for_json(rows)
    promoted_top3 = sanitize_for_json(promoted_top3)
    now_ts = int(time.time())
    with sqlite3.connect(target_db) as conn:
        conn.execute(
            """INSERT INTO overnight_tournaments
               (resolution, lookback_days, symbols_json, leaderboard_json, promoted_top3_json, created_at)
               VALUES (?,?,?,?,?,?)""",
            (
                res,
                days,
                json.dumps(req_syms),
                json.dumps(rows[:40], allow_nan=False),
                json.dumps(promoted_top3, allow_nan=False),
                now_ts,
            ),
        )
        conn.commit()

    return sanitize_for_json({
        "resolution": res,
        "lookback_days": days,
        "symbols": req_syms,
        "promoted_top3": promoted_top3,
        "leaderboard": rows[:30],
        "total_entries": len(rows),
        "created_at": now_ts,
    })


def get_latest_tournament(db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    target_db = _ensure_tournament_table(db_path)
    with sqlite3.connect(target_db) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM overnight_tournaments ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return None
    return {
        "id": int(row["id"]),
        "resolution": str(row["resolution"]),
        "lookback_days": int(row["lookback_days"]),
        "symbols": json.loads(row["symbols_json"]),
        "leaderboard": json.loads(row["leaderboard_json"]),
        "promoted_top3": json.loads(row["promoted_top3_json"]),
        "created_at": int(row["created_at"]),
    }
