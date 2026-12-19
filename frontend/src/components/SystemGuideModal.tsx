'use client';

import React, { useEffect, useState } from 'react';
import {
  Activity,
  BookOpen,
  BrainCircuit,
  ChevronRight,
  Database,
  FileCode2,
  FlaskConical,
  HelpCircle,
  ShieldCheck,
  X,
} from 'lucide-react';
import { SymbolCode, TimeframeCode } from '../types/trading';

interface SystemGuideModalProps {
  open: boolean;
  dark: boolean;
  symbol: SymbolCode;
  resolution: TimeframeCode;
  candleCount: number;
  signalCount: number;
  regime: string;
  consensusVerdict?: string;
  connStatus: 'CONNECTING' | 'LIVE' | 'CACHED' | 'OFFLINE';
  onClose: () => void;
}

interface PipelineStage {
  id: number;
  title: string;
  subtitle: string;
  files: string[];
  summary: string;
  details: string;
  icon: React.ReactNode;
}

const STRATEGY_CHEAT_SHEETS = [
  {
    id: 'rp-strategy',
    title: 'RP & ORB Liquidity Sweep',
    badge: '15m Sweep + 1H Close',
    entersWhen:
      'Price sweeps 15m range/session/ORB extremes (marking RP High above highs and RP Low below lows on both sides), then a full 1H candle body closes confirming reversal post-14:00 IST with SL beyond the marked 15m extreme.',
    flatWhen:
      'No 15m liquidity sweep is marked or an active 15m sweep is still awaiting its 1H candle close confirmation.',
  },
  {
    id: 'qhs-strategy',
    title: 'QHS Strategy',
    badge: 'TL + Liq + FVG/iFVG',
    entersWhen:
      'Non-repainting LuxAlgo Trendline break (B/S) aligns with Method 1 (nearby sweep or unobstructed >=2R pool at 0.5x risk) or Method 2 A+ (all 5 pillars + FVG/iFVG/Fib mitigation at 1.0x risk with TP1 2R BE -> TP2 2.5R+).',
    flatWhen:
      'No confirmed LuxAlgo trendline break or adaptive FVG/ATR filter tightens out low-volume chop.',
  },
  {
    id: 'brad-goh-market-structure',
    title: 'Brad Goh Market Structure',
    badge: 'Orderflow & BOS',
    entersWhen:
      'Market confirms a Break of Structure (BOS) or Change of Character (CHoCH) during Expansion or Reversal phases and pulls back cleanly to an unmitigated Supply/Demand zone.',
    flatWhen:
      'Price is stuck in tight Consolidation or mid-Retracement before any swing structure is broken.',
  },
  {
    id: 'session-orb',
    title: 'Session ORB (15m IST)',
    badge: 'London & NY Open',
    entersWhen:
      'Price closes decisively outside the first 15m candle Opening Range of London (13:30 IST) or NY (19:00 IST) with EMA-21/50 trend alignment and volume z-score expansion.',
    flatWhen:
      'Price remains trapped inside the Opening Range or volume participation stays flat.',
  },
];

export default function SystemGuideModal({
  open,
  dark,
  symbol,
  resolution,
  candleCount,
  signalCount,
  regime,
  consensusVerdict,
  connStatus,
  onClose,
}: SystemGuideModalProps) {
  const [selectedStageIdx, setSelectedStageIdx] = useState(0);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  const border = dark ? '#2A2E39' : '#E5E7EB';
  const panelBg = dark ? '#131722' : '#FFFFFF';
  const surfaceBg = dark ? '#1A1F2E' : '#F9FAFB';
  const ink = dark ? '#F3F4F6' : '#0A0A0A';
  const muted = dark ? '#9CA3AF' : '#6B7280';

  const stages: PipelineStage[] = [
    {
      id: 1,
      title: '1. Data Vault',
      subtitle: `${candleCount.toLocaleString('en-US')} bars cached`,
      files: ['core/data_collector.py', 'core/storage.py'],
      summary: 'Streams Delta Exchange India candles and caches history locally for instant loading.',
      details:
        'Connects via REST & WebSocket (`ETHUSD`, `BTCUSD`, `XAUTUSD`, `SOLUSD`, `XRPUSD`), merges deduplicated OHLCV bars into local Parquet files (`data/*.parquet`), and persists snapshots & checkpoints in SQLite (`data/quant_hydra.db`).',
      icon: <Database size={15} strokeWidth={1.8} />,
    },
    {
      id: 2,
      title: '2. Feature Engine',
      subtitle: `Regime: ${regime}`,
      files: ['core/features.py', 'core/regime.py'],
      summary: 'Measures trend strength, volatility, sweeps, and gaps strictly without future peeking.',
      details:
        'Computes causal EMA 21/50, Wilder ADX-14, ATR-14 volatility regime, shifted 20-bar Swing H/L sweeps, Fair Value Gaps (FVG), completed-bar 1H multi-timeframe trend alignment, Z-scores, and IST sessions.',
      icon: <Activity size={15} strokeWidth={1.8} />,
    },
    {
      id: 3,
      title: '3. Strategy Rules',
      subtitle: `${signalCount} setups scored`,
      files: [
        'core/strategies/rp_strategy.py',
        'core/strategies/brad_goh_market_structure.py',
        'core/strategies/session_orb.py',
      ],
      summary: 'Turns objective chart structure into Entry, Stop-Loss, and Take-Profit signals (0–100 Alpha).',
      details:
        'Evaluates strictly closed bars so alerts and rules never flicker mid-candle. Every setup receives a composite 0–100 Alpha Confidence Score plus a plain-English thesis explaining why the trade fired.',
      icon: <BookOpen size={15} strokeWidth={1.8} />,
    },
    {
      id: 4,
      title: '4. 4-Pillar Consensus & Risk',
      subtitle: consensusVerdict ? `Verdict: ${consensusVerdict}` : 'Kronos · Swarm · Debate',
      files: [
        'core/quant_models/kronos_forecaster.py',
        'core/quant_models/market_swarm.py',
        'core/quant_models/adversarial_committee.py',
        'risk/gatekeeper.py',
        'execution/notifier.py',
      ],
      summary: 'Stress-tests every setup via multi-model simulation, Bull/Bear debate, and hard risk limits.',
      details:
        'Kronos samples 60 future price trajectories (`P(TP before SL)`), MiroFish simulates 5 liquidity cohorts, and TradingAgents debates Bull vs. Bear hazards plus past post-mortem lessons (`decision_memory`) while RiskGatekeeper & SQLite-deduplicated Telegram alerts protect capital.',
      icon: <BrainCircuit size={15} strokeWidth={1.8} />,
    },
    {
      id: 5,
      title: '5. Backtest & Statistical Lab',
      subtitle: 'Walk-Forward · Monte Carlo',
      files: ['backtest/engine.py', 'backtest/quant_math.py', 'backend/ai_strategy_agents.py'],
      summary: 'Validates historical performance with realistic Delta fees + GST, Walk-Forward OOS, and Monte Carlo checks.',
      details:
        'Simulates every trade bar-by-bar with maker/taker fees, 18% GST, slippage, and isolated liquidation checks, alongside 70/30 Walk-Forward & 1,000-run Monte Carlo validation and AI Strategy Lab regime autopsies.',
      icon: <FlaskConical size={15} strokeWidth={1.8} />,
    },
  ];

  const activeStage = stages[selectedStageIdx] || stages[0];

  return (
    <div
      className="qh-modal-backdrop"
      onClick={onClose}
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 10000,
        background: 'rgba(10, 10, 10, 0.52)',
        backdropFilter: 'blur(5px)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 20,
      }}
    >
      <div
        className="qh-modal-card rounded-2xl"
        onClick={(e) => e.stopPropagation()}
        style={{
          width: '100%',
          maxWidth: 1120,
          maxHeight: '92vh',
          overflowY: 'auto',
          background: panelBg,
          border: `1px solid ${border}`,
          boxShadow: '0 24px 64px rgba(0, 0, 0, 0.35)',
          color: ink,
          display: 'flex',
          flexDirection: 'column',
          gap: 18,
          padding: 22,
        }}
      >
        {/* Header */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <HelpCircle size={19} strokeWidth={1.8} style={{ color: '#2563EB' }} />
            <div>
              <h3 style={{ margin: 0, fontSize: 17, fontWeight: 700 }}>
                How Quant Hydra Works — Interactive Architecture &amp; Strategy Guide
              </h3>
              <div style={{ fontSize: 12, color: muted }}>
                Live status on <strong>{symbol} ({resolution})</strong> · Connection:{' '}
                <span className="font-mono">{connStatus}</span> · Quantitative Research Suite
              </div>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            aria-label="Close system guide modal"
            style={{
              background: surfaceBg,
              color: ink,
              border: `1px solid ${border}`,
              borderRadius: 8,
              width: 32,
              height: 32,
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              cursor: 'pointer',
            }}
          >
            <X size={16} />
          </button>
        </div>

        {/* Interactive 5-Stage Pipeline Diagram */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div style={{ fontSize: 11, fontWeight: 700, color: muted, textTransform: 'uppercase', letterSpacing: '0.06em' }}>
            Click any stage below to inspect how data flows from exchange feed to validated quant signals
          </div>

          <div
            style={{
              display: 'flex',
              flexWrap: 'wrap',
              alignItems: 'stretch',
              gap: 6,
            }}
          >
            {stages.map((st, idx) => {
              const selected = idx === selectedStageIdx;
              return (
                <React.Fragment key={st.id}>
                  <button
                    type="button"
                    onClick={() => setSelectedStageIdx(idx)}
                    style={{
                      flex: '1 1 170px',
                      textAlign: 'left',
                      padding: '12px 13px',
                      borderRadius: 10,
                      border: `1.5px solid ${selected ? '#2563EB' : border}`,
                      background: selected ? (dark ? 'rgba(37,99,235,0.18)' : 'rgba(37,99,235,0.08)') : surfaceBg,
                      color: ink,
                      cursor: 'pointer',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 5,
                      transition: 'all 140ms ease',
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, color: selected ? '#2563EB' : ink, fontWeight: 700, fontSize: 12 }}>
                      {st.icon}
                      <span>{st.title}</span>
                    </div>
                    <div style={{ fontSize: 11, fontFamily: 'JetBrains Mono, monospace', color: selected ? '#2563EB' : muted }}>
                      {st.subtitle}
                    </div>
                  </button>
                  {idx < stages.length - 1 && (
                    <div style={{ display: 'flex', alignItems: 'center', color: muted, padding: '0 1px' }}>
                      <ChevronRight size={15} />
                    </div>
                  )}
                </React.Fragment>
              );
            })}
          </div>

          {/* Selected Stage Detail Card */}
          <div
            style={{
              background: surfaceBg,
              border: `1px solid ${border}`,
              borderRadius: 10,
              padding: 15,
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
              <span style={{ fontSize: 14, fontWeight: 700 }}>{activeStage.title} — {activeStage.summary}</span>
              <span
                style={{
                  fontSize: 11,
                  fontFamily: 'JetBrains Mono, monospace',
                  padding: '3px 9px',
                  borderRadius: 999,
                  background: 'rgba(37,99,235,0.12)',
                  color: '#2563EB',
                  fontWeight: 700,
                }}
              >
                {activeStage.subtitle}
              </span>
            </div>
            <div style={{ fontSize: 13, lineHeight: 1.55, color: ink }}>{activeStage.details}</div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center', marginTop: 2 }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 11, color: muted, fontWeight: 700 }}>
                <FileCode2 size={13} /> SOURCE FILES:
              </span>
              {activeStage.files.map((fp) => (
                <code
                  key={fp}
                  style={{
                    fontSize: 11,
                    fontFamily: 'JetBrains Mono, monospace',
                    padding: '2px 8px',
                    borderRadius: 5,
                    background: panelBg,
                    border: `1px solid ${border}`,
                    color: ink,
                  }}
                >
                  {fp}
                </code>
              ))}
            </div>
          </div>
        </div>

        {/* Plain-English Strategy Cheat Sheets */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, fontWeight: 700, textTransform: 'uppercase', color: muted }}>
            <ShieldCheck size={14} style={{ color: '#059669' }} />
            <span>Plain-English Strategy Cheat Sheets (When They Trade vs. Stay Flat)</span>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(250px, 1fr))', gap: 12 }}>
            {STRATEGY_CHEAT_SHEETS.map((s) => (
              <div
                key={s.id}
                style={{
                  background: surfaceBg,
                  border: `1px solid ${border}`,
                  borderRadius: 10,
                  padding: 14,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 8,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                  <span style={{ fontSize: 13, fontWeight: 700 }}>{s.title}</span>
                  <span
                    style={{
                      fontSize: 10,
                      fontWeight: 700,
                      fontFamily: 'JetBrains Mono, monospace',
                      padding: '2px 7px',
                      borderRadius: 5,
                      background: panelBg,
                      border: `1px solid ${border}`,
                      color: '#2563EB',
                    }}
                  >
                    {s.badge}
                  </span>
                </div>
                <div style={{ fontSize: 12, lineHeight: 1.5 }}>
                  <strong style={{ color: '#059669' }}>Enters when: </strong>
                  <span>{s.entersWhen}</span>
                </div>
                <div style={{ fontSize: 12, lineHeight: 1.5, color: muted }}>
                  <strong style={{ color: '#D97706' }}>Stays flat when: </strong>
                  <span>{s.flatWhen}</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
