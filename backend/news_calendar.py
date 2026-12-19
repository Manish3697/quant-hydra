"""
Quant Hydra — backend/news_calendar.py
======================================
Forex Factory "Red Folder" (High-Impact) Economic News Calendar Service.

Features:
  - Fetches weekly calendar feed from `https://nfs.faireconomy.media/ff_calendar_thisweek.json`
  - Enforces a strict 60-minute (3600s) thread-safe in-memory + disk cache so
    rate limits (429) or network blips never block chart or confluence requests.
  - Filters strictly for `High` impact ("Red Folder") events matching selected
    currencies (`USD` primary, plus optional `EUR`, `GBP`, `JPY`).
  - Converts all release times to IST (`UTC+05:30`) and evaluates the `±15 minute`
    high-impact danger window (`is_danger_window`).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import httpx

logger = logging.getLogger(__name__)

FF_CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
CACHE_TTL_SECONDS = 3600  # 60-minute cache
DANGER_WINDOW_MINUTES = 15.0
IST_TZ = timezone(timedelta(hours=5, minutes=30))
DEFAULT_CACHE_PATH = Path(__file__).resolve().parent.parent / "data" / "ff_calendar_cache.json"
SUPPORTED_CURRENCIES = ("USD", "EUR", "GBP", "JPY")

_CACHE_LOCK = threading.Lock()
_MEMORY_CACHE: Dict[str, Any] = {
    "fetched_at": 0.0,
    "raw_events": None,
}


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").strip().lower()).strip("_")[:48]


def _parse_ff_timestamp(raw_date: Any) -> Optional[int]:
    """Parse Forex Factory ISO-8601 date string into UTC Unix seconds."""
    if raw_date is None:
        return None
    if isinstance(raw_date, (int, float)):
        ts_val = int(raw_date)
        return ts_val if ts_val > 0 else None
    s = str(raw_date).strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.astimezone(timezone.utc).timestamp())
    except Exception:
        return None


def parse_red_folder_events(
    raw_events: Sequence[Dict[str, Any]],
    *,
    currencies: Sequence[str] = ("USD",),
    now_ts: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Filter raw Forex Factory JSON items to `High` impact ("Red Folder") events
    matching `currencies`, convert timestamps to IST (`UTC+5:30`), and flag `is_danger_window`.
    """
    cur_now = int(now_ts if now_ts is not None else time.time())
    allowed = {str(c).strip().upper() for c in currencies if str(c).strip()}
    if not allowed:
        allowed = {"USD"}

    parsed: List[Dict[str, Any]] = []
    seen_ids = set()

    for item in raw_events or []:
        if not isinstance(item, dict):
            continue
        impact = str(item.get("impact") or "").strip().lower()
        if impact != "high":
            continue
        ccy = str(item.get("country") or item.get("currency") or "").strip().upper()
        if ccy not in allowed:
            continue

        ts = _parse_ff_timestamp(item.get("date") or item.get("timestamp"))
        if ts is None:
            continue

        title = str(item.get("title") or "Economic Release").strip()
        ev_id = f"{ccy}_{ts}_{_slugify(title)}"
        if ev_id in seen_ids:
            continue
        seen_ids.add(ev_id)

        dt_ist = datetime.fromtimestamp(ts, tz=IST_TZ)
        minutes_until = round((float(ts) - float(cur_now)) / 60.0, 1)
        in_danger = (-DANGER_WINDOW_MINUTES <= minutes_until <= DANGER_WINDOW_MINUTES)

        parsed.append({
            "id": ev_id,
            "title": title,
            "currency": ccy,
            "impact": "High",
            "timestamp": ts,
            "ist_datetime": dt_ist.isoformat(),
            "ist_day": dt_ist.strftime("%a %d %b"),
            "ist_time_label": dt_ist.strftime("%H:%M IST"),
            "forecast": str(item.get("forecast") or "").strip(),
            "previous": str(item.get("previous") or "").strip(),
            "actual": str(item.get("actual") or "").strip(),
            "minutes_until": minutes_until,
            "is_danger_window": bool(in_danger),
        })

    parsed.sort(key=lambda e: (e["timestamp"], e["currency"], e["title"]))
    return parsed


def _default_fetch_raw(url: str = FF_CALENDAR_URL, timeout_s: float = 5.0) -> List[Dict[str, Any]]:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) QuantHydra/1.0",
        "Accept": "application/json,text/plain,*/*",
    }
    with httpx.Client(timeout=timeout_s, follow_redirects=True) as client:
        resp = client.get(url, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, list) else []


def _read_disk_cache(cache_path: Path) -> Optional[Dict[str, Any]]:
    try:
        if not cache_path.exists():
            return None
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        if isinstance(payload, dict) and isinstance(payload.get("raw_events"), list):
            return payload
    except Exception as exc:
        logger.debug("News disk cache read ignored: %s", exc)
    return None


def _write_disk_cache(cache_path: Path, fetched_at: float, raw_events: List[Dict[str, Any]]) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps({"fetched_at": float(fetched_at), "raw_events": raw_events}),
            encoding="utf-8",
        )
    except Exception as exc:
        logger.debug("News disk cache write skipped: %s", exc)


def reset_news_cache() -> None:
    """Clear in-memory calendar cache (useful for isolated unit tests)."""
    with _CACHE_LOCK:
        _MEMORY_CACHE["fetched_at"] = 0.0
        _MEMORY_CACHE["raw_events"] = None


def get_red_folder_calendar(
    *,
    currencies: Sequence[str] = ("USD",),
    now_ts: Optional[int] = None,
    cache_ttl_sec: int = CACHE_TTL_SECONDS,
    cache_path: Optional[Path] = None,
    fetcher: Optional[Callable[[], List[Dict[str, Any]]]] = None,
    raw_events_override: Optional[List[Dict[str, Any]]] = None,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """
    Retrieve Red Folder (High-impact) news calendar with 60-minute caching & offline fallback.
    Never raises on network/rate-limit failure.
    """
    cur_now = float(now_ts if now_ts is not None else time.time())
    cur_now_int = int(cur_now)
    c_path = cache_path or DEFAULT_CACHE_PATH
    use_global_mem = cache_path is None and raw_events_override is None

    raw_events: Optional[List[Dict[str, Any]]] = None
    fetched_at = 0.0
    source_status = "OFFLINE_FALLBACK"

    if raw_events_override is not None:
        raw_events = list(raw_events_override)
        fetched_at = cur_now
        source_status = "LIVE"
    else:
        with _CACHE_LOCK:
            if use_global_mem and not force_refresh and _MEMORY_CACHE["raw_events"] is not None:
                age = cur_now - float(_MEMORY_CACHE["fetched_at"])
                if 0.0 <= age < cache_ttl_sec:
                    raw_events = list(_MEMORY_CACHE["raw_events"])
                    fetched_at = float(_MEMORY_CACHE["fetched_at"])
                    source_status = "CACHED"

            if raw_events is None and not force_refresh:
                disk = _read_disk_cache(c_path)
                if disk is not None:
                    d_fetched = float(disk.get("fetched_at") or 0.0)
                    age = cur_now - d_fetched
                    if 0.0 <= age < cache_ttl_sec:
                        raw_events = list(disk["raw_events"])
                        fetched_at = d_fetched
                        source_status = "CACHED"
                        if use_global_mem:
                            _MEMORY_CACHE["fetched_at"] = d_fetched
                            _MEMORY_CACHE["raw_events"] = list(raw_events)

            if raw_events is None:
                fetch_fn = fetcher or _default_fetch_raw
                try:
                    fresh = fetch_fn()
                    if isinstance(fresh, list):
                        raw_events = fresh
                        fetched_at = cur_now
                        source_status = "LIVE"
                        if use_global_mem:
                            _MEMORY_CACHE["fetched_at"] = cur_now
                            _MEMORY_CACHE["raw_events"] = list(fresh)
                        _write_disk_cache(c_path, cur_now, list(fresh))
                except Exception as exc:
                    logger.warning("Forex Factory fetch failed (%s); falling back to cached/offline mode.", exc)
                    disk_stale = _read_disk_cache(c_path)
                    if disk_stale is not None:
                        raw_events = list(disk_stale["raw_events"])
                        fetched_at = float(disk_stale.get("fetched_at") or 0.0)
                        source_status = "STALE_CACHE_FALLBACK"
                    elif use_global_mem and _MEMORY_CACHE["raw_events"] is not None:
                        raw_events = list(_MEMORY_CACHE["raw_events"])
                        fetched_at = float(_MEMORY_CACHE["fetched_at"])
                        source_status = "STALE_CACHE_FALLBACK"
                    else:
                        raw_events = []
                        fetched_at = 0.0
                        source_status = "OFFLINE_FALLBACK"

    norm_currencies = [str(c).strip().upper() for c in currencies if str(c).strip()] or ["USD"]
    week_events = parse_red_folder_events(
        raw_events or [],
        currencies=norm_currencies,
        now_ts=cur_now_int,
    )

    danger_events = [e for e in week_events if e["is_danger_window"]]
    active_danger_event = danger_events[0] if danger_events else None
    upcoming_events = [e for e in week_events if float(e["minutes_until"]) >= -DANGER_WINDOW_MINUTES]
    future_events = [e for e in week_events if float(e["minutes_until"]) >= 0.0]
    next_event = active_danger_event or (future_events[0] if future_events else None)

    dt_now_ist = datetime.fromtimestamp(cur_now_int, tz=IST_TZ)
    cache_age = int(max(0.0, cur_now - fetched_at)) if fetched_at > 0 else 0

    return {
        "currencies": norm_currencies,
        "supported_currencies": list(SUPPORTED_CURRENCIES),
        "now_ts": cur_now_int,
        "now_ist": dt_now_ist.isoformat(),
        "cache_ttl_sec": int(cache_ttl_sec),
        "cache_age_sec": cache_age,
        "source_status": source_status,
        "is_danger_window": bool(danger_events),
        "active_danger_event": active_danger_event,
        "next_event": next_event,
        "upcoming_events": upcoming_events,
        "week_events": week_events,
        "count": len(week_events),
    }
