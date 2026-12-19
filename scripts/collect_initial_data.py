"""
Quant Hydra — scripts/collect_initial_data.py
===============================================
Bootstrap script: fetches last 30 days of ETHUSD 15m candles
and saves to Parquet. Run once before starting the API server.

Usage:
    python scripts/collect_initial_data.py
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
logger = logging.getLogger("bootstrap")


async def main():
    from core.config import cfg
    from core.data_collector import fetch_candles_range, fetch_ticker
    from core.storage import init_db, save_candles, save_ticker_snapshot

    symbol = cfg["symbols"]["primary"]
    resolution = cfg["data"]["default_resolution"]
    days = cfg["data"]["history_days"]

    logger.info("=" * 60)
    logger.info("  Quant Hydra — Phase 1 Data Bootstrap")
    logger.info("  Symbol: %s | Resolution: %s | Days: %d", symbol, resolution, days)
    logger.info("=" * 60)

    # Init DB
    await init_db()

    # Fetch candles
    logger.info("Fetching %d days of %s %s candles…", days, symbol, resolution)
    candles = await fetch_candles_range(symbol, resolution=resolution, days=days)
    logger.info("Received %d candles.", len(candles))

    if not candles:
        logger.error("No candles returned. Check network/API availability.")
        return

    # Save to Parquet
    path = save_candles(candles, symbol, resolution)
    logger.info("Saved → %s", path)

    # Fetch live ticker
    logger.info("Fetching live ticker…")
    ticker = await fetch_ticker(symbol)
    logger.info(
        "Ticker: mark=%.2f fund=%.6f oi=%.2f",
        ticker["mark_price"],
        ticker["funding_rate"],
        ticker["open_interest"],
    )
    await save_ticker_snapshot(ticker)

    logger.info("")
    logger.info("✓ Bootstrap complete.")
    logger.info("  Parquet: %s", path)
    logger.info("  Next: uvicorn api.main:app --reload --port 8000")


if __name__ == "__main__":
    asyncio.run(main())
