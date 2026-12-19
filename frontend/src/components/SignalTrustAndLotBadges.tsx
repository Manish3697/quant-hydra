'use client';

import React, { useEffect, useState } from 'react';
import { CheckCircle2, ShieldAlert, ShieldCheck, X, XCircle } from 'lucide-react';
import { TrustGateItem } from '../types/trading';

interface SignalTrustAndLotBadgesProps {
  trustScore?: number;
  trustGrade?: string;
  trustGates?: TrustGateItem[];
  lotScaleLabel?: string;
  trendTier?: string;
  riskPct?: number;
  riskUsd?: number;
  riskInr?: number;
  recommendedLots?: number;
  recommendedQty?: number;
  unit?: string;
  dark?: boolean;
  compact?: boolean;
}

export default function SignalTrustAndLotBadges({
  trustScore,
  trustGrade,
  trustGates,
  lotScaleLabel,
  trendTier,
  riskPct,
  riskUsd,
  riskInr,
  recommendedLots,
  recommendedQty,
  unit = '',
  dark = false,
  compact = false,
}: SignalTrustAndLotBadgesProps) {
  const [proofOpen, setProofOpen] = useState(false);

  useEffect(() => {
    if (!proofOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setProofOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [proofOpen]);

  const score = typeof trustScore === 'number' ? Math.round(trustScore) : null;
  const grade = trustGrade || (score !== null ? (score >= 85 ? 'VERIFIED A+' : score >= 70 ? 'VERIFIED A' : 'RESEARCH SHADOW') : 'RESEARCH SHADOW');
  const gates = Array.isArray(trustGates) ? trustGates : [];

  const trustStyle =
    grade === 'VERIFIED A+'
      ? { fg: '#059669', bg: 'rgba(16,185,129,0.14)', bd: 'rgba(16,185,129,0.42)' }
      : grade === 'VERIFIED A'
      ? { fg: '#2563EB', bg: 'rgba(37,99,235,0.12)', bd: 'rgba(37,99,235,0.4)' }
      : { fg: '#D97706', bg: 'rgba(245,158,11,0.13)', bd: 'rgba(245,158,11,0.42)' };

  const tier = trendTier || '';
  const isVetoed = tier === 'VETOED' || (riskPct === 0 && tier !== '');
  const lotText = lotScaleLabel || (tier === 'FULL_TREND_ALIGNED' ? 'BIG LOT (WITH TREND)' : tier === 'COUNTER_TREND' ? 'SMALL LOT (COUNTER-TREND)' : 'STANDARD LOT (PULLBACK)');
  const lotStyle = isVetoed
    ? { fg: '#DC2626', bg: 'rgba(220,38,38,0.12)', bd: 'rgba(220,38,38,0.4)' }
    : tier === 'FULL_TREND_ALIGNED' || lotText.includes('BIG LOT')
    ? { fg: '#059669', bg: 'rgba(16,185,129,0.14)', bd: 'rgba(16,185,129,0.42)' }
    : tier === 'COUNTER_TREND' || lotText.includes('SMALL LOT')
    ? { fg: '#D97706', bg: 'rgba(245,158,11,0.13)', bd: 'rgba(245,158,11,0.4)' }
    : { fg: '#2563EB', bg: 'rgba(37,99,235,0.12)', bd: 'rgba(37,99,235,0.38)' };

  const lotsVal = typeof recommendedLots === 'number' ? recommendedLots : 0;
  const rPct = typeof riskPct === 'number' ? riskPct : 0;
  const rUsd = typeof riskUsd === 'number' ? riskUsd : 0;
  const rInr = typeof riskInr === 'number' ? riskInr : 0;

  const panelBg = dark ? '#131722' : '#FFFFFF';
  const surfaceBg = dark ? '#1A1F2E' : '#F8FAFC';
  const border = dark ? '#2A2E39' : '#E5E7EB';
  const ink = dark ? '#F3F4F6' : '#0A0A0A';
  const muted = dark ? '#9CA3AF' : '#6B7280';

  return (
    <>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
        {/* 7-Gate Trust Badge */}
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            setProofOpen(true);
          }}
          title="Click to inspect all 7 mathematical Trust Gates for this signal"
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 5,
            padding: compact ? '3px 7px' : '4px 10px',
            borderRadius: 99,
            border: `1px solid ${trustStyle.bd}`,
            background: trustStyle.bg,
            color: trustStyle.fg,
            fontSize: compact ? 10 : 11,
            fontWeight: 800,
            cursor: 'pointer',
            whiteSpace: 'nowrap',
          }}
        >
          {grade.startsWith('VERIFIED') ? <ShieldCheck size={compact ? 11 : 13} /> : <ShieldAlert size={compact ? 11 : 13} />}
          <span>{grade}</span>
          {score !== null && <span className="font-mono">({score}/100)</span>}
          {!compact && <span style={{ textDecoration: 'underline', marginLeft: 2 }}>View 7-Gate Proof</span>}
        </button>

        {/* Trend-Scaled Lot Allocation Pill */}
        <span
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 5,
            padding: compact ? '3px 7px' : '4px 10px',
            borderRadius: 99,
            border: `1px solid ${lotStyle.bd}`,
            background: lotStyle.bg,
            color: lotStyle.fg,
            fontSize: compact ? 10 : 11,
            fontWeight: 700,
            whiteSpace: 'nowrap',
          }}
        >
          <span>{isVetoed ? 'VETOED (0 LOTS)' : lotText}</span>
          {!isVetoed && (
            <span className="font-mono">
              · {lotsVal.toFixed(lotsVal >= 10 ? 1 : 2)} Lots ({rPct.toFixed(2)}%
              {!compact && rUsd > 0 ? ` · $${rUsd.toFixed(2)} / ₹${Math.round(rInr).toLocaleString('en-IN')}` : ''}
              {!compact && recommendedQty ? ` · ${recommendedQty} ${unit}` : ''})
            </span>
          )}
        </span>
      </div>

      {proofOpen && (
        <div
          className="qh-modal-backdrop"
          onClick={(e) => {
            e.stopPropagation();
            setProofOpen(false);
          }}
          style={{
            position: 'fixed',
            inset: 0,
            zIndex: 1260,
            background: 'rgba(10,12,18,0.62)',
            backdropFilter: 'blur(4px)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            padding: 20,
          }}
        >
          <div
            className="qh-modal-card"
            onClick={(e) => e.stopPropagation()}
            style={{
              width: '100%',
              maxWidth: 720,
              maxHeight: '88vh',
              background: panelBg,
              color: ink,
              border: `1px solid ${border}`,
              borderRadius: 12,
              boxShadow: '0 24px 64px rgba(0,0,0,0.34)',
              display: 'flex',
              flexDirection: 'column',
              overflow: 'hidden',
            }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                padding: '14px 18px',
                borderBottom: `1px solid ${border}`,
                background: surfaceBg,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <ShieldCheck size={18} style={{ color: trustStyle.fg }} />
                <div>
                  <div style={{ fontSize: 15, fontWeight: 800 }}>
                    7-Gate Signal Trust &amp; Proof Certificate — {grade} ({score ?? 0}/100)
                  </div>
                  <div style={{ fontSize: 11, color: muted }}>
                    {lotText} · Risk Allocation {rPct.toFixed(2)}% ({lotsVal} Lots · ${rUsd.toFixed(2)} / ₹{Math.round(rInr).toLocaleString('en-IN')})
                  </div>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setProofOpen(false)}
                style={{
                  background: 'transparent',
                  border: `1px solid ${border}`,
                  borderRadius: 6,
                  padding: '6px 8px',
                  color: muted,
                  cursor: 'pointer',
                  display: 'inline-flex',
                }}
              >
                <X size={15} />
              </button>
            </div>

            <div style={{ padding: 16, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 10 }}>
              {gates.length === 0 ? (
                <div style={{ padding: 24, textAlign: 'center', color: muted, fontSize: 13 }}>
                  Detailed gate breakdown unavailable for this legacy row. Refresh signals to inspect full 7-Gate telemetry.
                </div>
              ) : (
                gates.map((g) => (
                  <div
                    key={g.id}
                    style={{
                      background: surfaceBg,
                      border: `1px solid ${g.passed ? 'rgba(16,185,129,0.35)' : 'rgba(239,68,68,0.35)'}`,
                      borderRadius: 10,
                      padding: 12,
                      display: 'flex',
                      alignItems: 'flex-start',
                      justifyContent: 'space-between',
                      gap: 12,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'flex-start', gap: 10 }}>
                      {g.passed ? (
                        <CheckCircle2 size={17} style={{ color: '#10B981', marginTop: 2, flexShrink: 0 }} />
                      ) : (
                        <XCircle size={17} style={{ color: '#EF4444', marginTop: 2, flexShrink: 0 }} />
                      )}
                      <div>
                        <div style={{ fontSize: 13, fontWeight: 700 }}>
                          Gate {g.gate_number}: {g.name}
                        </div>
                        <div className="font-mono" style={{ fontSize: 11, color: g.passed ? '#059669' : '#DC2626', marginTop: 2 }}>
                          Measured: {g.actual_value}
                        </div>
                        <div style={{ fontSize: 11, color: muted, marginTop: 2 }}>
                          Requirement: {g.requirement}
                        </div>
                        <div style={{ fontSize: 12, color: dark ? '#D1D5DB' : '#374151', marginTop: 4 }}>
                          {g.explanation}
                        </div>
                      </div>
                    </div>
                    <span
                      className="font-mono"
                      style={{
                        fontSize: 12,
                        fontWeight: 800,
                        padding: '3px 8px',
                        borderRadius: 6,
                        background: g.passed ? 'rgba(16,185,129,0.14)' : 'rgba(239,68,68,0.14)',
                        color: g.passed ? '#059669' : '#DC2626',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {g.score}/{g.max_score}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
