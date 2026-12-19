'use client';

import React, { useState } from 'react';
import {
  Activity,
  Award,
  CheckCircle2,
  FlaskConical,
  Layers,
  RefreshCw,
  ShieldAlert,
  TrendingDown,
  TrendingUp,
  X,
} from 'lucide-react';
import {
  RadarViewMode,
  ResearchLabOverviewResponse,
  ResearchExperimentTradeItem,
  ResearchTrustBadge,
  SymbolCode,
} from '../types/trading';
import RadialConvictionChart from './RadialConvictionChart';

interface ResearchLabPanelProps {
  symbol: SymbolCode;
  resolution: string;
  overview: ResearchLabOverviewResponse | null;
  loading: boolean;
  dark: boolean;
  radarMode: RadarViewMode;
  onChangeRadarMode: (mode: RadarViewMode) => void;
  onRefresh: () => void;
  replayActive?: boolean;
  isDrawer?: boolean;
  onClose?: () => void;
}

function fmtPx(v: number | null | undefined, symbol: string): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  const dec = symbol === 'XRPUSD' ? 4 : symbol === 'ETHUSD' || symbol === 'XAUTUSD' ? 2 : 2;
  return v.toLocaleString('en-US', { minimumFractionDigits: dec, maximumFractionDigits: dec });
}

function fmtTimeIST(ts: number | null | undefined): string {
  if (!ts || !Number.isFinite(ts)) return '—';
  return new Date(ts * 1000).toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: '2-digit',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

function trustBadgeStyle(badge: ResearchTrustBadge, dark: boolean): { bg: string; color: string; border: string } {
  if (badge === 'High Trust') {
    return {
      bg: dark ? 'rgba(38, 166, 154, 0.16)' : 'rgba(5, 150, 105, 0.12)',
      color: dark ? '#26A69A' : '#059669',
      border: dark ? 'rgba(38, 166, 154, 0.45)' : 'rgba(5, 150, 105, 0.35)',
    };
  }
  if (badge === 'Low Trust') {
    return {
      bg: dark ? 'rgba(239, 83, 80, 0.16)' : 'rgba(220, 38, 38, 0.12)',
      color: dark ? '#EF5350' : '#DC2626',
      border: dark ? 'rgba(239, 83, 80, 0.45)' : 'rgba(220, 38, 38, 0.35)',
    };
  }
  return {
    bg: 'rgba(245, 158, 11, 0.14)',
    color: '#F59E0B',
    border: 'rgba(245, 158, 11, 0.38)',
  };
}

function signalPillStyle(sig: string, dark: boolean): { bg: string; color: string; border: string } {
  const s = sig.toUpperCase();
  if (s === 'LONG') {
    return {
      bg: dark ? 'rgba(38, 166, 154, 0.18)' : 'rgba(5, 150, 105, 0.12)',
      color: dark ? '#26A69A' : '#059669',
      border: dark ? 'rgba(38, 166, 154, 0.45)' : 'rgba(5, 150, 105, 0.38)',
    };
  }
  if (s === 'SHORT') {
    return {
      bg: dark ? 'rgba(239, 83, 80, 0.18)' : 'rgba(220, 38, 38, 0.12)',
      color: dark ? '#EF5350' : '#DC2626',
      border: dark ? 'rgba(239, 83, 80, 0.45)' : 'rgba(220, 38, 38, 0.38)',
    };
  }
  return {
    bg: dark ? 'rgba(120, 123, 134, 0.14)' : 'rgba(107, 114, 128, 0.10)',
    color: dark ? '#9CA3AF' : '#4B5563',
    border: dark ? 'rgba(120, 123, 134, 0.3)' : 'rgba(107, 114, 128, 0.25)',
  };
}

export default function ResearchLabPanel({
  symbol,
  resolution,
  overview,
  loading,
  dark,
  radarMode,
  onChangeRadarMode,
  onRefresh,
  replayActive = false,
  isDrawer = false,
  onClose,
}: ResearchLabPanelProps) {
  const [tradeFilter, setTradeFilter] = useState<'all' | 'indicators' | 'strategies'>('all');

  const panelBg = dark ? '#131722' : '#FFFFFF';
  const cardBg = dark ? '#1E222D' : '#F8FAFC';
  const surfaceBg = dark ? '#171B26' : '#F1F5F9';
  const border = dark ? '#2A2E39' : '#E2E8F0';
  const ink = dark ? '#E2E8F0' : '#0F172A';
  const muted = dark ? '#848E9C' : '#64748B';

  const indRankings = overview?.indicators?.rankings || [];
  const stratRankings = overview?.strategies?.rankings || [];
  const activeModeConsensus =
    radarMode === 'indicators'
      ? overview?.radar?.modes?.indicators
      : radarMode === 'strategies'
        ? overview?.radar?.modes?.strategies
        : overview?.radar?.modes?.combined;

  const combinedTrades: (ResearchExperimentTradeItem & { source_kind: 'IND' | 'STRAT' })[] = [
    ...(tradeFilter !== 'strategies'
      ? (overview?.indicators?.recent_trades || []).map((t) => ({ ...t, source_kind: 'IND' as const }))
      : []),
    ...(tradeFilter !== 'indicators'
      ? (overview?.strategies?.recent_trades || []).map((t) => ({ ...t, source_kind: 'STRAT' as const }))
      : []),
  ]
    .sort((a, b) => b.entry_ts - a.entry_ts)
    .slice(0, 35);

  const biasText = activeModeConsensus?.net_bias || 'NEUTRAL';
  const biasClr = biasText.includes('LONG') ? '#26A69A' : biasText.includes('SHORT') ? '#EF5350' : muted;

  return (
    <div
      data-testid="research-lab-panel"
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 14,
        color: ink,
        fontFamily: 'Inter, system-ui, sans-serif',
        padding: isDrawer ? 16 : 0,
      }}
    >
      {/* Header Strip */}
      <div
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 10,
          padding: '12px 14px',
          borderRadius: 10,
          background: cardBg,
          border: `1px solid ${border}`,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <div
            style={{
              width: 34,
              height: 34,
              borderRadius: 8,
              background: 'rgba(41, 98, 255, 0.16)',
              border: '1px solid rgba(41, 98, 255, 0.35)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: '#60A5FA',
            }}
          >
            <FlaskConical size={18} />
          </div>
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span style={{ fontSize: 15, fontWeight: 800 }}>Research Lab &amp; Live Paper Observer</span>
              <span
                style={{
                  fontSize: 10,
                  fontWeight: 700,
                  padding: '2px 7px',
                  borderRadius: 99,
                  background: 'rgba(38, 166, 154, 0.14)',
                  color: '#26A69A',
                  border: '1px solid rgba(38, 166, 154, 0.35)',
                }}
              >
                {symbol} · {resolution}
              </span>
              {replayActive && (
                <span
                  style={{
                    fontSize: 10,
                    fontWeight: 700,
                    padding: '2px 7px',
                    borderRadius: 99,
                    background: 'rgba(245, 158, 11, 0.16)',
                    color: '#F59E0B',
                    border: '1px solid rgba(245, 158, 11, 0.35)',
                  }}
                >
                  Replay Frozen
                </span>
              )}
            </div>
            <div style={{ fontSize: 11.5, color: muted }}>
              Confirmed bar-close detectors, live 1.5x ATR SL / 2.0x ATR TP paper experiments, and win-rate-weighted consensus
            </div>
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <button
            type="button"
            data-testid="research-lab-refresh"
            onClick={onRefresh}
            disabled={loading}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              padding: '6px 11px',
              borderRadius: 7,
              border: `1px solid ${border}`,
              background: surfaceBg,
              color: ink,
              fontSize: 11.5,
              fontWeight: 700,
              cursor: loading ? 'wait' : 'pointer',
            }}
          >
            <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
            <span>{loading ? 'Calibrating...' : 'Recalibrate'}</span>
          </button>
          {isDrawer && onClose && (
            <button
              type="button"
              aria-label="Close Research Lab Drawer"
              onClick={onClose}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                width: 30,
                height: 30,
                borderRadius: 7,
                border: `1px solid ${border}`,
                background: surfaceBg,
                color: ink,
                cursor: 'pointer',
              }}
            >
              <X size={15} />
            </button>
          )}
        </div>
      </div>

      {/* KPI Summary Strip */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))', gap: 10 }}>
        {[
          {
            label: 'Combined Confluence',
            val: overview?.radar?.modes?.combined
              ? `${overview.radar.modes.combined.confluence_score_pct.toFixed(0)}% ${overview.radar.modes.combined.net_bias}`
              : '—',
            sub: `${overview?.radar?.modes?.combined?.agreeing?.length ?? 0} agree · ${overview?.radar?.modes?.combined?.conflicting?.length ?? 0} conflict`,
            clr: biasClr,
          },
          {
            label: 'Active Indicator Signals',
            val: `${(overview?.indicators?.summary?.active_longs ?? 0) + (overview?.indicators?.summary?.active_shorts ?? 0)} / ${indRankings.length}`,
            sub: `${overview?.indicators?.summary?.active_longs ?? 0} LONG · ${overview?.indicators?.summary?.active_shorts ?? 0} SHORT`,
            clr: '#60A5FA',
          },
          {
            label: 'Active Strategy Setups',
            val: `${(overview?.strategies?.summary?.active_longs ?? 0) + (overview?.strategies?.summary?.active_shorts ?? 0)} / ${stratRankings.length}`,
            sub: `${overview?.strategies?.summary?.active_longs ?? 0} LONG · ${overview?.strategies?.summary?.active_shorts ?? 0} SHORT`,
            clr: '#26A69A',
          },
          {
            label: 'Top Ranked Strategy',
            val: stratRankings[0]?.strategy_name || '—',
            sub: stratRankings[0]
              ? `Hist ${stratRankings[0].historical_win_rate.toFixed(1)}% · PF ${stratRankings[0].historical_profit_factor.toFixed(2)}`
              : 'Loading...',
            clr: '#F59E0B',
          },
        ].map((k) => (
          <div
            key={k.label}
            style={{
              padding: '10px 12px',
              borderRadius: 8,
              background: cardBg,
              border: `1px solid ${border}`,
            }}
          >
            <div style={{ fontSize: 10, fontWeight: 700, color: muted, textTransform: 'uppercase', letterSpacing: '0.04em' }}>
              {k.label}
            </div>
            <div style={{ fontSize: 14, fontWeight: 800, color: k.clr, marginTop: 3, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
              {k.val}
            </div>
            <div style={{ fontSize: 10.5, color: muted, marginTop: 2 }}>{k.sub}</div>
          </div>
        ))}
      </div>

      {/* Section 1: Multi-Mode Strategy & Indicator Confluence Radar */}
      <section
        style={{
          padding: 14,
          borderRadius: 10,
          background: cardBg,
          border: `1px solid ${border}`,
          display: 'flex',
          flexDirection: 'column',
          gap: 12,
        }}
      >
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Layers size={16} color="#2962FF" />
            <span style={{ fontSize: 13.5, fontWeight: 800 }}>Strategy &amp; Indicator Confluence Radar</span>
          </div>
          <div
            style={{
              display: 'inline-flex',
              padding: 3,
              borderRadius: 7,
              background: surfaceBg,
              border: `1px solid ${border}`,
              gap: 3,
            }}
          >
            {(['indicators', 'strategies', 'combined'] as RadarViewMode[]).map((m) => {
              const selected = radarMode === m;
              const label = m === 'indicators' ? 'Indicators' : m === 'strategies' ? 'Strategies' : 'Combined';
              return (
                <button
                  key={m}
                  type="button"
                  data-testid={`rl-radar-mode-${m}`}
                  onClick={() => onChangeRadarMode(m)}
                  style={{
                    padding: '4px 10px',
                    borderRadius: 5,
                    border: 'none',
                    fontSize: 11,
                    fontWeight: 700,
                    cursor: 'pointer',
                    background: selected ? '#2962FF' : 'transparent',
                    color: selected ? '#FFFFFF' : muted,
                  }}
                >
                  {label}
                </button>
              );
            })}
          </div>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: isDrawer ? '1fr' : 'minmax(260px, 320px) 1fr', gap: 16, alignItems: 'center' }}>
          <div
            style={{
              padding: 10,
              borderRadius: 8,
              background: surfaceBg,
              border: `1px solid ${border}`,
              display: 'flex',
              justifyContent: 'center',
            }}
          >
            <RadialConvictionChart modeConsensus={activeModeConsensus} dark={dark} size={256} />
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <div>
                <div style={{ fontSize: 10.5, fontWeight: 700, color: muted }}>WIN-RATE-WEIGHTED CONFLUENCE SCORE</div>
                <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, marginTop: 2 }}>
                  <span data-testid="rl-confluence-score" style={{ fontSize: 22, fontWeight: 900, color: biasClr, fontVariantNumeric: 'tabular-nums' }}>
                    {activeModeConsensus ? `${activeModeConsensus.confluence_score_pct.toFixed(1)}%` : '—'}
                  </span>
                  <span
                    style={{
                      fontSize: 11.5,
                      fontWeight: 800,
                      padding: '2px 8px',
                      borderRadius: 5,
                      background: biasText.includes('LONG')
                        ? 'rgba(38,166,154,0.16)'
                        : biasText.includes('SHORT')
                          ? 'rgba(239,83,80,0.16)'
                          : 'rgba(100,116,139,0.16)',
                      color: biasClr,
                    }}
                  >
                    {biasText}
                  </span>
                </div>
              </div>
              <div style={{ fontSize: 11, color: muted, fontFamily: 'JetBrains Mono, monospace' }}>
                Weighted Net: <strong style={{ color: biasClr }}>{activeModeConsensus ? `${activeModeConsensus.weighted_conviction > 0 ? '+' : ''}${activeModeConsensus.weighted_conviction.toFixed(1)}` : '—'}</strong>
              </div>
            </div>

            {activeModeConsensus && (
              <div>
                <div style={{ height: 8, width: '100%', borderRadius: 99, overflow: 'hidden', display: 'flex', background: panelBg }}>
                  {activeModeConsensus.bullish_pct > 0 && <div style={{ width: `${activeModeConsensus.bullish_pct}%`, background: '#26A69A' }} />}
                  {activeModeConsensus.neutral_pct > 0 && <div style={{ width: `${activeModeConsensus.neutral_pct}%`, background: '#64748B' }} />}
                  {activeModeConsensus.bearish_pct > 0 && <div style={{ width: `${activeModeConsensus.bearish_pct}%`, background: '#EF5350' }} />}
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 4, fontSize: 10, color: muted }}>
                  <span style={{ color: '#26A69A', fontWeight: 700 }}>Bull {activeModeConsensus.bullish_pct.toFixed(1)}%</span>
                  <span>Neutral {activeModeConsensus.neutral_pct.toFixed(1)}%</span>
                  <span style={{ color: '#EF5350', fontWeight: 700 }}>Bear {activeModeConsensus.bearish_pct.toFixed(1)}%</span>
                </div>
              </div>
            )}

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
              <div style={{ padding: 9, borderRadius: 7, background: surfaceBg, border: `1px solid ${border}` }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 10.5, fontWeight: 800, color: '#26A69A', marginBottom: 6 }}>
                  <CheckCircle2 size={13} />
                  <span>Agreeing ({activeModeConsensus?.agreeing?.length ?? 0})</span>
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                  {(activeModeConsensus?.agreeing || []).map((item) => (
                    <span
                      key={`${item.kind}_${item.id}`}
                      title={`${item.name} · Weight ${item.weight.toFixed(2)}x · Win Rate ${item.win_rate.toFixed(1)}%`}
                      style={{
                        fontSize: 10,
                        fontWeight: 600,
                        padding: '2px 6px',
                        borderRadius: 4,
                        background: 'rgba(38,166,154,0.14)',
                        color: '#26A69A',
                        border: '1px solid rgba(38,166,154,0.3)',
                      }}
                    >
                      {item.short_label} ({item.weight.toFixed(1)}x)
                    </span>
                  ))}
                  {(!activeModeConsensus || activeModeConsensus.agreeing.length === 0) && (
                    <span style={{ fontSize: 10, color: muted }}>None aligned</span>
                  )}
                </div>
              </div>

              <div style={{ padding: 9, borderRadius: 7, background: surfaceBg, border: `1px solid ${border}` }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 10.5, fontWeight: 800, color: '#EF5350', marginBottom: 6 }}>
                  <ShieldAlert size={13} />
                  <span>Conflicting ({activeModeConsensus?.conflicting?.length ?? 0})</span>
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                  {(activeModeConsensus?.conflicting || []).map((item) => (
                    <span
                      key={`${item.kind}_${item.id}`}
                      title={`${item.name} · Conviction ${item.conviction} · Win Rate ${item.win_rate.toFixed(1)}%`}
                      style={{
                        fontSize: 10,
                        fontWeight: 600,
                        padding: '2px 6px',
                        borderRadius: 4,
                        background: 'rgba(239,83,80,0.14)',
                        color: '#EF5350',
                        border: '1px solid rgba(239,83,80,0.3)',
                      }}
                    >
                      {item.short_label} ({item.conviction > 0 ? `+${item.conviction}` : item.conviction})
                    </span>
                  ))}
                  {(!activeModeConsensus || activeModeConsensus.conflicting.length === 0) && (
                    <span style={{ fontSize: 10, color: muted }}>Zero conflicts</span>
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Section 2: Indicator Research & Live Paper-Trade Rank List */}
      <section style={{ padding: 14, borderRadius: 10, background: cardBg, border: `1px solid ${border}` }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
            <Activity size={16} color="#60A5FA" />
            <span style={{ fontSize: 13.5, fontWeight: 800 }}>Indicator Research Rank List (1.5x ATR SL / 2.0x ATR TP)</span>
          </div>
          <span style={{ fontSize: 10.5, color: muted }}>{indRankings.length} non-repainting indicators</span>
        </div>

        <div style={{ overflowX: 'auto' }}>
          <table data-testid="indicator-rank-table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11.5 }}>
            <thead>
              <tr style={{ borderBottom: `1px solid ${border}`, color: muted, textAlign: 'left', fontSize: 10 }}>
                <th style={{ padding: '6px 8px' }}>Rank</th>
                <th style={{ padding: '6px 8px' }}>Indicator</th>
                <th style={{ padding: '6px 8px' }}>Active Signal</th>
                <th style={{ padding: '6px 8px' }}>Live Paper WR</th>
                <th style={{ padding: '6px 8px' }}>Hist. WR</th>
                <th style={{ padding: '6px 8px' }}>Avg R</th>
                <th style={{ padding: '6px 8px' }}>Paper Trades (W/L)</th>
                <th style={{ padding: '6px 8px' }}>Trust</th>
              </tr>
            </thead>
            <tbody>
              {indRankings.map((row) => {
                const sigSt = signalPillStyle(row.active_signal, dark);
                const trSt = trustBadgeStyle(row.trust_badge, dark);
                return (
                  <tr key={row.indicator_id} style={{ borderBottom: `1px solid ${border}` }}>
                    <td style={{ padding: '7px 8px', fontWeight: 800, color: row.rank <= 2 ? '#F59E0B' : ink }}>
                      #{row.rank}
                    </td>
                    <td style={{ padding: '7px 8px' }}>
                      <div style={{ fontWeight: 700, color: ink }}>{row.indicator_name}</div>
                      <div style={{ fontSize: 9.5, color: muted }}>{row.detail}</div>
                    </td>
                    <td style={{ padding: '7px 8px' }}>
                      <span
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 4,
                          padding: '2px 7px',
                          borderRadius: 4,
                          fontSize: 10,
                          fontWeight: 800,
                          background: sigSt.bg,
                          color: sigSt.color,
                          border: `1px solid ${sigSt.border}`,
                        }}
                      >
                        {row.active_signal === 'LONG' && <TrendingUp size={11} />}
                        {row.active_signal === 'SHORT' && <TrendingDown size={11} />}
                        {row.active_signal}
                      </span>
                    </td>
                    <td style={{ padding: '7px 8px', fontWeight: 700, fontVariantNumeric: 'tabular-nums' }}>
                      {row.total_live_trades > 0 ? `${row.live_win_rate.toFixed(1)}%` : '—'}
                    </td>
                    <td style={{ padding: '7px 8px', fontWeight: 700, fontVariantNumeric: 'tabular-nums', color: row.historical_win_rate >= 50 ? '#26A69A' : ink }}>
                      {row.historical_win_rate.toFixed(1)}% <span style={{ color: muted, fontWeight: 500, fontSize: 10 }}>({row.historical_trades})</span>
                    </td>
                    <td style={{ padding: '7px 8px', fontWeight: 700, fontVariantNumeric: 'tabular-nums', color: row.avg_r_multiple >= 0 ? '#26A69A' : '#EF5350' }}>
                      {row.avg_r_multiple >= 0 ? `+${row.avg_r_multiple.toFixed(2)}R` : `${row.avg_r_multiple.toFixed(2)}R`}
                    </td>
                    <td style={{ padding: '7px 8px', fontVariantNumeric: 'tabular-nums' }}>
                      <span style={{ color: '#26A69A', fontWeight: 700 }}>{row.live_wins}W</span> /{' '}
                      <span style={{ color: '#EF5350', fontWeight: 700 }}>{row.live_losses}L</span>
                      {row.open_trades > 0 && <span style={{ color: muted, fontSize: 10 }}> (+{row.open_trades} open)</span>}
                    </td>
                    <td style={{ padding: '7px 8px' }}>
                      <span
                        style={{
                          padding: '2px 7px',
                          borderRadius: 99,
                          fontSize: 10,
                          fontWeight: 700,
                          background: trSt.bg,
                          color: trSt.color,
                          border: `1px solid ${trSt.border}`,
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {row.trust_badge}
                      </span>
                    </td>
                  </tr>
                );
              })}
              {indRankings.length === 0 && (
                <tr>
                  <td colSpan={8} style={{ padding: 14, textAlign: 'center', color: muted }}>
                    {loading ? 'Calibrating indicator lookback grid...' : 'No indicator ranking rows available yet.'}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Section 3: Unified Strategy Signal Aggregator & Live Strategy Rank List */}
      <section style={{ padding: 14, borderRadius: 10, background: cardBg, border: `1px solid ${border}` }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 10 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
            <Award size={16} color="#26A69A" />
            <span style={{ fontSize: 13.5, fontWeight: 800 }}>Unified Strategy Signals &amp; Strategy Rank List</span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            {overview?.strategies?.qhs_adaptive_tuning && (
              <span
                data-testid="qhs-adaptive-badge"
                style={{
                  fontSize: 10,
                  fontWeight: 700,
                  padding: '2px 8px',
                  borderRadius: 99,
                  background: overview.strategies.qhs_adaptive_tuning.m1_underperforming
                    ? 'rgba(245, 158, 11, 0.14)'
                    : 'rgba(38, 166, 154, 0.14)',
                  color: overview.strategies.qhs_adaptive_tuning.m1_underperforming ? '#F59E0B' : '#26A69A',
                  border: `1px solid ${
                    overview.strategies.qhs_adaptive_tuning.m1_underperforming
                      ? 'rgba(245, 158, 11, 0.38)'
                      : 'rgba(38, 166, 154, 0.35)'
                  }`,
                }}
              >
                QHS Adaptive · M1 WR {(overview.strategies.qhs_adaptive_tuning.method1?.win_rate ?? 0).toFixed(0)}% / PF{' '}
                {(overview.strategies.qhs_adaptive_tuning.method1?.profit_factor ?? 1).toFixed(2)} vs M2 WR{' '}
                {(overview.strategies.qhs_adaptive_tuning.method2?.win_rate ?? 0).toFixed(0)}% / PF{' '}
                {(overview.strategies.qhs_adaptive_tuning.method2?.profit_factor ?? 1).toFixed(2)} · FVG &gt;={' '}
                {(overview.strategies.qhs_adaptive_tuning.base_fvg_atr_floor ?? 0.25).toFixed(2)} ATR
              </span>
            )}
            <span style={{ fontSize: 10.5, color: muted }}>{stratRankings.length} unified strategies</span>
          </div>
        </div>

        <div style={{ overflowX: 'auto' }}>
          <table data-testid="strategy-rank-table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11.5 }}>
            <thead>
              <tr style={{ borderBottom: `1px solid ${border}`, color: muted, textAlign: 'left', fontSize: 10 }}>
                <th style={{ padding: '6px 8px' }}>Rank</th>
                <th style={{ padding: '6px 8px' }}>Strategy</th>
                <th style={{ padding: '6px 8px' }}>Active Signal</th>
                <th style={{ padding: '6px 8px' }}>Live WR</th>
                <th style={{ padding: '6px 8px' }}>Hist. WR</th>
                <th style={{ padding: '6px 8px' }}>Profit Factor</th>
                <th style={{ padding: '6px 8px' }}>Avg R</th>
                <th style={{ padding: '6px 8px' }}>Paper (W/L)</th>
                <th style={{ padding: '6px 8px' }}>Trust</th>
              </tr>
            </thead>
            <tbody>
              {stratRankings.map((row) => {
                const sigSt = signalPillStyle(row.active_signal, dark);
                const trSt = trustBadgeStyle(row.trust_badge, dark);
                return (
                  <tr key={row.strategy_id} style={{ borderBottom: `1px solid ${border}` }}>
                    <td style={{ padding: '7px 8px', fontWeight: 800, color: row.rank <= 3 ? '#F59E0B' : ink }}>
                      #{row.rank}
                    </td>
                    <td style={{ padding: '7px 8px' }}>
                      <div style={{ fontWeight: 700, color: ink }}>{row.strategy_name}</div>
                      <div style={{ fontSize: 9.5, color: muted }}>
                        {row.entry_price
                          ? `Entry $${fmtPx(row.entry_price, symbol)} · SL $${fmtPx(row.stop_loss, symbol)} · TP $${fmtPx(row.take_profit, symbol)}`
                          : row.detail}
                      </div>
                    </td>
                    <td style={{ padding: '7px 8px' }}>
                      <span
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 4,
                          padding: '2px 7px',
                          borderRadius: 4,
                          fontSize: 10,
                          fontWeight: 800,
                          background: sigSt.bg,
                          color: sigSt.color,
                          border: `1px solid ${sigSt.border}`,
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {row.active_signal}
                      </span>
                    </td>
                    <td style={{ padding: '7px 8px', fontWeight: 700, fontVariantNumeric: 'tabular-nums' }}>
                      {row.total_live_trades > 0 ? `${row.live_win_rate.toFixed(1)}%` : '—'}
                    </td>
                    <td style={{ padding: '7px 8px', fontWeight: 700, fontVariantNumeric: 'tabular-nums', color: row.historical_win_rate >= 50 ? '#26A69A' : ink }}>
                      {row.historical_win_rate.toFixed(1)}% <span style={{ color: muted, fontWeight: 500, fontSize: 10 }}>({row.historical_trades})</span>
                    </td>
                    <td style={{ padding: '7px 8px', fontWeight: 700, fontVariantNumeric: 'tabular-nums', color: row.historical_profit_factor >= 1.3 ? '#26A69A' : ink }}>
                      {row.historical_profit_factor.toFixed(2)}
                    </td>
                    <td style={{ padding: '7px 8px', fontWeight: 700, fontVariantNumeric: 'tabular-nums', color: row.avg_r_multiple >= 0 ? '#26A69A' : '#EF5350' }}>
                      {row.avg_r_multiple >= 0 ? `+${row.avg_r_multiple.toFixed(2)}R` : `${row.avg_r_multiple.toFixed(2)}R`}
                    </td>
                    <td style={{ padding: '7px 8px', fontVariantNumeric: 'tabular-nums' }}>
                      <span style={{ color: '#26A69A', fontWeight: 700 }}>{row.live_wins}W</span> /{' '}
                      <span style={{ color: '#EF5350', fontWeight: 700 }}>{row.live_losses}L</span>
                      {row.open_trades > 0 && <span style={{ color: muted, fontSize: 10 }}> (+{row.open_trades} open)</span>}
                    </td>
                    <td style={{ padding: '7px 8px' }}>
                      <span
                        style={{
                          padding: '2px 7px',
                          borderRadius: 99,
                          fontSize: 10,
                          fontWeight: 700,
                          background: trSt.bg,
                          color: trSt.color,
                          border: `1px solid ${trSt.border}`,
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {row.trust_badge}
                      </span>
                    </td>
                  </tr>
                );
              })}
              {stratRankings.length === 0 && (
                <tr>
                  <td colSpan={9} style={{ padding: 14, textAlign: 'center', color: muted }}>
                    {loading ? 'Running unified strategy pass...' : 'No strategy rows available yet.'}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Section 4: Live SQLite Paper Experiment Trades */}
      <section style={{ padding: 14, borderRadius: 10, background: cardBg, border: `1px solid ${border}` }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 10 }}>
          <span style={{ fontSize: 13, fontWeight: 800 }}>Live Paper Experiment Log (SQLite)</span>
          <div style={{ display: 'inline-flex', gap: 4 }}>
            {(['all', 'indicators', 'strategies'] as const).map((f) => (
              <button
                key={f}
                type="button"
                onClick={() => setTradeFilter(f)}
                style={{
                  padding: '3px 8px',
                  borderRadius: 5,
                  border: `1px solid ${tradeFilter === f ? '#2962FF' : border}`,
                  background: tradeFilter === f ? 'rgba(41,98,255,0.18)' : surfaceBg,
                  color: tradeFilter === f ? '#60A5FA' : muted,
                  fontSize: 10.5,
                  fontWeight: 700,
                  cursor: 'pointer',
                  textTransform: 'capitalize',
                }}
              >
                {f}
              </button>
            ))}
          </div>
        </div>

        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11 }}>
            <thead>
              <tr style={{ borderBottom: `1px solid ${border}`, color: muted, textAlign: 'left', fontSize: 10 }}>
                <th style={{ padding: '5px 7px' }}>Entry Time</th>
                <th style={{ padding: '5px 7px' }}>Source</th>
                <th style={{ padding: '5px 7px' }}>Side</th>
                <th style={{ padding: '5px 7px' }}>Entry / SL / TP</th>
                <th style={{ padding: '5px 7px' }}>Status</th>
                <th style={{ padding: '5px 7px' }}>Held</th>
                <th style={{ padding: '5px 7px' }}>R-Multiple</th>
              </tr>
            </thead>
            <tbody>
              {combinedTrades.map((t) => {
                const isWin = t.outcome === 'WIN';
                const isLoss = t.outcome === 'LOSS';
                return (
                  <tr key={`${t.source_kind}_${t.id}`} style={{ borderBottom: `1px solid ${border}` }}>
                    <td style={{ padding: '6px 7px', color: muted, whiteSpace: 'nowrap' }}>{fmtTimeIST(t.entry_ts)}</td>
                    <td style={{ padding: '6px 7px' }}>
                      <span style={{ fontSize: 9, fontWeight: 800, color: t.source_kind === 'IND' ? '#60A5FA' : '#26A69A', marginRight: 5 }}>
                        [{t.source_kind}]
                      </span>
                      <span style={{ fontWeight: 700 }}>{t.entity_name}</span>
                    </td>
                    <td style={{ padding: '6px 7px', fontWeight: 800, color: t.side === 'LONG' ? '#26A69A' : '#EF5350' }}>{t.side}</td>
                    <td style={{ padding: '6px 7px', fontFamily: 'JetBrains Mono, monospace', fontSize: 10 }}>
                      {fmtPx(t.entry_price, symbol)} / {fmtPx(t.stop_loss, symbol)} / {fmtPx(t.take_profit, symbol)}
                    </td>
                    <td style={{ padding: '6px 7px' }}>
                      <span
                        style={{
                          fontSize: 10,
                          fontWeight: 700,
                          color: isWin ? '#26A69A' : isLoss ? '#EF5350' : '#F59E0B',
                        }}
                      >
                        {t.status === 'OPEN' ? 'OPEN' : `${t.outcome} (${t.exit_reason || 'CLOSED'})`}
                      </span>
                    </td>
                    <td style={{ padding: '6px 7px', color: muted }}>{t.bars_held}b</td>
                    <td
                      style={{
                        padding: '6px 7px',
                        fontWeight: 800,
                        fontVariantNumeric: 'tabular-nums',
                        color: t.r_multiple > 0 ? '#26A69A' : t.r_multiple < 0 ? '#EF5350' : muted,
                      }}
                    >
                      {t.status === 'OPEN' ? '—' : `${t.r_multiple > 0 ? '+' : ''}${t.r_multiple.toFixed(2)}R`}
                    </td>
                  </tr>
                );
              })}
              {combinedTrades.length === 0 && (
                <tr>
                  <td colSpan={7} style={{ padding: 12, textAlign: 'center', color: muted }}>
                    Observer active: paper experiment trades open automatically when a closed bar triggers a confirmed LONG or SHORT setup.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
