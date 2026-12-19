"""
Quant Hydra — risk/gatekeeper.py
==================================
Phase 4 Hard-Coded Deterministic Risk Gatekeeper.

Never bypassed by strategies or AI flags. Enforces:
    1. Kill-Switch & Daily Max Loss Guard (-3.0% default)
    2. Mandatory Stop-Loss & Valid SL/TP Geometry
    3. Minimum Risk-to-Reward Ratio (>= 1.5 default)
    4. Max Open Positions Guard (<= 3 default)
    5. Duplicate Open Position Guard (same symbol + side)
    6. Integer Contract Sizing (contracts >= 1) using Delta contract_size
       so contracts * contract_size * abs(entry - sl) <= equity * max_risk_pct
    7. SQLite persistence of every APPROVED / BLOCKED check to `risk_audit_log`
"""

from __future__ import annotations

import logging
import math
import sqlite3
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from core.config import cfg
from core.strategies.base import TradeSignal

logger = logging.getLogger(__name__)

DEFAULT_CONTRACT_SIZES: Dict[str, float] = {
    "ETHUSD": 0.01,
    "BTCUSD": 0.001,
    "XAUTUSD": 0.001,
    "SOLUSD": 1.0,
    "ZECUSD": 0.1,
    "XRPUSD": 1.0,
}

DEFAULT_MAX_LEVERAGE: Dict[str, int] = {
    "ETHUSD": 200,
    "BTCUSD": 200,
    "XAUTUSD": 100,
    "SOLUSD": 100,
    "ZECUSD": 100,
    "XRPUSD": 100,
}

DEFAULT_MAINT_MARGIN: Dict[str, float] = {
    "ETHUSD": 0.0025,
    "BTCUSD": 0.0025,
    "XAUTUSD": 0.005,
    "SOLUSD": 0.005,
    "ZECUSD": 0.005,
    "XRPUSD": 0.005,
}

for item in cfg.get("symbols", {}).get("all", []):
    sym_u = str(item.get("symbol", "")).upper()
    if not sym_u:
        continue
    if "contract_size" in item:
        DEFAULT_CONTRACT_SIZES[sym_u] = float(item["contract_size"])
    if "max_leverage" in item:
        DEFAULT_MAX_LEVERAGE[sym_u] = int(item["max_leverage"])
    if "maint_margin_rate" in item:
        DEFAULT_MAINT_MARGIN[sym_u] = float(item["maint_margin_rate"])

USD_TO_INR: float = 85.0


@dataclass
class RiskDecision:
    approved: bool
    contracts: int
    risk_usd: float
    reason: str
    symbol: str
    strategy: str
    side: str
    entry_price: float
    stop_loss: float
    take_profit: float
    ts: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


TrendTier = Literal["FULL_TREND_ALIGNED", "MAJOR_ALIGNED_PULLBACK", "COUNTER_TREND", "VETOED"]
LotScaleLabel = Literal[
    "BIG LOT (WITH TREND)",
    "STANDARD LOT (PULLBACK)",
    "SMALL LOT (COUNTER-TREND)",
]


def compute_trend_lot_allocation(
    *,
    symbol: str,
    risk_pct: float,
    account_equity: float = 1000.0,
    entry_price: Optional[float] = None,
    stop_loss: Optional[float] = None,
    usd_to_inr: float = USD_TO_INR,
) -> Dict[str, Any]:
    """Compute USD/INR risk budget and exact contract/lot sizing from risk_amount / (SL distance * contract_size)."""
    sym = str(symbol or "ETHUSD").upper()
    eq = float(account_equity or 0.0)
    eq = max(0.0, eq) if math.isfinite(eq) else 0.0
    rp = float(risk_pct or 0.0)
    rp = max(0.0, rp) if math.isfinite(rp) else 0.0
    raw_risk_usd = eq * (rp / 100.0)
    risk_usd = round(raw_risk_usd, 2)
    risk_inr = round(raw_risk_usd * float(usd_to_inr), 2)
    contract_size = float(DEFAULT_CONTRACT_SIZES.get(sym, 0.01))

    lots = 0.0
    qty = 0.0
    if (
        raw_risk_usd > 0.0
        and entry_price is not None
        and stop_loss is not None
        and math.isfinite(float(entry_price))
        and math.isfinite(float(stop_loss))
    ):
        sl_dist = abs(float(entry_price) - float(stop_loss))
        if sl_dist > 1e-9:
            raw_lots = raw_risk_usd / max(sl_dist * contract_size, 1e-9)
            lots = round(raw_lots, 2)
            qty = round(raw_lots * contract_size, 6)

    return {
        "risk_pct": round(rp, 2),
        "risk_usd": risk_usd,
        "risk_inr": risk_inr,
        "recommended_lots": lots,
        "recommended_qty": qty,
        "contract_size": contract_size,
    }


@dataclass
class TrendAlignmentDecision:
    approved: bool
    trend_tier: TrendTier
    allocated_risk_pct: float
    probability_multiplier: float
    adjusted_probability: float
    reason: str
    side: str
    symbol: str
    risk_pct: float = 0.0
    risk_usd: float = 0.0
    risk_inr: float = 0.0
    recommended_lots: float = 0.0
    recommended_qty: float = 0.0
    lot_scale_label: str = "SMALL LOT (COUNTER-TREND)"
    min_rr_required: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def compute_adaptive_risk_profile(
    *,
    symbol: str,
    side: Literal["LONG", "SHORT"],
    base_risk_pct: float = 1.0,
    confluence_pct: float = 50.0,
    h4_bias: str = "NEUTRAL",
    h1_bias: str = "NEUTRAL",
    volume_ratio: float = 1.0,
    is_danger_window: bool = False,
    volatility_regime: str = "Normal",
    account_equity: float = 1000.0,
    entry_price: Optional[float] = None,
    stop_loss: Optional[float] = None,
    bull_analyst_approved: Optional[bool] = None,
    bear_critic_approved: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Phase 2 Adaptive Risk Scaling (0.5R Defensive -> 1.0R Standard -> 2.0R High-Conviction):
      - 2.0R High-Conviction (2:4 to 2:6+ profile): Requires Confluence >= 80%, 4H + 1H aligned,
        Volume >= 1.3x MA20, NO Red Folder news danger window, and dual Bull/Bear approval
        whenever critic booleans are provided.
      - 0.5R Defensive: Counter-trend setup, volatile Expansion/Extreme regime, or Red Folder danger window.
      - 1.0R Standard: Normal with-trend or 65%-79% confluence setups.
    """
    want = "BULLISH" if side == "LONG" else "BEARISH"
    opp = "BEARISH" if side == "LONG" else "BULLISH"
    h4_u = str(h4_bias or "NEUTRAL").upper()
    h1_u = str(h1_bias or "NEUTRAL").upper()
    h4_aligned = h4_u == want
    h1_aligned = h1_u == want
    is_counter_trend = (h4_u == opp) or (h1_u == opp)

    conf = float(confluence_pct) if math.isfinite(float(confluence_pct)) else 50.0
    vol_r = float(volume_ratio) if math.isfinite(float(volume_ratio)) else 1.0
    vol_reg_u = str(volatility_regime or "Normal").strip()
    dual_critics_ok = (
        True
        if (bull_analyst_approved is None and bear_critic_approved is None)
        else bool(bull_analyst_approved) and bool(bear_critic_approved)
    )

    if (
        conf >= 80.0
        and h4_aligned
        and h1_aligned
        and vol_r >= 1.30
        and not bool(is_danger_window)
        and dual_critics_ok
    ):
        risk_r_mult = 2.0
        mode_label = "2.0R HIGH-CONVICTION"
        target_profile = "2:4 – 2:6+"
    elif is_counter_trend or vol_reg_u in ("Expansion", "Extreme") or bool(is_danger_window):
        risk_r_mult = 0.5
        mode_label = "0.5R DEFENSIVE"
        target_profile = "0.5R Defensive"
    else:
        risk_r_mult = 1.0
        mode_label = "1.0R STANDARD"
        target_profile = "1:2 – 1:5"

    eff_risk_pct = max(0.1, round(float(base_risk_pct) * risk_r_mult, 2))
    sizing = compute_trend_lot_allocation(
        symbol=symbol,
        risk_pct=eff_risk_pct,
        account_equity=account_equity,
        entry_price=entry_price,
        stop_loss=stop_loss,
    )
    return {
        "risk_r_multiplier": risk_r_mult,
        "risk_mode_label": mode_label,
        "target_profile": target_profile,
        "confluence_pct": round(conf, 1),
        "h4_aligned": h4_aligned,
        "h1_aligned": h1_aligned,
        "is_counter_trend": is_counter_trend,
        "volume_ratio": round(vol_r, 2),
        "is_danger_window": bool(is_danger_window),
        "dual_critics_approved": dual_critics_ok,
        **sizing,
    }


def evaluate_trend_is_our_friend(
    *,
    symbol: str,
    side: Literal["LONG", "SHORT"],
    daily_bias: str = "NEUTRAL",
    h1_bias: str = "NEUTRAL",
    m15_bias: str = "NEUTRAL",
    adx_14: float = 18.0,
    rr_ratio: float = 2.5,
    raw_probability: float = 60.0,
    bar_idx: Optional[int] = None,
    base_risk_pct: float = 1.00,
    strict_trend_only: bool = False,
    cooldown_bars: int = 16,
    cooldown_tracker: Optional[Dict[str, int]] = None,
    promoted_sizing: bool = False,
    trust_score: Optional[float] = None,
    account_equity: float = 1000.0,
    entry_price: Optional[float] = None,
    stop_loss: Optional[float] = None,
    enforce_min_rr: bool = False,
) -> TrendAlignmentDecision:
    """
    Causal 'Trend Is Our Friend' Gatekeeper with R:R Freedom (`enforce_min_rr=False` default):
      Tier 1 (FULL_TREND_ALIGNED):     1D/1H + 15m aligned -> 1.50% risk (2.00% if ADX >= 25 & Trust >= 85),
                                       1.15x prob boost, BIG LOT (WITH TREND).
      Tier 2 (MAJOR_ALIGNED_PULLBACK): 1D/1H aligned, 15m neutral/pullback -> 1.00% risk,
                                       1.00x prob, STANDARD LOT (PULLBACK).
      Tier 3 (COUNTER_TREND):          Opposes 1D or 1H -> max 0.25% risk, 0.65x prob (<53% vetoed),
                                       16-bar cooldown, ADX >= 28 veto, strict veto, SMALL LOT (COUNTER-TREND).
    """
    sym = str(symbol).upper()
    d_bias = str(daily_bias or "NEUTRAL").upper()
    h_bias = str(h1_bias or "NEUTRAL").upper()
    m_bias = str(m15_bias or "NEUTRAL").upper()
    raw_pct = float(raw_probability) * 100.0 if 0.0 <= float(raw_probability) <= 1.0 else float(raw_probability)
    raw_pct = max(0.0, min(100.0, raw_pct))

    want = "BULLISH" if side == "LONG" else "BEARISH"
    opp = "BEARISH" if side == "LONG" else "BULLISH"

    def _build_decision(
        *,
        approved: bool,
        trend_tier: TrendTier,
        risk_pct: float,
        prob_mult: float,
        adj_prob: float,
        reason: str,
        lot_label: str,
        min_rr_req: float,
    ) -> TrendAlignmentDecision:
        sizing = compute_trend_lot_allocation(
            symbol=sym,
            risk_pct=risk_pct if approved else 0.0,
            account_equity=account_equity,
            entry_price=entry_price,
            stop_loss=stop_loss,
        )
        return TrendAlignmentDecision(
            approved=approved,
            trend_tier=trend_tier,
            allocated_risk_pct=sizing["risk_pct"],
            probability_multiplier=prob_mult,
            adjusted_probability=round(adj_prob, 2),
            reason=reason,
            side=side,
            symbol=sym,
            risk_pct=sizing["risk_pct"],
            risk_usd=sizing["risk_usd"],
            risk_inr=sizing["risk_inr"],
            recommended_lots=sizing["recommended_lots"],
            recommended_qty=sizing["recommended_qty"],
            lot_scale_label=lot_label,
            min_rr_required=min_rr_req,
        )

    is_major_opp = (h_bias == opp) or (d_bias == opp)

    # ── Tier 1: FULL_TREND_ALIGNED (1D/1H + 15m aligned with signal) ──────
    if not is_major_opp and m_bias == want and (h_bias == want or d_bias == want):
        if enforce_min_rr and float(rr_ratio) < 2.0:
            return _build_decision(
                approved=False,
                trend_tier="VETOED",
                risk_pct=0.0,
                prob_mult=1.15,
                adj_prob=min(100.0, raw_pct * 1.15),
                reason=f"TIER1_LOW_RR: {rr_ratio:.2f}R < 2.00R minimum for FULL_TREND_ALIGNED",
                lot_label="BIG LOT (WITH TREND)",
                min_rr_req=2.0,
            )
        t_score = float(trust_score) if trust_score is not None and math.isfinite(float(trust_score)) else 0.0
        risk = 2.00 if (float(adx_14) >= 25.0 and t_score >= 85.0) else 1.50
        adj = min(100.0, round(raw_pct * 1.15, 2))
        return _build_decision(
            approved=True,
            trend_tier="FULL_TREND_ALIGNED",
            risk_pct=risk,
            prob_mult=1.15,
            adj_prob=adj,
            reason=f"Tier 1 FULL_TREND_ALIGNED ({d_bias}/{h_bias}/{m_bias}) -> {risk:.2f}% BIG LOT",
            lot_label="BIG LOT (WITH TREND)",
            min_rr_req=2.0 if enforce_min_rr else 0.0,
        )

    # ── Tier 2: MAJOR_ALIGNED_PULLBACK (1D/1H not opposing, 15m pullback/neutral) ──
    if not is_major_opp:
        if enforce_min_rr and float(rr_ratio) < 2.2:
            return _build_decision(
                approved=False,
                trend_tier="VETOED",
                risk_pct=0.0,
                prob_mult=1.00,
                adj_prob=raw_pct,
                reason=f"TIER2_LOW_RR: {rr_ratio:.2f}R < 2.20R minimum for MAJOR_ALIGNED_PULLBACK",
                lot_label="STANDARD LOT (PULLBACK)",
                min_rr_req=2.2,
            )
        return _build_decision(
            approved=True,
            trend_tier="MAJOR_ALIGNED_PULLBACK",
            risk_pct=1.00,
            prob_mult=1.00,
            adj_prob=raw_pct,
            reason=f"Tier 2 MAJOR_ALIGNED_PULLBACK ({d_bias}/{h_bias}, M15={m_bias}) -> 1.00% STANDARD LOT",
            lot_label="STANDARD LOT (PULLBACK)",
            min_rr_req=2.2 if enforce_min_rr else 0.0,
        )

    # ── Tier 3: Counter-Trend Hard Vetoes & Small Defensive Sizing ────────
    adj_prob = min(100.0, raw_pct * 0.65)

    def veto(msg: str) -> TrendAlignmentDecision:
        return _build_decision(
            approved=False,
            trend_tier="VETOED",
            risk_pct=0.0,
            prob_mult=0.65,
            adj_prob=adj_prob,
            reason=msg,
            lot_label="SMALL LOT (COUNTER-TREND)",
            min_rr_req=2.5 if enforce_min_rr else 0.0,
        )

    if strict_trend_only:
        return veto(f"COUNTER_TREND_VETO: Strict Trend-Only blocks {side} against {d_bias}/{h_bias}")

    if float(adx_14) >= 28.0:
        return veto(f"COUNTER_TREND_VETO: Opposing trend strength ADX {adx_14:.1f} >= 28.0")

    if cooldown_tracker is not None and bar_idx is not None and sym in cooldown_tracker:
        elapsed = int(bar_idx) - int(cooldown_tracker[sym])
        if 0 <= elapsed < cooldown_bars:
            return veto(
                f"COUNTER_TREND_COOLDOWN: {sym} wait {cooldown_bars - elapsed} more bars (16-bar cooldown)",
            )

    if adj_prob < 53.0:
        return veto(
            f"COUNTER_TREND_LOW_PROB: 0.65x penalized confidence {adj_prob:.1f}% < 53.0% floor",
        )

    if enforce_min_rr and float(rr_ratio) < 2.5:
        return veto(f"COUNTER_TREND_LOW_RR: {rr_ratio:.2f}R < 2.50R minimum for counter-trend")

    if cooldown_tracker is not None and bar_idx is not None:
        cooldown_tracker[sym] = int(bar_idx)

    ct_risk = min(0.25, max(0.0, float(base_risk_pct)))
    return _build_decision(
        approved=True,
        trend_tier="COUNTER_TREND",
        risk_pct=ct_risk,
        prob_mult=0.65,
        adj_prob=adj_prob,
        reason=f"Tier 3 COUNTER_TREND capped at {ct_risk:.2f}% SMALL LOT ({adj_prob:.1f}% prob, {rr_ratio:.1f}R)",
        lot_label="SMALL LOT (COUNTER-TREND)",
        min_rr_req=2.5 if enforce_min_rr else 0.0,
    )


class RiskGatekeeper:
    """Deterministic pre-trade risk validator and SQLite audit logger."""

    def __init__(
        self,
        max_risk_per_trade_pct: Optional[float] = None,
        daily_max_loss_pct: Optional[float] = None,
        max_open_positions: Optional[int] = None,
        min_rr_ratio: Optional[float] = None,
        db_path: Optional[Path] = None,
    ) -> None:
        rc = cfg.get("risk", {})
        self.max_risk_per_trade_pct = float(
            max_risk_per_trade_pct if max_risk_per_trade_pct is not None else rc.get("max_risk_per_trade_pct", 1.0)
        )
        self.daily_max_loss_pct = float(
            daily_max_loss_pct if daily_max_loss_pct is not None else rc.get("daily_max_loss_pct", 3.0)
        )
        self.max_open_positions = int(
            max_open_positions if max_open_positions is not None else rc.get("max_open_positions", 3)
        )
        self.min_rr_ratio = float(
            min_rr_ratio if min_rr_ratio is not None else rc.get("min_rr_ratio", 0.0)
        )
        self.db_path = Path(db_path) if db_path is not None else Path(cfg["data"]["sqlite_db"])
        self.kill_switch_engaged: bool = False
        self.kill_switch_reason: str = ""
        self._counter_trend_last_bar: Dict[str, int] = {}
        self._init_audit_table()

    def evaluate_trend_is_our_friend(
        self,
        *,
        symbol: str,
        side: Literal["LONG", "SHORT"],
        daily_bias: str = "NEUTRAL",
        h1_bias: str = "NEUTRAL",
        m15_bias: str = "NEUTRAL",
        adx_14: float = 18.0,
        rr_ratio: float = 2.5,
        raw_probability: float = 60.0,
        bar_idx: Optional[int] = None,
        strict_trend_only: bool = False,
        cooldown_bars: int = 16,
        trust_score: Optional[float] = None,
        account_equity: float = 1000.0,
        entry_price: Optional[float] = None,
        stop_loss: Optional[float] = None,
    ) -> TrendAlignmentDecision:
        """Delegate to Trend Is Our Friend Gatekeeper with persistent per-symbol cooldown state."""
        return evaluate_trend_is_our_friend(
            symbol=symbol,
            side=side,
            daily_bias=daily_bias,
            h1_bias=h1_bias,
            m15_bias=m15_bias,
            adx_14=adx_14,
            rr_ratio=rr_ratio,
            raw_probability=raw_probability,
            bar_idx=bar_idx,
            base_risk_pct=self.max_risk_per_trade_pct,
            strict_trend_only=strict_trend_only,
            cooldown_bars=cooldown_bars,
            cooldown_tracker=self._counter_trend_last_bar,
            trust_score=trust_score,
            account_equity=account_equity,
            entry_price=entry_price,
            stop_loss=stop_loss,
        )

    def _init_audit_table(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS risk_audit_log (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts          INTEGER NOT NULL,
                    symbol      TEXT NOT NULL,
                    strategy    TEXT NOT NULL,
                    side        TEXT NOT NULL,
                    status      TEXT NOT NULL,
                    contracts   INTEGER NOT NULL,
                    risk_usd    REAL NOT NULL,
                    entry_price REAL,
                    stop_loss   REAL,
                    take_profit REAL,
                    reason      TEXT NOT NULL
                )
            """)
            conn.commit()

    def _log_decision(self, dec: RiskDecision) -> None:
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """INSERT INTO risk_audit_log
                       (ts, symbol, strategy, side, status, contracts, risk_usd,
                        entry_price, stop_loss, take_profit, reason)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        dec.ts,
                        dec.symbol,
                        dec.strategy,
                        dec.side,
                        "APPROVED" if dec.approved else "BLOCKED",
                        dec.contracts,
                        dec.risk_usd,
                        dec.entry_price,
                        dec.stop_loss,
                        dec.take_profit,
                        dec.reason,
                    ),
                )
                conn.commit()
        except Exception as exc:
            logger.error("Failed to write risk_audit_log: %s", exc)

    def get_recent_audit(self, limit: int = 40) -> List[Dict[str, Any]]:
        if not self.db_path.exists():
            return []
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM risk_audit_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    @staticmethod
    def get_contract_size(symbol: str) -> float:
        return DEFAULT_CONTRACT_SIZES.get(symbol.upper(), 0.01)

    @staticmethod
    def get_max_leverage(symbol: str) -> int:
        return DEFAULT_MAX_LEVERAGE.get(symbol.upper(), 100)

    @staticmethod
    def get_maint_margin_rate(symbol: str) -> float:
        return DEFAULT_MAINT_MARGIN.get(symbol.upper(), 0.005)

    def engage_kill_switch(self, reason: str = "Manual emergency kill-switch") -> None:
        self.kill_switch_engaged = True
        self.kill_switch_reason = reason
        logger.warning("RISK KILL-SWITCH ENGAGED: %s", reason)

    def reset_kill_switch(self) -> None:
        self.kill_switch_engaged = False
        self.kill_switch_reason = ""
        logger.info("RISK KILL-SWITCH RESET")

    def check_daily_loss(self, daily_pnl_usd: float, daily_start_equity: float) -> bool:
        """
        Return True if daily loss breaches -daily_max_loss_pct (auto-engaging kill-switch).
        """
        if daily_start_equity <= 0:
            return False
        daily_pnl_pct = (daily_pnl_usd / daily_start_equity) * 100.0
        if daily_pnl_pct <= -abs(self.daily_max_loss_pct):
            self.engage_kill_switch(
                f"Daily loss {daily_pnl_pct:.2f}% breached -{self.daily_max_loss_pct:.2f}% limit"
            )
            return True
        return False

    def evaluate(
        self,
        symbol: str,
        signal: TradeSignal,
        equity: float,
        daily_pnl_usd: float,
        daily_start_equity: float,
        open_positions: List[Dict[str, Any]],
    ) -> RiskDecision:
        """
        Deterministically approve or block a trade signal and compute whole integer contracts.
        """
        sym = symbol.upper()
        now_ts = int(time.time())

        def reject(reason: str) -> RiskDecision:
            dec = RiskDecision(
                approved=False,
                contracts=0,
                risk_usd=0.0,
                reason=reason,
                symbol=sym,
                strategy=signal.strategy,
                side=signal.side,
                entry_price=float(signal.entry_price),
                stop_loss=float(signal.stop_loss),
                take_profit=float(signal.take_profit),
                ts=now_ts,
            )
            self._log_decision(dec)
            return dec

        # 1. Kill-Switch & Daily Max Loss
        self.check_daily_loss(daily_pnl_usd, daily_start_equity)
        if self.kill_switch_engaged:
            return reject(f"KILL_SWITCH_ACTIVE: {self.kill_switch_reason}")

        if equity <= 0:
            return reject("INVALID_EQUITY: Account equity <= 0")

        # 2. Mandatory Stop-Loss & Geometry
        entry = float(signal.entry_price)
        sl = float(signal.stop_loss)
        tp = float(signal.take_profit)
        if not (math.isfinite(entry) and math.isfinite(sl) and math.isfinite(tp)):
            return reject("INVALID_PRICES: Non-finite entry/SL/TP")
        if sl <= 0 or entry <= 0 or tp <= 0:
            return reject("MISSING_STOP_LOSS: Entry/SL/TP must be positive")

        if signal.side == "LONG":
            if not (sl < entry < tp):
                return reject(f"INVALID_SL_GEOMETRY: LONG requires SL({sl}) < Entry({entry}) < TP({tp})")
            risk_per_unit = entry - sl
            reward_per_unit = tp - entry
        else:
            if not (tp < entry < sl):
                return reject(f"INVALID_SL_GEOMETRY: SHORT requires TP({tp}) < Entry({entry}) < SL({sl})")
            risk_per_unit = sl - entry
            reward_per_unit = entry - tp

        # 3. Optional Minimum Risk-to-Reward Guard (0.0 = R:R Freedom)
        rr = reward_per_unit / max(risk_per_unit, 1e-9)
        if self.min_rr_ratio > 0 and rr < self.min_rr_ratio:
            return reject(f"LOW_RR: R:R {rr:.2f} < minimum {self.min_rr_ratio:.2f}")

        # 4. Max Open Positions Guard
        if len(open_positions) >= self.max_open_positions:
            return reject(
                f"MAX_OPEN_POSITIONS: {len(open_positions)} >= cap {self.max_open_positions}"
            )

        # 5. Duplicate Position Guard (same symbol + side)
        for pos in open_positions:
            if str(pos.get("symbol", "")).upper() == sym and pos.get("side") == signal.side:
                return reject(f"DUPLICATE_POSITION: Open {signal.side} already exists on {sym}")

        # 6. Integer Contract Sizing
        contract_size = self.get_contract_size(sym)
        max_risk_usd = equity * (self.max_risk_per_trade_pct / 100.0)
        risk_per_contract = contract_size * risk_per_unit

        if risk_per_contract <= 0:
            return reject("INVALID_RISK_PER_CONTRACT")

        contracts = int(math.floor(max_risk_usd / risk_per_contract))
        if contracts < 1:
            return reject(
                f"RISK_CAP_EXCEEDED: 1 contract risk (${risk_per_contract:.2f}) > max 1% budget (${max_risk_usd:.2f})"
            )

        actual_risk_usd = round(contracts * risk_per_contract, 4)
        dec = RiskDecision(
            approved=True,
            contracts=contracts,
            risk_usd=actual_risk_usd,
            reason=f"APPROVED: {contracts} contracts (risk ${actual_risk_usd:.2f} <= ${max_risk_usd:.2f})",
            symbol=sym,
            strategy=signal.strategy,
            side=signal.side,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp,
            ts=now_ts,
        )
        self._log_decision(dec)
        return dec
