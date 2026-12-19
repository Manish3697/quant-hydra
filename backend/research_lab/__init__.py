"""
Quant Hydra — backend/research_lab
==================================
Causal Indicator Research, Unified Strategy Aggregation, Paper-Trade Experiment
Observer, and Win-Rate-Weighted Confluence Radar Engine.
"""

from backend.research_lab.indicator_experiments import (
    INDICATOR_EXPERIMENT_CATALOG,
    evaluate_indicator_experiments,
    get_live_indicator_paper_trades,
    process_live_tick_for_experiments,
)
from backend.research_lab.strategy_aggregator import (
    UNIFIED_STRATEGY_CATALOG,
    evaluate_strategy_aggregator,
    get_live_strategy_paper_trades,
    compute_combined_confluence_radar,
)

__all__ = [
    "INDICATOR_EXPERIMENT_CATALOG",
    "UNIFIED_STRATEGY_CATALOG",
    "evaluate_indicator_experiments",
    "get_live_indicator_paper_trades",
    "process_live_tick_for_experiments",
    "evaluate_strategy_aggregator",
    "get_live_strategy_paper_trades",
    "compute_combined_confluence_radar",
]
