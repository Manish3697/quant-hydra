'use client';

import React, { useState } from 'react';
import {
  Activity,
  BrainCircuit,
  ChevronDown,
  ChevronUp,
  Radar,
  RefreshCw,
  Scale,
  ShieldAlert,
  ShieldCheck,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import { QuantConsensusResponse, SymbolCode } from '../types/trading';
import SignalTrustAndLotBadges from './SignalTrustAndLotBadges';

interface QuantumConsensusPanelProps {
  consensus: QuantConsensusResponse | null;
  loading: boolean;
  symbol: SymbolCode;
  dark: boolean;
  onRefresh: () => void;
}

function fmtPx(v: number | null | undefined, symbol: SymbolCode): string {
  if (v === null || v === undefined || isNaN(v)) return '—';
  const d = symbol === 'XRPUSD' ? 4 : 2;
  return `$${v.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })}`;
}

function fmtISTShort(ts: number): string {
  return new Date(ts * 1000).toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

function KronosConeSparkline({
  p10,
  p50,
  p90,
  currentPx,
  dark,
}: {
  p10: number[];
  p50: number[];
  p90: number[];
  currentPx: number;
  dark: boolean;
}) {
  if (!p10.length || !p50.length || !p90.length) return null;
  const all = [currentPx, ...p10, ...p50, ...p90];
  const minV = Math.min(...all);
  const maxV = Math.max(...all);
  const span = Math.max(maxV - minV, 1e-6);
  const w = 240;
  const h = 58;
  const padY = 5;
  const xStep = w / p50.length;

  const toY = (val: number) => h - padY - ((val - minV) / span) * (h - padY * 2);
  const pts = (arr: number[]) =>
    [`0,${toY(currentPx).toFixed(1)}`, ...arr.map((v, i) => `${((i + 1) * xStep).toFixed(1)},${toY(v).toFixed(1)}`)].join(' ');

  const upper = [`0,${toY(currentPx).toFixed(1)}`, ...p90.map((v, i) => `${((i + 1) * xStep).toFixed(1)},${toY(v).toFixed(1)}`)];
  const lower = [...p10].reverse().map((v, i) => `${((p10.length - i) * xStep).toFixed(1)},${toY(v).toFixed(1)}`);
  const poly = [...upper, ...lower, `0,${toY(currentPx).toFixed(1)}`].join(' ');

  return (
    <svg width="100%" height={h} viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" style={{ marginTop: 8 }}>
      <polygon points={poly} fill={dark ? 'rgba(37, 99, 235, 0.18)' : 'rgba(37, 99, 235, 0.12)'} />
      <polyline fill="none" stroke="rgba(5, 150, 105, 0.65)" strokeWidth="1.25" strokeDasharray="3 2" points={pts(p90)} />
      <polyline fill="none" stroke="rgba(220, 38, 38, 0.65)" strokeWidth="1.25" strokeDasharray="3 2" points={pts(p10)} />
      <polyline fill="none" stroke="#2563EB" strokeWidth="2" points={pts(p50)} />
    </svg>
  );
}

export default function QuantumConsensusPanel({
  consensus,
  loading,
  symbol,
  dark,
  onRefresh,
}: QuantumConsensusPanelProps) {
  const expandDetails = true;

  const border = dark ? '#2A2E39' : '#E5E7EB';
  const panelBg = dark ? '#131722' : '#FFFFFF';
  const surfaceBg = dark ? '#1A1F2E' : '#F9FAFB';
  const ink = dark ? '#F3F4F6' : '#0A0A0A';
  const muted = dark ? '#9CA3AF' : '#6B7280';

  const k = consensus?.kronos;
  const s = consensus?.swarm;
  const c = consensus?.committee;
  const lessons = consensus?.decision_memory ?? [];

  const verdictColors: Record<string, { fg: string; bg: string; bd: string }> = {
    APPROVED: { fg: '#059669', bg: 'rgba(5, 150, 105, 0.12)', bd: 'rgba(5, 150, 105, 0.4)' },
    REDUCED_SIZE: { fg: '#D97706', bg: 'rgba(217, 119, 6, 0.12)', bd: 'rgba(217, 119, 6, 0.4)' },
    VETOED: { fg: '#DC2626', bg: 'rgba(220, 38, 38, 0.12)', bd: 'rgba(220, 38, 38, 0.4)' },
  };
  const vStyle = verdictColors[c?.committee_verdict || 'APPROVED'] || verdictColors.APPROVED;

  const pTpPct = k ? k.tp_before_sl_prob * 100 : 0;
  const pTpColor = pTpPct >= 50 ? '#059669' : pTpPct >= 42 ? '#D97706' : '#DC2626';

  const squeeze = s?.squeeze_score ?? 0;
  const squeezePct = Math.max(0, Math.min(100, ((squeeze + 100) / 200) * 100));
  const squeezeColor = squeeze >= 20 ? '#059669' : squeeze <= -20 ? '#DC2626' : '#D97706';

  // Plain-English 1-sentence takeaways for Simple Mode & quick comprehension
  const activeAlpha = Number(consensus?.active_signal?.alpha_score ?? 50);
  const sigSide = k?.side || (consensus?.active_signal?.side === 'SHORT' ? 'SHORT' : 'LONG');
  const agreeCount = [
    activeAlpha >= 55,
    k ? k.tp_before_sl_prob >= 0.48 : false,
    s ? (sigSide === 'LONG' ? s.squeeze_score >= 10 : s.squeeze_score <= -10) : false,
    c ? c.committee_verdict !== 'VETOED' : false,
  ].filter(Boolean).length;

  const recRiskNum = Number(c?.recommended_risk_pct ?? 0);
  const headlineTakeaway =
    consensus && k && s && c
      ? c.committee_verdict === 'APPROVED'
        ? `Strong ${sigSide.toLowerCase()} setup: ${agreeCount} of 4 models agree with ${pTpPct.toFixed(0)}% TP probability (${recRiskNum.toFixed(2)}% suggested risk).`
        : c.committee_verdict === 'REDUCED_SIZE'
        ? `Cautious ${sigSide.toLowerCase()} bias: ${agreeCount} of 4 models agree (${pTpPct.toFixed(0)}% TP odds) — trade small (${recRiskNum.toFixed(2)}% risk) or wait for confirmation.`
        : `Stand aside: Bear counter-risks outweigh reward right now (${pTpPct.toFixed(0)}% TP odds, verdict VETOED).`
      : 'Evaluating 4-pillar model consensus…';

  const kronosTakeaway = k
    ? `Across 60 simulated 3-hour paths, ${pTpPct.toFixed(0)}% hit Take-Profit before Stop-Loss (${k.forecast_regime}).`
    : '';
  const swarmTakeaway = s
    ? squeeze >= 25
      ? `Shorts look crowded — upside short-squeeze pressure is building toward ${fmtPx(s.nearest_liquidity_magnet, symbol)}.`
      : squeeze <= -25
      ? `Longs look crowded — downside flush risk is elevated near ${fmtPx(s.nearest_liquidity_magnet, symbol)}.`
      : `Buyers and sellers are fairly balanced with stops clustered near ${fmtPx(s.nearest_liquidity_magnet, symbol)}.`
    : '';
  const committeeTakeaway = c
    ? c.committee_verdict === 'APPROVED'
      ? `Bull case (${c.bull_score ?? 0}) clearly beats Bear hazards (${c.bear_score ?? 0}) — full tier sizing allowed at ${recRiskNum.toFixed(2)}% risk.`
      : c.committee_verdict === 'REDUCED_SIZE'
      ? `Mixed debate (Bull ${c.bull_score ?? 0} vs Bear ${c.bear_score ?? 0}) — trim position size to ${recRiskNum.toFixed(2)}% risk.`
      : `Hold off on entry: Bear hazards (${c.bear_score ?? 0}) and/or recent memory warn against taking this trade.`
    : '';

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* Section Header */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <BrainCircuit size={17} strokeWidth={1.8} style={{ color: '#2563EB' }} />
          <div>
            <div style={{ fontSize: 14, fontWeight: 700, color: ink }}>
              Multi-Model Quantum Consensus (Kronos + MiroFish Swarm + TradingAgents)
            </div>
            <div style={{ fontSize: 11, color: muted }}>
              {consensus
                ? `Closed Bar ${fmtISTShort(consensus.evaluated_bar_ts)} · ${consensus.is_synthetic_probe ? 'Live Structural Probe' : `Active ${String(consensus.active_signal.side || '')} Signal`} (${consensus.strategy})${consensus.trend_tier ? ` · Tier: ${consensus.trend_tier}` : ''}${consensus.indicator_regime_mode ? ` · ${consensus.indicator_regime_mode}` : ''}`
                : 'Evaluating probabilistic K-line paths, liquidity cohorts, and adversarial committee debate…'}
            </div>
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              padding: '6px 12px',
              borderRadius: 6,
              border: `1px solid ${border}`,
              background: surfaceBg,
              color: ink,
              fontSize: 11,
              fontWeight: 600,
              cursor: loading ? 'wait' : 'pointer',
            }}
          >
            <RefreshCw size={12} className={loading ? 'animate-spin' : ''} />
            {loading ? 'Evaluating…' : 'Refresh Consensus'}
          </button>
        </div>
      </div>

      {/* Plain-English Bottom-Line Takeaway Banner + 7-Gate Trust Proof & Lot Allocation */}
      {consensus && (
        <div
          style={{
            padding: '11px 14px',
            borderRadius: 8,
            background: vStyle.bg,
            border: `1px solid ${vStyle.bd}`,
            color: ink,
            fontSize: 13,
            fontWeight: 600,
            display: 'flex',
            flexDirection: 'column',
            gap: 10,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {c?.committee_verdict === 'VETOED' ? (
              <ShieldAlert size={16} style={{ color: vStyle.fg, flexShrink: 0 }} />
            ) : (
              <ShieldCheck size={16} style={{ color: vStyle.fg, flexShrink: 0 }} />
            )}
            <span>{headlineTakeaway}</span>
          </div>
          <SignalTrustAndLotBadges
            dark={dark}
            trustScore={consensus.trust_score}
            trustGrade={consensus.trust_grade}
            trustGates={consensus.trust_gates}
            lotScaleLabel={consensus.lot_scale_label}
            trendTier={consensus.trend_tier}
            riskPct={consensus.risk_pct ?? consensus.allocated_risk_pct}
            riskUsd={consensus.risk_usd}
            riskInr={consensus.risk_inr}
            recommendedLots={consensus.recommended_lots}
            recommendedQty={consensus.recommended_qty}
            unit={symbol.replace('USD', '')}
          />
        </div>
      )}

      {/* Top Row: Pillar 1 (Kronos) + Pillar 2 (MiroFish Swarm) */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: 14 }}>
        {/* Card 1: Kronos Forecast */}
        <div style={{ background: panelBg, border: `1px solid ${border}`, borderRadius: 10, padding: 16 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Activity size={14} strokeWidth={1.8} style={{ color: '#2563EB' }} />
              <span style={{ fontSize: 11, fontWeight: 700, color: muted, textTransform: 'uppercase' }}>
                Kronos Probabilistic Forecast (3h / 12 Bars)
              </span>
            </div>
            {k && (
              <span
                style={{
                  fontSize: 10,
                  fontWeight: 700,
                  fontFamily: 'JetBrains Mono, monospace',
                  padding: '2px 7px',
                  borderRadius: 5,
                  color:
                    k.forecast_regime === 'Bullish Expansion'
                      ? '#059669'
                      : k.forecast_regime === 'Bearish Expansion'
                      ? '#DC2626'
                      : '#D97706',
                  background:
                    k.forecast_regime === 'Bullish Expansion'
                      ? 'rgba(5,150,105,0.12)'
                      : k.forecast_regime === 'Bearish Expansion'
                      ? 'rgba(220,38,38,0.12)'
                      : 'rgba(217,119,6,0.12)',
                }}
              >
                {k.forecast_regime}
              </span>
            )}
          </div>

          {k ? (
            <>
              <div style={{ fontSize: 12, color: ink, marginTop: 8, lineHeight: 1.45, fontWeight: 500 }}>
                {kronosTakeaway}
              </div>

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', marginTop: 10 }}>
                <div>
                  <div style={{ fontSize: 10, color: muted, fontWeight: 600 }}>P(TP BEFORE SL) · {k.side}</div>
                  <div style={{ fontSize: 24, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: pTpColor }}>
                    {pTpPct.toFixed(1)}%
                  </div>
                </div>
                <div style={{ textAlign: 'right' }}>
                  <div style={{ fontSize: 10, color: muted, fontWeight: 600 }}>3H RANGE (P10–P90)</div>
                  <div
                    style={{
                      fontSize: 13,
                      fontWeight: 700,
                      fontFamily: 'JetBrains Mono, monospace',
                      color: ink,
                    }}
                  >
                    {fmtPx(k.p10_end, symbol)} – {fmtPx(k.p90_end, symbol)}
                  </div>
                </div>
              </div>

              {expandDetails && (
                <>
                  <KronosConeSparkline
                    p10={k.p10_path}
                    p50={k.p50_median_path}
                    p90={k.p90_path}
                    currentPx={k.current_price}
                    dark={dark}
                  />

                  <div
                    style={{
                      display: 'grid',
                      gridTemplateColumns: 'repeat(3, 1fr)',
                      gap: 8,
                      marginTop: 8,
                      fontSize: 11,
                      fontFamily: 'JetBrains Mono, monospace',
                    }}
                  >
                    <div style={{ background: surfaceBg, border: `1px solid ${border}`, borderRadius: 6, padding: '6px 8px' }}>
                      <div style={{ fontSize: 9, color: muted }}>P10 FLOOR</div>
                      <div style={{ fontWeight: 700, color: '#DC2626' }}>{fmtPx(k.p10_end, symbol)}</div>
                    </div>
                    <div style={{ background: surfaceBg, border: `1px solid ${border}`, borderRadius: 6, padding: '6px 8px' }}>
                      <div style={{ fontSize: 9, color: muted }}>P50 MEDIAN ({k.expected_drift_pct >= 0 ? '+' : ''}{k.expected_drift_pct.toFixed(2)}%)</div>
                      <div style={{ fontWeight: 700, color: '#2563EB' }}>{fmtPx(k.p50_end, symbol)}</div>
                    </div>
                    <div style={{ background: surfaceBg, border: `1px solid ${border}`, borderRadius: 6, padding: '6px 8px' }}>
                      <div style={{ fontSize: 9, color: muted }}>P90 CEIL</div>
                      <div style={{ fontWeight: 700, color: '#059669' }}>{fmtPx(k.p90_end, symbol)}</div>
                    </div>
                  </div>
                  <div style={{ fontSize: 10, color: muted, marginTop: 8, fontFamily: 'JetBrains Mono, monospace' }}>
                    State: {k.codebook_state} · 60 paths ({k.latency_ms}ms) · {k.backend}
                  </div>
                </>
              )}
            </>
          ) : (
            <div style={{ fontSize: 12, color: muted, padding: '18px 0' }}>Loading Kronos forecast…</div>
          )}
        </div>

        {/* Card 2: MiroFish Swarm */}
        <div style={{ background: panelBg, border: `1px solid ${border}`, borderRadius: 10, padding: 16 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Radar size={14} strokeWidth={1.8} style={{ color: '#D97706' }} />
              <span style={{ fontSize: 11, fontWeight: 700, color: muted, textTransform: 'uppercase' }}>
                MiroFish Liquidity &amp; Cascade Swarm (5 Cohorts)
              </span>
            </div>
            {s && (
              <span style={{ fontSize: 10, fontFamily: 'JetBrains Mono, monospace', color: muted }}>
                {s.steps_simulated} steps · {s.latency_ms}ms
              </span>
            )}
          </div>

          {s ? (
            <>
              <div style={{ fontSize: 12, color: ink, marginTop: 8, lineHeight: 1.45, fontWeight: 500 }}>
                {swarmTakeaway}
              </div>

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', marginTop: 10 }}>
                <div>
                  <div style={{ fontSize: 10, color: muted, fontWeight: 600 }}>SQUEEZE / CASCADE GAUGE</div>
                  <div style={{ fontSize: 24, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: squeezeColor }}>
                    {s.squeeze_score >= 0 ? '+' : ''}
                    {s.squeeze_score} <span style={{ fontSize: 12, color: muted }}>/ 100</span>
                  </div>
                </div>
                <div style={{ textAlign: 'right' }}>
                  <div style={{ fontSize: 10, color: muted, fontWeight: 600 }}>LIQUIDITY MAGNET</div>
                  <div style={{ fontSize: 15, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: '#D97706' }}>
                    {fmtPx(s.nearest_liquidity_magnet, symbol)}
                  </div>
                </div>
              </div>

              {/* Gauge Bar */}
              <div style={{ marginTop: 10 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 9, color: muted, fontFamily: 'JetBrains Mono, monospace', marginBottom: 4 }}>
                  <span>-100 LONG CASCADE</span>
                  <span>0</span>
                  <span>+100 SHORT SQUEEZE</span>
                </div>
                <div
                  style={{
                    position: 'relative',
                    height: 10,
                    borderRadius: 999,
                    background: surfaceBg,
                    border: `1px solid ${border}`,
                    overflow: 'hidden',
                  }}
                >
                  <div style={{ position: 'absolute', left: '50%', top: 0, bottom: 0, width: 1, background: muted, opacity: 0.45 }} />
                  <div
                    style={{
                      position: 'absolute',
                      top: 0,
                      bottom: 0,
                      left: squeeze >= 0 ? '50%' : `${squeezePct}%`,
                      width: `${Math.abs(squeezePct - 50)}%`,
                      background: squeezeColor,
                      borderRadius: 999,
                    }}
                  />
                </div>
              </div>

              {expandDetails && (
                <>
                  <div style={{ marginTop: 10, background: surfaceBg, border: `1px solid ${border}`, borderRadius: 8, padding: '8px 10px' }}>
                    <div style={{ fontSize: 10, color: muted, fontWeight: 700 }}>
                      DOMINANT COHORT: <span style={{ color: ink }}>{s.dominant_cohort}</span>
                    </div>
                    <div style={{ fontSize: 11, color: ink, marginTop: 4, lineHeight: 1.45 }}>
                      {s.swarm_thesis}
                    </div>
                  </div>

                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 8 }}>
                    {Object.entries(s.cohort_flows).map(([cohort, flow]) => (
                      <span
                        key={cohort}
                        style={{
                          fontSize: 10,
                          fontFamily: 'JetBrains Mono, monospace',
                          padding: '2px 7px',
                          borderRadius: 5,
                          background: surfaceBg,
                          border: `1px solid ${border}`,
                          color: flow >= 0 ? '#059669' : '#DC2626',
                        }}
                      >
                        {cohort.split(' ')[0]}: {flow >= 0 ? '+' : ''}
                        {flow.toFixed(1)}
                      </span>
                    ))}
                  </div>
                </>
              )}
            </>
          ) : (
            <div style={{ fontSize: 12, color: muted, padding: '18px 0' }}>Running 20-step swarm simulation…</div>
          )}
        </div>
      </div>

      {/* Card 3: TradingAgents Adversarial Committee & Post-Mortem Memory */}
      <div style={{ background: panelBg, border: `1px solid ${border}`, borderRadius: 10, padding: 16 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10, marginBottom: 12 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Scale size={15} strokeWidth={1.8} style={{ color: '#2563EB' }} />
            <span style={{ fontSize: 12, fontWeight: 700, textTransform: 'uppercase', color: muted }}>
              TradingAgents Adversarial Committee &amp; Decision Memory
            </span>
          </div>

          {c && (
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, fontFamily: 'JetBrains Mono, monospace' }}>
              <span
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 5,
                  fontSize: 11,
                  fontWeight: 700,
                  padding: '3px 9px',
                  borderRadius: 6,
                  color: vStyle.fg,
                  background: vStyle.bg,
                  border: `1px solid ${vStyle.bd}`,
                }}
              >
                {c.committee_verdict === 'VETOED' ? <ShieldAlert size={12} /> : <ShieldCheck size={12} />}
                {c.committee_verdict}
              </span>
              <span style={{ fontSize: 11, padding: '3px 9px', borderRadius: 6, background: surfaceBg, border: `1px solid ${border}` }}>
                Conviction: <strong>{c.net_conviction >= 0 ? '+' : ''}{c.net_conviction}</strong>
                {c.memory_adjustment !== 0 ? ` (Mem ${c.memory_adjustment >= 0 ? '+' : ''}${c.memory_adjustment})` : ''}
              </span>
              <span style={{ fontSize: 11, padding: '3px 9px', borderRadius: 6, background: 'rgba(37,99,235,0.1)', color: '#2563EB', fontWeight: 700 }}>
                Rec Risk: {c.recommended_risk_pct.toFixed(2)}%
              </span>
              <span
                title={c.two_r_gate_reason || '2.0R Sizing requires both Bull Analyst & Bear Critic approval'}
                style={{
                  fontSize: 10.5,
                  padding: '3px 8px',
                  borderRadius: 6,
                  fontWeight: 700,
                  background: c.two_r_unlocked ? 'rgba(5,150,105,0.14)' : 'rgba(245,158,11,0.14)',
                  color: c.two_r_unlocked ? '#059669' : '#D97706',
                  border: `1px solid ${c.two_r_unlocked ? 'rgba(5,150,105,0.35)' : 'rgba(245,158,11,0.35)'}`,
                }}
              >
                {c.two_r_unlocked ? '2.0R UNLOCKED (Bull+Bear OK)' : `1.0R CAP · Bull ${c.bull_analyst_approved ? '✓' : '✕'} / Bear ${c.bear_critic_approved ? '✓' : '✕'}`}
              </span>
            </div>
          )}
        </div>

        {c ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ fontSize: 12, color: ink, lineHeight: 1.45, fontWeight: 500 }}>
              {committeeTakeaway}
            </div>

            {expandDetails && (
              <>
                {/* Side-by-Side Bull Case vs Bear Counter-Case */}
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(290px, 1fr))', gap: 12 }}>
                  <div style={{ background: surfaceBg, border: '1px solid rgba(5,150,105,0.3)', borderRadius: 8, padding: 12 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 11, fontWeight: 700, color: '#059669' }}>
                        <TrendingUp size={13} /> BULL CASE
                      </span>
                      <span style={{ fontFamily: 'JetBrains Mono, monospace', fontSize: 12, fontWeight: 700, color: '#059669' }}>
                        {c.bull_score} / 100
                      </span>
                    </div>
                    <ul style={{ margin: 0, paddingLeft: 16, fontSize: 11, lineHeight: 1.55, color: ink }}>
                      {c.bull_arguments.map((arg, i) => (
                        <li key={i}>{arg}</li>
                      ))}
                    </ul>
                  </div>

                  <div style={{ background: surfaceBg, border: '1px solid rgba(220,38,38,0.3)', borderRadius: 8, padding: 12 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 11, fontWeight: 700, color: '#DC2626' }}>
                        <TrendingDown size={13} /> BEAR COUNTER-CASE
                      </span>
                      <span style={{ fontFamily: 'JetBrains Mono, monospace', fontSize: 12, fontWeight: 700, color: '#DC2626' }}>
                        {c.bear_score} / 100
                      </span>
                    </div>
                    <ul style={{ margin: 0, paddingLeft: 16, fontSize: 11, lineHeight: 1.55, color: ink }}>
                      {c.bear_counter_arguments.map((arg, i) => (
                        <li key={i}>{arg}</li>
                      ))}
                    </ul>
                  </div>
                </div>

                {/* 3-Tier Risk Sizing + Post-Mortem Decision Memory */}
                <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 10, paddingTop: 6, borderTop: `1px solid ${border}` }}>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', fontSize: 11, fontFamily: 'JetBrains Mono, monospace' }}>
                    <span style={{ color: muted, fontWeight: 700 }}>3-TIER RISK:</span>
                    <span>Conservative {c.risk_tiers.conservative.toFixed(2)}%</span>
                    <span>·</span>
                    <span>Neutral {c.risk_tiers.neutral.toFixed(2)}%</span>
                    <span>·</span>
                    <span>Aggressive {c.risk_tiers.aggressive.toFixed(2)}%</span>
                  </div>
                  <span style={{ fontSize: 11, color: muted, fontFamily: 'JetBrains Mono, monospace' }}>
                    Post-Mortem Memory Pool: {lessons.length} recent lesson{lessons.length === 1 ? '' : 's'}
                  </span>
                </div>

                {lessons.length > 0 ? (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                    {lessons.slice(0, 4).map((l, idx) => (
                      <div
                        key={l.id ?? idx}
                        style={{
                          fontSize: 11,
                          fontFamily: 'JetBrains Mono, monospace',
                          padding: '6px 10px',
                          borderRadius: 6,
                          background: surfaceBg,
                          border: `1px solid ${border}`,
                          color: l.outcome === 'WIN' ? '#059669' : l.outcome === 'LOSS' ? '#DC2626' : muted,
                        }}
                      >
                        {l.lesson_text}
                      </div>
                    ))}
                  </div>
                ) : (
                  <div style={{ fontSize: 11, color: muted, fontStyle: 'italic' }}>
                    No settled post-mortem lessons recorded yet in decision_memory for {symbol} ({consensus?.strategy}). Lessons populate automatically when simulated or backtest trades close.
                  </div>
                )}
              </>
            )}
          </div>
        ) : (
          <div style={{ fontSize: 12, color: muted }}>Evaluating adversarial debate…</div>
        )}
      </div>
    </div>
  );
}
