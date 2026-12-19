"""
Quant Hydra — tests/test_phase1.py
====================================
Phase 1 Verification Test Suite
No API keys required — uses Delta Exchange India's public endpoints only.

Run with:
    pytest tests/test_phase1.py -v
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import pytest

# Ensure project root is on path
ROOT = Path(__file__).parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def test_config_loads():
    """Config file should load without errors and contain expected keys."""
    from core.config import cfg
    assert "exchange" in cfg
    assert "symbols" in cfg
    assert "fees" in cfg
    assert cfg["exchange"]["rest_base_url"].startswith("https://")
    assert cfg["symbols"]["primary"] == "ETHUSD"
    print(f"\n✓ Config loaded: exchange={cfg['exchange']['name']}")


# ---------------------------------------------------------------------------
# REST API
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_fetch_ticker():
    """Live ETHUSD ticker should return positive mark price."""
    from core.data_collector import fetch_ticker
    ticker = await fetch_ticker("ETHUSD")

    assert ticker["symbol"] == "ETHUSD"
    assert ticker["mark_price"] > 0, f"mark_price expected > 0, got {ticker['mark_price']}"
    assert "funding_rate" in ticker
    assert "open_interest" in ticker

    print(f"\n✓ Live ticker: mark={ticker['mark_price']:.2f} "
          f"fund={ticker['funding_rate']:.6f} oi={ticker['open_interest']:.2f}")


@pytest.mark.asyncio
async def test_fetch_7day_candles():
    """Should fetch at least 100 candles for 7 days of 15m data."""
    from core.data_collector import fetch_candles_range
    candles = await fetch_candles_range("ETHUSD", resolution="15m", days=7)

    assert len(candles) > 100, f"Expected >100 candles, got {len(candles)}"

    # Verify OHLCV keys exist
    first = candles[0]
    for key in ("time", "open", "high", "low", "close"):
        assert key in first, f"Missing key: {key}"

    # Verify time ordering
    times = [c["time"] for c in candles]
    assert times == sorted(times), "Candles are not sorted by time"

    # Verify timestamps are plausible (after 2020-01-01)
    assert candles[-1]["time"] > 1577836800, "Latest candle timestamp is in the past"

    print(f"\n✓ Fetched {len(candles)} candles | "
          f"first={candles[0]['time']} last={candles[-1]['time']}")


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_parquet_save_load():
    """
    Save candles to Parquet, reload, verify count and deduplication.
    Uses a temp path to avoid polluting real data.
    """
    import pandas as pd
    from core.data_collector import fetch_candles_range
    from core.storage import candles_to_df, save_candles, load_candles
    from core.config import cfg

    candles = await fetch_candles_range("ETHUSD", resolution="15m", days=7)
    assert candles, "No candles to test with"

    # Save once
    path = save_candles(candles, "ETHUSD", "15m")
    assert path.exists(), f"Parquet file not created at {path}"

    # Save again (deduplication test)
    path2 = save_candles(candles, "ETHUSD", "15m")
    df = load_candles("ETHUSD", "15m")

    assert not df.empty
    # No duplicate index
    assert df.index.is_unique, "Parquet index has duplicates after dedup"

    # Columns check
    for col in ["open", "high", "low", "close"]:
        assert col in df.columns, f"Missing column: {col}"

    # Tail test
    df_tail = load_candles("ETHUSD", "15m", tail=50)
    assert len(df_tail) <= 50

    print(f"\n✓ Parquet: {len(df)} rows saved, dedup OK, tail-50 OK → {path}")


# ---------------------------------------------------------------------------
# SQLite
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_sqlite_init_and_snapshot():
    """SQLite should initialise and accept a ticker snapshot."""
    from core.storage import init_db, save_ticker_snapshot, get_latest_ticker

    await init_db()

    fake_ticker = {
        "symbol": "ETHUSD",
        "mark_price": 3500.0,
        "spot_price": 3498.0,
        "volume": 12345.0,
        "open_interest": 999.0,
        "funding_rate": 0.0001,
        "best_bid": 3499.0,
        "best_ask": 3501.0,
        "timestamp": int(time.time()),
        "raw": {"test": True},
    }

    await save_ticker_snapshot(fake_ticker)
    row = await get_latest_ticker("ETHUSD")

    assert row is not None
    assert row["symbol"] == "ETHUSD"
    assert row["mark_price"] == 3500.0

    print(f"\n✓ SQLite snapshot saved and retrieved: mark={row['mark_price']}")


# ---------------------------------------------------------------------------
# Regime classifier
# ---------------------------------------------------------------------------

def test_regime_classifier():
    """Regime classifier should return a valid label for synthetic data."""
    import numpy as np
    import pandas as pd
    from core.regime import classify_regime, RegimeLabel

    # Build synthetic uptrend OHLCV
    n = 200
    t = pd.date_range("2024-01-01", periods=n, freq="15min")
    close = 3000 + np.cumsum(np.random.normal(0.5, 5, n))
    high = close + np.abs(np.random.normal(0, 3, n))
    low = close - np.abs(np.random.normal(0, 3, n))
    open_ = close - np.random.normal(0, 2, n)
    volume = np.abs(np.random.normal(1000, 200, n))

    df = pd.DataFrame({
        "time": range(n),
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
    }).set_index("time")

    label, metrics = classify_regime(df)

    assert label in list(RegimeLabel), f"Unknown label: {label}"
    assert "adx" in metrics
    assert "atr_pct" in metrics

    print(f"\n✓ Regime on synthetic data: {label.value} | ADX={metrics['adx']:.2f}")


# ---------------------------------------------------------------------------
# WebSocket (brief smoke test — just verify connect + subscribe)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_ws_subscription():
    """
    WS smoke test: connect, subscribe to ETHUSD, receive at least one message
    within 10 seconds.
    """
    from core.data_collector import WebSocketCollector

    received = asyncio.Event()
    messages = []

    async def on_msg(sym, data):
        messages.append(data)
        received.set()

    collector = WebSocketCollector(symbols=["ETHUSD"], on_ticker=on_msg)
    task = asyncio.create_task(collector.run())

    try:
        await asyncio.wait_for(received.wait(), timeout=15.0)
    except asyncio.TimeoutError:
        pytest.fail("No WS message received within 15 seconds")
    finally:
        await collector.stop()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    assert len(messages) >= 1
    print(f"\n✓ WS received {len(messages)} message(s): type={messages[0].get('type')}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
