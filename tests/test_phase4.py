"""
Quant Hydra — tests/test_phase4.py
====================================
Phase 4 Verification Test Suite:
    • RiskGatekeeper integer lot sizing, 1.0% risk cap, duplicate/max-pos blocks,
      and -3.0% daily loss kill-switch lockout
    • All 4 custom strategies (rp-strategy, tori-trades-trendline-strategy,
      brad-goh-market-structure, wyckoff-market-analysis) signals & overlays
    • PaperBroker full lifecycle: entry -> live tick MFE/MAE -> TP exit -> SQLite
      persistence -> Execution Funnel counts
    • Phase 4 FastAPI endpoints (/api/signals, /api/paper/*, /api/risk/kill-switch,
      /api/notifications/test)

Run with:
    pytest tests/test_phase4.py -v
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.features import compute_features
from core.storage import load_candles
from core.strategies import STRATEGY_NAMES, TradeSignal, get_strategy
from execution.paper_broker import PaperBroker
from risk.gatekeeper import RiskGatekeeper


# ---------------------------------------------------------------------------
# 1. RiskGatekeeper Deterministic Safety Tests
# ---------------------------------------------------------------------------

def test_risk_gatekeeper_sizing_and_guards(tmp_path: Path):
    db_file = tmp_path / "risk_test.db"
    gk = RiskGatekeeper(
        max_risk_per_trade_pct=1.0,
        daily_max_loss_pct=3.0,
        max_open_positions=3,
        min_rr_ratio=1.5,
        db_path=db_file,
    )

    sig_valid = TradeSignal(
        timestamp=int(time.time()),
        datetime="2026-11-29T10:00:00+00:00",
        side="LONG",
        entry_price=1600.0,
        stop_loss=1580.0,    # $20 price distance * 0.01 ETH = $0.20 risk / contract
        take_profit=1650.0,  # R:R = 2.5
        contracts=1,
        risk_reward=2.5,
        session="LONDON",
        reason="Test signal",
        strategy="rp-strategy",
    )

    # 1. Valid approval & integer sizing: 1% of $10,000 = $100 -> 100 / 0.20 = 500 contracts
    dec = gk.evaluate("ETHUSD", sig_valid, equity=10000.0, daily_pnl_usd=0.0, daily_start_equity=10000.0, open_positions=[])
    assert dec.approved is True
    assert isinstance(dec.contracts, int) and dec.contracts == 500
    assert dec.risk_usd <= 100.0

    # 2. Risk cap exceeded on tiny account ($10 account -> $0.10 budget < $0.20 per contract)
    dec_tiny = gk.evaluate("ETHUSD", sig_valid, equity=10.0, daily_pnl_usd=0.0, daily_start_equity=10.0, open_positions=[])
    assert dec_tiny.approved is False
    assert "RISK_CAP_EXCEEDED" in dec_tiny.reason

    # 3. Duplicate position block (same symbol + side)
    dec_dup = gk.evaluate(
        "ETHUSD",
        sig_valid,
        equity=10000.0,
        daily_pnl_usd=0.0,
        daily_start_equity=10000.0,
        open_positions=[{"symbol": "ETHUSD", "side": "LONG"}],
    )
    assert dec_dup.approved is False
    assert "DUPLICATE_POSITION" in dec_dup.reason

    # 4. Max open positions block (3 open)
    dec_max = gk.evaluate(
        "ETHUSD",
        sig_valid,
        equity=10000.0,
        daily_pnl_usd=0.0,
        daily_start_equity=10000.0,
        open_positions=[
            {"symbol": "BTCUSD", "side": "LONG"},
            {"symbol": "SOLUSD", "side": "SHORT"},
            {"symbol": "XRPUSD", "side": "LONG"},
        ],
    )
    assert dec_max.approved is False
    assert "MAX_OPEN_POSITIONS" in dec_max.reason

    # 5. Invalid low R:R block
    sig_bad_rr = TradeSignal(
        timestamp=int(time.time()),
        datetime="2026-11-29T10:00:00+00:00",
        side="LONG",
        entry_price=1600.0,
        stop_loss=1580.0,
        take_profit=1610.0,  # 0.5 R:R < 1.5
        contracts=1,
        risk_reward=0.5,
        session="LONDON",
        reason="Bad RR",
        strategy="rp-strategy",
    )
    dec_rr = gk.evaluate("ETHUSD", sig_bad_rr, equity=10000.0, daily_pnl_usd=0.0, daily_start_equity=10000.0, open_positions=[])
    assert dec_rr.approved is False
    assert "LOW_RR" in dec_rr.reason

    # 6. Daily loss kill-switch lockout (-3.5% <= -3.0%)
    dec_ks = gk.evaluate("ETHUSD", sig_valid, equity=9650.0, daily_pnl_usd=-350.0, daily_start_equity=10000.0, open_positions=[])
    assert dec_ks.approved is False
    assert "KILL_SWITCH_ACTIVE" in dec_ks.reason
    assert gk.kill_switch_engaged is True

    # Verify SQLite audit log persisted all decisions
    audit = gk.get_recent_audit(limit=20)
    assert len(audit) == 6
    assert audit[0]["status"] == "BLOCKED"


# ---------------------------------------------------------------------------
# 2. All 4 Custom Strategies (Signals + Overlays + Causality)
# ---------------------------------------------------------------------------

def test_all_four_strategies_signals_and_overlays():
    df = load_candles("ETHUSD", "15m")
    assert not df.empty
    df_feat = compute_features(df)

    expected = {
        "rp-strategy",
        "brad-goh-market-structure",
        "session-orb",
        "retracement_finder",
    }
    assert set(STRATEGY_NAMES) == expected

    for strat_name in STRATEGY_NAMES:
        strat = get_strategy(strat_name)
        sigs = strat.generate_signals(df_feat)
        assert len(sigs) > 0, f"{strat_name} generated 0 signals on 30d ETHUSD"

        for s in sigs:
            assert s.strategy == strat_name
            assert s.contracts >= 1 and isinstance(s.contracts, int)
            if s.side == "LONG":
                assert s.stop_loss < s.entry_price < s.take_profit
            else:
                assert s.take_profit < s.entry_price < s.stop_loss

        ov = strat.get_chart_overlays(df_feat)
        assert {"lines", "zones", "markers"}.issubset(ov.keys())
        assert (len(ov["lines"]) + len(ov["zones"]) + len(ov["markers"])) > 0


# ---------------------------------------------------------------------------
# 3. PaperBroker Full Lifecycle (Entry -> Tick Updates -> TP Exit -> SQLite)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_paper_broker_lifecycle(tmp_path: Path):
    db_file = tmp_path / "paper_test.db"
    broker = PaperBroker(initial_capital=10000.0, sl_mode="candle_close", db_path=db_file)
    broker.notifier.token = ""
    broker.notifier.chat_id = ""
    broker.running = True

    sig = TradeSignal(
        timestamp=int(time.time()),
        datetime="2026-11-29T10:15:00+00:00",
        side="LONG",
        entry_price=1600.0,
        stop_loss=1580.0,
        take_profit=1650.0,
        contracts=1,
        risk_reward=2.5,
        session="LONDON",
        reason="RP Bull Sweep",
        strategy="rp-strategy",
    )

    res = await broker.submit_signal("ETHUSD", sig)
    assert res["status"] == "filled"
    assert broker.execution_funnel == {"generated": 1, "approved": 1, "blocked": 0, "filled": 1}
    assert len(broker.get_open_positions()) == 1

    # Duplicate signal on same symbol+side (different timestamp) must be blocked by RiskGatekeeper
    sig_dup = TradeSignal(
        timestamp=sig.timestamp + 900,
        datetime="2026-11-29T10:30:00+00:00",
        side="LONG",
        entry_price=1605.0,
        stop_loss=1585.0,
        take_profit=1655.0,
        contracts=1,
        risk_reward=2.5,
        session="LONDON",
        reason="Duplicate LONG",
        strategy="rp-strategy",
    )
    res_dup = await broker.submit_signal("ETHUSD", sig_dup)
    assert res_dup["status"] == "blocked"
    assert broker.execution_funnel == {"generated": 2, "approved": 1, "blocked": 1, "filled": 1}

    # Live tick updates: adverse dip (MAE), favorable rally (MFE), then TP hit
    await broker.process_live_tick("ETHUSD", 1590.0)
    open_pos = broker.get_open_positions()[0]
    assert open_pos["mae_r"] > 0.0

    await broker.process_live_tick("ETHUSD", 1620.0)
    open_pos = broker.get_open_positions()[0]
    assert open_pos["mfe_r"] > 0.0
    assert open_pos["unrealized_pnl"] > 0.0

    # Hit Take-Profit (>= 1650.0)
    await broker.process_live_tick("ETHUSD", 1652.0)
    assert len(broker.get_open_positions()) == 0
    closed = broker.get_closed_trades()
    assert len(closed) == 1
    assert closed[0]["exit_reason"] == "TP_HIT"
    assert closed[0]["realized_pnl"] > 0.0
    assert broker.equity > 10000.0


# ---------------------------------------------------------------------------
# 4. FastAPI Multi-Strategy & Phase 4 Endpoints
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_phase4_api_endpoints():
    from api.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_sig = await client.get("/api/signals/ETHUSD?resolution=15m&strategy=all")
        assert r_sig.status_code == 200
        sig_data = r_sig.json()
        assert sig_data["strategy"] == "all"
        assert "strategy_overlays" in sig_data
        assert sig_data["summary"]["total_signals"] > 0

        r_st = await client.get("/api/paper/status")
        assert r_st.status_code == 200
        st = r_st.json()
        assert "execution_funnel" in st
        assert "open_positions" in st

        r_tog = await client.post("/api/paper/toggle", json={"strategy": "session-orb", "enabled": True})
        assert r_tog.status_code == 200
        assert r_tog.json()["enabled_strategies"]["session-orb"] is True

        r_ks = await client.post("/api/risk/kill-switch", json={"engaged": True, "reason": "Test", "close_all": False})
        assert r_ks.status_code == 200
        assert r_ks.json()["kill_switch_engaged"] is True

        r_ks_reset = await client.post("/api/risk/kill-switch", json={"engaged": False})
        assert r_ks_reset.status_code == 200
        assert r_ks_reset.json()["kill_switch_engaged"] is False

        r_tg = await client.post("/api/notifications/test")
        assert r_tg.status_code == 200
        assert "message" in r_tg.json()


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
