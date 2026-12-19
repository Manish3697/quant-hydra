'use client';

import React, { useState } from 'react';
import { ChevronDown, ShieldAlert, ShieldCheck } from 'lucide-react';
import {
  ConfluenceRadarResponse,
  ConfluenceZone,
  RadarModeConsensus,
  RadarViewMode,
  ResearchLabRadarPayload,
} from '../types/trading';
import RadialConvictionChart from './RadialConvictionChart';

interface ConfluenceRadarCardProps {
  radar: ConfluenceRadarResponse | null;
  researchRadar?: ResearchLabRadarPayload | null;
  radarMode?: RadarViewMode;
  onChangeRadarMode?: (mode: RadarViewMode) => void;
  dark: boolean;
  isFullscreen?: boolean;
  collapsed?: boolean;
  onToggleCollapsed?: () => void;
  votesOpen?: boolean;
  onToggleVotesOpen?: () => void;
}

function fmtPrice(v: number): string {
  if (!Number.isFinite(v)) return '—';
  if (v >= 1000) return v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (v >= 10) return v.toFixed(2);
  return v.toFixed(4);
}

function voteBadgeStyle(label: string, dark: boolean): { bg: string; color: string; border: string } {
  const up = label.toLowerCase();
  if (up.includes('bull') || up.includes('buy') || up.includes('clear')) {
    return {
      bg: dark ? 'rgba(38, 166, 154, 0.16)' : 'rgba(5, 150, 105, 0.12)',
      color: dark ? '#26A69A' : '#059669',
      border: dark ? 'rgba(38, 166, 154, 0.4)' : 'rgba(5, 150, 105, 0.35)',
    };
  }
  if (up.includes('bear') || up.includes('sell') || up.includes('danger')) {
    return {
      bg: dark ? 'rgba(239, 83, 80, 0.16)' : 'rgba(220, 38, 38, 0.12)',
      color: dark ? '#EF5350' : '#DC2626',
      border: dark ? 'rgba(239, 83, 80, 0.4)' : 'rgba(220, 38, 38, 0.35)',
    };
  }
  if (up.includes('caution')) {
    return {
      bg: 'rgba(245, 158, 11, 0.16)',
      color: '#F59E0B',
      border: 'rgba(245, 158, 11, 0.4)',
    };
  }
  return {
    bg: dark ? 'rgba(120, 123, 134, 0.16)' : 'rgba(107, 114, 128, 0.12)',
    color: dark ? '#9CA3AF' : '#4B5563',
    border: dark ? 'rgba(120, 123, 134, 0.32)' : 'rgba(107, 114, 128, 0.28)',
  };
}

function ZoneRow({
  title,
  zone,
  kind,
  dark,
  ink,
  muted,
  surface,
  border,
}: {
  title: string;
  zone: ConfluenceZone | null;
  kind: 'resist' | 'support';
  dark: boolean;
  ink: string;
  muted: string;
  surface: string;
  border: string;
}) {
  const accent = kind === 'resist' ? (dark ? '#EF5350' : '#DC2626') : (dark ? '#26A69A' : '#059669');
  const tagText = kind === 'resist' ? 'Bearish Signals' : 'Bullish Signals';
  return (
    <div
      style={{
        padding: '5px 7px',
        borderRadius: 5,
        background: surface,
        border: `1px solid ${border}`,
        display: 'flex',
        flexDirection: 'column',
        gap: 3,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
        <span style={{ fontSize: 9.5, fontWeight: 700, letterSpacing: '0.03em', color: accent }}>
          {title}
        </span>
        {zone ? (
          <span style={{ fontSize: 10, fontWeight: 700, color: ink }}>
            ${fmtPrice(zone.low)}–${fmtPrice(zone.high)} · {zone.signal_count} {tagText}
          </span>
        ) : (
          <span style={{ fontSize: 9.5, color: muted }}>No 2+ cluster nearby</span>
        )}
      </div>
      {zone && zone.tags.length > 0 && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 3 }}>
          {zone.tags.slice(0, 4).map((t) => (
            <span
              key={t}
              style={{
                fontSize: 9,
                padding: '1px 5px',
                borderRadius: 3,
                background: kind === 'resist' ? 'rgba(239,83,80,0.12)' : 'rgba(38,166,154,0.12)',
                color: accent,
                fontWeight: 600,
              }}
            >
              {t}
            </span>
          ))}
          {zone.tags.length > 4 && (
            <span style={{ fontSize: 9, color: muted }}>+{zone.tags.length - 4}</span>
          )}
        </div>
      )}
    </div>
  );
}

export default function ConfluenceRadarCard({
  radar,
  researchRadar = null,
  radarMode: radarModeProp,
  onChangeRadarMode,
  dark,
  isFullscreen = false,
  collapsed: collapsedProp,
  onToggleCollapsed,
  votesOpen: votesOpenProp,
  onToggleVotesOpen,
}: ConfluenceRadarCardProps) {
  const [internalCollapsed, setInternalCollapsed] = useState(false);
  const [internalVotesOpen, setInternalVotesOpen] = useState(false);
  const [internalMode, setInternalMode] = useState<RadarViewMode>('indicators');
  const activeMode = radarModeProp ?? internalMode;
  const setActiveMode = (m: RadarViewMode) => {
    if (onChangeRadarMode) onChangeRadarMode(m);
    else setInternalMode(m);
  };
  const collapsed = collapsedProp !== undefined ? collapsedProp : internalCollapsed;
  const votesOpen = votesOpenProp !== undefined ? votesOpenProp : internalVotesOpen;
  const toggleCollapsed = () => {
    if (onToggleCollapsed) onToggleCollapsed();
    else setInternalCollapsed((c) => !c);
  };
  const toggleVotesOpen = () => {
    if (onToggleVotesOpen) onToggleVotesOpen();
    else setInternalVotesOpen((v) => !v);
  };

  if (!radar || !radar.close) return null;

  const panelBg = dark ? 'rgba(19, 23, 34, 0.91)' : 'rgba(255, 255, 255, 0.93)';
  const surface = dark ? 'rgba(30, 34, 45, 0.85)' : '#F8FAFC';
  const border = dark ? '#2A2E39' : '#E5E7EB';
  const ink = dark ? '#D1D4DC' : '#0A0A0A';
  const muted = dark ? '#787B86' : '#6B7280';

  const bullProb = Number(radar.bullish_prob || 0);
  const bearProb = Number(radar.bearish_prob || 0);
  const neutProb = Number(radar.neutral_prob || 0);
  const dom = String(radar.dominant_bias || 'NEUTRAL / CHOP');

  let headlinePct = neutProb;
  let headlineDir = 'NEUTRAL';
  let headlineClr = muted;
  if (dom.includes('BUY') || (bullProb > bearProb && bullProb >= neutProb)) {
    headlinePct = bullProb;
    headlineDir = dom.includes('STRONG') ? 'STRONG BULLISH' : 'BULLISH';
    headlineClr = dark ? '#26A69A' : '#059669';
  } else if (dom.includes('SELL') || (bearProb > bullProb && bearProb >= neutProb)) {
    headlinePct = bearProb;
    headlineDir = dom.includes('STRONG') ? 'STRONG BEARISH' : 'BEARISH';
    headlineClr = dark ? '#EF5350' : '#DC2626';
  }

  const danger = Boolean(radar.news_guard?.is_danger_window);

  return (
    <div
      style={{
        position: 'absolute',
        top: 10,
        right: 80,
        zIndex: 24,
        pointerEvents: 'auto',
        width: collapsed ? 'auto' : votesOpen ? 316 : isFullscreen ? 292 : 276,
        maxWidth: 'calc(100% - 170px)',
        background: panelBg,
        backdropFilter: 'blur(6px)',
        border: `1px solid ${danger ? '#EF5350' : border}`,
        borderRadius: 8,
        padding: collapsed ? '4px 9px' : '7px 9px',
        boxShadow: '0 8px 24px rgba(0,0,0,0.28)',
        fontFamily: 'JetBrains Mono, monospace',
        color: ink,
      }}
    >
      {/* Header Row */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
        <button
          type="button"
          onClick={toggleCollapsed}
          title={collapsed ? 'Expand Confluence & Probability Radar' : 'Collapse Radar'}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 5,
            background: 'transparent',
            border: 'none',
            padding: 0,
            cursor: 'pointer',
            color: ink,
            fontSize: 10,
            fontWeight: 800,
            letterSpacing: '0.02em',
          }}
        >
          <ChevronDown
            size={12}
            style={{
              color: muted,
              transform: collapsed ? 'rotate(-90deg)' : 'none',
              transition: 'transform 0.15s',
            }}
          />
          <span style={{ color: muted }}>CONFLUENCE RADAR</span>
          {collapsed && (
            <span style={{ color: headlineClr, fontWeight: 800 }}>
              · {Math.round(headlinePct)}% {headlineDir} ({radar.agree_count}/{radar.total_votes})
            </span>
          )}
        </button>

        {!collapsed && (
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 3,
              fontSize: 9.5,
              fontWeight: 700,
              color: danger ? '#EF5350' : '#26A69A',
            }}
          >
            {danger ? <ShieldAlert size={11} /> : <ShieldCheck size={11} />}
            {danger ? '-30% News Guard' : 'News Safe'}
          </span>
        )}
      </div>

      {!collapsed && (
        <div style={{ marginTop: 6, display: 'flex', flexDirection: 'column', gap: 6 }}>
          {/* 3-Way Mode Toggle: Indicators | Strategies | Combined */}
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(3, 1fr)',
              gap: 3,
              padding: 2,
              borderRadius: 5,
              background: surface,
              border: `1px solid ${border}`,
            }}
          >
            {(['indicators', 'strategies', 'combined'] as RadarViewMode[]).map((m) => {
              const selected = activeMode === m;
              const lbl = m === 'indicators' ? 'Indicators' : m === 'strategies' ? 'Strategies' : 'Combined';
              return (
                <button
                  key={m}
                  type="button"
                  data-testid={`radar-mode-${m}`}
                  onClick={() => setActiveMode(m)}
                  style={{
                    fontSize: 9,
                    fontWeight: 700,
                    padding: '3px 4px',
                    borderRadius: 4,
                    border: 'none',
                    cursor: 'pointer',
                    background: selected ? '#2962FF' : 'transparent',
                    color: selected ? '#FFFFFF' : muted,
                  }}
                >
                  {lbl}
                </button>
              );
            })}
          </div>

          {activeMode !== 'indicators' ? (
            (() => {
              const modeData: RadarModeConsensus | undefined =
                activeMode === 'strategies'
                  ? researchRadar?.modes?.strategies
                  : researchRadar?.modes?.combined;
              if (!modeData) {
                return (
                  <div style={{ fontSize: 10, color: muted, padding: '10px 4px', textAlign: 'center' }}>
                    Loading win-rate-weighted {activeMode} radar...
                  </div>
                );
              }
              const biasUp = modeData.net_bias;
              const biasClr = biasUp.includes('LONG') ? '#26A69A' : biasUp.includes('SHORT') ? '#EF5350' : muted;
              return (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between' }}>
                    <span style={{ fontSize: 11, fontWeight: 800, color: biasClr }}>
                      {modeData.confluence_score_pct.toFixed(0)}% {biasUp}
                    </span>
                    <span style={{ fontSize: 9.5, fontWeight: 700, color: ink }}>
                      {modeData.agreeing.length}/{modeData.spokes.length} Agree
                    </span>
                  </div>
                  <div style={{ height: 5, width: '100%', borderRadius: 99, overflow: 'hidden', display: 'flex', background: dark ? '#1E222D' : '#E5E7EB' }}>
                    {modeData.bullish_pct > 0 && <div style={{ width: `${modeData.bullish_pct}%`, background: '#26A69A' }} />}
                    {modeData.neutral_pct > 0 && <div style={{ width: `${modeData.neutral_pct}%`, background: '#64748B' }} />}
                    {modeData.bearish_pct > 0 && <div style={{ width: `${modeData.bearish_pct}%`, background: '#EF5350' }} />}
                  </div>
                  <RadialConvictionChart modeConsensus={modeData} dark={dark} size={188} compact />
                  <div style={{ padding: '4px 6px', borderRadius: 5, background: surface, border: `1px solid ${border}`, fontSize: 9 }}>
                    <div style={{ color: '#26A69A', fontWeight: 700, marginBottom: 2 }}>
                      Agreeing ({modeData.agreeing.length}):{' '}
                      <span style={{ color: ink, fontWeight: 500 }}>
                        {modeData.agreeing.slice(0, 4).map((x) => x.short_label).join(', ') || 'None'}
                        {modeData.agreeing.length > 4 ? ` +${modeData.agreeing.length - 4}` : ''}
                      </span>
                    </div>
                    <div style={{ color: '#EF5350', fontWeight: 700 }}>
                      Conflicting ({modeData.conflicting.length}):{' '}
                      <span style={{ color: ink, fontWeight: 500 }}>
                        {modeData.conflicting.slice(0, 4).map((x) => x.short_label).join(', ') || 'None'}
                        {modeData.conflicting.length > 4 ? ` +${modeData.conflicting.length - 4}` : ''}
                      </span>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={toggleVotesOpen}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      width: '100%',
                      padding: '4px 7px',
                      borderRadius: 5,
                      background: surface,
                      border: `1px solid ${border}`,
                      color: ink,
                      fontSize: 9.5,
                      fontWeight: 700,
                      cursor: 'pointer',
                    }}
                  >
                    <span>Weighted Conviction ({modeData.spokes.length})</span>
                    <ChevronDown size={11} style={{ transform: votesOpen ? 'rotate(180deg)' : 'none', color: muted }} />
                  </button>
                  {votesOpen && (
                    <div style={{ maxHeight: 165, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 3 }}>
                      {modeData.spokes.map((sp) => (
                        <div
                          key={`${sp.kind}_${sp.id}`}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            gap: 6,
                            padding: '3px 6px',
                            borderRadius: 4,
                            background: surface,
                            border: `1px solid ${border}`,
                          }}
                        >
                          <span style={{ fontSize: 9.5, fontWeight: 700, color: ink, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {sp.short_label} <span style={{ color: muted, fontWeight: 500 }}>({sp.weight.toFixed(2)}x · {sp.win_rate.toFixed(0)}%)</span>
                          </span>
                          <span
                            style={{
                              fontSize: 9,
                              fontWeight: 800,
                              color: sp.conviction >= 15 ? '#26A69A' : sp.conviction <= -15 ? '#EF5350' : muted,
                            }}
                          >
                            {sp.conviction > 0 ? `+${sp.conviction}` : sp.conviction}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })()
          ) : (
            <>
              {/* Probability Meter */}
              <div>
            <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', marginBottom: 4 }}>
              <span style={{ fontSize: 11.5, fontWeight: 800, color: headlineClr }}>
                {Math.round(headlinePct)}% {headlineDir}
              </span>
              <span style={{ fontSize: 10, fontWeight: 700, color: ink }}>
                {radar.agree_count}/{radar.total_votes} Signals Agree
              </span>
            </div>

            <div
              style={{
                height: 6,
                width: '100%',
                borderRadius: 99,
                overflow: 'hidden',
                display: 'flex',
                background: dark ? '#1E222D' : '#E5E7EB',
              }}
            >
              {bullProb > 0 && <div style={{ width: `${bullProb}%`, background: '#26A69A', transition: 'width 0.25s' }} />}
              {neutProb > 0 && <div style={{ width: `${neutProb}%`, background: '#64748B', transition: 'width 0.25s' }} />}
              {bearProb > 0 && <div style={{ width: `${bearProb}%`, background: '#EF5350', transition: 'width 0.25s' }} />}
            </div>

            <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 3, fontSize: 9, color: muted }}>
              <span style={{ color: '#26A69A', fontWeight: 700 }}>Bull {bullProb.toFixed(0)}%</span>
              <span>Neut {neutProb.toFixed(0)}%</span>
              <span style={{ color: '#EF5350', fontWeight: 700 }}>Bear {bearProb.toFixed(0)}%</span>
            </div>
          </div>

          {/* Clustered S/R Reaction Zones */}
          <ZoneRow
            title="UPSIDE REJECTION ZONE"
            zone={radar.top_upside_rejection}
            kind="resist"
            dark={dark}
            ink={ink}
            muted={muted}
            surface={surface}
            border={border}
          />
          <ZoneRow
            title="DOWNSIDE BOUNCE ZONE"
            zone={radar.top_downside_bounce}
            kind="support"
            dark={dark}
            ink={ink}
            muted={muted}
            surface={surface}
            border={border}
          />

          {/* Live Whale & Crowd Psychology Status */}
          {radar.whale_psychology && (() => {
            const wp = radar.whale_psychology;
            const sqFlag = String(wp.squeeze_guard?.flag || 'BALANCED');
            const isLongSq = sqFlag === 'LONG_SQUEEZE_RISK';
            const isShortSq = sqFlag === 'SHORT_SQUEEZE_RISK';
            const badgeClr = isLongSq
              ? '#EF5350'
              : isShortSq
                ? '#26A69A'
                : wp.vote > 0
                  ? '#26A69A'
                  : wp.vote < 0
                    ? '#EF5350'
                    : muted;
            const badgeBg = isLongSq || wp.vote < 0
              ? 'rgba(239,83,80,0.13)'
              : isShortSq || wp.vote > 0
                ? 'rgba(38,166,154,0.13)'
                : dark
                  ? 'rgba(120,123,134,0.14)'
                  : 'rgba(107,114,128,0.10)';
            return (
              <div
                style={{
                  padding: '5px 7px',
                  borderRadius: 5,
                  background: surface,
                  border: `1px solid ${border}`,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 3,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                  <span style={{ fontSize: 9.5, fontWeight: 700, letterSpacing: '0.03em', color: muted }}>
                    WHALE PSYCHOLOGY
                  </span>
                  <span
                    style={{
                      fontSize: 9.5,
                      fontWeight: 700,
                      padding: '1px 6px',
                      borderRadius: 4,
                      background: badgeBg,
                      color: badgeClr,
                      whiteSpace: 'nowrap',
                    }}
                  >
                    {wp.status_label}
                  </span>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, fontSize: 8.8, color: muted }}>
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {wp.squeeze_guard?.detail || wp.detail}
                  </span>
                  {wp.opposing_target != null && Number.isFinite(wp.opposing_target) && (
                    <span style={{ color: ink, fontWeight: 700, flexShrink: 0 }}>
                      Target ${fmtPrice(wp.opposing_target)}
                    </span>
                  )}
                </div>
              </div>
            );
          })()}

          {/* Expandable Per-Indicator Votes Checklist */}
          <button
            type="button"
            onClick={toggleVotesOpen}
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              width: '100%',
              padding: '4px 7px',
              borderRadius: 5,
              background: surface,
              border: `1px solid ${border}`,
              color: ink,
              fontSize: 9.5,
              fontWeight: 700,
              cursor: 'pointer',
            }}
          >
            <span>Indicator Votes &amp; News Guard ({radar.votes.length})</span>
            <ChevronDown
              size={11}
              style={{ transform: votesOpen ? 'rotate(180deg)' : 'none', transition: 'transform 0.15s', color: muted }}
            />
          </button>

          {votesOpen && (
            <div style={{ maxHeight: 200, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 3 }}>
              {radar.votes.map((v) => {
                const st = voteBadgeStyle(v.signal_label, dark);
                return (
                  <div
                    key={v.name}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 6,
                      padding: '4px 6px',
                      borderRadius: 4,
                      background: surface,
                      border: `1px solid ${border}`,
                    }}
                  >
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontSize: 10, fontWeight: 700, color: ink, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                        {v.name} {v.weight > 0 ? <span style={{ color: muted, fontWeight: 500 }}>({v.weight}x)</span> : null}
                      </div>
                      <div style={{ fontSize: 8.5, color: muted, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                        {v.detail}
                      </div>
                    </div>
                    <span
                      style={{
                        flexShrink: 0,
                        fontSize: 9,
                        fontWeight: 700,
                        padding: '1px 6px',
                        borderRadius: 4,
                        background: st.bg,
                        color: st.color,
                        border: `1px solid ${st.border}`,
                      }}
                    >
                      {v.signal_label}
                    </span>
                  </div>
                );
              })}
            </div>
          )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
