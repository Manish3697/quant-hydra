"""
Quant Hydra — Phase 14 Verification Suite
=========================================
Tests TradingView-style SQLite Price & Indicator Alert Engine (`backend/alerts.py`)
and FastAPI REST + WebSocket alert contracts (`api/main.py`):
  1. SQLite persistence across AlertEngine restarts
  2. Conditions: Crossing, Crossing Up, Crossing Down, RP Sweep, Confluence >= 75%
  3. One-shot firing, duplicate prevention, Re-Arm lifecycle, Delete lifecycle
  4. FastAPI GET/POST/rearm/DELETE `/api/alerts` endpoints & NaN-free JSON safety
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.alerts import AlertEngine, normalize_condition


def test_sqlite_alert_engine_all_conditions_and_persistence(tmp_path: Path):
    db_file = tmp_path / "alerts_test.db"
    eng = AlertEngine(db_path=db_file)

    assert normalize_condition("Crossing") == "CROSSING"
    assert normalize_condition("Crossing Up") == "CROSSING_UP"
    assert normalize_condition("Crossing Down") == "CROSSING_DOWN"
    assert normalize_condition("RP Sweep") == "RP_SWEEP"
    assert normalize_condition("Confluence >= 75%") == "CONFLUENCE_75"

    with pytest.raises(ValueError):
        eng.create_alert(symbol="ETHUSD", condition="CROSSING", target_price=-10.0)

    a_up = eng.create_alert(
        symbol="ETHUSD",
        resolution="15m",
        condition="Crossing Up",
        target_price=2500.0,
        current_price=2480.0,
        color="#FF9800",
    )
    a_down = eng.create_alert(
        symbol="ETHUSD",
        resolution="15m",
        condition="Crossing Down",
        target_price=2450.0,
        current_price=2480.0,
        color="#FF9800",
    )
    a_rp = eng.create_alert(
        symbol="ETHUSD",
        resolution="15m",
        condition="RP Sweep",
        color="#2962FF",
    )
    a_conf = eng.create_alert(
        symbol="ETHUSD",
        resolution="15m",
        condition="Confluence >= 75%",
        color="#2962FF",
    )
    assert a_up["color"] == "#FF9800"
    assert a_conf["color"] == "#2962FF"

    # Persist across fresh AlertEngine instance reading same SQLite DB
    eng_restarted = AlertEngine(db_path=db_file)
    all_alerts = eng_restarted.list_alerts(symbol="ETHUSD")
    assert len(all_alerts) == 4

    # Neutral tick (no crossings, confluence 74.9% < 75%) -> 0 triggers
    fired0 = eng_restarted.evaluate_live_tick(
        symbol="ETHUSD",
        live_price=2490.0,
        resolution="15m",
        rp_sweep_active=False,
        confluence_pct=74.9,
    )
    assert fired0 == []

    # Crossing Up >= 2500 + RP Sweep active -> fires exactly a_up & a_rp once
    fired1 = eng_restarted.evaluate_live_tick(
        symbol="ETHUSD",
        live_price=2502.5,
        resolution="15m",
        rp_sweep_active=True,
        confluence_pct=72.0,
    )
    fired_ids_1 = {a["id"] for a in fired1}
    assert fired_ids_1 == {a_up["id"], a_rp["id"]}

    # Repeat tick above 2500 must NOT double-trigger already triggered alerts
    fired2 = eng_restarted.evaluate_live_tick(
        symbol="ETHUSD",
        live_price=2505.0,
        resolution="15m",
        rp_sweep_active=True,
        confluence_pct=70.0,
    )
    assert fired2 == []

    # Drop below 2450 + Confluence >= 75% -> triggers a_down and a_conf
    fired3 = eng_restarted.evaluate_live_tick(
        symbol="ETHUSD",
        live_price=2448.0,
        resolution="15m",
        rp_sweep_active=False,
        confluence_pct=78.4,
    )
    assert {a["id"] for a in fired3} == {a_down["id"], a_conf["id"]}

    # Re-arm Crossing Up alert and verify Crossing trigger across boundary
    rearmed = eng_restarted.rearm_alert(a_up["id"], current_price=2495.0)
    assert rearmed is not None and rearmed["active"] is True and rearmed["triggered"] is False
    fired4 = eng_restarted.evaluate_live_tick(symbol="ETHUSD", live_price=2501.0)
    assert [a["id"] for a in fired4] == [a_up["id"]]

    assert eng_restarted.delete_alert(a_down["id"]) is True
    assert len(eng_restarted.list_alerts(symbol="ETHUSD")) == 3


@pytest.mark.asyncio
async def test_fastapi_alerts_crud_endpoints(tmp_path: Path, monkeypatch):
    from api import main as api_main

    db_file = tmp_path / "api_alerts.db"
    eng = AlertEngine(db_path=db_file)
    monkeypatch.setattr(api_main, "_alert_engine", eng)

    transport = httpx.ASGITransport(app=api_main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_post = await client.post(
            "/api/alerts",
            json={
                "symbol": "BTCUSD",
                "resolution": "15m",
                "condition": "CROSSING_UP",
                "target_price": 75000.0,
                "current_price": 74000.0,
                "message": "BTC breakout alert",
                "color": "#FF9800",
            },
        )
        assert r_post.status_code == 200
        created = r_post.json()["alert"]
        assert created["symbol"] == "BTCUSD"
        assert created["condition"] == "CROSSING_UP"
        json.dumps(created, allow_nan=False)

        r_ind = await client.post(
            "/api/alerts",
            json={
                "symbol": "BTCUSD",
                "resolution": "15m",
                "condition": "Confluence >= 75%",
            },
        )
        assert r_ind.status_code == 200
        assert r_ind.json()["alert"]["condition"] == "CONFLUENCE_75"

        r_bad = await client.post(
            "/api/alerts",
            json={"symbol": "BTCUSD", "condition": "CROSSING", "target_price": -5},
        )
        assert r_bad.status_code == 400

        r_list = await client.get("/api/alerts?symbol=BTCUSD")
        assert r_list.status_code == 200
        data = r_list.json()
        assert len(data["alerts"]) == 2
        assert data["active_count"] == 2

        r_rearm = await client.post(f"/api/alerts/{created['id']}/rearm", json={"current_price": 74200.0})
        assert r_rearm.status_code == 200
        assert r_rearm.json()["alert"]["active"] is True

        r_del = await client.delete(f"/api/alerts/{created['id']}")
        assert r_del.status_code == 200
        assert r_del.json()["deleted"] is True

        r_after = await client.get("/api/alerts?symbol=BTCUSD")
        assert len(r_after.json()["alerts"]) == 1
