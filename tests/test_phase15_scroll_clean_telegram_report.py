"""
Quant Hydra — Phase 15 Verification Suite
=========================================
Covers:
  1. `backend/telegram_notifier.py`: HTML escaping (`<`, `>`, `&`), `parse_mode='HTML'`,
     signal emoji template (`🟢 LONG`/`🔴 SHORT`, Entry/SL/TP1&TP2, Reason + Confluence, News),
     and trigger templates (`🔔 PRICE ALERT` / `⚡ CONFLUENCE ALERT`).
  2. `backend/daily_report.py`: 24h SQLite + Parquet aggregator, strategy root causes,
     AI Strategy Lab `v1 -> v2` upgrades, data health, actionable tips, 08:00 IST scheduler math,
     and FastAPI `/api/reports/daily-24h` + `/api/reports/daily-24h/send` endpoints.
  3. Complete removal of `Paper Trading Desk` tab/component & chart scroll-lock guarantees.
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

import httpx
import numpy as np
import pandas as pd
import pytest

from backend.daily_report import (
    IST_TZ,
    collect_24h_report_data,
    format_daily_report_html,
    generate_and_send_daily_report,
    has_sent_scheduled_report_today,
    record_backtest_activity_sync,
    record_live_signal_event_sync,
    seconds_until_next_8am_ist,
)
from backend.telegram_notifier import (
    TelegramNotifier,
    escape_html,
    format_signal_alert_html,
    format_trigger_alert_html,
)
from core.storage import (
    get_workspace_state_sync,
    init_db,
    record_decision_memory_sync,
    save_agent_upgrade_sync,
    save_workspace_state_sync,
)


def test_telegram_html_escaping_and_emoji_templates():
    escaped = escape_html("A < B & C > D")
    assert escaped == "A &lt; B &amp; C &gt; D"

    long_html = format_signal_alert_html(
        symbol="ETHUSD",
        resolution="15m",
        side="LONG",
        entry_price=2500.0,
        stop_loss=2475.0,
        take_profit=2575.0,
        strategy="rp-strategy",
        tp1_price=2550.0,
        tp2_price=2575.0,
        confluence_score=84.0,
        reason="Sweep <liquidity> | Fair Value Gap & OB",
        news_status="Clear — US CPI > 1h away & safe",
    )
    assert "🟢 LONG" in long_html
    assert "ETHUSD (15m)" in long_html
    assert "🎯 <b>Entry:</b>" in long_html
    assert "🛑 <b>SL:</b>" in long_html
    assert "💰 <b>TP1 &amp; TP2:</b>" in long_html
    assert "🧠 <b>Reason:</b> RP Liquidity Sweep &amp; ORB (Confluence 84%)" in long_html
    assert "📰 <b>Red Folder News:</b>" in long_html
    assert "&lt;liquidity&gt;" in long_html
    assert "&amp; OB" in long_html
    assert "|" not in long_html

    short_html = format_signal_alert_html(
        symbol="BTCUSD",
        resolution="1h",
        side="SHORT",
        entry_price=90000.0,
        stop_loss=91000.0,
        take_profit=87000.0,
        strategy="brad-goh-market-structure",
        confluence_score=78.0,
    )
    assert "🔴 SHORT" in short_html
    assert "BTCUSD (1h)" in short_html

    price_trigger = format_trigger_alert_html(
        symbol="ETHUSD",
        condition="CROSSING_UP",
        resolution="15m",
        trigger_price=2610.5,
        target_price=2610.0,
        description="Breakout above <resistance> & supply",
    )
    assert "🔔 <b>PRICE ALERT" in price_trigger
    assert "&lt;resistance&gt; &amp; supply" in price_trigger

    conf_trigger = format_trigger_alert_html(
        symbol="SOLUSD",
        condition="CONFLUENCE_75",
        resolution="15m",
        trigger_price=192.4,
        description="Confluence reached 78%",
    )
    assert "⚡ <b>CONFLUENCE ALERT" in conf_trigger


@pytest.mark.asyncio
async def test_telegram_notifier_sends_parse_mode_html(monkeypatch):
    captured: List[Dict[str, Any]] = []

    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

    class _FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url: str, json: Dict[str, Any]):
            captured.append({"url": url, "json": json})
            return _FakeResp()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)
    notifier = TelegramNotifier()
    notifier.token = "dummy-token"
    notifier.chat_id = "123456"
    notifier._init_token = "dummy-token"
    notifier._init_chat_id = "123456"

    res = await notifier.send_signal_alert(
        symbol="ETHUSD",
        resolution="15m",
        side="LONG",
        entry_price=2000.0,
        stop_loss=1980.0,
        take_profit=2060.0,
        confluence_score=81.0,
        news_status="✅ Clear",
    )
    assert res["sent"] is True
    assert res["parse_mode"] == "HTML"
    assert len(captured) == 1
    payload = captured[0]["json"]
    assert payload["parse_mode"] == "HTML"
    assert "🟢 LONG" in payload["text"]


@pytest.mark.asyncio
async def test_daily_report_24h_aggregator_and_ist_scheduler(tmp_path: Path):
    db_file = tmp_path / "daily_report_test.db"
    await init_db(db_path=db_file)
    data_dir = tmp_path / "parquet_vault"
    data_dir.mkdir(parents=True, exist_ok=True)

    now_ts = 1_796_256_000
    # Write 2 fresh parquet files
    idx = np.arange(now_ts - 900 * 9, now_ts + 1, 900, dtype=np.int64)
    df_p = pd.DataFrame(
        {
            "open": np.full(10, 2000.0),
            "high": np.full(10, 2010.0),
            "low": np.full(10, 1990.0),
            "close": np.full(10, 2005.0),
            "volume": np.full(10, 100.0),
        },
        index=idx,
    )
    df_p.to_parquet(data_dir / "ETHUSD_15m.parquet")
    df_p.to_parquet(data_dir / "BTCUSD_1h.parquet")

    # Seed recent 24h backtest + live decision memory + older (>24h) entry that should be excluded
    record_backtest_activity_sync(
        symbol="ETHUSD",
        resolution="15m",
        strategy="rp-strategy",
        total_trades=5,
        tp_hits=4,
        sl_hits=1,
        win_rate_pct=80.0,
        net_r=7.0,
        profit_factor=3.1,
        candles_analyzed=800,
        top_cause="NY Sweep Win",
        created_at=now_ts - 3600,
        db_path=db_file,
    )
    record_live_signal_event_sync(
        symbol="ETHUSD",
        resolution="15m",
        strategy="rp-strategy",
        side="LONG",
        entry_price=2000.0,
        stop_loss=1980.0,
        take_profit=2050.0,
        confluence_score=85.0,
        status="SENT",
        promoted_to_live=True,
        created_at=now_ts - 1800,
        db_path=db_file,
    )
    # Live SL outcome in Asian session (non-backtest source -> included)
    record_decision_memory_sync(
        symbol="BTCUSD",
        strategy="session-orb",
        session="ASIA",
        regime="Sideways",
        outcome="LOSS",
        r_multiple=-1.0,
        lesson_text="ASIAN_CHOP_TRAP",
        side="SHORT",
        net_pnl=-50.0,
        source="live",
        ts=now_ts - 7200,
        db_path=db_file,
    )
    # Old outcome (> 48h ago -> must be excluded from 24h totals)
    record_decision_memory_sync(
        symbol="SOLUSD",
        strategy="brad-goh-market-structure",
        session="NY_OVERLAP",
        regime="Uptrend",
        outcome="WIN",
        r_multiple=5.0,
        lesson_text="NY Sweep Win",
        source="live",
        ts=now_ts - 172_800,
        db_path=db_file,
    )
    save_agent_upgrade_sync(
        strategy_id="session-orb",
        symbol="BTCUSD",
        before_params={"min_hour_ist": 0},
        upgraded_params={"min_hour_ist": 13},
        autopsy_summary={"top_sl_cause": "ASIAN_CHOP_TRAP"},
        oos_before={"pf": 1.15},
        oos_after={"pf": 1.82},
        db_path=db_file,
    )
    # Manually backdate upgrade created_at to within [now_ts-86400, now_ts] for deterministic clock
    with sqlite3.connect(db_file) as conn:
        conn.execute("UPDATE ai_agent_upgrades SET created_at=?", (now_ts - 600,))
        conn.commit()

    rep = collect_24h_report_data(now_ts=now_ts, lookback_hours=24, db_path=db_file, data_dir=data_dir)
    ov = rep["overall"]
    assert ov["tp_hits"] == 4
    assert ov["sl_hits"] == 2
    assert ov["win_rate_pct"] == pytest.approx(66.7, abs=0.2)
    assert ov["net_r"] == pytest.approx(6.0, abs=0.05)
    assert ov["live_signals_count"] == 1
    assert ov["backtest_runs"] == 1

    strats = {s["strategy_id"]: s for s in rep["strategies"]}
    assert "rp-strategy" in strats
    assert "NY Sweep Win" in strats["rp-strategy"]["root_cause"]
    assert "session-orb" in strats
    assert "Asian Chop SL" in strats["session-orb"]["root_cause"]

    ai = rep["ai_lab"]
    assert ai["upgrades_count"] == 1
    assert ai["upgrades"][0]["transition"] == "v1 -> v2"
    assert ai["candles_analyzed"] >= 800

    assert rep["data_health"]["parquet_files"] == 2
    assert rep["data_health"]["status"] == "Healthy"
    assert 1 <= len(rep["tips"]) <= 2

    html_out = format_daily_report_html(rep)
    assert "Quant Hydra · 24h Daily Report" in html_out
    assert "TP Hits ✅: <b>4</b>" in html_out
    assert "v1 -&gt; v2" in html_out
    assert "NaN" not in html_out

    # Test 08:00 AM IST scheduler timing calculations
    dt_0715_ist = datetime(2026, 12, 2, 7, 15, 0, tzinfo=IST_TZ).astimezone(timezone.utc)
    assert seconds_until_next_8am_ist(dt_0715_ist) == pytest.approx(45 * 60, abs=1.0)
    dt_0900_ist = datetime(2026, 12, 2, 9, 0, 0, tzinfo=IST_TZ).astimezone(timezone.utc)
    assert seconds_until_next_8am_ist(dt_0900_ist) == pytest.approx(23 * 3600, abs=1.0)

    # Scheduled delivery checkpoint prevents duplicate same-day send
    notifier = TelegramNotifier()
    notifier.token = ""
    notifier.chat_id = ""
    await generate_and_send_daily_report(
        notifier=notifier,
        trigger_mode="scheduled",
        now_ts=now_ts,
        db_path=db_file,
        data_dir=data_dir,
    )
    day_key = datetime.fromtimestamp(now_ts, tz=IST_TZ).strftime("%Y-%m-%d")
    assert has_sent_scheduled_report_today(day_key, db_path=db_file) is True


@pytest.mark.asyncio
async def test_workspace_sanitizes_paper_tab_and_report_endpoints(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "ws_clean.db"
    saved = save_workspace_state_sync({"activeTab": "paper", "symbol": "ETHUSD"}, db_path=db_file)
    assert saved["state"]["activeTab"] == "workbench"
    loaded = get_workspace_state_sync(db_path=db_file)
    assert loaded["state"]["activeTab"] == "workbench"

    from api import main as api_main
    from api.main import app

    offline_bot = TelegramNotifier()
    offline_bot.token = ""
    offline_bot.chat_id = ""
    monkeypatch.setattr(api_main, "_telegram_notifier", offline_bot)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_get = await client.get("/api/reports/daily-24h")
        assert r_get.status_code == 200
        g_data = r_get.json()
        assert "report" in g_data and "html" in g_data
        json.dumps(g_data, allow_nan=False)

        r_send = await client.post("/api/reports/daily-24h/send")
        assert r_send.status_code == 200
        s_data = r_send.json()
        assert s_data["telegram"]["parse_mode"] == "HTML"
        assert "html" in s_data


def test_frontend_paper_desk_removed_and_scroll_lock_present():
    root = Path(__file__).resolve().parent.parent
    assert not (root / "frontend" / "src" / "components" / "PaperTradingDesk.tsx").exists()

    trading_ts = (root / "frontend" / "src" / "types" / "trading.ts").read_text(encoding="utf-8")
    assert "PaperTrade" not in trading_ts
    assert "PaperStatusResponse" not in trading_ts
    assert "'workbench' | 'features' | 'backtest' | 'ai-lab'" in trading_ts

    dash = (root / "frontend" / "src" / "components" / "Dashboard.tsx").read_text(encoding="utf-8")
    assert "Paper Trading Desk" not in dash
    assert "PaperTradingDesk" not in dash
    assert "scrollPosition < -2" in dash
    assert "shiftVisibleRangeOnNewBar: !pannedLeft" in dash
    assert "📨 Send 24h Report to Telegram" in dash

    css = (root / "frontend" / "src" / "app" / "globals.css").read_text(encoding="utf-8")
    assert ".qh-scroll-btn:hover + .qh-scroll-tooltip" in css
