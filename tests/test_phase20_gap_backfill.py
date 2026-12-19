"""
Quant Hydra — Phase 20 Verification Suite
==========================================
Verifies backend gap-backfill functionality for reconnect recovery:
  1. `sync_candles_gap_range` merges newly fetched missing candles cleanly with local Parquet
     in ascending timestamp order without duplicate timestamps.
  2. `GET /api/candles/{symbol}?from=<ts>&to=<ts>&backfill=true` returns synchronous gap-filled
     ascending candles covering the requested range, while cache-first requests remain fast.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api import main as api_main
from core import data_collector


async def test_sync_candles_gap_range_fills_missing_bars(monkeypatch, tmp_path: Path):
    base_ts = 1796000000
    step = 900

    # Existing stored Parquet has a 3-bar offline gap between bar 2 and bar 6
    seed_rows = [
        {"time": base_ts + i * step, "open": 2500.0 + i, "high": 2505.0 + i, "low": 2495.0 + i, "close": 2502.0 + i, "volume": 100.0}
        for i in (0, 1, 2, 6, 7)
    ]
    store_df = pd.DataFrame(seed_rows).set_index("time")
    store_df.index = pd.Index(store_df.index.to_numpy(dtype="int64"), name="timestamp")

    saved_batches = []

    def _fake_load(sym: str, res: str = "15m", *_args, **_kwargs):
        return store_df.copy()

    def _fake_save(candles_list, sym: str, res: str = "15m"):
        nonlocal store_df
        saved_batches.append(list(candles_list))
        df_new = pd.DataFrame(candles_list).set_index("time")
        df_new.index = pd.Index(df_new.index.to_numpy(dtype="int64"), name="timestamp")
        combined = pd.concat([store_df, df_new])
        combined = combined[~combined.index.duplicated(keep="last")].sort_index()
        store_df = combined
        return tmp_path / f"{sym}_{res}.parquet"

    async def _fake_fetch(symbol: str, resolution: str, start_ts: int, end_ts: int, client=None):
        return [
            {"time": base_ts + i * step, "open": 2500.0 + i, "high": 2506.0 + i, "low": 2494.0 + i, "close": 2503.0 + i, "volume": 150.0}
            for i in (2, 3, 4, 5, 6, 8)
            if start_ts <= base_ts + i * step <= end_ts
        ]

    monkeypatch.setattr(data_collector, "load_candles", _fake_load)
    monkeypatch.setattr(data_collector, "save_candles", _fake_save)
    monkeypatch.setattr(data_collector, "fetch_candles", _fake_fetch)

    filled_df = await data_collector.sync_candles_gap_range(
        "ETHUSD",
        "15m",
        start_ts=base_ts + 2 * step,
        end_ts=base_ts + 8 * step,
    )

    assert len(saved_batches) == 1
    assert list(filled_df.index) == [base_ts + i * step for i in range(9)]
    assert filled_df.index.is_monotonic_increasing
    assert not filled_df.index.has_duplicates


def test_api_candles_from_to_backfill_endpoint(monkeypatch):
    base_ts = 1796100000
    step = 900
    full_df = pd.DataFrame(
        [
            {"open": 2600.0 + i, "high": 2605.0 + i, "low": 2595.0 + i, "close": 2602.0 + i, "volume": 200.0}
            for i in range(10)
        ],
        index=pd.Index([base_ts + i * step for i in range(10)], name="timestamp"),
    )

    calls = []

    async def _fake_gap_sync(sym: str, res: str = "15m", start_ts=None, end_ts=None):
        calls.append((sym, res, start_ts, end_ts))
        return full_df.copy()

    monkeypatch.setattr(api_main, "sync_candles_gap_range", _fake_gap_sync)

    client = TestClient(api_main.app)
    from_req = base_ts + 3 * step
    to_req = base_ts + 7 * step
    res = client.get(f"/api/candles/ETHUSD?resolution=15m&from={from_req}&to={to_req}&backfill=true")
    assert res.status_code == 200
    data = res.json()
    assert data["backfilled"] is True
    assert data["cached"] is False
    assert len(calls) == 1 and calls[0] == ("ETHUSD", "15m", from_req, to_req)
    returned_times = [c["time"] for c in data["candles"]]
    assert returned_times == [base_ts + i * step for i in range(3, 8)]
