"""
Quant Hydra — tests/test_phase5_quant_models.py
===============================================
Verification Suite for:
    • Part 0: SQLite notification_checkpoints anti-burst deduplication & live alert formatting
    • Part 1: KronosProbabilisticForecaster (K-line tokenization + 60 paths x 12 horizon bars)
    • Part 2: MarketSwarmSimulator (5 cohorts x 20 micro-steps, squeeze score, funding extremes)
    • Part 3: AdversarialCommittee (Bull vs Bear debate, 3-tier risk sizing, decision_memory loop)
    • Part 4: Consensus-filtered BacktestEngine + /api/quant/consensus/{sym} + /api/telegram/test
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import pytest

ROOT = Path(__file__).parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtest.engine import BacktestConfig, BacktestEngine, drop_unclosed_last_candle
from core.features import compute_features
from core.quant_models import (
    AdversarialCommittee,
    KronosProbabilisticForecaster,
    MarketSwarmSimulator,
    evaluate_multi_model_consensus,
)
from core.storage import (
    get_notification_checkpoint,
    get_recent_decision_memory_sync,
    init_db,
    load_candles,
    record_decision_memory_sync,
    seed_notification_checkpoints_from_parquet,
)
from core.strategies import TradeSignal
from execution.notifier import LiveSignalNotifier
from execution.paper_broker import PaperBroker


class _MockTelegramBot:
    """In-memory spy bot verifying exact alert counts without external network traffic."""

    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.is_configured = True

    async def send_alert(
        self,
        event_type: str,
        title: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        self.calls.append({"event_type": event_type, "title": title, "details": details or {}})
        return {"configured": True, "sent": True, "message": "mocked"}


@pytest.mark.asyncio
async def test_notification_checkpoint_antispam_and_single_delivery(tmp_path: Path):
    db_file = tmp_path / "notif_test.db"
    await init_db(db_path=db_file)

    now_s = int(time.time())
    boot_ts = now_s
    last_closed = (now_s // 900) * 900 - 900

    # Seed from existing Parquet files cleanly
    seeded = await seed_notification_checkpoints_from_parquet(
        ["ETHUSD"],
        ["15m"],
        ["rp-strategy"],
        drop_unclosed_fn=drop_unclosed_last_candle,
        db_path=db_file,
    )
    assert "ETHUSD:15m" in seeded
    chk = await get_notification_checkpoint("ETHUSD", "15m", "rp-strategy", db_path=db_file)
    assert chk is not None and chk >= seeded["ETHUSD:15m"]

    df = load_candles("ETHUSD", "15m")
    df_closed, _ = drop_unclosed_last_candle(df, resolution="15m")
    df_feat = compute_features(df_closed.iloc[-200:])

    spy_bot = _MockTelegramBot()
    notifier = LiveSignalNotifier(bot=spy_bot, db_path=db_file)  # type: ignore[arg-type]

    # 1. Historical signal <= seeded checkpoint must NOT send
    old_sig = TradeSignal(
        timestamp=int(chk),
        datetime="2026-11-30T00:00:00+00:00",
        side="LONG",
        entry_price=1660.0,
        stop_loss=1640.0,
        take_profit=1710.0,
        contracts=1,
        risk_reward=2.5,
        session="LONDON",
        reason="Historical test",
        strategy="rp-strategy",
        alpha_score=78,
    )
    cons = evaluate_multi_model_consensus(
        symbol="ETHUSD",
        resolution="15m",
        strategy="rp-strategy",
        df_ohlcv=df_closed.iloc[-200:],
        df_feat=df_feat,
        signal=old_sig,
        db_path=db_file,
    )
    res_old = await notifier.notify_if_new(
        symbol="ETHUSD",
        resolution="15m",
        signal=old_sig,
        consensus=cons,
        server_boot_ts=boot_ts,
    )
    assert res_old["sent"] is False
    assert len(spy_bot.calls) == 0

    # 2. Brand-new closed bar strictly > checkpoint & >= boot_ts - 900 must send ONCE
    fresh_ts = max(int(chk) + 900, last_closed + 900)
    fresh_sig = TradeSignal(
        timestamp=fresh_ts,
        datetime="2026-11-30T14:00:00+00:00",
        side="LONG",
        entry_price=1665.0,
        stop_loss=1645.0,
        take_profit=1715.0,
        contracts=1,
        risk_reward=2.5,
        session="LONDON",
        reason="Fresh bar close breakout",
        strategy="rp-strategy",
        alpha_score=84,
    )
    res_new = await notifier.notify_if_new(
        symbol="ETHUSD",
        resolution="15m",
        signal=fresh_sig,
        consensus=cons,
        server_boot_ts=boot_ts,
    )
    assert res_new["sent"] is True
    assert len(spy_bot.calls) == 1
    details = spy_bot.calls[0]["details"]
    for key in ("Strategy", "Alpha Score", "Kronos P(TP)", "MiroFish Squeeze", "Bull / Bear", "Entry", "Stop-Loss", "Take-Profit"):
        assert key in details

    # 3. Duplicate call for the exact same closed bar must send 0 additional alerts
    res_dup = await notifier.notify_if_new(
        symbol="ETHUSD",
        resolution="15m",
        signal=fresh_sig,
        consensus=cons,
        server_boot_ts=boot_ts,
    )
    assert res_dup["sent"] is False
    assert len(spy_bot.calls) == 1


def test_kronos_probabilistic_forecaster_cone_and_speed():
    df = load_candles("ETHUSD", "15m")
    df_closed, _ = drop_unclosed_last_candle(df, resolution="15m")
    sample = df_closed.iloc[-200:]
    px = float(sample["close"].iloc[-1])

    forecaster = KronosProbabilisticForecaster(lookback=128, horizon=12, n_paths=60)
    res = forecaster.forecast(
        sample,
        side="LONG",
        stop_loss=px * 0.985,
        take_profit=px * 1.03,
        resolution_seconds=900,
    )
    assert len(res.p10_path) == 12
    assert len(res.p50_median_path) == 12
    assert len(res.p90_path) == 12
    assert len(res.horizon_timestamps) == 12
    for lo, mid, hi in zip(res.p10_path, res.p50_median_path, res.p90_path):
        assert lo <= mid <= hi
    assert 0.0 <= res.tp_before_sl_prob <= 1.0
    assert res.forecast_regime in ("Bullish Expansion", "Bearish Expansion", "Mean-Reverting Range")
    assert res.latency_ms < 100.0  # fast local vectorized execution


def test_mirofish_market_swarm_cohorts_and_funding_extremes():
    df = load_candles("ETHUSD", "15m")
    df_feat = compute_features(df.iloc[-180:])

    swarm = MarketSwarmSimulator(n_steps=20)
    res_pos_crowd = swarm.simulate(
        df_feat,
        ticker={"mark_price": float(df_feat["close"].iloc[-1]), "funding_rate": 0.06, "open_interest": 1_500_000},
    )
    res_neg_crowd = swarm.simulate(
        df_feat,
        ticker={"mark_price": float(df_feat["close"].iloc[-1]), "funding_rate": -0.06, "open_interest": 1_500_000},
    )
    assert -100 <= res_pos_crowd.squeeze_score <= 100
    assert -100 <= res_neg_crowd.squeeze_score <= 100
    # Extreme positive funding (crowded longs) creates lower/more-bearish squeeze score than extreme negative funding (crowded shorts)
    assert res_pos_crowd.squeeze_score < res_neg_crowd.squeeze_score
    assert len(res_pos_crowd.cohort_flows) == 5
    assert res_pos_crowd.nearest_liquidity_magnet > 0
    assert res_pos_crowd.swarm_thesis.endswith(".")


@pytest.mark.asyncio
async def test_adversarial_committee_memory_and_paper_settlement(tmp_path: Path):
    db_file = tmp_path / "memory_test.db"
    await init_db(db_path=db_file)

    df = load_candles("ETHUSD", "15m")
    df_feat = compute_features(df.iloc[-180:])
    curr_px = float(df_feat["close"].iloc[-1])
    sess = str(df_feat["session"].iloc[-1])
    adx = float(df_feat["adx_14"].iloc[-1])
    ema21 = float(df_feat["ema_21"].iloc[-1])
    ema50 = float(df_feat["ema_50"].iloc[-1])
    regime = "Uptrend" if adx >= 20 and ema21 > ema50 else "Downtrend" if adx >= 20 and ema21 < ema50 else "Sideways"

    # Seed 3 consecutive losses in exact same (session, regime)
    base_ts = int(time.time()) - 3600
    for k in range(3):
        record_decision_memory_sync(
            symbol="ETHUSD",
            strategy="rp-strategy",
            session=sess,
            regime=regime,
            outcome="LOSS",
            r_multiple=-1.0,
            lesson_text=f"Loss #{k+1} in {sess}/{regime}",
            ts=base_ts + k * 60,
            db_path=db_file,
        )

    sig = TradeSignal(
        timestamp=int(df_feat.index[-1]),
        datetime="2026-11-30T14:00:00+00:00",
        side="LONG",
        entry_price=curr_px,
        stop_loss=curr_px * 0.99,
        take_profit=curr_px * 1.025,
        contracts=1,
        risk_reward=2.5,
        session=sess,
        reason="Test debate",
        strategy="rp-strategy",
        alpha_score=70,
    )
    cons = evaluate_multi_model_consensus(
        symbol="ETHUSD",
        resolution="15m",
        strategy="rp-strategy",
        df_ohlcv=df.iloc[-180:],
        df_feat=df_feat,
        signal=sig,
        ticker={"mark_price": curr_px, "funding_rate": 0.05},  # extreme +0.05% funding adds Bear points
        drawdown_pct=5.5,  # triggers drawdown risk throttle (0.5x)
        db_path=db_file,
    )
    comm = cons["committee"]
    assert comm["memory_adjustment"] <= -10 and comm["memory_adjustment"] >= -15
    assert comm["committee_verdict"] in ("APPROVED", "REDUCED_SIZE", "VETOED")
    assert len(comm["bull_arguments"]) >= 1
    assert len(comm["bear_counter_arguments"]) >= 2
    assert comm["risk_tiers"]["aggressive"] == 0.50  # 1.00% halved by >=5% DD

    # Also verify PaperBroker.close_position writes a lesson into decision_memory
    broker = PaperBroker(initial_capital=10000.0, db_path=db_file)
    broker.notifier.token = ""
    broker.notifier.chat_id = ""
    order = await broker.place_manual_order(
        symbol="ETHUSD",
        side="LONG",
        lots=5,
        leverage=10.0,
        order_type="market",
        current_mark_price=2000.0,
    )
    await broker.close_position(int(order["position_id"]), exit_price=2040.0, exit_reason="TP_HIT")
    manual_lessons = get_recent_decision_memory_sync("ETHUSD", strategy="manual_delta_ticket", db_path=db_file)
    assert len(manual_lessons) == 1
    assert manual_lessons[0]["outcome"] == "WIN"


@pytest.mark.asyncio
async def test_consensus_backtest_filter_and_endpoints(tmp_path: Path):
    df = load_candles("ETHUSD", "15m")
    sub = df.iloc[-400:]

    cfg_raw = BacktestConfig(initial_capital=10000.0, strategy="rp-strategy", consensus_filter=False)
    cfg_ai = BacktestConfig(
        initial_capital=10000.0,
        strategy="rp-strategy",
        consensus_filter=True,
        memory_db_path=str(tmp_path / "bt_mem.db"),
    )
    res_raw = BacktestEngine(cfg_raw).run(sub, resolution="15m")
    res_ai = BacktestEngine(cfg_ai).run(sub, resolution="15m")
    assert res_ai.metrics["consensus_filter"] is True
    assert res_ai.metrics["consensus_evaluated"] >= 0
    assert res_ai.metrics["total_trades"] <= res_raw.metrics["total_trades"]

    from api.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_cons = await client.get("/api/quant/consensus/ETHUSD?resolution=15m&strategy=rp-strategy")
        assert r_cons.status_code == 200
        payload = r_cons.json()
        assert {"kronos", "swarm", "committee", "decision_memory"}.issubset(payload.keys())
        assert len(payload["kronos"]["p50_median_path"]) == 12
        assert -100 <= payload["swarm"]["squeeze_score"] <= 100
        assert payload["committee"]["committee_verdict"] in ("APPROVED", "REDUCED_SIZE", "VETOED")

        r_bt = await client.post(
            "/api/backtest/run",
            json={
                "symbol": "ETHUSD",
                "resolution": "15m",
                "strategy": "rp-strategy",
                "initial_capital": 1000.0,
                "leverage": 10,
                "consensus_filter": True,
                "include_validation": False,
            },
        )
        assert r_bt.status_code == 200
        assert r_bt.json()["metrics"]["consensus_filter"] is True

        r_tg = await client.post("/api/telegram/test")
        assert r_tg.status_code == 200
        assert "message" in r_tg.json()


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
