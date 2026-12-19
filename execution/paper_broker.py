"""
Quant Hydra — execution/paper_broker.py
=========================================
Phase 4 Virtual Delta Exchange India Perpetual Futures Simulator.

Replicates Delta Exchange India rules with 100% virtual paper balance:
    • Exact symbol specs:
        - ETHUSD  : 0.01 ETH/lot,  200x max lev, 0.25% maint margin
        - BTCUSD  : 0.001 BTC/lot, 200x max lev, 0.25% maint margin
        - XAUTUSD : 0.001 XAUT/lot,100x max lev, 0.50% maint margin
        - SOLUSD  : 1.0 SOL/lot,   100x max lev, 0.50% maint margin
        - XRPUSD  : 1.0 XRP/lot,   100x max lev, 0.50% maint margin
    • Maker 0.02% / Taker 0.05% + 18% GST on trading fees + 0.08% slippage
    • Isolated & Cross margin modes, leverage slider (1x..max_leverage)
    • Exact Liquidation Price calculation & automatic Virtual Liquidation
    • 8-hour simulated funding credits/debits
    • Deterministic RiskGatekeeper enforcement + SQLite persistence + Telegram alerts
"""

from __future__ import annotations

import logging
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Set, Tuple

import pandas as pd

from backtest.engine import drop_unclosed_last_candle
from backend.tradeguard import TradeGuardEngine, compute_edge_score
from core.config import cfg
from core.features import compute_features
from core.quant_models.adversarial_committee import format_post_mortem_lesson
from core.storage import record_decision_memory_sync
from core.strategies import STRATEGY_NAMES, TradeSignal, get_strategy
from core.strategies.base import infer_resolution_from_df
from notifications.telegram_bot import TelegramAlertBot
from risk.gatekeeper import RiskGatekeeper

logger = logging.getLogger(__name__)
_UNSET: Any = object()


def calc_liquidation_price(
    side: Literal["LONG", "SHORT"],
    entry_price: float,
    leverage: float,
    maint_margin_rate: float,
    margin_mode: Literal["isolated", "cross"] = "isolated",
    cross_equity_buffer: float = 0.0,
    notional: float = 0.0,
) -> float:
    """
    Exact Delta Exchange India Liquidation Price formula.
    Isolated:
        LONG : Entry * (1 - (1 / Leverage) + Maintenance_Margin_Rate)
        SHORT: Entry * (1 + (1 / Leverage) - Maintenance_Margin_Rate)
    Cross:
        Expands effective margin buffer by available cross account equity.
    """
    lev = max(1.0, float(leverage))
    if margin_mode == "cross" and notional > 0 and cross_equity_buffer > 0:
        init_margin = notional / lev
        eff_lev = max(1.0, notional / max(init_margin + cross_equity_buffer, 1e-6))
    else:
        eff_lev = lev

    if side == "LONG":
        liq = entry_price * (1.0 - (1.0 / eff_lev) + maint_margin_rate)
        return round(max(0.01, liq), 4)
    else:
        liq = entry_price * (1.0 + (1.0 / eff_lev) - maint_margin_rate)
        return round(liq, 4)


class PaperBroker:
    """Virtual Delta Exchange India perpetual futures simulator."""

    def __init__(
        self,
        initial_capital: Optional[float] = None,
        sl_mode: Literal["intrabar", "candle_close"] = "candle_close",
        db_path: Optional[Path] = None,
        gatekeeper: Optional[RiskGatekeeper] = None,
        notifier: Optional[TelegramAlertBot] = None,
    ) -> None:
        rc = cfg.get("risk", {})
        fc = cfg.get("fees", {})
        self.initial_capital = float(
            initial_capital if initial_capital is not None else rc.get("paper_initial_capital", 10000.0)
        )
        self.taker_fee = float(fc.get("taker", 0.0005))
        self.maker_fee = float(fc.get("maker", 0.0002))
        self.gst_rate = float(fc.get("gst_rate", 0.18))
        self.usd_to_inr = float(fc.get("usd_to_inr", 85.0))
        self.slippage_pct = 0.0008
        self.post_sl_cooldown_bars = 3
        self.sl_mode: Literal["intrabar", "candle_close"] = sl_mode

        self.db_path = Path(db_path) if db_path is not None else Path(cfg["data"]["sqlite_db"])
        self.gatekeeper = gatekeeper or RiskGatekeeper(db_path=self.db_path)
        self.tradeguard = TradeGuardEngine(db_path=self.db_path)
        self.notifier = notifier or TelegramAlertBot()

        self.running: bool = False
        self.enabled_strategies: Dict[str, bool] = {
            "rp-strategy": True,
            "brad-goh-market-structure": False,
            "session-orb": False,
            "retracement_finder": False,
        }

        self.equity: float = self.initial_capital
        self.daily_start_equity: float = self.initial_capital
        self.realized_pnl: float = 0.0
        self.last_mark_prices: Dict[str, float] = {}

        self.execution_funnel: Dict[str, int] = {
            "generated": 0,
            "approved": 0,
            "blocked": 0,
            "filled": 0,
        }

        self._seen_signals: Set[Tuple[str, str, int]] = set()
        self._last_sl_bar_ts: Dict[str, int] = {}
        self._last_eval_bar_ts: Dict[str, int] = {}
        self._init_tables()
        self._hydrate_from_db()

    # ------------------------------------------------------------------ #
    def _init_tables(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS paper_trades (
                    id                INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol            TEXT NOT NULL,
                    strategy          TEXT NOT NULL,
                    side              TEXT NOT NULL,
                    status            TEXT NOT NULL,
                    order_type        TEXT DEFAULT 'market',
                    margin_mode       TEXT DEFAULT 'isolated',
                    leverage          REAL DEFAULT 10.0,
                    contracts         INTEGER NOT NULL,
                    contract_size     REAL NOT NULL,
                    entry_price       REAL NOT NULL,
                    mark_price        REAL NOT NULL,
                    exit_price        REAL,
                    stop_loss         REAL NOT NULL,
                    take_profit       REAL NOT NULL,
                    initial_margin    REAL DEFAULT 0.0,
                    liquidation_price REAL DEFAULT 0.0,
                    entry_fee         REAL NOT NULL,
                    exit_fee          REAL DEFAULT 0.0,
                    gst_paid          REAL DEFAULT 0.0,
                    funding_pnl       REAL DEFAULT 0.0,
                    unrealized_pnl    REAL DEFAULT 0.0,
                    realized_pnl      REAL DEFAULT 0.0,
                    mfe_r             REAL DEFAULT 0.0,
                    mae_r             REAL DEFAULT 0.0,
                    exit_reason       TEXT,
                    reason            TEXT,
                    opened_at         INTEGER NOT NULL,
                    closed_at         INTEGER
                )
            """)
            # Graceful schema migration for existing SQLite files from earlier phase
            existing_cols = {
                row[1] for row in conn.execute("PRAGMA table_info(paper_trades)").fetchall()
            }
            migrations = {
                "order_type": "TEXT DEFAULT 'market'",
                "margin_mode": "TEXT DEFAULT 'isolated'",
                "leverage": "REAL DEFAULT 10.0",
                "initial_margin": "REAL DEFAULT 0.0",
                "liquidation_price": "REAL DEFAULT 0.0",
                "gst_paid": "REAL DEFAULT 0.0",
                "funding_pnl": "REAL DEFAULT 0.0",
            }
            for col_name, col_def in migrations.items():
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE paper_trades ADD COLUMN {col_name} {col_def}")
            conn.commit()

    def _hydrate_from_db(self) -> None:
        if not self.db_path.exists():
            return
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(realized_pnl), 0.0) FROM paper_trades WHERE status='CLOSED'"
            ).fetchone()
            closed_pnl = float(row[0] or 0.0)
            self.realized_pnl = closed_pnl
            self.equity = round(self.initial_capital + closed_pnl, 4)

    def _fetch_positions(self, status: Literal["OPEN", "PENDING", "CLOSED"], limit: int = 100) -> List[Dict[str, Any]]:
        if not self.db_path.exists():
            return []
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM paper_trades WHERE status=? ORDER BY id DESC LIMIT ?",
                (status, limit),
            ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                # Treat 0.0 / non-positive brackets stored for legacy NOT NULL compatibility as unset (None)
                if d.get("stop_loss") is not None and float(d["stop_loss"]) <= 0:
                    d["stop_loss"] = None
                if d.get("take_profit") is not None and float(d["take_profit"]) <= 0:
                    d["take_profit"] = None
                out.append(d)
            return out

    def get_open_positions(self) -> List[Dict[str, Any]]:
        return self._fetch_positions("OPEN", limit=50)

    def get_pending_orders(self) -> List[Dict[str, Any]]:
        return self._fetch_positions("PENDING", limit=50)

    def get_closed_trades(self, limit: int = 50) -> List[Dict[str, Any]]:
        return self._fetch_positions("CLOSED", limit=limit)

    @property
    def used_margin(self) -> float:
        return round(sum(float(p.get("initial_margin") or 0.0) for p in self.get_open_positions()), 4)

    @property
    def unrealized_pnl(self) -> float:
        return round(sum(float(p.get("unrealized_pnl") or 0.0) for p in self.get_open_positions()), 4)

    @property
    def available_margin(self) -> float:
        return round(max(0.0, self.equity + self.unrealized_pnl - self.used_margin), 4)

    @property
    def daily_pnl(self) -> float:
        return round(self.realized_pnl + self.unrealized_pnl, 4)

    # ------------------------------------------------------------------ #
    def get_symbol_specs(self) -> Dict[str, Dict[str, Any]]:
        specs: Dict[str, Dict[str, Any]] = {}
        for item in cfg.get("symbols", {}).get("all", []):
            sym = str(item["symbol"]).upper()
            specs[sym] = {
                "symbol": sym,
                "contract_size": self.gatekeeper.get_contract_size(sym),
                "max_leverage": self.gatekeeper.get_max_leverage(sym),
                "maint_margin_rate": self.gatekeeper.get_maint_margin_rate(sym),
                "maker_fee": self.maker_fee,
                "taker_fee": self.taker_fee,
                "gst_rate": self.gst_rate,
            }
        return specs

    def reset_virtual_balance(self, new_balance: float = 10000.0) -> Dict[str, Any]:
        """Reset all virtual positions and reset account balance cleanly."""
        bal = max(100.0, float(new_balance))
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM paper_trades")
            conn.execute("DELETE FROM risk_audit_log")
            conn.commit()
        self.initial_capital = bal
        self.equity = bal
        self.daily_start_equity = bal
        self.realized_pnl = 0.0
        self.execution_funnel = {"generated": 0, "approved": 0, "blocked": 0, "filled": 0}
        self._seen_signals.clear()
        self._last_sl_bar_ts.clear()
        self.gatekeeper.reset_kill_switch()
        self.tradeguard.mark_session_reset()
        return self.get_status()

    # ------------------------------------------------------------------ #
    async def place_manual_order(
        self,
        symbol: str,
        side: Literal["LONG", "SHORT"],
        lots: int,
        leverage: float = 10.0,
        margin_mode: Literal["isolated", "cross"] = "isolated",
        order_type: Literal["market", "limit", "maker_only"] = "market",
        limit_price: Optional[float] = None,
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None,
        current_mark_price: Optional[float] = None,
        enforce_tradeguard: bool = False,
        htf_bias: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Place a Delta Exchange India virtual order with exact leverage, margin,
        maker/taker fee + 18% GST, and liquidation price computation.
        """
        sym = symbol.upper()
        if self.gatekeeper.kill_switch_engaged:
            raise ValueError(f"Kill-switch active: {self.gatekeeper.kill_switch_reason}")
        if enforce_tradeguard:
            tg_dec = self.tradeguard.evaluate_guardrails(symbol=sym, side=side, htf_bias=htf_bias)
            if not tg_dec["allowed"]:
                raise ValueError(f"TradeGuard Blocked: {tg_dec['primary_reason']}")

        max_lev = float(self.gatekeeper.get_max_leverage(sym))
        lev = min(max(1.0, float(leverage)), max_lev)
        qty = max(1, int(lots))
        c_size = self.gatekeeper.get_contract_size(sym)
        mmr = self.gatekeeper.get_maint_margin_rate(sym)

        ref_price = float(
            limit_price
            if order_type in ("limit", "maker_only") and limit_price and limit_price > 0
            else (current_mark_price or self.last_mark_prices.get(sym) or 0.0)
        )
        if ref_price <= 0:
            raise ValueError(f"No live reference price available for {sym}")

        if order_type == "market":
            fill_price = ref_price * (1.0 + self.slippage_pct) if side == "LONG" else ref_price * (1.0 - self.slippage_pct)
            fee_rate = self.taker_fee
            status = "OPEN"
        else:
            fill_price = ref_price
            fee_rate = self.maker_fee
            # If limit crosses market immediately (and not maker_only), fill immediately
            mkt = float(current_mark_price or self.last_mark_prices.get(sym) or ref_price)
            crosses = (side == "LONG" and fill_price >= mkt) or (side == "SHORT" and fill_price <= mkt)
            if order_type == "maker_only" and crosses:
                raise ValueError("Maker-Only order would cross the book immediately (post-only rejected).")
            status = "OPEN" if crosses else "PENDING"

        notional = qty * c_size * fill_price
        initial_margin = notional / lev
        entry_fee = notional * fee_rate
        entry_gst = entry_fee * self.gst_rate
        required_funds = initial_margin + entry_fee + entry_gst

        avail = self.available_margin
        if required_funds > avail:
            raise ValueError(
                f"Insufficient virtual margin: required ${required_funds:.2f}, available ${avail:.2f}"
            )

        # Default bracket SL/TP if user left optional
        sl = float(stop_loss) if stop_loss and stop_loss > 0 else (
            round(fill_price * (0.985 if side == "LONG" else 1.015), 4)
        )
        tp = float(take_profit) if take_profit and take_profit > 0 else (
            round(fill_price * (1.03 if side == "LONG" else 0.97), 4)
        )

        liq_price = calc_liquidation_price(
            side=side,
            entry_price=fill_price,
            leverage=lev,
            maint_margin_rate=mmr,
            margin_mode=margin_mode,
            cross_equity_buffer=max(0.0, avail - initial_margin),
            notional=notional,
        )

        now_ts = int(time.time())
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute(
                """INSERT INTO paper_trades
                   (symbol, strategy, side, status, order_type, margin_mode, leverage,
                    contracts, contract_size, entry_price, mark_price, stop_loss, take_profit,
                    initial_margin, liquidation_price, entry_fee, gst_paid,
                    unrealized_pnl, mfe_r, mae_r, reason, opened_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    sym,
                    "manual_delta_ticket",
                    side,
                    status,
                    order_type,
                    margin_mode,
                    lev,
                    qty,
                    c_size,
                    round(fill_price, 4),
                    round(fill_price, 4),
                    round(sl, 4),
                    round(tp, 4),
                    round(initial_margin, 4),
                    liq_price,
                    round(entry_fee, 4),
                    round(entry_gst, 4),
                    round(-(entry_fee + entry_gst), 4) if status == "OPEN" else 0.0,
                    0.0,
                    0.0,
                    f"Manual {order_type.upper()} {int(lev)}x {margin_mode}",
                    now_ts,
                ),
            )
            pos_id = int(cur.lastrowid)
            conn.commit()

        self.last_mark_prices[sym] = fill_price
        if status == "OPEN":
            self.execution_funnel["filled"] += 1
            await self.notifier.send_alert(
                "NEW_PAPER_ENTRY",
                f"Manual {side} {sym} @ ${fill_price:.2f} ({int(lev)}x {margin_mode})",
                {
                    "lots": qty,
                    "margin_usd": round(initial_margin, 2),
                    "liq_price": liq_price,
                    "fee_plus_gst": round(entry_fee + entry_gst, 4),
                },
            )

        return {"status": status, "position_id": pos_id, "liquidation_price": liq_price}

    # ------------------------------------------------------------------ #
    async def submit_signal(
        self,
        symbol: str,
        signal: TradeSignal,
        deduplicate: bool = True,
        leverage: float = 10.0,
        margin_mode: Literal["isolated", "cross"] = "isolated",
    ) -> Dict[str, Any]:
        """
        Pass a TradeSignal through RiskGatekeeper and open a virtual Delta position.
        """
        sym = symbol.upper()
        sig_key = (sym, signal.strategy, int(signal.timestamp))
        if deduplicate and sig_key in self._seen_signals:
            return {"status": "skipped_duplicate"}
        if deduplicate:
            self._seen_signals.add(sig_key)

        self.execution_funnel["generated"] += 1
        open_positions = self.get_open_positions()

        decision = self.gatekeeper.evaluate(
            symbol=sym,
            signal=signal,
            equity=self.equity + self.unrealized_pnl,
            daily_pnl_usd=self.daily_pnl,
            daily_start_equity=self.daily_start_equity,
            open_positions=open_positions,
        )

        if not decision.approved:
            self.execution_funnel["blocked"] += 1
            if self.gatekeeper.kill_switch_engaged:
                await self.notifier.send_alert(
                    "RISK_KILL_SWITCH",
                    "Kill-Switch Triggered — New Entries Halted",
                    {"symbol": sym, "reason": decision.reason},
                )
            return {"status": "blocked", "decision": decision.to_dict()}

        self.execution_funnel["approved"] += 1

        raw_entry = float(signal.entry_price)
        entry_fill = (
            raw_entry * (1.0 + self.slippage_pct)
            if signal.side == "LONG"
            else raw_entry * (1.0 - self.slippage_pct)
        )
        c_size = self.gatekeeper.get_contract_size(sym)
        mmr = self.gatekeeper.get_maint_margin_rate(sym)
        lev = min(max(1.0, float(leverage)), float(self.gatekeeper.get_max_leverage(sym)))
        notional = decision.contracts * c_size * entry_fill
        initial_margin = notional / lev
        entry_fee = notional * self.taker_fee
        entry_gst = entry_fee * self.gst_rate

        liq_price = calc_liquidation_price(
            side=signal.side,
            entry_price=entry_fill,
            leverage=lev,
            maint_margin_rate=mmr,
            margin_mode=margin_mode,
            cross_equity_buffer=max(0.0, self.available_margin - initial_margin),
            notional=notional,
        )

        now_ts = int(time.time())
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute(
                """INSERT INTO paper_trades
                   (symbol, strategy, side, status, order_type, margin_mode, leverage,
                    contracts, contract_size, entry_price, mark_price, stop_loss, take_profit,
                    initial_margin, liquidation_price, entry_fee, gst_paid,
                    unrealized_pnl, mfe_r, mae_r, reason, opened_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    sym,
                    signal.strategy,
                    signal.side,
                    "OPEN",
                    "market",
                    margin_mode,
                    lev,
                    decision.contracts,
                    c_size,
                    round(entry_fill, 4),
                    round(entry_fill, 4),
                    round(float(signal.stop_loss), 4),
                    round(float(signal.take_profit), 4),
                    round(initial_margin, 4),
                    liq_price,
                    round(entry_fee, 4),
                    round(entry_gst, 4),
                    round(-(entry_fee + entry_gst), 4),
                    0.0,
                    0.0,
                    signal.reason,
                    now_ts,
                ),
            )
            pos_id = int(cur.lastrowid)
            conn.commit()

        self.execution_funnel["filled"] += 1
        self.last_mark_prices[sym] = entry_fill

        await self.notifier.send_alert(
            "NEW_PAPER_ENTRY",
            f"{signal.side} {sym} ({signal.strategy})",
            {
                "contracts": decision.contracts,
                "entry": round(entry_fill, 4),
                "stop_loss": round(float(signal.stop_loss), 4),
                "take_profit": round(float(signal.take_profit), 4),
                "liq_price": liq_price,
                "risk_usd": decision.risk_usd,
            },
        )
        return {"status": "filled", "position_id": pos_id, "decision": decision.to_dict()}

    # ------------------------------------------------------------------ #
    async def close_position(
        self,
        position_id: int,
        exit_price: Optional[float] = None,
        exit_reason: str = "MANUAL_CLOSE",
    ) -> Optional[Dict[str, Any]]:
        """Close an open virtual position, deducting fees + 18% GST and funding."""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM paper_trades WHERE id=? AND status='OPEN'",
                (position_id,),
            ).fetchone()
            if row is None:
                return None
            pos = dict(row)

        sym = str(pos["symbol"])
        side = str(pos["side"])
        qty = int(pos["contracts"])
        c_size = float(pos["contract_size"])
        entry_fill = float(pos["entry_price"])
        entry_fee = float(pos["entry_fee"])
        entry_gst = float(pos.get("gst_paid") or (entry_fee * self.gst_rate))
        funding_pnl = float(pos.get("funding_pnl") or 0.0)
        init_margin = float(pos.get("initial_margin") or 0.0)

        raw_exit = float(exit_price or self.last_mark_prices.get(sym) or pos["mark_price"] or entry_fill)
        if exit_reason == "LIQUIDATED":
            exit_fill = float(pos.get("liquidation_price") or raw_exit)
            exit_fee = qty * c_size * exit_fill * self.taker_fee
            exit_gst = exit_fee * self.gst_rate
            # Liquidation wipes out position's isolated margin + fees/GST
            realized = -(init_margin + entry_fee + entry_gst + exit_fee + exit_gst) + funding_pnl
        else:
            exit_fill = (
                raw_exit * (1.0 - self.slippage_pct)
                if side == "LONG"
                else raw_exit * (1.0 + self.slippage_pct)
            )
            exit_fee_rate = self.maker_fee if exit_reason == "TP_HIT" else self.taker_fee
            exit_fee = qty * c_size * exit_fill * exit_fee_rate
            exit_gst = exit_fee * self.gst_rate

            if side == "LONG":
                gross_pnl = (exit_fill - entry_fill) * qty * c_size
            else:
                gross_pnl = (entry_fill - exit_fill) * qty * c_size

            realized = gross_pnl - entry_fee - exit_fee - entry_gst - exit_gst + funding_pnl

        total_gst = entry_gst + exit_gst
        now_ts = int(time.time())

        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """UPDATE paper_trades
                   SET status='CLOSED', exit_price=?, mark_price=?, exit_fee=?, gst_paid=?,
                       unrealized_pnl=0.0, realized_pnl=?, exit_reason=?, closed_at=?
                   WHERE id=?""",
                (
                    round(exit_fill, 4),
                    round(exit_fill, 4),
                    round(exit_fee, 4),
                    round(total_gst, 4),
                    round(realized, 4),
                    exit_reason,
                    now_ts,
                    position_id,
                ),
            )
            conn.commit()

        self.realized_pnl = round(self.realized_pnl + realized, 4)
        self.equity = round(max(0.0, self.initial_capital + self.realized_pnl), 4)
        if ("SL" in exit_reason) or (exit_reason == "LIQUIDATED"):
            self._last_sl_bar_ts[sym] = self._last_eval_bar_ts.get(sym, now_ts)

        # Record Settle-and-Reflect Post-Mortem lesson in `decision_memory`
        try:
            sl_val = float(pos.get("stop_loss") or 0.0)
            risk_dollar = abs(entry_fill - sl_val) * qty * c_size if sl_val > 0 else max(init_margin, 1.0)
            r_mult = round(realized / max(risk_dollar, 1e-6), 3)
            opened_dt = datetime.fromtimestamp(int(pos.get("opened_at") or now_ts), tz=timezone.utc)
            ist_mins = ((opened_dt.hour * 60 + opened_dt.minute) + 330) % 1440
            sess = (
                "ASIA" if 330 <= ist_mins < 750 else
                "LONDON" if 750 <= ist_mins < 1110 else
                "NY_OVERLAP" if 1110 <= ist_mins < 1350 else
                "OFF_PEAK"
            )
            strat_id = str(pos.get("strategy") or "manual_delta_ticket")
            outcome, lesson_txt = format_post_mortem_lesson(
                symbol=sym,
                strategy=strat_id,
                side=side,
                session=sess,
                regime="LiveMarket",
                exit_reason=exit_reason,
                r_multiple=r_mult,
                net_pnl=realized,
            )
            record_decision_memory_sync(
                symbol=sym,
                strategy=strat_id,
                session=sess,
                regime="LiveMarket",
                outcome=outcome,
                r_multiple=r_mult,
                lesson_text=lesson_txt,
                side=side,
                net_pnl=realized,
                source="paper",
                ts=now_ts,
                db_path=self.db_path,
            )
            # Auto-log settled trade into TradeGuard trade_journal
            tp_val = float(pos.get("take_profit") or 0.0)
            planned_rr = (
                abs(tp_val - entry_fill) / max(abs(entry_fill - sl_val), 1e-6)
                if (tp_val > 0 and sl_val > 0)
                else 2.0
            )
            chk = self.tradeguard.get_checklist()
            self.tradeguard.log_trade_journal(
                paper_trade_id=position_id,
                symbol=sym,
                strategy=strat_id,
                side=side,
                session=sess,
                entry_price=entry_fill,
                exit_price=exit_fill,
                rr_planned=planned_rr,
                realized_r=r_mult,
                net_pnl=realized,
                mfe_r=float(pos.get("mfe_r") or 0.0),
                mae_r=float(pos.get("mae_r") or 0.0),
                rule_compliant=bool(chk.get("completed", True) and sl_val > 0),
                exit_reason=exit_reason,
                opened_at=int(pos.get("opened_at") or now_ts),
                closed_at=now_ts,
            )
        except Exception as exc:
            logger.debug("Post-mortem decision memory log skipped: %s", exc)

        event_type = (
            "VIRTUAL_LIQUIDATION"
            if exit_reason == "LIQUIDATED"
            else "TAKE_PROFIT_HIT"
            if "TP" in exit_reason
            else "STOP_LOSS_HIT"
            if "SL" in exit_reason
            else "PAPER_EXIT"
        )
        await self.notifier.send_alert(
            event_type,
            f"Closed {side} {sym} ({exit_reason})",
            {
                "exit_price": round(exit_fill, 4),
                "realized_pnl": f"${realized:+.2f}",
                "gst_paid": f"${total_gst:.4f}",
                "equity": f"${self.equity:.2f}",
            },
        )

        return {
            "id": position_id,
            "symbol": sym,
            "side": side,
            "exit_price": round(exit_fill, 4),
            "realized_pnl": round(realized, 4),
            "gst_paid": round(total_gst, 4),
            "exit_reason": exit_reason,
        }

    async def close_all_positions(self, reason: str = "KILL_SWITCH_FLATTEN") -> List[Dict[str, Any]]:
        closed = []
        for pos in self.get_open_positions():
            res = await self.close_position(int(pos["id"]), exit_reason=reason)
            if res:
                closed.append(res)
        return closed

    async def update_position_brackets(
        self,
        position_id: int,
        stop_loss: Any = _UNSET,
        take_profit: Any = _UNSET,
    ) -> Optional[Dict[str, Any]]:
        """
        Update or clear Stop-Loss / Take-Profit on an OPEN (or PENDING) paper position.
        Pass `None` (or `<= 0`) explicitly to remove a bracket; pass `_UNSET` to keep it unchanged.
        """
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM paper_trades WHERE id=? AND status IN ('OPEN', 'PENDING')",
                (position_id,),
            ).fetchone()
            if row is None:
                return None

            cur_sl = float(row["stop_loss"] or 0.0)
            cur_tp = float(row["take_profit"] or 0.0)

            if stop_loss is _UNSET:
                new_sl_db = cur_sl
            elif stop_loss is None or float(stop_loss) == 0.0:
                new_sl_db = 0.0
            else:
                v = float(stop_loss)
                if v < 0:
                    raise ValueError("stop_loss must be non-negative")
                new_sl_db = round(v, 4)

            if take_profit is _UNSET:
                new_tp_db = cur_tp
            elif take_profit is None or float(take_profit) == 0.0:
                new_tp_db = 0.0
            else:
                v = float(take_profit)
                if v < 0:
                    raise ValueError("take_profit must be non-negative")
                new_tp_db = round(v, 4)

            conn.execute(
                "UPDATE paper_trades SET stop_loss=?, take_profit=? WHERE id=?",
                (new_sl_db, new_tp_db, position_id),
            )
            conn.commit()
            updated = dict(
                conn.execute("SELECT * FROM paper_trades WHERE id=?", (position_id,)).fetchone()
            )

        if updated.get("stop_loss") is not None and float(updated["stop_loss"]) <= 0:
            updated["stop_loss"] = None
        if updated.get("take_profit") is not None and float(updated["take_profit"]) <= 0:
            updated["take_profit"] = None
        return updated

    # ------------------------------------------------------------------ #
    async def apply_funding_interval(self, symbol: str, funding_rate: float) -> None:
        """Apply simulated 8-hour funding credit/debit to open virtual positions."""
        sym = symbol.upper()
        for pos in self.get_open_positions():
            if str(pos["symbol"]).upper() != sym:
                continue
            notional = int(pos["contracts"]) * float(pos["contract_size"]) * float(pos["mark_price"])
            # Positive funding rate: longs pay shorts; negative: shorts pay longs
            delta = -notional * funding_rate if pos["side"] == "LONG" else notional * funding_rate
            new_funding = round(float(pos.get("funding_pnl") or 0.0) + delta, 4)
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    "UPDATE paper_trades SET funding_pnl=? WHERE id=?",
                    (new_funding, int(pos["id"])),
                )
                conn.commit()

    # ------------------------------------------------------------------ #
    async def process_live_tick(
        self,
        symbol: str,
        mark_price: float,
        candle_closed: bool = False,
        candle_close_price: Optional[float] = None,
    ) -> None:
        """
        Update pending limit fills, live unrealized PnL, MFE/MAE, TP/SL exits,
        and automatic Virtual Liquidation checks.
        """
        if mark_price <= 0:
            return
        sym = symbol.upper()
        self.last_mark_prices[sym] = mark_price

        # 1. Check pending limit orders for fills
        for pnd in self.get_pending_orders():
            if str(pnd["symbol"]).upper() != sym:
                continue
            p_side = str(pnd["side"])
            lim_px = float(pnd["entry_price"])
            should_fill = (p_side == "LONG" and mark_price <= lim_px) or (
                p_side == "SHORT" and mark_price >= lim_px
            )
            if should_fill:
                fee = float(pnd["entry_fee"])
                gst = float(pnd.get("gst_paid") or 0.0)
                with sqlite3.connect(self.db_path) as conn:
                    conn.execute(
                        "UPDATE paper_trades SET status='OPEN', mark_price=?, unrealized_pnl=? WHERE id=?",
                        (round(mark_price, 4), round(-(fee + gst), 4), int(pnd["id"])),
                    )
                    conn.commit()
                self.execution_funnel["filled"] += 1

        # 2. Update open positions & check Liquidation / TP / SL
        open_positions = [p for p in self.get_open_positions() if str(p["symbol"]).upper() == sym]
        if not open_positions:
            return

        for pos in open_positions:
            pos_id = int(pos["id"])
            side = str(pos["side"])
            entry = float(pos["entry_price"])
            raw_sl = pos.get("stop_loss")
            raw_tp = pos.get("take_profit")
            sl: Optional[float] = float(raw_sl) if (raw_sl is not None and float(raw_sl) > 0) else None
            tp: Optional[float] = float(raw_tp) if (raw_tp is not None and float(raw_tp) > 0) else None
            liq = float(pos.get("liquidation_price") or 0.0)
            qty = int(pos["contracts"])
            c_size = float(pos["contract_size"])
            entry_fee = float(pos["entry_fee"])
            entry_gst = float(pos.get("gst_paid") or 0.0)
            funding_pnl = float(pos.get("funding_pnl") or 0.0)

            risk_unit = max(abs(entry - sl), 1e-6) if sl is not None else max(entry * 0.01, 1e-6)
            if side == "LONG":
                unreal = (mark_price - entry) * qty * c_size - entry_fee - entry_gst + funding_pnl
                fav_r = max(0.0, (mark_price - entry) / risk_unit)
                adv_r = max(0.0, (entry - mark_price) / risk_unit)
            else:
                unreal = (entry - mark_price) * qty * c_size - entry_fee - entry_gst + funding_pnl
                fav_r = max(0.0, (entry - mark_price) / risk_unit)
                adv_r = max(0.0, (mark_price - entry) / risk_unit)

            mfe_r = max(float(pos["mfe_r"] or 0.0), fav_r)
            mae_r = max(float(pos["mae_r"] or 0.0), adv_r)

            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    "UPDATE paper_trades SET mark_price=?, unrealized_pnl=?, mfe_r=?, mae_r=? WHERE id=?",
                    (round(mark_price, 4), round(unreal, 4), round(mfe_r, 3), round(mae_r, 3), pos_id),
                )
                conn.commit()

            # Check Virtual Liquidation FIRST
            if liq > 0:
                hit_liq = (mark_price <= liq) if side == "LONG" else (mark_price >= liq)
                if hit_liq:
                    await self.close_position(pos_id, exit_price=liq, exit_reason="LIQUIDATED")
                    continue

            # Check TP (only when TP bracket is active)
            if tp is not None:
                hit_tp = (mark_price >= tp) if side == "LONG" else (mark_price <= tp)
                if hit_tp:
                    await self.close_position(pos_id, exit_price=tp, exit_reason="TP_HIT")
                    continue

            # Check SL (only when SL bracket is active)
            if sl is not None:
                if self.sl_mode == "intrabar":
                    hit_sl = (mark_price <= sl) if side == "LONG" else (mark_price >= sl)
                    if hit_sl:
                        await self.close_position(pos_id, exit_price=sl, exit_reason="SL_INTRABAR")
                        continue
                else:
                    cat_sl = entry - 2.0 * risk_unit if side == "LONG" else entry + 2.0 * risk_unit
                    hit_cat = (mark_price <= cat_sl) if side == "LONG" else (mark_price >= cat_sl)
                    if hit_cat:
                        await self.close_position(pos_id, exit_price=cat_sl, exit_reason="SL_CATASTROPHIC")
                        continue
                    if candle_closed and candle_close_price is not None:
                        hit_close_sl = (
                            (candle_close_price <= sl) if side == "LONG" else (candle_close_price >= sl)
                        )
                        if hit_close_sl:
                            await self.close_position(
                                pos_id, exit_price=candle_close_price, exit_reason="SL_CANDLE_CLOSE"
                            )
                            continue

        if self.gatekeeper.check_daily_loss(self.daily_pnl, self.daily_start_equity):
            await self.notifier.send_alert(
                "RISK_KILL_SWITCH",
                "Daily Loss Limit Breached",
                {"daily_pnl": f"${self.daily_pnl:.2f}", "reason": self.gatekeeper.kill_switch_reason},
            )

    # ------------------------------------------------------------------ #
    async def evaluate_closed_candle(self, symbol: str, df_candles: pd.DataFrame) -> List[Dict[str, Any]]:
        if not self.running or df_candles.empty or len(df_candles) < 60:
            return []

        res_label = infer_resolution_from_df(df_candles, default="15m")
        df_closed, _ = drop_unclosed_last_candle(df_candles, resolution=res_label)
        if df_closed.empty or len(df_closed) < 60:
            return []

        sym = symbol.upper()
        latest_ts = int(df_closed.index[-1])
        self._last_eval_bar_ts[sym] = latest_ts

        # Enforce 3-bar post-SL cooldown before accepting fresh signals on the same symbol
        if sym in self._last_sl_bar_ts:
            sl_ts = int(self._last_sl_bar_ts[sym])
            bars_since_sl = int((df_closed.index > sl_ts).sum())
            if bars_since_sl < self.post_sl_cooldown_bars:
                return []

        if hasattr(df_closed, "attrs"):
            df_closed.attrs["resolution"] = res_label
        df_feat = compute_features(df_closed)
        if hasattr(df_feat, "attrs"):
            df_feat.attrs["resolution"] = res_label
        results: List[Dict[str, Any]] = []

        for strat_name, is_on in self.enabled_strategies.items():
            if not is_on:
                continue
            try:
                strat = get_strategy(strat_name)
                sigs = strat.generate_signals(df_feat)
                for sig in sigs:
                    if sig.timestamp == latest_ts:
                        res = await self.submit_signal(sym, sig)
                        results.append(res)
            except Exception as exc:
                logger.warning("Paper evaluation error (%s): %s", strat_name, exc)

        return results

    def get_status(self) -> Dict[str, Any]:
        open_pos = self.get_open_positions()
        pending_orders = self.get_pending_orders()
        closed_trades = self.get_closed_trades(limit=50)
        unreal = round(sum(float(p["unrealized_pnl"] or 0.0) for p in open_pos), 4)
        used_m = round(sum(float(p.get("initial_margin") or 0.0) for p in open_pos), 4)
        total_eq = round(self.equity + unreal, 4)
        avail_m = round(max(0.0, total_eq - used_m), 4)
        daily_pnl_usd = round(self.realized_pnl + unreal, 4)
        daily_pnl_pct = round(
            (daily_pnl_usd / self.daily_start_equity) * 100.0 if self.daily_start_equity > 0 else 0.0,
            2,
        )

        journal_entries = self.tradeguard.list_journal(limit=100)
        return {
            "running": self.running,
            "sl_mode": self.sl_mode,
            "initial_capital": self.initial_capital,
            "realized_equity": self.equity,
            "total_equity": total_eq,
            "used_margin_usd": used_m,
            "available_margin_usd": avail_m,
            "usd_to_inr": self.usd_to_inr,
            "gst_rate": self.gst_rate,
            "realized_pnl_usd": round(self.realized_pnl, 4),
            "unrealized_pnl_usd": unreal,
            "daily_pnl_usd": daily_pnl_usd,
            "daily_pnl_pct": daily_pnl_pct,
            "daily_max_loss_pct": self.gatekeeper.daily_max_loss_pct,
            "kill_switch_engaged": self.gatekeeper.kill_switch_engaged,
            "kill_switch_reason": self.gatekeeper.kill_switch_reason,
            "enabled_strategies": self.enabled_strategies,
            "available_strategies": STRATEGY_NAMES,
            "symbol_specs": self.get_symbol_specs(),
            "execution_funnel": dict(self.execution_funnel),
            "open_positions": open_pos,
            "pending_orders": pending_orders,
            "closed_trades": closed_trades,
            "risk_audit_log": self.gatekeeper.get_recent_audit(limit=30),
            "tradeguard": self.tradeguard.evaluate_guardrails(),
            "edge_score": compute_edge_score(journal_entries),
            "trade_journal": journal_entries[:30],
            "telegram_configured": self.notifier.is_configured,
        }
