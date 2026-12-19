"""
Quant Hydra — core/quant_models/__init__.py
============================================
Institutional Multi-Model Quant Stack:
    • Pillar 1: KronosProbabilisticForecaster (shiyu-coder/Kronos inspired)
    • Pillar 2: MarketSwarmSimulator (666ghj/MiroFish inspired)
    • Pillar 3: AdversarialCommittee + Decision Memory (TauricResearch/TradingAgents inspired)
    • Consensus Orchestrator combining all three pillars
"""

from core.quant_models.adversarial_committee import (
    AdversarialCommittee,
    AdversarialDebateResult,
    format_post_mortem_lesson,
)
from core.quant_models.consensus import evaluate_multi_model_consensus
from core.quant_models.kronos_forecaster import (
    KronosForecastResult,
    KronosProbabilisticForecaster,
)
from core.quant_models.market_swarm import (
    MarketSwarmResult,
    MarketSwarmSimulator,
)

__all__ = [
    "KronosProbabilisticForecaster",
    "KronosForecastResult",
    "MarketSwarmSimulator",
    "MarketSwarmResult",
    "AdversarialCommittee",
    "AdversarialDebateResult",
    "format_post_mortem_lesson",
    "evaluate_multi_model_consensus",
]
