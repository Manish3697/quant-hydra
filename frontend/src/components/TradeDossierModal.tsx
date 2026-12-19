'use client';

import React, { useEffect, useMemo, useState } from 'react';
import {
  FileSpreadsheet,
  Search,
  TrendingDown,
  TrendingUp,
  X,
} from 'lucide-react';
import {
  DELTA_GST_RATE,
  USD_TO_INR,
  formatDurationSeconds,
} from '../lib/delta';
import ExitReasonBadge from './ExitReasonBadge';
import { BacktestTrade, SymbolCode, TimeframeCode } from '../types/trading';

interface TradeDossierModalProps {
  open: boolean;
  trades: BacktestTrade[];
  initialTradeId: number | null;
  symbol: SymbolCode;
  resolution: TimeframeCode;
  defaultStrategy: string;
  initialCapital: number;
  currency?: 'USD' | 'INR';
  dark: boolean;
  onClose: () => void;
}

function fmt(val: number | null | undefined, d = 2): string {
  if (val === null || val === undefined || isNaN(val)) return '—';
  return val.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
}

function fmtMoney(usd: number, currency: 'USD' | 'INR' = 'USD', d?: number): string {
  if (currency === 'INR') {
    const inr = usd * USD_TO_INR;
    const dec = d ?? (Math.abs(inr) < 100 ? 2 : 0);
    return `₹${inr.toLocaleString('en-IN', { minimumFractionDigits: dec, maximumFractionDigits: dec })}`;
  }
  const dec = d ?? 2;
  return `$${fmt(usd, dec)}`;
}

function fmtSignedMoney(usd: number, currency: 'USD' | 'INR' = 'USD', d?: number): string {
  const sign = usd >= 0 ? '+' : '-';
  return `${sign}${fmtMoney(Math.abs(usd), currency, d)}`;
}

function fmtIST(unixSec: number): string {
  return new Date(unixSec * 1000).toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

export default function TradeDossierModal({
  open,
  trades,
  initialTradeId,
  symbol,
  resolution,
  defaultStrategy,
  currency = 'USD',
  dark,
  onClose,
}: TradeDossierModalProps) {
  const [selectedTradeId, setSelectedTradeId] = useState<number | null>(initialTradeId);
  const [sideFilter, setSideFilter] = useState<'ALL' | 'LONG' | 'SHORT'>('ALL');
  const [outcomeFilter, setOutcomeFilter] = useState<'ALL' | 'WIN' | 'LOSS'>('ALL');
  const [search, setSearch] = useState('');

  useEffect(() => {
    setSelectedTradeId(initialTradeId ?? trades[0]?.trade_id ?? null);
  }, [initialTradeId, trades]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const enrichedTrades = useMemo(() => {
    return trades.map((t) => {
      const lev = t.leverage && t.leverage > 0 ? t.leverage : 10.0;
      const notional = t.notional_usd && t.notional_usd > 0 ? t.notional_usd : t.contracts * t.entry_price;
      const marginUsed = t.margin_used_usd && t.margin_used_usd > 0 ? t.margin_used_usd : notional / lev;
      const riskUnit = Math.abs(t.entry_price - t.stop_loss);
      const rewardUnit = Math.abs(t.take_profit - t.entry_price);
      const plannedRr = t.planned_rr && t.planned_rr > 0 ? t.planned_rr : riskUnit > 0 ? rewardUnit / riskUnit : 0;
      const gst = t.gst_usd ?? t.fees * DELTA_GST_RATE;
      const feesGst = t.fees_with_gst_usd ?? t.fees + gst;
      const durationSec = t.duration_seconds ?? Math.max(0, t.exit_time - t.entry_time);
      const riskDollar = Math.max(riskUnit * t.contracts, 1e-6);
      const mfeUsd = t.mfe_r * riskDollar;
      const maeUsd = t.mae_r * riskDollar;
      const strategyLabel = t.strategy || defaultStrategy;
      return {
        ...t,
        lev,
        notional,
        marginUsed,
        plannedRr,
        gst,
        feesGst,
        durationSec,
        mfeUsd,
        maeUsd,
        strategyLabel,
      };
    });
  }, [trades, defaultStrategy]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return enrichedTrades.filter((t) => {
      if (sideFilter !== 'ALL' && t.side !== sideFilter) return false;
      if (outcomeFilter === 'WIN' && t.net_pnl <= 0) return false;
      if (outcomeFilter === 'LOSS' && t.net_pnl > 0) return false;
      if (
        q &&
        !(
          t.reason.toLowerCase().includes(q) ||
          t.strategyLabel.toLowerCase().includes(q) ||
          t.session.toLowerCase().includes(q) ||
          t.regime.toLowerCase().includes(q) ||
          t.exit_reason.toLowerCase().includes(q)
        )
      ) {
        return false;
      }
      return true;
    });
  }, [enrichedTrades, sideFilter, outcomeFilter, search]);

  const spotlight =
    enrichedTrades.find((t) => t.trade_id === selectedTradeId) ??
    filtered[0] ??
    enrichedTrades[0] ??
    null;

  if (!open) return null;

  const panelBg = dark ? '#131722' : '#FFFFFF';
  const surfaceBg = dark ? '#1A1F2E' : '#F9FAFB';
  const borderCol = dark ? '#2A2E39' : '#E5E7EB';
  const ink = dark ? '#F3F4F6' : '#0A0A0A';
  const muted = dark ? '#9CA3AF' : '#6B7280';

  const pxDec = symbol === 'XRPUSD' ? 4 : 2;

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
          maxWidth: 1280,
          maxHeight: '92vh',
          overflowY: 'auto',
          background: panelBg,
          border: `1px solid ${borderCol}`,
          boxShadow: '0 24px 64px rgba(0, 0, 0, 0.35)',
          color: ink,
          display: 'flex',
          flexDirection: 'column',
          gap: 16,
          padding: 22,
        }}
      >
        {/* Header */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <FileSpreadsheet size={18} strokeWidth={1.75} />
            <div>
              <h3 style={{ margin: 0, fontSize: 17, fontWeight: 700 }}>
                Full Backtest Trade Dossier ({symbol} · {resolution})
              </h3>
              <div style={{ fontSize: 12, color: muted }}>
                {enrichedTrades.length} simulated trades · Strategy: <span className="font-mono">{defaultStrategy}</span> · Click any row to inspect full trade breakdown
              </div>
            </div>
          </div>

          <button
            onClick={onClose}
            aria-label="Close trade dossier modal"
            style={{
              background: surfaceBg,
              color: ink,
              border: `1px solid ${borderCol}`,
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

        {/* Spotlight Dossier Card for Selected Trade */}
        {spotlight && (
          <div
            style={{
              background: surfaceBg,
              border: `1px solid ${borderCol}`,
              borderRadius: 12,
              padding: 16,
              display: 'flex',
              flexDirection: 'column',
              gap: 12,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <span style={{ fontFamily: 'JetBrains Mono, monospace', fontWeight: 700, fontSize: 13 }}>
                  Trade #{spotlight.trade_id}
                </span>
                <span
                  style={{
                    fontSize: 11,
                    fontWeight: 700,
                    fontFamily: 'JetBrains Mono, monospace',
                    padding: '2px 8px',
                    borderRadius: 5,
                    color: spotlight.side === 'LONG' ? '#059669' : '#DC2626',
                    background: spotlight.side === 'LONG' ? 'rgba(5,150,105,0.12)' : 'rgba(220,38,38,0.12)',
                  }}
                >
                  {spotlight.side === 'LONG' ? <TrendingUp size={11} style={{ display: 'inline', marginRight: 3 }} /> : <TrendingDown size={11} style={{ display: 'inline', marginRight: 3 }} />}
                  {spotlight.side}
                </span>
                <span style={{ fontSize: 11, fontFamily: 'JetBrains Mono, monospace', padding: '2px 8px', borderRadius: 5, background: panelBg, border: `1px solid ${borderCol}` }}>
                  {spotlight.strategyLabel}
                </span>
                <span style={{ fontSize: 11, color: muted, display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                  <span>{spotlight.session} · {spotlight.regime} · Exit:</span>
                  <ExitReasonBadge reason={spotlight.exit_reason} ink={ink} />
                </span>
              </div>

              <div
                style={{
                  fontFamily: 'JetBrains Mono, monospace',
                  fontSize: 15,
                  fontWeight: 700,
                  color: spotlight.net_pnl >= 0 ? '#059669' : '#DC2626',
                }}
              >
                Net PnL: {fmtSignedMoney(spotlight.net_pnl, currency)} ({currency === 'INR' ? fmtSignedMoney(spotlight.net_pnl, 'USD') : fmtSignedMoney(spotlight.net_pnl, 'INR', 0)})
              </div>
            </div>

            <div style={{ fontSize: 12, padding: '8px 10px', borderRadius: 8, background: panelBg, border: `1px solid ${borderCol}` }}>
              <span style={{ color: muted, fontWeight: 600 }}>Entry Reason: </span>
              <span>{spotlight.reason}</span>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))', gap: 10 }}>
              <div style={{ background: panelBg, border: `1px solid ${borderCol}`, borderRadius: 8, padding: '10px 12px' }}>
                <div style={{ fontSize: 10, color: muted, fontWeight: 700 }}>EXECUTION PRICES</div>
                <div style={{ fontSize: 12, fontFamily: 'JetBrains Mono, monospace', marginTop: 5, lineHeight: 1.55 }}>
                  <div>Entry: <strong>${fmt(spotlight.entry_price, pxDec)}</strong></div>
                  <div>SL: <strong style={{ color: '#DC2626' }}>${fmt(spotlight.stop_loss, pxDec)}</strong> · TP: <strong style={{ color: '#059669' }}>${fmt(spotlight.take_profit, pxDec)}</strong></div>
                  <div>Actual Exit: <strong>${fmt(spotlight.exit_price, pxDec)}</strong></div>
                </div>
              </div>

              <div style={{ background: panelBg, border: `1px solid ${borderCol}`, borderRadius: 8, padding: '10px 12px' }}>
                <div style={{ fontSize: 10, color: muted, fontWeight: 700 }}>CAPITAL, LEVERAGE &amp; SIZE</div>
                <div style={{ fontSize: 12, fontFamily: 'JetBrains Mono, monospace', marginTop: 5, lineHeight: 1.55 }}>
                  <div>Margin Used: <strong>{fmtMoney(spotlight.marginUsed, currency)}</strong> ({currency === 'INR' ? fmtMoney(spotlight.marginUsed, 'USD') : fmtMoney(spotlight.marginUsed, 'INR', 0)})</div>
                  <div>Leverage: <strong style={{ color: '#2563EB' }}>{spotlight.lev}x</strong> · Lots: <strong>{spotlight.contracts}</strong>{spotlight.liquidation_price && spotlight.liquidation_price > 0 ? <> · Liq: <strong style={{ color: '#D97706' }}>${fmt(spotlight.liquidation_price, pxDec)}</strong></> : null}</div>
                  <div>Notional Value: <strong>{fmtMoney(spotlight.notional, currency)}</strong></div>
                </div>
              </div>

              <div style={{ background: panelBg, border: `1px solid ${borderCol}`, borderRadius: 8, padding: '10px 12px' }}>
                <div style={{ fontSize: 10, color: muted, fontWeight: 700 }}>RISK, EXCURSIONS &amp; FEES</div>
                <div style={{ fontSize: 12, fontFamily: 'JetBrains Mono, monospace', marginTop: 5, lineHeight: 1.55 }}>
                  <div>Planned 1:{spotlight.plannedRr.toFixed(1)} vs Realized <strong style={{ color: spotlight.r_multiple >= 0 ? '#059669' : '#DC2626' }}>{spotlight.r_multiple >= 0 ? '+' : ''}{spotlight.r_multiple.toFixed(2)}R</strong></div>
                  <div>Peak (MFE): <strong style={{ color: '#059669' }}>+{spotlight.mfe_r.toFixed(2)}R ({fmtMoney(spotlight.mfeUsd, currency)})</strong> · DD (MAE): <strong style={{ color: '#DC2626' }}>-{spotlight.mae_r.toFixed(2)}R</strong></div>
                  <div>Fees + 18% GST: <strong>{fmtMoney(spotlight.feesGst, currency, currency === 'INR' ? 2 : 4)}</strong></div>
                </div>
              </div>

              <div style={{ background: panelBg, border: `1px solid ${borderCol}`, borderRadius: 8, padding: '10px 12px' }}>
                <div style={{ fontSize: 10, color: muted, fontWeight: 700 }}>TIMESTAMPS &amp; DURATION (IST)</div>
                <div style={{ fontSize: 12, fontFamily: 'JetBrains Mono, monospace', marginTop: 5, lineHeight: 1.55 }}>
                  <div>Entry: <strong>{fmtIST(spotlight.entry_time)}</strong></div>
                  <div>Exit: <strong>{fmtIST(spotlight.exit_time)}</strong></div>
                  <div>Duration: <strong>{formatDurationSeconds(spotlight.durationSec)}</strong></div>
                </div>
              </div>
            </div>
          </div>
        )}

        {/* Filters */}
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
            <div style={{ display: 'flex', border: `1px solid ${borderCol}`, borderRadius: 6, overflow: 'hidden' }}>
              {(['ALL', 'LONG', 'SHORT'] as const).map((s) => (
                <button
                  key={s}
                  onClick={() => setSideFilter(s)}
                  style={{
                    padding: '5px 10px',
                    border: 'none',
                    fontSize: 11,
                    fontWeight: 700,
                    cursor: 'pointer',
                    background: sideFilter === s ? (dark ? '#F3F4F6' : '#0A0A0A') : surfaceBg,
                    color: sideFilter === s ? (dark ? '#0B0E14' : '#FFFFFF') : muted,
                  }}
                >
                  {s}
                </button>
              ))}
            </div>

            <div style={{ display: 'flex', border: `1px solid ${borderCol}`, borderRadius: 6, overflow: 'hidden' }}>
              {(['ALL', 'WIN', 'LOSS'] as const).map((o) => (
                <button
                  key={o}
                  onClick={() => setOutcomeFilter(o)}
                  style={{
                    padding: '5px 10px',
                    border: 'none',
                    fontSize: 11,
                    fontWeight: 700,
                    cursor: 'pointer',
                    background: outcomeFilter === o ? '#2563EB' : surfaceBg,
                    color: outcomeFilter === o ? '#FFFFFF' : muted,
                  }}
                >
                  {o}
                </button>
              ))}
            </div>
          </div>

          <div style={{ position: 'relative', minWidth: 260 }}>
            <Search size={13} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: muted }} />
            <input
              type="text"
              placeholder="Filter strategy, reason, session…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              style={{
                width: '100%',
                padding: '6px 10px 6px 28px',
                borderRadius: 6,
                border: `1px solid ${borderCol}`,
                background: surfaceBg,
                color: ink,
                fontSize: 12,
              }}
            />
          </div>
        </div>

        {/* Full Filterable Dossier Table */}
        <div style={{ border: `1px solid ${borderCol}`, borderRadius: 10, overflowX: 'auto', maxHeight: 340 }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11, textAlign: 'left' }}>
            <thead>
              <tr style={{ background: surfaceBg, borderBottom: `1px solid ${borderCol}`, color: muted, position: 'sticky', top: 0 }}>
                <th style={{ padding: '9px 10px' }}>#</th>
                <th style={{ padding: '9px 10px' }}>Strategy &amp; Reason</th>
                <th style={{ padding: '9px 10px' }}>Side</th>
                <th style={{ padding: '9px 10px' }}>Entry / SL / TP / Exit</th>
                <th style={{ padding: '9px 10px' }}>Margin · Lev · Lots</th>
                <th style={{ padding: '9px 10px' }}>Notional</th>
                <th style={{ padding: '9px 10px' }}>Plan vs Realized R</th>
                <th style={{ padding: '9px 10px' }}>MFE / MAE</th>
                <th style={{ padding: '9px 10px' }}>Fees+GST</th>
                <th style={{ padding: '9px 10px' }}>Net PnL ($ / ₹)</th>
                <th style={{ padding: '9px 10px' }}>Entry → Exit (IST · Dur)</th>
              </tr>
            </thead>
            <tbody>
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan={11} style={{ padding: 24, textAlign: 'center', color: muted }}>
                    No trades match your active filter.
                  </td>
                </tr>
              ) : (
                filtered.map((t) => {
                  const isActive = spotlight?.trade_id === t.trade_id;
                  return (
                    <tr
                      key={t.trade_id}
                      className="qh-row-clickable"
                      onClick={() => setSelectedTradeId(t.trade_id)}
                      style={{
                        borderBottom: `1px solid ${borderCol}`,
                        background: isActive ? (dark ? 'rgba(37,99,235,0.16)' : 'rgba(37,99,235,0.07)') : undefined,
                      }}
                    >
                      <td style={{ padding: '9px 10px', fontFamily: 'JetBrains Mono, monospace', fontWeight: 700 }}>{t.trade_id}</td>
                      <td style={{ padding: '9px 10px', maxWidth: 230 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginBottom: 2 }}>
                          <span style={{ fontFamily: 'JetBrains Mono, monospace', fontSize: 10, color: '#2563EB', fontWeight: 700 }}>{t.strategyLabel}</span>
                          {t.exit_reason === 'EOD_CLOSE' && <ExitReasonBadge reason={t.exit_reason} ink={ink} />}
                        </div>
                        <div style={{ fontSize: 11, color: ink }}>{t.reason}</div>
                      </td>
                      <td style={{ padding: '9px 10px' }}>
                        <span
                          style={{
                            fontSize: 10,
                            fontWeight: 700,
                            fontFamily: 'JetBrains Mono, monospace',
                            padding: '2px 6px',
                            borderRadius: 4,
                            color: t.side === 'LONG' ? '#059669' : '#DC2626',
                            background: t.side === 'LONG' ? 'rgba(5,150,105,0.12)' : 'rgba(220,38,38,0.12)',
                          }}
                        >
                          {t.side}
                        </span>
                      </td>
                      <td style={{ padding: '9px 10px', fontFamily: 'JetBrains Mono, monospace', whiteSpace: 'nowrap' }}>
                        ${fmt(t.entry_price, pxDec)} · <span style={{ color: '#DC2626' }}>${fmt(t.stop_loss, pxDec)}</span> · <span style={{ color: '#059669' }}>${fmt(t.take_profit, pxDec)}</span> → <strong>${fmt(t.exit_price, pxDec)}</strong>
                      </td>
                      <td style={{ padding: '9px 10px', fontFamily: 'JetBrains Mono, monospace', whiteSpace: 'nowrap' }}>
                        {fmtMoney(t.marginUsed, currency)} · {t.lev}x · {t.contracts}L
                      </td>
                      <td style={{ padding: '9px 10px', fontFamily: 'JetBrains Mono, monospace' }}>{fmtMoney(t.notional, currency)}</td>
                      <td style={{ padding: '9px 10px', fontFamily: 'JetBrains Mono, monospace', whiteSpace: 'nowrap' }}>
                        1:{t.plannedRr.toFixed(1)} vs <strong style={{ color: t.r_multiple >= 0 ? '#059669' : '#DC2626' }}>{t.r_multiple >= 0 ? '+' : ''}{t.r_multiple.toFixed(2)}R</strong>
                      </td>
                      <td style={{ padding: '9px 10px', fontFamily: 'JetBrains Mono, monospace', whiteSpace: 'nowrap' }}>
                        <span style={{ color: '#059669' }}>+{t.mfe_r.toFixed(2)}R</span> / <span style={{ color: '#DC2626' }}>-{t.mae_r.toFixed(2)}R</span>
                      </td>
                      <td style={{ padding: '9px 10px', fontFamily: 'JetBrains Mono, monospace', color: muted }}>{fmtMoney(t.feesGst, currency, 2)}</td>
                      <td style={{ padding: '9px 10px', fontFamily: 'JetBrains Mono, monospace', fontWeight: 700, whiteSpace: 'nowrap', color: t.net_pnl >= 0 ? '#059669' : '#DC2626' }}>
                        {fmtSignedMoney(t.net_pnl, currency)} / {fmtSignedMoney(t.net_pnl, currency === 'INR' ? 'USD' : 'INR', currency === 'INR' ? 2 : 0)}
                      </td>
                      <td style={{ padding: '9px 10px', fontFamily: 'JetBrains Mono, monospace', whiteSpace: 'nowrap', color: muted }}>
                        {fmtIST(t.entry_time)} → {fmtIST(t.exit_time)} ({formatDurationSeconds(t.durationSec)})
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
