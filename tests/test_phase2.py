"""
Quant Hydra — tests/test_phase2.py
====================================
Phase 2 Verification Test Suite:
    • Feature pipeline integrity (no NaN leaks in recent bars)
    • Zero look-ahead bias (strict causality across slice lengths)
    • Strategy signal geometry & Delta Exchange integer lot rules
    • FastAPI /api/signals/ETHUSD endpoint contract

Run with:
    pytest tests/test_phase2.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.features import compute_features, latest_features_dict
from core.storage import load_candles
from core.strategy_rp import BaseStrategy, TradeSignal, TrendLiquiditySweepStrategy

FEATURE_COLS = [
    "ema_21",
    "ema_50",
    "ema_slope",
    "adx_14",
    "rsi_14",
    "atr_14",
    "atr_pct",
    "swing_high_20",
    "swing_low_20",
    "bull_sweep",
    "bear_sweep",
    "bull_fvg",
    "bear_fvg",
    "fvg_top",
    "fvg_bottom",
    "session",
]

NON_SPARSE_FEATURE_COLS = [
    "ema_21",
    "ema_50",
    "ema_slope",
    "adx_14",
    "rsi_14",
    "atr_14",
    "atr_pct",
    "swing_high_20",
    "swing_low_20",
    "bull_sweep",
    "bear_sweep",
    "bull_fvg",
    "bear_fvg",
    "session",
]


@pytest.fixture(scope="module")
def eth_candles() -> pd.DataFrame:
    df = load_candles("ETHUSD", "15m")
    assert not df.empty, "data/ETHUSD_15m.parquet must exist and be non-empty"
    assert len(df) >= 1000, f"Expected >= 1000 candles, got {len(df)}"
    return df


# ---------------------------------------------------------------------------
# 1. Feature Integrity & No NaN Leaks
# ---------------------------------------------------------------------------

def test_compute_features_no_nan_recent(eth_candles: pd.DataFrame):
    """Run compute_features on all stored ETHUSD candles and ensure no NaNs after warm-up."""
    df_feat = compute_features(eth_candles)

    for col in FEATURE_COLS:
        assert col in df_feat.columns, f"Missing feature column: {col}"

    # After 60-bar warm-up (EMA50 + ADX14), zero NaNs allowed in non-sparse columns
    recent = df_feat.iloc[60:]
    nan_counts = recent[NON_SPARSE_FEATURE_COLS].isna().sum()
    assert (nan_counts == 0).all(), f"Unexpected NaNs after warm-up:\n{nan_counts[nan_counts > 0]}"

    # Session tags must be valid
    valid_sessions = {"ASIA", "LONDON", "NY_OVERLAP", "OFF_PEAK"}
    assert set(df_feat["session"].unique()).issubset(valid_sessions)

    # Also test index-only input (without 'datetime' column)
    df_no_dt = eth_candles.drop(columns=["datetime"])
    df_feat_no_dt = compute_features(df_no_dt)
    assert (df_feat_no_dt["session"] == df_feat["session"]).all()

    latest = latest_features_dict(df_feat)
    assert latest["ema_21"] is not None
    assert latest["atr_14"] > 0


# ---------------------------------------------------------------------------
# 2. Zero Look-Ahead Bias Test
# ---------------------------------------------------------------------------

def test_zero_lookahead_bias(eth_candles: pd.DataFrame):
    """
    Assert that compute_features(df.iloc[:500]).iloc[499] equals
    compute_features(df.iloc[:1000]).iloc[499] across all indicator and signal columns.
    """
    f_500 = compute_features(eth_candles.iloc[:500])
    f_1000 = compute_features(eth_candles.iloc[:1000])

    row_a = f_500.iloc[499]
    row_b = f_1000.iloc[499]

    for col in FEATURE_COLS:
        val_a = row_a[col]
        val_b = row_b[col]

        if pd.isna(val_a) and pd.isna(val_b):
            continue
        if isinstance(val_a, (bool, np.bool_)) or isinstance(val_b, (bool, np.bool_)):
            assert bool(val_a) == bool(val_b), f"Look-ahead mismatch in bool column {col}: {val_a} != {val_b}"
        elif isinstance(val_a, (float, np.floating, int, np.integer)):
            assert np.isclose(float(val_a), float(val_b), rtol=1e-12, atol=1e-12), (
                f"Look-ahead mismatch in numeric column {col}: {val_a} != {val_b}"
            )
        else:
            assert val_a == val_b, f"Look-ahead mismatch in column {col}: {val_a} != {val_b}"

    # Verify strategy signal causality on the same slices
    strat = TrendLiquiditySweepStrategy()
    cutoff_ts = int(eth_candles.index[499])
    sigs_500 = strat.generate_signals(f_500)
    sigs_1000_up_to_499 = [s for s in strat.generate_signals(f_1000) if s.timestamp <= cutoff_ts]
    assert sigs_500 == sigs_1000_up_to_499, "Strategy signal generation exhibits look-ahead bias!"


# ---------------------------------------------------------------------------
# 3. Strategy Signal Geometry & Integer Lots
# ---------------------------------------------------------------------------

def test_strategy_signals_valid_geometry_and_integer_lots(eth_candles: pd.DataFrame):
    """Verify generated signals follow integer contract sizing and strict 1:2.5 R:R geometry."""
    df_feat = compute_features(eth_candles)
    strat = TrendLiquiditySweepStrategy()
    assert isinstance(strat, BaseStrategy)

    signals = strat.generate_signals(df_feat)
    assert len(signals) > 0, "Expected at least 1 signal across 2,880 ETHUSD 15m candles"

    for sig in signals:
        assert isinstance(sig, TradeSignal)
        assert isinstance(sig.contracts, int), f"contracts must be int, got {type(sig.contracts)}"
        assert sig.contracts >= 1, f"contracts must be >= 1, got {sig.contracts}"
        assert sig.reason and isinstance(sig.reason, str)
        assert sig.session in {"ASIA", "LONDON", "NY_OVERLAP", "OFF_PEAK"}

        if sig.side == "LONG":
            assert sig.stop_loss < sig.entry_price < sig.take_profit, (
                f"Invalid LONG geometry: SL={sig.stop_loss}, Entry={sig.entry_price}, TP={sig.take_profit}"
            )
            risk = sig.entry_price - sig.stop_loss
            reward = sig.take_profit - sig.entry_price
        elif sig.side == "SHORT":
            assert sig.take_profit < sig.entry_price < sig.stop_loss, (
                f"Invalid SHORT geometry: TP={sig.take_profit}, Entry={sig.entry_price}, SL={sig.stop_loss}"
            )
            risk = sig.stop_loss - sig.entry_price
            reward = sig.entry_price - sig.take_profit
        else:
            pytest.fail(f"Unexpected side: {sig.side}")

        assert np.isclose(reward / risk, strat.rr_ratio, atol=0.02), (
            f"R:R ratio drift: expected {strat.rr_ratio}, got {reward / risk:.4f}"
        )


# ---------------------------------------------------------------------------
# 4. FastAPI /api/signals/{symbol} Endpoint
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_api_signals_endpoint():
    """Verify /api/signals/ETHUSD handler returns latest_features, signals, and summary."""
    from api.main import signals

    payload = await signals(symbol="ETHUSD", resolution="15m")
    assert payload["symbol"] == "ETHUSD"
    assert "latest_features" in payload
    assert "signals" in payload
    assert "summary" in payload

    summary = payload["summary"]
    assert summary["total_signals"] == len(payload["signals"])
    assert summary["total_signals"] == summary["long_count"] + summary["short_count"]
    assert summary["total_signals"] == sum(summary["by_session"].values())


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
