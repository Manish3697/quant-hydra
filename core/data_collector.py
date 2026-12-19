"""
Quant Hydra — core/data_collector.py
=====================================
Public REST + Async WebSocket data collector for Delta Exchange India.

REST  : GET /v2/history/candles  → historical OHLCV
        GET /v2/tickers/{symbol} → live mark price, funding rate, OI, quotes

WS    : wss://socket.india.delta.exchange
        subscriptions: v2/ticker, ob_l1, candlestick_{resolution}
        Auto-reconnect with exponential back-off + dynamic channel subscriptions.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import httpx
import pandas as pd
import websockets
from websockets.exceptions import ConnectionClosed

from core.config import cfg
from core.features import synthesize_deterministic_liquidations
from core.storage import load_candles, save_candles, save_enriched_candles

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
REST_BASE = cfg["exchange"]["rest_base_url"]
WS_URL = cfg["exchange"]["ws_url"]
COINGLASS_BASE = cfg["data"].get("coinglass_base_url", "https://open-api-v4.coinglass.com")
_RECONNECT_BASE = cfg["data"]["ws_reconnect_base_delay_s"]
_RECONNECT_MAX = cfg["data"]["ws_reconnect_max_delay_s"]
_WS_RECONNECT_BACKOFF_SEQ = (0.3, 0.8, 1.5, 3.0)
_WS_PING_INTERVAL_S = 15.0
_WS_HEARTBEAT_WATCHDOG_S = 5.0
_HTTP_TIMEOUT = httpx.Timeout(connect=3.0, read=5.0, write=5.0, pool=3.0)

RESOLUTION_SECONDS: Dict[str, int] = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14400,
    "6h": 21600,
    "1d": 86400,
}

SUPPORTED_SYMBOLS: List[str] = [
    item["symbol"] for item in cfg.get("symbols", {}).get("all", [])
] or ["ETHUSD", "BTCUSD", "XAUTUSD", "SOLUSD", "ZECUSD", "XRPUSD"]


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or val == "":
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


def _to_epoch_ms(raw_ts: Any) -> int:
    """Convert Delta timestamps (us / ms / s) cleanly to UTC epoch milliseconds."""
    now_ms = int(time.time() * 1000)
    if raw_ts is None or raw_ts == "":
        return now_ms
    try:
        val = int(float(raw_ts))
    except (TypeError, ValueError):
        return now_ms
    if val > 100_000_000_000_000:
        return val // 1000
    if val > 100_000_000_000:
        return val
    if val > 1_000_000_000:
        return val * 1000
    return now_ms


MAX_CLOCK_OFFSET_MS = 5000
_global_clock_offset_ms: int = 0
_has_global_clock_offset: bool = False


def clamp_clock_offset_ms(raw_offset_ms: Any) -> int:
    """Clamp server-exchange clock offset strictly within [-5000ms, +5000ms]."""
    try:
        val = int(round(float(raw_offset_ms)))
    except (TypeError, ValueError):
        return 0
    return max(-MAX_CLOCK_OFFSET_MS, min(MAX_CLOCK_OFFSET_MS, val))


def _to_epoch_sec(raw_ts: Any) -> int:
    """Normalize us / ms / s timestamps strictly to integer Unix seconds."""
    if raw_ts is None or raw_ts == "":
        return 0
    try:
        val = int(float(raw_ts))
    except (TypeError, ValueError):
        return 0
    if val <= 0:
        return 0
    if val > 100_000_000_000_000:
        return val // 1_000_000
    if val > 10_000_000_000:
        return val // 1000
    return val


def floor_bucket_sec(raw_ts: Any, step_s: int) -> int:
    """Compute strict floor-only candle open timestamp in integer Unix seconds."""
    sec = _to_epoch_sec(raw_ts)
    if sec <= 0 or step_s <= 0:
        return 0
    return (sec // step_s) * step_s


def update_synced_clock_offset_ms(
    ex_ts_ms: int,
    current_offset_ms: int = 0,
    initialized: bool = False,
) -> Tuple[int, bool]:
    """Clamp & smooth server-clock offset from an exchange millisecond timestamp."""
    if ex_ts_ms <= 1_000_000_000_000:
        return clamp_clock_offset_ms(current_offset_ms), initialized
    sample = clamp_clock_offset_ms(ex_ts_ms - int(time.time() * 1000))
    if not initialized:
        return sample, True
    blended = clamp_clock_offset_ms(current_offset_ms * 0.8 + sample * 0.2)
    return blended, True


def get_synced_now_sec(offset_ms: Optional[int] = None) -> int:
    """Current synced Unix second timestamp with offset strictly bounded to ±5000ms."""
    eff_offset = clamp_clock_offset_ms(
        _global_clock_offset_ms if offset_ms is None else offset_ms
    )
    return (int(time.time() * 1000) + eff_offset) // 1000


def get_current_active_bucket_sec(step_s: int, offset_ms: Optional[int] = None) -> int:
    """Return active timeframe candle-open timestamp from synced clock time."""
    if step_s <= 0:
        return 0
    return (get_synced_now_sec(offset_ms) // step_s) * step_s


def parse_ticker_payload(symbol: str, result: Dict[str, Any]) -> Dict[str, Any]:
    """
    Parse Delta Exchange India ticker object (REST /v2/tickers/{sym} or WS v2/ticker).
    """
    quotes = result.get("quotes") if isinstance(result.get("quotes"), dict) else {}
    best_bid = _safe_float(quotes.get("best_bid") or result.get("best_bid"))
    best_ask = _safe_float(quotes.get("best_ask") or result.get("best_ask"))
    open_interest = _safe_float(
        result.get("oi_contracts") or result.get("oi") or result.get("open_interest")
    )
    funding_rate = _safe_float(result.get("funding_rate"))
    mark_price = _safe_float(result.get("mark_price"))
    spot_price = _safe_float(result.get("spot_price"))
    volume_24h = _safe_float(result.get("volume"))
    last_close = _safe_float(result.get("close"), default=mark_price)
    ex_ms = _to_epoch_ms(result.get("timestamp"))
    global _global_clock_offset_ms, _has_global_clock_offset
    if result.get("timestamp"):
        _global_clock_offset_ms, _has_global_clock_offset = update_synced_clock_offset_ms(
            ex_ms, _global_clock_offset_ms, _has_global_clock_offset
        )

    return {
        "symbol": symbol,
        "mark_price": mark_price,
        "spot_price": spot_price,
        "volume": volume_24h,
        "volume_24h": volume_24h,
        "open_interest": open_interest,
        "funding_rate": funding_rate,
        "best_bid": best_bid,
        "best_ask": best_ask,
        "close": last_close,
        "timestamp": ex_ms // 1000,
        "exchange_ts_ms": ex_ms,
        "raw": result,
    }


def normalize_resolution(resolution: str) -> str:
    """Normalize UI timeframe aliases (e.g. '1D' -> '1d') to Delta REST format."""
    res = resolution.strip()
    if res == "1D":
        return "1d"
    return res.lower() if res.lower() in RESOLUTION_SECONDS else res


# ---------------------------------------------------------------------------
# REST helpers
# ---------------------------------------------------------------------------

async def fetch_candles(
    symbol: str,
    resolution: str,
    start_ts: int,
    end_ts: int,
    client: Optional[httpx.AsyncClient] = None,
) -> List[Dict[str, Any]]:
    """
    Fetch OHLCV candles from Delta Exchange India.
    """
    res = normalize_resolution(resolution)
    url = f"{REST_BASE}/v2/history/candles"
    params = {
        "symbol": symbol,
        "resolution": res,
        "start": start_ts,
        "end": end_ts,
    }

    _own_client = client is None
    if _own_client:
        client = httpx.AsyncClient(timeout=_HTTP_TIMEOUT)

    try:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        body = resp.json()

        if body.get("success") is False:
            raise ValueError(f"API error: {body}")

        step_s = RESOLUTION_SECONDS.get(res, 900)
        active_bucket = get_current_active_bucket_sec(step_s)
        raw_candles = body.get("result", []) or []
        candles: List[Dict[str, Any]] = []
        for bar in raw_candles:
            if not isinstance(bar, dict):
                continue
            bucket_ts = floor_bucket_sec(bar.get("time"), step_s)
            if bucket_ts <= 0 or bucket_ts > active_bucket:
                continue
            norm_bar = dict(bar)
            norm_bar["time"] = bucket_ts
            candles.append(norm_bar)

        logger.info(
            "Fetched %d candles for %s @ %s [%s → %s]",
            len(candles),
            symbol,
            res,
            datetime.fromtimestamp(start_ts, tz=timezone.utc).isoformat(),
            datetime.fromtimestamp(end_ts, tz=timezone.utc).isoformat(),
        )
        return candles

    finally:
        if _own_client:
            await client.aclose()


async def fetch_candles_range(
    symbol: str,
    resolution: str = "15m",
    days: int = 30,
) -> List[Dict[str, Any]]:
    """
    Fetch candles for the last `days` days, paginating if necessary
    (Delta caps responses to 2000 candles per request).
    """
    res = normalize_resolution(resolution)
    now = int(time.time())
    start = now - days * 86_400

    res_secs = RESOLUTION_SECONDS.get(res, 900)
    max_candles = 2000

    all_candles: List[Dict[str, Any]] = []

    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
        chunk_start = start
        while chunk_start < now:
            chunk_end = min(chunk_start + res_secs * max_candles, now)
            chunk = await fetch_candles(symbol, res, chunk_start, chunk_end, client)
            all_candles.extend(chunk)
            if not chunk or chunk_end >= now:
                break
            chunk_start = chunk_end + 1
            await asyncio.sleep(0.15)

    seen: set = set()
    unique: List[Dict[str, Any]] = []
    for c in all_candles:
        t = c.get("time")
        if t not in seen:
            seen.add(t)
            unique.append(c)

    unique.sort(key=lambda x: x["time"])
    logger.info("Total unique candles: %d", len(unique))
    return unique


async def sync_latest_candles(
    symbol: str,
    resolution: str = "15m",
    min_bars: int = 500,
) -> pd.DataFrame:
    """
    Ensure local Parquet has at least `min_bars` (where available) and is synced
    up to the current second from Delta Exchange India REST /v2/history/candles.
    """
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    res_secs = RESOLUTION_SECONDS.get(res, 900)
    now = int(time.time())

    existing = await asyncio.to_thread(load_candles, sym, res)

    if existing.empty or len(existing) < min_bars:
        # Fetch enough bars (plus buffer) to populate the requested window
        lookback_secs = min_bars * res_secs + res_secs * 10
        days = max(1, int((lookback_secs // 86_400) + 1))
        # For 1d or higher timeframes, ensure reasonable history
        if res == "1d":
            days = max(days, min_bars)
        start_ts = now - lookback_secs
    else:
        latest_ts = int(existing.index[-1])
        # Refresh from 2 bars before latest stored candle up to current second
        start_ts = max(0, latest_ts - res_secs * 2)

    try:
        all_fetched: List[Dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            chunk_start = start_ts
            while chunk_start < now:
                chunk_end = min(chunk_start + res_secs * 1900, now)
                chunk = await fetch_candles(sym, res, chunk_start, chunk_end, client)
                all_fetched.extend(chunk)
                if chunk_end >= now:
                    break
                chunk_start = chunk_end + 1
                await asyncio.sleep(0.1)

        if all_fetched:
            cutoff_ts = get_current_active_bucket_sec(res_secs) + res_secs
            safe_fetched = [
                c for c in all_fetched if 0 < _to_epoch_sec(c.get("time")) < cutoff_ts
            ]
            if safe_fetched:
                await asyncio.to_thread(save_candles, safe_fetched, sym, res)
    except Exception as exc:
        logger.warning("Failed to sync latest candles for %s @ %s: %s", sym, res, exc)

    return await asyncio.to_thread(load_candles, sym, res)


def _normalize_candle_sequence(candles: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deduplicate by integer Unix-second timestamp, keeping bars with real OHLCV range."""
    by_ts: Dict[int, Dict[str, Any]] = {}
    for raw in candles:
        if not isinstance(raw, dict):
            continue
        ts = _to_epoch_sec(raw.get("time"))
        if ts <= 0:
            continue
        bar = dict(raw)
        bar["time"] = ts
        bar["open"] = _safe_float(bar.get("open"))
        bar["high"] = _safe_float(bar.get("high"))
        bar["low"] = _safe_float(bar.get("low"))
        bar["close"] = _safe_float(bar.get("close"))
        bar["volume"] = _safe_float(bar.get("volume"))
        prev = by_ts.get(ts)
        if prev is None:
            by_ts[ts] = bar
        else:
            prev_real = (prev["high"] > prev["low"]) or (prev["volume"] > 0.0)
            curr_real = (bar["high"] > bar["low"]) or (bar["volume"] > 0.0)
            if curr_real and not prev_real:
                by_ts[ts] = bar
            elif curr_real == prev_real and not bar.get("synthetic"):
                by_ts[ts] = bar
    return [by_ts[t] for t in sorted(by_ts.keys())]


def detect_candle_gap_ranges(
    candles: Sequence[Dict[str, Any]],
    resolution: str = "15m",
    current_active_bucket_sec: Optional[int] = None,
) -> List[Tuple[int, int]]:
    """
    Detect missing closed-bar timestamp ranges `(gap_start, gap_end)` across sorted candles.
    Adjacent/overlapping gaps are merged cleanly for targeted historical re-fetch.
    """
    if not candles:
        return []
    res = normalize_resolution(resolution)
    step = RESOLUTION_SECONDS.get(res, 900)
    active_bucket = (
        int(current_active_bucket_sec)
        if current_active_bucket_sec is not None
        else get_current_active_bucket_sec(step)
    )
    ordered = _normalize_candle_sequence(candles)
    if len(ordered) < 2:
        return []

    raw_ranges: List[Tuple[int, int]] = []
    for i in range(1, len(ordered)):
        prev_t = int(ordered[i - 1]["time"])
        curr_t = int(ordered[i]["time"])
        if curr_t - prev_t <= step:
            continue
        first_missing = prev_t + step
        if first_missing >= active_bucket:
            continue
        upper_bound = min(curr_t, active_bucket)
        steps_missing = (upper_bound - prev_t - 1) // step
        if steps_missing < 1:
            continue
        last_missing = prev_t + steps_missing * step
        if raw_ranges and first_missing <= raw_ranges[-1][1] + step:
            prev_s, prev_e = raw_ranges[-1]
            raw_ranges[-1] = (prev_s, max(prev_e, last_missing))
        else:
            raw_ranges.append((first_missing, last_missing))
    return raw_ranges


def ensure_candle_continuity(
    candles: Sequence[Dict[str, Any]],
    resolution: str = "15m",
    current_active_bucket_sec: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Enforce strict ascending timestamp continuity on sorted OHLCV candles.
    Whenever `candles[i].time - candles[i-1].time > step`, every missing closed bar
    `missing_ts = prev_time + step (< current_active_bucket_sec)` is synthesized as
    a flat continuity candle (`o=h=l=c=prev.close`, `volume=0.0`, `synthetic=True`).
    """
    if not candles:
        return []
    res = normalize_resolution(resolution)
    step = RESOLUTION_SECONDS.get(res, 900)
    active_bucket = (
        int(current_active_bucket_sec)
        if current_active_bucket_sec is not None
        else get_current_active_bucket_sec(step)
    )
    ordered = _normalize_candle_sequence(candles)
    if not ordered:
        return []

    repaired: List[Dict[str, Any]] = [ordered[0]]
    for curr_bar in ordered[1:]:
        prev_bar = repaired[-1]
        prev_t = int(prev_bar["time"])
        curr_t = int(curr_bar["time"])
        while (curr_t - prev_t) > step:
            missing_ts = prev_t + step
            if missing_ts >= active_bucket:
                break
            prev_close = _safe_float(prev_bar.get("close"))
            synth_bar: Dict[str, Any] = {
                "time": missing_ts,
                "open": prev_close,
                "high": prev_close,
                "low": prev_close,
                "close": prev_close,
                "volume": 0.0,
                "synthetic": True,
            }
            repaired.append(synth_bar)
            prev_bar = synth_bar
            prev_t = missing_ts
        repaired.append(curr_bar)
    return repaired


async def recover_candle_gaps(
    symbol: str,
    resolution: str = "15m",
    gap_ranges: Optional[Sequence[Tuple[int, int]]] = None,
    max_ranges: int = 5,
    current_active_bucket_sec: Optional[int] = None,
) -> pd.DataFrame:
    """
    Attempt targeted historical re-fetch from Delta Exchange for missing gap ranges
    and persist any recovered bars into Parquet cache (`save_candles`).
    """
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    step = RESOLUTION_SECONDS.get(res, 900)
    ranges = list(gap_ranges or [])
    if not ranges:
        return load_candles(sym, res)

    active_bucket = (
        int(current_active_bucket_sec)
        if current_active_bucket_sec is not None
        else get_current_active_bucket_sec(step)
    )

    # Merge into a single bounded span if <= 1900 bars, otherwise query up to `max_ranges` slices
    min_start = min(s for s, _ in ranges)
    max_end = max(e for _, e in ranges)
    if (max_end - min_start) <= step * 1900:
        query_ranges: List[Tuple[int, int]] = [(min_start, max_end + step)]
    else:
        query_ranges = [(s, e + step) for s, e in ranges[-max_ranges:]]

    try:
        recovered: List[Dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            for g_start, g_end in query_ranges:
                chunk = await fetch_candles(sym, res, g_start, g_end, client=client)
                if chunk:
                    recovered.extend(chunk)
        if recovered:
            cutoff_ts = active_bucket + step
            safe_recovered = [
                c for c in recovered if 0 < _to_epoch_sec(c.get("time")) < cutoff_ts
            ]
            if safe_recovered:
                await asyncio.to_thread(save_candles, safe_recovered, sym, res)
    except Exception as exc:
        logger.debug("Targeted gap recovery skipped/offline for %s @ %s: %s", sym, res, exc)

    return await asyncio.to_thread(load_candles, sym, res)


async def sync_candles_gap_range(
    symbol: str,
    resolution: str = "15m",
    start_ts: Optional[int] = None,
    end_ts: Optional[int] = None,
) -> pd.DataFrame:
    """
    Synchronously backfill missing OHLCV candles across `[start_ts, end_ts]` from Delta REST
    and merge into local Parquet storage without blocking if offline.
    """
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    res_secs = RESOLUTION_SECONDS.get(res, 900)
    now = int(time.time())

    existing = await asyncio.to_thread(load_candles, sym, res)
    if start_ts is not None and int(start_ts) > 0:
        s_ts = max(0, int(start_ts) - res_secs)
    elif not existing.empty:
        s_ts = max(0, int(existing.index[-1]) - res_secs * 2)
    else:
        s_ts = max(0, now - res_secs * 120)

    e_ts = int(end_ts) if (end_ts is not None and int(end_ts) > s_ts) else (now + res_secs)

    try:
        all_fetched: List[Dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            chunk_start = s_ts
            while chunk_start < e_ts:
                chunk_end = min(chunk_start + res_secs * 1900, e_ts)
                chunk = await fetch_candles(sym, res, chunk_start, chunk_end, client)
                all_fetched.extend(chunk)
                if chunk_end >= e_ts:
                    break
                chunk_start = chunk_end + 1
                await asyncio.sleep(0.1)

        if all_fetched:
            cutoff_ts = get_current_active_bucket_sec(res_secs) + res_secs
            safe_fetched = [
                c for c in all_fetched if 0 < _to_epoch_sec(c.get("time")) < cutoff_ts
            ]
            if safe_fetched:
                await asyncio.to_thread(save_candles, safe_fetched, sym, res)
    except Exception as exc:
        logger.warning("Gap backfill failed for %s @ %s [%s..%s]: %s", sym, res, s_ts, e_ts, exc)

    return await asyncio.to_thread(load_candles, sym, res)


async def sync_multi_asset_history(
    days: int = 60,
    symbols: Optional[List[str]] = None,
    resolutions: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Fetch and deduplicate `days` (default 60; supports 45-90) of historical candles
    across all configured symbols (including ZECUSD) and resolutions (`15m`, `1h`, `1d`).
    """
    target_symbols = [s.upper() for s in (symbols or SUPPORTED_SYMBOLS)]
    target_resolutions = [normalize_resolution(r) for r in (resolutions or ["15m", "1h", "1d"])]
    summary: List[Dict[str, Any]] = []

    for sym in target_symbols:
        for res in target_resolutions:
            try:
                candles = await fetch_candles_range(sym, resolution=res, days=days)
                if candles:
                    path = await asyncio.to_thread(save_candles, candles, sym, res)
                    df = await asyncio.to_thread(load_candles, sym, res)
                    enr = await fetch_and_merge_liquidations(sym, res, df_ohlcv=df, save_parquet=True)
                    summary.append({
                        "symbol": sym,
                        "resolution": res,
                        "fetched": len(candles),
                        "stored_total": len(df),
                        "enriched_rows": len(enr),
                        "path": str(path),
                        "status": "ok",
                    })
                else:
                    summary.append({
                        "symbol": sym,
                        "resolution": res,
                        "fetched": 0,
                        "stored_total": len(load_candles(sym, res)),
                        "status": "empty",
                    })
            except Exception as exc:
                logger.warning("90d sync failed for %s @ %s: %s", sym, res, exc)
                summary.append({
                    "symbol": sym,
                    "resolution": res,
                    "fetched": 0,
                    "stored_total": 0,
                    "status": f"error: {exc}",
                })

    return {
        "days": days,
        "symbols": target_symbols,
        "resolutions": target_resolutions,
        "results": summary,
    }


# ---------------------------------------------------------------------------
# CoinGlass API v4 Derivatives + Synthetic Liquidation Fallback
# ---------------------------------------------------------------------------

_COINGLASS_COIN_MAP: Dict[str, str] = {
    "ETHUSD": "ETH",
    "BTCUSD": "BTC",
    "SOLUSD": "SOL",
    "ZECUSD": "ZEC",
    "XRPUSD": "XRP",
    "XAUTUSD": "XAUT",
}
_COINGLASS_CACHE: Dict[Tuple[str, str], Tuple[float, Any]] = {}
_COINGLASS_TTL_S = 300.0


def _coinglass_interval(res: str) -> str:
    r = normalize_resolution(res)
    if r in ("1d", "4h", "1h"):
        return r
    return "15m"


async def _coinglass_get(path: str, params: Dict[str, Any]) -> Optional[Any]:
    """Rate-limit & auth safe CoinGlass v4 REST GET helper (returns None on missing key / 429 / error)."""
    api_key = os.getenv("COINGLASS_API_KEY", "").strip()
    if not api_key:
        return None
    cache_key = (path, json.dumps(params, sort_keys=True))
    now_m = time.monotonic()
    cached = _COINGLASS_CACHE.get(cache_key)
    if cached and (now_m - cached[0]) < _COINGLASS_TTL_S:
        return cached[1]
    try:
        headers = {"CG-API-KEY": api_key, "accept": "application/json"}
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=3.0, read=5.0, write=5.0, pool=3.0)) as client:
            resp = await client.get(f"{COINGLASS_BASE}{path}", params=params, headers=headers)
            if resp.status_code in (401, 403, 404, 429):
                logger.info("CoinGlass %s unavailable (HTTP %s) — using deterministic fallback", path, resp.status_code)
                return None
            resp.raise_for_status()
            body = resp.json()
            data = body.get("data") if isinstance(body, dict) else None
            _COINGLASS_CACHE[cache_key] = (now_m, data)
            return data
    except Exception as exc:
        logger.debug("CoinGlass request skipped (%s): %s", path, exc)
        return None


async def fetch_coinglass_liquidation_history(
    symbol: str,
    resolution: str = "15m",
    limit: int = 500,
) -> pd.DataFrame:
    """
    Query CoinGlass API v4 `/api/futures/liquidation/aggregated-history` (or `/history`).
    Returns empty DataFrame gracefully when key is unset or symbol unsupported (e.g., XAUTUSD).
    """
    coin = _COINGLASS_COIN_MAP.get(symbol.upper())
    if not coin or coin == "XAUT":
        return pd.DataFrame()
    interval = _coinglass_interval(resolution)
    raw = await _coinglass_get(
        "/api/futures/liquidation/aggregated-history",
        {"symbol": coin, "interval": interval, "limit": min(1000, int(limit))},
    )
    if not raw:
        raw = await _coinglass_get(
            "/api/futures/liquidation/history",
            {"exchange": "Binance", "symbol": f"{coin}USDT", "interval": interval, "limit": min(1000, int(limit))},
        )
    if not raw or not isinstance(raw, list):
        return pd.DataFrame()

    rows: List[Dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        ts_raw = item.get("time") or item.get("t") or item.get("createTime") or 0
        ts = int(ts_raw // 1000) if int(ts_raw) > 10_000_000_000 else int(ts_raw)
        if ts <= 0:
            continue
        long_usd = _safe_float(item.get("long_liquidation_usd") or item.get("longLiquidationUsd") or item.get("buyVolUsd"))
        short_usd = _safe_float(item.get("short_liquidation_usd") or item.get("shortLiquidationUsd") or item.get("sellVolUsd"))
        rows.append({"time": ts, "liq_long_usd": long_usd, "liq_short_usd": short_usd})
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).drop_duplicates("time").set_index("time").sort_index()


async def fetch_coinglass_liquidation_heatmap(symbol: str) -> Dict[str, List[float]]:
    """Query CoinGlass `/api/futures/liquidation/heatmap/model2` for short/long cluster prices."""
    coin = _COINGLASS_COIN_MAP.get(symbol.upper())
    if not coin or coin == "XAUT":
        return {"prices": [], "intensities": []}
    raw = await _coinglass_get("/api/futures/liquidation/heatmap/model2", {"symbol": coin, "range": "24h"})
    if not isinstance(raw, dict):
        return {"prices": [], "intensities": []}
    y_axis = raw.get("y") or raw.get("prices") or []
    prices = [_safe_float(x) for x in y_axis if _safe_float(x) > 0]
    return {"prices": prices, "intensities": []}


def merge_ohlcv_with_liquidations(
    df_ohlcv: pd.DataFrame,
    liq_df: Optional[pd.DataFrame] = None,
    *,
    resolution: str = "15m",
    ticker: Optional[Dict[str, Any]] = None,
    heatmap: Optional[Dict[str, List[float]]] = None,
) -> pd.DataFrame:
    """
    Strictly backward-align OHLCV bars with liquidation & derivatives metrics
    using `pd.merge_asof(..., direction='backward')` so completed liquidation bars
    never peek into future price candles, filling gaps via causal synthetic fallback.
    """
    if df_ohlcv.empty:
        return df_ohlcv.copy()

    out = df_ohlcv.copy().sort_index()
    synth = synthesize_deterministic_liquidations(out, ticker=ticker)
    res_secs = RESOLUTION_SECONDS.get(normalize_resolution(resolution), 900)

    if liq_df is not None and not liq_df.empty:
        l_work = liq_df.sort_index().copy()
        l_df = pd.DataFrame(
            {
                "avail_time": l_work.index.to_numpy(dtype="int64") + res_secs,
                "cg_long": l_work["liq_long_usd"].to_numpy(dtype=float),
                "cg_short": l_work["liq_short_usd"].to_numpy(dtype=float),
            }
        ).sort_values("avail_time")
        base_df = pd.DataFrame({"bar_time": out.index.to_numpy(dtype="int64"), "_pos": range(len(out))}).sort_values("bar_time")
        merged = pd.merge_asof(
            base_df,
            l_df,
            left_on="bar_time",
            right_on="avail_time",
            direction="backward",
        ).sort_values("_pos")
        has_cg = (merged["cg_long"].notna() | merged["cg_short"].notna()).to_numpy()
        cg_l = merged["cg_long"].to_numpy(dtype=float)
        cg_s = merged["cg_short"].to_numpy(dtype=float)
        syn_l = synth["liq_long_usd"].to_numpy(dtype=float)
        syn_s = synth["liq_short_usd"].to_numpy(dtype=float)
        out["liq_long_usd"] = [float(cg_l[k]) if has_cg[k] and pd.notna(cg_l[k]) else float(syn_l[k]) for k in range(len(out))]
        out["liq_short_usd"] = [float(cg_s[k]) if has_cg[k] and pd.notna(cg_s[k]) else float(syn_s[k]) for k in range(len(out))]
        out["liq_source"] = ["COINGLASS_V4" if bool(f) else "SYNTHETIC_FALLBACK" for f in has_cg]
    else:
        out["liq_long_usd"] = synth["liq_long_usd"]
        out["liq_short_usd"] = synth["liq_short_usd"]
        out["liq_source"] = synth["liq_source"]

    out["nearest_short_liq_price"] = synth["nearest_short_liq_price"]
    out["nearest_long_liq_price"] = synth["nearest_long_liq_price"]

    hm_prices = (heatmap or {}).get("prices") or []
    if hm_prices:
        last_close = float(out["close"].iloc[-1])
        above = [p for p in hm_prices if p > last_close]
        below = [p for p in hm_prices if 0 < p < last_close]
        if above:
            out.iloc[-1, out.columns.get_loc("nearest_short_liq_price")] = round(min(above), 4)
        if below:
            out.iloc[-1, out.columns.get_loc("nearest_long_liq_price")] = round(max(below), 4)

    tkr = ticker or {}
    out["open_interest"] = float(tkr.get("open_interest") or 0.0)
    out["funding_rate"] = float(tkr.get("funding_rate") or 0.0)
    return out


async def fetch_and_merge_liquidations(
    symbol: str,
    resolution: str = "15m",
    df_ohlcv: Optional[pd.DataFrame] = None,
    save_parquet: bool = True,
) -> pd.DataFrame:
    """
    Fetch CoinGlass liquidation + heatmap + Delta OI/funding, fall back deterministically
    when key absent or unsupported, merge causally with OHLCV, and store Parquet under
    `data/parquet/{symbol}_{resolution}.parquet`.
    """
    sym = symbol.upper()
    res = normalize_resolution(resolution)
    base_df = df_ohlcv if (df_ohlcv is not None and not df_ohlcv.empty) else load_candles(sym, res)
    if base_df.empty:
        return base_df

    liq_df: Optional[pd.DataFrame] = None
    heatmap: Optional[Dict[str, List[float]]] = None
    ticker: Optional[Dict[str, Any]] = None
    try:
        liq_df, heatmap = await asyncio.gather(
            fetch_coinglass_liquidation_history(sym, res),
            fetch_coinglass_liquidation_heatmap(sym),
        )
    except Exception:
        liq_df, heatmap = None, None
    try:
        ticker = await fetch_ticker(sym)
    except Exception:
        ticker = None

    enriched = merge_ohlcv_with_liquidations(
        base_df,
        liq_df,
        resolution=res,
        ticker=ticker,
        heatmap=heatmap,
    )
    if save_parquet and not enriched.empty:
        save_enriched_candles(enriched, sym, res)
    return enriched


async def fetch_ticker(symbol: str) -> Dict[str, Any]:
    """
    Fetch live ticker for a symbol from Delta Exchange India.
    """
    sym = symbol.upper()
    url = f"{REST_BASE}/v2/tickers/{sym}"
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        body = resp.json()

    if body.get("success") is False:
        raise ValueError(f"Ticker API error: {body}")

    result = body.get("result", {})
    ticker = parse_ticker_payload(sym, result)
    logger.info(
        "Ticker %s: mark=%.2f bid=%.2f ask=%.2f fund=%.6f oi=%.0f",
        sym,
        ticker["mark_price"],
        ticker["best_bid"],
        ticker["best_ask"],
        ticker["funding_rate"],
        ticker["open_interest"],
    )
    return ticker


# ---------------------------------------------------------------------------
# WebSocket collector
# ---------------------------------------------------------------------------

class WebSocketCollector:
    """
    Persistent WebSocket connection to Delta Exchange India.
    Subscribes to v2/ticker, ob_l1, and candlestick_{resolution} channels.
    Auto-reconnects with exponential back-off and supports dynamic channel additions.
    """

    def __init__(
        self,
        symbols: Optional[List[str]] = None,
        resolutions: Optional[List[str]] = None,
        on_ticker=None,
        on_orderbook=None,
        on_candle=None,
        on_trade=None,
        on_connect=None,
        on_disconnect=None,
        ping_interval_s: float = _WS_PING_INTERVAL_S,
        watchdog_timeout_s: float = _WS_HEARTBEAT_WATCHDOG_S,
    ):
        self.symbols: Set[str] = {s.upper() for s in (symbols or [cfg["symbols"]["primary"]])}
        self.resolutions: Set[str] = {
            normalize_resolution(r) for r in (resolutions or [cfg["data"]["default_resolution"]])
        }
        self._subscribed_pairs: Set[Tuple[str, str]] = {
            (s, r) for s in self.symbols for r in self.resolutions
        }
        self.on_ticker = on_ticker          # async callback(symbol, normalized_ticker)
        self.on_orderbook = on_orderbook    # async callback(symbol, data)
        self.on_candle = on_candle          # async callback(symbol, resolution, candle)
        self.on_trade = on_trade            # async callback(symbol, trade_event)
        self.on_connect = on_connect        # optional async callback()
        self.on_disconnect = on_disconnect  # optional async callback(reason)
        self._ping_interval_s = max(0.05, float(ping_interval_s))
        self._watchdog_timeout_s = max(0.05, float(watchdog_timeout_s))
        self._running = False
        self._ws = None
        self._latest: Dict[str, Dict[str, Any]] = {}
        self._latest_candles: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self._clock_offset_ms: int = 0
        self._has_clock_offset: bool = False
        self._last_trade_ids: Dict[str, str] = {}
        self._lock = asyncio.Lock()
        self._last_rx_mono: float = 0.0
        self._last_rx_ts_ms: int = 0
        self._disconnect_reason: Optional[str] = None
        self._force_reconnect_evt: asyncio.Event = asyncio.Event()
        self._ping_task: Optional[asyncio.Task] = None

    # ------------------------------------------------------------------ #
    @property
    def latest_ticker(self) -> Dict[str, Dict[str, Any]]:
        return self._latest.copy()

    def get_latest_ticker(self, symbol: str) -> Optional[Dict[str, Any]]:
        return self._latest.get(symbol.upper())

    def get_latest_candle(self, symbol: str, resolution: str) -> Optional[Dict[str, Any]]:
        return self._latest_candles.get((symbol.upper(), normalize_resolution(resolution)))

    @property
    def is_connected(self) -> bool:
        return self._ws is not None

    @property
    def disconnect_reason(self) -> Optional[str]:
        return self._disconnect_reason

    @property
    def last_rx_ts_ms(self) -> int:
        return self._last_rx_ts_ms

    async def force_reconnect(self, reason: str = "Manual reconnect") -> None:
        """Immediately tear down the active upstream WS socket and wake the reconnect loop."""
        self._disconnect_reason = reason
        self._force_reconnect_evt.set()
        ws = self._ws
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass

    # ------------------------------------------------------------------ #
    def _build_channels_for_pair(self, sym: str, res: str) -> List[Dict[str, Any]]:
        return [
            {"name": "v2/ticker", "symbols": [sym]},
            {"name": "all_trades", "symbols": [sym]},
            {"name": "ob_l1", "symbols": [sym]},
            {"name": f"candlestick_{res}", "symbols": [sym]},
        ]

    def _build_subscriptions(self) -> List[Dict[str, Any]]:
        channels: List[Dict[str, Any]] = []
        seen_tickers: Set[str] = set()
        for sym, res in sorted(self._subscribed_pairs):
            if sym not in seen_tickers:
                channels.append({"name": "v2/ticker", "symbols": [sym]})
                channels.append({"name": "all_trades", "symbols": [sym]})
                channels.append({"name": "ob_l1", "symbols": [sym]})
                seen_tickers.add(sym)
            channels.append({"name": f"candlestick_{res}", "symbols": [sym]})
        return channels

    # ------------------------------------------------------------------ #
    async def ensure_subscription(self, symbol: str, resolution: str) -> None:
        """Dynamically subscribe to a symbol/resolution pair if not already active."""
        sym = symbol.upper()
        res = normalize_resolution(resolution)
        pair = (sym, res)

        async with self._lock:
            is_new_sym = sym not in self.symbols
            is_new_pair = pair not in self._subscribed_pairs
            if not is_new_pair:
                return

            self.symbols.add(sym)
            self.resolutions.add(res)
            self._subscribed_pairs.add(pair)

            if self._ws is not None:
                channels: List[Dict[str, Any]] = [
                    {"name": f"candlestick_{res}", "symbols": [sym]}
                ]
                if is_new_sym:
                    channels.append({"name": "v2/ticker", "symbols": [sym]})
                    channels.append({"name": "all_trades", "symbols": [sym]})
                    channels.append({"name": "ob_l1", "symbols": [sym]})
                payload = {"type": "subscribe", "payload": {"channels": channels}}
                try:
                    await self._ws.send(json.dumps(payload))
                    logger.info("WS dynamically subscribed: %s @ %s", sym, res)
                except Exception as exc:
                    logger.warning("WS dynamic subscribe failed: %s", exc)

    # ------------------------------------------------------------------ #
    async def _subscribe(self, ws) -> None:
        channels = self._build_subscriptions()
        if not channels:
            return
        payload = {
            "type": "subscribe",
            "payload": {"channels": channels},
        }
        await ws.send(json.dumps(payload))
        logger.info("WS subscribed pairs: %s", sorted(self._subscribed_pairs))

    # ------------------------------------------------------------------ #
    async def _handle_message(self, raw: str) -> None:
        self._last_rx_mono = time.monotonic()
        self._last_rx_ts_ms = int(time.time() * 1000)
        self._disconnect_reason = None
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            return

        msg_type = msg.get("type", "")
        sym = str(msg.get("symbol", "")).upper()

        if msg_type == "v2/ticker" and sym:
            parsed = parse_ticker_payload(sym, msg)
            ex_ms = int(parsed.get("exchange_ts_ms") or 0)
            if ex_ms > 1_000_000_000_000:
                self._clock_offset_ms, self._has_clock_offset = update_synced_clock_offset_ms(
                    ex_ms, self._clock_offset_ms, self._has_clock_offset
                )
            self._latest[sym] = parsed
            if self.on_ticker:
                await self.on_ticker(sym, parsed)

        elif msg_type == "all_trades" and sym:
            price = _safe_float(msg.get("price"))
            if price <= 0:
                return
            size = _safe_float(msg.get("size"))
            ex_ms = _to_epoch_ms(msg.get("timestamp"))
            if msg.get("timestamp") is not None:
                self._clock_offset_ms, self._has_clock_offset = update_synced_clock_offset_ms(
                    ex_ms, self._clock_offset_ms, self._has_clock_offset
                )
            synced_now_sec = get_synced_now_sec(self._clock_offset_ms)
            ex_sec = _to_epoch_sec(msg.get("timestamp")) if msg.get("timestamp") is not None else (ex_ms // 1000)
            if ex_sec <= 0:
                ex_sec = ex_ms // 1000
            if ex_sec > synced_now_sec + 10:
                # Reject corrupted future trade timestamps that exceed synced clock bounds
                return

            trade_id = str(msg.get("trade_id") or msg.get("id") or msg.get("sequence_no") or "").strip()
            prev_tid = self._last_trade_ids.get(sym, "")
            is_new_trade_id = bool(trade_id) and trade_id != prev_tid
            if trade_id:
                self._last_trade_ids[sym] = trade_id
            has_executed_trade = size > 0 or is_new_trade_id

            prev_tkr = self._latest.get(sym)
            if prev_tkr is None:
                self._latest[sym] = {
                    "symbol": sym,
                    "mark_price": price,
                    "spot_price": price,
                    "close": price,
                    "timestamp": ex_sec,
                    "exchange_ts_ms": ex_ms,
                }
            else:
                prev_tkr["close"] = price
                prev_tkr["last_price"] = price
                prev_tkr["timestamp"] = ex_sec
                prev_tkr["exchange_ts_ms"] = ex_ms

            for (c_sym, c_res), c_bar in list(self._latest_candles.items()):
                if c_sym != sym:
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
                    self._latest_candles[(c_sym, c_res)] = {
                        "time": bucket_ts,
                        "open": price,
                        "high": price,
                        "low": price,
                        "close": price,
                        "volume": max(0.0, size),
                        "exchange_ts_ms": ex_ms,
                    }

            if self.on_trade:
                await self.on_trade(
                    sym,
                    {
                        "symbol": sym,
                        "price": price,
                        "size": size,
                        "trade_id": trade_id,
                        "side": str(msg.get("buyer_role") or msg.get("side") or ""),
                        "exchange_ts_ms": ex_ms,
                    },
                )

        elif msg_type.startswith("candlestick_") and sym:
            res = normalize_resolution(msg.get("resolution") or msg_type.replace("candlestick_", ""))
            step_s = RESOLUTION_SECONDS.get(res, 900)
            raw_start = msg.get("candle_start_time") or msg.get("time") or 0
            bar_time = floor_bucket_sec(raw_start, step_s)
            if bar_time <= 0:
                return
            ex_ms = _to_epoch_ms(msg.get("timestamp"))
            if msg.get("timestamp") is not None:
                self._clock_offset_ms, self._has_clock_offset = update_synced_clock_offset_ms(
                    ex_ms, self._clock_offset_ms, self._has_clock_offset
                )
            synced_now_sec = get_synced_now_sec(self._clock_offset_ms)
            active_bucket = (synced_now_sec // step_s) * step_s
            if bar_time > active_bucket:
                # Reject future candlestick frames past the synced current bucket
                return

            prev_c = self._latest_candles.get((sym, res))
            if prev_c and bar_time < int(prev_c.get("time") or 0):
                return
            vol = _safe_float(msg.get("volume"))
            is_new_bar = prev_c is None or bar_time > int(prev_c.get("time") or 0)
            if is_new_bar and (synced_now_sec < bar_time or vol <= 0):
                return
            candle = {
                "time": bar_time,
                "open": _safe_float(msg.get("open")),
                "high": _safe_float(msg.get("high")),
                "low": _safe_float(msg.get("low")),
                "close": _safe_float(msg.get("close")),
                "volume": vol,
                "exchange_ts_ms": ex_ms,
            }
            self._latest_candles[(sym, res)] = candle
            if self.on_candle:
                await self.on_candle(sym, res, candle)

        elif msg_type in ("l1_ob", "ob_l1") and sym:
            # Update best bid/ask on cached ticker if available
            quotes = msg.get("quotes") if isinstance(msg.get("quotes"), dict) else msg
            bid = _safe_float(quotes.get("best_bid"))
            ask = _safe_float(quotes.get("best_ask"))
            if sym in self._latest:
                if bid > 0:
                    self._latest[sym]["best_bid"] = bid
                if ask > 0:
                    self._latest[sym]["best_ask"] = ask
            if self.on_orderbook:
                await self.on_orderbook(sym, msg)

        elif msg_type in ("subscriptions", "heartbeat", "pong"):
            pass

        else:
            logger.debug("WS unhandled type=%s sym=%s", msg_type, sym)

    # ------------------------------------------------------------------ #
    async def _heartbeat_watchdog(self, ws) -> None:
        """
        Send an explicit WebSocket ping frame every 15s and tear down the dead
        socket immediately if neither pong nor incoming data arrives within 5s.
        """
        while self._running and self._ws is ws:
            try:
                await asyncio.sleep(self._ping_interval_s)
            except asyncio.CancelledError:
                return
            if not self._running or self._ws is not ws:
                return
            ping_sent_mono = time.monotonic()
            rx_before_ping = self._last_rx_mono
            try:
                pong_waiter = ws.ping()
                if asyncio.iscoroutine(pong_waiter):
                    pong_waiter = await pong_waiter
                if pong_waiter is not None and hasattr(pong_waiter, "__await__"):
                    await asyncio.wait_for(pong_waiter, timeout=self._watchdog_timeout_s)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                # If fresh data arrived right after ping despite ping/pong hiccup, keep alive; otherwise tear down
                if self._last_rx_mono > rx_before_ping and self._last_rx_mono >= ping_sent_mono:
                    continue
                self._disconnect_reason = f"Heartbeat watchdog timeout ({self._watchdog_timeout_s:.1f}s): {exc}"
                logger.warning("Upstream WS heartbeat failed; tearing down socket: %s", self._disconnect_reason)
                try:
                    await ws.close()
                except Exception:
                    pass
                return

    # ------------------------------------------------------------------ #
    async def run(self) -> None:
        """Main loop — connects, subscribes, runs 15s/5s ping watchdog & fast backoff reconnect."""
        self._running = True
        attempt = 0

        while self._running:
            self._force_reconnect_evt.clear()
            if attempt > 0:
                delay = _WS_RECONNECT_BACKOFF_SEQ[min(attempt - 1, len(_WS_RECONNECT_BACKOFF_SEQ) - 1)]
                logger.warning("WS reconnecting in %.2fs (attempt %d)…", delay, attempt)
                try:
                    await asyncio.wait_for(self._force_reconnect_evt.wait(), timeout=delay)
                    self._force_reconnect_evt.clear()
                except asyncio.TimeoutError:
                    pass
                if not self._running:
                    break

            reason = "Connection closed"
            try:
                async with websockets.connect(
                    WS_URL,
                    open_timeout=5.0,
                    ping_interval=None,
                    ping_timeout=None,
                    close_timeout=2,
                ) as ws:
                    self._ws = ws
                    self._last_rx_mono = time.monotonic()
                    self._disconnect_reason = None
                    attempt = 0
                    logger.info("WS connected to %s", WS_URL)
                    await self._subscribe(ws)
                    if self.on_connect:
                        try:
                            await self.on_connect()
                        except Exception as cb_exc:
                            logger.debug("on_connect callback skipped: %s", cb_exc)

                    self._ping_task = asyncio.create_task(self._heartbeat_watchdog(ws))
                    try:
                        async for raw in ws:
                            if not self._running:
                                break
                            await self._handle_message(raw)
                    finally:
                        if self._ping_task and not self._ping_task.done():
                            self._ping_task.cancel()
                            try:
                                await self._ping_task
                            except asyncio.CancelledError:
                                pass
                        self._ping_task = None

            except ConnectionClosed as e:
                reason = self._disconnect_reason or f"WS connection closed ({e.code})"
                logger.warning("WS connection closed: %s", e)
            except Exception as e:
                reason = self._disconnect_reason or f"WS error: {e}"
                logger.error("WS error: %s", e)
            finally:
                self._ws = None
                if self._running:
                    self._disconnect_reason = reason
                    if self.on_disconnect:
                        try:
                            await self.on_disconnect(reason)
                        except Exception as cb_exc:
                            logger.debug("on_disconnect callback skipped: %s", cb_exc)
                    attempt += 1

        logger.info("WS collector stopped.")

    # ------------------------------------------------------------------ #
    async def stop(self) -> None:
        self._running = False
        self._force_reconnect_evt.set()
        if self._ping_task and not self._ping_task.done():
            self._ping_task.cancel()
        if self._ws:
            try:
                await self._ws.close()
            except Exception:
                pass
