"""
Quant Hydra — core/strategies/base.py
=======================================
Backwards-compatible re-export of core strategy primitives (`core/strategy_primitives.py`).
"""

from core.strategy_primitives import (  # noqa: F401
    AlphaColumnCache,
    BaseStrategy,
    SignalCandidate,
    TradeSignal,
    _score_alpha_scalars,
    apply_research_filters,
    build_candidate,
    compute_alpha_profile,
    compute_dynamic_sl_tp_tiers,
    compute_sl_tp,
    infer_resolution_from_df,
    timeframe_tp_profile,
)

__all__ = [
    "TradeSignal",
    "SignalCandidate",
    "BaseStrategy",
    "AlphaColumnCache",
    "infer_resolution_from_df",
    "timeframe_tp_profile",
    "compute_sl_tp",
    "compute_dynamic_sl_tp_tiers",
    "build_candidate",
    "compute_alpha_profile",
    "apply_research_filters",
]
