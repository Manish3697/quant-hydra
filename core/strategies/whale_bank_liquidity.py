"""
Quant Hydra — core/strategies/whale_bank_liquidity.py
=====================================================
Whale & Bank Liquidity Strategy Overlay (`whale-bank-liquidity`).
Strictly causal (`[0..i]`): trades confirmed EQL/EQH liquidity sweeps and
institutional absorption bounces toward opposing unswept liquidity pools with
Whale-Proof SL Shield protection.
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

import numpy as np
import pandas as pd

from backend.whale_psychology import (
    analyze_whale_psychology,
    apply_whale_trap_filter_and_shield,
    compute_causal_whale_arrays,
)
from core.strategies.base import BaseStrategy, TradeSignal, compute_dynamic_sl_tp_tiers, infer_resolution_from_df


class WhaleBankLiquidityStrategy(BaseStrategy):
    name = "whale-bank-liquidity"

    def __init__(
        self,
        contracts: int = 1,
        atr_sl_mult: float = 1.4,
        cooldown_bars: int = 4,
        symbol: str = "ETHUSD",
        entry_mode: str = "aggressive",
        **_: Any,
    ):
        self.contracts = max(1, int(contracts))
        self.atr_sl_mult = float(atr_sl_mult)
        self.cooldown_bars = max(2, int(cooldown_bars))
        self.symbol = str(symbol or "ETHUSD").upper()
        self.entry_mode = str(entry_mode or "aggressive").lower()

    def generate_signals(
        self, df_feat: pd.DataFrame, context: Optional[Any] = None
    ) -> List[TradeSignal]:
        if df_feat is None or df_feat.empty or len(df_feat) < 35:
            return []

        sym = str((getattr(df_feat, "attrs", None) or {}).get("symbol") or self.symbol).upper()
        ctx = compute_causal_whale_arrays(df_feat, symbol=sym)
        n = int(ctx["n"])
        if n < 35:
            return []

        ts_arr = ctx["timestamps"]
        atr_arr = ctx["atr14"]
        opens = df_feat["open"].to_numpy(dtype=float)
        highs = df_feat["high"].to_numpy(dtype=float)
        lows = df_feat["low"].to_numpy(dtype=float)
        closes = df_feat["close"].to_numpy(dtype=float)
        h1_arr = df_feat["h1_bias"].astype(str).to_numpy() if "h1_bias" in df_feat.columns else np.full(n, "NEUTRAL", dtype=object)
        sess_arr = df_feat["session"].astype(str).to_numpy() if "session" in df_feat.columns else np.full(n, "OFF_PEAK", dtype=object)
        adx_arr = df_feat["adx_14"].to_numpy(dtype=float) if "adx_14" in df_feat.columns else np.full(n, 20.0)

        bull_sw = ctx["bull_sweep"]
        bear_sw = ctx["bear_sweep"]
        abs_bull = ctx["absorb_bull"]
        abs_bear = ctx["absorb_bear"]
        opp_above = ctx["opposing_above"]
        opp_below = ctx["opposing_below"]
        sw_wick = ctx["sweep_wick"]
        inducement_trap = ctx.get("inducement_trap")
        fakeout_trap = ctx.get("fakeout_trap")
        news_sup = ctx.get("news_suppressed")
        res = infer_resolution_from_df(df_feat)

        signals: List[TradeSignal] = []
        last_i = -self.cooldown_bars
        for i in range(25, n):
            if (i - last_i) < self.cooldown_bars:
                continue
            a = float(atr_arr[i])
            if not np.isfinite(a) or a <= 0:
                continue
            if news_sup is not None and bool(news_sup[i]):
                continue
            if inducement_trap is not None and bool(inducement_trap[i]):
                continue
            if fakeout_trap is not None and bool(fakeout_trap[i]):
                continue

            c_i = float(closes[i])
            o_i = float(opens[i])
            side: Optional[Literal["LONG", "SHORT"]] = None
            stop_px: Optional[float] = None
            wick_ext: Optional[float] = None
            reason = ""

            if (bull_sw[i] or abs_bull[i]) and c_i >= o_i:
                side = "LONG"
                wick_ext = float(sw_wick[i]) if (bull_sw[i] and np.isfinite(sw_wick[i])) else float(lows[i])
                stop_px = min(float(lows[i]), wick_ext) - 0.25 * a
                reason = "Whale EQL Sweep + Absorption" if (bull_sw[i] and abs_bull[i]) else ("Whale EQL Sweep Long" if bull_sw[i] else "Whale Buy Absorption")
            elif (bear_sw[i] or abs_bear[i]) and c_i <= o_i:
                side = "SHORT"
                wick_ext = float(sw_wick[i]) if (bear_sw[i] and np.isfinite(sw_wick[i])) else float(highs[i])
                stop_px = max(float(highs[i]), wick_ext) + 0.25 * a
                reason = "Whale EQH Sweep + Absorption" if (bear_sw[i] and abs_bear[i]) else ("Whale EQH Sweep Short" if bear_sw[i] else "Whale Sell Absorption")

            if side is None or stop_px is None:
                continue

            ext_pool = opp_above[i] if side == "LONG" else opp_below[i]
            tiers = compute_dynamic_sl_tp_tiers(
                entry=c_i,
                side=side,
                atr=a,
                structural_stop=stop_px,
                atr_sl_mult=self.atr_sl_mult,
                external_pools=(float(ext_pool),) if np.isfinite(ext_pool) else (),
                adx_14=float(adx_arr[i]) if np.isfinite(adx_arr[i]) else 20.0,
                htf_aligned=(str(h1_arr[i]).upper() == ("BULLISH" if side == "LONG" else "BEARISH")),
                resolution=res,
            )
            if tiers is None:
                continue

            score = int(np.clip(74 + (10 if (bull_sw[i] or bear_sw[i]) and (abs_bull[i] or abs_bear[i]) else 0), 50, 96))
            ts_i = int(ts_arr[i])
            signals.append(
                TradeSignal(
                    timestamp=ts_i,
                    datetime=pd.to_datetime(ts_i, unit="s", utc=True).isoformat(),
                    side=side,
                    entry_price=round(c_i, 4),
                    stop_loss=tiers["stop_loss"],
                    take_profit=tiers["take_profit"],
                    contracts=self.contracts,
                    risk_reward=tiers["realized_rr"],
                    session=str(sess_arr[i]),
                    reason=reason,
                    strategy=self.name,
                    alpha_score=score,
                    human_summary=f"{reason} (Score {score}/100)",
                    metadata={
                        "sweep_wick_extreme": wick_ext,
                        "tp1_price": tiers["tp1_price"],
                        "tp1_rr": tiers["tp1_rr"],
                        "tp2_price": tiers["tp2_price"],
                        "tp2_rr": tiers["tp2_rr"],
                        "tp3_price": tiers["tp3_price"],
                        "tp3_rr": tiers["tp3_rr"],
                        "trailing_rule": tiers["trailing_rule"],
                    },
                )
            )
            last_i = i

        return apply_whale_trap_filter_and_shield(
            signals,
            df_feat,
            symbol=sym,
            whale_ctx=ctx,
            entry_mode=self.entry_mode,
        )

    def get_chart_overlays(self, df_feat: pd.DataFrame) -> Dict[str, List[Dict[str, Any]]]:
        if df_feat is None or df_feat.empty:
            return {"lines": [], "zones": [], "markers": []}
        sym = str((getattr(df_feat, "attrs", None) or {}).get("symbol") or self.symbol).upper()
        wp = analyze_whale_psychology(df_feat, symbol=sym)
        lines: List[Dict[str, Any]] = []
        for ln in wp.get("liquidity_lines") or []:
            lines.append({
                "id": str(ln.get("id") or f"wp_{ln.get('kind', 'EQ')}_{ln.get('t1', 0)}"),
                "p1": {"time": int(ln["t1"]), "price": float(ln["price"])},
                "p2": {"time": int(ln["t2"]), "price": float(ln["price"])},
                "color": "#EF5350" if ln.get("kind") == "EQH" else "#26A69A",
                "style": "dashed",
                "label": "$$$" if ln.get("swept") else f"$$$ {ln.get('kind', '')}".strip(),
                "swept": bool(ln.get("swept")),
                "detail": str(ln.get("detail") or f"{ln.get('kind', 'Pool')} liquidity pool"),
            })
        markers: List[Dict[str, Any]] = []
        for tm in wp.get("trap_markers") or []:
            is_bull = str(tm.get("side", "")).upper() in ("BULLISH", "LONG")
            markers.append({
                "time": int(tm["time"]),
                "position": "belowBar" if is_bull else "aboveBar",
                "color": "#26A69A" if is_bull else "#EF5350",
                "shape": "arrowUp" if is_bull else "arrowDown",
                "text": str(tm.get("label") or tm.get("kind") or "WHALE"),
                "price": float(tm["price"]) if tm.get("price") is not None else None,
                "detail": str(tm.get("detail") or tm.get("label") or ""),
            })
        return {"lines": lines, "zones": [], "markers": markers}
