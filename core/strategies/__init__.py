"""
Quant Hydra — core/strategies/__init__.py
===========================================
Registry for pruned, positive-expectancy surviving alpha strategies.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Type

from backend.strategies.crt_strategy import CRTStrategy
from backend.strategies.qhs_strategy import QHSStrategy
from backend.strategies.retracement_finder import RetracementFinderStrategy
from core.strategies.base import BaseStrategy, SignalCandidate, TradeSignal
from core.strategies.brad_goh_structure import BradGohStructureStrategy
from core.strategies.rp_strategy import RPStrategy
from core.strategies.session_orb import SessionORBStrategy
from core.strategies.whale_bank_liquidity import WhaleBankLiquidityStrategy

STRATEGY_REGISTRY: Dict[str, Type[BaseStrategy]] = {
    "rp-strategy": RPStrategy,
    "brad-goh-market-structure": BradGohStructureStrategy,
    "session-orb": SessionORBStrategy,
    "retracement_finder": RetracementFinderStrategy,
}

# Surviving canonical strategy IDs
STRATEGY_NAMES: List[str] = list(STRATEGY_REGISTRY.keys())

DETECTOR_STRATEGY_REGISTRY: Dict[str, Type[BaseStrategy]] = {}

ALL_STRATEGY_REGISTRY: Dict[str, Type[BaseStrategy]] = dict(STRATEGY_REGISTRY)

EXTENDED_STRATEGY_NAMES: List[str] = list(ALL_STRATEGY_REGISTRY.keys())


STRATEGY_ALIASES: Dict[str, str] = {
    "rp_strategy": "rp-strategy",
    "rp-strategy": "rp-strategy",
    "rp": "rp-strategy",
    "rp strategy": "rp-strategy",
    "rp & orb sweep": "rp-strategy",
    "rp & orb sweep (15m + 1h close)": "rp-strategy",
    "rp & orb liquidity sweep": "rp-strategy",
    "rp strategy variants": "rp-strategy",
    "brad_goh_structure": "brad-goh-market-structure",
    "brad_goh_market_structure": "brad-goh-market-structure",
    "brad-goh-market-structure": "brad-goh-market-structure",
    "brad goh": "brad-goh-market-structure",
    "brad goh structure": "brad-goh-market-structure",
    "brad goh market structure": "brad-goh-market-structure",
    "brad goh variants": "brad-goh-market-structure",
    "session_orb": "session-orb",
    "session-orb": "session-orb",
    "session orb": "session-orb",
    "session orb (15m ist)": "session-orb",
    "session displacement orb": "session-orb",
    "session orb variants": "session-orb",
    "retracement-finder": "retracement_finder",
    "retracement_finder": "retracement_finder",
    "retracement finder": "retracement_finder",
    "retracement finder (fib ote + fvg)": "retracement_finder",
    "retracement finder (fib ote + fvg sweep)": "retracement_finder",
    "qhs_strategy": "qhs-strategy",
    "qhs-strategy": "qhs-strategy",
    "qhs": "qhs-strategy",
    "qhs strategy": "qhs-strategy",
    "qhs strategy (tl + fvg + liquidity)": "qhs-strategy",
    "qhs strategy (tl + fvg)": "qhs-strategy",
    "qhs strategy (luxalgo tl + liq + fvg)": "qhs-strategy",
    "qhs-strategy (tl + fvg)": "qhs-strategy",
    "qhs strategy variants": "qhs-strategy",
    "crt": "crt-strategy",
    "crt-strategy": "crt-strategy",
    "crt_strategy": "crt-strategy",
    "crt-strategy (crt)": "crt-strategy",
    "candle-range-theory": "crt-strategy",
    "candle_range_theory": "crt-strategy",
    "candle range theory": "crt-strategy",
    "candle range theory (crt)": "crt-strategy",
    "whale-bank-liquidity": "whale-bank-liquidity",
    "whale_bank_liquidity": "whale-bank-liquidity",
    "whale_liquidity": "whale-bank-liquidity",
    "whale-liquidity": "whale-bank-liquidity",
    "whale & bank liquidity": "whale-bank-liquidity",
    "whale and bank liquidity": "whale-bank-liquidity",
    "whale bank liquidity": "whale-bank-liquidity",
    "trend_liquidity_sweep": "trend_liquidity_sweep",
    "trend-liquidity-sweep": "trend_liquidity_sweep",
    "trend liquidity sweep": "trend_liquidity_sweep",
    "tori-trendlines": "tori-trendlines",
    "tori_trendlines": "tori-trendlines",
    "tori trendlines": "tori-trendlines",
    "validated-sd": "validated-sd",
    "validated_sd": "validated-sd",
    "validated s/d": "validated-sd",
    "validated sd": "validated-sd",
    "liquidity-targeting": "liquidity-targeting",
    "liquidity_targeting": "liquidity-targeting",
    "liquidity targeting": "liquidity-targeting",
    "wyckoff-cycle": "wyckoff-cycle",
    "wyckoff_cycle": "wyckoff-cycle",
    "wyckoff cycle": "wyckoff-cycle",
    "donchian-breakout": "donchian-breakout",
    "donchian_breakout": "donchian-breakout",
    "donchian breakout": "donchian-breakout",
    "trend-join": "trend-join",
    "trend_join": "trend-join",
    "trend join": "trend-join",
    "all": "all",
    "all strategy agents": "all",
    "all (surviving strategies)": "all",
}


def normalize_strategy_id(raw: Optional[str]) -> str:
    """Normalize strategy slugs, aliases, and UI display labels into canonical strategy IDs."""
    if raw is None:
        return ""
    text = str(raw).strip()
    if not text:
        return ""

    low = re.sub(r"\s+", " ", text.lower()).strip()
    if low in STRATEGY_ALIASES:
        return STRATEGY_ALIASES[low]

    cleaned = re.sub(r"^overlay:\s*", "", low)
    cleaned = re.sub(r"\s*\(v\d+\)\s*$", "", cleaned).strip()
    if cleaned in STRATEGY_ALIASES:
        return STRATEGY_ALIASES[cleaned]

    if cleaned in ("qhs", "qhs_strategy", "qhs-strategy", "qhs strategy") or cleaned.startswith(
        ("qhs strategy", "qhs-strategy", "qhs_strategy")
    ):
        return "qhs-strategy"
    if cleaned in ("rp", "rp_strategy", "rp-strategy", "rp strategy") or cleaned.startswith(
        ("rp & orb", "rp and orb", "rp strategy", "rp-strategy", "rp_strategy")
    ):
        return "rp-strategy"
    if cleaned.startswith(("brad goh", "brad-goh-market-structure", "brad_goh_structure", "brad_goh_market_structure")):
        return "brad-goh-market-structure"
    if cleaned == "crt" or cleaned.startswith(("crt-strategy", "crt_strategy", "candle range theory")):
        return "crt-strategy"
    if cleaned.startswith(("session orb", "session displacement orb", "session-orb", "session_orb")):
        return "session-orb"
    if cleaned.startswith(("retracement finder", "retracement_finder", "retracement-finder")):
        return "retracement_finder"
    if cleaned.startswith(("whale & bank", "whale and bank", "whale bank", "whale-bank-liquidity", "whale_bank_liquidity")):
        return "whale-bank-liquidity"
    if re.fullmatch(r"all(\s+\d+)?\s*(strategy\s+agents?|surviving\s+strategies|\(surviving\s+strategies\))?", cleaned):
        return "all"

    return text


def resolve_strategy_id(name: Optional[str]) -> str:
    """Resolve underscore/UI aliases cleanly to canonical hyphenated strategy IDs."""
    return normalize_strategy_id(name)


def get_strategy(name: str, **kwargs) -> BaseStrategy:
    """Instantiate any surviving strategy by canonical ID or alias."""
    canonical = normalize_strategy_id(name)
    if canonical in ALL_STRATEGY_REGISTRY:
        return ALL_STRATEGY_REGISTRY[canonical](**kwargs)
    if canonical in ("qhs-strategy", "qhs_strategy", "qhs"):
        return QHSStrategy(**kwargs)
    if canonical in ("crt", "crt-strategy", "candle-range-theory", "candle_range_theory"):
        return CRTStrategy(**kwargs)
    if canonical in ("whale-bank-liquidity", "whale_bank_liquidity", "whale_liquidity"):
        return WhaleBankLiquidityStrategy(**kwargs)
    if canonical == "trend_liquidity_sweep":
        from core.strategy_rp import TrendLiquiditySweepStrategy
        return TrendLiquiditySweepStrategy(**kwargs)
    raise ValueError(
        f"Unknown or pruned strategy '{name}'. Surviving strategies: {EXTENDED_STRATEGY_NAMES + ['qhs-strategy', 'trend_liquidity_sweep']}"
    )


__all__ = [
    "BaseStrategy",
    "SignalCandidate",
    "TradeSignal",
    "RPStrategy",
    "BradGohStructureStrategy",
    "SessionORBStrategy",
    "RetracementFinderStrategy",
    "QHSStrategy",
    "STRATEGY_REGISTRY",
    "STRATEGY_NAMES",
    "DETECTOR_STRATEGY_REGISTRY",
    "ALL_STRATEGY_REGISTRY",
    "EXTENDED_STRATEGY_NAMES",
    "STRATEGY_ALIASES",
    "normalize_strategy_id",
    "resolve_strategy_id",
    "get_strategy",
]
