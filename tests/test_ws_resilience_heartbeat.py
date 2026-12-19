"""
Quant Hydra — WebSocket Heartbeat, Fast Backoff, 1s REST Bridge & Async Write Queue Tests
=======================================================================================
Verifies:
  1. Upstream `WebSocketCollector` sends explicit pings (15s default), enforces the 5s
     pong/data watchdog, tears down stalled sockets immediately, uses fast backoff
     `(0.3, 0.8, 1.5, 3.0)`, and invokes `on_connect` / `on_disconnect`.
  2. `_on_ws_disconnect` starts the 1s REST ticker fallback bridge cleanly (pushing live
     `rest_ticker` prices so forming candles never freeze) and `_on_ws_connect` stops
     it immediately while pushing a recovery heartbeat.
  3. `/ws/live/{symbol}/{resolution}` answers client `{"type": "ping", "ts": ...}` frames
     with structured `pong` telemetry, and `/api/health` + `POST /api/ws/reconnect` expose
     connection status, disconnect reason, and manual reset.
  4. Async write queue offloads and coalesces Research Lab ticks & SQLite writes off the
     main FastAPI asyncio event loop thread.
"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any, Dict, List

from fastapi.testclient import TestClient
import pytest

import api.main as api_main
from core.data_collector import (
    WebSocketCollector,
    _WS_HEARTBEAT_WATCHDOG_S,
    _WS_PING_INTERVAL_S,
    _WS_RECONNECT_BACKOFF_SEQ,
)


def test_ws_collector_defaults_and_heartbeat_watchdog_teardown():
    assert _WS_PING_INTERVAL_S == 15.0
    assert _WS_HEARTBEAT_WATCHDOG_S == 5.0
    assert _WS_RECONNECT_BACKOFF_SEQ == (0.3, 0.8, 1.5, 3.0)

    async def _run() -> None:
        col = WebSocketCollector(
            symbols=["ETHUSD"],
            resolutions=["15m"],
            ping_interval_s=0.05,
            watchdog_timeout_s=0.08,
        )

        closed_called = False
        ping_called = 0

        class _StalledWs:
            async def ping(self):
                nonlocal ping_called
                ping_called += 1
                # Never resolves -> simulates dropped TCP/stalled pong
                return asyncio.get_running_loop().create_future()

            async def close(self):
                nonlocal closed_called
                closed_called = True

        stalled_ws = _StalledWs()
        col._running = True
        col._ws = stalled_ws
        col._last_rx_mono = time.monotonic()

        await asyncio.wait_for(col._heartbeat_watchdog(stalled_ws), timeout=1.5)
        assert ping_called >= 1
        assert closed_called is True
        assert col.disconnect_reason is not None
        assert "Heartbeat watchdog timeout" in col.disconnect_reason

    asyncio.run(_run())


def test_rest_ticker_bridge_starts_on_disconnect_and_stops_on_reconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_fetch_ticker(sym: str) -> Dict[str, Any]:
        now_ms = int(time.time() * 1000)
        return {
            "symbol": sym.upper(),
            "mark_price": 2125.5,
            "close": 2125.5,
            "spot_price": 2125.2,
            "best_bid": 2125.4,
            "best_ask": 2125.6,
            "funding_rate": 0.0001,
            "open_interest": 100000.0,
            "timestamp": now_ms // 1000,
            "exchange_ts_ms": now_ms,
        }

    async def _noop_save_ticker(_t: Dict[str, Any]) -> None:
        return None

    class _DisconnectedCollector:
        is_connected = False

        async def ensure_subscription(self, *_args: Any, **_kwargs: Any) -> None:
            return None

    monkeypatch.setattr(api_main, "fetch_ticker", _fake_fetch_ticker)
    monkeypatch.setattr(api_main, "save_ticker_snapshot", _noop_save_ticker)
    monkeypatch.setattr(api_main, "_ws_collector", _DisconnectedCollector())

    async def _run() -> None:
        sub_q: asyncio.Queue = asyncio.Queue(maxsize=16)
        api_main._live_ws_subscribers["ETHUSD"] = {sub_q}
        try:
            await api_main._on_ws_disconnect("Simulated upstream drop")
            assert api_main._state["upstream_ws_connected"] is False
            assert api_main._state["ws_disconnect_reason"] == "Simulated upstream drop"
            assert api_main._state["rest_bridge_active"] is True

            # Wait briefly for REST bridge first poll iteration
            events: List[Dict[str, Any]] = []
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                ev = await asyncio.wait_for(sub_q.get(), timeout=1.0)
                events.append(ev)
                if ev.get("event") == "rest_ticker":
                    break

            assert any(e.get("event") == "rest_ticker" and e.get("tick_price") == 2125.5 for e in events)

            # Now simulate upstream WS reconnection -> bridge stops immediately + emits heartbeat
            await api_main._on_ws_connect()
            assert api_main._state["ws_connected"] is True
            assert api_main._state["upstream_ws_connected"] is True
            assert api_main._state["rest_bridge_active"] is False
            assert api_main._state["ws_disconnect_reason"] is None

            hb = await asyncio.wait_for(sub_q.get(), timeout=1.0)
            assert hb.get("event") == "heartbeat"
        finally:
            await api_main._stop_rest_bridge()
            api_main._live_ws_subscribers.pop("ETHUSD", None)

    asyncio.run(_run())


def test_ws_live_bidirectional_ping_pong_and_manual_reconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reconnect_reasons: List[str] = []

    class _DummyCollector:
        is_connected = True

        async def ensure_subscription(self, *_args: Any, **_kwargs: Any) -> None:
            return None

        async def force_reconnect(self, reason: str = "Manual reconnect") -> None:
            reconnect_reasons.append(reason)

    async def _fake_ensure() -> _DummyCollector:
        return _DummyCollector()

    async def _fake_cached_ticker(_sym: str, _df: Any) -> Dict[str, Any]:
        now_ms = int(time.time() * 1000)
        return {
            "symbol": "ETHUSD",
            "mark_price": 2050.0,
            "close": 2050.0,
            "exchange_ts_ms": now_ms,
        }

    monkeypatch.setattr(api_main, "_ensure_ws_collector", _fake_ensure)
    monkeypatch.setattr(api_main, "_ws_collector", _DummyCollector())
    monkeypatch.setattr(api_main, "_get_cached_ticker", _fake_cached_ticker)
    monkeypatch.setattr(api_main, "_schedule_background_refresh", lambda *a, **k: None)

    client = TestClient(api_main.app)

    h_res = client.get("/api/health")
    assert h_res.status_code == 200
    h_json = h_res.json()
    assert h_json["status"] == "ok"
    assert "rest_bridge_active" in h_json
    assert "last_tick_ts_ms" in h_json

    rc_res = client.post("/api/ws/reconnect?symbol=ETHUSD&resolution=15m")
    assert rc_res.status_code == 200
    assert rc_res.json()["status"] == "reconnecting"
    assert reconnect_reasons == ["Manual click-to-reconnect"]

    with client.websocket_connect("/ws/live/ETHUSD/15m") as ws:
        first_tick = ws.receive_json()
        assert first_tick["type"] == "tick"
        assert first_tick["ws_connected"] is True

        ping_ts = int(time.time() * 1000)
        ws.send_json({"type": "ping", "ts": ping_ts})

        pong_frame: Dict[str, Any] = {}
        for _ in range(5):
            msg = ws.receive_json()
            if msg.get("type") == "pong":
                pong_frame = msg
                break
        assert pong_frame.get("type") == "pong"
        assert pong_frame.get("ts") == ping_ts
        assert pong_frame.get("ws_connected") is True
        assert "server_ts_ms" in pong_frame


def test_async_write_queue_executes_off_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.research_lab as rl

    observed_threads: List[int] = []
    seen_prices: List[float] = []

    def _fake_process_tick(_sym: str, px: float, _ex_sec: int) -> None:
        observed_threads.append(threading.get_ident())
        seen_prices.append(float(px))
        time.sleep(0.02)

    monkeypatch.setattr(rl, "process_live_tick_for_experiments", _fake_process_tick)

    async def _run() -> None:
        main_tid = threading.get_ident()
        api_main._ensure_write_worker()
        try:
            api_main._enqueue_research_tick("ETHUSD", 2000.1, 1797160000)
            api_main._enqueue_research_tick("ETHUSD", 2001.5, 1797160001)
            api_main._enqueue_research_tick("ETHUSD", 2002.9, 1797160002)

            ran_sync_fn: List[int] = []
            api_main._enqueue_disk_write(lambda: ran_sync_fn.append(threading.get_ident()))

            assert api_main._write_queue is not None
            await asyncio.wait_for(api_main._write_queue.join(), timeout=2.0)

            # Burst ticks coalesced onto background worker thread, never blocking main event loop
            assert len(seen_prices) >= 1
            assert seen_prices[-1] == 2002.9
            assert all(tid != main_tid for tid in observed_threads)
            assert len(ran_sync_fn) == 1 and ran_sync_fn[0] != main_tid
        finally:
            await api_main._stop_write_worker()

    asyncio.run(_run())
