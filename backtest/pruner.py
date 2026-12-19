"""
Quant Hydra — backtest/pruner.py
=================================
Phase 3 & 4 Strategy Variant Sweep & Multi-Strategy Pruning Matrix.

Supports:
    • Single-strategy parameter sweep (36 variants when strategy="trend_liquidity_sweep")
    • Multi-strategy side-by-side ranking across surviving positive-expectancy strategies
      (`rp-strategy`, `brad-goh-market-structure`, `session-orb`) with strict Survival Gate
    • Fast precomputed feature/structure caching across variants + Monte Carlo validation.
"""

from __future__ import annotations

import itertools
import logging
from typing import Any, Dict, List, Literal, Optional

import pandas as pd

from backtest.engine import (
    BacktestConfig,
    BacktestEngine,
    build_strategy_for_config,
    drop_unclosed_last_candle,
)
from backtest.quant_math import (
    evaluate_strategy_survival_gate,
    run_mcpt_and_walk_forward_gate,
    run_monte_carlo,
)
from core.features import compute_features
from core.storage import load_candles, upsert_strategy_promotion_sync
from core.strategies import EXTENDED_STRATEGY_NAMES, STRATEGY_NAMES, TradeSignal, get_strategy

logger = logging.getLogger(__name__)

StatusLabel = Literal["KEEP", "WATCH", "DROP"]


def classify_variant(
    profit_factor: float,
    net_pnl_usd: float,
    total_trades: int = 30,
    mc_p95_max_dd_pct: Optional[float] = None,
    oos_sharpe: Optional[float] = None,
    is_sharpe: Optional[float] = None,
) -> StatusLabel:
    """Classify a variant enforcing the Strategy Survival Gate (PF>=1.35, PnL>0, T>=30, MC DD<=30%)."""
    gate = evaluate_strategy_survival_gate(
        profit_factor=profit_factor,
        net_pnl_usd=net_pnl_usd,
        total_trades=total_trades,
        oos_sharpe=oos_sharpe,
        is_sharpe=is_sharpe,
        mc_p95_max_dd_pct=mc_p95_max_dd_pct,
    )
    if gate["passed"]:
        return "KEEP"
    if profit_factor >= 1.10 and net_pnl_usd > 0:
        return "WATCH"
    return "DROP"


def _variant_record(
    idx: int,
    cfg: BacktestConfig,
    metrics: Dict[str, Any],
    label: str,
    trades: Optional[List[Dict[str, Any]]] = None,
    mc_runs: int = 120,
) -> Dict[str, Any]:
    mc_dd: Optional[float] = None
    if trades:
        mc = run_monte_carlo(trades, initial_capital=float(cfg.initial_capital), n_runs=min(120, max(30, mc_runs)))
        mc_dd = float(mc.get("p95_max_drawdown_pct", 0.0))
    gate = evaluate_strategy_survival_gate(
        profit_factor=float(metrics["profit_factor"]),
        net_pnl_usd=float(metrics["net_pnl_usd"]),
        total_trades=int(metrics["total_trades"]),
        mc_p95_max_dd_pct=mc_dd,
    )
    status: StatusLabel = "KEEP" if gate["passed"] else (
        "WATCH" if float(metrics["profit_factor"]) >= 1.10 and float(metrics["net_pnl_usd"]) > 0 else "DROP"
    )
    return {
        "variant_id": f"V{idx:02d}",
        "strategy": cfg.strategy,
        "label": label,
        "sl_mode": cfg.sl_mode,
        "atr_sl_mult": cfg.atr_sl_mult,
        "rr_ratio": cfg.rr_ratio,
        "adx_min": cfg.adx_min,
        "status": status,
        "survival_passed": bool(gate["passed"]),
        "survival_reasons": gate["reasons"],
        "mc_p95_max_dd_pct": mc_dd,
        "total_trades": metrics["total_trades"],
        "win_rate_pct": metrics["win_rate_pct"],
        "profit_factor": metrics["profit_factor"],
        "net_pnl_usd": metrics["net_pnl_usd"],
        "net_pnl_pct": metrics["net_pnl_pct"],
        "max_drawdown_pct": metrics["max_drawdown_pct"],
        "sharpe_ratio": metrics["sharpe_ratio"],
        "expectancy_usd": metrics["expectancy_usd"],
        "total_fees_usd": metrics["total_fees_usd"],
    }


def run_pruning_matrix(
    df_ohlcv: pd.DataFrame,
    initial_capital: float = 10000.0,
    risk_per_trade_pct: float = 1.0,
    slippage_pct: float = 0.0010,
    strategy: str = "trend_liquidity_sweep",
    monte_carlo_runs: int = 300,
    resolution: Optional[str] = None,
    leverage: int = 10,
    fixed_margin_usd: Optional[float] = None,
    symbol: str = "ETHUSD",
) -> Dict[str, Any]:
    """
    Execute parameter/strategy sweep and return ranked KEEP/WATCH/DROP matrix.
    Precomputes features, simulation arrays, and per-strategy structural context ONCE
    on completed historical candles only.
    """
    if df_ohlcv.empty:
        raise ValueError("Cannot run pruning matrix on empty OHLCV DataFrame.")

    df_closed, _ = drop_unclosed_last_candle(df_ohlcv, resolution=resolution)
    df_feat = compute_features(df_closed)
    sim_cache = BacktestEngine.prepare_simulation_cache(df_closed, df_feat, resolution=resolution)
    df_ohlcv = df_closed

    variants: List[Dict[str, Any]] = []
    strategy_comparison: List[Dict[str, Any]] = []
    sig_cache: Dict[tuple, List[TradeSignal]] = {}
    ctx_cache: Dict[str, Any] = {}
    idx = 0

    def _get_signals(bt_cfg: BacktestConfig) -> List[TradeSignal]:
        key = (bt_cfg.strategy, bt_cfg.atr_sl_mult, bt_cfg.rr_ratio, bt_cfg.adx_min)
        if key not in sig_cache:
            if bt_cfg.strategy not in ctx_cache:
                ctx_cache[bt_cfg.strategy] = get_strategy(bt_cfg.strategy).prepare_context(df_feat)
            strat_obj = build_strategy_for_config(bt_cfg)
            sig_cache[key] = strat_obj.generate_signals(df_feat, context=ctx_cache[bt_cfg.strategy])
        return sig_cache[key]

    sl_modes: List[Literal["candle_close", "intrabar"]] = ["candle_close", "intrabar"]
    atr_mults = [1.2, 1.5, 2.0]
    rr_targets = [2.0, 2.5, 3.0]

    if strategy == "all":
        for strat_name in STRATEGY_NAMES:
            # Default comparison benchmark (candle_close, 1.5x ATR, 1:2.5 R:R)
            base_cfg = BacktestConfig(
                initial_capital=initial_capital,
                risk_per_trade_pct=risk_per_trade_pct,
                sl_mode="candle_close",
                strategy=strat_name,
                symbol=symbol,
                leverage=leverage,
                fixed_margin_usd=fixed_margin_usd,
                atr_sl_mult=1.5,
                rr_ratio=2.5,
                slippage_pct=slippage_pct,
            )
            base_sigs = _get_signals(base_cfg)
            base_res = BacktestEngine(base_cfg).simulate_from_signals(
                df_ohlcv,
                base_sigs,
                df_feat=df_feat,
                sim_cache=sim_cache,
                include_equity_curve=False,
            )
            bm = base_res.metrics
            mc = run_monte_carlo(
                base_res.trades,
                initial_capital=initial_capital,
                n_runs=monte_carlo_runs,
            )
            sg = evaluate_strategy_survival_gate(
                profit_factor=float(bm["profit_factor"]),
                net_pnl_usd=float(bm["net_pnl_usd"]),
                total_trades=int(bm["total_trades"]),
                mc_p95_max_dd_pct=float(mc["p95_max_drawdown_pct"]),
            )
            strategy_comparison.append({
                "strategy": strat_name,
                "status": classify_variant(
                    bm["profit_factor"],
                    bm["net_pnl_usd"],
                    total_trades=int(bm["total_trades"]),
                    mc_p95_max_dd_pct=float(mc["p95_max_drawdown_pct"]),
                ),
                "survival_passed": bool(sg["passed"]),
                "survival_reasons": sg["reasons"],
                **bm,
                "mc_risk_of_ruin_pct": mc["risk_of_ruin_pct"],
                "mc_p95_max_dd_pct": mc["p95_max_drawdown_pct"],
            })

            for sl_mode, atr_mult, rr_ratio in itertools.product(sl_modes, atr_mults, rr_targets):
                idx += 1
                cfg = BacktestConfig(
                    initial_capital=initial_capital,
                    risk_per_trade_pct=risk_per_trade_pct,
                    sl_mode=sl_mode,
                    strategy=strat_name,
                    symbol=symbol,
                    leverage=leverage,
                    fixed_margin_usd=fixed_margin_usd,
                    atr_sl_mult=atr_mult,
                    rr_ratio=rr_ratio,
                    slippage_pct=slippage_pct,
                )
                result = BacktestEngine(cfg).simulate_from_signals(
                    df_ohlcv,
                    _get_signals(cfg),
                    df_feat=df_feat,
                    sim_cache=sim_cache,
                    include_equity_curve=False,
                )
                variants.append(
                    _variant_record(
                        idx,
                        cfg,
                        result.metrics,
                        f"{strat_name} | {sl_mode} | ATRx{atr_mult} | 1:{rr_ratio}",
                        trades=result.trades,
                        mc_runs=monte_carlo_runs,
                    )
                )
    else:
        adx_thresholds = [18.0, 22.0]
        for sl_mode, atr_mult, rr_ratio, adx_min in itertools.product(
            sl_modes, atr_mults, rr_targets, adx_thresholds
        ):
            idx += 1
            cfg = BacktestConfig(
                initial_capital=initial_capital,
                risk_per_trade_pct=risk_per_trade_pct,
                sl_mode=sl_mode,
                strategy=strategy,
                symbol=symbol,
                leverage=leverage,
                fixed_margin_usd=fixed_margin_usd,
                atr_sl_mult=atr_mult,
                rr_ratio=rr_ratio,
                adx_min=adx_min,
                slippage_pct=slippage_pct,
            )
            result = BacktestEngine(cfg).simulate_from_signals(
                df_ohlcv,
                _get_signals(cfg),
                df_feat=df_feat,
                sim_cache=sim_cache,
                include_equity_curve=False,
            )
            variants.append(
                _variant_record(
                    idx,
                    cfg,
                    result.metrics,
                    f"{sl_mode} | ATRx{atr_mult} | 1:{rr_ratio} | ADX>={int(adx_min)}",
                    trades=result.trades,
                    mc_runs=monte_carlo_runs,
                )
            )

    rank_order = {"KEEP": 0, "WATCH": 1, "DROP": 2}
    variants.sort(
        key=lambda v: (
            rank_order[v["status"]],
            -v["profit_factor"],
            -v["net_pnl_usd"],
        )
    )
    strategy_comparison.sort(
        key=lambda v: (
            rank_order[v["status"]],
            -v["profit_factor"],
            -v["net_pnl_usd"],
        )
    )

    counts = {
        "KEEP": sum(1 for v in variants if v["status"] == "KEEP"),
        "WATCH": sum(1 for v in variants if v["status"] == "WATCH"),
        "DROP": sum(1 for v in variants if v["status"] == "DROP"),
    }

    return {
        "total_variants": len(variants),
        "counts": counts,
        "monte_carlo_runs": monte_carlo_runs,
        "best_variant": variants[0] if variants else None,
        "survivors": [v for v in variants if v.get("survival_passed")],
        "strategy_comparison": strategy_comparison,
        "variants": variants,
    }


class StrategyPruner:
    """Object-oriented wrapper around `run_pruning_matrix`."""

    @staticmethod
    def run_sweep(
        df_ohlcv: pd.DataFrame,
        initial_capital: float = 10000.0,
        risk_per_trade_pct: float = 1.0,
        slippage_pct: float = 0.0010,
        strategy: str = "trend_liquidity_sweep",
        monte_carlo_runs: int = 300,
    ) -> Dict[str, Any]:
        return run_pruning_matrix(
            df_ohlcv=df_ohlcv,
            initial_capital=initial_capital,
            risk_per_trade_pct=risk_per_trade_pct,
            slippage_pct=slippage_pct,
            strategy=strategy,
            monte_carlo_runs=monte_carlo_runs,
        )


SL_DIAGNOSTIC_CATEGORIES: tuple[str, ...] = (
    "COUNTER_TREND_FRACTAL_TRAP",
    "INSUFFICIENT_LIQUIDITY_CASCADE",
    "OPPOSING_HTF_ZONE_BLIND_SPOT",
    "PREMATURE_ENTRY_NO_DISPLACEMENT",
    "NORMAL_VARIANCE_SL",
)


def classify_sl_failure_diagnostic(trade: Dict[str, Any], df_feat: pd.DataFrame) -> str:
    """
    Classify a Stop-Loss exit into one of 5 deterministic institutional root-cause buckets:
      1. COUNTER_TREND_FRACTAL_TRAP
      2. INSUFFICIENT_LIQUIDITY_CASCADE
      3. OPPOSING_HTF_ZONE_BLIND_SPOT
      4. PREMATURE_ENTRY_NO_DISPLACEMENT
      5. NORMAL_VARIANCE_SL
    """
    if df_feat.empty:
        return "NORMAL_VARIANCE_SL"

    entry_ts = int(trade.get("entry_time") or 0)
    idx_pos = df_feat.index.get_indexer([entry_ts], method="nearest")[0]
    row = df_feat.iloc[max(0, idx_pos)]
    side = str(trade.get("side") or "LONG").upper()
    entry_px = float(trade.get("entry_price") or row.get("close") or 0.0)
    atr = float(row.get("atr_14") or 0.0)

    opp = "BEARISH" if side == "LONG" else "BULLISH"
    daily_bias = str(row.get("daily_bias") or "NEUTRAL").upper()
    h1_bias = str(row.get("h1_bias") or "NEUTRAL").upper()
    m15_bias = str(row.get("m15_bias") or "NEUTRAL").upper()

    if h1_bias == opp or (daily_bias == opp and m15_bias == opp):
        return "COUNTER_TREND_FRACTAL_TRAP"

    if atr > 0 and entry_px > 0:
        if side == "LONG":
            ext_hi = row.get("external_high")
            pdh = row.get("pdh")
            for lvl in (ext_hi, pdh):
                if lvl is not None and pd.notna(lvl) and entry_px < float(lvl) and (float(lvl) - entry_px) <= atr:
                    return "OPPOSING_HTF_ZONE_BLIND_SPOT"
        else:
            ext_lo = row.get("external_low")
            pdl = row.get("pdl")
            for lvl in (ext_lo, pdl):
                if lvl is not None and pd.notna(lvl) and entry_px > float(lvl) > 0 and (entry_px - float(lvl)) <= atr:
                    return "OPPOSING_HTF_ZONE_BLIND_SPOT"

    vol_z = float(row.get("volume_zscore_20") or 0.0)
    sess = str(row.get("session") or trade.get("session") or "OFF_PEAK")
    if sess == "OFF_PEAK" or vol_z < -0.25:
        return "INSUFFICIENT_LIQUIDITY_CASCADE"

    has_disp = bool(row.get("bull_displacement", False)) if side == "LONG" else bool(row.get("bear_displacement", False))
    want = "BULLISH" if side == "LONG" else "BEARISH"
    if not has_disp or m15_bias != want:
        return "PREMATURE_ENTRY_NO_DISPLACEMENT"

    return "NORMAL_VARIANCE_SL"


def summarize_sl_failure_diagnostics(
    trades: List[Dict[str, Any]],
    df_feat: pd.DataFrame,
) -> Dict[str, Any]:
    """Aggregate 5-bucket Stop-Loss Failure Diagnostics across losing/stopped trades."""
    counts: Dict[str, int] = {k: 0 for k in SL_DIAGNOSTIC_CATEGORIES}
    sl_losses = [
        t for t in trades
        if float(t.get("net_pnl", 0.0)) < 0
        or str(t.get("exit_reason", "")).upper() in ("STOP_LOSS", "CATASTROPHIC_SL", "SL")
    ]
    for tr in sl_losses:
        cat = classify_sl_failure_diagnostic(tr, df_feat)
        counts[cat] = counts.get(cat, 0) + 1

    total = len(sl_losses)
    dominant = max(counts.items(), key=lambda kv: kv[1])[0] if total > 0 else "NORMAL_VARIANCE_SL"
    breakdown = [
        {
            "category": k,
            "count": counts[k],
            "pct": round((counts[k] / total) * 100.0, 1) if total > 0 else 0.0,
        }
        for k in SL_DIAGNOSTIC_CATEGORIES
    ]
    return {
        "total_sl_losses": total,
        "dominant_cause": dominant,
        "counts": counts,
        "breakdown": breakdown,
    }


def run_multi_asset_validation_sweep(
    *,
    symbols: Optional[List[str]] = None,
    strategy_ids: Optional[List[str]] = None,
    resolution: str = "15m",
    n_insample_perms: int = 80,
    n_wf_perms: int = 40,
    strict_trend_only: bool = False,
    persist: bool = True,
) -> Dict[str, Any]:
    """
    Execute Walk-Forward + MCPT Promotion Gate & 5-category SL Diagnostics across
    configured symbols (`ETHUSD`, `BTCUSD`, `XAUTUSD`, `SOLUSD`, `ZECUSD`, `XRPUSD`)
    and positive-expectancy strategies (`rp-strategy`, `brad-goh-market-structure`,
    `session-orb`, `trend_liquidity_sweep`).
    """
    import json as _json

    target_symbols = [
        s.upper() for s in (symbols or ["ETHUSD", "BTCUSD", "XAUTUSD", "SOLUSD", "ZECUSD", "XRPUSD"])
    ]
    target_strats = list(strategy_ids or EXTENDED_STRATEGY_NAMES)
    matrix_rows: List[Dict[str, Any]] = []
    sl_agg: Dict[str, int] = {k: 0 for k in SL_DIAGNOSTIC_CATEGORIES}

    for sym in target_symbols:
        df_15m = load_candles(sym, resolution)
        if df_15m.empty or len(df_15m) < 160:
            for strat_id in target_strats:
                row = {
                    "symbol": sym,
                    "strategy_id": strat_id,
                    "available": False,
                    "promoted_to_live": False,
                    "survival_passed": False,
                    "status": "RESEARCH_ONLY",
                    "in_sample_pf": 0.0,
                    "oos_walk_forward_pf": 0.0,
                    "insample_mcpt_p": 1.0,
                    "walk_forward_mcpt_p": 1.0,
                    "in_sample_trades": 0,
                    "oos_trades": 0,
                    "sl_diagnostics": {"total_sl_losses": 0, "dominant_cause": "NORMAL_VARIANCE_SL", "counts": {k: 0 for k in SL_DIAGNOSTIC_CATEGORIES}, "breakdown": []},
                    "verdict": f"No {resolution} Parquet history yet for {sym} (sync required).",
                }
                matrix_rows.append(row)
                if persist:
                    upsert_strategy_promotion_sync(
                        symbol=sym,
                        strategy_id=strat_id,
                        promoted_to_live=False,
                        in_sample_pf=0.0,
                        oos_walk_forward_pf=0.0,
                        insample_mcpt_p=1.0,
                        walk_forward_mcpt_p=1.0,
                    )
            continue

        df_1h = load_candles(sym, "1h")
        df_1d = load_candles(sym, "1d")
        df_feat = compute_features(
            df_15m,
            df_1h=df_1h if not df_1h.empty else None,
            df_1d=df_1d if not df_1d.empty else None,
        )
        df_closed, feat_closed = drop_unclosed_last_candle(df_15m, df_feat, resolution=resolution)

        for strat_id in target_strats:
            bt_cfg = BacktestConfig(
                symbol=sym,
                strategy=strat_id,
                initial_capital=10000.0,
                risk_per_trade_pct=0.75,
                strict_trend_only=strict_trend_only,
            )
            gate = run_mcpt_and_walk_forward_gate(
                df_ohlcv=df_closed,
                strategy_id=strat_id,
                symbol=sym,
                engine_cls=BacktestEngine,
                bt_cfg=bt_cfg,
                n_insample_perms=n_insample_perms,
                n_wf_perms=n_wf_perms,
                strict_trend_only=strict_trend_only,
            )
            diag = summarize_sl_failure_diagnostics(gate.pop("trades", []), feat_closed)
            for k, v in diag["counts"].items():
                sl_agg[k] = sl_agg.get(k, 0) + int(v)
            gate["sl_diagnostics"] = diag
            sg = gate.get("survival_gate") or {}
            gate["survival_passed"] = bool(sg.get("passed", False))
            matrix_rows.append(gate)

            if persist:
                upsert_strategy_promotion_sync(
                    symbol=sym,
                    strategy_id=strat_id,
                    promoted_to_live=bool(gate["promoted_to_live"]),
                    in_sample_pf=float(gate["in_sample_pf"]),
                    oos_walk_forward_pf=float(gate["oos_walk_forward_pf"]),
                    insample_mcpt_p=float(gate["insample_mcpt_p"]),
                    walk_forward_mcpt_p=float(gate["walk_forward_mcpt_p"]),
                    in_sample_trades=int(gate.get("in_sample_trades", 0)),
                    oos_trades=int(gate.get("oos_trades", 0)),
                    sl_diagnostics_json=_json.dumps(diag),
                )

    matrix_rows.sort(
        key=lambda r: (
            0 if r["promoted_to_live"] else 1,
            -float(r["oos_walk_forward_pf"]),
            -float(r["in_sample_pf"]),
        )
    )
    promoted_count = sum(1 for r in matrix_rows if r["promoted_to_live"])
    total_sl = sum(sl_agg.values())
    sl_summary = {
        "total_sl_losses": total_sl,
        "counts": sl_agg,
        "dominant_cause": max(sl_agg.items(), key=lambda kv: kv[1])[0] if total_sl > 0 else "NORMAL_VARIANCE_SL",
        "breakdown": [
            {
                "category": k,
                "count": sl_agg[k],
                "pct": round((sl_agg[k] / total_sl) * 100.0, 1) if total_sl > 0 else 0.0,
            }
            for k in SL_DIAGNOSTIC_CATEGORIES
        ],
    }

    return {
        "symbols": target_symbols,
        "strategies": target_strats,
        "resolution": resolution,
        "strict_trend_only": strict_trend_only,
        "total_evaluated": len(matrix_rows),
        "promoted_count": promoted_count,
        "research_only_count": len(matrix_rows) - promoted_count,
        "sl_diagnostics_summary": sl_summary,
        "results": matrix_rows,
    }


def evaluate_cross_regime_tp_consistency(
    trades: List[Dict[str, Any]],
    df_feat: pd.DataFrame,
) -> Dict[str, Any]:
    """
    Score a variant's Take-Profit hit consistency and Profit Factor separately across
    TRENDING_BULL, TRENDING_BEAR, and RANGING_CHOP regimes.
    """
    regimes = ("TRENDING_BULL", "TRENDING_BEAR", "RANGING_CHOP")
    buckets: Dict[str, Dict[str, float]] = {
        r: {"trades": 0, "tp_hits": 0, "wins": 0.0, "losses": 0.0}
        for r in regimes
    }
    for tr in trades:
        ts = int(tr.get("entry_time") or 0)
        if not df_feat.empty and "market_regime" in df_feat.columns:
            idx = int(df_feat.index.get_indexer([ts], method="nearest")[0])
            reg = str(df_feat.iloc[max(0, idx)]["market_regime"])
        else:
            reg = "RANGING_CHOP"
        if reg not in buckets:
            reg = "RANGING_CHOP"
        b = buckets[reg]
        b["trades"] += 1
        net_pnl = float(tr.get("net_pnl", 0.0))
        if str(tr.get("exit_reason", "")).upper() in ("TP_HIT", "TAKE_PROFIT") or net_pnl > 0:
            b["tp_hits"] += 1
        if net_pnl >= 0:
            b["wins"] += net_pnl
        else:
            b["losses"] += abs(net_pnl)

    out_reg: Dict[str, Any] = {}
    active_pfs: List[float] = []
    tot_w, tot_l = 0.0, 0.0
    for r in regimes:
        b = buckets[r]
        n_t = int(b["trades"])
        tot_w += b["wins"]
        tot_l += b["losses"]
        pf = (
            min(99.0, b["wins"] / b["losses"])
            if b["losses"] > 1e-9
            else (99.0 if b["wins"] > 1e-9 else 0.0)
        )
        out_reg[r] = {
            "trades": n_t,
            "tp_hits": int(b["tp_hits"]),
            "tp_hit_rate": round((b["tp_hits"] / n_t) * 100.0, 1) if n_t > 0 else 0.0,
            "profit_factor": round(pf, 3),
        }
        if n_t >= 3:
            active_pfs.append(pf)

    overall_pf = min(99.0, tot_w / tot_l) if tot_l > 1e-9 else (99.0 if tot_w > 1e-9 else 0.0)
    worst_pf = min(active_pfs) if active_pfs else overall_pf
    return {
        "overall_pf": round(overall_pf, 3),
        "worst_active_regime_pf": round(worst_pf, 3),
        "total_trades": len(trades),
        "consistent": bool(overall_pf >= 1.30 and worst_pf >= 1.05 and len(trades) >= 15),
        "regimes": out_reg,
    }
